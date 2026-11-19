import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from indicator_lab.cli import main
from indicator_lab.provenance import load_manifest, sha256_file


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.market = root / "market.csv"
        self.calendar = root / "calendar.csv"
        self.observations = root / "observations.csv"
        self.manifest_path = root / "manifest.json"
        self.output = root / "report"
        self.market.write_text(
            "symbol,close_at,close\n" + "".join(
                f"ABC,2026-01-{day:02d}T21:00:00Z,{100 + day}\n"
                for day in range(5, 14)
            ), encoding="utf-8"
        )
        self.observations.write_text(
            "source,symbol,metric,observed_at,available_at,value\n" + "".join(
                f"trends,ABC,interest,2026-01-{day:02d}T00:00:00Z,"
                f"2026-01-{day:02d}T18:00:00Z,{day * 3}\n"
                for day in range(5, 14)
            ), encoding="utf-8"
        )
        self.calendar.write_text(
            "exchange,session_date,close_at\n" + "".join(
                f"XTEST,2026-01-{day:02d},2026-01-{day:02d}T21:00:00Z\n"
                for day in range(5, 14)
            ), encoding="utf-8"
        )
        self.manifest = {
            "schema_version": 2,
            "market": {
                "provider": "Example adjusted-price export",
                "retrieved_at": "2026-01-20T00:00:00Z",
                "license_or_terms": "Example internal research agreement",
                "sha256": sha256_file(self.market),
                "exchange": "XTEST",
                "currency": "USD",
                "price_basis": "adjusted_close",
            },
            "observations": {
                "provider": "Example captured trends series",
                "retrieved_at": "2026-01-20T00:00:00Z",
                "license_or_terms": "Example internal research agreement",
                "sha256": sha256_file(self.observations),
                "availability_basis": "captured_at",
            },
            "calendar": {
                "provider": "Example session schedule",
                "retrieved_at": "2026-01-20T00:00:00Z",
                "license_or_terms": "Example internal research agreement",
                "sha256": sha256_file(self.calendar),
                "exchange": "XTEST",
                "timezone": "UTC",
            },
        }
        self.save_manifest()

    def save_manifest(self):
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")

    def test_valid_manifest_binds_exact_files(self):
        loaded = load_manifest(self.manifest_path, market_path=self.market,
                               observations_path=self.observations, calendar_path=self.calendar)
        self.assertEqual(loaded["market"]["exchange"], "XTEST")
        self.observations.write_text(self.observations.read_text() + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "SHA-256 does not match"):
            load_manifest(self.manifest_path, market_path=self.market,
                          observations_path=self.observations, calendar_path=self.calendar)

    def test_rejects_unadjusted_prices_and_assumed_availability(self):
        self.manifest["market"]["price_basis"] = "raw_close"
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "adjusted_close"):
            load_manifest(self.manifest_path, market_path=self.market,
                          observations_path=self.observations, calendar_path=self.calendar)
        self.manifest["market"]["price_basis"] = "adjusted_close"
        self.manifest["observations"]["availability_basis"] = "assumed"
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "availability_basis"):
            load_manifest(self.manifest_path, market_path=self.market,
                          observations_path=self.observations, calendar_path=self.calendar)

    def test_real_data_cli_records_manifest_in_report(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "run", "--market", str(self.market),
                "--observations", str(self.observations),
                "--calendar", str(self.calendar),
                "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--history", "2", "--test-start", "2026-01-10",
                "--out", str(self.output),
            ]), 0)
        summary = json.loads((self.output / "summary.json").read_text())
        self.assertEqual(summary["provenance"], self.manifest)
        self.assertFalse(summary["config"]["synthetic"])
        self.assertIn("Example adjusted-price export", (self.output / "index.html").read_text())

    def test_walk_forward_imported_path_uses_same_provenance_checks(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "walk-forward", "--market", str(self.market),
                "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--history", "2", "--initial-train-periods", "2",
                "--test-periods-per-fold", "2", "--out", str(self.output),
            ]), 0)
        payload = json.loads((self.output / "walk-forward.json").read_text())
        self.assertFalse(payload["synthetic"])
        self.assertEqual(payload["provenance"], self.manifest)

    def test_sensitivity_imported_path_requires_split_and_records_provenance(self):
        arguments = [
            "sensitivity", "--market", str(self.market),
            "--observations", str(self.observations),
            "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
            "--symbol", "ABC", "--source", "trends", "--metric", "interest",
            "--histories", "2,3", "--thresholds", "0,1", "--costs-bps", "0,10",
            "--out", str(self.output),
        ]
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(arguments)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(arguments + ["--test-start", "2026-01-10"]), 0)
        payload = json.loads((self.output / "sensitivity.json").read_text())
        self.assertFalse(payload["synthetic"])
        self.assertEqual(payload["provenance"], self.manifest)
        self.assertEqual(payload["grid_count"], 8)

    def test_coverage_imported_path_reports_empty_source_without_backtest(self):
        self.observations.write_text(
            "source,symbol,metric,observed_at,available_at,value\n", encoding="utf-8")
        self.manifest["observations"]["sha256"] = sha256_file(self.observations)
        self.save_manifest()
        arguments = [
            "coverage", "--market", str(self.market),
            "--observations", str(self.observations),
            "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
            "--symbol", "ABC", "--source", "trends", "--metric", "interest",
            "--history", "2", "--out", str(self.output),
        ]
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(arguments)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(arguments + ["--test-start", "2026-01-10"]), 0)
        payload = json.loads((self.output / "coverage.json").read_text())
        self.assertFalse(payload["synthetic"])
        self.assertFalse(payload["backtest_performed"])
        self.assertEqual(payload["provenance"], self.manifest)
        self.assertEqual(payload["summary"]["all"]["statuses"]["no_observation"], 7)
        self.assertEqual(payload["summary"]["all"]["statuses"]["usable"], 0)
        self.assertEqual(payload["ledger_sha256"], sha256_file(self.output / "coverage.csv"))
        self.assertIn("No usable signal decisions", (self.output / "index.html").read_text())


if __name__ == "__main__":
    unittest.main()
