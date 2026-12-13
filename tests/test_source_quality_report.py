import unittest
from datetime import date
from unittest.mock import patch

from source_quality_report import maintenance_warnings, news_coverage, source_quality_report, status_report


class SourceQualityReportTests(unittest.TestCase):
    def test_published_date_not_download_date_and_sources_are_distinct(self):
        items = [
            {"provider": "rss", "source": "Wire", "published_at": "2026-12-12T23:00:00Z"},
            {"provider": "rss", "source": "Wire", "captured_at": "2026-12-13T23:00:00Z"},
            {"provider": "rss", "source": "Wire", "published_at": "bad date", "title": "not output"},
            {"provider": "newsapi", "source": "Wire", "published_at": "2026-12-14T01:00:00Z"},
            {"source": "", "published_at": "2026-12-13"},
            {"provider": "rss", "source": "Zero", "published_at": "2026-12-14T00:00:00+02:00"},
        ]
        original = [row.copy() for row in items]
        result = news_coverage(items, today=date(2026, 12, 13))
        self.assertEqual((result["total"], result["dated"], result["undated"], result["future_dated"]), (6, 3, 2, 1))
        by_source = {(row["provider"], row["source"]): row for row in result["sources"]}
        self.assertEqual(by_source["rss", "Wire"]["undated"], 2)
        self.assertEqual(by_source["newsapi", "Wire"]["future_dated"], 1)
        self.assertEqual(by_source["rss", "Zero"]["dated"], 1)
        self.assertEqual(items, original)
        self.assertNotIn("not output", repr(result))
        self.assertEqual(news_coverage(None)["total"], 0)

    def test_manual_support_dates_have_warning_window_and_no_historical_cftc_alarm(self):
        with patch("source_quality_report.CPI_DATES", ["2026-12-10"]), \
                patch("source_quality_report.FOMC_DATES", ["invalid", "2027-03-17", "2026-12-09"]):
            result = maintenance_warnings(today=date(2026, 12, 13))
            self.assertEqual([row["key"] for row in result], ["cpi_manual"])
            self.assertEqual(result[0]["status"], "expired")
            self.assertEqual(result[0]["days_remaining"], -3)
            result = maintenance_warnings(today=date(2027, 3, 1))
            self.assertEqual(result[0]["status"], "expiring")
            self.assertEqual(result[0]["days_remaining"], 16)

    def test_status_distinguishes_displayed_rows_total_and_no_snapshot(self):
        items = [{"provider": "rss", "source": "Wire"}, {"provider": "rss", "source": "Fin"}]
        snapshot = {"news": {"items": items[:1], "count": 2}}
        sampled = status_report(snapshot)["news_coverage"]
        self.assertEqual((sampled["total"], sampled["snapshot_total"]), (1, 2))
        self.assertTrue(sampled["truncated"])
        self.assertEqual(sampled["scope"], "visible_snapshot_items")
        snapshot["news"]["coverage"] = news_coverage(items)
        complete = status_report(snapshot)["news_coverage"]
        self.assertEqual((complete["total"], complete["snapshot_total"]), (2, 2))
        self.assertFalse(complete["truncated"])
        unknown = status_report(None)["news_coverage"]
        self.assertFalse(unknown["available"])
        self.assertIsNone(unknown["snapshot_total"])
        self.assertIsNone(unknown["truncated"])

    def test_rbi_advisory_requires_the_semiannual_fallback_and_its_observation_date(self):
        reserve = {
            "id": "rbi", "cadence": "semiannual", "as_of": "2026-03-31",
            "release_date": "2026-05-01",
        }
        today = date(2026, 12, 13)
        def rbi(rows):
            return [row for row in rows if row["key"] == "rbi_semiannual"]
        result = source_quality_report([], {"reserves": [reserve]}, today=today)
        warning, = rbi(result["maintenance_warnings"])
        self.assertEqual(warning["published_at"], "2026-05-01")
        self.assertEqual(warning["age_days"], (today - date(2026, 3, 31)).days)
        self.assertEqual(warning["status"], "expiring")
        warnings = maintenance_warnings({"reserves": [reserve]}, today=date(2027, 2, 4))
        self.assertEqual(rbi(warnings)[0]["status"], "expired")
        monthly = {**reserve, "cadence": "monthly"}
        self.assertEqual(rbi(maintenance_warnings({"reserves": [monthly]}, today=today)), [])
        invalid = {**reserve, "as_of": "2027-01-01"}
        self.assertEqual(rbi(maintenance_warnings({"reserves": [invalid]}, today=today))[0]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
