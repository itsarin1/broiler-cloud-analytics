from pathlib import Path
import unittest

import numpy as np
import pandas as pd

import performance_analytics as analytics


BASE_DIR = Path(__file__).resolve().parent
REFERENCE_DIR = BASE_DIR / "reference_data"
TEST_DIR = BASE_DIR / "test_data"


class TestPerformancePipeline(unittest.TestCase):

    @classmethod
    def setUpClass(cls):

        analytics.load_reference_data(
            REFERENCE_DIR /
            "cobb500_performance_targets.csv"
        )

        cls.weight_history = pd.read_csv(
            TEST_DIR /
            "weight_history_simulation.csv",
            parse_dates=["timestamp"]
        )

        cls.daily_feed = pd.read_csv(
            TEST_DIR /
            "daily_feed_history_simulation.csv",
            parse_dates=["timestamp"]
        )

        cls.cumulative_history = pd.read_csv(
            TEST_DIR /
            "cumulative_feed_history_simulation.csv",
            parse_dates=["date"]
        )

        cls.expected = pd.read_csv(
            TEST_DIR /
            "integrated_cloud_output_simulation.csv"
        ).iloc[0].to_dict()

    def test_integrated_pipeline(self):

        daily = analytics.validate_daily_history(
            self.daily_feed,
            expected_day="2026-12-06",
            expected_flock_id="SIAIYAM-DEMO-001"
        )

        self.assertTrue(
            daily["daily_history_complete"]
        )

        cumulative = (
            analytics.calculate_cumulative_feed(
                self.cumulative_history,
                expected_age=21,
                expected_flock_id="SIAIYAM-DEMO-001",
                expected_source="SIMULATION",
                expected_population=10
            )
        )

        self.assertEqual(
            cumulative["status"], "VALID"
        )

        config = {
            "flock_id": "SIAIYAM-DEMO-001",
            "age_days": 21,
            "sex": "male",
            "initial_population": 10,
            "mortality": 0,
            "initial_weight_g": 42.0,
            "cumulative_feed_per_bird_g": (
                cumulative[
                    "cumulative_feed_per_bird_g"
                ]
            ),
            "cumulative_feed_status": cumulative["status"],
            "cumulative_feed_days": cumulative.get("days_processed"),
            "daily_history_complete": True,
            "source": "SIMULATION"
        }

        output, status = (
            analytics.run_cloud_analytics(
                config,
                self.weight_history,
                self.daily_feed
            )
        )

        for pin, expected in self.expected.items():

            with self.subTest(datastream=pin):

                self.assertTrue(
                    np.isclose(
                        output[pin],
                        expected,
                        atol=1e-6,
                        rtol=0
                    ),
                    msg=f"{pin}: output mismatch"
                )

                print(
                    f"[PASS] {pin}: "
                    f"{output[pin]:.6f}"
                )

        self.assertEqual(
            status["source"], "SIMULATION"
        )

    def test_incomplete_daily_history(self):

        incomplete = self.daily_feed.iloc[:-1]

        result = analytics.validate_daily_history(
            incomplete,
            expected_day="2026-12-06",
            expected_flock_id="SIAIYAM-DEMO-001"
        )

        self.assertFalse(
            result["daily_history_complete"]
        )

    def test_incomplete_cumulative_history(self):

        incomplete = (
            self.cumulative_history.iloc[:-1]
        )

        result = analytics.calculate_cumulative_feed(
            incomplete,
            expected_age=21,
            expected_flock_id="SIAIYAM-DEMO-001",
            expected_source="SIMULATION",
            expected_population=10
        )

        self.assertIsNone(
            result["cumulative_feed_per_bird_g"]
        )

    def test_numeric_productivity_examples_use_consistent_per_bird_units(self):
        productivity = analytics.calculate_productivity(
            age_days=7,
            initial_weight_g=500.0,
            current_weight_g=850.0,
            cumulative_feed_per_bird_g=700.0,
            initial_population=100,
            mortality=5,
        )

        self.assertEqual(productivity["v13"], 50.0)
        self.assertEqual(productivity["v14"], 2.0)
        self.assertAlmostEqual(productivity["survival_pct"], 95.0)

        self.assertAlmostEqual(
            analytics.calculate_productivity(
                age_days=35,
                initial_weight_g=500.0,
                current_weight_g=2000.0,
                cumulative_feed_per_bird_g=2400.0,
                initial_population=100,
                mortality=5,
            )["v15"],
            339.2857142857,
        )

    def test_missing_feed_history_preserves_independent_adg(self):
        productivity = analytics.calculate_productivity(
            age_days=7,
            initial_weight_g=500.0,
            current_weight_g=850.0,
            cumulative_feed_per_bird_g=None,
            initial_population=100,
            mortality=5,
        )

        self.assertEqual(productivity["v13"], 50.0)
        self.assertEqual(productivity["status"], "INSUFFICIENT FEED HISTORY")
        self.assertIsNone(productivity["v14"])
        self.assertIsNone(productivity["v15"])

    def test_pipeline_with_short_feed_period_suppresses_fcr_and_pi(self):
        cumulative = analytics.calculate_cumulative_feed(
            self.cumulative_history.iloc[:7],
            expected_age=7,
            expected_flock_id="SIAIYAM-DEMO-001",
            expected_source="SIMULATION",
            expected_population=10,
        )
        config = {
            "flock_id": "SIAIYAM-DEMO-001",
            "age_days": 21,
            "sex": "male",
            "initial_population": 10,
            "mortality": 0,
            "initial_weight_g": 42.0,
            "cumulative_feed_per_bird_g": cumulative[
                "cumulative_feed_per_bird_g"
            ],
            "cumulative_feed_status": "VALID",
            "cumulative_feed_days": cumulative["days_processed"],
            "daily_history_complete": True,
            "source": "SIMULATION",
        }

        output, status = analytics.run_cloud_analytics(
            config,
            self.weight_history,
            self.daily_feed,
        )

        self.assertIsNotNone(output["v13"])
        self.assertIsNone(output["v14"])
        self.assertIsNone(output["v15"])
        self.assertEqual(
            status["productivity_status"], "INSUFFICIENT FEED HISTORY"
        )

    def test_zero_and_negative_weight_gain_are_not_valid_fcr_periods(self):
        zero_gain = analytics.calculate_productivity(
            age_days=7,
            initial_weight_g=850.0,
            current_weight_g=850.0,
            cumulative_feed_per_bird_g=700.0,
            initial_population=100,
            mortality=5,
        )
        negative_gain = analytics.calculate_productivity(
            age_days=7,
            initial_weight_g=900.0,
            current_weight_g=850.0,
            cumulative_feed_per_bird_g=700.0,
            initial_population=100,
            mortality=5,
        )

        self.assertEqual(zero_gain["v13"], 0.0)
        self.assertEqual(zero_gain["status"], "NO POSITIVE WEIGHT GAIN")
        self.assertIsNone(zero_gain["v14"])
        self.assertLess(negative_gain["v13"], 0)
        self.assertEqual(negative_gain["status"], "NO POSITIVE WEIGHT GAIN")
        self.assertIsNone(negative_gain["v14"])

    def test_cobb_daily_target_uses_age_sex_and_living_flock(self):
        target = analytics.calculate_feed_requirement(
            age_days=21,
            sex="male",
            initial_population=100,
            mortality=5,
        )
        self.assertEqual(target["status"], "VALID")
        self.assertEqual(target["feed_per_bird_g"], 131.0)
        self.assertEqual(target["v21"], 12445.0)

        no_reference = analytics.calculate_feed_requirement(
            age_days=7,
            sex="male",
            initial_population=100,
            mortality=5,
        )
        self.assertEqual(no_reference["status"], "INSUFFICIENT DATA")
        self.assertIsNone(no_reference["v21"])

        no_birds = analytics.calculate_feed_requirement(
            age_days=21,
            sex="male",
            initial_population=100,
            mortality=100,
        )
        self.assertEqual(no_birds["status"], "NO LIVE POPULATION")
        self.assertIsNone(no_birds["v21"])

    def test_feed_history_gap_is_unknown_and_keeps_valid_interval_subtotal(self):
        data = pd.DataFrame(
            [
                {
                    "timestamp": "2026-12-06T08:00:00+07:00",
                    "feed_stock_g": 1000.0,
                    "confirmed_refill_g": 0.0,
                    "sensor_valid": True,
                },
                {
                    "timestamp": "2026-12-06T09:00:00+07:00",
                    "feed_stock_g": 900.0,
                    "confirmed_refill_g": 0.0,
                    "sensor_valid": True,
                },
                {
                    "timestamp": "2026-12-06T12:00:00+07:00",
                    "feed_stock_g": 800.0,
                    "confirmed_refill_g": 0.0,
                    "sensor_valid": True,
                },
                {
                    "timestamp": "2026-12-06T13:00:00+07:00",
                    "feed_stock_g": 700.0,
                    "confirmed_refill_g": 0.0,
                    "sensor_valid": True,
                },
            ]
        )

        intervals, summary = analytics.analyze_feed_history(data)

        self.assertEqual(intervals.loc[2, "event"], "UNKNOWN INTERVAL")
        self.assertTrue(np.isnan(intervals.loc[2, "estimated_disappearance_g"]))
        self.assertEqual(summary["status"], "REVIEW REQUIRED")
        self.assertFalse(summary["coverage_complete"])
        self.assertEqual(summary["known_estimated_disappearance_g"], 200.0)
        self.assertIsNone(summary["estimated_disappearance_g"])

    def test_feed_history_normalizes_offsets_and_rejects_duplicate_instants(self):
        data = pd.DataFrame(
            [
                {
                    "timestamp": "2026-12-06T08:00:00+07:00",
                    "feed_stock_g": 1000.0,
                    "confirmed_refill_g": 0.0,
                    "sensor_valid": True,
                },
                {
                    "timestamp": "2026-12-06T01:00:00Z",
                    "feed_stock_g": 900.0,
                    "confirmed_refill_g": 0.0,
                    "sensor_valid": True,
                },
            ]
        )

        with self.assertRaisesRegex(ValueError, "Duplicate timestamps"):
            analytics.analyze_feed_history(data)

        data.loc[1, "timestamp"] = "2026-12-06T09:00:00"
        with self.assertRaisesRegex(ValueError, "Timezone-aware"):
            analytics.analyze_feed_history(data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
