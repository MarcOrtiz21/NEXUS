import re
import unittest
from threading import Event, Lock
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch

from risk_filters import news_feed
from risk_filters.news_feed import (
    _diversify_by_source,
    _enrich_item_context,
    _fetch_newsapi_items,
    fetch_news_items,
    fx_gold_headlines,
)


class NewsFeedOrderingTests(unittest.TestCase):
    def test_diversification_interleaves_sources_before_ui_cap(self):
        items = [
            {"title": "CNBC 1", "source": "CNBC", "published_at": "2026-07-22T12:00:00+00:00"},
            {"title": "CNBC 2", "source": "CNBC", "published_at": "2026-07-22T11:00:00+00:00"},
            {"title": "Reuters 1", "source": "Reuters", "published_at": "2026-07-22T10:00:00+00:00"},
            {"title": "ECB 1", "source": "ECB", "published_at": "2026-07-22T09:00:00+00:00"},
        ]

        ordered = _diversify_by_source(items)

        self.assertEqual([row["source"] for row in ordered[:3]], ["CNBC", "Reuters", "ECB"])
        self.assertEqual(ordered[3]["title"], "CNBC 2")

    def test_cleans_text_and_links_only_explicit_context(self):
        item = _enrich_item_context({
            "title": "Gold rises after Fed decision",
            "summary": "<p>Gold &amp; bullion react.</p>",
            "description": "x" * 700,
        })

        self.assertEqual(item["summary"], "Gold & bullion react.")
        self.assertLessEqual(len(item["description"]), 600)
        self.assertEqual(item["linked_assets"], ["GLD"])
        self.assertIn("Fed/tipos", item["linked_topics"])
        self.assertIn("Fed/tipos", item["event_topics"])
        self.assertIn("no implica causalidad", item["linkage_note"])

    @patch("risk_filters.news_feed.NEWSAPI_KEY", "secret")
    @patch("risk_filters.news_feed.requests.get")
    def test_newsapi_preserves_clean_description(self, get):
        response = Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"articles": [{
            "title": "S&P 500 update",
            "description": "<b>Markets</b> advance",
            "publishedAt": "2026-07-23T12:00:00Z",
            "source": {"name": "Wire"},
            "url": "https://example.test/story",
        }]}
        get.return_value = response

        item = _fetch_newsapi_items()[0]

        self.assertEqual(item["summary"], "Markets advance")
        self.assertEqual(item["description"], "Markets advance")
        self.assertEqual(item["linked_assets"], ["SPY"])

    @patch("risk_filters.news_feed._fetch_newsapi_items", return_value=[])
    @patch("risk_filters.news_feed.RSS_FEEDS", [{"name": "Feed", "url": "https://example.test/rss"}])
    @patch("risk_filters.news_feed.feedparser")
    @patch("risk_filters.news_feed.requests.get")
    def test_rss_preserves_summary_and_description(self, get, parser, _api):
        response = Mock()
        response.content = b"<rss/>"
        response.raise_for_status.return_value = None
        get.return_value = response
        parser.parse.return_value = SimpleNamespace(entries=[{
            "title": "EUR/USD outlook",
            "link": "https://example.test/rss/1",
            "summary": "<p>Euro summary</p>",
            "description": "<div>Dollar description</div>",
        }])

        item = fetch_news_items()[0]

        self.assertEqual(item["summary"], "Euro summary")
        self.assertEqual(item["description"], "Dollar description")
        self.assertEqual(item["linked_assets"], ["EURUSD"])

    def test_fx_gold_headlines_keeps_three_tagged_stories(self):
        items = [
            {"title": "S&P 500 update", "source": "Wire"},
            {"title": "ECB keeps rates unchanged", "source": "Reuters", "url": "https://example.test/ecb"},
            {"title": "Gold rises after Fed decision", "source": "CNBC", "url": "https://example.test/gold"},
            {"title": "Dollar index climbs on payrolls", "source": "FT", "url": "https://example.test/dxy"},
            {"title": "Another gold bounce", "source": "CNBC"},
        ]
        headlines = fx_gold_headlines(items)
        self.assertEqual(len(headlines), 3)
        self.assertEqual(
            [row["title"] for row in headlines],
            [
                "ECB keeps rates unchanged",
                "Gold rises after Fed decision",
                "Dollar index climbs on payrolls",
            ],
        )
        self.assertIn("EURUSD", headlines[0]["linked_assets"])
        self.assertIn("GLD", headlines[1]["linked_assets"])
        self.assertIn("UUP", headlines[2]["linked_assets"])

    def test_links_company_names_and_keeps_earnings_out_of_event_topics(self):
        moderna = _enrich_item_context({
            "title": "Moderna reports quarterly earnings and revenue beat",
            "summary": "MRNA shares react to guidance.",
        })
        self.assertIn("MRNA", moderna["linked_companies"])
        self.assertIn("Resultados", moderna["linked_topics"])
        self.assertNotIn("Resultados", moderna["event_topics"])
        self.assertEqual(moderna["event_topics"], [])

        fed = _enrich_item_context({"title": "Fed signals another rate hold after CPI"})
        self.assertIn("Fed/tipos", fed["event_topics"])
        self.assertIn("Inflación", fed["event_topics"])

        ai = _enrich_item_context({"title": "Chip stocks rally on artificial intelligence demand"})
        self.assertIn("IA/tecnología", ai["linked_topics"])
        self.assertNotIn("IA/tecnología", ai["event_topics"])


class NewsFeedPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(news_feed, "_NEWS_CACHE", {}))
        self.enterContext(patch.object(news_feed, "feedparser", Mock()))
        self.enterContext(patch.object(news_feed, "NEWSAPI_KEY", None))
        self.enterContext(patch.object(news_feed, "RSS_FEEDS", [
            {"name": "First", "url": "https://example.test/first", "weight": 2.0},
            {"name": "Second", "url": "https://example.test/second", "weight": 3.0},
        ]))

    def test_hot_cache_avoids_network_reweights_and_preserves_capture_time(self):
        raw = SimpleNamespace(entries=[{"title": "CPI and SPY"}])
        with patch.object(news_feed, "_parse_rss_feed", return_value=raw) as rss, \
                patch.object(news_feed, "_recency_weight", return_value=1.5) as recency:
            first = fetch_news_items()
            stamp = first[0]["captured_at"]
            first[0]["linked_assets"].clear()  # La vista no puede mutar la caché.
            self.assertEqual(first[0]["weight"], 3.0)
            recency.return_value = 1.2
            second = fetch_news_items()
            self.assertEqual(rss.call_count, 2)
            self.assertEqual(second[0]["weight"], 2.4)
            self.assertEqual(second[0]["captured_at"], stamp)
            self.assertEqual(second[0]["linked_assets"], ["SPY"])
            self.assertNotIn("_rss_base_weight", second[0])
            self.assertEqual(second[0]["source"], "First")

            fetch_news_items(force_refresh=True)
            self.assertEqual(rss.call_count, 4)
            with patch.object(news_feed, "NEWS_CACHE_TTL_SECONDS", 0):
                fetch_news_items()
            self.assertEqual(rss.call_count, 6)

    def test_parallel_requests_keep_feed_order_and_reserve_newsapi(self):
        second_started = Event()
        api_started = Event()
        failures = []
        guard = Lock()

        def rss(url, *, timeout):
            if url.endswith("/first"):
                if not second_started.wait(1) or not api_started.wait(1):
                    with guard:
                        failures.append("No se ejecutaron fuentes en paralelo.")
            else:
                second_started.set()
            return SimpleNamespace(entries=[{"title": "Duplicado SPY"}])

        def api(*, timeout, **kwargs):
            api_started.set()
            return []

        with patch.object(news_feed, "_parse_rss_feed", side_effect=rss), \
                patch.object(news_feed, "_fetch_newsapi_items", side_effect=api):
            items = fetch_news_items()
        self.assertEqual(failures, [])
        self.assertEqual([(row["title"], row["source"]) for row in items], [("Duplicado SPY", "First")])

    def test_budget_returns_completed_sources_without_waiting_for_blocked_feed(self):
        blocked = Event()
        release = Event()

        def rss(url, *, timeout):
            if url.endswith("/first"):
                blocked.set()
                if not release.wait(5):
                    raise AssertionError("El test no liberó el worker")
                return SimpleNamespace(entries=[{"title": "No debe aparecer"}])
            raise OSError("caída aislada de RSS")

        def api(*, timeout, **kwargs):
            self.assertLessEqual(timeout, 0.5)
            return [{"title": "NewsAPI sano", "source": "Wire", "weight": 1.3}]

        with patch.object(news_feed, "_parse_rss_feed", side_effect=rss), \
                patch.object(news_feed, "_fetch_newsapi_items", side_effect=api):
            started = monotonic()
            try:
                items = fetch_news_items(budget_seconds=0.5)
                elapsed = monotonic() - started
            finally:
                release.set()
        self.assertTrue(blocked.is_set())
        self.assertLess(elapsed, 1.5)
        self.assertEqual([row["title"] for row in items], ["NewsAPI sano"])

    def test_no_empty_cache_entry_after_all_sources_fail(self):
        with patch.object(news_feed, "_parse_rss_feed", side_effect=OSError("offline")) as rss:
            self.assertEqual(fetch_news_items(), [])
            self.assertEqual(fetch_news_items(), [])
        self.assertEqual(rss.call_count, 4)

    def test_diagnostics_record_only_safe_provider_information(self):
        def rss(url, *, timeout):
            if url.endswith("/second"):
                raise OSError("private URL or credential")
            return SimpleNamespace(entries=[{"title": "SPY y CPI"}])

        with patch.object(news_feed, "_record_source") as record, \
                patch.object(news_feed, "_parse_rss_feed", side_effect=rss):
            fetch_news_items()
            rows = {call.args[0]: call.kwargs for call in record.call_args_list}
            self.assertEqual(rows["rss:First"]["status"], "ok")
            self.assertEqual(rows["rss:First"]["items"], 1)
            self.assertEqual(rows["rss:Second"]["status"], "error")
            self.assertEqual(rows["rss:Second"]["error_type"], "OSError")
            self.assertEqual(rows["newsapi"]["status"], "disabled")
            self.assertNotIn("credential", repr(rows))
            record.reset_mock()
            fetch_news_items()
            record.assert_called_once()
            self.assertEqual(record.call_args.args[0], "rss:First")
            self.assertEqual(record.call_args.kwargs["status"], "cached")
            self.assertTrue(record.call_args.kwargs["cached_at_utc"])

    def test_compiled_linkage_preserves_legacy_boundaries_case_and_priority(self):
        def old_contains(text, term):
            return bool(re.search(rf"(?<!\w){re.escape(term.lower())}(?!\w)", text.lower()))

        def old_context(title, summary, description):
            text = " ".join(str(value or "") for value in (title, summary, description))
            event = [
                topic for topic, terms in news_feed.EVENT_TOPIC_TERMS.items()
                if any(old_contains(text, term) for term in terms)
            ]
            context = [
                topic for topic, terms in news_feed.CONTEXT_TOPIC_TERMS.items()
                if any(old_contains(text, term) for term in terms)
            ]
            assets = [
                ticker for ticker, terms in news_feed.LINKED_ASSET_TERMS.items()
                if any(old_contains(text, term) for term in terms)
            ]
            hits = []
            for name, ticker in sorted(news_feed.ROTATION_COMPANY_TICKERS.items(),
                                       key=lambda item: len(item[0]), reverse=True):
                if ((len(name) >= 4 and old_contains(text, name))
                        or (len(str(ticker)) >= 3 and old_contains(text, str(ticker)))):
                    if ticker not in hits:
                        hits.append(ticker)
                if len(hits) >= 8:
                    break
            return event, event + [topic for topic in context if topic not in event], assets, hits

        base = [
            ("Fed: FEDERAL RESERVE and inflation", None, "QQQ, S&P500 / $TLT"),
            ("Spying on CPI_adj (do not link)", "AAPL? Apple", "EUR/USD; gold"),
            ("NFP, semiconductors and Qualcomm earnings", "nasdaq-100 Gold", "Intel's outlook"),
            ("TEF/MTRS/CAJ and EURUSD", "Telefónica, Panasonic", None),
            ("notfed or goldsmith; Python_chip", "recession, GDP", "Sony reports profits."),
            ("Tariffs in Beijing; semiconductor", "Taiwan's profit", "APPLX"),
        ]
        names = list(news_feed.ROTATION_COMPANY_TICKERS)
        for i in range(30):
            title, summary, description = base[i % len(base)]
            summary = " ".join([summary or "", *names[i*5:i*5+10]])
            expected = old_context(title, summary, description)
            result = news_feed._link_news_context(title, summary, description)
            self.assertEqual(tuple(result[key] for key in
                                   ("event_topics", "linked_topics", "linked_assets", "linked_companies")), expected)

    def test_native_snapshot_refresh_only_forces_news_on_export(self):
        import native_api

        class ReachedLogicEngine(Exception):
            pass

        # Stop once the real native snapshot entry point has requested its news;
        # neither the motor nor export history can touch a runtime file.
        with patch("data_ingestion.fetch_market_data", return_value={}), \
                patch("logic_engine.LogicEngine", side_effect=ReachedLogicEngine), \
                patch.object(news_feed, "fetch_news_items", return_value=[]) as news:
            for export, budget in ((False, 8.0), (True, 18.0)):
                with self.assertRaises(ReachedLogicEngine):
                    native_api.build_native_snapshot(export=export)
                news.assert_called_with(budget_seconds=budget, force_refresh=export)


if __name__ == "__main__":
    unittest.main()
