import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from gold_history import (
    gold_capture_policy,
    gold_change_summary,
    gold_history_summary,
    record_gold_snapshot,
)
from gold_validation import (
    balanced_accuracy,
    brier_score,
    calibration_bins,
    settle_predictions_from_prices,
    validation_summary,
    walk_forward_splits,
)


def outlook(short_days=21, medium_days=63):
    return {
        "version": "gold-outlook-test",
        "status": "PRELIMINARY",
        "short_term": {
            "horizon_days": short_days,
            "probability_up": 60,
            "score": 20,
            "label": "ALCISTA",
            "confidence": "MEDIA",
            "coverage_pct": 80,
        },
        "medium_term": {
            "horizon_days": medium_days,
            "probability_up": 40,
            "score": -20,
            "label": "BAJISTA",
            "confidence": "BAJA",
            "coverage_pct": 70,
        },
        "groups": [{
            "id": "inflation",
            "available": True,
            "coverage_pct": 100,
            "short_contribution": 4,
            "medium_contribution": -2,
        }],
    }


class GoldHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "gold.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_records_revisions_without_duplicating_unchanged_values(self):
        data = {
            "CPI_YoY_Pct": 3.0,
            "CPI_AsOf": "2026-08-01",
            "VIX": 18.0,
            "Assets": {"GLD": {"price": 200.0}},
            "DataQuality": {
                "CPI_YoY_Pct": {"source": "FRED:CPIAUCSL", "status": "OK"},
                "VIX": {"source": "yfinance:^VIX", "status": "OK"},
            },
        }
        first = record_gold_snapshot(
            data, outlook(), captured_at="2026-09-15T12:00:00+00:00", db_path=self.db
        )
        duplicate = record_gold_snapshot(
            data, outlook(), captured_at="2026-09-15T12:05:00+00:00", db_path=self.db
        )
        data["CPI_YoY_Pct"] = 3.1
        revised = record_gold_snapshot(
            data, outlook(), captured_at="2026-09-16T12:00:00+00:00", db_path=self.db
        )

        self.assertEqual(first["observations_inserted"], 2)
        self.assertEqual(duplicate["observations_inserted"], 0)
        self.assertEqual(duplicate["prediction_inserted"], 0)
        self.assertEqual(revised["observations_inserted"], 2)  # CPI revisado + nuevo VIX diario
        summary = gold_history_summary(self.db)
        self.assertEqual(summary["predictions"], 2)
        self.assertEqual(summary["observations"], 4)
        self.assertEqual(summary["point_in_time_observations"], 2)

        with sqlite3.connect(self.db) as connection:
            revisions = connection.execute(
                "SELECT revision FROM gold_observations WHERE metric='CPI_YoY_Pct' ORDER BY revision"
            ).fetchall()
        self.assertEqual(revisions, [(0,), (1,)])

    def test_missing_prediction_is_not_persisted_and_does_not_consume_capture_slot(self):
        incomplete = outlook()
        del incomplete["short_term"]["probability_up"]
        timestamp = "2026-09-15T12:00:00+00:00"
        data = {"VIX": 20, "Assets": {"GLD": {"price": 200}}}
        skipped = record_gold_snapshot(data, incomplete, captured_at=timestamp, db_path=self.db)
        self.assertEqual(skipped["observations_inserted"], 1)
        self.assertTrue(skipped["prediction_skipped_missing_probability"])
        self.assertEqual(skipped["prediction_inserted"], 0)

        valid = outlook()
        valid["short_term"]["probability_up"] = 0
        valid["medium_term"]["probability_up"] = 100
        saved = record_gold_snapshot(data, valid, captured_at=timestamp, db_path=self.db)
        self.assertFalse(saved["prediction_skipped_missing_probability"])
        self.assertEqual(saved["prediction_inserted"], 1)
        with sqlite3.connect(self.db) as connection:
            rows = connection.execute(
                "SELECT short_probability, medium_probability FROM gold_predictions"
            ).fetchall()
        self.assertEqual(rows, [(0.0, 100.0)])

    def test_invalid_probability_does_not_turn_into_valid_prediction(self):
        for index, value in enumerate((None, float("nan"), True, -1, 101, "")):
            with self.subTest(value=value):
                invalid = outlook()
                invalid["medium_term"]["probability_up"] = value
                result = record_gold_snapshot({}, invalid, captured_at=f"2026-09-{15+index}T12:00:00Z", db_path=self.db)
                self.assertEqual(result["prediction_inserted"], 0)
                self.assertTrue(result["prediction_skipped_missing_probability"])
        self.assertEqual(gold_history_summary(self.db)["predictions"], 0)

    def test_rejects_observation_period_after_capture(self):
        result = record_gold_snapshot(
            {
                "CPI_YoY_Pct": 3.0,
                "CPI_AsOf": "2026-10-01",
                "Assets": {"GLD": {"price": 200.0}},
            },
            outlook(),
            captured_at="2026-09-15T12:00:00+00:00",
            db_path=self.db,
        )
        self.assertEqual(result["future_observations_rejected"], 1)
        self.assertTrue(result["prediction_blocked_by_cutoff"])
        summary = gold_history_summary(self.db)
        self.assertEqual(summary["observations"], 0)
        self.assertEqual(summary["predictions"], 0)
        self.assertEqual(summary["temporal_audit"]["stored_cutoff_violations"], 0)
        self.assertEqual(summary["temporal_audit"]["future_observations_rejected_total"], 1)
        self.assertEqual(summary["temporal_audit"]["status"], "PASS")

    def test_rejects_report_released_after_capture_even_with_old_period(self):
        result = record_gold_snapshot(
            {
                "CFTC_MM_Net_Contracts": 12345,
                "CFTC_AsOf": "2026-09-22",
                "CFTC_ReleaseAt": "2026-09-25T17:00:00-04:00",
                "Assets": {"GLD": {"price": 200.0}},
            },
            outlook(),
            captured_at="2026-09-25T20:59:59+00:00",
            db_path=self.db,
        )
        self.assertEqual(result["future_observations_rejected"], 1)
        self.assertEqual(result["prediction_inserted"], 0)
        self.assertTrue(result["prediction_blocked_by_cutoff"])
        summary = gold_history_summary(self.db)
        self.assertEqual(summary["observations"], 0)
        self.assertEqual(summary["predictions"], 0)
        self.assertEqual(summary["temporal_audit"]["future_observations_rejected_total"], 1)

    def test_accepts_report_published_before_capture_across_timezones(self):
        result = record_gold_snapshot(
            {
                "CFTC_MM_Net_Contracts": 12345,
                "CFTC_AsOf": "2026-09-22",
                "CFTC_ReleaseAt": "2026-09-25T17:00:00-04:00",
                "Assets": {"GLD": {"price": 200.0}},
            },
            outlook(),
            captured_at="2026-09-25T21:00:01+00:00",
            db_path=self.db,
        )
        self.assertEqual(result["future_observations_rejected"], 0)
        self.assertEqual(result["prediction_inserted"], 1)
        self.assertEqual(gold_history_summary(self.db)["point_in_time_observations"], 1)

    def test_gld_holdings_follow_their_release_time(self):
        data = {
            "GLD_Holdings_Tonnes": 500.0,
            "GLD_Holdings_AsOf": "2026-09-24",
            "GLD_Holdings_ReleaseAt": "2026-09-25T11:00:00+00:00",
            "Assets": {"GLD": {"price": 200.0}},
        }
        early = record_gold_snapshot(data, outlook(), captured_at="2026-09-25T10:59:59+00:00", db_path=self.db)
        self.assertEqual(early["future_observations_rejected"], 1)
        late = record_gold_snapshot(data, outlook(), captured_at="2026-09-25T11:00:01+00:00", db_path=self.db)
        self.assertEqual(late["future_observations_rejected"], 0)
        self.assertEqual(gold_history_summary(self.db)["point_in_time_observations"], 1)

    def test_capture_policy_distinguishes_monthly_cut_and_event_recapture(self):
        monthly = gold_capture_policy("2026-09-15T12:00:00+00:00")
        routine = gold_capture_policy(
            "2026-09-16T12:00:00+00:00", has_monthly_cut=True
        )
        event = gold_capture_policy(
            "2026-09-16T12:00:00+00:00",
            trigger_event="United States CPI",
            has_monthly_cut=True,
        )
        self.assertEqual(monthly["capture_kind"], "MONTHLY_CUTOFF")
        self.assertEqual(routine["capture_kind"], "ROUTINE")
        self.assertEqual(event["capture_kind"], "EVENT_RECAPTURE")
        self.assertEqual(event["trigger_event"], "United States CPI")

    def test_history_exposes_recent_predictions_and_change_summary(self):
        first = outlook()
        record_gold_snapshot(
            {"Assets": {"GLD": {"price": 100.0}}},
            first,
            captured_at="2026-09-15T12:00:00+00:00",
            db_path=self.db,
        )
        current = outlook()
        current["short_term"]["probability_up"] = 66
        current["groups"][0]["short_contribution"] = 7
        change = gold_change_summary(
            current,
            captured_at="2026-09-16T12:00:00+00:00",
            db_path=self.db,
        )
        self.assertEqual(change["short"]["delta_probability"], 6.0)
        self.assertEqual(change["drivers"][0]["short_delta"], 3.0)
        recent = gold_history_summary(self.db)["recent_predictions"]
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["short_probability"], 60.0)

    def test_settlement_uses_only_sessions_after_prediction(self):
        record_gold_snapshot(
            {"Assets": {"GLD": {"price": 100.0}}},
            outlook(short_days=2, medium_days=3),
            captured_at="2026-01-10T18:00:00+00:00",
            db_path=self.db,
        )
        prices = [
            ("2026-01-10", 500.0),  # Debe ignorarse: mismo día de la captura.
            ("2026-01-11", 101.0),
            ("2026-01-12", 102.0),
            ("2026-01-13", 99.0),
        ]
        self.assertEqual(settle_predictions_from_prices(prices, db_path=self.db), 2)
        with sqlite3.connect(self.db) as connection:
            rows = connection.execute(
                "SELECT horizon_days, outcome_price FROM gold_prediction_outcomes ORDER BY horizon_days"
            ).fetchall()
        self.assertEqual(rows, [(2, 102.0), (3, 99.0)])

    def test_validation_exposes_calibration_and_failure_diagnostics(self):
        record_gold_snapshot(
            {"Assets": {"GLD": {"price": 100.0}}},
            outlook(),
            captured_at="2026-01-01T18:00:00+00:00",
            db_path=self.db,
        )
        prices = [
            ((date(2026, 1, 1) + timedelta(days=offset)).isoformat(), 99.0 - offset / 10)
            for offset in range(1, 65)
        ]
        settle_predictions_from_prices(prices, db_path=self.db)
        summary = validation_summary(horizon_days=21, db_path=self.db)
        self.assertEqual(summary["sample_size"], 1)
        self.assertEqual(summary["remaining_results"], 29)
        self.assertEqual(summary["minimum_sample_size"], 30)
        self.assertEqual(summary["status"], "INSUFFICIENT_DATA")
        self.assertFalse(summary["metrics_publishable"])
        self.assertEqual(summary["directional_misses"], 1)
        self.assertEqual(summary["high_confidence_misses"], 0)
        self.assertEqual(summary["failures"][0]["dominant_driver"], "inflation")
        self.assertEqual(sum(row["count"] for row in summary["calibration"]), 1)
        self.assertIsNotNone(summary["calibration_error"])


class GoldValidationTests(unittest.TestCase):
    def test_metrics_and_calibration(self):
        probabilities = [0.8, 0.7, 0.2, 0.3]
        outcomes = [1, 1, 0, 0]
        self.assertAlmostEqual(brier_score(probabilities, outcomes), 0.065)
        self.assertEqual(balanced_accuracy(probabilities, outcomes), 1.0)
        self.assertEqual(sum(row["count"] for row in calibration_bins(probabilities, outcomes)), 4)

    def test_walk_forward_never_overlaps_future_with_training(self):
        splits = walk_forward_splits(40, min_train=24, test_size=6)
        self.assertEqual(len(splits), 3)
        for train, test in splits:
            self.assertLess(max(train), min(test))

    def test_empty_validation_is_explicit(self):
        with tempfile.TemporaryDirectory() as temp:
            summary = validation_summary(horizon_days=21, db_path=Path(temp) / "missing.sqlite3")
        self.assertEqual(summary["status"], "INSUFFICIENT_DATA")
        self.assertEqual(summary["sample_size"], 0)
        self.assertEqual(summary["remaining_results"], 30)


if __name__ == "__main__":
    unittest.main()
