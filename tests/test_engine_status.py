"""Estado real de las fuentes sin red, claves ni directorios de usuario."""
import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import background_refresh
import engine_status as status
import web_dashboard
from risk_filters import news_feed
from risk_filters.official_calendar import OfficialDecisionCalendar
from test_web_dashboard import _asgi_request


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for target, value in [
            ("engine_status._sources", {}),
            ("background_refresh.LOCK_FILE", self.root / "refresh.lock"),
            ("engine_status.LOG_FILE", self.root / "engine.log"),
            ("risk_filters.news_feed._NEWS_CACHE", {}),
        ]:
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def read(self):
        with patch.object(web_dashboard.snapshot_service, "get", side_effect=AssertionError("No recalcular")):
            code, _, payload = _asgi_request(web_dashboard.app, "GET", "/api/status")
        self.assertEqual(code, 200)
        return payload

    def source(self, name):
        return next(item for item in self.read()["sources"] if item["name"] == name)

    def test_rss_newsapi_and_errors_never_include_url_or_exception_text(self):
        self.assertIsNotNone(news_feed._record_source)
        feed = news_feed.RSS_FEEDS[0]
        name = "rss:" + feed["name"]
        with patch.object(news_feed, "RSS_FEEDS", [feed]), patch.object(news_feed, "feedparser", object()), \
             patch.object(news_feed, "NEWSAPI_KEY", "fake"), \
             patch.object(news_feed, "_parse_rss_feed", side_effect=TimeoutError("secret?api=secret")), \
             patch.object(news_feed, "_fetch_newsapi_items", return_value=[]):
            news_feed.fetch_news_items(force_refresh=True)
        item = self.source(name)
        self.assertEqual(item["status"], "error")
        self.assertEqual(item["last_error"], "TimeoutError")
        self.assertIsNone(item["last_success_utc"])
        self.assertEqual(self.source("newsapi")["status"], "ok")
        self.assertNotIn("secret", json.dumps(self.read()))
        self.assertNotIn("https:", json.dumps(self.read()))

    def test_failure_keeps_previous_success_and_cache_does_not_rejuvenate_it(self):
        old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        status.record_source("market", status="cached", duration_ms=0, items=4, cached_at_utc=old)
        self.assertGreaterEqual(self.source("market")["age_seconds"], 7199)
        status.record_source("market", status="error", duration_ms=22, items=0, error_type="bad?api_key=never")
        failed = self.source("market")
        self.assertNotIn("never", json.dumps(failed))
        self.assertGreaterEqual(failed["age_seconds"], 7199)
        self.assertEqual(failed["duration_ms"], 22)
        self.assertTrue(failed["last_error_utc"])
        status.record_source("market", status="ok", duration_ms=14, items=21)
        current = self.source("market")
        self.assertLess(current["age_seconds"], 5)
        self.assertEqual(current["last_error_utc"], failed["last_error_utc"])
        self.assertEqual(current["items"], 21)
        self.assertEqual(current["status"], "ok")

    def test_real_calendar_fallback_is_not_a_success(self):
        calendar = OfficialDecisionCalendar(source="fed_fomc_calendar", url="https://example.invalid", ttl_seconds=5,
                                            cache_path=self.root / "cal.json", parser=lambda _: [])
        client = SimpleNamespace(get=lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("token=never")))
        self.assertEqual(calendar.decision_dates(datetime.now(timezone.utc), session=client), [])
        self.assertEqual(self.source("fed_fomc_calendar")["last_error"], "TimeoutError")
        self.assertNotIn("never", json.dumps(self.read()))

    def test_scheduled_refresh_is_separate_from_regular_snapshots(self):
        self.assertIsNone(self.read()["scheduled_refresh"])
        with patch.object(background_refresh, "engine_alive", return_value=False), \
             patch.object(background_refresh, "refresh_headless", return_value="2026-12-01T12:00:00Z"):
            self.assertEqual(background_refresh.run(), 0)
        last = self.read()["scheduled_refresh"]
        self.assertEqual((last["mode"], last["status"]), ("headless", "ok"))
        self.assertTrue(last["captured_at_utc"])
        with patch.object(background_refresh, "engine_alive", return_value=True), \
             patch.object(background_refresh, "refresh_via_engine", side_effect=TimeoutError("secret")), \
             self.assertLogs(level="ERROR"):
            self.assertEqual(background_refresh.run(), 1)
        self.assertEqual(self.read()["scheduled_refresh"]["status"], "error")
        self.assertNotIn("secret", json.dumps(self.read()))

    def test_startup_rotates_only_safe_log_messages_and_closes_handler(self):
        async def check():
            self.assertFalse(status.LOG_FILE.exists())
            async with web_dashboard.app.router.lifespan_context(web_dashboard.app):
                status.record_source("gld", status="error", items=0, duration_ms=2, error_type="bad?secret")
                self.assertTrue(status.LOG_FILE.exists())
                self.assertNotIn("secret", status.LOG_FILE.read_text())
                handler = next(h for h in status.logger.handlers if hasattr(h, "maxBytes"))
                self.assertEqual((handler.maxBytes, handler.backupCount), (2 * 1024 * 1024, 3))
            self.assertNotIn(handler, status.logger.handlers)
        asyncio.run(check())

    def test_ingestion_distinguishes_skipped_downloads_and_failed_batches(self):
        import test_rotation_refresh as rotation
        runner = rotation.RotationCacheUnfreezeTests()
        runner._run_fetch(now=rotation._et(2026, 3, 17), rotation_cache=None, refresh=False)
        self.assertEqual(self.source("market")["status"], "cached")
        self.assertEqual(self.source("companies")["status"], "skipped")
        self.assertEqual(self.source("fred")["status"], "cached")
        self.assertEqual(self.source("pe")["status"], "skipped")
        runner._run_fetch(now=rotation._et(2026, 3, 17), rotation_cache=None, refresh=True,
                          catalog={"A": "AAPL"}, yf_download_side_effect=lambda *args, **kwargs: None)
        self.assertEqual(self.source("companies")["status"], "error")
        self.assertIsNone(self.source("companies")["last_success_utc"])
        self.assertEqual(self.source("market")["status"], "error")

    def test_gold_sources_report_an_unavailable_provider_without_fabricating_success(self):
        from cftc_positioning import fetch_gold_cot_history
        from gld_holdings import fetch_gld_holdings
        from gold_demand import fetch_official_gold_demand
        client = SimpleNamespace(get=lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("token=never")))
        for name, fetch in (("gld", fetch_gld_holdings), ("cftc", fetch_gold_cot_history),
                            ("reserves", fetch_official_gold_demand)):
            fetch(refresh=True, session=client, cache_path=self.root / f"{name}.json")
            self.assertEqual(self.source(name)["status"], "error", name)
            self.assertIsNone(self.source(name)["last_success_utc"])
        self.assertNotIn("never", json.dumps(self.read()))

    def test_status_measures_real_phase_boundaries_even_after_failure(self):
        from snapshot_service import SnapshotService
        clock = [5.0]

        def builder(**kwargs):
            status.enter_phase("market")
            clock[0] += .120
            status.enter_phase("fred")
            clock[0] += .025
            status.enter_phase("gold")
            clock[0] += .500
            status.enter_phase("fred")
            clock[0] += .010
            current = self.read()
            self.assertEqual(current["phase"], "fred")
            self.assertEqual(current["phases_ms"]["market"], 120)
            self.assertEqual(current["phases_ms"]["fred"], 35)
            raise TimeoutError("never")

        service = SnapshotService(builder=builder)
        with patch("engine_status.monotonic", side_effect=lambda: clock[0]), \
             patch.object(web_dashboard, "snapshot_service", service):
            with self.assertRaises(TimeoutError):
                service.get(force=True)
            completed = self.read()
        self.assertIsNone(completed["phase"])
        self.assertEqual(completed["phases_ms"]["gold"], 500)
        self.assertEqual(completed["duration_ms"], 655)
        self.assertEqual(completed["result"], "error")
        self.assertNotIn("never", json.dumps(completed))

    def test_coverage_uses_complete_cached_sample_and_maintenance_without_a_rebuild(self):
        from source_quality_report import news_coverage
        sample = [{"title": str(i), "published_at": "2026-01-04"} for i in range(50)] + [{"title":"sin fecha"}]
        cached = {"news": {"items": sample[:40], "count": 51, "coverage": news_coverage(sample)}}
        with patch.object(web_dashboard.snapshot_service, "peek_current", return_value=cached):
            report = self.read()
        self.assertEqual(report["news_coverage"]["total"], 51)
        self.assertEqual(report["news_coverage"]["undated"], 1)
        self.assertFalse(report["news_coverage"]["truncated"])
        self.assertIsInstance(report["maintenance_warnings"], list)

    def test_inventory_is_complete_even_before_first_download(self):
        names = {row["name"] for row in self.read()["sources"]}
        self.assertTrue({"market", "companies", "fred", "pe", "newsapi", "cftc", "gld", "reserves",
                         "fred_calendar", "fed_fomc_calendar", "ecb_meeting_calendar"} <= names)
        self.assertTrue({"rss:" + feed["name"] for feed in news_feed.RSS_FEEDS} <= names)
