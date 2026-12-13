"""Pruebas de E/S sin ficheros reales, red, cartera ni scheduler."""
import csv
import json
import multiprocessing
import os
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
