import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from indicator_lab.cli import main
from indicator_lab.demo import write_demo_data
from indicator_lab.io import load_market, load_observations
from indicator_lab.provenance import sha256_file
from indicator_lab.sensitivity import run_sensitivity, write_sensitivity


class SensitivityTests(unittest.TestCase):
    def test_scenarios_use_common_windows_and_costs_reduce_same_rule_return(self):
        with tempfile.TemporaryDirectory() as folder:
            market, observations = write_demo_data(Path(folder) / "data")
            result = run_sensitivity(
                load_market(market), load_observations(observations),
                symbol="DEMO", source="trends", metric="search_interest",
                test_start=date(2024, 7, 1), histories=[10, 20],
                thresholds=[0.0, 1.0], costs_bps=[0.0, 25.0],
            )
            self.assertEqual(len(result["grid"]), 8)
            breadth = result["breadth"]
            self.assertEqual(breadth["unique_rules"], 4)
            self.assertEqual(breadth["scenario_count"], 8)
            self.assertEqual([item["cost_bps"] for item in breadth["by_cost"]], [0.0, 25.0])
            for item in breadth["by_cost"]:
                self.assertEqual(item["above_benchmark"] + item["equal_to_benchmark"]
                                 + item["below_benchmark"], 4)
                self.assertLessEqual(breadth["above_benchmark_at_all_costs"],
                                     item["above_benchmark"])
            self.assertEqual(len({(row["train_periods"], row["test_periods"],
                                   row["test_benchmark_return"])
                                  for row in result["grid"]}), 1)
            self.assertGreater(result["common_window"]["train_periods"], 0)
            self.assertGreater(result["common_window"]["test_periods"], 0)
            by_rule = {(row["history"], row["threshold"], row["cost_bps"]): row
                       for row in result["grid"]}
            for history in (10, 20):
                for threshold in (0.0, 1.0):
                    free = by_rule[history, threshold, 0.0]
                    costly = by_rule[history, threshold, 25.0]
                    self.assertEqual(free["test_exposure"], costly["test_exposure"])
                    self.assertEqual(free["test_turnover"], costly["test_turnover"])
                    self.assertLessEqual(costly["test_total_return"],
                                         free["test_total_return"])
                    self.assertAlmostEqual(costly["test_total_cost"],
                                           costly["test_turnover"] * 25 / 10_000)

    def test_rejects_duplicate_grid_cells_and_absent_train_split(self):
        with tempfile.TemporaryDirectory() as folder:
            market, observations = write_demo_data(folder)
            bars, items = load_market(market), load_observations(observations)
            options = dict(symbol="DEMO", source="trends", metric="search_interest",
                           test_start=date(2024, 7, 1), histories=[10],
                           thresholds=[0.0], costs_bps=[10.0])
            with self.assertRaisesRegex(ValueError, "unique"):
                run_sensitivity(bars, items, **(options | {"histories": [10, 10]}))
            with self.assertRaisesRegex(ValueError, "train and test"):
                run_sensitivity(bars, items, **(options | {"test_start": date(2024, 1, 1)}))

    def test_demo_cli_writes_hash_bound_synthetic_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "report"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([
                    "sensitivity-demo", "--data-dir", str(Path(folder) / "data"),
                    "--out", str(out), "--histories", "10,20",
                    "--thresholds", "0,1", "--costs-bps", "0,25",
                ]), 0)
            report = json.loads((out / "sensitivity.json").read_text())
            with (out / "sensitivity-grid.csv").open(newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertTrue(report["synthetic"])
            self.assertIsNone(report["provenance"])
            self.assertIsNone(report["experiment_spec"])
            self.assertEqual(report["grid_count"], len(rows))
            self.assertEqual(report["grid_sha256"], sha256_file(out / "sensitivity-grid.csv"))
            self.assertIn("no best scenario selected", report["config"]["purpose"])
            html = (out / "index.html").read_text()
            self.assertIn("SYNTHETIC DEMO · NOT MARKET EVIDENCE", html)
            self.assertIn("All cells shown.", html)
            self.assertIn("Pattern across the grid", html)
            self.assertIn("not p-values", html)
            self.assertEqual(html.count('class="matrix-panel"'), 2)
            self.assertIn(report["grid_sha256"], html)
            self.assertNotIn("best scenario", html.lower())
            with self.assertRaisesRegex(ValueError, "requires provenance"):
                write_sensitivity({"grid": rows}, Path(folder) / "bad")


if __name__ == "__main__":
    unittest.main()
