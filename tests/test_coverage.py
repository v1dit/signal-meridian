import unittest
from datetime import date, datetime, timedelta, timezone

from indicator_lab.coverage import analyze_coverage
from indicator_lab.models import MarketBar, Observation
from indicator_lab.signals import build_spike_signals


BASE = datetime(2026, 1, 5, tzinfo=timezone.utc)


class CoverageTests(unittest.TestCase):
    def sample(self):
        bars = [MarketBar("ABC", BASE + timedelta(days=index, hours=21), 100.0)
                for index in range(8)]
        items = [Observation("trends", "ABC", "interest",
                             BASE + timedelta(days=index, hours=18),
                             BASE + timedelta(days=index, hours=18), float(index))
                 for index in (1, 2, 3)]
        # This later capture must not repair earlier missing coverage.
        items.append(Observation("trends", "ABC", "interest",
                                 BASE + timedelta(days=4, hours=18),
                                 BASE + timedelta(days=7, hours=18), 90.0))
        signals = build_spike_signals(bars, items, symbol="ABC", source="trends",
                                      metric="interest", history=2, max_age_days=1)
        return bars, items, signals

    def test_classifies_warmup_staleness_and_future_capture_at_decision_time(self):
        bars, items, signals = self.sample()
        result = analyze_coverage(bars, items, signals, symbol="ABC", source="trends",
                                  metric="interest", history=2, max_age_days=1,
                                  test_start=date(2026, 1, 9))
        self.assertEqual([row["status"] for row in result["rows"]], [
            "no_observation", "insufficient_history", "insufficient_history",
            "usable", "stale", "stale",
        ])
        self.assertEqual(result["rows"][4]["available_observations"], 3)
        self.assertEqual(result["rows"][4]["latest_available_at"],
                         (BASE + timedelta(days=3, hours=18)).isoformat())
        self.assertEqual(result["summary"]["test"]["statuses"]["usable"], 1)
        self.assertEqual(result["summary"]["all"]["decisions"], len(bars) - 2)

    def test_uses_exchange_session_date_and_checks_signal_agreement(self):
        bars, items, signals = self.sample()
        local_dates = {bar.close_at: bar.close_at.date() - timedelta(days=1)
                       for bar in bars}
        result = analyze_coverage(bars, items, signals, symbol="ABC", source="trends",
                                  metric="interest", history=2, max_age_days=1,
                                  test_start=date(2026, 1, 9), session_dates=local_dates)
        self.assertEqual(result["rows"][3]["split"], "train")
        self.assertEqual(result["summary"]["test"]["decisions"], 2)
        with self.assertRaisesRegex(ValueError, "disagrees"):
            analyze_coverage(bars, items, [], symbol="ABC", source="trends",
                             metric="interest", history=2, max_age_days=1,
                             test_start=date(2026, 1, 9))


if __name__ == "__main__":
    unittest.main()
