import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from indicator_lab.cli import main
from indicator_lab.compare import compare_reports
from indicator_lab.models import BacktestRow
from indicator_lab.report import write_report


def make_rows(symbol: str, start_day: int, returns: list[float]) -> list[BacktestRow]:
    rows = []
    for offset, value in enumerate(returns):
        session = date(2026, 1, start_day + offset)
        execution = datetime.combine(session, time(21), tzinfo=timezone.utc)
        rows.append(BacktestRow(
            symbol=symbol, decision_at=execution - timedelta(days=1),
            executed_at=execution, session_date=session,
            period_end=execution + timedelta(days=1),
            period_end_session_date=session + timedelta(days=1),
            score=2.0, position=1, gross_return=value,
            trading_cost=0.0, net_return=value,
            benchmark_return=value / 2, split="test",
        ))
    return rows


def provenance(currency: str, exchange: str) -> dict:
    return {
        "market": {"provider": "Fixture market prices", "currency": currency,
                   "exchange": exchange},
        "calendar": {"provider": "Fixture calendar", "timezone": "UTC"},
        "observations": {"provider": "Fixture observations", "availability_basis": "captured_at"},
    }


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.us, self.india, self.output = root / "us", root / "india", root / "comparison"
        self.write_sources()

    def write_sources(self, *, india_history=2, india_currency="INR"):
        write_report(make_rows("ABC", 5, [0.1, -0.02, 0.03]), self.us,
                     source="trends", metric="search_interest", test_start=date(2026, 1, 5),
                     threshold=1.0, history=2, max_age_days=7, cost_bps=10,
                     provenance=provenance("USD", "XNYS"))
        write_report(make_rows("XYZ", 6, [0.02, 0.04, -0.01]), self.india,
                     source="trends", metric="search_interest", test_start=date(2026, 1, 5),
                     threshold=1.0, history=india_history, max_age_days=7, cost_bps=10,
                     provenance=provenance(india_currency, "XNSE"))

    def test_common_window_recomputes_local_market_returns(self):
        json_path, html_path = compare_reports(self.us, self.india, self.output)
        result = json.loads(json_path.read_text())
        self.assertEqual(result["window"], {
            "start": "2026-01-06", "end": "2026-01-08",
            "definition": "full test return intervals within shared local-date bounds",
        })
        self.assertEqual(result["markets"]["us"]["strategy"]["periods"], 2)
        self.assertEqual(result["markets"]["india"]["strategy"]["periods"], 2)
        self.assertAlmostEqual(result["markets"]["us"]["strategy"]["total_return"],
                               (1 - 0.02) * (1 + 0.03) - 1)
        self.assertIn("without FX conversion", html_path.read_text())

    def test_rejects_tampered_period_ledger(self):
        with (self.us / "periods.csv").open("a", encoding="utf-8") as handle:
            handle.write("\n")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_different_rule_or_wrong_currency(self):
        self.write_sources(india_history=3)
        with self.assertRaisesRegex(ValueError, "history"):
            compare_reports(self.us, self.india, self.output)
        self.write_sources(india_currency="USD")
        with self.assertRaisesRegex(ValueError, "INR"):
            compare_reports(self.us, self.india, self.output)

    def test_cli_writes_comparison_outputs(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["compare", "--us", str(self.us), "--india", str(self.india),
                                   "--out", str(self.output)]), 0)
        self.assertTrue((self.output / "comparison.json").exists())
        self.assertTrue((self.output / "index.html").exists())


if __name__ == "__main__":
    unittest.main()
