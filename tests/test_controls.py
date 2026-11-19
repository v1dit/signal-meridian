import unittest
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from indicator_lab.backtest import run_backtest
from indicator_lab.controls import delayed_attention_control
from indicator_lab.models import MarketBar, Signal
from indicator_lab.report import write_report


BASE = datetime(2026, 1, 1, 21, tzinfo=timezone.utc)


class TemporalControlTests(unittest.TestCase):
    def test_uses_only_earlier_decisions_and_charges_transition_costs(self):
        prices = [100, 100, 110, 121, 121, 133.1, 140]
        bars = [MarketBar("ABC", BASE + timedelta(days=index), price)
                for index, price in enumerate(prices)]
        signals = [Signal("ABC", bars[index].close_at, "trends", "interest",
                          bars[index].close_at, bars[index].close_at, 50.0, 2.0)
                   for index in (0, 2)]
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 4),
                            threshold=1.0, cost_bps=10)
        control = delayed_attention_control(rows, signals, lag_sessions=2,
                                            threshold=1.0, cost_bps=10)
        self.assertEqual([item["position"] for item in control], [0, 0, 1, 0, 1])
        self.assertEqual([item["trading_cost"] for item in control],
                         [0, 0, 0.001, 0.001, 0.001])
        self.assertEqual(control[2]["source_decision_at"], bars[0].close_at.isoformat())
        self.assertEqual(control[2]["source_available_at"], bars[0].close_at.isoformat())
        self.assertEqual(control[3]["source_decision_at"], "")
        self.assertAlmostEqual(control[2]["net_return"], rows[2].benchmark_return - 0.001)
        self.assertTrue(all(item["executed_at"] == row.executed_at.isoformat()
                            for item, row in zip(control, rows)))

    def test_report_rejects_misdated_control_sources(self):
        bars = [MarketBar("ABC", BASE + timedelta(days=index), 100.0)
                for index in range(7)]
        signals = [Signal("ABC", bar.close_at, "trends", "interest",
                          bar.close_at, bar.close_at, 50.0, 2.0)
                   for bar in bars]
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 4))
        control = delayed_attention_control(rows, signals, lag_sessions=2,
                                            threshold=1.0, cost_bps=10)
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            kwargs = dict(source="trends", metric="interest", test_start=date(2026, 1, 4),
                          threshold=1.0, history=2, cost_bps=10, synthetic=True,
                          control_lag_sessions=2)
            wrong_lag = [dict(item) for item in control]
            wrong_lag[2]["source_decision_at"] = rows[1].decision_at.isoformat()
            with self.assertRaisesRegex(ValueError, "specified lag"):
                write_report(rows, output, control_rows=wrong_lag, **kwargs)
            future_capture = [dict(item) for item in control]
            future_capture[2]["source_available_at"] = rows[2].decision_at.isoformat()
            with self.assertRaisesRegex(ValueError, "after its source decision"):
                write_report(rows, output, control_rows=future_capture, **kwargs)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
