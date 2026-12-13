"""Preserva ventanas y procedencia al separar cachés de minigráficos (#14)."""
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest
from datetime import date, datetime, timedelta, timezone

import data_ingestion as ingestion
from rotation_catalog import ROTATION_COMPANY_TICKERS


def synthetic_bars(seed=0):
    return [
        {
            "date": (date(2026, 1, 1) + timedelta(days=index)).isoformat(),
            "value": round(80 + seed * .1234 + index * .1031, 4),
            "open": 81.0012, "high": 83.0034, "low": 79.8765, "ma20": 80.0012,
            "volume": 1234584 + index, "rel_spy": round(seed * .1 + index * .01, 2),
            "synthetic_ohlc": False,
        }
        for index in range(252)
    ]


class SparklineCacheProjectionTests(unittest.TestCase):
    def test_only_omit_company_after_identical_dedicated_copy_verified(self):
        apple = synthetic_bars()
        gold = synthetic_bars(50)
        markets = {"PriceSparklines": {"AAPL": apple, "GLD": gold, "XAUUSD": gold}, "VIX": 20}
        unarchived = ingestion._market_cache_projection(markets, None)
        self.assertEqual(unarchived["PriceSparklines"]["AAPL"], apple[-42:])
        self.assertEqual(len(markets["PriceSparklines"]["AAPL"]), 252)
        self.assertEqual(unarchived["PriceSparklines"]["GLD"], gold)
        alternate = {"PriceSparklines": {"AAPL": synthetic_bars(99)}}
        self.assertEqual(ingestion._market_cache_projection(markets, alternate), unarchived)
        dedicated = {"PriceSparklines": ingestion._rotation_only_sparklines(markets)}
        projection = ingestion._market_cache_projection(markets, dedicated)
        self.assertEqual(projection, {"PriceSparklines": {"GLD": gold, "XAUUSD": gold}, "VIX": 20})

    def test_layer_read_keeps_rotated_preview_and_merges_legacy_market_fallback(self):
        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        preview = synthetic_bars(1)[-42:]
        data = {"RotationCompanies": {}, "PriceSparklines": {"SPY": [{"value": 520}]}, "DataQuality": {}}
        cache = {
            "RotationCompanies": {"AAPL": {"price": 125}},
            "captured_at": now.isoformat(),
            "PriceSparklines": {
                "AAPL": preview,
                "HAFG": [{"value": 200}],
                "SPY": [{"value": 999}],
            },
        }
        ingestion._apply_rotation_cache(data, cache, now=now)
        self.assertEqual(data["PriceSparklines"], {"SPY": [{"value": 520}], "AAPL": preview})
        legacy = {"PriceSparklines": {
            "SPY": [{"value": 505}], "AAPL": [{"value": 123}], "GLD": [{"value": 235}]
        }}
        ingestion._apply_cache_fallback(data, legacy)
        self.assertEqual(data["PriceSparklines"], {
            "SPY": [{"value": 520}], "AAPL": preview, "GLD": [{"value": 235}]
        })
        self.assertEqual(data["RotationCompanies"]["AAPL"]["price"], 125)

    def test_first_cycle_omits_only_after_a_readable_rotation_write(self):
        now = datetime(2026, 3, 17, tzinfo=timezone.utc)
        series = synthetic_bars()
        data = {"PriceSparklines": {"AAPL": series}, "RotationCompanies": {"AAPL": {"price": 125}}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            ingestion, "ROTATION_MARKET_CACHE_FILE", Path(tmp) / "dedicated.json"
        ):
            def project():
                saved = ingestion._save_rotation_preview(data, captured_at=now.isoformat(), now=now)
                return ingestion._market_cache_projection(data, saved)["PriceSparklines"]

            self.assertEqual(project(), {})
            self.assertEqual(ingestion._load_tier_cache(ingestion.ROTATION_MARKET_CACHE_FILE)["PriceSparklines"]["AAPL"], series[-42:])
            changed = synthetic_bars(41)
            data["PriceSparklines"]["AAPL"] = changed
            with patch("data_ingestion.save_json", side_effect=OSError("sin espacio")), self.assertLogs(level="WARNING"):
                self.assertEqual(project(), {"AAPL": changed[-42:]})
            with patch("data_ingestion._load_tier_cache", return_value=None):
                self.assertEqual(project(), {"AAPL": changed[-42:]})
            with patch("data_ingestion._load_tier_cache", return_value={"PriceSparklines": {"AAPL": changed[-42:]}}):
                self.assertEqual(project(), {"AAPL": changed[-42:]})

    def test_compact_333_series_budget_includes_both_market_copies_and_rotation(self):
        core = {ingestion._sparkline_alias(ticker) for ticker in ingestion._sparkline_universe()}
        companies = set(ROTATION_COMPANY_TICKERS.values())
        universe = sorted(core | companies)
        source = {"PriceSparklines": {ticker: synthetic_bars(ix) for ix, ticker in enumerate(universe)}}
        dedicated = {"PriceSparklines": ingestion._rotation_only_sparklines(source)}
        rest = ingestion._market_cache_projection(source, dedicated)
        self.assertEqual(set(rest["PriceSparklines"]), core)
        self.assertEqual(set(dedicated["PriceSparklines"]), companies - core)
        with tempfile.TemporaryDirectory() as tmp:
            general, fast, rotation = (Path(tmp) / name for name in ("general.json", "fast.json", "rotation.json"))
            with patch.object(ingestion, "MARKET_CACHE_FILE", general):
                ingestion._save_market_cache(rest)
                ingestion._save_tier_cache(fast, rest)
                ingestion._save_tier_cache(rotation, dedicated)
            self.assertLess(sum(p.stat().st_size for p in (general, fast, rotation)), 6_000_000)
        self.assertEqual(len(rest["PriceSparklines"]["XAUUSD"]), 252)


if __name__ == "__main__":
    unittest.main()
