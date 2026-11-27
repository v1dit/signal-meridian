import unittest

from signal_meridian.metrics import position_activity


class PositionActivityTests(unittest.TestCase):
    def test_counts_test_boundary_exit_without_resetting_position(self):
        activity = position_activity([
            ("train", 1, 0.001),
            ("train", 1, 0.0),
            ("test", 0, 0.001),
            ("test", 1, 0.001),
        ])
        self.assertEqual(activity["all"]["long_periods"], 3)
        self.assertEqual(activity["all"]["position_changes"], 3)
        self.assertEqual(activity["train"]["entries"], 1)
        self.assertEqual(activity["train"]["exits"], 0)
        self.assertEqual(activity["test"]["entries"], 1)
        self.assertEqual(activity["test"]["exits"], 1)
        self.assertEqual(activity["test"]["exposure_share"], 0.5)
        self.assertAlmostEqual(activity["test"]["charged_cost_bps"], 20.0)
        self.assertAlmostEqual(activity["all"]["charged_cost_bps"], 30.0)

    def test_rejects_nonfinite_cost_and_nonbinary_position(self):
        with self.assertRaisesRegex(ValueError, "costs must be finite"):
            position_activity([("test", 1, float("nan"))])
        with self.assertRaisesRegex(ValueError, "binary positions"):
            position_activity([("test", 2, 0.0)])

    def test_selected_window_carries_opening_position(self):
        activity = position_activity([("test", 1, 0.0), ("test", 0, 0.001)],
                                     initial_position=1)["test"]
        self.assertEqual(activity["entries"], 0)
        self.assertEqual(activity["exits"], 1)
        self.assertEqual(activity["position_changes"], 1)
        self.assertEqual(activity["exposure_share"], 0.5)


if __name__ == "__main__":
    unittest.main()
