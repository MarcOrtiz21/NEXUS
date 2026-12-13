"""Pruebas de E/S sin ficheros reales, red, cartera ni scheduler."""
import csv
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from history import export_decision_snapshot
from history_view import load_history_jsonl, load_history_period


def decision(**overrides):
    values = dict(
        operational_action="ESPERAR", macro_action="MANTENER", operational_pause_reason="bloqueo",
        score=54, confidence="MEDIA", favored_assets=["CASH"], actionable=False,
        allocation={"CASH": 100}, macro_allocation={"SPY": 40, "CASH": 60},
        asset_scores={}, rationale="prueba", inputs_used=[], missing_inputs=[],
    )
    return SimpleNamespace(**{**values, **overrides})


def export(root, price, *, record=None, extra=None):
    return export_decision_snapshot(
        {"Assets": {"SPY": {"price": price}}, **(extra or {})}, record or decision(), [],
        jsonl_path=root / "decisions.jsonl", csv_path=root / "decisions.csv",
    )


def _concurrent_writer(root, offset, barrier):
    barrier.wait(timeout=20)
    for index in range(12):
        export(root, offset + index)


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "decisions.jsonl"

    def test_strict_cache_and_history_json_preserve_finite_values(self):
        import data_ingestion as ingestion
        import numpy as np

        original = {"v": [42, float("nan"), {"bad": np.float32("inf")}], "inf": float("-inf")}
        main, tier = self.root / "market.json", self.root / "fast.json"
        with patch.object(ingestion, "MARKET_CACHE_FILE", main):
            ingestion._save_market_cache(original)
            ingestion._save_tier_cache(tier, original)
        for path in (main, tier):
            raw = path.read_text()
            data = json.loads(raw, parse_constant=self.fail)
            self.assertEqual(data["v"], [42, None, {"bad": None}])
            self.assertIsNone(data["inf"])
            self.assertNotIn("\n", raw)
        self.assertTrue(np.isnan(original["v"][1]))
        export(self.root, float("nan"), record=decision(asset_scores={"bad": {"n": float("inf")}}))
        row = json.loads(self.path.read_text(), parse_constant=self.fail)
        self.assertIsNone(row["prices"]["SPY"])
        self.assertIsNone(row["asset_scores"]["bad"]["n"])

    def test_atomic_replace_uses_unique_names_and_preserves_prior_on_error(self):
        import data_ingestion as ingestion
        target = self.root / "market.json"
        target.write_text('{"v":1}')
        originals = []

        def interrupt(source, destination):
            originals.append(Path(source))
            self.assertEqual(Path(destination), target)
            self.assertEqual(Path(source).parent, target.parent)
            raise OSError("interrumpida")
        with patch.object(ingestion, "MARKET_CACHE_FILE", target), self.assertLogs(level="WARNING"):
            with patch.object(os, "replace", side_effect=interrupt):
                ingestion._save_market_cache({"v": 2})
                ingestion._save_market_cache({"v": 3})
        self.assertEqual(target.read_text(), '{"v":1}')
        self.assertEqual(len(set(originals)), 2)
        self.assertTrue(all(not path.exists() for path in originals))

    def test_malformed_rows_reported_and_unterminated_tail_isolated(self):
        self.path.write_bytes(b'{"captured_at":"2026-01-02"}\ninvalid\n[]\n{"partial":"\xc3')
        with self.assertLogs(level="WARNING") as notes:
            export(self.root, 250)
            rows = load_history_jsonl(self.path)
        self.assertIn("3", " ".join(notes.output))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["prices"]["SPY"], 250)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(load_history_period("7d", self.path)[-1]["prices"]["SPY"], 250)

    def test_multiprocess_jsonl_and_csv_have_single_header_and_matching_order(self):
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(2)
        workers = [context.Process(target=_concurrent_writer, args=(self.root, offset, barrier))
                   for offset in (100, 200)]
        for worker in workers:
            worker.start()
        try:
            for worker in workers:
                worker.join(timeout=30)
                self.assertEqual(worker.exitcode, 0)
        finally:
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                    worker.join(timeout=5)
        prices = [json.loads(line)["prices"]["SPY"] for line in self.path.read_text().splitlines()]
        with (self.root / "decisions.csv").open() as stream:
            by_csv = [int(row["spy_price"]) for row in csv.DictReader(stream)]
        self.assertEqual(sorted(prices), [*range(100, 112), *range(200, 212)])
        self.assertEqual(prices, by_csv)


class HistoryStorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "decisions.jsonl"
        self.csv = self.root / "decisions.csv"

    def test_real_catalog_and_non_ok_quality_fit_budget(self):
        from rotation_catalog import ROTATION_COMPANY_TICKERS
        from rotation_engine import ROTATION_THEMES

        quality = {f"RotationCompanies.{ticker}": {
            "status": "STALE" if index < 3 else "OK", "source": "synthetic",
            "captured_at": "2026-01-08T15:00:00Z", "detail": "Prueba de agregación del catálogo " * 4,
        } for index, ticker in enumerate(sorted(set(ROTATION_COMPANY_TICKERS.values())))}
        quality.update({f"core.{i}": {"status": "OK"} for i in range(50)})
        quality["VIX"] = {"status": "MISSING", "source": "synthetic", "detail": "sin cobertura"}
        record = decision(asset_scores={symbol: {"score": 42, "action": "ESPERAR", "label": symbol}
                                        for symbol in ("SPY", "QQQ", "GLD", "TLT", "UUP")})
        export_decision_snapshot(
            {"Assets": {"SPY": {"price": 450}}, "DataQuality": quality}, record, [],
            rotation={"themes": [{**theme, "score": 55, "signal": "Flujo mixto"} for theme in ROTATION_THEMES]},
            jsonl_path=self.path, csv_path=self.csv,
        )
        self.assertLess(self.path.stat().st_size, 8000)
        row = json.loads(self.path.read_text())
        self.assertEqual(row["data_quality"], {"VIX": quality["VIX"]})
        self.assertEqual(row["data_quality_counts"], {"OK": len(quality) - 4, "STALE": 3, "MISSING": 1})
        self.assertEqual(len(row["rotation_themes"]), len(ROTATION_THEMES))

    def test_dedup_retains_permissions_blocks_prices_target_and_next_session(self):
        record = decision()
        with patch("history._now_utc_iso", return_value="2026-01-08T19:30:00Z"):
            self.assertTrue(export(self.root, 200, record=record)["appended"])
            self.assertFalse(export(self.root, 200.000001, record=record)["appended"])
            record.operational_pause_reason = "otra causa"
            self.assertTrue(export(self.root, 200, record=record)["appended"])
            record.actionable = True
            with patch("paper_trading.update_paper_portfolio"):
                self.assertTrue(export(self.root, 200, record=record)["appended"])
                self.assertTrue(export(self.root, 201, record=record)["appended"])
                record.allocation = {"CASH": 75, "SPY": 25}
                self.assertTrue(export(self.root, 201, record=record)["appended"])
                record.score += 1
                self.assertTrue(export(self.root, 201, record=record)["appended"])
        with patch("history._now_utc_iso", return_value="2026-01-08T21:00:00Z"), patch("paper_trading.update_paper_portfolio"):
            self.assertTrue(export(self.root, 201, record=record)["appended"])
            self.assertFalse(export(self.root, 201, record=record)["appended"])
        self.assertEqual(len(load_history_jsonl(self.path)), 7)
        self.assertEqual(len(self.csv.read_text().splitlines()), 8)

    def test_dedup_boundary_is_the_real_session_close_not_midnight(self):
        # Cierre abreviado del viernes tras Acción de Gracias; después, fin de semana.
        with patch("history._now_utc_iso", side_effect=[
            "2026-11-27T17:59:59Z", "2026-11-27T18:00:00Z",
            "2026-11-28T00:00:00Z", "2026-11-30T20:59:59Z", "2026-11-30T21:00:00Z",
        ]):
            self.assertEqual([export(self.root, 200)["appended"] for _ in range(5)],
                             [True, True, False, False, True])

    def test_compactor_is_dry_by_default_and_never_drops_or_reorders_legacy_rows(self):
        from scripts.compact_history import compact_history
        from signal_track_record import evaluate_track_record, history_buy_scale

        original = [
            {"captured_at": f"2026-01-{day:02d}T13:00:00Z", "action": "COMPRAR", "score": 55,
             "allocation": {"SPY": 30}, "prices": {"SPY": 100 + day}, "custom_legacy": day,
             "data_quality": {"RotationCompanies.T": {"status": "STALE"}, "SPY": {"status": "OK"},
                              "M2": {"status": "MISSING", "as_of": "2025-12-01"}}}
            for day in range(1, 27)
        ]
        original.append(original[-1].copy())
        self.path.write_text("".join(json.dumps(row) + "\n" for row in original))
        before = self.path.read_bytes()
        script = Path(__file__).resolve().parents[1] / "scripts" / "compact_history.py"
        proc = subprocess.run([sys.executable, "-B", str(script), "--path", str(self.path)],
                              cwd=self.root, capture_output=True, check=True, text=True, timeout=15)
        self.assertTrue(json.loads(proc.stdout)["dry_run"])
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), before)
        report = compact_history(self.path, apply=True)
        backup = Path(report["backup"])
        self.assertEqual(backup.parent, self.root)
        self.assertEqual(backup.read_bytes(), before)
        rows = load_history_jsonl(self.path)
        self.assertEqual(len(rows), len(original))
        for prior, new in zip(original, rows):
            for key in ("captured_at", "action", "score", "allocation", "prices", "custom_legacy"):
                self.assertEqual(prior[key], new[key])
            self.assertEqual(new["data_quality"], {"M2": prior["data_quality"]["M2"]})
            self.assertEqual(new["data_quality_counts"], {"STALE": 1, "OK": 1, "MISSING": 1})
        with patch("signal_track_record.load_history_jsonl", return_value=original):
            expected = evaluate_track_record(forward_days=5, limit=80)
        with patch("signal_track_record.load_history_jsonl", return_value=rows):
            actual = evaluate_track_record(forward_days=5, limit=80)
        self.assertEqual(actual, expected)
        self.assertEqual(history_buy_scale(actual), history_buy_scale(expected))
        self.assertEqual(compact_history(self.path)["projected_bytes"], self.path.stat().st_size)

    def test_corrupt_or_interrupted_compaction_never_replaces_original(self):
        from scripts.compact_history import compact_history
        self.path.write_bytes(b'{"captured_at":"2026-01-07"}\n{"interrupted":')
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            compact_history(self.path, apply=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.path.write_bytes(b'{"captured_at":"2026-01-07","data_quality":{"SPY":{"status":"OK"}}}\n')
        before = self.path.read_bytes()
        with patch.object(os, "replace", side_effect=OSError("sin espacio")):
            with self.assertRaises(OSError):
                compact_history(self.path, apply=True)
        self.assertEqual(self.path.read_bytes(), before)
