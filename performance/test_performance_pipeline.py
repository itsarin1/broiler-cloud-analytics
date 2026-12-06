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


if __name__ == "__main__":
    unittest.main(verbosity=2)
