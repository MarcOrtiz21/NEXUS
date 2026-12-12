"""Pruebas de frescura de mercado por sesión US (NYSE/NASDAQ) y TTL configurable (#5, #26)."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from config import ROTATION_MARKET_CACHE_TTL_SECONDS, SLOW_MACRO_CACHE_TTL_SECONDS
from decision_intelligence import freshness_layers, refine_stance_confidence
from market_calendar import (
    NY_TZ,
    USEquityCalendar,
    evaluate_ttl_series_freshness,
    evaluate_us_equity_freshness,
    is_us_equity_market_open,
    last_expected_session_close,
    nyse_early_closes_for_year,
    nyse_holidays_for_year,
)
from data_ingestion import (
    CACHE_SCHEMA_VERSION,
    FAST_MARKET_CACHE_FILE,
    ROTATION_MARKET_CACHE_FILE,
    SLOW_MACRO_CACHE_FILE,
    _fast_cache_usable,
    effective_fast_market_ttl_seconds,
    fetch_market_data,
)


def _et(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=NY_TZ)


def _make_yf_frame(tickers: list[str], index) -> pd.DataFrame:
    """Construye un DataFrame multiíndice sintético estilo yfinance (Open/High/Low/Close)."""
    n = len(index)
    eurusd = [1.09 + i * 0.0005 for i in range(n)]
    close_cols = {}
    for ticker in tickers:
        if ticker == "^VIX":
            close_cols[ticker] = [17.5 + i * 0.05 for i in range(n)]
        elif ticker == "^TNX":
            close_cols[ticker] = [4.25 + i * 0.005 for i in range(n)]
        elif ticker == "EURUSD=X":
            close_cols[ticker] = list(eurusd)
        elif ticker == "USDEUR=X":
            close_cols[ticker] = [1.0 / px for px in eurusd]
        elif ticker == "IVV":
            close_cols[ticker] = [500.5 + i * 0.1 for i in range(n)]
        elif ticker == "GLD":
            close_cols[ticker] = [240.0 + i * 0.1 for i in range(n)]
        elif ticker == "GC=F":
            close_cols[ticker] = [2600.0 + i * 1.0 for i in range(n)]
        else:
            close_cols[ticker] = [500.0 + i * 0.1 for i in range(n)]
    close_df = pd.DataFrame(close_cols, index=index)
    return pd.concat(
        {
            "Open": close_df - 0.002,
            "High": close_df + 0.005,
            "Low": close_df - 0.005,
            "Close": close_df,
        },
        axis=1,
    )


def _complete_fast_cache(
    *,
    as_of: str | None = "2026-03-13",
    captured_at: str | None = None,
    age_seconds: float | None = 60,
    series_as_of: dict[str, str] | None = None,
    observed_at: datetime | None = None,
) -> dict:
    payload = {
        "schema_version": CACHE_SCHEMA_VERSION,
        "VIX": 16.5,
        "US10Y": 4.2,
        "Assets": {
            "SPY": {"price": 500.0},
            "QQQ": {"price": 430.0},
            "TLT": {"price": 92.0},
            "GLD": {"price": 240.0},
            "UUP": {"price": 28.5},
        },
        "Forex": {"EURUSD": {"price": 1.09}},
        "GlobalMarkets": {"Europa": {"price": 52.0}},
    }
    if age_seconds is not None:
        payload["_cache_age_seconds"] = age_seconds
    if captured_at is not None:
        payload["captured_at"] = captured_at
        payload["Market_CapturedAt"] = captured_at
    if as_of is not None:
        payload["Market_AsOf"] = as_of
        payload["Series_AsOf"] = series_as_of if series_as_of is not None else {
            "VIX": as_of,
            "US10Y": as_of,
            "Assets.SPY": as_of,
            "Assets.QQQ": as_of,
            "Assets.TLT": as_of,
            "Assets.GLD": as_of,
            "Assets.UUP": as_of,
            "Forex.EURUSD": as_of,
            "GlobalMarkets.Europa": as_of,
        }
    elif series_as_of is not None:
        payload["Series_AsOf"] = series_as_of
    if observed_at is not None:
        payload["Series_ObservedAt"] = {
            key: observed_at.isoformat() for key in ("VIX", "Assets.SPY", "Assets.QQQ")
        }
    return payload


class USEquityCalendarTests(unittest.TestCase):
    def test_saturday_expected_close_is_friday_1600_et(self):
        sat = _et(2026, 3, 14, 12, 0)
        self.assertFalse(is_us_equity_market_open(sat))
        self.assertEqual(last_expected_session_close(sat), _et(2026, 3, 13, 16, 0))

    def test_monday_premarket_intraday_and_after_close(self):
        premarket = _et(2026, 3, 16, 8, 30)
        intraday = _et(2026, 3, 16, 11, 0)
        after_close = _et(2026, 3, 16, 20, 0)

        self.assertFalse(is_us_equity_market_open(premarket))
        self.assertEqual(last_expected_session_close(premarket), _et(2026, 3, 13, 16, 0))

        self.assertTrue(is_us_equity_market_open(intraday))
        self.assertEqual(last_expected_session_close(intraday), _et(2026, 3, 13, 16, 0))

        self.assertFalse(is_us_equity_market_open(after_close))
        self.assertEqual(last_expected_session_close(after_close), _et(2026, 3, 16, 16, 0))

    def test_nyse_holidays_and_rule_7_2_new_years_saturday(self):
        # Memorial Day 2026 (lunes 25 mayo)
        memorial_day = _et(2026, 5, 25, 20, 0)
        self.assertFalse(is_us_equity_market_open(_et(2026, 5, 25, 11, 0)))
        self.assertEqual(last_expected_session_close(memorial_day), _et(2026, 5, 22, 16, 0))

        # Good Friday 2026 (viernes 3 abril)
        good_friday = _et(2026, 4, 3, 20, 0)
        self.assertEqual(last_expected_session_close(good_friday), _et(2026, 4, 2, 16, 0))

        # 4 de julio 2026 cae sábado -> festivo observado viernes 3 de julio
        july_observed = _et(2026, 7, 3, 20, 0)
        self.assertIn(date(2026, 7, 3), nyse_holidays_for_year(2026))
        self.assertNotIn(date(2026, 7, 3), nyse_early_closes_for_year(2026))
        self.assertEqual(last_expected_session_close(july_observed), _et(2026, 7, 2, 16, 0))

        # 1 de enero 2028 cae sábado -> NYSE abre el viernes 31 dic 2027 (regla 7.2)
        self.assertNotIn(date(2027, 12, 31), nyse_holidays_for_year(2027))

    def test_nyse_early_close_black_friday_and_simulated_calendar(self):
        # Black Friday 2026 (viernes 27 nov, cierre 13:00 EST; jueves 26 Acción de Gracias)
        self.assertTrue(is_us_equity_market_open(_et(2026, 11, 27, 12, 30)))
        self.assertFalse(is_us_equity_market_open(_et(2026, 11, 27, 13, 0)))
        self.assertEqual(
            last_expected_session_close(_et(2026, 11, 27, 14, 0)),
            _et(2026, 11, 27, 13, 0),
        )
        # Antes del cierre anticipado, el último cierre completado es el miércoles 25
        self.assertEqual(
            last_expected_session_close(_et(2026, 11, 27, 12, 0)),
            _et(2026, 11, 25, 16, 0),
        )

        # Calendario simulado: martes festivo y miércoles cierre anticipado
        sim_cal = USEquityCalendar(
            holidays=frozenset({date(2026, 3, 17)}),
            early_closes=frozenset({date(2026, 3, 18)}),
        )
        self.assertEqual(
            last_expected_session_close(_et(2026, 3, 17, 15, 0), calendar=sim_cal),
            _et(2026, 3, 16, 16, 0),
        )
        self.assertEqual(
            last_expected_session_close(_et(2026, 3, 18, 13, 30), calendar=sim_cal),
            _et(2026, 3, 18, 13, 0),
        )


class USEquityFreshnessEvaluationTests(unittest.TestCase):
    def test_friday_close_remains_ok_on_saturday_despite_cache_age(self):
        friday_capture = _et(2026, 3, 13, 16, 15).astimezone(timezone.utc)
        saturday = _et(2026, 3, 14, 12, 0).astimezone(timezone.utc)

        result = evaluate_us_equity_freshness(
            as_of="2026-03-13",
            observed_at=_et(2026, 3, 13, 16),
            captured_at=friday_capture,
            ttl_seconds=690,
            now=saturday,
        )
        self.assertEqual(result["status"], "OK")
        self.assertTrue(result["session_complete"])
        self.assertEqual(result["as_of"], "2026-03-13")
        self.assertGreater(result["age_seconds"], 60 * 60 * 19)

    def test_post_close_download_does_not_confirm_a_date_or_an_intraday_observation(self):
        now = _et(2026, 3, 13, 16, 10)
        for observed_at, expected in (
            (None, "UNKNOWN"),
            (_et(2026, 3, 13, 15, 55), "STALE"),
            (_et(2026, 3, 13, 16, 5), "UNKNOWN"),
            (_et(2026, 3, 13, 16, 15), "UNKNOWN"),
        ):
            with self.subTest(observed_at=observed_at):
                result = evaluate_us_equity_freshness(
                    as_of="2026-03-13", observed_at=observed_at, captured_at=now, now=now
                )
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["session_complete"])

    def test_default_calendar_known_exception_and_unverified_coverage(self):
        carter_mourning = evaluate_us_equity_freshness(
            as_of="2025-01-08", observed_at=_et(2025, 1, 8, 16),
            captured_at=_et(2025, 1, 8, 16, 12), now=_et(2025, 1, 9, 17)
        )
        self.assertEqual(carter_mourning["expected_session"], "2025-01-08")
        self.assertTrue(carter_mourning["session_complete"])

        outside = evaluate_us_equity_freshness(
            as_of="2029-01-02", observed_at=_et(2029, 1, 2, 16),
            captured_at=_et(2029, 1, 2, 16, 12), now=_et(2029, 1, 2, 17)
        )
        self.assertEqual(outside["status"], "UNKNOWN")
        self.assertIsNone(outside["expected_session"])
        self.assertFalse(outside["session_complete"])

    def test_friday_intraday_capture_is_stale_on_saturday(self):
        friday_intraday = _et(2026, 3, 13, 11, 0).astimezone(timezone.utc)
        saturday = _et(2026, 3, 14, 12, 0).astimezone(timezone.utc)

        result = evaluate_us_equity_freshness(
            as_of="2026-03-13",
            captured_at=friday_intraday,
            ttl_seconds=690,
            now=saturday,
        )
        self.assertEqual(result["status"], "STALE")
        self.assertFalse(result["session_complete"])

    def test_after_monday_close_friday_close_is_stale_even_when_just_downloaded(self):
        monday_evening = _et(2026, 3, 16, 20, 0).astimezone(timezone.utc)

        result = evaluate_us_equity_freshness(
            as_of="2026-03-13",
            captured_at=monday_evening,
            age_seconds=0,
            ttl_seconds=690,
            now=monday_evening,
        )
        self.assertEqual(result["status"], "STALE")
        self.assertEqual(result["age_seconds"], 0)
        self.assertEqual(result["as_of"], "2026-03-13")

    def test_holiday_keeps_previous_close_ok(self):
        sim_cal = USEquityCalendar(holidays=frozenset({date(2026, 3, 16)}))
        friday_capture = _et(2026, 3, 13, 16, 10).astimezone(timezone.utc)
        monday_holiday = _et(2026, 3, 16, 20, 0).astimezone(timezone.utc)

        result = evaluate_us_equity_freshness(
            as_of="2026-03-13",
            observed_at=_et(2026, 3, 13, 16),
            captured_at=friday_capture,
            ttl_seconds=690,
            now=monday_holiday,
            calendar=sim_cal,
        )
        self.assertEqual(result["status"], "OK")
        self.assertTrue(result["session_complete"])

    def test_early_close_rules_reject_prior_session_and_intraday_after_1300_et(self):
        black_friday_14 = _et(2026, 11, 27, 14, 0).astimezone(timezone.utc)

        wed_close_fresh_dl = evaluate_us_equity_freshness(
            as_of="2026-11-25",
            captured_at=black_friday_14,
            age_seconds=0,
            ttl_seconds=690,
            now=black_friday_14,
        )
        self.assertEqual(wed_close_fresh_dl["status"], "STALE")

        fri_intraday = evaluate_us_equity_freshness(
            as_of="2026-11-27",
            captured_at=_et(2026, 11, 27, 11, 0).astimezone(timezone.utc),
            ttl_seconds=690,
            now=black_friday_14,
        )
        self.assertEqual(fri_intraday["status"], "STALE")

        fri_after_early_close = evaluate_us_equity_freshness(
            as_of="2026-11-27",
            observed_at=_et(2026, 11, 27, 13),
            captured_at=_et(2026, 11, 27, 13, 10).astimezone(timezone.utc),
            ttl_seconds=690,
            now=black_friday_14,
        )
        self.assertEqual(fri_after_early_close["status"], "OK")
        self.assertTrue(fri_after_early_close["session_complete"])

    def test_configured_10min_interval_ttl_500s_ok_and_700s_stale(self):
        self.assertEqual(effective_fast_market_ttl_seconds(600), 690)
        self.assertEqual(effective_fast_market_ttl_seconds(60), 360)

        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        ok = evaluate_us_equity_freshness(
            as_of="2026-03-17",
            age_seconds=500,
            ttl_seconds=effective_fast_market_ttl_seconds(600),
            now=tue_open,
        )
        stale = evaluate_us_equity_freshness(
            as_of="2026-03-17",
            age_seconds=700,
            ttl_seconds=effective_fast_market_ttl_seconds(600),
            now=tue_open,
        )
        self.assertEqual(ok["status"], "OK")
        self.assertEqual(stale["status"], "STALE")

    def test_missing_or_invalid_observation_date_is_never_ok(self):
        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        for bad_as_of in (None, "", "sin-fecha", "2099-01-01"):
            live_res = evaluate_us_equity_freshness(
                as_of=bad_as_of,
                age_seconds=0,
                ttl_seconds=690,
                now=tue_open,
            )
            self.assertNotEqual(live_res["status"], "OK")
            self.assertEqual(live_res["status"], "UNKNOWN")

        old_res = evaluate_us_equity_freshness(
            as_of=None,
            age_seconds=86400,
            ttl_seconds=690,
            now=tue_open,
        )
        self.assertEqual(old_res["status"], "STALE")

        ttl_no_date = evaluate_ttl_series_freshness(as_of=None, age_seconds=0, ttl_seconds=690)
        self.assertEqual(ttl_no_date["status"], "UNKNOWN")


class MarketIngestionFreshnessIntegrationTests(unittest.TestCase):
    def _run_fetch(
        self,
        *,
        fast: dict,
        slow: dict | None = None,
        rotation: dict | None = None,
        refresh: bool = False,
        manual: bool = False,
        now: datetime,
        calendar: USEquityCalendar | None = None,
        yf_side_effect=None,
        refresh_interval: int = 600,
    ):
        slow = slow if slow is not None else {
            "schema_version": CACHE_SCHEMA_VERSION,
            "_cache_age_seconds": 100,
            "M2_Change_Pct": 1.2,
            "PE_Trailing": 22.0,
        }
        rotation = rotation if rotation is not None else {
            "schema_version": CACHE_SCHEMA_VERSION,
            "_cache_age_seconds": 100,
            "RotationCompanies": {"AAPL": {"price": 210.0}},
        }

        def load_tier(path, **_kwargs):
            if path == FAST_MARKET_CACHE_FILE:
                return dict(fast)
            if path == ROTATION_MARKET_CACHE_FILE:
                return dict(rotation)
            if path == SLOW_MACRO_CACHE_FILE:
                return dict(slow)
            return {}

        with patch("data_ingestion._load_market_cache", return_value={}):
            with patch("data_ingestion._load_tier_cache", side_effect=load_tier):
                with patch("data_ingestion._yf_download", side_effect=yf_side_effect) as yf_mock:
                    with patch("data_ingestion._yf_download_batches", return_value=None):
                        with patch("data_ingestion._fetch_sp500_pe"):
                            with patch("data_ingestion._fetch_siblis_forward_pe"):
                                with patch("data_ingestion._save_market_cache"):
                                    with patch("data_ingestion._save_tier_cache"):
                                        with patch("user_settings.get_setting", return_value=refresh_interval):
                                            data = fetch_market_data(
                                                refresh=refresh,
                                                manual=manual,
                                                now=now,
                                                calendar=calendar,
                                            )
        return data, yf_mock

    def test_configured_10min_interval_in_fast_cache_and_fetch(self):
        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        fast_500 = _complete_fast_cache(as_of="2026-03-17", age_seconds=500)
        fast_700 = _complete_fast_cache(as_of="2026-03-17", age_seconds=700)

        with patch("user_settings.get_setting", return_value=600):
            self.assertTrue(_fast_cache_usable(fast_500, now=tue_open))
            self.assertFalse(_fast_cache_usable(fast_700, now=tue_open))

        data_500, _ = self._run_fetch(fast=fast_500, refresh=False, now=tue_open, refresh_interval=600)
        data_700, _ = self._run_fetch(fast=fast_700, refresh=False, now=tue_open, refresh_interval=600)

        self.assertEqual(data_500["Freshness"]["market"]["status"], "OK")
        self.assertEqual(data_500["Freshness"]["market"]["ttl_seconds"], 690)
        self.assertEqual(data_700["Freshness"]["market"]["status"], "STALE")
        self.assertEqual(data_700["Freshness"]["market"]["ttl_seconds"], 690)
        # Macro y empresas mantienen sus TTL propios sin tocar
        self.assertEqual(data_500["Freshness"]["macro"]["ttl_seconds"], SLOW_MACRO_CACHE_TTL_SECONDS)
        self.assertEqual(data_500["Freshness"]["companies"]["ttl_seconds"], ROTATION_MARKET_CACHE_TTL_SECONDS)

    def test_saturday_applies_us_calendar_only_to_us_equities_not_forex_gold_or_macro(self):
        friday_close_capture = _et(2026, 3, 13, 16, 15).astimezone(timezone.utc).isoformat(timespec="seconds")
        saturday = _et(2026, 3, 14, 12, 0).astimezone(timezone.utc)
        fast = _complete_fast_cache(
            as_of="2026-03-13",
            captured_at=friday_close_capture,
            age_seconds=None,
            observed_at=_et(2026, 3, 13, 16),
        )
        slow_20h = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "_cache_age_seconds": 60 * 60 * 20,
            "M2_Change_Pct": 1.2,
            "PE_Trailing": 22.0,
        }

        data, yf_mock = self._run_fetch(fast=fast, slow=slow_20h, refresh=False, now=saturday)
        yf_mock.assert_not_called()

        # Bolsa EE. UU. vigente con cierre del viernes
        self.assertEqual(data["Freshness"]["market"]["status"], "OK")
        self.assertEqual(data["Freshness"]["market"]["as_of"], "2026-03-13")
        self.assertEqual(data["DataQuality"]["VIX"]["status"], "OK")
        self.assertEqual(data["DataQuality"]["Assets.SPY"]["status"], "OK")
        self.assertEqual(data["DataQuality"]["Assets.QQQ"]["status"], "OK")

        # Divisas, oro y macro NO heredan la exención del calendario bursátil US
        self.assertEqual(data["DataQuality"]["Forex.EURUSD"]["status"], "STALE")
        self.assertEqual(data["DataQuality"]["Assets.GLD"]["status"], "STALE")
        self.assertEqual(data["Freshness"]["macro"]["status"], "STALE")

    def test_recent_download_with_old_friday_close_after_monday_close_is_stale(self):
        monday_20 = _et(2026, 3, 16, 20, 0).astimezone(timezone.utc)
        old_idx = pd.date_range("2026-02-20", "2026-03-13", freq="B")

        def stale_yf(tickers):
            return _make_yf_frame(list(tickers), old_idx)

        fast = _complete_fast_cache(as_of="2026-03-13", age_seconds=60 * 60 * 75)
        data, yf_mock = self._run_fetch(
            fast=fast,
            refresh=True,
            manual=True,
            now=monday_20,
            yf_side_effect=stale_yf,
        )
        yf_mock.assert_called_once()
        # Descargado ahora mismo (age=0), pero la sesión sigue siendo el viernes -> STALE
        self.assertEqual(data["Freshness"]["market"]["age_seconds"], 0)
        self.assertEqual(data["Freshness"]["market"]["as_of"], "2026-03-13")
        self.assertEqual(data["Freshness"]["market"]["status"], "STALE")
        self.assertEqual(data["DataQuality"]["VIX"]["status"], "STALE")
        self.assertEqual(data["DataQuality"]["Assets.SPY"]["status"], "STALE")

    def test_live_download_without_observation_dates_is_unknown_never_ok(self):
        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)

        def undated_yf(tickers):
            return _make_yf_frame(list(tickers), pd.RangeIndex(0, 25))

        fast = _complete_fast_cache(as_of=None, age_seconds=10)
        data, _ = self._run_fetch(
            fast=fast,
            refresh=True,
            manual=True,
            now=tue_open,
            yf_side_effect=undated_yf,
        )
        self.assertEqual(data["Freshness"]["market"]["status"], "UNKNOWN")
        self.assertEqual(data["DataQuality"]["VIX"]["status"], "UNKNOWN")
        self.assertEqual(data["DataQuality"]["Assets.SPY"]["status"], "UNKNOWN")
        self.assertEqual(data["DataQuality"]["Forex.EURUSD"]["status"], "UNKNOWN")
        self.assertEqual(data["DataQuality"]["Assets.GLD"]["status"], "UNKNOWN")

    def test_automatic_refresh_skips_us_equities_when_closed_but_manual_refresh_remains_available(self):
        friday_capture = _et(2026, 3, 13, 16, 15).astimezone(timezone.utc).isoformat(timespec="seconds")
        saturday = _et(2026, 3, 14, 12, 0).astimezone(timezone.utc)
        idx = pd.date_range("2026-02-20", "2026-03-13", freq="B")
        requested_auto: list[list[str]] = []
        requested_manual: list[list[str]] = []

        def auto_yf(tickers):
            requested_auto.append(list(tickers))
            return _make_yf_frame(list(tickers), idx)

        def manual_yf(tickers):
            requested_manual.append(list(tickers))
            return _make_yf_frame(list(tickers), idx)

        fast = _complete_fast_cache(
            as_of="2026-03-13", captured_at=friday_capture, age_seconds=None,
            observed_at=_et(2026, 3, 13, 16),
        )

        data_auto, _ = self._run_fetch(
            fast=fast,
            refresh=True,
            manual=False,
            now=saturday,
            yf_side_effect=auto_yf,
        )
        self.assertEqual(len(requested_auto), 1)
        self.assertNotIn("SPY", requested_auto[0])
        self.assertNotIn("QQQ", requested_auto[0])
        self.assertNotIn("^VIX", requested_auto[0])
        # Divisas y oro sí se consultan porque el calendario US no se extiende a ellos
        self.assertIn("EURUSD=X", requested_auto[0])
        self.assertIn("GLD", requested_auto[0])
        self.assertEqual(data_auto["Assets"]["SPY"]["price"], 500.0)
        self.assertEqual(data_auto["Freshness"]["market"]["status"], "OK")
        self.assertEqual(data_auto["Freshness"]["market"]["as_of"], "2026-03-13")
        # La edad de mercado conserva la captura del viernes (no se rejuvenece por FX/oro)
        self.assertGreater(data_auto["Freshness"]["market"]["age_seconds"], 60 * 60 * 19)

        data_manual, _ = self._run_fetch(
            fast=fast,
            refresh=True,
            manual=True,
            now=saturday,
            yf_side_effect=manual_yf,
        )
        self.assertEqual(len(requested_manual), 1)
        self.assertIn("SPY", requested_manual[0])
        self.assertIn("QQQ", requested_manual[0])
        self.assertIn("^VIX", requested_manual[0])
        self.assertIn("EURUSD=X", requested_manual[0])
        self.assertIn("GLD", requested_manual[0])
        # La petición manual descarga todo, pero la vela diaria no confirma el cierre.
        self.assertEqual(data_manual["Freshness"]["market"]["status"], "UNKNOWN")
        self.assertEqual(data_manual["Freshness"]["market"]["age_seconds"], 0)

    def test_missing_or_intraday_qqq_prevents_skipping_the_automatic_download(self):
        friday_close = _et(2026, 3, 13, 16)
        for missing in (True, False):
            with self.subTest(missing=missing):
                fast = _complete_fast_cache(
                    captured_at=_et(2026, 3, 13, 16, 15).isoformat(),
                    age_seconds=None, observed_at=friday_close,
                )
                if missing:
                    fast["Assets"].pop("QQQ")
                else:
                    fast["Series_CapturedAt"] = {"Assets.QQQ": _et(2026, 3, 13, 15, 40).isoformat()}
                    fast["Series_ObservedAt"]["Assets.QQQ"] = _et(2026, 3, 13, 15, 35).isoformat()
                data, calls = self._run_fetch(
                    fast=fast, refresh=True, now=_et(2026, 3, 14, 12),
                    yf_side_effect=lambda _tickers: None,
                )
                self.assertEqual(data["Freshness"]["market"]["status"], "MISSING" if missing else "STALE")
                self.assertIn("QQQ", calls.call_args.args[0])

    def test_download_preserves_observation_time_and_rejects_a_partial_close(self):
        def fetch_at(hour, minute):
            idx = pd.DatetimeIndex([
                _et(2026, 3, 12, 16), _et(2026, 3, 13, hour, minute)
            ])
            data, _ = self._run_fetch(
                fast=_complete_fast_cache(), refresh=True, manual=True,
                now=_et(2026, 3, 13, 16, 10),
                yf_side_effect=lambda tickers: _make_yf_frame(list(tickers), idx),
            )
            return data

        partial = fetch_at(15, 55)
        self.assertEqual(partial["Freshness"]["market"]["status"], "STALE")
        self.assertEqual(partial["Series_ObservedAt"]["Assets.QQQ"], _et(2026, 3, 13, 15, 55).isoformat())
        self.assertEqual(fetch_at(16, 0)["Freshness"]["market"]["status"], "OK")

    def test_mismatched_core_us_equity_sessions_use_conservative_oldest_date(self):
        monday_20 = _et(2026, 3, 16, 20, 0).astimezone(timezone.utc)
        mon_capture = _et(2026, 3, 16, 16, 15).astimezone(timezone.utc).isoformat(timespec="seconds")
        fast = _complete_fast_cache(
            as_of="2026-03-16",
            captured_at=mon_capture,
            age_seconds=None,
            series_as_of={
                "VIX": "2026-03-13",  # rezagado al viernes
                "Assets.SPY": "2026-03-16",
                "Assets.QQQ": "2026-03-16",
                "Assets.GLD": "2026-03-16",
                "Forex.EURUSD": "2026-03-16",
            },
        )
        data, _ = self._run_fetch(fast=fast, refresh=False, now=monday_20)
        self.assertEqual(data["Freshness"]["market"]["as_of"], "2026-03-13")
        self.assertEqual(data["Freshness"]["market"]["status"], "STALE")

    def test_market_as_of_does_not_leak_into_macro_freshness(self):
        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        fast = _complete_fast_cache(as_of="2026-03-17", age_seconds=120)
        slow = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "_cache_age_seconds": 100,
            "M2_Change_Pct": 1.2,
            "CPI_AsOf": "2026-02-01",
        }
        data, _ = self._run_fetch(fast=fast, slow=slow, refresh=False, now=tue_open)
        self.assertEqual(data["Freshness"]["market"]["as_of"], "2026-03-17")
        self.assertEqual(data["Freshness"]["macro"]["as_of"], "2026-02-01")

    def test_sparklines_fallback_allows_legacy_fast_cache_without_market_as_of_key(self):
        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        legacy_fast = _complete_fast_cache(as_of=None, age_seconds=120)
        legacy_fast["PriceSparklines"] = {
            "VIX": [{"date": "2026-03-17", "value": 16.5}],
            "SPY": [{"date": "2026-03-17", "value": 500.0}],
            "QQQ": [{"date": "2026-03-17", "value": 430.0}],
        }
        data, _ = self._run_fetch(fast=legacy_fast, refresh=False, now=tue_open)
        self.assertEqual(data["Freshness"]["market"]["status"], "OK")
        self.assertEqual(data["Freshness"]["market"]["as_of"], "2026-03-17")

    def test_legacy_fast_cache_partial_fx_refresh_on_saturday_does_not_rejuvenate_us_capture(self):
        friday_capture = _et(2026, 3, 13, 16, 15).astimezone(timezone.utc).isoformat(timespec="seconds")
        saturday = _et(2026, 3, 14, 12, 0).astimezone(timezone.utc)
        idx = pd.date_range("2026-02-20", "2026-03-13", freq="B")
        # Caché heredada sin Market_CapturedAt (solo captured_at de nivel superior)
        legacy_fast = _complete_fast_cache(
            as_of="2026-03-13", captured_at=friday_capture, age_seconds=None,
            observed_at=_et(2026, 3, 13, 16),
        )
        legacy_fast.pop("Market_CapturedAt", None)

        data, _ = self._run_fetch(
            fast=legacy_fast,
            refresh=True,
            manual=False,
            now=saturday,
            yf_side_effect=lambda tickers: _make_yf_frame(list(tickers), idx),
        )
        self.assertEqual(data["Market_CapturedAt"], friday_capture)
        self.assertEqual(data["Series_CapturedAt"]["Assets.SPY"], friday_capture)
        self.assertNotEqual(data["Series_CapturedAt"]["Forex.EURUSD"], friday_capture)
        self.assertGreater(data["Freshness"]["market"]["age_seconds"], 60 * 60 * 19)

    def test_partial_yfinance_failure_missing_core_us_does_not_rejuvenate_market_capture(self):
        friday_capture = _et(2026, 3, 13, 16, 15).astimezone(timezone.utc).isoformat(timespec="seconds")
        monday_20 = _et(2026, 3, 16, 20, 0).astimezone(timezone.utc)
        idx = pd.date_range("2026-02-20", "2026-03-16", freq="B")

        def fx_only_yf(_tickers):
            return _make_yf_frame(["EURUSD=X", "USDEUR=X", "GLD"], idx)

        fast = _complete_fast_cache(as_of="2026-03-13", captured_at=friday_capture, age_seconds=None)
        data, _ = self._run_fetch(
            fast=fast,
            refresh=True,
            manual=True,
            now=monday_20,
            yf_side_effect=fx_only_yf,
        )
        self.assertEqual(data["Market_CapturedAt"], friday_capture)
        self.assertNotEqual(data["Freshness"]["market"]["status"], "OK")


class RefreshModeForwardingTests(unittest.TestCase):
    def test_api_native_refresh_forwards_automatic_flag_and_defaults_to_manual(self):
        import web_dashboard

        seen: list[bool] = []

        def fake_get(*, force=False, export=False, attempt_id=None, automatic=False):
            seen.append(bool(automatic))
            return {"captured_at_utc": "2026-03-14T16:00:00+00:00"}

        with patch.object(web_dashboard.snapshot_service, "get", side_effect=fake_get):
            web_dashboard.api_native_refresh()
            web_dashboard.api_native_refresh(automatic=True)

        self.assertEqual(seen, [False, True])


class DecisionIntelligenceMarketFreshnessTests(unittest.TestCase):
    def test_unknown_market_session_warns_and_downgrades_confidence(self):
        layers = freshness_layers({
            "Freshness": {
                "market": {"label": "Mercado", "age_seconds": 0, "status": "UNKNOWN"},
                "macro": {"label": "Macro", "age_seconds": 120, "status": "OK"},
                "companies": {"label": "Empresas", "age_seconds": 120, "status": "OK"},
            }
        })
        self.assertEqual(layers["tone"], "warn")

        conf = refine_stance_confidence(
            {"confidence": "ALTA"},
            {
                "Freshness": {
                    "market": {"label": "Mercado", "age_seconds": 0, "status": "UNKNOWN"},
                }
            },
        )
        self.assertEqual(conf["level"], "MEDIA")
        self.assertTrue(any("sesión" in reason.lower() for reason in conf["reasons"]))

    def test_freshness_layers_shows_market_session_separate_from_download_age(self):
        layers = freshness_layers({
            "Freshness": {
                "market": {
                    "label": "Mercado",
                    "age_seconds": 72000,
                    "status": "OK",
                    "as_of": "2026-03-13",
                },
                "macro": {"label": "Macro", "age_seconds": 120, "status": "OK"},
                "companies": {"label": "Empresas", "age_seconds": 120, "status": "OK"},
            }
        })
        self.assertEqual(layers["tone"], "good")
        market = next(layer for layer in layers["layers"] if layer["id"] == "market")
        self.assertEqual(market["as_of"], "2026-03-13")
        self.assertIn("20 h", market["age_label"])
        self.assertIn("ses. 13 mar", market["age_label"])


if __name__ == "__main__":
    unittest.main()
