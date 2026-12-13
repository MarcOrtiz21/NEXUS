"""Pruebas TDD de Tanda 3B: datos caducados y permiso operativo (#6, #30)."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from decision_engine import DecisionEngine
from decision_intelligence import (
    apply_stance_confidence,
    build_fx_gold_plan,
    build_session_plan,
    fx_gold_operational_alignment,
    operational_allows_entry,
    rotation_operational_alignment,
)
from logic_engine import LogicEngine, MarketStatus
from history import export_decision_snapshot
from market_calendar import (
    NY_TZ,
    UNVERIFIED_MARKET_REASON,
    assess_market_staleness,
    elapsed_trading_sessions_since,
    trading_sessions_lag,
)
from native_api import _block_banner, build_native_snapshot
from paper_trading import update_paper_portfolio
from signal_track_record import _summarize_horizon


NO_CALENDAR_EVENT = {
    "event_imminent": False,
    "should_block_signals": False,
    "events": [],
    "events_detail": [],
    "source": "test",
    "confidence": "HIGH",
}

BLOCKING_CALENDAR_EVENT = {
    "event_imminent": True,
    "should_block_signals": True,
    "block_hours": 6,
    "time_quality": "oficial",
    "events": ["CPI · evento en 2h"],
    "next_event": {
        "title": "CPI · evento",
        "when_utc": "2026-11-06T16:00:00+00:00",
        "hours_until": 2.0,
        "blocks_signals": True,
        "source": "fred_release",
    },
    "events_detail": [{
        "title": "CPI · evento",
        "when_utc": "2026-11-06T16:00:00+00:00",
        "hours_until": 2.0,
        "blocks_signals": True,
        "source": "fred_release",
    }],
    "warning_events": [],
    "source": "fred_release",
    "confidence": "HIGH",
}


def _et(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=NY_TZ)


def _asset(price=100.0, ma20=95.0, ma50=90.0, ma200=85.0, mom1=3.0, mom3=8.0, vol=14.0):
    return {
        "price": price,
        "ma20": ma20,
        "ma50": ma50,
        "ma200": ma200,
        "momentum_1m": mom1,
        "momentum_3m": mom3,
        "volatility_20d": vol,
    }


def _buy_market_data(*, market_freshness: dict, as_of_now: datetime) -> dict:
    return {
        "_as_of": as_of_now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "VIX": 14.0,
        "US10Y": 3.8,
        "Correlation_Proxy": 0.12,
        "PE_Forward": 17.0,
        "PE_Trailing": 24.0,
        "M2_Change_Pct": 1.8,
        "CPI_YoY_Pct": 2.6,
        "Assets": {
            "SPY": _asset(),
            "QQQ": _asset(price=120.0, ma20=112.0, ma50=108.0, ma200=100.0),
            "TLT": _asset(),
            "GLD": _asset(),
            "UUP": _asset(),
        },
        "Forex": {"EURUSD": _asset(price=1.12, ma20=1.10, ma50=1.09, ma200=1.08, mom1=1.5, mom3=3.0, vol=7.0)},
        "Freshness": {
            "market": market_freshness,
            "macro": {"label": "Macro", "age_seconds": 120, "status": "OK"},
            "companies": {"label": "Empresas", "age_seconds": 120, "status": "OK"},
        },
    }


class MarketStalenessCalendarTests(unittest.TestCase):
    def test_trading_sessions_lag_ignores_weekends_and_nyse_holidays(self):
        # Viernes -> sábado/domingo = 0 sesiones
        self.assertEqual(trading_sessions_lag(date(2026, 3, 13), date(2026, 3, 13)), 0)
        # Viernes -> lunes = 1 sesión
        self.assertEqual(trading_sessions_lag(date(2026, 3, 13), date(2026, 3, 16)), 1)
        # Viernes -> martes = 2 sesiones (> 1 -> caducado)
        self.assertEqual(trading_sessions_lag(date(2026, 3, 13), date(2026, 3, 17)), 2)
        # Memorial Day lunes 25 mayo 2026: viernes 22 -> martes 26 = solo 1 sesión (no penaliza puente)
        self.assertEqual(trading_sessions_lag(date(2026, 5, 22), date(2026, 5, 26)), 1)
        # Viernes 22 -> miércoles 27 = 2 sesiones
        self.assertEqual(trading_sessions_lag(date(2026, 5, 22), date(2026, 5, 27)), 2)
        # 16 días naturales (20 oct -> 6 nov 2026)
        self.assertGreaterEqual(trading_sessions_lag(date(2026, 10, 20), date(2026, 11, 6)), 10)

    def test_elapsed_sessions_ignores_weekend_and_catches_five_days(self):
        fri_close = _et(2026, 3, 13, 16, 15).astimezone(timezone.utc)
        sat_noon = _et(2026, 3, 14, 12, 0).astimezone(timezone.utc)
        self.assertEqual(elapsed_trading_sessions_since(fri_close, sat_noon), 0)

        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        five_days_ago = datetime.fromtimestamp(tue_open.timestamp() - 5 * 86400, tz=timezone.utc)
        self.assertGreater(elapsed_trading_sessions_since(five_days_ago, tue_open), 1)

    def test_weekend_and_one_session_lag_are_not_multi_session_stale(self):
        sat = _et(2026, 3, 14, 12, 0).astimezone(timezone.utc)
        sat_data = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "UNKNOWN", "as_of": "2026-03-13", "age_seconds": 72000},
            as_of_now=sat,
        )
        self.assertFalse(assess_market_staleness(sat_data, now=sat)["is_stale"])

        mon_evening = _et(2026, 3, 16, 20, 0).astimezone(timezone.utc)
        mon_data = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "STALE", "as_of": "2026-03-13", "age_seconds": 0},
            as_of_now=mon_evening,
        )
        # 1 sesión de retraso todavía no supera el umbral de >1 sesión
        self.assertFalse(assess_market_staleness(mon_data, now=mon_evening)["is_stale"])

    def test_two_sessions_lag_is_stale_even_if_downloaded_now(self):
        tue_evening = _et(2026, 3, 17, 20, 0).astimezone(timezone.utc)
        stale_recent_dl = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "STALE", "as_of": "2026-03-13", "age_seconds": 0},
            as_of_now=tue_evening,
        )
        res = assess_market_staleness(stale_recent_dl, now=tue_evening)
        self.assertTrue(res["is_stale"])
        self.assertEqual(res["stale_since"], "2026-03-13")
        self.assertEqual(res["reason"], "stale_data")
        self.assertEqual(res["lag_sessions"], 2)

    def test_legacy_five_day_cache_without_as_of_derives_stale_since_from_age(self):
        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        legacy = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "STALE", "age_seconds": 5 * 86400},
            as_of_now=tue_open,
        )
        res = assess_market_staleness(legacy, now=tue_open)
        self.assertTrue(res["is_stale"])
        self.assertEqual(res["stale_since"], "2026-03-12")
        self.assertEqual(res["reason"], "stale_data")

    def test_undated_five_day_old_qqq_is_not_masked_by_fresh_vix_and_spy(self):
        tue_open = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        mixed = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "STALE", "as_of": None, "age_seconds": 5 * 86400},
            as_of_now=tue_open,
        )
        mixed["Series_AsOf"] = {"VIX": "2026-03-17", "Assets.SPY": "2026-03-17", "Assets.QQQ": None}
        res = assess_market_staleness(mixed, now=tue_open)
        self.assertTrue(res["is_stale"])
        self.assertEqual(res["stale_since"], "2026-03-12")
        self.assertEqual(res["reason"], "stale_data")

    def test_friday_intraday_capture_does_not_count_friday_twice(self):
        friday = _et(2026, 3, 13, 15, 55)
        monday = _et(2026, 3, 16, 11)
        age = monday.timestamp() - friday.timestamp()
        data = _buy_market_data(
            market_freshness={"status": "STALE", "as_of": "2026-03-13", "age_seconds": age},
            as_of_now=monday,
        )
        self.assertEqual(elapsed_trading_sessions_since(friday, monday), 1)
        result = assess_market_staleness(data)
        self.assertEqual(result["lag_sessions"], 1)
        self.assertFalse(result["is_stale"])
        self.assertIsNone(result["reason"])
        with patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT):
            status, alerts = LogicEngine(data, headlines=[]).evaluate()
        self.assertTrue(DecisionEngine(data, status, alerts).evaluate().actionable)

    def test_undated_series_use_own_capture_not_the_oldest_of_other_series(self):
        monday = _et(2026, 3, 16, 11)
        old_capture = _et(2026, 3, 12, 16)
        data = _buy_market_data(
            market_freshness={
                "status": "UNKNOWN",
                "age_seconds": monday.timestamp() - old_capture.timestamp(),
            },
            as_of_now=monday,
        )
        data["Series_AsOf"] = {"VIX": "2026-03-16", "Assets.SPY": "2026-03-16", "Assets.QQQ": None}
        data["Series_CapturedAt"] = {
            "VIX": old_capture.isoformat(), "Assets.SPY": monday.isoformat(), "Assets.QQQ": monday.isoformat()
        }
        result = assess_market_staleness(data)
        self.assertEqual(result["lag_sessions"], 0)
        self.assertFalse(result["is_stale"])
        self.assertEqual(result["reason"], UNVERIFIED_MARKET_REASON)


class StaleOperationalPermissionTests(unittest.TestCase):
    @patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT)
    def test_observation_date_cannot_authorize_trading_if_invalid_or_unverifiable(self, _mock_cal):
        now = _et(2026, 3, 17, 11)
        for market, series in (
            ({"status": "UNKNOWN", "as_of": "2026-03-18", "age_seconds": 0}, {}),
            ({"status": "OK", "as_of": "fecha inválida", "age_seconds": 0}, {}),
            ({"status": "UNKNOWN", "as_of": "2026-03-17", "age_seconds": 0}, {}),
            ({"status": "OK", "as_of": "2026-03-17", "age_seconds": 0},
             {"VIX": "2026-03-17", "Assets.SPY": "2026-03-17", "Assets.QQQ": "2026-03-18"}),
        ):
            with self.subTest(market=market, series=series):
                data = _buy_market_data(market_freshness=market, as_of_now=now)
                data["Series_AsOf"] = series
                logic = LogicEngine(data, headlines=[])
                status, alerts = logic.evaluate()
                decision = DecisionEngine(data, status, alerts).evaluate()
                self.assertEqual(status, MarketStatus.UNKNOWN)
                self.assertEqual(logic.status_reason, UNVERIFIED_MARKET_REASON)
                self.assertFalse(decision.actionable)
                self.assertIsNone(decision.stale_since)
                self.assertIn("sin confirmar", decision.operational_pause_reason)
                plan = build_session_plan(decision.to_dict(), NO_CALENDAR_EVENT, {}, {})
                self.assertFalse(plan["allows_entry"])
                self.assertIn("sin confirmar", plan["verdict"])

    def test_market_outside_verified_calendar_is_not_actionable(self):
        data = _buy_market_data(
            market_freshness={"status": "OK", "as_of": "2029-01-03", "age_seconds": 10},
            as_of_now=_et(2029, 1, 3, 11),
        )
        self.assertEqual(assess_market_staleness(data)["reason"], UNVERIFIED_MARKET_REASON)
        self.assertFalse(DecisionEngine(data, MarketStatus.HEALTHY, []).evaluate().actionable)

    def test_no_operability_is_exported_but_does_not_rebalance_or_enter_track_record(self):
        data = _buy_market_data(
            market_freshness={"status": "STALE", "as_of": "2026-03-13", "age_seconds": 0},
            as_of_now=_et(2026, 3, 17, 11),
        )
        decision = DecisionEngine(data, MarketStatus.UNKNOWN, []).evaluate()
        self.assertFalse(decision.actionable)
        self.assertEqual(decision.macro_action, "COMPRAR")
        with TemporaryDirectory() as folder:
            jsonl = Path(folder) / "decisions.jsonl"
            csv = Path(folder) / "decisions.csv"
            with patch("history._now_utc_iso", return_value="2026-03-17T15:00:00+00:00"):
                with patch("paper_trading.update_paper_portfolio") as update:
                    result = export_decision_snapshot(data, decision, [], jsonl_path=jsonl, csv_path=csv)
            update.assert_not_called()
            self.assertNotIn("paper", result)
            record = json.loads(jsonl.read_text())
            self.assertTrue(csv.exists())
        self.assertIs(record["actionable"], False)
        self.assertEqual(record["stale_since"], "2026-03-13")
        with patch("paper_trading._load_portfolio") as load:
            self.assertEqual(update_paper_portfolio(decision, {"SPY": 100}), {})
            load.assert_not_called()

        future = {"captured_at": "2026-03-23T15:00:00+00:00", "prices": {"SPY": 105}}
        self.assertEqual(_summarize_horizon([record, future], 5)["sample_size"], 0)
        start = {"captured_at": "2026-03-12T15:00:00+00:00", "macro_action": "COMPRAR", "prices": {"SPY": 95}}
        self.assertEqual(_summarize_horizon([start, record], 5)["sample_size"], 0)
        self.assertEqual(_summarize_horizon([start, {**record, "actionable": True}], 5)["macro_buy_count"], 1)

    @patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT)
    def test_multi_day_stale_data_returns_unknown_and_blocks_entry_while_keeping_last_score(self, _mock_cal):
        nov_6 = _et(2026, 11, 6, 11, 0).astimezone(timezone.utc)
        data = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "STALE", "as_of": "2026-10-20", "age_seconds": 16 * 86400},
            as_of_now=nov_6,
        )

        logic = LogicEngine(data, headlines=[])
        status, alerts = logic.evaluate()
        decision = DecisionEngine(data, status, alerts, calendar=logic.calendar_result).evaluate()
        apply_stance_confidence(decision, data, logic.calendar_result)
        dec_dict = decision.to_dict()

        self.assertEqual(status, MarketStatus.UNKNOWN)
        self.assertEqual(logic.status_reason, "stale_data")
        self.assertTrue(any("caducad" in a.lower() for a in alerts))

        # Conserva el último cálculo macro/score, pero sin permiso operativo
        self.assertGreaterEqual(decision.score, 75)
        self.assertEqual(decision.macro_action, "COMPRAR")
        self.assertFalse(decision.actionable)
        self.assertEqual(decision.stale_since, "2026-10-20")
        self.assertEqual(decision.operational_action, "ESPERAR / NO ABRIR")
        self.assertEqual(decision.allocation["CASH"], 100)
        self.assertTrue(all(w == 0 for k, w in decision.allocation.items() if k != "CASH"))
        self.assertEqual(decision.confidence, "BAJA")
        self.assertIsNotNone(decision.operational_pause_reason)

        # La regla única operational_allows_entry propaga la denegación a todas las capas
        self.assertFalse(operational_allows_entry(dec_dict, logic.calendar_result))
        plan = build_session_plan(dec_dict, logic.calendar_result, {"action": "COMPRAR EURO"}, {"bias": "MIXTO"})
        self.assertFalse(plan["allows_entry"])
        self.assertEqual(plan["stance"], "ESPERAR")
        self.assertNotIn("si la operativa autorizara", plan["verdict"].lower())
        self.assertTrue(all(leg.get("open_weight") is None for leg in plan["legs"]))

        fx_plan = build_fx_gold_plan(dec_dict, logic.calendar_result, {"action": "COMPRAR EURO"}, {"bias": "MIXTO"})
        self.assertFalse(fx_plan["allows_entry"])
        self.assertEqual(fx_plan["stance"], "ESPERAR")

        rot_align = rotation_operational_alignment(
            dec_dict,
            {"themes": [{"ticker": "XLK", "theme": "Tech", "signal": "ENTRADA"}]},
            logic.calendar_result,
        )
        self.assertTrue(rot_align["conflict"])
        self.assertEqual(rot_align["stance"], "surveillance")

        fx_align = fx_gold_operational_alignment(
            dec_dict, logic.calendar_result, {"action": "COMPRAR EURO"}, {"bias": "MIXTO"}
        )
        self.assertTrue(fx_align["conflict"])

    @patch("logic_engine.check_macro_events", return_value=BLOCKING_CALENDAR_EVENT)
    def test_stale_data_and_calendar_block_keeps_calendar_reason_visible(self, _mock_cal):
        nov_6 = _et(2026, 11, 6, 11, 0).astimezone(timezone.utc)
        data = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "STALE", "as_of": "2026-10-20", "age_seconds": 16 * 86400},
            as_of_now=nov_6,
        )

        logic = LogicEngine(data, headlines=[])
        status, alerts = logic.evaluate()
        decision = DecisionEngine(data, status, alerts, calendar=logic.calendar_result).evaluate()
        dec_dict = decision.to_dict()

        self.assertEqual(status, MarketStatus.UNKNOWN)
        self.assertEqual(logic.status_reason, "stale_data")
        self.assertTrue(logic.calendar_result["should_block_signals"])
        self.assertTrue(any("CALENDARIO" in a for a in alerts))
        self.assertFalse(decision.actionable)
        self.assertEqual(decision.stale_since, "2026-10-20")
        self.assertIn("calendario", (decision.operational_pause_reason or "").lower())

        banner = _block_banner(logic.calendar_result, status.value, dec_dict)
        self.assertIsNotNone(banner)
        self.assertEqual(banner["severity"], "BLOCK")
        self.assertEqual(banner["event_title"], "CPI · evento")
        self.assertEqual(banner["block_hours"], 6)
        self.assertIn("CPI · evento", banner["guidance"])
        self.assertIn("caducad", banner["guidance"].lower())

        plan = build_session_plan(dec_dict, logic.calendar_result, {}, {})
        self.assertFalse(plan["allows_entry"])
        block_ctx = next(item for item in plan["context"] if item["label"] == "BLOQUEO")
        self.assertIn("Activo", block_ctx["value"])
        self.assertIn("calendario", plan["verdict"].lower())

    def test_stale_only_banner_does_not_fabricate_macro_event(self):
        banner = _block_banner(
            NO_CALENDAR_EVENT,
            "UNKNOWN",
            {
                "action": "ESPERAR / NO ABRIR",
                "operational_action": "ESPERAR / NO ABRIR",
                "operational_pause_reason": "Datos de mercado caducados (desde 20 oct)",
                "actionable": False,
                "stale_since": "2026-10-20",
            },
        )
        self.assertIsNotNone(banner)
        self.assertEqual(banner["severity"], "STALE")
        self.assertIsNone(banner["event_title"])
        self.assertIn("20 oct", banner["title"])

    def test_operational_allows_entry_denies_when_actionable_false_directly(self):
        self.assertFalse(
            operational_allows_entry(
                {"operational_action": "COMPRAR", "actionable": False, "operational_pause_reason": None},
                {"should_block": False},
            )
        )

    def test_missing_inputs_sets_actionable_false_without_stale_since(self):
        tue = _et(2026, 3, 17, 11, 0).astimezone(timezone.utc)
        data = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "OK", "as_of": "2026-03-17", "age_seconds": 60},
            as_of_now=tue,
        )
        data["Assets"]["QQQ"]["price"] = None
        decision = DecisionEngine(data, MarketStatus.UNKNOWN, []).evaluate()
        self.assertEqual(decision.action, "DATOS INSUFICIENTES")
        self.assertFalse(decision.actionable)
        self.assertIsNone(decision.stale_since)

    @patch("native_api.evaluate_session_track_record", return_value={})
    @patch("native_api.summarize_paper_trading", return_value={"benchmark_valid": True})
    @patch("native_api.load_history_period", return_value=[])
    @patch("native_api.load_history_jsonl", return_value=[])
    @patch("native_api.compare_to_prior", return_value={})
    @patch("native_api.summarize_history", return_value={})
    @patch("native_api.forex_bidirectional_rates", return_value={})
    @patch("native_api.forex_dual_perspective", return_value={})
    @patch("native_api.forex_signal", return_value={"action": "COMPRAR EURO"})
    @patch("native_api.analyze_news_items", return_value={})
    @patch("native_api.load_gold_backtest_report", return_value={"status": "NOT_RUN", "horizons": {}})
    @patch("native_api.gold_history_summary", return_value={"observations": 0, "predictions": 0, "settled_outcomes": 0})
    @patch("native_api.gold_change_summary", return_value=None)
    @patch("native_api.validation_summary", return_value={"status": "INSUFFICIENT_DATA", "sample_size": 0})
    @patch("native_api.update_experiment", return_value={"status": "NOT_REGISTERED", "score_enabled": False})
    @patch("native_api.build_snapshot")
    def test_native_api_exposes_actionable_and_stale_since(
        self,
        mock_build_snapshot,
        *_mocks,
    ):
        nov_6 = _et(2026, 11, 6, 11, 0).astimezone(timezone.utc)
        data = _buy_market_data(
            market_freshness={"label": "Mercado", "status": "STALE", "as_of": "2026-10-20", "age_seconds": 16 * 86400},
            as_of_now=nov_6,
        )
        with patch("logic_engine.check_macro_events", return_value=NO_CALENDAR_EVENT):
            logic = LogicEngine(data, headlines=[])
            status, alerts = logic.evaluate()
        decision = DecisionEngine(data, status, alerts, calendar=logic.calendar_result).evaluate()
        apply_stance_confidence(decision, data, logic.calendar_result)
        mock_build_snapshot.return_value = {
            "captured_at_utc": nov_6.isoformat(timespec="seconds"),
            "status_value": status.value,
            "alerts": alerts,
            "calendar": logic.calendar_result,
            "data": data,
            "decision_dict": decision.to_dict(),
            "rotation_dict": {"themes": []},
            "news_items": [],
        }
        payload = build_native_snapshot(export=False)
        self.assertEqual(payload["status"], "UNKNOWN")
        self.assertFalse(payload["decision"]["actionable"])
        self.assertEqual(payload["decision"]["stale_since"], "2026-10-20")
        self.assertFalse(payload["session_plan"]["allows_entry"])
        self.assertEqual(payload["block_banner"]["severity"], "STALE")
        self.assertTrue(all(leg.get("open_weight") is None for leg in payload["session_plan"]["legs"]))


if __name__ == "__main__":
    unittest.main()
