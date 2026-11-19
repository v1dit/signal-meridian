import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from indicator_lab.cli import main
from indicator_lab.models import MarketBar, Signal
from indicator_lab.provenance import sha256_file
from indicator_lab.walkforward import run_walk_forward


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


if __name__ == "__main__":
    unittest.main()
