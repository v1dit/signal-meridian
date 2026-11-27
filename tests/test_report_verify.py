import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from signal_meridian.cli import main
from signal_meridian.compare import verify_report
from signal_meridian.provenance import sha256_file


class ReportVerifierTests(unittest.TestCase):
    def write_demo(self, root: Path) -> Path:
        report = root / "report"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["demo", "--data-dir", str(root / "data"),
                                   "--out", str(report)]), 0)
        return report

    def test_verifies_full_report_without_writing_or_second_market(self):
        with tempfile.TemporaryDirectory() as root:
            report = self.write_demo(Path(root))
            before = {path.name: sha256_file(path) for path in report.iterdir()}
            result = verify_report(report)
            self.assertEqual(result["verified_ledgers"], [
                "periods", "coverage", "market_closes", "observations_trace"])
            self.assertTrue(result["dashboard_verified"])
            summary = json.loads((report / "summary.json").read_text())
            self.assertEqual(summary["dashboard_sha256"], sha256_file(report / "index.html"))
            self.assertTrue(result["momentum"])
            self.assertTrue(result["delayed_attention"])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["report-verify", "--report", str(report)]), 0)
            self.assertIn("Verified DEMO (synthetic):", output.getvalue())
            self.assertIn("return periods", output.getvalue())
            self.assertIn("dashboard: verified", output.getvalue())
            self.assertEqual(before, {path.name: sha256_file(path) for path in report.iterdir()})
            with self.assertRaisesRegex(ValueError, "requires market, observations"):
                verify_report(report, market_path=Path(root) / "data" / "market.csv")

    def test_rejects_replaced_or_missing_dashboard(self):
        with tempfile.TemporaryDirectory() as root:
            report = self.write_demo(Path(root))
            dashboard = report / "index.html"
            dashboard.write_text("<h1>Stale results</h1>", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "dashboard hash mismatch"):
                verify_report(report)
            dashboard.unlink()
            with self.assertRaisesRegex(ValueError, "dashboard is missing"):
                verify_report(report)

    def test_older_report_identifies_unbound_dashboard(self):
        with tempfile.TemporaryDirectory() as root:
            report = self.write_demo(Path(root))
            summary_path = report / "summary.json"
            summary = json.loads(summary_path.read_text())
            del summary["dashboard_sha256"]
            summary_path.write_text(json.dumps(summary))
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["report-verify", "--report", str(report)]), 0)
            self.assertIn("dashboard: unbound", output.getvalue())

    def test_rejects_changed_period_ledger_and_rehashed_bad_return(self):
        with tempfile.TemporaryDirectory() as root:
            report = self.write_demo(Path(root))
            path = report / "periods.csv"
            with path.open("a", encoding="utf-8") as handle:
                handle.write("\n")
            with self.assertRaisesRegex(ValueError, "period ledger hash mismatch"):
                verify_report(report)
            summary_path = report / "summary.json"
            summary = json.loads(summary_path.read_text())
            summary["periods_sha256"] = sha256_file(path)
            summary["metrics"]["test"]["strategy"]["total_return"] = 0.99
            summary_path.write_text(json.dumps(summary))
            with self.assertRaisesRegex(ValueError, "metrics disagree with period ledger"):
                verify_report(report)


if __name__ == "__main__":
    unittest.main()
