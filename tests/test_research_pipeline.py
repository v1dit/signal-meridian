import csv
import tempfile
import unittest
import contextlib
import io
import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from signal_meridian.backtest import run_backtest
from signal_meridian.cli import main
from signal_meridian.io import load_market, load_observations
from signal_meridian.metrics import series_metrics, summarize
from signal_meridian.models import MarketBar, Observation, Signal
from signal_meridian.provenance import sha256_file
from signal_meridian.report import write_report
from signal_meridian.signals import build_spike_signals


BASE = datetime(2026, 1, 5, 21, tzinfo=timezone.utc)


def bar(day: int, close: float) -> MarketBar:
    return MarketBar("ABC", BASE + timedelta(days=day), close)


def observation(day: int, value: float, lag_days: int = 0) -> Observation:
    observed = BASE + timedelta(days=day, hours=-4)
    return Observation("trends", "ABC", "interest", observed,
                       observed + timedelta(days=lag_days), value)


class CsvValidationTests(unittest.TestCase):
    def test_rejects_naive_timestamps_and_duplicate_bars(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "market.csv"
            path.write_text("symbol,close_at,close\nABC,2026-01-05T21:00:00,100\n")
            with self.assertRaisesRegex(ValueError, "UTC offset"):
                load_market(path)
            path.write_text("symbol,close_at,close\nABC,2026-01-05T21:00:00Z,100\n"
                            "ABC,2026-01-05T21:00:00+00:00,101\n")
            with self.assertRaisesRegex(ValueError, "duplicate market bar"):
                load_market(path)

    def test_rejects_observation_that_precedes_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "observations.csv"
            path.write_text("source,symbol,metric,observed_at,available_at,value\n"
                            "trends,ABC,interest,2026-01-06T00:00:00Z,2026-01-05T00:00:00Z,50\n")
            with self.assertRaisesRegex(ValueError, "cannot precede"):
                load_observations(path)


class SignalTests(unittest.TestCase):
    def test_rejects_signal_with_future_measurement_or_nonfinite_score(self):
        decision = BASE + timedelta(days=2)
        with self.assertRaisesRegex(ValueError, "cannot precede observed_at"):
            Signal("ABC", decision, "trends", "interest",
                   decision, decision - timedelta(days=1), 50, 1.0)
        with self.assertRaisesRegex(ValueError, "must be finite"):
            Signal("ABC", decision, "trends", "interest",
                   decision, decision, 50, float("nan"))

    def test_late_observation_is_invisible_until_available(self):
        bars = [bar(day, 100) for day in range(7)]
        observations = [observation(0, 10), observation(1, 20),
                        observation(2, 30, lag_days=3)]
        signals = build_spike_signals(bars, observations, symbol="ABC",
                                      source="trends", metric="interest", history=2)
        self.assertEqual([signal.decision_at for signal in signals], [bars[5].close_at, bars[6].close_at])
        self.assertTrue(all(signal.available_at <= signal.decision_at for signal in signals))

    def test_signal_uses_prior_values_not_current_value_in_normalizer(self):
        bars = [bar(day, 100) for day in range(4)]
        observations = [observation(0, 10), observation(1, 20), observation(2, 100)]
        signals = build_spike_signals(bars, observations, symbol="ABC",
                                      source="trends", metric="interest", history=2)
        self.assertEqual(signals[0].score, 17.0)

    def test_delayed_backfill_does_not_replace_latest_measured_period(self):
        bars = [bar(day, 100) for day in range(7)]
        observations = [observation(0, 10), observation(1, 20),
                        observation(2, 40), observation(-1, 1000, lag_days=4)]
        signals = build_spike_signals(bars, observations, symbol="ABC",
                                      source="trends", metric="interest",
                                      history=2, max_age_days=2)
        self.assertEqual([signal.decision_at for signal in signals],
                         [bars[2].close_at, bars[3].close_at])
        self.assertEqual([signal.value for signal in signals], [40, 40])
        self.assertEqual([signal.score for signal in signals], [5, 5])

    def test_late_prior_period_enters_baseline_in_measured_order(self):
        bars = [bar(day, 100) for day in range(6)]
        observations = [observation(0, 10), observation(2, 30),
                        observation(3, 100), observation(1, 20, lag_days=3)]
        signals = build_spike_signals(bars, observations, symbol="ABC",
                                      source="trends", metric="interest",
                                      history=2, max_age_days=2)
        by_decision = {signal.decision_at: signal for signal in signals}
        self.assertEqual(by_decision[bars[3].close_at].score, 8)
        self.assertEqual(by_decision[bars[4].close_at].score, 15)


class BacktestTests(unittest.TestCase):
    def test_rejects_costs_that_make_an_unfunded_return(self):
        bars = [bar(day, 100) for day in range(3)]
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 2.0)
        with self.assertRaisesRegex(ValueError, "net return cannot fall below -100%"):
            run_backtest(bars, [signal], symbol="ABC",
                         test_start=date(2026, 1, 6), cost_bps=12_000)

    def test_trade_uses_next_close_and_next_return(self):
        bars = [bar(0, 100), bar(1, 110), bar(2, 121), bar(3, 100)]
        item = observation(0, 80)
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        item.observed_at, item.available_at, 80, 2.0)
        rows = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6), cost_bps=10)
        self.assertEqual(rows[0].executed_at, bars[1].close_at)
        self.assertEqual(rows[0].execution_close, bars[1].close)
        self.assertEqual(rows[0].period_end_close, bars[2].close)
        self.assertAlmostEqual(rows[0].benchmark_return, 0.1)
        self.assertAlmostEqual(rows[0].net_return, 0.099)
        self.assertEqual(rows[1].position, 0)
        self.assertAlmostEqual(rows[1].trading_cost, 0.001)
        self.assertEqual(rows[0].split, "test")
        for changes in ({"execution_close": 0.0}, {"period_end_close": float("nan")}):
            with self.subTest(changes=changes), self.assertRaisesRegex(
                ValueError, "market closes must be finite and positive"
            ):
                replace(rows[0], **changes)

    def test_zero_score_signal_differs_from_missing_signal_at_zero_threshold(self):
        bars = [bar(day, 100 + day) for day in range(4)]
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 0.0)
        rows = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6),
                            threshold=0.0, cost_bps=10)
        self.assertEqual([row.position for row in rows], [1, 0])
        self.assertIsNotNone(rows[0].signal_available_at)
        self.assertIsNone(rows[1].signal_available_at)
        self.assertEqual([row.score for row in rows], [0.0, 0.0])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "report"
            write_report(rows, output, source="trends", metric="interest",
                         test_start=date(2026, 1, 6), threshold=0.0, history=2,
                         cost_bps=10, synthetic=True)
            with (output / "periods.csv").open(newline="", encoding="utf-8") as handle:
                ledger = list(csv.DictReader(handle))
            self.assertTrue(ledger[0]["signal_available_at"])
            self.assertEqual(ledger[1]["signal_available_at"], "")
            html = (output / "index.html").read_text()
            self.assertIn("<td>1</td><td>+0.00</td>", html)
            self.assertIn("<td>0</td><td>—</td>", html)

    def test_report_rejects_strategy_return_inconsistent_with_position(self):
        bars = [bar(day, 100 + day) for day in range(4)]
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 2.0)
        rows = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6),
                            threshold=1.0, cost_bps=10)
        bad_rows = [replace(rows[0], net_return=0.8), rows[1]]
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "report"
            with self.assertRaisesRegex(ValueError, "disagrees with rule"):
                write_report(bad_rows, output, source="trends", metric="interest",
                             test_start=date(2026, 1, 6), threshold=1.0, history=2,
                             cost_bps=10, synthetic=True)
            self.assertFalse(output.exists())

    def test_report_rejects_inconsistent_return_intervals_and_split(self):
        bars = [bar(day, 100 + day) for day in range(4)]
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 2.0)
        rows = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6),
                            threshold=1.0, cost_bps=10)
        for changes, error in (
            ({"period_end": rows[0].executed_at}, "must follow decision"),
            ({"period_end": rows[0].period_end + timedelta(hours=1)},
             "not consecutive"),
            ({"period_end_session_date": rows[0].session_date}, "must follow decision"),
            ({"split": "train"}, "split disagrees"),
        ):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "report"
                bad_rows = [replace(rows[0], **changes), rows[1]]
                with self.assertRaisesRegex(ValueError, error):
                    write_report(bad_rows, output, source="trends", metric="interest",
                                 test_start=date(2026, 1, 6), threshold=1.0,
                                 history=2, cost_bps=10, synthetic=True)
                self.assertFalse(output.exists())

    def test_report_rejects_unverified_benchmark_or_broken_close_path(self):
        bars = [bar(day, 100 + day) for day in range(4)]
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 2.0)
        rows = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6),
                            threshold=1.0, cost_bps=10)
        changed = (
            ([replace(rows[0], benchmark_return=0.8), rows[1]], "benchmark return"),
            ([replace(rows[0], period_end_close=122.0), rows[1]], "benchmark return"),
            ([rows[0], replace(rows[1], execution_close=rows[1].execution_close * 2,
                              period_end_close=rows[1].period_end_close * 2)],
             "market close changes"),
        )
        for bad_rows, error in changed:
            with self.subTest(error=error, row=bad_rows), tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "report"
                with self.assertRaisesRegex(ValueError, error):
                    write_report(bad_rows, output, source="trends", metric="interest",
                                 test_start=date(2026, 1, 6), threshold=1.0,
                                 history=2, cost_bps=10, synthetic=True)
                self.assertFalse(output.exists())

    def test_summary_keeps_test_separate(self):
        bars = [bar(0, 100), bar(1, 100), bar(2, 110), bar(3, 100)]
        item = observation(0, 80)
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        item.observed_at, item.available_at, 80, 2.0)
        rows = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 7), cost_bps=0)
        summary = summarize(rows)
        self.assertEqual(summary["train"]["strategy"]["periods"], 1)
        self.assertEqual(summary["test"]["strategy"]["periods"], 1)
        self.assertEqual(summary["test"]["strategy"]["total_return"], 0)

    def test_metrics_reject_nonfinite_or_below_total_loss_returns(self):
        self.assertEqual(series_metrics([-1.0])["total_return"], -1.0)
        for returns in ([-1.01], [float("nan")], [float("inf")]):
            with self.subTest(returns=returns), self.assertRaisesRegex(
                ValueError, "returns must be finite and cannot fall below -100%"
            ):
                series_metrics(returns)
        with self.assertRaisesRegex(ValueError, "annualized return must remain finite"):
            series_metrics([1_000_000.0])


