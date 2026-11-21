import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from indicator_lab.backtest import run_backtest
from indicator_lab.cli import main
from indicator_lab.compare import compare_reports
from indicator_lab.models import MarketBar, Observation
from indicator_lab.observation_trace import (audit_coverage_against_trace,
                                             load_observation_trace,
                                             select_observation_trace,
                                             write_observation_trace)
from indicator_lab.provenance import sha256_file
from indicator_lab.signals import build_spike_signals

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


if __name__ == "__main__":
    unittest.main()
