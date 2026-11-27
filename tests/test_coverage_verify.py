import contextlib
import io
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from signal_meridian.cli import main
from signal_meridian.coverage import analyze_coverage, write_coverage_diagnostic
from signal_meridian.coverage_verify import verify_coverage_diagnostic
from signal_meridian.models import MarketBar, Observation
from signal_meridian.provenance import sha256_file


BASE = datetime(2026, 1, 5, 21, tzinfo=timezone.utc)


class CoverageVerifierTests(unittest.TestCase):
    def write_report(self, directory: Path, *, with_observation: bool) -> None:
        bars = [MarketBar("ABC", BASE + timedelta(days=index), 100.0)
                for index in range(5)]
        observations = ([Observation("trends", "ABC", "interest",
                                     BASE - timedelta(hours=3),
                                     BASE - timedelta(hours=3), 10.0)]
                        if with_observation else [])
        result = analyze_coverage(bars, observations, [], symbol="ABC", source="trends",
                                  metric="interest", history=2, max_age_days=7,
                                  test_start=date(2026, 1, 7))
        write_coverage_diagnostic(result, directory, symbol="ABC", source="trends",
                                  metric="interest", history=2, max_age_days=7,
                                  test_start=date(2026, 1, 7), synthetic=True,
                                  observations=observations)

    def test_verifies_header_only_trace_without_source_files_or_writes(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "report"
            self.write_report(report, with_observation=False)
            before = {path.name: sha256_file(path) for path in report.iterdir()}
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["coverage-verify", "--report", str(report)]), 0)
            self.assertIn("0 source observations", output.getvalue())
            self.assertIn("dashboard: verified", output.getvalue())
            self.assertIn("sources: not checked", output.getvalue())
            self.assertEqual(verify_coverage_diagnostic(report)["summary"]["all"]["decisions"], 3)
            payload = json.loads((report / "coverage.json").read_text())
            self.assertEqual(payload["dashboard_sha256"], sha256_file(report / "index.html"))
            self.assertEqual(before, {path.name: sha256_file(path) for path in report.iterdir()})

    def test_replay_requires_all_sources_and_imported_report(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "report"
            self.write_report(report, with_observation=False)
            with self.assertRaisesRegex(ValueError, "requires market, observations, calendar, and manifest"):
                verify_coverage_diagnostic(report, market_path=Path(root) / "market.csv")
            source = Path(root) / "source.csv"
            with self.assertRaisesRegex(ValueError, "requires an imported-data report"):
                verify_coverage_diagnostic(
                    report, market_path=source, observations_path=source,
                    calendar_path=source, manifest_path=source,
                )

    def test_rejects_replaced_or_missing_dashboard(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "report"
            self.write_report(report, with_observation=True)
            dashboard = report / "index.html"
            dashboard.write_text("<h1>Stale coverage</h1>", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "dashboard hash mismatch"):
                verify_coverage_diagnostic(report)
            dashboard.unlink()
            with self.assertRaisesRegex(ValueError, "dashboard is missing"):
                verify_coverage_diagnostic(report)

    def test_older_report_identifies_unbound_dashboard(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "report"
            self.write_report(report, with_observation=False)
            metadata_path = report / "coverage.json"
            payload = json.loads(metadata_path.read_text())
            del payload["dashboard_sha256"]
            metadata_path.write_text(json.dumps(payload))
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["coverage-verify", "--report", str(report)]), 0)
            self.assertIn("dashboard: unbound", output.getvalue())

    def test_rejects_changed_coverage_csv_and_rehashed_summary(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "report"
            self.write_report(report, with_observation=True)
            coverage_path = report / "coverage.csv"
            with coverage_path.open("a", encoding="utf-8") as handle:
                handle.write("\n")
            with self.assertRaisesRegex(ValueError, "coverage ledger hash mismatch"):
                verify_coverage_diagnostic(report)
            metadata_path = report / "coverage.json"
            payload = json.loads(metadata_path.read_text())
            payload["ledger_sha256"] = sha256_file(coverage_path)
            payload["summary"]["all"]["decisions"] = 0
            metadata_path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "summary counts disagree"):
                verify_coverage_diagnostic(report)

    def test_rejects_rehashed_trace_missing_visible_observation(self):
        with tempfile.TemporaryDirectory() as root:
            report = Path(root) / "report"
            self.write_report(report, with_observation=True)
            trace_path = report / "observations_trace.csv"
            trace_path.write_text("source,symbol,metric,observed_at,available_at,value\n")
            metadata_path = report / "coverage.json"
            payload = json.loads(metadata_path.read_text())
            metadata = payload["observation_trace"]
            metadata["ledger_sha256"] = sha256_file(trace_path)
            metadata["observations"] = 0
            metadata["first_available_at"] = ""
            metadata["last_available_at"] = ""
            metadata_path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "trace count disagrees"):
                verify_coverage_diagnostic(report)


if __name__ == "__main__":
    unittest.main()
