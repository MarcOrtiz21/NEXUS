import json
import unittest
from datetime import date

from fred_reference import daily_reference
from tests.test_native_snapshot_contract import fixture_json


class FREDReferenceTests(unittest.TestCase):
    def reference(self, series, rows, **overrides):
        kwargs = dict(
            primary_value=None, primary_status="MISSING", as_of=date(2026, 12, 12), max_age_days=7,
        )
        return daily_reference(series, rows, **(kwargs | overrides))

    def test_published_observations_are_independent_and_attributed(self):
        vix = self.reference("VIXCLS", [{"date": "2026-12-10", "value": "26.23"}])
        treasury = self.reference("DGS10", [{"date": "2026-12-09", "value": "4.92"}])
        self.assertEqual((vix["kind"], vix["value"], vix["observed_date"]), ("daily_close", 26.23, "2026-12-10"))
        self.assertEqual((treasury["kind"], treasury["value"], treasury["observed_date"]),
                         ("daily_observation", 4.92, "2026-12-09"))
        self.assertEqual(vix["source"], "CBOE · FRED:VIXCLS")
        self.assertEqual(treasury["source"], "Federal Reserve H.15 · FRED:DGS10")
        self.assertTrue(vix["reference_only"] and treasury["reference_only"])

    def test_does_not_replace_valid_reading_or_carry_unknown_primary_status(self):
        rows = [{"date": "2026-12-10", "value": 20}]
        for state in ("OK", "STALE", "UNKNOWN", "", "DISABLED"):
            with self.subTest(state=state):
                self.assertIsNone(self.reference("VIXCLS", rows, primary_status=state))
        self.assertIsNone(self.reference("VIXCLS", rows, primary_value=18))
        self.assertIsNone(self.reference("SP500", rows))
        self.assertIsNotNone(self.reference("VIXCLS", rows, primary_status="ERROR"))

    def test_rejects_bad_dates_values_and_conflicting_latest_rows(self):
        rows = [
            {"date": "2026-12-20", "value": "12.5"},
            {"date": "2026-12-01", "value": "13"},
            {"date": "20261210", "value": "12.1"},
            {"date": "2026-12-11", "value": "."},
            {"date": "2026-12-11", "value": float("inf")},
            {"date": "2026-12-11", "value": -1},
            {"date": "2026-12-11", "value": True},
        ]
        self.assertIsNone(self.reference("VIXCLS", rows))
        rows += [{"date": "2026-12-10", "value": n} for n in (17, 18)]
        self.assertIsNone(self.reference("VIXCLS", rows))
        self.assertEqual(self.reference("DGS10", [{"date": "2026-12-11", "value": 0}])["value"], 0)

    def test_api_projection_does_not_change_action_score_or_blocks(self):
        reference = self.reference("DGS10", [{"date": "2026-01-07", "value": 4.3}], as_of=date(2026, 1, 8))
        baseline = json.loads(fixture_json())
        with_reference = json.loads(fixture_json(daily_references=[reference]))
        self.assertEqual(with_reference["intelligence"].pop("daily_references"), [reference])
        self.assertEqual(with_reference["decision"], baseline["decision"])
        self.assertEqual(with_reference["block_banner"], baseline["block_banner"])
        self.assertEqual(with_reference["freshness"], baseline["freshness"])
        self.assertEqual(with_reference["market"], baseline["market"])