class EndToEndTests(unittest.TestCase):
    def test_demo_produces_separate_test_metrics_and_offline_report(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            output = Path(folder) / "report"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["demo", "--data-dir", str(data), "--out", str(output)]), 0)
            summary = json.loads((output / "summary.json").read_text())
            self.assertTrue(summary["config"]["synthetic"])
            self.assertEqual(summary["periods_sha256"], sha256_file(output / "periods.csv"))
            self.assertGreater(summary["metrics"]["test"]["strategy"]["periods"], 0)
            self.assertEqual(summary["metrics"]["test"]["momentum"]["periods"],
                             summary["metrics"]["test"]["strategy"]["periods"])
            self.assertEqual(summary["metrics"]["test"]["delayed_attention"]["periods"],
                             summary["metrics"]["test"]["strategy"]["periods"])
            self.assertEqual(summary["control"]["lag_sessions"], 5)
            self.assertGreater(summary["coverage"]["summary"]["test"]["decisions"], 0)
            self.assertEqual(summary["coverage"]["ledger_sha256"],
                             sha256_file(output / "coverage.csv"))
            self.assertEqual(summary["observation_trace"]["ledger_sha256"],
                             sha256_file(output / "observations_trace.csv"))
            with (output / "observations_trace.csv").open(newline="", encoding="utf-8") as handle:
                trace = list(csv.DictReader(handle))
            self.assertEqual(len(trace), summary["observation_trace"]["observations"])
            self.assertTrue(all(row["source"] == "trends" for row in trace))
            self.assertGreater(summary["coverage"]["summary"]["all"]["decisions"],
                               summary["periods"])
            self.assertIn("SYNTHETIC DEMO", (output / "index.html").read_text())
            self.assertIn("Source coverage", (output / "index.html").read_text())
            self.assertIn("Delayed attention control", (output / "index.html").read_text())
            self.assertTrue((output / "periods.csv").exists())
            with (output / "periods.csv").open(newline="", encoding="utf-8") as handle:
                periods = list(csv.DictReader(handle))
            self.assertIn("execution_close", periods[0])
            self.assertIn("period_end_close", periods[0])
            for period in periods:
                self.assertAlmostEqual(
                    float(period["benchmark_return"]),
                    float(period["period_end_close"]) / float(period["execution_close"]) - 1,
                )
            self.assertIn("control_source_available_at", periods[0])
            self.assertIn("control_net_return", periods[0])
            self.assertIn("momentum_reference_close_at", periods[0])
            self.assertIn("momentum_net_return", periods[0])
            self.assertEqual(summary["momentum"]["policy"], "aligned_cash_start_v1")
            self.assertIn("Position activity", (output / "index.html").read_text())
            for name in ("strategy", "momentum", "delayed_attention"):
                self.assertEqual(summary["activity"]["test"][name]["periods"],
                                 summary["metrics"]["test"][name]["periods"])
                self.assertEqual(summary["activity"]["test"][name]["position_changes"],
                                 summary["activity"]["test"][name]["entries"]
                                 + summary["activity"]["test"][name]["exits"])
            self.assertAlmostEqual(
                summary["activity"]["test"]["strategy"]["charged_cost_bps"],
                sum(float(row["trading_cost"]) * 10_000 for row in periods
                    if row["split"] == "test"),
            )


if __name__ == "__main__":
    unittest.main()
