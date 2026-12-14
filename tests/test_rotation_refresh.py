"""Pruebas TDD de Tanda 4A (#1): descongelar caché de empresas de rotación."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from config import ROTATION_MARKET_CACHE_TTL_SECONDS
from data_ingestion import (
    CACHE_SCHEMA_VERSION,
    FAST_MARKET_CACHE_FILE,
    ROTATION_FAILURE_COOLDOWN_SECONDS,
    ROTATION_FAILURE_THRESHOLD,
    ROTATION_MARKET_CACHE_FILE,
    SLOW_MACRO_CACHE_FILE,
    fetch_market_data,
)
from decision_intelligence import freshness_layers
from rotation_catalog import ROTATION_COMPANY_TICKERS, provider_symbol


NY_TZ = ZoneInfo("America/New_York")


def _et(year: int, month: int, day: int, hour: int = 11, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=NY_TZ).astimezone(timezone.utc)


def _complete_fast(as_of: str = "2026-03-17") -> dict:
    return {
        "schema_version": CACHE_SCHEMA_VERSION,
        "_cache_age_seconds": 60,
        "Market_AsOf": as_of,
        "Series_AsOf": {"VIX": as_of, "Assets.SPY": as_of, "Assets.QQQ": as_of},
        "VIX": 16.0,
        "US10Y": 4.2,
        "Correlation_Proxy": 0.15,
        "Assets": {
            "SPY": {"price": 500.0},
            "QQQ": {"price": 430.0},
            "TLT": {"price": 92.0},
            "GLD": {"price": 240.0},
            "UUP": {"price": 28.0},
        },
        "Forex": {"EURUSD": {"price": 1.09}},
        "GlobalMarkets": {"Europa": {"price": 50.0}},
    }


def _complete_slow(as_of: str = "2026-03-16") -> dict:
    return {
        "schema_version": CACHE_SCHEMA_VERSION,
        "_cache_age_seconds": 60,
        "M2_Change_Pct": 1.2,
        "M2_AsOf": "2026-02-15",
        "CPI_YoY_Pct": 2.4,
        "CPI_AsOf": "2026-02-15",
        "US2Y": 4.0,
        "US2Y_AsOf": as_of,
        "Yield_Curve_Spread": 0.2,
        "Yield_Curve_AsOf": as_of,
    }


def _ohlc_frame(prices_by_ticker: dict[str, float], *, end_date: str = "2026-03-17") -> pd.DataFrame:
    idx = pd.date_range(end=end_date, periods=25, freq="B")
    close_cols = {
        ticker: pd.Series([px - 0.5 + i * 0.02 for i in range(len(idx))], index=idx)
        for ticker, px in prices_by_ticker.items()
    }
    # Asegurar precio final exacto
    for ticker, px in prices_by_ticker.items():
        close_cols[ticker].iloc[-1] = px
    close_df = pd.DataFrame(close_cols, index=idx)
    return pd.concat(
        {
            "Open": close_df - 0.2,
            "High": close_df + 0.5,
            "Low": close_df - 0.5,
            "Close": close_df,
        },
        axis=1,
    )


class RotationCacheUnfreezeTests(unittest.TestCase):
    def _run_fetch(
        self,
        *,
        now: datetime,
        rotation_cache: dict | None,
        catalog: dict[str, str] | None = None,
        yf_download_side_effect=None,
        refresh: bool = True,
        manual: bool = False,
        batch_size: int = 60,
    ):
        as_of = now.astimezone(NY_TZ).date().isoformat()
        fast = _complete_fast(as_of)
        slow = _complete_slow(as_of)
        saved_rotation: list[dict] = []

        def load_tier(path):
            if path == FAST_MARKET_CACHE_FILE:
                return dict(fast)
            if path == SLOW_MACRO_CACHE_FILE:
                return dict(slow)
            if path == ROTATION_MARKET_CACHE_FILE:
                return dict(rotation_cache) if rotation_cache is not None else None
            return None

        def capture_save(path, payload, captured_at=None, source=None):
            if path == ROTATION_MARKET_CACHE_FILE:
                entry = dict(payload)
                entry["schema_version"] = CACHE_SCHEMA_VERSION
                entry["captured_at"] = captured_at
                entry["source"] = source
                saved_rotation.append(entry)

        orig_batches = None

        def batched_with_size(tickers, **kwargs):
            kwargs.setdefault("batch_size", batch_size)
            kwargs.setdefault("max_workers", 1)
            with patch("data_ingestion._yf_download", side_effect=yf_download_side_effect):
                return orig_batches(tickers, **kwargs)

        import data_ingestion as di
        orig_batches = di._yf_download_batches

        patches = [
            patch("data_ingestion._load_market_cache", return_value={}),
            patch("data_ingestion._load_tier_cache", side_effect=load_tier),
            patch("data_ingestion._save_market_cache"),
            patch("data_ingestion._save_tier_cache", side_effect=capture_save),
            patch("data_ingestion._yf_download", return_value=None),
            patch("data_ingestion._yf_download_batches", side_effect=batched_with_size),
        ]
        if catalog is not None:
            patches.append(patch("data_ingestion.ROTATION_COMPANY_TICKERS", catalog))

        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            if len(patches) == 7:
                with patches[6]:
                    data = fetch_market_data(refresh=refresh, manual=manual, now=now)
            else:
                data = fetch_market_data(refresh=refresh, manual=manual, now=now)
        return data, saved_rotation

    def test_expired_96pct_cache_refreshes_all_active_tickers_and_updates_captured_at(self):
        all_tickers = sorted(set(ROTATION_COMPANY_TICKERS.values()))
        dead_10 = set(all_tickers[:10])
        live_rest = [t for t in all_tickers if t not in dead_10]
        old_time = _et(2026, 3, 13, 10, 0)
        now = _et(2026, 3, 17, 11, 0)  # 4 días después -> caducada (> 30 min)

        rotation_cache = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "captured_at": old_time.isoformat(timespec="seconds"),
            "_cache_age_seconds": (now - old_time).total_seconds(),
            "RotationCompanies": {
                **{t: {"price": 100.0} for t in live_rest},
                **{t: {"price": None} for t in dead_10},
            },
        }

        requested_tickers: list[str] = []
        dead_instruments = {provider_symbol(ticker) for ticker in dead_10}

        def fake_download(chunk, **kwargs):
            requested_tickers.extend(chunk)
            ok_prices = {t: 125.0 for t in chunk if t not in dead_instruments}
            return _ohlc_frame(ok_prices, end_date="2026-03-17") if ok_prices else None

        data, saved = self._run_fetch(now=now, rotation_cache=rotation_cache, yf_download_side_effect=fake_download)

        # Debe consultar los ~289 activos además de los 10 sin precio, no congelarse en los 10.
        self.assertTrue({provider_symbol(ticker) for ticker in live_rest}.issubset(requested_tickers))
        self.assertNotIn("JNPR", requested_tickers)
        self.assertEqual(data["RotationCompanies"][live_rest[0]]["price"], 125.0)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["captured_at"], now.isoformat(timespec="seconds"))

        comp = data["Freshness"]["companies"]
        self.assertEqual(comp["total"], len(all_tickers))
        self.assertEqual(comp["fresh"], len(live_rest))
        self.assertEqual(comp["stale"], 0)
        self.assertEqual(comp["missing"], len(dead_10))
        self.assertEqual(comp["available"], len(live_rest))
        self.assertEqual(comp["status"], "PARTIAL")
        for t in dead_10:
            self.assertEqual(saved[0]["failed_tickers"][t]["count"], 1)

    def test_partial_refresh_updates_succeeded_without_rejuvenating_failed_symbols(self):
        catalog = {"Apple": "AAPL", "Microsoft": "MSFT", "Nvidia": "NVDA"}
        t0 = _et(2026, 3, 13, 15, 0)
        t1 = _et(2026, 3, 17, 11, 0)
        t2 = t1 + timedelta(minutes=5)

        rotation_cache = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "captured_at": t0.isoformat(timespec="seconds"),
            "_cache_age_seconds": (t1 - t0).total_seconds(),
            "RotationCompanies": {
                "AAPL": {"price": 200.0},
                "MSFT": {"price": 400.0},
                "NVDA": {"price": None},
            },
            "RotationCompanies_CapturedAt": {
                "AAPL": t0.isoformat(timespec="seconds"),
                "MSFT": t0.isoformat(timespec="seconds"),
            },
            "RotationCompanies_AsOf": {
                "AAPL": "2026-03-13",
                "MSFT": "2026-03-13",
            },
        }

        def partial_download(chunk, **kwargs):
            # Lote responde bien para AAPL; MSFT y NVDA fallan en este lote.
            return _ohlc_frame({"AAPL": 215.0}, end_date="2026-03-17")

        data_t1, saved = self._run_fetch(
            now=t1,
            rotation_cache=rotation_cache,
            catalog=catalog,
            yf_download_side_effect=partial_download,
        )

        # AAPL actualizada; MSFT conserva su último precio y su fecha real (NO rejuvenecida); NVDA sin datos.
        self.assertEqual(data_t1["RotationCompanies"]["AAPL"]["price"], 215.0)
        self.assertEqual(data_t1["DataQuality"]["RotationCompanies.AAPL"]["status"], "OK")
        self.assertEqual(data_t1["DataQuality"]["RotationCompanies.AAPL"]["captured_at"], t1.isoformat(timespec="seconds"))
        self.assertEqual(data_t1["DataQuality"]["RotationCompanies.AAPL"]["as_of"], "2026-03-17")

        self.assertEqual(data_t1["RotationCompanies"]["MSFT"]["price"], 400.0)
        self.assertEqual(data_t1["DataQuality"]["RotationCompanies.MSFT"]["status"], "STALE")
        self.assertEqual(data_t1["DataQuality"]["RotationCompanies.MSFT"]["captured_at"], t0.isoformat(timespec="seconds"))
        self.assertEqual(data_t1["DataQuality"]["RotationCompanies.MSFT"]["as_of"], "2026-03-13")

        self.assertIsNone(data_t1["RotationCompanies"]["NVDA"]["price"])
        self.assertEqual(data_t1["DataQuality"]["RotationCompanies.NVDA"]["status"], "MISSING")

        comp_t1 = data_t1["Freshness"]["companies"]
        self.assertEqual(comp_t1["total"], 3)
        self.assertEqual(comp_t1["fresh"], 1)
        self.assertEqual(comp_t1["stale"], 1)
        self.assertEqual(comp_t1["missing"], 1)
        self.assertEqual(comp_t1["available"], 2)
        self.assertEqual(comp_t1["status"], "PARTIAL")

        # Al releer la caché recién guardada 5 minutos después, MSFT sigue STALE (no rejuvenece por el captured_at del archivo).
        self.assertEqual(len(saved), 1)
        reloaded_cache = {
            **saved[0],
            "_cache_age_seconds": (t2 - t1).total_seconds(),
        }
        data_t2, _ = self._run_fetch(
            now=t2,
            rotation_cache=reloaded_cache,
            catalog=catalog,
            yf_download_side_effect=lambda *a, **k: self.fail("refresh=False no debe descargar"),
            refresh=False,
        )
        self.assertEqual(data_t2["DataQuality"]["RotationCompanies.AAPL"]["status"], "OK")
        self.assertEqual(data_t2["DataQuality"]["RotationCompanies.MSFT"]["status"], "STALE")
        self.assertEqual(data_t2["DataQuality"]["RotationCompanies.MSFT"]["captured_at"], t0.isoformat(timespec="seconds"))
        self.assertEqual(data_t2["DataQuality"]["RotationCompanies.NVDA"]["status"], "MISSING")
        self.assertEqual(data_t2["Freshness"]["companies"]["fresh"], 1)
        self.assertEqual(data_t2["Freshness"]["companies"]["stale"], 1)
        self.assertEqual(data_t2["Freshness"]["companies"]["missing"], 1)

    def test_downloaded_history_is_not_a_current_quote_even_on_cache_reload(self):
        now = _et(2026, 12, 14, 4)
        catalog = {"Apple": "AAPL", "Microsoft": "MSFT", "Samsung": "005930.KS"}
        def download(*_args, **_kwargs):
            return pd.concat([
                _ohlc_frame({"AAPL": 123.0}, end_date="2026-12-11"),
                _ohlc_frame({"MSFT": 100.0}, end_date="2026-12-04"),
                _ohlc_frame({"005930.KS": 110.0}, end_date="2026-12-14"),
            ], axis=1).sort_index()

        live, saved = self._run_fetch(now=now, rotation_cache=None, catalog=catalog,
                                      yf_download_side_effect=download)
        cached, _ = self._run_fetch(now=now + timedelta(minutes=2), refresh=False, catalog=catalog,
                                     rotation_cache={**saved[0], "_cache_age_seconds": 120})
        for result in (live, cached):
            layer = result["Freshness"]["companies"]
            self.assertEqual((layer["fresh"], layer["stale"], layer["missing"]), (2, 1, 0))
            self.assertEqual(result["DataQuality"]["RotationCompanies.MSFT"]["status"], "STALE")
            self.assertEqual(result["RotationCompanies_AsOf"]["MSFT"], "2026-12-04")
            self.assertEqual(result["RotationCompanies"]["MSFT"]["price"], 100)

    def test_older_response_does_not_replace_a_newer_quote(self):
        now = _et(2026, 12, 14, 4)
        catalog = {"Apple": "AAPL"}
        cache = {
            "schema_version": CACHE_SCHEMA_VERSION, "captured_at": _et(2026, 12, 11, 17).isoformat(),
            "_cache_age_seconds": 230000, "RotationCompanies": {"AAPL": {"price": 123.0}},
            "RotationCompanies_AsOf": {"AAPL": "2026-12-11"},
        }
        result, saved = self._run_fetch(
            now=now, catalog=catalog, rotation_cache=cache,
            yf_download_side_effect=lambda *_a, **_kw: _ohlc_frame({"AAPL": 70.0}, end_date="2026-12-04"),
        )
        self.assertEqual(saved, [])
        self.assertEqual(result["RotationCompanies"]["AAPL"]["price"], 123.0)
        self.assertEqual(result["RotationCompanies_AsOf"]["AAPL"], "2026-12-11")
        self.assertEqual(result["Freshness"]["companies"]["stale"], 1)

    def test_partial_refresh_across_listing_change_excludes_old_price_and_orphans(self):
        import json
        import tempfile
        from pathlib import Path

        import data_ingestion as ingestion

        catalog = {"Telefónica": "TEF", "Canon": "CAJ", "Apple": "AAPL"}
        old = _et(2026, 3, 13, 15, 0)
        now = _et(2026, 3, 17, 11, 0)
        prices = {
            "TEF": {"price": 4.0, "instrument": "TEF"},  # Antigua cotización en USD.
            "CAJ": {"price": 3900.0, "instrument": "7751.T"},
            "AAPL": {"price": 200.0},
            "HAFG": {"price": 88.0},
        }
        old_stamp = old.isoformat(timespec="seconds")
        raw_cache = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "captured_at": old_stamp,
            "RotationCompanies": prices,
            "RotationCompanies_CapturedAt": dict.fromkeys(prices, old_stamp),
            "RotationCompanies_AsOf": dict.fromkeys(prices, "2026-03-13"),
            "PriceSparklines": {ticker: [{"value": 12}] for ticker in prices},
        }

        def download(chunk, **kwargs):
            self.assertCountEqual(chunk, ["AAPL", "7751.T", "TEF.MC"])
            return _ohlc_frame({"AAPL": 215.0})

        with tempfile.TemporaryDirectory() as temp_dir, patch(
            "data_ingestion.ROTATION_COMPANY_TICKERS", catalog
        ):
            cache_path = Path(temp_dir) / "rotation.json"
            cache_path.write_text(json.dumps(raw_cache), encoding="utf-8")
            cached = ingestion._load_tier_cache(cache_path, now=now)
            self.assertEqual(set(cached["RotationCompanies"]), {"AAPL", "CAJ"})
            self.assertEqual(set(cached["PriceSparklines"]), {"AAPL", "CAJ"})
            result, saved = self._run_fetch(
                now=now, rotation_cache=cached, catalog=catalog, yf_download_side_effect=download
            )
            self.assertIsNone(result["RotationCompanies"]["TEF"]["price"])
            self.assertEqual(result["RotationCompanies"]["TEF"]["currency"], "EUR")
            self.assertEqual(result["RotationCompanies"]["CAJ"]["price"], 3900.0)
            self.assertEqual(result["RotationCompanies_CapturedAt"]["CAJ"], old_stamp)
            self.assertEqual(result["DataQuality"]["RotationCompanies.CAJ"]["status"], "STALE")
            self.assertEqual(saved[0]["failed_tickers"]["CAJ"]["count"], 1)
            self.assertEqual(saved[0]["failed_tickers"]["TEF"]["count"], 1)
            self.assertNotIn("HAFG", result["RotationCompanies"])
            freshness = result["Freshness"]["companies"]
            self.assertEqual((freshness["fresh"], freshness["stale"], freshness["missing"]), (1, 1, 1))

    def test_three_symbol_failures_enter_24h_cooldown_and_recover_after_wait(self):
        self.assertEqual(ROTATION_FAILURE_THRESHOLD, 3)
        self.assertEqual(ROTATION_FAILURE_COOLDOWN_SECONDS, 24 * 3600)

        catalog = {"Apple": "AAPL", "Microsoft": "MSFT", "Dead": "DEAD1"}
        t = _et(2026, 3, 17, 10, 0)
        cache: dict | None = None

        # 3 fallos consecutivos atribuibles al símbolo (AAPL y MSFT sí responden en el mismo lote).
        for attempt in range(3):
            t = t + timedelta(minutes=40)
            if cache is not None:
                cache = {**cache, "_cache_age_seconds": ROTATION_MARKET_CACHE_TTL_SECONDS + 600}
            _, saved = self._run_fetch(
                now=t,
                rotation_cache=cache,
                catalog=catalog,
                yf_download_side_effect=lambda chunk, **k: _ohlc_frame({"AAPL": 210.0, "MSFT": 410.0}, end_date="2026-03-17"),
            )
            cache = saved[-1]
            self.assertEqual(cache["failed_tickers"]["DEAD1"]["count"], attempt + 1)

        # Dentro de las 24 h (2 h después, caché caducada): DEAD1 NO se reintenta, pero sigue en el total (sin ocultar).
        t_within = t + timedelta(hours=2)
        seen_within: list[str] = []

        def download_within(chunk, **k):
            seen_within.extend(chunk)
            return _ohlc_frame({"AAPL": 211.0, "MSFT": 411.0}, end_date="2026-03-17")

        data_within, saved_within = self._run_fetch(
            now=t_within,
            rotation_cache={**cache, "_cache_age_seconds": 7200},
            catalog=catalog,
            yf_download_side_effect=download_within,
        )
        self.assertNotIn("DEAD1", seen_within)
        self.assertEqual(set(seen_within), {"AAPL", "MSFT"})
        self.assertEqual(data_within["Freshness"]["companies"]["total"], 3)
        self.assertEqual(data_within["Freshness"]["companies"]["fresh"], 2)
        self.assertEqual(data_within["Freshness"]["companies"]["missing"], 1)
        self.assertEqual(data_within["Freshness"]["companies"]["cooldown"], 1)

        # Con caché fresca y DEAD1 en espera, refresh automático no descarga nada.
        cache_fresh = {**saved_within[-1], "_cache_age_seconds": 120}
        t_fresh = t_within + timedelta(minutes=2)
        called_fresh: list[str] = []
        self._run_fetch(
            now=t_fresh,
            rotation_cache=cache_fresh,
            catalog=catalog,
            yf_download_side_effect=lambda chunk, **k: called_fresh.extend(chunk) or None,
        )
        self.assertEqual(called_fresh, [])

        # Pasadas 24 h desde el último intento fallido: DEAD1 vuelve a consultarse y se recupera.
        t_after = t + timedelta(hours=24, minutes=5)
        seen_after: list[str] = []

        def download_recover(chunk, **k):
            seen_after.extend(chunk)
            return _ohlc_frame({"AAPL": 212.0, "MSFT": 412.0, "DEAD1": 55.0}, end_date="2026-03-18")

        data_after, saved_after = self._run_fetch(
            now=t_after,
            rotation_cache={**saved_within[-1], "_cache_age_seconds": 25 * 3600},
            catalog=catalog,
            yf_download_side_effect=download_recover,
        )
        self.assertIn("DEAD1", seen_after)
        self.assertEqual(data_after["RotationCompanies"]["DEAD1"]["price"], 55.0)
        self.assertEqual(data_after["DataQuality"]["RotationCompanies.DEAD1"]["status"], "OK")
        self.assertNotIn("DEAD1", saved_after[-1].get("failed_tickers", {}))
        self.assertEqual(data_after["Freshness"]["companies"]["fresh"], 3)
        self.assertEqual(data_after["Freshness"]["companies"]["stale"], 0)
        self.assertEqual(data_after["Freshness"]["companies"]["missing"], 0)
        self.assertEqual(data_after["Freshness"]["companies"]["status"], "OK")

    def test_provider_outage_does_not_penalize_any_symbol_or_overwrite_cache(self):
        catalog = {"Apple": "AAPL", "Microsoft": "MSFT", "Nvidia": "NVDA"}
        t0 = _et(2026, 3, 16, 10, 0)
        t1 = _et(2026, 3, 17, 11, 0)
        rotation_cache = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "captured_at": t0.isoformat(timespec="seconds"),
            "_cache_age_seconds": (t1 - t0).total_seconds(),
            "RotationCompanies": {
                "AAPL": {"price": 200.0},
                "MSFT": {"price": 400.0},
                "NVDA": {"price": 130.0},
            },
            "RotationCompanies_CapturedAt": {
                "AAPL": t0.isoformat(timespec="seconds"),
                "MSFT": t0.isoformat(timespec="seconds"),
                "NVDA": t0.isoformat(timespec="seconds"),
            },
        }

        data, saved = self._run_fetch(
            now=t1,
            rotation_cache=rotation_cache,
            catalog=catalog,
            yf_download_side_effect=lambda chunk, **k: None,
        )
        self.assertEqual(saved, [])
        self.assertEqual(data.get("failed_tickers", {}), {})
        self.assertEqual(data["RotationCompanies"]["AAPL"]["price"], 200.0)
        self.assertEqual(data["Freshness"]["companies"]["fresh"], 0)
        self.assertEqual(data["Freshness"]["companies"]["stale"], 3)
        self.assertEqual(data["Freshness"]["companies"]["missing"], 0)
        self.assertEqual(data["Freshness"]["companies"]["status"], "STALE")

    def test_failed_batch_does_not_penalize_its_symbols_while_healthy_batch_penalizes_dead_symbol(self):
        catalog = {"Apple": "AAPL", "Dead": "DEAD1", "Microsoft": "MSFT", "Nvidia": "NVDA"}
        t0 = _et(2026, 3, 16, 10, 0)
        t1 = _et(2026, 3, 17, 11, 0)
        rotation_cache = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "captured_at": t0.isoformat(timespec="seconds"),
            "_cache_age_seconds": (t1 - t0).total_seconds(),
            "RotationCompanies": {
                "AAPL": {"price": 200.0},
                "DEAD1": {"price": None},
                "MSFT": {"price": 400.0},
                "NVDA": {"price": 130.0},
            },
            "RotationCompanies_CapturedAt": {
                "AAPL": t0.isoformat(timespec="seconds"),
                "MSFT": t0.isoformat(timespec="seconds"),
                "NVDA": t0.isoformat(timespec="seconds"),
            },
        }

        def batch_download(chunk, **k):
            # Lote 1 (AAPL, DEAD1): el proveedor responde para AAPL; DEAD1 falla por símbolo.
            if "AAPL" in chunk:
                return _ohlc_frame({"AAPL": 215.0}, end_date="2026-03-17")
            # Lote 2 (MSFT, NVDA): timeout completo del lote (fallo del proveedor).
            return None

        data, saved = self._run_fetch(
            now=t1,
            rotation_cache=rotation_cache,
            catalog=catalog,
            yf_download_side_effect=batch_download,
            batch_size=2,
        )
        failed = saved[-1].get("failed_tickers", {})
        self.assertIn("DEAD1", failed)
        self.assertEqual(failed["DEAD1"]["count"], 1)
        self.assertNotIn("MSFT", failed)
        self.assertNotIn("NVDA", failed)
        self.assertEqual(data["DataQuality"]["RotationCompanies.AAPL"]["status"], "OK")
        self.assertEqual(data["DataQuality"]["RotationCompanies.MSFT"]["status"], "STALE")
        self.assertEqual(data["DataQuality"]["RotationCompanies.NVDA"]["status"], "STALE")
        self.assertEqual(data["Freshness"]["companies"]["fresh"], 1)
        self.assertEqual(data["Freshness"]["companies"]["stale"], 2)
        self.assertEqual(data["Freshness"]["companies"]["missing"], 1)

    def test_freshness_headline_distinguishes_fresh_stale_and_missing_in_total(self):
        result = freshness_layers({
            "Freshness": {
                "market": {"label": "Mercado", "age_seconds": 20, "status": "OK", "as_of": "2026-03-17"},
                "macro": {"label": "Macro", "age_seconds": 120, "status": "OK", "as_of": "2026-03-16"},
                "companies": {
                    "label": "Empresas",
                    "age_seconds": 0,
                    "status": "PARTIAL",
                    "total": 299,
                    "available": 289,
                    "fresh": 280,
                    "stale": 9,
                    "missing": 10,
                    "cooldown": 3,
                    "coverage_pct": 96.7,
                },
            }
        })
        companies_layer = next(layer for layer in result["layers"] if layer["id"] == "companies")
        self.assertEqual(companies_layer["total"], 299)
        self.assertEqual(companies_layer["fresh"], 280)
        self.assertEqual(companies_layer["stale"], 9)
        self.assertEqual(companies_layer["missing"], 10)
        self.assertEqual(companies_layer["cooldown"], 3)
        self.assertIn("280/299 act.", result["headline"])
        self.assertIn("9 últ. precio", result["headline"])
        self.assertIn("10 sin datos", result["headline"])


if __name__ == "__main__":
    unittest.main()
