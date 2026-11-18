import unittest
from datetime import date, datetime, timedelta, timezone

from indicator_lab.backtest import run_backtest
from indicator_lab.baselines import aligned_momentum_returns, price_momentum_signals
from indicator_lab.models import MarketBar, Signal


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


if __name__ == "__main__":
    unittest.main()
