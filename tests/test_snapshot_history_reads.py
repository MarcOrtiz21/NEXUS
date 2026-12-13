"""Contrato de lectura por construcción nativa. Todo el estado es temporal."""
import gzip
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import history
import history_view
import native_api
import signal_track_record
from decision_engine import DecisionResult


def corpus(count=580):
    start = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    return [
        {"captured_at": (start + timedelta(hours=6 * i)).isoformat(),
         "action": "COMPRAR", "score": 52, "allocation": {"SPY": 75, "CASH": 25},
         "prices": {"SPY": 100 + i}, "data_quality": {
             "RotationCompanies.TEST": {"status": "STALE", "detail": "legado"},
             "VIX": {"status": "OK"},
         }}
        for i in range(count)
    ]


class SnapshotHistoryReadTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "decisions.jsonl"
        self.records = corpus()
        self.path.write_text("".join(json.dumps(row) + "\n" for row in self.records))
        self.enterContext(patch("history_view.DECISIONS_HISTORY_JSONL", self.path))
        for module, name in (
            (native_api, "load_history_jsonl"), (native_api, "load_history_period"),
            (native_api, "summarize_history"), (signal_track_record, "load_history_jsonl"),
            (signal_track_record, "iter_history_jsonl"),
        ):
            self.enterContext(patch.object(module, name, partial(getattr(module, name), path=self.path)))
        self.enterContext(patch("history.export_decision_snapshot", partial(
            history.export_decision_snapshot, jsonl_path=self.path, csv_path=self.root / "decisions.csv"
        )))
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("sin red")))
        self.enterContext(patch("chart_series.chart_series_service.daily_for_report", return_value={}))
        self.enterContext(patch("risk_filters.sentiment._finbert_enabled", return_value=False))
        self.enterContext(patch("risk_filters.news_feed.fetch_news_items", return_value=[]))
        self.enterContext(patch("paper_trading.update_paper_portfolio", return_value={}))
        self.fetch = self.enterContext(patch("data_ingestion.fetch_market_data", return_value={
            "Assets": {"SPY": {"price": 710}}, "Forex": {}, "VIX": 17.0, "DataQuality": {},
        }))
        stamp = "2026-05-26T13:00:00Z"
        self.enterContext(patch("history._now_utc_iso", return_value=stamp))
        self.enterContext(patch("utils.now_utc_iso", return_value=stamp))
        dep = {
            "summarize_paper_trading": {}, "load_gold_backtest_report": {}, "gold_history_summary": {},
            "gold_change_summary": None, "validation_summary": {}, "update_experiment": {},
            "record_gold_snapshot": {}, "settle_predictions_from_prices": 0,
        }
        for name, value in dep.items():
            self.enterContext(patch.object(native_api, name, return_value=value))
        settings = {
            "refresh_interval_seconds": 600, "calendar_block_hours": 6, "calendar_blocks_signals": True,
            "sentiment_blocks_signals": True, "macos_notifications": False, "watchlist": [], "last_view": "overview",
        }
        self.enterContext(patch("native_api.get_setting", side_effect=settings.__getitem__))
        logic = SimpleNamespace(evaluate=lambda: (SimpleNamespace(value="HEALTHY"), []))
        self.enterContext(patch("logic_engine.LogicEngine", return_value=logic))
        decision = DecisionResult(
            action="MANTENER", operational_action="MANTENER", score=61, confidence="MEDIA",
            allocation={"CASH": 100}, favored_assets=["CASH"], asset_scores={},
            rationale="", inputs_used=[], missing_inputs=[],
        )
        self.decider = self.enterContext(patch("decision_engine.DecisionEngine"))
        self.decider.return_value.evaluate.return_value = decision
        rotation = SimpleNamespace(themes=[], to_dict=lambda: {"themes": []})
        self.enterContext(patch("rotation_engine.RotationEngine")).return_value.evaluate.return_value = rotation
        self.reads = []
        original_open = Path.open

        def traced_open(path, mode="r", *args, **kwargs):
            if path == self.path and mode.startswith("r"):
                self.reads.append(mode)
            return original_open(path, mode, *args, **kwargs)
        self.enterContext(patch.object(Path, "open", traced_open))

    def test_one_read_for_native_then_none_until_mtime_or_size_changes(self):
        result = native_api.build_native_snapshot()
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(result["history"]["source_count"], 120)
        for key in ("session_digest", "fx_digest"):
            self.assertEqual(result[key]["baseline_kind"], "last_saved")
            self.assertEqual(result[key]["baseline_captured_at"], self.records[-1]["captured_at"])
        self.assertEqual(result["history_periods"]["90d"]["source_count"], 361)
        self.assertEqual(result["history_periods"]["30d"]["source_count"], 121)
        self.assertEqual(result["history_periods"]["7d"]["source_count"], 29)
        self.assertEqual(result["history"]["latest"]["data_quality_counts"], {"STALE": 1, "OK": 1})
        native_api.build_native_snapshot()
        self.assertEqual(len(self.reads), 1)
        stat = self.path.stat()
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        native_api.build_native_snapshot()
        self.assertEqual(len(self.reads), 2)
        stat = self.path.stat()
        with self.path.open("a") as stream:
            stream.write(json.dumps({**self.records[-1], "score": 63}) + "\n")
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        changed = native_api.build_native_snapshot()
        self.assertEqual(len(self.reads), 3)
        self.assertEqual(changed["history"]["latest"]["score"], 63)

    def test_export_calibrates_before_append_then_uses_new_row_without_reread(self):
        with patch("signal_track_record.load_history_jsonl", return_value=self.records[-80:]):
            calibration = signal_track_record.evaluate_track_record(forward_days=5, limit=80)
        result = native_api.build_native_snapshot(export=True)
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(result["history"]["latest"]["score"], 61)
        self.assertEqual(result["history"]["latest"]["prices"]["SPY"], 710)
        self.assertEqual(result["history_periods"]["7d"]["latest"]["score"], 61)
        self.assertEqual(signal_track_record.history_buy_scale(calibration),
                         (self.decider.call_args.kwargs["history_scale"], self.decider.call_args.kwargs["history_reason"]))
        duplicate = native_api.build_native_snapshot(export=True)
        for key in ("session_digest", "fx_digest"):
            self.assertEqual(result[key]["baseline_kind"], "earlier_saved")
            self.assertEqual(result[key]["baseline_captured_at"], self.records[-1]["captured_at"])
            self.assertEqual(duplicate[key]["baseline_kind"], "last_saved")
            self.assertEqual(duplicate[key]["baseline_captured_at"], result["history"]["latest"]["captured_at"])
        follow_up = native_api.build_native_snapshot()
        self.assertEqual(duplicate["session_digest"], follow_up["session_digest"])
        self.assertEqual(duplicate["audit"]["snapshot_hash"], follow_up["audit"]["snapshot_hash"])
        self.assertEqual(duplicate["history"]["source_count"], result["history"]["source_count"])
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(len(self.path.read_text().splitlines()), len(self.records) + 1)

    def test_empty_then_external_create_and_replace(self):
        self.path.rename(self.root / "existing.jsonl")
        empty = native_api.build_native_snapshot()
        self.assertEqual(empty["history"]["count"], 0)
        self.assertEqual(empty["session_digest"]["baseline_kind"], "none")
        self.assertEqual(self.reads, [])
        self.path.write_text(json.dumps(self.records[-1]) + "\n")
        self.assertEqual(native_api.build_native_snapshot()["history"]["latest"]["score"], 52)
        old = self.path.stat()
        replacement = self.root / "replacement.jsonl"
        replacement.write_text(json.dumps({**self.records[-1], "score": 88}) + "\n")
        os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(replacement, self.path)
        self.assertEqual(native_api.build_native_snapshot()["history"]["latest"]["score"], 88)
        self.assertEqual(len(self.reads), 2)

    def test_capture_written_while_loading_market_is_used_for_calibration(self):
        def fetch(**_):
            with self.path.open("a") as stream:
                stream.write(json.dumps({**self.records[-1], "score": 77}) + "\n")
            return {"Assets": {}, "Forex": {}, "DataQuality": {}}
        self.fetch.side_effect = fetch
        with patch("signal_track_record.evaluate_track_record", wraps=signal_track_record.evaluate_track_record) as calibration:
            result = native_api.build_native_snapshot()
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(calibration.call_args.kwargs["rows"][-1]["score"], 77)
        self.assertEqual(result["history"]["latest"]["score"], 77)

    def test_snapshot_cache_isolated_from_consumers_and_raw_reader_keeps_legacy(self):
        first = history_view.load_history_jsonl(path=self.path, for_snapshot=True)
        first[-1]["prices"]["SPY"] = -10
        fresh = history_view.load_history_jsonl(path=self.path, for_snapshot=True)
        self.assertEqual(fresh[-1]["prices"], self.records[-1]["prices"])
        self.assertEqual(fresh[-1]["data_quality"], {})
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(history_view.load_history_jsonl(path=self.path, limit=1)[-1], self.records[-1])

    def test_real_asgi_snapshot_and_post_share_one_generation(self):
        from snapshot_service import SnapshotService
        from test_snapshot_transport import request
        with patch("web_dashboard.snapshot_service", SnapshotService()):
            status, headers, data = request("/api/native", "gzip")
            self.assertEqual(status, 200)
            self.assertEqual(headers.get(b"content-encoding"), b"gzip")
            initial = json.loads(gzip.decompress(data))
            self.assertEqual(len(self.reads), 1)
            self.assertEqual(initial["history"]["latest"]["score"], 52)
            status, _, data = request("/api/native/refresh", method="POST")
            self.assertEqual(status, 200)
            updated = json.loads(data)
            self.assertEqual(updated["history"]["latest"]["score"], 61)
            self.assertNotEqual(initial["audit"]["snapshot_hash"], updated["audit"]["snapshot_hash"])
            self.assertEqual(json.loads(request("/api/native/version")[2])["snapshot_hash"],
                             updated["audit"]["snapshot_hash"])
            self.assertEqual(len(self.reads), 1)
