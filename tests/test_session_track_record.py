"""Informe por cierres SPY: estas pruebas no descargan cotizaciones."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from chart_series import ChartSeriesService
from market_calendar import DEFAULT_US_EQUITY_CALENDAR as NYSE
from signal_track_record import evaluate_session_track_record, evaluate_track_record, history_buy_scale


def row(stamp, action="COMPRAR", **kwargs):
    return {"captured_at": stamp, "macro_action": action, "operational_action": action,
            "prices": {"SPY": 9999}, "score": 65, **kwargs}


def series(prices, fetched_at="2026-12-10T23:00:00Z"):
    return {"fetched_at": fetched_at, "points": [{"date": key, "close": value} for key, value in prices.items()]}


def evaluate(rows, prices, now="2026-12-10T23:00:00Z", **kwargs):
    return evaluate_session_track_record(
        rows=rows, price_series=series(prices, fetched_at=now), now=datetime.fromisoformat(now),
        include_samples=True, **kwargs,
    )


class SessionTrackRecordTests(TestCase):
    def test_sixty_sessions_thirty_captures_each_and_no_row_limit(self):
        day = date(2026, 8, 3)
        rows, prices = [], {}
        while len(prices) < 60:
            close = NYSE.session_close(day)
            if close:
                prices[day.isoformat()] = 100 + len(prices)
                for minute in range(30):
                    stamp = (close - timedelta(minutes=30 - minute)).isoformat()
                    rows.append(row(stamp, action="COMPRAR" if minute == 28 else "ESPERAR",
                                    actionable=minute != 29))
            day += timedelta(days=1)
        now = datetime.combine(day, datetime.min.time(), timezone.utc)
        result = evaluate(list(reversed(rows)), prices, now.isoformat())
        self.assertEqual(result["window_days"], 180)
        self.assertEqual(result["forward_sessions"], 5)
        self.assertEqual(result["sample_size"], 55)
        self.assertEqual(result["independent_sample_size"], 11)
        self.assertEqual(result["pending_count"], 5)
        self.assertEqual(result["macro_buy_count"], 55)
        self.assertEqual(result["samples"][0]["spy_forward_return_pct"], 5)
        twenty = result["forward_horizons"]["20"]
        self.assertEqual((twenty["sample_size"], twenty["independent_sample_size"], twenty["pending_count"]),
                         (40, 2, 20))

    def test_first_applicable_close_after_early_close_and_weekend(self):
        # El viernes tras Acción de Gracias se cierra a las 13 ET. No se usa un cierre ya consumado.
        rows = [row("2026-11-27T17:59:59Z"), row("2026-11-27T18:00:00Z"),
                row("2026-11-29T11:00:00Z", action="ESPERAR"),
                row("2026-11-30T20:50:00Z", actionable=False)]
        prices = {"2026-11-27": 100, "2026-11-30": 101, "2026-12-04": 110, "2026-12-07": 98}
        result = evaluate(rows, prices)
        self.assertEqual(result["sample_size"], 2)
        first, second = result["samples"]
        self.assertEqual((first["entry_session"], first["target_session"]), ("2026-11-27", "2026-12-04"))
        self.assertEqual((second["entry_session"], second["target_session"]), ("2026-11-30", "2026-12-07"))
        self.assertEqual(second["captured_at"], rows[2]["captured_at"])
        self.assertTrue(second["defensive_correct"])
        self.assertEqual(result["independent_sample_size"], 1)

    def test_no_later_snapshot_required_and_no_filling_missing_close(self):
        rows = [row("2026-11-23T12:00:00Z")]
        prices = {"2026-11-23": 100, "2026-11-30": 999, "2026-12-02": 222}
        missing = evaluate(rows, prices)
        self.assertEqual(missing["sample_size"], 0)
        self.assertEqual(missing["pending_samples"][0]["reason"], "missing_target_close")
        self.assertEqual(missing["pending_samples"][0]["target_session"], "2026-12-01")
        prices["2026-12-01"] = 103
        settled = evaluate(rows, prices)
        self.assertEqual(settled["samples"][0]["spy_forward_return_pct"], 3.0)
        prices["2026-11-23"] = float("nan")
        self.assertEqual(evaluate(rows, prices)["pending_samples"][0]["reason"], "missing_entry_close")

    def test_no_intraday_close_and_no_future_capture_or_expired_signal(self):
        rows = [row("2026-11-23T13:00:00Z"), row("2026-12-10T15:00:00Z"),
                row("2026-02-13T15:00:00Z"), row("sin fecha"), row("2026-11-24T11:00:00Z", actionable=False)]
        prices = {"2026-11-23": 100, "2026-12-01": 101}
        early = evaluate(rows, prices, "2026-12-01T20:59:59Z")
        self.assertEqual(early["sample_size"], 0)
        self.assertEqual(early["pending_count"], 1)
        self.assertEqual(early["pending_samples"][0]["reason"], "not_mature")
        cached = evaluate_session_track_record(
            rows=rows, price_series=series(prices, "2026-12-01T20:59:59Z"),
            now=datetime.fromisoformat("2026-12-01T22:00:00Z"), include_samples=True,
        )
        self.assertEqual(cached["pending_samples"][0]["reason"], "missing_target_close")

    def test_summary_is_compact_and_does_not_change_live_calibration(self):
        rows = [row("2026-11-23T12:00:00Z")]
        prices = {"2026-11-23": 100, "2026-12-01": 90}
        now = datetime.fromisoformat("2026-12-10T23:00:00Z")
        summary = evaluate_session_track_record(rows=rows, price_series=series(prices), now=now)
        self.assertNotIn("samples", summary)
        self.assertNotIn("recent_samples", summary)
        self.assertNotIn("pending_samples", summary)
        self.assertTrue(all("samples" not in item for item in summary["forward_horizons"].values()))
        self.assertEqual(summary["sample_size"], 1)
        with patch("signal_track_record.load_history_jsonl", return_value=rows) as load:
            live = evaluate_track_record(forward_days=5, limit=80)
            load.assert_called_once_with(limit=80)
        self.assertEqual(live["sample_size"], 0)
        self.assertEqual(history_buy_scale(live, min_samples=1), (1.0, None))

    def test_snapshot_calibration_keeps_original_input_and_exposes_only_report(self):
        from utils import build_snapshot
        old = {"independent_macro_buy_count": 40, "independent_macro_buy_hit_rate_pct": 35.0}
        report = {"method": "spy_session_closes", "independent_macro_buy_count": 40,
                  "independent_macro_buy_hit_rate_pct": 100.0}
        self.enterContext(patch("data_ingestion.fetch_market_data", return_value={}))
        logic = self.enterContext(patch("logic_engine.LogicEngine")).return_value
        logic.evaluate.return_value = (logic.status, [])
        engine = self.enterContext(patch("decision_engine.DecisionEngine"))
        self.enterContext(patch("decision_intelligence.apply_stance_confidence"))
        self.enterContext(patch("rotation_engine.RotationEngine"))
        calibration = self.enterContext(patch("signal_track_record.evaluate_track_record", return_value=old))
        reporting = self.enterContext(patch("signal_track_record.evaluate_session_track_record", return_value=report))
        batch = [{"action": "MANTENER"}]
        self.enterContext(patch("history_view.load_history_jsonl", return_value=batch))
        snapshot = build_snapshot(use_news=False)
        calibration.assert_called_once_with(forward_days=5, limit=80, rows=batch)
        reporting.assert_called_once_with(rows=batch)
        self.assertEqual(engine.call_args.kwargs["history_scale"], 0.7)
        self.assertIs(snapshot["track_record"], report)

    def test_chart_cache_is_used_without_reading_a_snapshot_price(self):
        rows = [row("2026-11-23T12:00:00Z")]
        now = datetime.fromisoformat("2026-12-10T23:00:00Z")
        with TemporaryDirectory() as folder:
            service = ChartSeriesService(cache_dir=Path(folder))
            payload = {**series({"2026-11-23": 35, "2026-12-01": 42}),
                       "ticker": "SPY", "interval": "1d", "range": "1y"}
            service._save("SPY", "1d", "1y", payload)
            with patch("chart_series.chart_series_service", service), patch.object(service, "_refresh_in_background"):
                result = evaluate_session_track_record(rows=rows, now=now)
        self.assertEqual(result["macro_buy_avg_return_pct"], 20.0)
