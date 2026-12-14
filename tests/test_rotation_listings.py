"""Cotizaciones y cachés de rotación: solo identificadores, precios y velas sintéticos."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import data_ingestion as ingestion
from chart_series import ChartSeriesService, normalize_chart_ticker
from rotation_catalog import ROTATION_COMPANY_TICKERS
from rotation_engine import RotationEngine


ALIASES = {
    "CAJ": ("7751.T", "Tokio", "JPY"), "CHL": ("0941.HK", "Hong Kong", "HKD"),
    "COMM": ("VISN", "Nasdaq", "USD"), "ESALY": ("4523.T", "Tokio", "JPY"),
    "MMC": ("MRSH", "NYSE", "USD"), "MTRS": ("MTRS.ST", "Estocolmo", "SEK"),
    "PCRFY": ("6752.T", "Tokio", "JPY"), "RLNIY": ("RELIANCE.NS", "NSE India", "INR"),
    "TEF": ("TEF.MC", "Madrid", "EUR"),
}


def frame_for(symbols):
    return pd.DataFrame(
        {("Close", symbol): [100 + index, 105 + index] for index, symbol in enumerate(symbols)},
        index=pd.date_range("2026-03-16", periods=2),
    )


class RotationListingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_batch_and_charts_resolve_same_provider_and_keep_public_id(self):
        for ticker, (instrument, market, currency) in ALIASES.items():
            with self.subTest(ticker=ticker):
                self.assertEqual(normalize_chart_ticker(ticker.lower()), (ticker, instrument))
                self.assertIn(ticker, ROTATION_COMPANY_TICKERS.values())
                self.assertNotIn(instrument, ROTATION_COMPANY_TICKERS.values())
                frame = frame_for([instrument, "SPY"])
                with patch("data_ingestion._yf_download", return_value=frame) as download:
                    batch = ingestion._yf_download_batches([ticker, "SPY"])
                self.assertEqual(download.call_args.args[0], [instrument, "SPY"])
                self.assertEqual(batch["Close"][ticker].iloc[-1], 105)
                service = ChartSeriesService(cache_dir=self.root)
                with patch("chart_series._yf_download", return_value=frame) as chart:
                    payload = service.get(ticker)
                self.assertIn(instrument, chart.call_args.args[0])
                self.assertEqual(payload["ticker"], ticker)
                self.assertEqual(payload["instrument"], instrument)
                self.assertEqual(payload["market"], market)
                self.assertEqual(payload["currency"], currency)
                self.assertEqual(payload["points"][-1]["close"], 105)
                self.assertEqual(service.get(ticker)["currency"], currency)

    def test_native_chart_endpoint_labels_market_and_refuses_a_withdrawn_symbol(self):
        from fastapi import HTTPException
        from web_dashboard import api_native_chart

        service = ChartSeriesService(cache_dir=self.root)
        with patch("web_dashboard.chart_series_service", service), \
                patch("chart_series._yf_download", return_value=frame_for(["7751.T", "SPY"])) as download:
            response = json.loads(api_native_chart("CAJ").body)
            self.assertEqual(response["ticker"], "CAJ")
            self.assertEqual(response["instrument"], "7751.T")
            self.assertEqual(response["market"], "Tokio")
            self.assertEqual(response["currency"], "JPY")
            self.assertEqual(response["timezone"], "Asia/Tokyo")
            with self.assertRaises(HTTPException) as exc:
                api_native_chart("JNPR")
            self.assertEqual(exc.exception.status_code, 400)
            self.assertEqual(download.call_count, 1)

    def test_active_catalog_does_not_remove_temporarily_unavailable_companies(self):
        active = set(ROTATION_COMPANY_TICKERS.values())
        self.assertEqual(len(active), 295)
        withdrawn = {"JNPR", "AES", "CYBR", "DBRG"}
        self.assertFalse(withdrawn & active)
        self.assertTrue(set(ALIASES) <= active)
        result = RotationEngine({"RotationCompanies": {"JNPR": {"price": 222}, "TEF": {"price": 8}}}).evaluate().to_dict()
        self.assertEqual(set(result["withdrawn_companies"]), withdrawn)
        companies = {item["ticker"]: item for theme in result["themes"] for item in theme["companies"]}
        self.assertFalse(withdrawn & companies.keys())
        for ticker, (instrument, market, currency) in ALIASES.items():
            company = companies[ticker]
            self.assertEqual((company["instrument"], company["market"], company["currency"]), (instrument, market, currency))
        self.assertEqual(companies["TEF"]["price"], 8)
        self.assertIsNone(companies["CAJ"]["price"])
        self.assertEqual(companies["CAJ"]["action"], "SIN DATOS")

    def test_market_and_rotation_reads_remove_orphans_and_old_listing_without_touching_source(self):
        ids = ["AAPL", "AES", "CYBR", "DBRG", "JNPR", "HAFG", "LPL", "SSNLF", "OLD-ID", "CAJ"]
        sample = {
            "schema_version": ingestion.CACHE_SCHEMA_VERSION,
            "RotationCompanies": {ticker: {"price": 10} for ticker in ids},
            "RotationCompanies_AsOf": dict.fromkeys(ids, "2026-02-02"),
            "RotationCompanies_CapturedAt": dict.fromkeys(ids, "2026-02-02T16:00:00Z"),
            "failed_tickers": {ticker: {"count": 3} for ticker in ids},
            "DataQuality": {f"RotationCompanies.{ticker}": {"status": "OK"} for ticker in ids},
            "PriceSparklines": {ticker: [{"value": 10}] for ticker in ids + ["SPY", "EURUSD"]},
        }
        original = json.dumps(sample)
        path = self.root / "cache.json"
        path.write_text(original)
        with patch("data_ingestion.MARKET_CACHE_FILE", path):
            caches = [ingestion._load_tier_cache(path), ingestion._load_market_cache()]
        for cache in caches:
            for name in ("RotationCompanies", "RotationCompanies_AsOf", "RotationCompanies_CapturedAt", "failed_tickers"):
                self.assertEqual(set(cache[name]), {"AAPL"})
            self.assertEqual(set(cache["PriceSparklines"]), {"AAPL", "SPY", "EURUSD"})
            self.assertEqual(set(cache["DataQuality"]), {"RotationCompanies.AAPL"})
        self.assertEqual(path.read_text(), original)
        for method in ("tier", "general"):
            data = {"RotationCompanies": {}, "DataQuality": {}}
            if method == "tier":
                ingestion._apply_tier_cache(data, sample, ingestion.ROTATION_CACHE_KEYS, stale=False)
            else:
                ingestion._apply_cache_fallback(data, sample)
            self.assertEqual(set(data["RotationCompanies"]), {"AAPL"})

    def test_withdrawn_proxy_never_reuses_old_prices_or_a_different_strategy(self):
        stale = {
            "RotationAssets": {"FIVG": {"price": 28, "momentum_1m": 10}, "XLK": {"price": 30}},
            "Series_AsOf": {"RotationAssets.FIVG": "2026-07-17"},
            "PriceSparklines": {"FIVG": [{"value": 28}], "XLK": [{"value": 30}]},
        }
        cleaned = ingestion._current_rotation_cache(stale)
        self.assertEqual(set(cleaned["RotationAssets"]), {"XLK"})
        self.assertEqual(set(cleaned["PriceSparklines"]), {"XLK"})
        self.assertEqual(cleaned["Series_AsOf"], {})
        theme = next(t for t in RotationEngine(stale).evaluate().themes if t.ticker == "FIVG")
        self.assertIsNone(theme.price)
        self.assertEqual(theme.signal, "Sin datos")
        self.assertTrue(theme.companies)
        self.assertIn("sin ETF comparable", theme.represents)
        for ticker in ("FIVG", "AES", "CYBR", "DBRG"):
            with self.assertRaises(ValueError):
                normalize_chart_ticker(ticker)

    def test_new_listing_cache_round_trip_and_old_chart_price_rejected(self):
        service = ChartSeriesService(cache_dir=self.root)
        service._save("TEF", "1d", "1y", {
            "ticker": "TEF", "yf_ticker": "TEF", "interval": "1d", "range": "1y",
            "points": [{"date": "2026-01-02", "close": 200}],
        })
        self.assertIsNone(service._load("TEF", "1d", "1y"))
        sample = {"RotationCompanies": {"TEF": {"price": 10, "instrument": "TEF.MC"}},
                  "PriceSparklines": {"TEF": [{"value": 10}]}}
        path = self.root / "cache.json"
        ingestion._save_tier_cache(path, sample)
        cached = ingestion._load_tier_cache(path)
        self.assertEqual(cached["RotationCompanies"], sample["RotationCompanies"])
        self.assertEqual(cached["PriceSparklines"], sample["PriceSparklines"])

    def test_fetch_market_data_uses_provider_symbols_but_counts_every_active_id(self):
        # Ni la caída de un alias ni los huérfanos deben cambiar el denominador.
        slow = {"schema_version": ingestion.CACHE_SCHEMA_VERSION, "_cache_age_seconds": 1, "M2_Change_Pct": 1.5}
        def load(path):
            return slow if path == ingestion.SLOW_MACRO_CACHE_FILE else None
        def download(symbols, **kwargs):
            if "TEF.MC" in symbols:
                return frame_for(["TEF.MC"])
            return None
        self.enterContext(patch("data_ingestion._load_tier_cache", side_effect=load))
        self.enterContext(patch("data_ingestion._load_market_cache", return_value={"RotationCompanies": {"HAFG": {"price": 999}}}))
        self.enterContext(patch("data_ingestion._save_tier_cache"))
        self.enterContext(patch("data_ingestion._save_market_cache"))
        yahoo = self.enterContext(patch("data_ingestion._yf_download", side_effect=download))
        data = ingestion.fetch_market_data(refresh=True, now=datetime(2026, 3, 17, 20, tzinfo=timezone.utc))
        requested = {ticker for call in yahoo.call_args_list for ticker in call.args[0]}
        self.assertTrue({row[0] for row in ALIASES.values()} <= requested)
        self.assertFalse((set(ALIASES) | {"JNPR", "AES", "CYBR", "DBRG", "FIVG", "SIXG", "UFOX"}) & requested)
        self.assertEqual(data["DataQuality"]["RotationAssets.FIVG"]["status"], "DISCONTINUED")
        self.assertNotIn("HAFG", data["RotationCompanies"])
        self.assertEqual(data["Freshness"]["companies"]["total"], 295)
        self.assertEqual(data["Freshness"]["companies"]["available"], 1)
        self.assertEqual(data["RotationCompanies"]["TEF"]["price"], 105)
        self.assertEqual(data["RotationCompanies"]["TEF"]["currency"], "EUR")
        self.assertEqual(data["DataQuality"]["RotationCompanies.TEF"]["source"], "yfinance:TEF.MC")
        self.assertIn("TEF", data["PriceSparklines"])
        self.assertNotIn("TEF.MC", data["PriceSparklines"])
