"""Contratos del snapshot compacto y negociación HTTP sin red ni datos reales."""
import asyncio
import gzip
import json
import random
import unittest
from unittest.mock import patch

from native_api import _gold_backtest_snapshot, _history_snapshot
from test_cache_sparklines import synthetic_bars
from test_native_snapshot_contract import fixture_json
import web_dashboard


def request(path, encoding=None, method="GET"):
    """Read the real app's raw ASGI response, without an auto-decompressing client."""
    async def run():
        messages = []
        headers = [] if encoding is None else [(b"accept-encoding", encoding.encode("ascii"))]

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        await web_dashboard.app({
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "root_path": "",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 8765),
        }, receive, send)
        start = messages[0]
        body = b"".join(message["body"] for message in messages[1:] if message["type"] == "http.response.body")
        return start["status"], dict(start["headers"]), body

    return asyncio.run(run())


def sized_fixture():
    snapshot = json.loads(fixture_json())
    rng = random.Random(37)
    symbols = [f"TEST{ix:03}" for ix in range(333)]
    snapshot["sparklines"] = {symbol: synthetic_bars(ix)[-42:] for ix, symbol in enumerate(symbols)}
    # Evitar que el benchmark comprima filas idénticas que el mercado no emite.
    for bars in snapshot["sparklines"].values():
        for bar in bars:
            px = bar["value"]
            for field in ("open", "high", "low", "ma20", "rel_spy"):
                bar[field] = round(px * rng.uniform(.98, 1.02), 4)
            bar["volume"] = rng.randrange(100_000, 10_000_000)
    return snapshot


class CompactSnapshotTests(unittest.TestCase):
    def test_strip_only_accuracy_detail_and_repeated_history_quality(self):
        report = {
            "status": "READY", "feature_gates": {"positioning": "ENABLED"},
            "horizons": {"21": {"candidates": {"v": {"brier_score": .21}}}},
            "samples": [{"fixture": 1}], "live_calibration": {"21": {"eligible": True}},
        }
        projected = _gold_backtest_snapshot(report)
        self.assertEqual(projected["feature_gates"], report["feature_gates"])
        self.assertEqual(projected["horizons"], report["horizons"])
        self.assertNotIn("samples", projected)
        self.assertNotIn("live_calibration", projected)
        self.assertTrue(report["live_calibration"]["21"]["eligible"])
        row = {"score": 58, "action": "ESPERAR", "data_quality": {
            "Y": {"status": "STALE"}, "X": {"status": "OK"}, "Z": None
        }}
        block = {"latest": row, "score_timeline": [{**row, "data_quality": None}]}
        output = _history_snapshot(block)
        self.assertEqual(output["latest"]["data_quality_counts"], {"STALE": 1, "OK": 1})
        self.assertNotIn("data_quality", output["latest"])
        self.assertEqual(output["score_timeline"], block["score_timeline"])
        self.assertIn("data_quality", row)

    def test_large_snapshot_negotiates_gzip_preserving_entire_ohlcv_contract(self):
        snapshot = sized_fixture()
        with patch("web_dashboard.snapshot_service.get", return_value=snapshot):
            old_status, older_headers, identity = request("/api/native")
            status, new_headers, wire = request("/api/native", "br, gzip")
            denied_status, denied_headers, denied = request("/api/native", "GZip; q=0, *;q=1")
            wildcard_status, wildcard_headers, wildcard = request("/api/native", "*; q=.4")
        self.assertEqual((old_status, status, denied_status, wildcard_status), (200, 200, 200, 200))
        for headers in (older_headers, new_headers, denied_headers, wildcard_headers):
            self.assertIn(b"accept-encoding", headers[b"vary"].lower())
        self.assertNotIn(b"content-encoding", older_headers)
        self.assertNotIn(b"content-encoding", denied_headers)
        self.assertEqual(new_headers[b"content-encoding"], b"gzip")
        self.assertEqual(wildcard_headers[b"content-encoding"], b"gzip")
        self.assertEqual(gzip.decompress(wire), identity)
        self.assertEqual(gzip.decompress(wildcard), identity)
        self.assertEqual(denied, identity)
        self.assertEqual(json.loads(identity), snapshot)
        self.assertLess(len(wire), 800_000)
        self.assertLess(len(wire), len(identity))

    def test_small_response_not_compressed_and_detail_does_not_rebuild_snapshot(self):
        report = {"status": "READY", "samples": [{"fixture": 1}]}
        with patch("web_dashboard.load_gold_backtest_report", return_value=report) as read, \
                patch("web_dashboard.snapshot_service.get") as build:
            status, headers, body = request("/api/native/gold/backtest", "gzip")
        self.assertEqual(status, 200)
        self.assertNotIn(b"content-encoding", headers)
        self.assertEqual(json.loads(body), report)
        read.assert_called_once_with()
        build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
