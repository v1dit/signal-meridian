import csv
import json
import unittest
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from signal_meridian.backtest import run_backtest
from signal_meridian.baselines import (aligned_momentum_ledger, aligned_momentum_returns,
                                     price_momentum_signals)
from signal_meridian.models import MarketBar, Signal
from signal_meridian.provenance import sha256_file
from signal_meridian.report import write_report


BASE = datetime(2026, 1, 5, 21, tzinfo=timezone.utc)


def bars_for(prices):
    return [MarketBar("ABC", BASE + timedelta(days=index), price)
            for index, price in enumerate(prices)]


class MomentumBaselineTests(unittest.TestCase):
    def test_earlier_momentum_score_does_not_use_future_prices(self):
        first = price_momentum_signals(bars_for([100, 110, 121, 130]),
                                       symbol="ABC", lookback=2)
        changed = price_momentum_signals(bars_for([100, 110, 121, 50]),
                                         symbol="ABC", lookback=2)
        self.assertAlmostEqual(first[0].score, 0.21)
        self.assertEqual(first[0].score, changed[0].score)
        self.assertEqual(first[0].available_at, first[0].decision_at)

    def test_baseline_aligns_to_signal_windows_and_charges_entry(self):
        bars = bars_for([100, 105, 110, 90, 95, 100, 105])
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 2)
        target = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6))
        values = aligned_momentum_returns(bars, target, symbol="ABC", lookback=2,
                                          cost_bps=10)
        self.assertEqual(len(values), len(target))
        self.assertEqual(values[:2], [0.0, 0.0])
        self.assertAlmostEqual(values[2], 95 / 90 - 1 - 0.001)

    def test_late_attention_start_resets_momentum_to_cash_and_records_prices(self):
        bars = bars_for([100, 105, 110, 115, 120, 125, 130])
        signal = Signal("ABC", bars[3].close_at, "trends", "interest",
                        bars[3].close_at, bars[3].close_at, 50, 2)
        target = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6))
        ledger = aligned_momentum_ledger(bars, target, symbol="ABC", lookback=2,
                                         cost_bps=10)
        self.assertEqual(ledger[0]["reference_close_at"], bars[1].close_at.isoformat())
        self.assertEqual(ledger[0]["decision_close"], bars[3].close)
        self.assertAlmostEqual(ledger[0]["score"], bars[3].close / bars[1].close - 1)
        self.assertEqual([item["position"] for item in ledger], [1, 1])
        self.assertEqual([item["trading_cost"] for item in ledger], [0.001, 0.0])
        self.assertAlmostEqual(ledger[0]["net_return"], target[0].benchmark_return - 0.001)
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            write_report(target, output, source="trends", metric="interest",
                         test_start=date(2026, 1, 6), threshold=1.0, history=2,
                         cost_bps=10, synthetic=True, momentum_rows=ledger,
                         momentum_lookback=2, market_bars=bars)
            summary = json.loads((output / "summary.json").read_text())
            self.assertEqual(summary["market_trace"]["ledger_sha256"],
                             sha256_file(output / "market_closes.csv"))
            with (output / "market_closes.csv").open(newline="", encoding="utf-8") as handle:
                trace = list(csv.DictReader(handle))
            self.assertEqual(trace[0]["close_at"], bars[1].close_at.isoformat())
            self.assertEqual(trace[-1]["close_at"], target[-1].period_end.isoformat())

    def test_long_lookback_stays_in_cash(self):
        bars = bars_for([100, 105, 110, 115])
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 2)
        target = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6))
        ledger = aligned_momentum_ledger(bars, target, symbol="ABC", lookback=10,
                                         cost_bps=10)
        self.assertEqual([item["net_return"] for item in ledger], [0.0, 0.0])
        self.assertTrue(all(item["reference_close_at"] == "" for item in ledger))
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            write_report(target, output, source="trends", metric="interest",
                         test_start=date(2026, 1, 6), threshold=1.0, history=2,
                         cost_bps=10, synthetic=True, momentum_rows=ledger,
                         momentum_lookback=10, market_bars=bars)
            with (output / "periods.csv").open(newline="", encoding="utf-8") as handle:
                periods = list(csv.DictReader(handle))
            self.assertTrue(all(row["momentum_position"] == "0" for row in periods))

    def test_near_zero_momentum_position_uses_market_prices(self):
        bars = bars_for([100, 100, 99.99999999995, 100, 101])
        signal = Signal("ABC", bars[0].close_at, "trends", "interest",
                        bars[0].close_at, bars[0].close_at, 50, 2)
        target = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6))
        ledger = aligned_momentum_ledger(bars, target, symbol="ABC", lookback=1,
                                         cost_bps=10)
        self.assertLess(ledger[2]["score"], 0)
        ledger[2].update(score=0.0, position=1, trading_cost=0.0,
                         net_return=target[2].benchmark_return)
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            with self.assertRaisesRegex(ValueError, "position disagrees"):
                write_report(target, output, source="trends", metric="interest",
                             test_start=date(2026, 1, 6), threshold=1.0, history=2,
                             cost_bps=10, synthetic=True, momentum_rows=ledger,
                             momentum_lookback=1, market_bars=bars)
            self.assertFalse(output.exists())

    def test_report_rejects_future_momentum_price_availability(self):
        bars = bars_for([100, 105, 110, 115, 120, 125, 130])
        signal = Signal("ABC", bars[3].close_at, "trends", "interest",
                        bars[3].close_at, bars[3].close_at, 50, 2)
        target = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6))
        ledger = aligned_momentum_ledger(bars, target, symbol="ABC", lookback=2,
                                         cost_bps=10)
        ledger[0]["available_at"] = bars[4].close_at.isoformat()
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            with self.assertRaisesRegex(ValueError, "after its decision"):
                write_report(target, output, source="trends", metric="interest",
                             test_start=date(2026, 1, 6), threshold=1.0, history=2,
                             cost_bps=10, synthetic=True, momentum_rows=ledger,
                             momentum_lookback=2, market_bars=bars)
            self.assertFalse(output.exists())

    def test_momentum_report_requires_original_market_bars(self):
        bars = bars_for([100, 105, 110, 115, 120, 125, 130])
        signal = Signal("ABC", bars[3].close_at, "trends", "interest",
                        bars[3].close_at, bars[3].close_at, 50, 2)
        target = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 6))
        ledger = aligned_momentum_ledger(bars, target, symbol="ABC", lookback=2,
                                         cost_bps=10)
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            with self.assertRaisesRegex(ValueError, "require source market bars"):
                write_report(target, output, source="trends", metric="interest",
                             test_start=date(2026, 1, 6), threshold=1.0, history=2,
                             cost_bps=10, synthetic=True, momentum_rows=ledger,
                             momentum_lookback=2)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
