import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from signal_meridian.backtest import run_backtest
from signal_meridian.calendar import load_calendar, validate_market_calendar
from signal_meridian.models import MarketBar, Signal


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "calendar.csv"

    def test_new_york_daylight_saving_and_india_close_times(self):
        self.path.write_text(
            "exchange,session_date,close_at\n"
            "XNYS,2026-01-05,2026-01-05T21:00:00Z\n"
            "XNYS,2026-03-09,2026-03-09T20:00:00Z\n", encoding="utf-8"
        )
        sessions = load_calendar(self.path, exchange="XNYS", timezone="America/New_York")
        bars = [MarketBar("ABC", session.close_at, 100.0) for session in sessions]
        mapped = validate_market_calendar(bars, sessions, symbol="ABC")
        self.assertEqual(mapped[sessions[1].close_at], date(2026, 3, 9))
        self.path.write_text(
            "exchange,session_date,close_at\n"
            "XNSE,2026-01-05,2026-01-05T10:00:00Z\n", encoding="utf-8"
        )
        india = load_calendar(self.path, exchange="XNSE", timezone="Asia/Kolkata")
        self.assertEqual(india[0].session_date, date(2026, 1, 5))

    def test_rejects_missing_market_session_and_wrong_close(self):
        self.path.write_text(
            "exchange,session_date,close_at\n"
            "XTEST,2026-01-05,2026-01-05T21:00:00Z\n"
            "XTEST,2026-01-06,2026-01-06T21:00:00Z\n"
            "XTEST,2026-01-07,2026-01-07T21:00:00Z\n", encoding="utf-8"
        )
        sessions = load_calendar(self.path, exchange="XTEST", timezone="UTC")
        bars = [MarketBar("ABC", sessions[0].close_at, 100),
                MarketBar("ABC", sessions[2].close_at, 101)]
        with self.assertRaisesRegex(ValueError, "missing market bar"):
            validate_market_calendar(bars, sessions, symbol="ABC")
        wrong = [MarketBar("ABC", datetime(2026, 1, 5, 20, tzinfo=timezone.utc), 100)]
        with self.assertRaisesRegex(ValueError, "absent from calendar"):
            validate_market_calendar(wrong, sessions, symbol="ABC")

    def test_split_uses_exchange_session_date(self):
        times = [datetime(2026, 1, day, 15, 30, tzinfo=timezone.utc)
                 for day in range(1, 5)]
        bars = [MarketBar("ABC", moment, 100 + i) for i, moment in enumerate(times)]
        signal = Signal("ABC", times[0], "trends", "interest", times[0], times[0], 10, 2)
        local_dates = {moment: date(2026, 1, day + 1) for moment, day in zip(times, range(1, 5))}
        rows = run_backtest(bars, [signal], symbol="ABC", test_start=date(2026, 1, 3),
                            session_dates=local_dates)
        self.assertEqual(rows[0].session_date, date(2026, 1, 3))
        self.assertEqual(rows[0].split, "test")
        self.assertEqual(rows[0].period_end_session_date, date(2026, 1, 4))


if __name__ == "__main__":
    unittest.main()
