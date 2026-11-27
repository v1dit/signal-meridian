import unittest
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from signal_meridian.backtest import run_backtest
from signal_meridian.controls import delayed_attention_control
from signal_meridian.models import MarketBar, Signal
from signal_meridian.report import write_report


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

    def test_report_audits_control_source_and_return_arithmetic(self):
        prices = [100, 100, 110, 121, 121, 133.1, 140, 141]
        bars = [MarketBar("ABC", BASE + timedelta(days=index), price)
                for index, price in enumerate(prices)]
        signals = [Signal("ABC", bars[index].close_at, "trends", "interest",
                          bars[index].close_at, bars[index].close_at, 50.0, score)
                   for index, score in ((0, 2.0), (2, 0.0), (3, 2.0))]
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 4),
                            threshold=1.0, cost_bps=10)
        control = delayed_attention_control(rows, signals, lag_sessions=2,
                                            threshold=1.0, cost_bps=10)
        self.assertEqual(control[3]["score"], "")
        self.assertEqual(control[4]["score"], 0.0)
        kwargs = dict(source="trends", metric="interest", test_start=date(2026, 1, 4),
                      threshold=1.0, history=2, cost_bps=10, synthetic=True,
                      control_lag_sessions=2)
        with tempfile.TemporaryDirectory() as root:
            write_report(rows, Path(root) / "valid", control_rows=control, **kwargs)
            for index, changes, error in (
                (2, {"score": 3.0}, "score disagrees"),
                (2, {"position": 0}, "position disagrees"),
                (2, {"trading_cost": 0.0}, "cost or return disagrees"),
                (2, {"net_return": 0.0}, "cost or return disagrees"),
                (2, {"source_decision_at": "", "source_available_at": "",
                     "score": "", "position": 0, "trading_cost": 0.0,
                     "net_return": 0.0}, "source presence disagrees"),
                (3, {"score": 0.0}, "score has no source"),
                (3, {"source_decision_at": rows[1].decision_at.isoformat(),
                     "source_available_at": rows[1].decision_at.isoformat(),
                     "score": 2.0}, "source presence disagrees"),
                (4, {"score": 1.0}, "score disagrees"),
                (4, {"source_available_at": rows[1].decision_at.isoformat()},
                 "lag or availability"),
            ):
                with self.subTest(index=index, changes=changes):
                    altered = [dict(item) for item in control]
                    altered[index].update(changes)
                    output = Path(root) / f"bad-{index}-{len(changes)}-{error}"
                    with self.assertRaisesRegex(ValueError, error):
                        write_report(rows, output, control_rows=altered, **kwargs)
                    self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
