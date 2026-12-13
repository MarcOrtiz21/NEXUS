"""Pruebas TDD de Tanda 3C: validación macro (#4 M2 China/caducidad, #22 PER forward, #23 curva 10Y-2Y)."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from data_ingestion import (
    CACHE_SCHEMA_VERSION,
    CADENCE_MAX_OBSERVATION_AGE_DAYS,
    FAST_MARKET_CACHE_FILE,
    MAX_OBSERVATION_AGE_DAYS,
    PE_FORWARD_MAX_AGE_DAYS,
    ROTATION_MARKET_CACHE_FILE,
    SLOW_MACRO_CACHE_FILE,
    SLOW_CACHE_KEYS,
    _apply_cache_fallback,
    _apply_tier_cache,
    _compute_yield_curve_spread,
    _enforce_macro_observation_freshness,
    _extract_tier_payload,
    _observation_age_exceeds_limit,
    _parse_siblis_forward_pe_rows,
    fetch_market_data,
)
from decision_engine import DecisionEngine
from decision_intelligence import data_quality_summary, detect_market_anomalies
from logic_engine import LogicEngine, MarketStatus


NY_TZ = ZoneInfo("America/New_York")
NO_CALENDAR_EVENT = {
    "event_imminent": False,
    "should_block_signals": False,
    "events": [],
    "events_detail": [],
    "source": "test",
    "confidence": "HIGH",
}


def _et(year: int, month: int, day: int, hour: int = 11, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=NY_TZ).astimezone(timezone.utc)


def _complete_fast(as_of: str = "2026-03-17") -> dict:
    return {
        "schema_version": CACHE_SCHEMA_VERSION,
        "_cache_age_seconds": 60,
        "VIX": 16.0,
        "US10Y": 4.80,
        "Correlation_Proxy": 0.15,
        "Series_AsOf": {"VIX": as_of, "Assets.SPY": as_of, "Assets.QQQ": as_of},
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


class MacroCadenceAndChinaM2Tests(unittest.TestCase):
    def test_cadence_boundaries_match_spec(self):
        self.assertEqual(CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"], 7)
        self.assertEqual(CADENCE_MAX_OBSERVATION_AGE_DAYS["weekly"], 21)
        self.assertEqual(CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], 75)
        self.assertEqual(CADENCE_MAX_OBSERVATION_AGE_DAYS["quarterly"], 150)

        ref = date(2026, 6, 15)
        for cadence, limit in (("daily", 7), ("weekly", 21), ("monthly", 75), ("quarterly", 150)):
            at_limit = date.fromordinal(ref.toordinal() - limit).isoformat()
            over_limit = date.fromordinal(ref.toordinal() - limit - 1).isoformat()
            self.assertFalse(
                _observation_age_exceeds_limit(at_limit, limit, today=ref),
                f"{cadence} en el límite ({limit}d) debe seguir vigente",
            )
            self.assertTrue(
                _observation_age_exceeds_limit(over_limit, limit, today=ref),
                f"{cadence} por encima del límite ({limit + 1}d) debe caducar",
            )

    @patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT)
    def test_china_m2_2019_observation_becomes_none_discontinued_and_emits_no_alert(self, _mock_cal):
        now = _et(2026, 3, 17, 11, 0)
        china_2019 = [
            {"date": f"2019-{m:02d}-01", "value": 190.0 + m}
            for m in range(8, 0, -1)
        ] + [
            {"date": f"2018-{m:02d}-01", "value": 175.0 + m}
            for m in range(12, 0, -1)
        ]

        def fake_fred(series_id: str, limit: int = 12):
            if series_id == "MYAGM2CNM189N":
                return china_2019
            if series_id == "DGS10":
                return [{"date": "2026-03-16", "value": 4.30}]
            if series_id == "DGS2":
                return [{"date": "2026-03-16", "value": 4.05}]
            return None

        fast = _complete_fast("2026-03-17")
        rotation = {"schema_version": CACHE_SCHEMA_VERSION, "_cache_age_seconds": 60, "RotationCompanies": {"AAPL": {"price": 210.0}}}

        def load_tier(path):
            if path == FAST_MARKET_CACHE_FILE:
                return dict(fast)
            if path == ROTATION_MARKET_CACHE_FILE:
                return dict(rotation)
            return None

        with patch("data_ingestion.FRED_API_KEY", "test-key"), \
             patch("data_ingestion._load_market_cache", return_value={}), \
             patch("data_ingestion._load_tier_cache", side_effect=load_tier), \
             patch("data_ingestion._yf_download", return_value=None), \
             patch("data_ingestion._yf_download_batches", return_value=None), \
             patch("data_ingestion._fetch_sp500_pe", return_value={"PE_Trailing": None, "PE_Forward": None}), \
             patch("data_ingestion._fetch_siblis_forward_pe", return_value={"PE_Forward": None, "PE_Forward_Date": None, "PE_Forward_Source": None, "PE_Forward_Percentile": None}), \
             patch("data_ingestion._fetch_fred_series", side_effect=fake_fred), \
             patch("data_ingestion.fetch_gold_cot_history", return_value=[]), \
             patch("data_ingestion.fetch_official_gold_demand", return_value={}), \
             patch("data_ingestion.fetch_gld_holdings", return_value=[]), \
             patch("data_ingestion.fetch_gold_revision_diagnostics", return_value={}), \
             patch("data_ingestion._save_market_cache"), \
             patch("data_ingestion._save_tier_cache"):
            data = fetch_market_data(refresh=True, now=now)

        self.assertIsNone(data["China_M2_YoY_Pct"])
        q = data["DataQuality"]["China_M2_YoY_Pct"]
        self.assertEqual(q["status"], "DISCONTINUED")
        self.assertEqual(q["as_of"], "2019-08-01")
        self.assertIn("última observación 2019-08-01", q["detail"])
        self.assertIn("sin fuente vigente", q["detail"].lower())

        # Sin alerta de liquidez China en LogicEngine
        _status, alerts = LogicEngine(data, headlines=[]).evaluate()
        self.assertFalse(any("LIQUIDEZ CHINA" in alert for alert in alerts))

    def test_cached_obsolete_china_m2_and_cpi_are_cleared_and_not_neutral(self):
        now = _et(2026, 3, 17, 11, 0)
        data = {
            "VIX": 15.0,
            "US10Y": 4.1,
            "Correlation_Proxy": 0.15,
            "M2_Change_Pct": 0.5,
            "M2_AsOf": "2025-10-01",  # > 75 días -> DISCONTINUED
            "CPI_YoY_Pct": 2.1,
            "CPI_AsOf": "2025-11-01",  # > 75 días -> DISCONTINUED
            "China_M2_YoY_Pct": 8.2,
            "China_M2_AsOf": "2019-08-01",
            "US2Y": 4.0,
            "US2Y_AsOf": "2026-03-01",  # > 7 días -> DISCONTINUED
            "Assets": {
                "SPY": {"price": 500.0},
                "QQQ": {"price": 430.0},
                "TLT": {"price": 92.0},
                "GLD": {"price": 240.0},
                "UUP": {"price": 28.0},
            },
            "DataQuality": {},
        }
        _enforce_macro_observation_freshness(data, now=now)

        self.assertIsNone(data["China_M2_YoY_Pct"])
        self.assertIsNone(data["M2_Change_Pct"])
        self.assertIsNone(data["CPI_YoY_Pct"])
        self.assertIsNone(data["US2Y"])
        self.assertEqual(data["DataQuality"]["China_M2_YoY_Pct"]["status"], "DISCONTINUED")
        self.assertEqual(data["DataQuality"]["M2_Change_Pct"]["status"], "DISCONTINUED")
        self.assertEqual(data["DataQuality"]["CPI_YoY_Pct"]["status"], "DISCONTINUED")
        self.assertEqual(data["DataQuality"]["US2Y"]["status"], "DISCONTINUED")
        self.assertIn("última observación 2019-08-01", data["DataQuality"]["China_M2_YoY_Pct"]["detail"])

        # Ningún dato caducado/inválido se convierte en 0 ni en señal neutral (p. ej. M2 estable +2 o IPC 0% +8)
        dec_discontinued = DecisionEngine(data, MarketStatus.HEALTHY, []).evaluate()
        clean_without_macro = {
            "VIX": 15.0,
            "US10Y": 4.1,
            "Correlation_Proxy": 0.15,
            "Assets": data["Assets"],
        }
        dec_missing = DecisionEngine(clean_without_macro, MarketStatus.HEALTHY, []).evaluate()
        self.assertEqual(dec_discontinued.score, dec_missing.score)
        self.assertNotIn("liquidez M2", dec_discontinued.rationale)
        self.assertNotIn("inflación", dec_discontinued.rationale)

    def test_boundary_in_max_observation_age_days_keeps_fresh_and_clears_expired(self):
        now = _et(2026, 3, 17, 11, 0)
        # US2Y diaria (7d): 2026-03-10 = 7d exactos -> OK; CPI mensual (75d): 2026-01-01 = 75d -> OK
        at_boundary = {
            "US2Y": 4.05,
            "US2Y_AsOf": "2026-03-10",
            "CPI_YoY_Pct": 2.7,
            "CPI_AsOf": "2026-01-01",
            "DataQuality": {
                "US2Y": {"source": "FRED:DGS2", "status": "OK", "as_of": "2026-03-10"},
                "CPI_YoY_Pct": {"source": "FRED:CPIAUCSL", "status": "OK", "as_of": "2026-01-01"},
            },
        }
        _enforce_macro_observation_freshness(at_boundary, now=now)
        self.assertEqual(at_boundary["US2Y"], 4.05)
        self.assertEqual(at_boundary["CPI_YoY_Pct"], 2.7)
        self.assertEqual(at_boundary["DataQuality"]["US2Y"]["status"], "OK")
        self.assertEqual(at_boundary["DataQuality"]["CPI_YoY_Pct"]["status"], "OK")

        # 1 día más allá del tope -> None + DISCONTINUED
        over_boundary = {
            "US2Y": 4.05,
            "US2Y_AsOf": "2026-03-09",  # 8d > 7d
            "CPI_YoY_Pct": 2.7,
            "CPI_AsOf": "2025-12-31",  # 76d > 75d
            "DataQuality": {},
        }
        _enforce_macro_observation_freshness(over_boundary, now=now)
        self.assertIsNone(over_boundary["US2Y"])
        self.assertIsNone(over_boundary["CPI_YoY_Pct"])
        self.assertEqual(over_boundary["DataQuality"]["US2Y"]["status"], "DISCONTINUED")
        self.assertEqual(over_boundary["DataQuality"]["CPI_YoY_Pct"]["status"], "DISCONTINUED")
        self.assertIn("US2Y", MAX_OBSERVATION_AGE_DAYS)


class ForwardPEValidationTests(unittest.TestCase):
    @patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT)
    def test_only_dated_current_forward_pe_affects_score_and_alerts(self, _mock_cal):
        baseline = _complete_fast()
        baseline_decision = DecisionEngine(baseline, MarketStatus.HEALTHY, []).evaluate()
        for obs_date, expected_status in ((None, "UNKNOWN"), ("2026-01-30", "STALE"), ("2026-01-31", "OK")):
            with self.subTest(obs_date=obs_date):
                data = {
                    **baseline, "PE_Forward": 39.0, "PE_Forward_Date": obs_date,
                    "PE_Forward_Source": "Siblis USA Large Cap proxy", "PE_Forward_Percentile": 95.0,
                }
                _enforce_macro_observation_freshness(data, now=_et(2026, 3, 17))
                self.assertEqual(data["PE_Forward"], 39.0)
                self.assertEqual(data["DataQuality"]["PE_Forward"]["status"], expected_status)
                decision = DecisionEngine(data, MarketStatus.HEALTHY, []).evaluate()
                _, alerts = LogicEngine(data, headlines=[]).evaluate()
                if expected_status == "OK":
                    self.assertLess(decision.score, baseline_decision.score)
                    self.assertTrue(any("PER FORWARD ELEVADO" in a for a in alerts))
                    self.assertTrue(any("PER FORWARD CARO" in a for a in alerts))
                else:
                    self.assertEqual(decision.score, baseline_decision.score)
                    self.assertNotIn("PER forward", decision.inputs_used)
                    self.assertFalse(any("PER FORWARD" in a for a in alerts))

    def test_fallback_keeps_cached_readings_atomic_and_strips_yahoo_legacy_dates(self):
        legacy_slow = {
            "PE_Forward": 23.0, "PE_Forward_Source": "yfinance:SPY/IVV/VOO",
            "PE_Forward_Date": "2026-03-16", "captured_at": "2026-03-16T21:00:00+00:00",
        }
        general_cache = {
            "PE_Forward": 19.0, "PE_Forward_Source": "Siblis USA Large Cap proxy",
            "PE_Forward_Date": "2026-03-13", "PE_Forward_Percentile": 50.0,
        }
        data = {}
        _apply_tier_cache(data, legacy_slow, SLOW_CACHE_KEYS, stale=False)
        _apply_cache_fallback(data, general_cache)
        self.assertIsNone(data["PE_Forward_Percentile"])
        _enforce_macro_observation_freshness(data, now=_et(2026, 3, 17))
        self.assertEqual(data["PE_Forward"], 23.0)
        self.assertIsNone(data["PE_Forward_Date"])
        self.assertEqual(data["DataQuality"]["PE_Forward"]["status"], "UNKNOWN")
        self.assertNotIn("as_of", data["DataQuality"]["PE_Forward"])
        persisted = _extract_tier_payload(data, SLOW_CACHE_KEYS)
        self.assertEqual(
            persisted["DataQuality"]["PE_Forward"]["captured_at"], "2026-03-16T21:00:00+00:00"
        )
        self.assertNotIn("PE_Forward", data_quality_summary(data)["observations"])

        # Una caché general que solo tiene el percentil tampoco crea una lectura.
        orphan = {}
        _apply_cache_fallback(orphan, {"PE_Forward_Percentile": 50.0, "PE_Forward_Date": "2026-03-13"})
        self.assertNotIn("PE_Forward_Percentile", orphan)
        self.assertNotIn("PE_Forward_Date", orphan)

    def test_rejects_bad_percentiles_after_fallback_without_breaking_json(self):
        from web_dashboard import _snapshot_response

        for number, source, obs_date in (
            (float("nan"), "Siblis:USA/pe-forward", "2026-03-16"),
            (float("inf"), "Siblis:USA/pe-forward", "2026-03-16"),
            (-0.1, "Siblis:USA/pe-forward", "2026-03-16"),
            (100.1, "Siblis:USA/pe-forward", "2026-03-16"),
            (60.0, "other-vendor", "2026-03-16"),
            (60.0, "Siblis:USA/pe-forward", "2026-03-15"),
        ):
            with self.subTest(number=number, source=source, date=obs_date):
                data = {}
                _apply_cache_fallback(data, {
                    "PE_Forward": 23.0, "PE_Forward_Source": "Siblis USA Large Cap proxy",
                    "PE_Forward_Date": "2026-03-16", "PE_Forward_Percentile": number,
                    "DataQuality": {"PE_Forward_Percentile": {"source": source, "as_of": obs_date}},
                })
                _enforce_macro_observation_freshness(data, now=_et(2026, 3, 17))
                self.assertEqual(data["PE_Forward"], 23.0)
                self.assertEqual(data["DataQuality"]["PE_Forward_Percentile"]["status"], "INVALID")
                response = _snapshot_response(lambda: data)
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(json.loads(response.body)["PE_Forward_Percentile"])

    @patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT)
    def test_live_yahoo_is_undated_and_dated_siblis_wins_when_available(self, _mock_cal):
        now = _et(2026, 3, 17)
        legacy_market = {
            "PE_Forward": 19.0, "PE_Forward_Source": "Siblis USA Large Cap proxy",
            "PE_Forward_Date": "2026-03-13", "PE_Forward_Percentile": 50.0,
            "China_M2_YoY_Pct": 8.2,
        }
        fast = _complete_fast()
        rotation = {"schema_version": CACHE_SCHEMA_VERSION, "_cache_age_seconds": 60, "RotationCompanies": {"AAPL": {"price": 210.0}}}
        tiers = {FAST_MARKET_CACHE_FILE: fast, ROTATION_MARKET_CACHE_FILE: rotation}
        latest_siblis = _parse_siblis_forward_pe_rows(
            [{"trading_day (EOD)": "2026-03-16", "value": 21.4}], today=now.date()
        )
        with patch("data_ingestion.FRED_API_KEY", ""), \
             patch("data_ingestion._load_market_cache", return_value=legacy_market), \
             patch("data_ingestion._load_tier_cache", side_effect=tiers.get), \
             patch("data_ingestion._yf_download", return_value=None), \
             patch("data_ingestion._yf_download_batches", return_value=None), \
             patch("data_ingestion._fetch_sp500_pe", return_value={"PE_Trailing": 24.0, "PE_Forward": 23.0}), \
             patch("data_ingestion._fetch_siblis_forward_pe", side_effect=[{"status": "MISSING"}, latest_siblis]), \
             patch("data_ingestion.fetch_gold_cot_history", return_value=[]), \
             patch("data_ingestion.fetch_official_gold_demand", return_value={}), \
             patch("data_ingestion.fetch_gld_holdings", return_value=[]), \
             patch("data_ingestion.fetch_gold_revision_diagnostics", return_value={}), \
             patch("data_ingestion._save_market_cache"), \
             patch("data_ingestion._save_tier_cache"):
            yahoo = fetch_market_data(refresh=True, now=now)
            siblis = fetch_market_data(refresh=True, now=now)

        self.assertEqual(yahoo["PE_Forward"], 23.0)
        self.assertIsNone(yahoo["PE_Forward_Date"])
        self.assertIsNone(yahoo["PE_Forward_Percentile"])
        self.assertEqual(yahoo["DataQuality"]["PE_Forward"]["captured_at"], now.isoformat())
        self.assertEqual(yahoo["DataQuality"]["PE_Forward"]["status"], "UNKNOWN")
        self.assertIsNone(yahoo["China_M2_YoY_Pct"])
        self.assertEqual(yahoo["DataQuality"]["China_M2_YoY_Pct"]["status"], "INVALID")
        _, alerts = LogicEngine(yahoo, headlines=[]).evaluate()
        self.assertFalse(any("LIQUIDEZ CHINA" in a for a in alerts))
        self.assertEqual(siblis["PE_Forward"], 21.4)
        self.assertEqual(siblis["PE_Forward_Date"], "2026-03-16")
        self.assertEqual(siblis["PE_Forward_Percentile"], 100.0)
        self.assertEqual(siblis["DataQuality"]["PE_Forward"]["status"], "OK")

    def test_unordered_rows_pick_latest_parsed_date_and_ignore_future_or_invalid(self):
        today = date(2026, 3, 17)
        rows = [
            {"trading_day (EOD)": "2026-03-16", "value": 21.4},  # más reciente válida (NO está al final)
            {"trading_day (EOD)": "2026-01-10", "value": 18.0},
            {"trading_day (EOD)": "2026-04-30", "value": 99.0},  # fecha futura -> descartar
            {"trading_day (EOD)": "fecha-mala", "value": 25.0},  # fecha inválida -> descartar
            {"trading_day (EOD)": "2026-02-20", "value": 0.0},   # valor <= 0 -> descartar
            {"trading_day (EOD)": "2026-02-15", "value": 19.5},  # última en la lista, pero más antigua
        ]
        parsed = _parse_siblis_forward_pe_rows(rows, today=today)
        self.assertEqual(parsed["PE_Forward"], 21.4)
        self.assertEqual(parsed["PE_Forward_Date"], "2026-03-16")
        self.assertEqual(parsed["PE_Forward_Percentile"], 100.0)
        self.assertEqual(parsed["age_days"], 1)
        self.assertEqual(parsed["status"], "OK")

    def test_only_future_or_invalid_rows_leave_forward_pe_none_never_zero(self):
        today = date(2026, 3, 17)
        rows = [
            {"trading_day (EOD)": "2026-05-01", "value": 22.0},
            {"trading_day (EOD)": "2026-03-16", "value": -3.0},
            {"trading_day (EOD)": "invalida", "value": 20.0},
        ]
        parsed = _parse_siblis_forward_pe_rows(rows, today=today)
        self.assertIsNone(parsed["PE_Forward"])
        self.assertIsNone(parsed["PE_Forward_Date"])
        self.assertIsNone(parsed["PE_Forward_Percentile"])
        self.assertEqual(parsed["status"], "INVALID")

    def test_forward_pe_60_days_old_is_marked_stale_with_age_and_exposed_in_quality_summary(self):
        self.assertEqual(PE_FORWARD_MAX_AGE_DAYS, 45)
        today = date(2026, 3, 17)
        rows = [
            {"trading_day (EOD)": "2025-11-15", "value": 19.0},
            {"trading_day (EOD)": "2026-01-16", "value": 22.3},  # 60 días exactos
        ]
        parsed = _parse_siblis_forward_pe_rows(rows, today=today)
        self.assertEqual(parsed["PE_Forward"], 22.3)
        self.assertEqual(parsed["PE_Forward_Date"], "2026-01-16")
        self.assertEqual(parsed["age_days"], 60)
        self.assertEqual(parsed["status"], "STALE")

        # Límite exacto: 45d OK, 46d STALE
        at_45 = _parse_siblis_forward_pe_rows(
            [{"trading_day (EOD)": "2026-01-31", "value": 21.0}],
            today=today,
        )
        at_46 = _parse_siblis_forward_pe_rows(
            [{"trading_day (EOD)": "2026-01-30", "value": 21.0}],
            today=today,
        )
        self.assertEqual(at_45["status"], "OK")
        self.assertEqual(at_46["status"], "STALE")

        # En caché también se detecta STALE y se expone fecha y estado en data_quality_summary
        data = {
            "PE_Forward": 22.3,
            "PE_Forward_Date": "2026-01-16",
            "PE_Forward_Percentile": 85.0,
            "DataQuality": {
                "PE_Forward": {"source": "Siblis:USA/pe-forward", "status": "OK"},
            },
        }
        _enforce_macro_observation_freshness(data, now=_et(2026, 3, 17, 11, 0))
        self.assertEqual(data["PE_Forward"], 22.3)
        self.assertEqual(data["DataQuality"]["PE_Forward"]["status"], "STALE")
        self.assertEqual(data["DataQuality"]["PE_Forward"]["as_of"], "2026-01-16")
        self.assertIn("60 d", data["DataQuality"]["PE_Forward"]["detail"])

        summary = data_quality_summary(data)
        self.assertEqual(summary["observations"]["PE_Forward"], "2026-01-16")
        self.assertEqual(summary["statuses"]["PE_Forward"], "STALE")


class YieldCurveAlignmentTests(unittest.TestCase):
    def test_same_session_fred_dgs10_and_dgs2_compute_spread_without_using_tnx(self):
        today = date(2026, 3, 17)
        dgs10 = [{"date": "2026-03-16", "value": 4.30}, {"date": "2026-03-13", "value": 4.25}]
        dgs2 = [{"date": "2026-03-16", "value": 4.10}, {"date": "2026-03-13", "value": 4.05}]

        res = _compute_yield_curve_spread(dgs10, dgs2, today=today)
        self.assertEqual(res["spread"], 0.20)
        self.assertEqual(res["as_of"], "2026-03-16")
        self.assertEqual(res["status"], "OK")

    def test_different_dates_without_common_session_return_none_with_reason(self):
        today = date(2026, 3, 17)
        dgs10 = [{"date": "2026-03-16", "value": 4.30}]
        dgs2 = [{"date": "2026-03-13", "value": 4.00}]

        res = _compute_yield_curve_spread(dgs10, dgs2, today=today)
        self.assertIsNone(res["spread"])
        self.assertNotEqual(res["spread"], 0.0)
        self.assertEqual(res["status"], "MISSING")
        self.assertIn("desalinead", res["detail"].lower())

    def test_gap_over_three_days_returns_none_even_with_older_overlap(self):
        today = date(2026, 3, 17)
        dgs10 = [{"date": "2026-03-16", "value": 4.30}, {"date": "2026-03-10", "value": 4.20}]
        dgs2 = [{"date": "2026-03-10", "value": 4.00}]  # 6 días de desfase entre últimas observaciones

        res = _compute_yield_curve_spread(dgs10, dgs2, today=today)
        self.assertIsNone(res["spread"])
        self.assertEqual(res["status"], "MISSING")
        self.assertIn("desalinead", res["detail"].lower())

    def test_small_lag_within_three_days_aligns_on_exact_common_session(self):
        today = date(2026, 3, 17)
        dgs10 = [{"date": "2026-03-16", "value": 4.50}, {"date": "2026-03-13", "value": 4.22}]
        dgs2 = [{"date": "2026-03-13", "value": 4.00}]  # 3 días, sesión común 2026-03-13

        res = _compute_yield_curve_spread(dgs10, dgs2, today=today)
        # Usa 4.22 - 4.00 (misma sesión 2026-03-13), jamás 4.50 - 4.00
        self.assertEqual(res["spread"], 0.22)
        self.assertEqual(res["as_of"], "2026-03-13")
        self.assertEqual(res["status"], "OK")

    def test_aligned_but_expired_curve_is_discontinued_and_none(self):
        today = date(2026, 3, 17)
        dgs10 = [{"date": "2026-03-01", "value": 4.30}]  # 16 días > 7 días
        dgs2 = [{"date": "2026-03-01", "value": 4.50}]

        res = _compute_yield_curve_spread(dgs10, dgs2, today=today)
        self.assertIsNone(res["spread"])
        self.assertEqual(res["status"], "DISCONTINUED")
        self.assertEqual(res["as_of"], "2026-03-01")

    def _fetch_dated_rates(self, tnx):
        now = _et(2026, 3, 17, 11, 0)
        fast = _complete_fast("2026-03-17")
        fast["US10Y"] = tnx
        rotation = {"schema_version": CACHE_SCHEMA_VERSION, "_cache_age_seconds": 60, "RotationCompanies": {"AAPL": {"price": 210.0}}}

        def load_tier(path):
            if path == FAST_MARKET_CACHE_FILE:
                return dict(fast)
            if path == ROTATION_MARKET_CACHE_FILE:
                return dict(rotation)
            return None

        def fake_fred(series_id: str, limit: int = 12):
            if series_id == "DGS10":
                return [{"date": "2026-03-16", "value": 4.30}]
            if series_id == "DGS2":
                return [{"date": "2026-03-13", "value": 4.00}]
            return None

        with patch("data_ingestion.FRED_API_KEY", "test-key"), \
             patch("data_ingestion._load_market_cache", return_value={}), \
             patch("data_ingestion._load_tier_cache", side_effect=load_tier), \
             patch("data_ingestion._yf_download", return_value=None), \
             patch("data_ingestion._yf_download_batches", return_value=None), \
             patch("data_ingestion._fetch_sp500_pe", return_value={"PE_Trailing": None, "PE_Forward": None}), \
             patch("data_ingestion._fetch_siblis_forward_pe", return_value={"PE_Forward": None, "PE_Forward_Date": None, "PE_Forward_Source": None, "PE_Forward_Percentile": None}), \
             patch("data_ingestion._fetch_fred_series", side_effect=fake_fred), \
             patch("data_ingestion.fetch_gold_cot_history", return_value=[]), \
             patch("data_ingestion.fetch_official_gold_demand", return_value={}), \
             patch("data_ingestion.fetch_gld_holdings", return_value=[]), \
             patch("data_ingestion.fetch_gold_revision_diagnostics", return_value={}), \
             patch("data_ingestion._save_market_cache"), \
             patch("data_ingestion._save_tier_cache"):
            return fetch_market_data(refresh=True, now=now)

    def test_fetch_exposes_daily_reference_only_when_tnx_absent(self):
        data = self._fetch_dated_rates(None)
        self.assertIsNone(data["US10Y"])
        self.assertIsNone(data["Yield_Curve_Spread"])
        ref = data["DailyReferences"][0]
        self.assertEqual((ref["series_id"], ref["observed_date"], ref["value"]), ("DGS10", "2026-03-16", 4.30))
        self.assertTrue(ref["reference_only"])

    @patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT)
    def test_fetch_keeps_tnx_intraday_and_leaves_spread_none_when_fred_dates_mismatch(self, _mock_cal):
        data = self._fetch_dated_rates(4.80)
        self.assertNotIn("DailyReferences", data)

        # ^TNX se mantiene como nivel intradía; el diferencial queda None con motivo
        self.assertEqual(data["US10Y"], 4.80)
        self.assertIsNone(data["Yield_Curve_Spread"])
        self.assertEqual(data["DataQuality"]["Yield_Curve_Spread"]["status"], "MISSING")
        self.assertIn("desalinead", data["DataQuality"]["Yield_Curve_Spread"]["detail"].lower())

        # None nunca se interpreta como 0.0 (que dispararía CURVA PLANA < 0.5) ni como anomalía
        status, alerts = LogicEngine(data, headlines=[]).evaluate()
        self.assertEqual(status, MarketStatus.HEALTHY)
        self.assertFalse(any("CURVA" in alert for alert in alerts))
        self.assertFalse(any(item["label"] == "Curva 10Y–2Y" for item in detect_market_anomalies(data)))

    def test_exact_zero_spread_on_same_session_is_valid_not_missing(self):
        today = date(2026, 3, 17)
        dgs10 = [{"date": "2026-03-16", "value": 4.10}]
        dgs2 = [{"date": "2026-03-16", "value": 4.10}]

        res = _compute_yield_curve_spread(dgs10, dgs2, today=today)
        self.assertEqual(res["spread"], 0.0)
        self.assertEqual(res["as_of"], "2026-03-16")
        self.assertEqual(res["status"], "OK")

    def test_legacy_cached_spread_without_common_session_date_is_cleared(self):
        now = _et(2026, 3, 17, 11, 0)
        data = {
            "US10Y": 4.50,
            "US2Y": 4.00,
            "US2Y_AsOf": "2026-03-16",
            "Yield_Curve_Spread": 0.50,  # caché heredada ^TNX - DGS2 sin Yield_Curve_AsOf
            "Yield_Curve_AsOf": None,
            "DataQuality": {},
        }
        _enforce_macro_observation_freshness(data, now=now)
        self.assertIsNone(data["Yield_Curve_Spread"])
        self.assertEqual(data["DataQuality"]["Yield_Curve_Spread"]["status"], "MISSING")

    def test_future_dates_in_macro_and_forward_pe_cache_are_rejected_and_not_scored(self):
        now = _et(2026, 3, 17, 11, 0)
        data = {
            "VIX": 15.0,
            "US10Y": 4.1,
            "Correlation_Proxy": 0.15,
            "CPI_YoY_Pct": 1.8,
            "CPI_AsOf": "2026-04-15",  # futura
            "PE_Forward": 16.0,
            "PE_Forward_Date": "2026-05-01",  # futura
            "PE_Forward_Percentile": 20.0,
            "Assets": _complete_fast("2026-03-17")["Assets"],
            "DataQuality": {},
        }
        _enforce_macro_observation_freshness(data, now=now)
        self.assertIsNone(data["CPI_YoY_Pct"])
        self.assertIsNone(data["PE_Forward"])
        self.assertIsNone(data["PE_Forward_Percentile"])
        self.assertIsNone(data["PE_Forward_Date"])
        self.assertEqual(data["DataQuality"]["CPI_YoY_Pct"]["status"], "INVALID")
        self.assertEqual(data["DataQuality"]["PE_Forward"]["status"], "INVALID")

        # Ningún dato inválido suma puntos ni dispara alertas
        dec = DecisionEngine(data, MarketStatus.HEALTHY, []).evaluate()
        baseline = DecisionEngine(
            {"VIX": 15.0, "US10Y": 4.1, "Correlation_Proxy": 0.15, "Assets": data["Assets"]},
            MarketStatus.HEALTHY,
            [],
        ).evaluate()
        self.assertEqual(dec.score, baseline.score)

    def test_cached_read_keeps_china_m2_discontinued_and_excludes_it_from_macro_as_of(self):
        now = _et(2026, 3, 17, 11, 0)
        fast = _complete_fast("2026-03-17")
        rotation = {"schema_version": CACHE_SCHEMA_VERSION, "_cache_age_seconds": 60, "RotationCompanies": {"AAPL": {"price": 210.0}}}
        # Tras una primera ejecución, slow_macro.json conserva China_M2_AsOf sin valor
        slow = {
            "schema_version": CACHE_SCHEMA_VERSION,
            "_cache_age_seconds": 60,
            "China_M2_AsOf": "2019-08-01",
            "CPI_YoY_Pct": 2.4,
            "CPI_AsOf": "2026-02-01",
        }
        # Incluso si market_data.json heredado tuviera el valor de 2019, no debe resucitarlo
        legacy_market = {"China_M2_YoY_Pct": 8.2, "China_M2_AsOf": "2019-08-01"}

        def load_tier(path):
            if path == FAST_MARKET_CACHE_FILE:
                return dict(fast)
            if path == ROTATION_MARKET_CACHE_FILE:
                return dict(rotation)
            if path == SLOW_MACRO_CACHE_FILE:
                return dict(slow)
            return None

        with patch("data_ingestion._load_market_cache", return_value=legacy_market), \
             patch("data_ingestion._load_tier_cache", side_effect=load_tier), \
             patch("data_ingestion._yf_download", return_value=None), \
             patch("data_ingestion._save_market_cache"), \
             patch("data_ingestion._save_tier_cache"):
            data = fetch_market_data(refresh=False, now=now)

        self.assertIsNone(data["China_M2_YoY_Pct"])
        self.assertEqual(data["DataQuality"]["China_M2_YoY_Pct"]["status"], "DISCONTINUED")
        self.assertEqual(data["Freshness"]["macro"]["as_of"], "2026-02-01")
        summary = data_quality_summary(data)
        self.assertEqual(summary["statuses"]["China_M2_YoY_Pct"], "DISCONTINUED")
        self.assertEqual(summary["observations"]["China_M2_YoY_Pct"], "2019-08-01")

    def test_fetch_does_not_resurrect_misaligned_spread_or_invalid_pe_from_market_cache(self):
        now = _et(2026, 3, 17, 11, 0)
        fast = _complete_fast("2026-03-17")
        rotation = {"schema_version": CACHE_SCHEMA_VERSION, "_cache_age_seconds": 60, "RotationCompanies": {"AAPL": {"price": 210.0}}}
        legacy_market = {
            "Yield_Curve_Spread": 0.45,
            "Yield_Curve_AsOf": "2026-03-16",
            "PE_Forward": 20.5,
            "PE_Forward_Date": "2026-03-15",
        }

        def load_tier(path):
            if path == FAST_MARKET_CACHE_FILE:
                return dict(fast)
            if path == ROTATION_MARKET_CACHE_FILE:
                return dict(rotation)
            return None

        def fake_fred(series_id: str, limit: int = 12):
            if series_id == "DGS10":
                return [{"date": "2026-03-16", "value": 4.30}]
            if series_id == "DGS2":
                return [{"date": "2026-03-10", "value": 4.00}]  # 6d desalineado
            return None

        with patch("data_ingestion.FRED_API_KEY", "test-key"), \
             patch("data_ingestion._load_market_cache", return_value=legacy_market), \
             patch("data_ingestion._load_tier_cache", side_effect=load_tier), \
             patch("data_ingestion._yf_download", return_value=None), \
             patch("data_ingestion._yf_download_batches", return_value=None), \
             patch("data_ingestion._fetch_sp500_pe", return_value={"PE_Trailing": None, "PE_Forward": None}), \
             patch("data_ingestion._fetch_siblis_forward_pe", return_value={
                 "PE_Forward": None, "PE_Forward_Date": None, "PE_Forward_Source": None,
                 "PE_Forward_Percentile": None, "status": "INVALID", "detail": "solo fechas futuras",
             }), \
             patch("data_ingestion._fetch_fred_series", side_effect=fake_fred), \
             patch("data_ingestion.fetch_gold_cot_history", return_value=[]), \
             patch("data_ingestion.fetch_official_gold_demand", return_value={}), \
             patch("data_ingestion.fetch_gld_holdings", return_value=[]), \
             patch("data_ingestion.fetch_gold_revision_diagnostics", return_value={}), \
             patch("data_ingestion._save_market_cache"), \
             patch("data_ingestion._save_tier_cache"):
            data = fetch_market_data(refresh=True, now=now)

        self.assertIsNone(data["Yield_Curve_Spread"])
        self.assertEqual(data["DataQuality"]["Yield_Curve_Spread"]["status"], "MISSING")
        self.assertIn("desalinead", data["DataQuality"]["Yield_Curve_Spread"]["detail"].lower())
        self.assertIsNone(data["PE_Forward"])
        self.assertEqual(data["DataQuality"]["PE_Forward"]["status"], "INVALID")

    @patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT)
    def test_engines_ignore_discontinued_or_invalid_values_even_if_numeric_remains(self, _mock_cal):
        data = {
            "VIX": 15.0,
            "US10Y": 4.1,
            "Correlation_Proxy": 0.15,
            "China_M2_YoY_Pct": 9.5,
            "Yield_Curve_Spread": -0.5,
            "M2_Change_Pct": 5.0,
            "CPI_YoY_Pct": 1.5,
            "Assets": _complete_fast("2026-03-17")["Assets"],
            "DataQuality": {
                "China_M2_YoY_Pct": {"status": "DISCONTINUED"},
                "Yield_Curve_Spread": {"status": "INVALID"},
                "M2_Change_Pct": {"status": "DISCONTINUED"},
                "CPI_YoY_Pct": {"status": "INVALID"},
            },
        }
        status, alerts = LogicEngine(data, headlines=[]).evaluate()
        self.assertEqual(status, MarketStatus.HEALTHY)
        self.assertFalse(any("LIQUIDEZ CHINA" in a or "CURVA" in a or "M2:" in a or "INFLACIÓN" in a for a in alerts))

        dec = DecisionEngine(data, status, alerts).evaluate()
        clean = DecisionEngine(
            {"VIX": 15.0, "US10Y": 4.1, "Correlation_Proxy": 0.15, "Assets": data["Assets"]},
            MarketStatus.HEALTHY,
            [],
        ).evaluate()
        self.assertEqual(dec.score, clean.score)


if __name__ == "__main__":
    unittest.main()
