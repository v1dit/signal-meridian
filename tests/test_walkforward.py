import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from signal_meridian.cli import main
from signal_meridian.models import MarketBar, Signal
from signal_meridian.provenance import sha256_file
from signal_meridian.walkforward import run_walk_forward, verify_walk_forward


BASE = datetime(2026, 1, 1, 21, tzinfo=timezone.utc)


def sample_bars(prices):
    return [MarketBar("ABC", BASE + timedelta(days=index), price)
            for index, price in enumerate(prices)]


def sample_signals(bars):
    return [Signal("ABC", bar.close_at, "trends", "interest", bar.close_at,
                   bar.close_at, 50.0, 1.0) for bar in bars]


def evaluate(prices, thresholds, cost_bps=10):
    bars = sample_bars(prices)
    return run_walk_forward(
        bars, sample_signals(bars), symbol="ABC", source="trends", metric="interest",
        history=2, max_age_days=7, thresholds=thresholds,
        initial_train_periods=2, test_periods_per_fold=2, cost_bps=cost_bps,
    )


class WalkForwardTests(unittest.TestCase):
    def write_demo_report(self, root: Path) -> Path:
        output = root / "report"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "walk-forward-demo", "--data-dir", str(root / "data"),
                "--out", str(output), "--initial-train-periods", "30",
                "--test-periods-per-fold", "10",
            ]), 0)
        return output

    def test_future_prices_cannot_change_first_fold_selection(self):
        first = evaluate([100, 100, 120, 110, 130, 140, 150, 160, 170], [0.0, 2.0])
        changed = evaluate([100, 100, 120, 110, 50, 40, 30, 20, 10], [0.0, 2.0])
        self.assertEqual(first["folds"][0]["chosen_threshold"],
                         changed["folds"][0]["chosen_threshold"])
        for fold in first["folds"]:
            self.assertLessEqual(fold["latest_training_period_end"],
                                 fold["threshold_chosen_at"])

    def test_first_test_trade_pays_cost_from_cash(self):
        result = evaluate([100, 101, 102, 103, 104, 105, 106, 107, 108], [0.0])
        first = result["periods"][0]
        self.assertEqual(first["position"], 1)
        self.assertAlmostEqual(first["trading_cost"], 0.001)
        self.assertAlmostEqual(first["net_return"], first["gross_return"] - 0.001)
        self.assertEqual(result["periods"][1]["trading_cost"], 0.0)

    def test_rejects_signals_from_a_different_source_or_metric(self):
        bars = sample_bars([100, 101, 102, 103, 104, 105, 106, 107, 108])
        signals = sample_signals(bars)
        signals[3] = Signal("ABC", bars[3].close_at, "reddit", "mention_count",
                            bars[3].close_at, bars[3].close_at, 50.0, 1.0)
        with self.assertRaisesRegex(ValueError, "different source or metric"):
            run_walk_forward(
                bars, signals, symbol="ABC", source="trends", metric="interest",
                history=2, max_age_days=7, thresholds=[0.0],
                initial_train_periods=2, test_periods_per_fold=2, cost_bps=10,
            )

    def test_demo_cli_writes_auditable_synthetic_results(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "report"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([
                    "walk-forward-demo", "--data-dir", str(Path(folder) / "data"),
                    "--out", str(output), "--initial-train-periods", "30",
                    "--test-periods-per-fold", "10",
                ]), 0)
            payload = json.loads((output / "walk-forward.json").read_text())
            self.assertTrue(payload["synthetic"])
            self.assertIsNone(payload["experiment_spec"])
            self.assertGreater(len(payload["folds"]), 1)
            self.assertEqual(payload["periods_sha256"],
                             sha256_file(output / "walk-forward-periods.csv"))
            html = (output / "index.html").read_text()
            self.assertIn("SYNTHETIC DEMO · NOT MARKET EVIDENCE", html)
            self.assertIn("Latest completed training return", html)
            self.assertIn(payload["folds"][0]["threshold_chosen_at"], html)
            self.assertIn("Cumulative out-of-sample equity", html)

    def test_verifies_saved_folds_and_dashboard_without_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            output = self.write_demo_report(Path(folder))
            before = {path.name: sha256_file(path) for path in output.iterdir()}
            payload = json.loads((output / "walk-forward.json").read_text())
            self.assertEqual(payload["dashboard_sha256"], sha256_file(output / "index.html"))
            result = verify_walk_forward(output)
            self.assertEqual(result["folds"], len(payload["folds"]))
            self.assertTrue(result["dashboard_verified"])
            with contextlib.redirect_stdout(io.StringIO()) as text:
                self.assertEqual(main(["walk-forward-verify", "--report", str(output)]), 0)
            self.assertIn("complete folds", text.getvalue())
            self.assertIn("dashboard: verified", text.getvalue())
            self.assertEqual(before, {path.name: sha256_file(path)
                                      for path in output.iterdir()})
            with self.assertRaisesRegex(ValueError, "requires market, observations"):
                verify_walk_forward(output, market_path=Path(folder) / "data" / "market.csv")

    def test_rejects_rehashed_bad_return_and_future_training_cutoff(self):
        with tempfile.TemporaryDirectory() as folder:
            output = self.write_demo_report(Path(folder))
            periods_path = output / "walk-forward-periods.csv"
            with periods_path.open("a", encoding="utf-8") as handle:
                handle.write("\n")
            with self.assertRaisesRegex(ValueError, "period hash mismatch"):
                verify_walk_forward(output)
            with periods_path.open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields, rows = reader.fieldnames, list(reader)
            rows[0]["net_return"] = "0.99"
            with periods_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            metadata_path = output / "walk-forward.json"
            payload = json.loads(metadata_path.read_text())
            payload["periods_sha256"] = sha256_file(periods_path)
            metadata_path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "return disagrees"):
                verify_walk_forward(output)
            output = self.write_demo_report(Path(folder))
            payload = json.loads(metadata_path.read_text())
            payload["folds"][0]["latest_training_period_end"] = "2099-01-01T00:00:00Z"
            metadata_path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "fold 1 timing or metrics disagree"):
                verify_walk_forward(output)

    def test_rejects_changed_dashboard_and_labels_unbound_legacy(self):
        with tempfile.TemporaryDirectory() as folder:
            output = self.write_demo_report(Path(folder))
            dashboard = output / "index.html"
            dashboard.write_text("<h1>Stale folds</h1>")
            with self.assertRaisesRegex(ValueError, "dashboard hash mismatch"):
                verify_walk_forward(output)
            dashboard.unlink()
            with self.assertRaisesRegex(ValueError, "dashboard is missing"):
                verify_walk_forward(output)
            metadata_path = output / "walk-forward.json"
            payload = json.loads(metadata_path.read_text())
            del payload["dashboard_sha256"]
            metadata_path.write_text(json.dumps(payload))
            self.assertFalse(verify_walk_forward(output)["dashboard_verified"])


if __name__ == "__main__":
    unittest.main()
