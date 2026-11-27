import contextlib
from copy import deepcopy
from dataclasses import replace
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from signal_meridian.backtest import run_backtest
from signal_meridian.cli import main
from signal_meridian.coverage import analyze_coverage, write_coverage_diagnostic
from signal_meridian.models import MarketBar, Observation
from signal_meridian.observation_trace import load_observation_trace
from signal_meridian.provenance import sha256_file
from signal_meridian.report import write_report
from signal_meridian.signals import build_spike_signals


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

    def test_recent_capture_of_old_periods_remains_stale(self):
        bars = [MarketBar("ABC", BASE + timedelta(days=index, hours=21), 100.0)
                for index in range(7)]
        captured = BASE + timedelta(days=4, hours=18)
        items = [Observation("trends", "ABC", "interest",
                             BASE + timedelta(days=index, hours=18),
                             captured, float(index))
                 for index in range(3)]
        signals = build_spike_signals(bars, items, symbol="ABC", source="trends",
                                      metric="interest", history=2, max_age_days=1)
        self.assertEqual(signals, [])
        result = analyze_coverage(bars, items, signals, symbol="ABC", source="trends",
                                  metric="interest", history=2, max_age_days=1,
                                  test_start=date(2026, 1, 9))
        row = result["rows"][4]
        self.assertEqual(row["status"], "stale")
        self.assertEqual(row["available_observations"], 3)
        self.assertEqual(row["latest_observed_at"],
                         (BASE + timedelta(days=2, hours=18)).isoformat())
        self.assertEqual(row["latest_available_at"], captured.isoformat())
        self.assertGreater(row["age_days"], 2)

    def test_ordinary_report_accepts_warmup_and_stale_coverage(self):
        bars, items, signals = self.sample()
        coverage = analyze_coverage(bars, items, signals, symbol="ABC", source="trends",
                                    metric="interest", history=2, max_age_days=1,
                                    test_start=date(2026, 1, 9))
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 9))
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            write_report(rows, output, source="trends", metric="interest",
                         test_start=date(2026, 1, 9), threshold=1.0,
                         history=2, max_age_days=1, cost_bps=10,
                         synthetic=True, coverage=coverage, observations=items)
            self.assertEqual(json.loads((output / "summary.json").read_text())
                             ["coverage"]["summary"]["all"]["decisions"], 6)

    def test_ordinary_report_rejects_coverage_count_missing_a_source_row(self):
        bars, items, signals = self.sample()
        coverage = analyze_coverage(bars, items, signals, symbol="ABC", source="trends",
                                    metric="interest", history=2, max_age_days=1,
                                    test_start=date(2026, 1, 9))
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 9))
        coverage["rows"][1].update(status="no_observation", available_observations=0,
                                   latest_observed_at="", latest_available_at="", age_days="")
        for split in ("all", "train"):
            counts = coverage["summary"][split]["statuses"]
            counts["insufficient_history"] -= 1
            counts["no_observation"] += 1
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            with self.assertRaisesRegex(ValueError, "trace count disagrees"):
                write_report(rows, output, source="trends", metric="interest",
                             test_start=date(2026, 1, 9), threshold=1.0,
                             history=2, max_age_days=1, cost_bps=10,
                             synthetic=True, coverage=coverage, observations=items)
            self.assertFalse(output.exists())

    def test_ordinary_report_rejects_score_disagreeing_with_observation_trace(self):
        bars, items, signals = self.sample()
        coverage = analyze_coverage(bars, items, signals, symbol="ABC", source="trends",
                                    metric="interest", history=2, max_age_days=1,
                                    test_start=date(2026, 1, 9))
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 9))
        altered = [replace(rows[0], score=rows[0].score + 1), *rows[1:]]
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "report"
            with self.assertRaisesRegex(ValueError, "trace signal score disagrees"):
                write_report(altered, output, source="trends", metric="interest",
                             test_start=date(2026, 1, 9), threshold=1.0,
                             history=2, max_age_days=1, cost_bps=10,
                             synthetic=True, coverage=coverage, observations=items)
            self.assertFalse(output.exists())

    def test_synthetic_cli_writes_auditable_coverage_only_report(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "report"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([
                    "coverage-demo", "--data-dir", str(Path(folder) / "data"),
                    "--out", str(output),
                ]), 0)
            payload = json.loads((output / "coverage.json").read_text())
            self.assertTrue(payload["synthetic"])
            self.assertFalse(payload["backtest_performed"])
            self.assertEqual(payload["ledger_sha256"], sha256_file(output / "coverage.csv"))
            self.assertEqual(payload["observation_trace"]["ledger_sha256"],
                             sha256_file(output / "observations_trace.csv"))
            self.assertIn("NOT MARKET EVIDENCE", (output / "index.html").read_text())

    def test_standalone_writer_audits_no_signal_coverage_before_creating_files(self):
        bars = [MarketBar("ABC", BASE + timedelta(days=index, hours=21), 100.0)
                for index in range(5)]
        result = analyze_coverage(bars, [], [], symbol="ABC", source="trends",
                                  metric="interest", history=2, max_age_days=1,
                                  test_start=date(2026, 1, 7))
        self.assertTrue(all(item["status"] == "no_observation" for item in result["rows"]))
        kwargs = dict(symbol="ABC", source="trends", metric="interest", history=2,
                      max_age_days=1, test_start=date(2026, 1, 7), synthetic=True)
        with tempfile.TemporaryDirectory() as root:
            valid = Path(root) / "valid"
            write_coverage_diagnostic(result, valid, observations=[], **kwargs)
            self.assertTrue((valid / "coverage.csv").exists())
            metadata = json.loads((valid / "coverage.json").read_text())["observation_trace"]
            self.assertEqual(metadata["observations"], 0)
            self.assertEqual(load_observation_trace(
                valid / "observations_trace.csv", metadata,
                source="trends", symbol="ABC", metric="interest"), [])
            for name, mutate, error in (
                ("status", lambda item: item["rows"][0].update(status="usable"),
                 "status disagrees"),
                ("source", lambda item: item["rows"][0].update(latest_observed_at=BASE.isoformat()),
                 "without observations has source fields"),
                ("summary", lambda item: item["summary"]["all"].update(decisions=1),
                 "summary counts disagree"),
            ):
                with self.subTest(name=name):
                    altered = deepcopy(result)
                    mutate(altered)
                    output = Path(root) / name
                    with self.assertRaisesRegex(ValueError, error):
                        write_coverage_diagnostic(altered, output, observations=[], **kwargs)
                    self.assertFalse(output.exists())

    def test_standalone_writer_recounts_sparse_source_without_usable_signal(self):
        bars = [MarketBar("ABC", BASE + timedelta(days=index, hours=21), 100.0)
                for index in range(5)]
        item = Observation("trends", "ABC", "interest", BASE + timedelta(hours=18),
                           BASE + timedelta(hours=18), 10.0)
        result = analyze_coverage(bars, [item], [], symbol="ABC", source="trends",
                                  metric="interest", history=2, max_age_days=7,
                                  test_start=date(2026, 1, 7))
        self.assertEqual(result["summary"]["all"]["statuses"]["usable"], 0)
        kwargs = dict(symbol="ABC", source="trends", metric="interest", history=2,
                      max_age_days=7, test_start=date(2026, 1, 7), synthetic=True)
        with tempfile.TemporaryDirectory() as root:
            valid = Path(root) / "valid"
            write_coverage_diagnostic(result, valid, observations=[item], **kwargs)
            self.assertEqual(json.loads((valid / "coverage.json").read_text())
                             ["observation_trace"]["observations"], 1)
            altered = deepcopy(result)
            for row in altered["rows"]:
                row["available_observations"] = 2
            output = Path(root) / "bad"
            with self.assertRaisesRegex(ValueError, "trace count disagrees"):
                write_coverage_diagnostic(altered, output, observations=[item], **kwargs)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
