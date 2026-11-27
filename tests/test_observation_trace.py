import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from signal_meridian.backtest import run_backtest
from signal_meridian.cli import main
from signal_meridian.compare import compare_reports
from signal_meridian.coverage import analyze_coverage
from signal_meridian.models import MarketBar, Observation
from signal_meridian.observation_trace import (audit_coverage_against_trace,
                                             audit_signals_against_trace,
                                             load_observation_trace,
                                             select_observation_trace,
                                             write_observation_trace)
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


class ObservationTraceTests(unittest.TestCase):
    def sample(self):
        bars = [bar(day, 100 + day) for day in range(7)]
        observations = [observation(0, 10), observation(1, 20), observation(2, 40),
                        observation(-1, 5, lag_days=5),
                        observation(3, 50, lag_days=10)]
        signals = build_spike_signals(bars, observations, symbol="ABC", source="trends",
                                      metric="interest", history=2)
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 9))
        return observations, rows

    def test_selects_only_values_available_by_final_decision(self):
        observations, rows = self.sample()
        trace = select_observation_trace(observations, rows, source="trends", metric="interest")
        self.assertEqual(len(trace), 4)
        self.assertLess(trace[-1].observed_at, trace[0].observed_at)
        self.assertTrue(all(item.available_at <= rows[-1].decision_at for item in trace))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "observations_trace.csv"
            metadata = write_observation_trace(trace, path,
                                               through_decision_at=rows[-1].decision_at)
            self.assertEqual(metadata["ledger_sha256"], sha256_file(path))
            self.assertEqual(load_observation_trace(path, metadata, source="trends",
                                                    symbol="ABC", metric="interest"), trace)
            with path.open("a", encoding="utf-8") as handle:
                handle.write("\n")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                load_observation_trace(path, metadata, source="trends",
                                       symbol="ABC", metric="interest")

    def test_rejects_rehashed_reordered_trace(self):
        observations, rows = self.sample()
        trace = select_observation_trace(observations, rows, source="trends", metric="interest")
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "observations_trace.csv"
            metadata = write_observation_trace(trace, path,
                                               through_decision_at=rows[-1].decision_at)
            with path.open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields, ledger = reader.fieldnames, list(reader)
            ledger[1], ledger[2] = ledger[2], ledger[1]
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(ledger)
            metadata["ledger_sha256"] = sha256_file(path)
            with self.assertRaisesRegex(ValueError, "not ordered by availability"):
                load_observation_trace(path, metadata, source="trends",
                                       symbol="ABC", metric="interest")

    def test_delayed_backfill_adds_to_count_without_becoming_latest(self):
        observations, rows = self.sample()
        trace = select_observation_trace(observations, rows, source="trends", metric="interest")
        latest = observations[2]
        decisions = [(row.decision_at, count, latest.observed_at, latest.available_at)
                     for row, count in zip(rows, (3, 3, 4))]
        audit_coverage_against_trace(trace, decisions)
        wrong_count = [*decisions[:-1], (rows[-1].decision_at, 3,
                                       latest.observed_at, latest.available_at)]
        with self.assertRaisesRegex(ValueError, "trace count disagrees"):
            audit_coverage_against_trace(trace, wrong_count)
        backfill = observations[3]
        wrong_latest = [*decisions[:-1], (rows[-1].decision_at, 4,
                                         backfill.observed_at, backfill.available_at)]
        with self.assertRaisesRegex(ValueError, "latest measured period disagrees"):
            audit_coverage_against_trace(trace, wrong_latest)

    def test_zero_score_source_remains_distinct_from_missing_signal(self):
        bars = [bar(day, 100 + day) for day in range(6)]
        observations = [observation(day, 10.0) for day in range(3)]
        signals = build_spike_signals(bars, observations, symbol="ABC", source="trends",
                                      metric="interest", history=2, max_age_days=1)
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 9),
                            threshold=0.0)
        self.assertEqual([row.position for row in rows], [1, 0])
        trace = select_observation_trace(observations, rows, source="trends", metric="interest")
        decisions = [(row.decision_at, row.score, row.signal_observed_at,
                      row.signal_available_at, row.position) for row in rows]
        audit_signals_against_trace(trace, decisions, history=2,
                                    max_age_days=1, threshold=0.0)
        missing_real_zero = [(rows[0].decision_at, 0.0, None, None, 0), decisions[1]]
        with self.assertRaisesRegex(ValueError, "signal presence disagrees"):
            audit_signals_against_trace(trace, missing_real_zero, history=2,
                                        max_age_days=1, threshold=0.0)
        false_freshness = [decisions[0],
                           (rows[1].decision_at, 0.0, observations[2].observed_at,
                            observations[2].available_at, 1)]
        with self.assertRaisesRegex(ValueError, "signal presence disagrees"):
            audit_signals_against_trace(trace, false_freshness, history=2,
                                        max_age_days=1, threshold=0.0)

    def test_comparison_verifies_cli_observation_traces(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            us, india, output = (directory / name for name in ("us", "india", "comparison"))
            for name, report in (("us", us), ("india", india)):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(["demo", "--data-dir", str(directory / f"{name}-data"),
                                           "--out", str(report)]), 0)
            result_path, _ = compare_reports(us, india, output)
            result = json.loads(result_path.read_text())
            self.assertEqual(result["markets"]["us"]["source_observation_trace_sha256"],
                             sha256_file(us / "observations_trace.csv"))
            with (us / "observations_trace.csv").open("a", encoding="utf-8") as handle:
                handle.write("\n")
            with self.assertRaisesRegex(ValueError, "observation trace hash mismatch"):
                compare_reports(us, india, directory / "tampered")
            with (us / "observations_trace.csv").open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields, ledger = reader.fieldnames, list(reader)
            ledger.pop(0)
            with (us / "observations_trace.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(ledger)
            summary_path = us / "summary.json"
            summary = json.loads(summary_path.read_text())
            metadata = summary["observation_trace"]
            metadata["ledger_sha256"] = sha256_file(us / "observations_trace.csv")
            metadata["observations"] = len(ledger)
            metadata["first_available_at"] = ledger[0]["available_at"]
            summary_path.write_text(json.dumps(summary))
            with self.assertRaisesRegex(ValueError, "trace count disagrees"):
                compare_reports(us, india, directory / "rehashed")

    def test_comparison_rejects_rehashed_score_not_in_source_trace(self):
        bars = [bar(day, 100 + day) for day in range(7)]
        observations = [observation(day, value) for day, value in
                        enumerate((10.0, 20.0, 40.0, 30.0, 50.0))]
        signals = build_spike_signals(bars, observations, symbol="ABC", source="trends",
                                      metric="interest", history=2, max_age_days=7)
        rows = run_backtest(bars, signals, symbol="ABC", test_start=date(2026, 1, 9))
        coverage = analyze_coverage(bars, observations, signals, symbol="ABC",
                                    source="trends", metric="interest", history=2,
                                    max_age_days=7, test_start=date(2026, 1, 9))
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            us, india = directory / "us", directory / "india"
            for path in (us, india):
                write_report(rows, path, source="trends", metric="interest",
                             test_start=date(2026, 1, 9), threshold=1.0, history=2,
                             max_age_days=7, cost_bps=10, synthetic=True,
                             observations=observations, coverage=coverage)
            compare_reports(us, india, directory / "valid")
            periods_path = us / "periods.csv"
            with periods_path.open(newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields, ledger = reader.fieldnames, list(reader)
            self.assertEqual(ledger[-1]["position"], "1")
            ledger[-1]["score"] = str(float(ledger[-1]["score"]) + 1)
            with periods_path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(ledger)
            summary_path = us / "summary.json"
            summary = json.loads(summary_path.read_text())
            summary["periods_sha256"] = sha256_file(periods_path)
            summary_path.write_text(json.dumps(summary))
            with self.assertRaisesRegex(ValueError, "trace signal score disagrees"):
                compare_reports(us, india, directory / "tampered")


if __name__ == "__main__":
    unittest.main()
