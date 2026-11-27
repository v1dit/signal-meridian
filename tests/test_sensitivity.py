import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from signal_meridian.cli import main
from signal_meridian.demo import write_demo_data
from signal_meridian.io import load_market, load_observations
from signal_meridian.provenance import sha256_file
from signal_meridian.sensitivity import run_sensitivity, verify_sensitivity, write_sensitivity


class SensitivityTests(unittest.TestCase):
    def write_demo_report(self, root: Path) -> Path:
        output = root / "report"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "sensitivity-demo", "--data-dir", str(root / "data"),
                "--out", str(output), "--histories", "10,20",
                "--thresholds", "0,1", "--costs-bps", "0,25",
            ]), 0)
        return output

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

    def test_verifies_saved_grid_and_dashboard_without_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            report = self.write_demo_report(Path(folder))
            before = {path.name: sha256_file(path) for path in report.iterdir()}
            payload = json.loads((report / "sensitivity.json").read_text())
            self.assertEqual(payload["dashboard_sha256"], sha256_file(report / "index.html"))
            result = verify_sensitivity(report)
            self.assertEqual(result["scenarios"], 8)
            self.assertTrue(result["dashboard_verified"])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["sensitivity-verify", "--report", str(report)]), 0)
            self.assertIn("DEMO (synthetic): 8 sensitivity scenarios", output.getvalue())
            self.assertIn("dashboard: verified", output.getvalue())
            self.assertEqual(before, {path.name: sha256_file(path)
                                      for path in report.iterdir()})
            with self.assertRaisesRegex(ValueError, "requires market, observations"):
                verify_sensitivity(report, market_path=Path(folder) / "data" / "market.csv")

    def test_rejects_rehashed_bad_grid_arithmetic_and_breadth(self):
        with tempfile.TemporaryDirectory() as folder:
            report = self.write_demo_report(Path(folder))
            grid_path = report / "sensitivity-grid.csv"
            with grid_path.open("a", encoding="utf-8") as handle:
                handle.write("\n")
            with self.assertRaisesRegex(ValueError, "sensitivity grid hash mismatch"):
                verify_sensitivity(report)
            with grid_path.open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields, rows = reader.fieldnames, list(reader)
            rows[0]["test_return_gap"] = "0.99"
            with grid_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            metadata_path = report / "sensitivity.json"
            payload = json.loads(metadata_path.read_text())
            payload["grid_sha256"] = sha256_file(grid_path)
            metadata_path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "matched-window metrics disagree"):
                verify_sensitivity(report)
            report = self.write_demo_report(Path(folder))
            payload = json.loads(metadata_path.read_text())
            payload["breadth"]["scenario_count"] = 1
            metadata_path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "breadth counts disagree"):
                verify_sensitivity(report)

    def test_rejects_changed_or_missing_dashboard_and_labels_legacy(self):
        with tempfile.TemporaryDirectory() as folder:
            report = self.write_demo_report(Path(folder))
            dashboard = report / "index.html"
            dashboard.write_text("<h1>Stale sensitivity</h1>")
            with self.assertRaisesRegex(ValueError, "dashboard hash mismatch"):
                verify_sensitivity(report)
            dashboard.unlink()
            with self.assertRaisesRegex(ValueError, "dashboard is missing"):
                verify_sensitivity(report)
            metadata_path = report / "sensitivity.json"
            payload = json.loads(metadata_path.read_text())
            del payload["dashboard_sha256"]
            metadata_path.write_text(json.dumps(payload))
            self.assertFalse(verify_sensitivity(report)["dashboard_verified"])


if __name__ == "__main__":
    unittest.main()
