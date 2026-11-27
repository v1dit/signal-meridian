import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from signal_meridian.cli import main
from signal_meridian.compare import verify_report
from signal_meridian.coverage_verify import verify_coverage_diagnostic
from signal_meridian.io import parse_timestamp
from signal_meridian.protocol import create_run_spec, run_settings, verify_run_spec
from signal_meridian.provenance import load_manifest, sha256_file
from signal_meridian.sensitivity import verify_sensitivity
from signal_meridian.walkforward import verify_walk_forward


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

    def test_retrieval_cannot_precede_contained_market_or_observation_data(self):
        self.manifest["market"]["retrieved_at"] = "2026-01-12T23:00:00Z"
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "market.retrieved_at precedes a market close"):
            load_manifest(self.manifest_path, market_path=self.market,
                          observations_path=self.observations, calendar_path=self.calendar)
        self.manifest["market"]["retrieved_at"] = "2026-01-20T00:00:00Z"
        self.manifest["observations"]["retrieved_at"] = "2026-01-12T23:00:00Z"
        self.save_manifest()
        with self.assertRaisesRegex(ValueError, "observations.retrieved_at precedes"):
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
        before = {path.name: sha256_file(path) for path in self.output.iterdir()}
        replayed = verify_report(
            self.output, market_path=self.market, observations_path=self.observations,
            calendar_path=self.calendar, manifest_path=self.manifest_path,
        )
        self.assertTrue(replayed["source_replayed"])
        with contextlib.redirect_stdout(io.StringIO()) as text:
            self.assertEqual(main([
                "report-verify", "--report", str(self.output),
                "--market", str(self.market), "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
            ]), 0)
        self.assertIn("sources: replayed", text.getvalue())
        self.assertEqual(before, {path.name: sha256_file(path)
                                  for path in self.output.iterdir()})

    def test_report_replay_rejects_provenance_drift_and_changed_source_bytes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "run", "--market", str(self.market),
                "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--history", "2", "--test-start", "2026-01-10",
                "--out", str(self.output),
            ]), 0)
        options = dict(market_path=self.market, observations_path=self.observations,
                       calendar_path=self.calendar, manifest_path=self.manifest_path)
        summary_path = self.output / "summary.json"
        summary = json.loads(summary_path.read_text())
        summary["provenance"]["market"]["provider"] = "Different provider"
        summary_path.write_text(json.dumps(summary))
        self.assertFalse(verify_report(self.output)["source_replayed"])
        with self.assertRaisesRegex(ValueError, "source manifest differs"):
            verify_report(self.output, **options)
        summary["provenance"]["market"]["provider"] = self.manifest["market"]["provider"]
        summary_path.write_text(json.dumps(summary))
        self.market.write_text(self.market.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "SHA-256 does not match manifest"):
            verify_report(self.output, **options)

    def test_walk_forward_imported_path_uses_same_provenance_checks(self):
        self.manifest["market"]["provider"] = "Example <script>alert(1)</script> export"
        self.save_manifest()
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
        self.assertEqual(verify_walk_forward(self.output)["folds"], len(payload["folds"]))
        html = (self.output / "index.html").read_text()
        self.assertIn("IMPORTED DATA · VERIFY SOURCE CLAIMS", html)
        self.assertIn("Example &lt;script&gt;alert(1)&lt;/script&gt; export", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        before = {path.name: sha256_file(path) for path in self.output.iterdir()}
        replayed = verify_walk_forward(
            self.output, market_path=self.market, observations_path=self.observations,
            calendar_path=self.calendar, manifest_path=self.manifest_path,
        )
        self.assertTrue(replayed["source_replayed"])
        with contextlib.redirect_stdout(io.StringIO()) as text:
            self.assertEqual(main([
                "walk-forward-verify", "--report", str(self.output),
                "--market", str(self.market), "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
            ]), 0)
        self.assertIn("sources: replayed", text.getvalue())
        self.assertEqual(before, {path.name: sha256_file(path)
                                  for path in self.output.iterdir()})

    def test_walk_forward_replay_checks_training_choice_and_source_hashes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "walk-forward", "--market", str(self.market),
                "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--history", "2", "--initial-train-periods", "2",
                "--test-periods-per-fold", "2", "--out", str(self.output),
            ]), 0)
        options = dict(market_path=self.market, observations_path=self.observations,
                       calendar_path=self.calendar, manifest_path=self.manifest_path)
        metadata_path = self.output / "walk-forward.json"
        payload = json.loads(metadata_path.read_text())
        original_train_return = payload["folds"][0]["train_total_return"]
        payload["folds"][0]["train_total_return"] = 0.99
        metadata_path.write_text(json.dumps(payload))
        self.assertFalse(verify_walk_forward(self.output)["source_replayed"])
        with self.assertRaisesRegex(ValueError, "saved folds disagree with source replay"):
            verify_walk_forward(self.output, **options)
        payload["folds"][0]["train_total_return"] = original_train_return
        metadata_path.write_text(json.dumps(payload))
        self.market.write_text(self.market.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "SHA-256 does not match manifest"):
            verify_walk_forward(self.output, **options)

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
        before = {path.name: sha256_file(path) for path in self.output.iterdir()}
        replayed = verify_sensitivity(
            self.output, market_path=self.market, observations_path=self.observations,
            calendar_path=self.calendar, manifest_path=self.manifest_path,
        )
        self.assertTrue(replayed["source_replayed"])
        with contextlib.redirect_stdout(io.StringIO()) as text:
            self.assertEqual(main([
                "sensitivity-verify", "--report", str(self.output),
                "--market", str(self.market), "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
            ]), 0)
        self.assertIn("sources: replayed", text.getvalue())
        self.assertEqual(before, {path.name: sha256_file(path)
                                  for path in self.output.iterdir()})

    def test_sensitivity_replay_checks_aggregate_metrics_and_source_hashes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "sensitivity", "--market", str(self.market),
                "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--histories", "2,3", "--thresholds", "0,1", "--costs-bps", "0,10",
                "--test-start", "2026-01-10", "--out", str(self.output),
            ]), 0)
        options = dict(market_path=self.market, observations_path=self.observations,
                       calendar_path=self.calendar, manifest_path=self.manifest_path)
        grid_path = self.output / "sensitivity-grid.csv"
        metadata_path = self.output / "sensitivity.json"
        original = grid_path.read_text()
        with grid_path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fields, rows = reader.fieldnames, list(reader)
        rows[0]["train_total_return"] = "0.99"
        with grid_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        payload = json.loads(metadata_path.read_text())
        payload["grid_sha256"] = sha256_file(grid_path)
        metadata_path.write_text(json.dumps(payload))
        self.assertFalse(verify_sensitivity(self.output)["source_replayed"])
        with self.assertRaisesRegex(ValueError, "saved grid disagrees with source replay"):
            verify_sensitivity(self.output, **options)
        grid_path.write_text(original)
        payload["grid_sha256"] = sha256_file(grid_path)
        metadata_path.write_text(json.dumps(payload))
        self.observations.write_text(self.observations.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "SHA-256 does not match manifest"):
            verify_sensitivity(self.output, **options)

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
        self.assertEqual(payload["observation_trace"]["observations"], 0)
        self.assertEqual(payload["observation_trace"]["ledger_sha256"],
                         sha256_file(self.output / "observations_trace.csv"))
        self.assertIn("No usable signal decisions", (self.output / "index.html").read_text())
        with contextlib.redirect_stdout(io.StringIO()) as verification:
            self.assertEqual(main(["coverage-verify", "--report", str(self.output)]), 0)
        self.assertIn("0 source observations", verification.getvalue())
        before = {path.name: sha256_file(path) for path in self.output.iterdir()}
        with contextlib.redirect_stdout(io.StringIO()) as verification:
            self.assertEqual(main([
                "coverage-verify", "--report", str(self.output),
                "--market", str(self.market), "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
            ]), 0)
        self.assertIn("sources: replayed", verification.getvalue())
        self.assertEqual(before, {path.name: sha256_file(path)
                                  for path in self.output.iterdir()})

    def test_coverage_replay_checks_source_values_and_input_hashes(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "coverage", "--market", str(self.market),
                "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--history", "2", "--test-start", "2026-01-10",
                "--out", str(self.output),
            ]), 0)
        options = dict(market_path=self.market, observations_path=self.observations,
                       calendar_path=self.calendar, manifest_path=self.manifest_path)
        self.assertGreater(verify_coverage_diagnostic(
            self.output, **options)["summary"]["all"]["statuses"]["usable"], 0)
        trace_path = self.output / "observations_trace.csv"
        original_trace = trace_path.read_bytes()
        with trace_path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fields, rows = reader.fieldnames, list(reader)
        rows[0]["value"] = "999"
        with trace_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        metadata_path = self.output / "coverage.json"
        original_metadata = metadata_path.read_text()
        payload = json.loads(original_metadata)
        payload["observation_trace"]["ledger_sha256"] = sha256_file(trace_path)
        metadata_path.write_text(json.dumps(payload))
        verify_coverage_diagnostic(self.output)
        with self.assertRaisesRegex(ValueError, "saved diagnostic disagrees with source replay"):
            verify_coverage_diagnostic(self.output, **options)
        trace_path.write_bytes(original_trace)
        metadata_path.write_text(original_metadata)
        payload = json.loads(original_metadata)
        payload["provenance"]["observations"]["provider"] = "Changed provider claim"
        metadata_path.write_text(json.dumps(payload))
        verify_coverage_diagnostic(self.output)
        with self.assertRaisesRegex(ValueError, "source manifest differs from report provenance"):
            verify_coverage_diagnostic(self.output, **options)
        metadata_path.write_text(original_metadata)
        self.observations.write_text(self.observations.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "SHA-256 does not match manifest"):
            verify_coverage_diagnostic(self.output, **options)

    def test_run_spec_is_written_before_report_and_bound_to_settings(self):
        spec_path = self.manifest_path.with_name("experiment-spec.json")
        create = [
            "spec-create", "--market", str(self.market),
            "--observations", str(self.observations), "--calendar", str(self.calendar),
            "--manifest", str(self.manifest_path), "--symbol", "ABC",
            "--source", "trends", "--metric", "interest", "--history", "2",
            "--test-start", "2026-01-10", "--spec-out", str(spec_path),
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(create), 0)
        self.assertFalse(self.output.exists())
        spec = json.loads(spec_path.read_text())
        self.assertEqual(spec["inputs"]["observations_sha256"], sha256_file(self.observations))
        self.assertEqual(spec["settings"]["test_start"], "2026-01-10")
        self.assertEqual(spec["settings"]["signal_policy"], "observed_period_asof_v2")
        self.assertEqual(spec["settings"]["momentum_policy"], "aligned_cash_start_v1")
        self.assertEqual(spec["settings"]["control_lag_sessions"], 5)
        self.assertIsNotNone(parse_timestamp(spec["created_at"]).tzinfo)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(create)
        run = [
            "run", "--market", str(self.market),
            "--observations", str(self.observations), "--calendar", str(self.calendar),
            "--manifest", str(self.manifest_path), "--symbol", "ABC",
            "--source", "trends", "--metric", "interest", "--history", "2",
            "--test-start", "2026-01-10", "--spec", str(spec_path),
            "--out", str(self.output),
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(run), 0)
        report = json.loads((self.output / "summary.json").read_text())
        self.assertEqual(report["experiment_spec"]["sha256"], sha256_file(spec_path))
        self.assertEqual(report["experiment_spec"]["payload"], spec)
        self.assertIn("Experiment spec SHA-256", (self.output / "index.html").read_text())
        self.assertTrue(verify_report(
            self.output, market_path=self.market, observations_path=self.observations,
            calendar_path=self.calendar, manifest_path=self.manifest_path,
        )["source_replayed"])

    def test_run_spec_rejects_changed_settings_before_output(self):
        spec_path = self.manifest_path.with_name("experiment-spec.json")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "spec-create", "--market", str(self.market),
                "--observations", str(self.observations), "--calendar", str(self.calendar),
                "--manifest", str(self.manifest_path), "--symbol", "ABC",
                "--source", "trends", "--metric", "interest", "--history", "2",
                "--test-start", "2026-01-10", "--spec-out", str(spec_path),
            ]), 0)
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit):
                main([
                    "run", "--market", str(self.market),
                    "--observations", str(self.observations), "--calendar", str(self.calendar),
                    "--manifest", str(self.manifest_path), "--symbol", "ABC",
                    "--source", "trends", "--metric", "interest", "--history", "2",
                    "--threshold", "2", "--test-start", "2026-01-10",
                    "--spec", str(spec_path), "--out", str(self.output),
                ])
        self.assertIn("settings do not match", errors.getvalue())
        self.assertFalse(self.output.exists())
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit):
                main([
                    "run", "--market", str(self.market),
                    "--observations", str(self.observations), "--calendar", str(self.calendar),
                    "--manifest", str(self.manifest_path), "--symbol", "ABC",
                    "--source", "trends", "--metric", "interest", "--history", "2",
                    "--control-lag-sessions", "4", "--test-start", "2026-01-10",
                    "--spec", str(spec_path), "--out", str(self.output),
                ])
        self.assertIn("settings do not match", errors.getvalue())
        self.assertFalse(self.output.exists())

    def test_run_spec_rejects_changed_inputs_even_with_updated_manifest(self):
        settings = run_settings(
            symbol="ABC", source="trends", metric="interest", history=2,
            max_age_days=7, threshold=1.0, cost_bps=10.0,
            momentum_lookback=5, test_start=date(2026, 1, 10),
        )
        spec_path = self.manifest_path.with_name("experiment-spec.json")
        inputs = {"market_path": self.market, "observations_path": self.observations,
                  "calendar_path": self.calendar, "manifest_path": self.manifest_path}
        create_run_spec(spec_path, settings=settings, **inputs)
        self.observations.write_text(self.observations.read_text() +
                                     "trends,ABC,interest,2026-01-14T00:00:00Z,"
                                     "2026-01-14T18:00:00Z,42\n")
        self.manifest["observations"]["sha256"] = sha256_file(self.observations)
        self.save_manifest()
        load_manifest(self.manifest_path, market_path=self.market,
                      observations_path=self.observations, calendar_path=self.calendar)
        with self.assertRaisesRegex(ValueError, "input hashes do not match"):
            verify_run_spec(spec_path, settings=settings, **inputs)

    def test_sensitivity_spec_binds_grid_before_test_results(self):
        self.manifest["observations"]["provider"] = "Captured <script>alert(1)</script> series"
        self.save_manifest()
        spec_path = self.manifest_path.with_name("sensitivity-spec.json")
        base = ["--market", str(self.market), "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--test-start", "2026-01-10"]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "sensitivity-spec-create", *base, "--histories", "3,2",
                "--thresholds", "1,0", "--costs-bps", "10,0",
                "--spec-out", str(spec_path),
            ]), 0)
        self.assertFalse(self.output.exists())
        spec = json.loads(spec_path.read_text())
        self.assertEqual(spec["analysis"], "sensitivity")
        self.assertEqual(spec["settings"]["histories"], [2, 3])
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit):
                main([
                    "sensitivity", *base, "--histories", "2,3",
                    "--thresholds", "0,2", "--costs-bps", "0,10",
                    "--spec", str(spec_path), "--out", str(self.output),
                ])
        self.assertIn("settings do not match", errors.getvalue())
        self.assertFalse(self.output.exists())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "sensitivity", *base, "--histories", "2,3",
                "--thresholds", "0,1", "--costs-bps", "0,10",
                "--spec", str(spec_path), "--out", str(self.output),
            ]), 0)
        report = json.loads((self.output / "sensitivity.json").read_text())
        self.assertEqual(report["experiment_spec"]["sha256"], sha256_file(spec_path))
        self.assertEqual(report["experiment_spec"]["payload"], spec)
        html = (self.output / "index.html").read_text()
        self.assertIn(sha256_file(spec_path), html)
        self.assertIn("Captured &lt;script&gt;alert(1)&lt;/script&gt; series", html)
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_walk_forward_spec_binds_candidates_and_fold_plan_before_testing(self):
        spec_path = self.manifest_path.with_name("walk-forward-spec.json")
        base = ["--market", str(self.market), "--observations", str(self.observations),
                "--calendar", str(self.calendar), "--manifest", str(self.manifest_path),
                "--symbol", "ABC", "--source", "trends", "--metric", "interest",
                "--history", "2", "--initial-train-periods", "2",
                "--test-periods-per-fold", "2"]
        create = ["walk-forward-spec-create", *base, "--thresholds", "1,0",
                  "--spec-out", str(spec_path)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(create), 0)
        self.assertFalse(self.output.exists())
        spec = json.loads(spec_path.read_text())
        self.assertEqual(spec["analysis"], "walk-forward")
        self.assertEqual(spec["settings"]["thresholds"], [0.0, 1.0])
        self.assertEqual(spec["settings"]["initial_train_periods"], 2)
        self.assertEqual(spec["inputs"]["market_sha256"], sha256_file(self.market))
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(create)
        for override in (["--thresholds", "0,2"], ["--test-periods-per-fold", "3"]):
            with self.subTest(override=override):
                with contextlib.redirect_stderr(io.StringIO()) as errors:
                    with self.assertRaises(SystemExit):
                        main(["walk-forward", *base, *override, "--spec", str(spec_path),
                              "--out", str(self.output)])
                self.assertIn("settings do not match", errors.getvalue())
                self.assertFalse(self.output.exists())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["walk-forward", *base, "--thresholds", "0,1",
                                   "--spec", str(spec_path), "--out", str(self.output)]), 0)
        report = json.loads((self.output / "walk-forward.json").read_text())
        self.assertEqual(report["experiment_spec"]["sha256"], sha256_file(spec_path))
        self.assertEqual(report["experiment_spec"]["payload"], spec)
        self.assertIn(sha256_file(spec_path), (self.output / "index.html").read_text())


if __name__ == "__main__":
    unittest.main()
