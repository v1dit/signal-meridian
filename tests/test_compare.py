import contextlib
import csv
import io
import json
import tempfile
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from signal_meridian.backtest import run_backtest
from signal_meridian.cli import main
from signal_meridian.compare import compare_reports, verify_comparison
from signal_meridian.controls import delayed_attention_control
from signal_meridian.models import BacktestRow, MarketBar, Signal
from signal_meridian.provenance import sha256_file
from signal_meridian.report import write_report


def make_rows(symbol: str, start_day: int, returns: list[float],
              statuses: list[str] | None = None) -> list[BacktestRow]:
    rows = []
    with_coverage = statuses is not None
    statuses = statuses if statuses is not None else ["usable"] * len(returns)
    previous_position = 0
    execution_close = 100.0
    first_decision = datetime(2026, 1, start_day - 1, 21, tzinfo=timezone.utc)
    for offset, value in enumerate(returns):
        session = date(2026, 1, start_day + offset)
        execution = datetime.combine(session, time(21), tzinfo=timezone.utc)
        decision = execution - timedelta(days=1)
        benchmark = value + (0.001 if offset == 0 else 0.0)
        period_end_close = execution_close * (1.0 + benchmark)
        present = statuses[offset] == "usable"
        observed = first_decision - timedelta(days=6) if with_coverage else decision
        available = first_decision if with_coverage else decision
        position = int(present)
        cost = abs(position - previous_position) * 0.001
        rows.append(BacktestRow(
            symbol=symbol, decision_at=decision,
            executed_at=execution, execution_close=execution_close,
            session_date=session,
            period_end=execution + timedelta(days=1),
            period_end_close=period_end_close,
            period_end_session_date=session + timedelta(days=1),
            score=2.0 if present else 0.0,
            signal_observed_at=observed if present else None,
            signal_available_at=available if present else None,
            position=position, gross_return=position * benchmark,
            trading_cost=cost, net_return=position * benchmark - cost,
            benchmark_return=benchmark, split="test",
        ))
        previous_position = position
        execution_close = period_end_close
    return rows


def provenance(currency: str, exchange: str) -> dict:
    return {
        "market": {"provider": "Fixture market prices", "currency": currency,
                   "exchange": exchange},
        "calendar": {"provider": "Fixture calendar", "timezone": "UTC"},
        "observations": {"provider": "Fixture observations", "availability_basis": "captured_at"},
    }


def coverage_for(rows: list[BacktestRow], statuses: list[str]) -> dict:
    ledger = []
    latest_observed = latest_available = None
    for row, status in zip(rows, statuses, strict=True):
        if status == "usable":
            latest_observed = row.signal_observed_at
            latest_available = row.signal_available_at
        ledger.append({
            "decision_at": row.decision_at.isoformat(),
            "executed_at": row.executed_at.isoformat(),
            "session_date": row.session_date.isoformat(),
            "split": row.split,
            "status": status,
            "available_observations": 0 if latest_observed is None else 3,
            "latest_observed_at": latest_observed.isoformat() if latest_observed else "",
            "latest_available_at": latest_available.isoformat() if latest_available else "",
            "age_days": ((row.decision_at - latest_observed).total_seconds() / 86_400
                         if latest_observed else ""),
        })
    counts = {status: statuses.count(status) for status in
              ("usable", "insufficient_history", "stale", "no_observation")}
    empty = {status: 0 for status in counts}
    full = {"decisions": len(rows), "statuses": counts,
            "usable_share": counts["usable"] / len(rows)}
    return {"definition": "fixture", "rows": ledger,
            "summary": {"all": full, "train": {"decisions": 0, "statuses": empty,
                                               "usable_share": None}, "test": full}}


def control_for(rows: list[BacktestRow]) -> list[dict]:
    signals = [Signal(row.symbol, row.decision_at, "trends", "search_interest",
                      row.signal_observed_at, row.signal_available_at, 50.0, row.score)
               for row in rows if row.signal_available_at is not None]
    return delayed_attention_control(rows, signals, lag_sessions=1,
                                     threshold=1.0, cost_bps=10)


def momentum_for(rows: list[BacktestRow]) -> list[dict]:
    closes = [rows[0].execution_close] + [row.execution_close for row in rows[:-1]]
    ledger = []
    previous_position = 0
    for index, row in enumerate(rows):
        score = closes[index] / closes[index - 1] - 1 if index else None
        position = int(score >= 0) if score is not None else 0
        cost = abs(position - previous_position) * 0.001
        ledger.append({
            "decision_at": row.decision_at.isoformat(),
            "executed_at": row.executed_at.isoformat(),
            "period_end": row.period_end.isoformat(),
            "split": row.split,
            "reference_close_at": rows[index - 1].decision_at.isoformat() if index else "",
            "reference_close": closes[index - 1] if index else "",
            "decision_close": closes[index] if index else "",
            "available_at": row.decision_at.isoformat() if index else "",
            "score": score if score is not None else "",
            "position": position,
            "trading_cost": cost,
            "net_return": position * row.benchmark_return - cost,
        })
        previous_position = position
    return ledger


def market_for(rows: list[BacktestRow]) -> list[MarketBar]:
    return ([MarketBar(rows[0].symbol, rows[0].decision_at, rows[0].execution_close)]
            + [MarketBar(row.symbol, row.executed_at, row.execution_close) for row in rows]
            + [MarketBar(rows[-1].symbol, rows[-1].period_end, rows[-1].period_end_close)])


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.us, self.india, self.output = root / "us", root / "india", root / "comparison"
        self.write_sources()

    def write_sources(self, *, india_history=2, india_currency="INR", include_coverage=False,
                      include_control=False, india_control=True,
                      include_momentum=False, india_momentum=True):
        us_statuses = ["usable", "usable", "stale"]
        india_statuses = ["usable", "usable", "stale"]
        us_rows = make_rows("ABC", 5, [0.1, -0.02, 0.03],
                            us_statuses if include_coverage else None)
        india_rows = make_rows("XYZ", 6, [0.02, 0.04, -0.01],
                               india_statuses if include_coverage else None)
        write_report(us_rows, self.us,
                     source="trends", metric="search_interest", test_start=date(2026, 1, 5),
                     threshold=1.0, history=2, max_age_days=7, cost_bps=10,
                     provenance=provenance("USD", "XNYS"),
                     momentum_rows=momentum_for(us_rows) if include_momentum else None,
                     momentum_lookback=1 if include_momentum else None,
                     market_bars=market_for(us_rows) if include_momentum else None,
                     control_rows=control_for(us_rows) if include_control else None,
                     control_lag_sessions=1 if include_control else None,
                     coverage=coverage_for(us_rows, us_statuses)
                     if include_coverage else None)
        write_report(india_rows, self.india,
                     source="trends", metric="search_interest", test_start=date(2026, 1, 5),
                     threshold=1.0, history=india_history, max_age_days=7, cost_bps=10,
                     provenance=provenance(india_currency, "XNSE"),
                     momentum_rows=momentum_for(india_rows) if include_momentum and india_momentum else None,
                     momentum_lookback=1 if include_momentum and india_momentum else None,
                     market_bars=market_for(india_rows) if include_momentum and india_momentum else None,
                     control_rows=control_for(india_rows) if include_control and india_control else None,
                     control_lag_sessions=1 if include_control and india_control else None,
                     coverage=coverage_for(india_rows, india_statuses)
                     if include_coverage else None)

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
        self.write_sources(include_coverage=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["compare", "--us", str(self.us), "--india", str(self.india),
                                   "--out", str(self.output)]), 0)
        self.assertTrue((self.output / "comparison.json").exists())
        self.assertTrue((self.output / "index.html").exists())
        payload = json.loads((self.output / "comparison.json").read_text())
        self.assertIsNotNone(payload["markets"]["us"]["coverage"])

    def test_verifies_saved_comparison_without_writing(self):
        self.write_sources(include_coverage=True, include_control=True,
                           include_momentum=True)
        compare_reports(self.us, self.india, self.output)
        before = {path.name: sha256_file(path) for path in self.output.iterdir()}
        payload = json.loads((self.output / "comparison.json").read_text())
        self.assertEqual(payload["dashboard_sha256"],
                         sha256_file(self.output / "index.html"))
        result = verify_comparison(self.output, self.us, self.india)
        self.assertEqual(result["symbols"], ("ABC", "XYZ"))
        self.assertTrue(result["dashboard_verified"])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["compare-verify", "--report", str(self.output),
                                   "--us", str(self.us), "--india", str(self.india)]), 0)
        self.assertIn("dashboard: verified", output.getvalue())
        self.assertEqual(before, {path.name: sha256_file(path)
                                  for path in self.output.iterdir()})

    def test_verifier_rejects_changed_results_and_source_report(self):
        compare_reports(self.us, self.india, self.output)
        comparison_path = self.output / "comparison.json"
        payload = json.loads(comparison_path.read_text())
        payload["markets"]["us"]["strategy"]["total_return"] = 0.99
        comparison_path.write_text(json.dumps(payload))
        with self.assertRaisesRegex(ValueError, "comparison or source report hashes disagree"):
            verify_comparison(self.output, self.us, self.india)
        compare_reports(self.us, self.india, self.output)
        source_summary = self.us / "summary.json"
        source_summary.write_text(source_summary.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "comparison or source report hashes disagree"):
            verify_comparison(self.output, self.us, self.india)

    def test_verifier_rejects_changed_or_missing_dashboard(self):
        compare_reports(self.us, self.india, self.output)
        dashboard = self.output / "index.html"
        dashboard.write_text("<h1>Stale comparison</h1>")
        with self.assertRaisesRegex(ValueError, "dashboard hash mismatch"):
            verify_comparison(self.output, self.us, self.india)
        dashboard.unlink()
        with self.assertRaisesRegex(ValueError, "dashboard is missing"):
            verify_comparison(self.output, self.us, self.india)

    def test_verifier_identifies_legacy_unbound_dashboard(self):
        compare_reports(self.us, self.india, self.output)
        comparison_path = self.output / "comparison.json"
        payload = json.loads(comparison_path.read_text())
        del payload["dashboard_sha256"]
        comparison_path.write_text(json.dumps(payload))
        self.assertFalse(verify_comparison(self.output, self.us, self.india)["dashboard_verified"])

    def test_compares_hash_bound_coverage_on_shared_return_periods(self):
        self.write_sources(include_coverage=True)
        json_path, html_path = compare_reports(self.us, self.india, self.output)
        result = json.loads(json_path.read_text())
        self.assertEqual(result["markets"]["us"]["coverage"]["statuses"]["stale"], 1)
        self.assertEqual(result["markets"]["us"]["coverage"]["selected_periods"], 2)
        self.assertEqual(result["markets"]["india"]["coverage"]["usable_share"], 1.0)
        self.assertEqual(result["markets"]["us"]["source_coverage_sha256"],
                         sha256_file(self.us / "coverage.csv"))
        self.assertIn("Usable source periods", html_path.read_text())

    def test_report_writer_reconciles_later_stale_signal_and_source_times(self):
        rows = make_rows("ABC", 5, [0.1, -0.02, 0.03],
                         ["usable", "usable", "stale"])
        statuses = ["usable", "usable", "stale"]
        output = self.output / "consistent"
        write_report(rows, output, source="trends", metric="search_interest",
                     test_start=date(2026, 1, 5), threshold=1.0, history=2,
                     max_age_days=7, cost_bps=10, synthetic=True,
                     coverage=coverage_for(rows, statuses))
        with (output / "periods.csv").open(newline="", encoding="utf-8") as handle:
            ledger = list(csv.DictReader(handle))
        self.assertEqual(ledger[2]["signal_available_at"], "")
        for index, field, value, error in (
            (0, "status", "stale", "status disagrees"),
            (2, "status", "usable", "status disagrees"),
            (1, "latest_observed_at", rows[1].decision_at.isoformat(), "source times disagree"),
            (1, "latest_available_at", rows[1].decision_at.isoformat(), "source times disagree"),
        ):
            with self.subTest(index=index, field=field):
                coverage = coverage_for(rows, statuses)
                coverage["rows"][index][field] = value
                invalid = self.output / f"invalid-{index}-{field}"
                with self.assertRaisesRegex(ValueError, error):
                    write_report(rows, invalid, source="trends", metric="search_interest",
                                 test_start=date(2026, 1, 5), threshold=1.0,
                                 history=2, max_age_days=7, cost_bps=10,
                                 synthetic=True, coverage=coverage)
                self.assertFalse(invalid.exists())

    def test_report_writer_rejects_missing_later_cash_period(self):
        rows = make_rows("ABC", 5, [0.1, -0.02, 0.03],
                         ["usable", "usable", "stale"])
        output = self.output / "truncated"
        with self.assertRaisesRegex(ValueError, "every decision from first usable"):
            write_report(rows[:-1], output, source="trends", metric="search_interest",
                         test_start=date(2026, 1, 5), threshold=1.0, history=2,
                         max_age_days=7, cost_bps=10, synthetic=True,
                         coverage=coverage_for(rows, ["usable", "usable", "stale"]))
        self.assertFalse(output.exists())

    def test_report_writer_audits_coverage_classification_and_summary(self):
        rows = make_rows("ABC", 5, [0.1, -0.02, 0.03],
                         ["usable", "usable", "stale"])
        statuses = ["usable", "usable", "stale"]
        for name, changes, error in (
            ("status", {"status": "insufficient_history"}, "status disagrees with history"),
            ("age", {"age_days": 0.0}, "freshness age disagrees"),
            ("future", {"latest_available_at": rows[2].executed_at.isoformat()},
             "unavailable at decision"),
            ("count", {"available_observations": 2,
                       "status": "insufficient_history"}, "count decreased"),
        ):
            with self.subTest(name=name):
                coverage = coverage_for(rows, statuses)
                coverage["rows"][2].update(changes)
                output = self.output / f"bad-coverage-{name}"
                with self.assertRaisesRegex(ValueError, error):
                    write_report(rows, output, source="trends", metric="search_interest",
                                 test_start=date(2026, 1, 5), threshold=1.0,
                                 history=2, max_age_days=7, cost_bps=10,
                                 synthetic=True, coverage=coverage)
                self.assertFalse(output.exists())
        for name, change, error in (
            ("counts", ("statuses", "stale", 0), "summary counts disagree"),
            ("share", ("usable_share", None, 0.0), "usable share disagrees"),
        ):
            with self.subTest(name=name):
                coverage = coverage_for(rows, statuses)
                field, key, value = change
                if key is None:
                    coverage["summary"]["all"][field] = value
                else:
                    coverage["summary"]["all"][field][key] = value
                output = self.output / f"bad-coverage-{name}"
                with self.assertRaisesRegex(ValueError, error):
                    write_report(rows, output, source="trends", metric="search_interest",
                                 test_start=date(2026, 1, 5), threshold=1.0,
                                 history=2, max_age_days=7, cost_bps=10,
                                 synthetic=True, coverage=coverage)
                self.assertFalse(output.exists())

    def test_compares_delayed_control_on_complete_shared_test_periods(self):
        self.write_sources(include_control=True)
        json_path, html_path = compare_reports(self.us, self.india, self.output)
        result = json.loads(json_path.read_text())
        us = result["markets"]["us"]
        india = result["markets"]["india"]
        self.assertEqual(result["settings"]["control_lag_sessions"], 1)
        self.assertEqual(us["delayed_attention"]["periods"], us["strategy"]["periods"])
        self.assertEqual(india["delayed_attention"]["periods"], india["strategy"]["periods"])
        self.assertAlmostEqual(us["delayed_attention"]["total_return"],
                               (1 - 0.02 - 0.001) * (1 + 0.03) - 1)
        self.assertAlmostEqual(india["delayed_attention"]["total_return"], 0.039)
        self.assertAlmostEqual(us["signal_control_gap"],
                               us["strategy"]["total_return"] - us["delayed_attention"]["total_return"])
        self.assertIn("temporal diagnostic", html_path.read_text())

    def test_compares_price_momentum_on_shared_test_periods(self):
        self.write_sources(include_momentum=True)
        json_path, html_path = compare_reports(self.us, self.india, self.output)
        result = json.loads(json_path.read_text())
        us, india = result["markets"]["us"], result["markets"]["india"]
        self.assertEqual(result["settings"]["momentum_policy"], "aligned_cash_start_v1")
        self.assertEqual(us["source_market_trace_sha256"],
                         sha256_file(self.us / "market_closes.csv"))
        self.assertEqual(us["momentum"]["periods"], us["strategy"]["periods"])
        self.assertEqual(india["momentum"]["periods"], india["strategy"]["periods"])
        self.assertAlmostEqual(us["momentum"]["total_return"],
                               (1 - 0.02 - 0.001) * (1 + 0.03) - 1)
        self.assertAlmostEqual(india["momentum"]["total_return"], 0.039)
        self.assertAlmostEqual(us["signal_momentum_gap"],
                               us["strategy"]["total_return"] - us["momentum"]["total_return"])
        self.assertIn("starts in cash", html_path.read_text())

    def test_report_writer_rejects_momentum_price_conflicting_with_market_trace(self):
        rows = make_rows("ABC", 5, [0.1, -0.02, 0.03])
        for index, field, error in (
            (1, "decision_close", "decision close disagrees"),
            (2, "reference_close", "reference close disagrees"),
        ):
            with self.subTest(field=field):
                momentum = momentum_for(rows)
                momentum[index][field] += 1.0
                output = self.output / f"bad-{field}"
                with self.assertRaisesRegex(ValueError, error):
                    write_report(rows, output, source="trends", metric="search_interest",
                                 test_start=date(2026, 1, 5), threshold=1.0,
                                 history=2, max_age_days=7, cost_bps=10,
                                 synthetic=True, momentum_rows=momentum,
                                 momentum_lookback=1, market_bars=market_for(rows))
                self.assertFalse(output.exists())

    def test_report_writer_rejects_skipped_market_close(self):
        rows = make_rows("ABC", 5, [0.1, -0.02, 0.03])
        bars = market_for(rows)
        bars.insert(1, MarketBar("ABC", rows[0].decision_at + timedelta(hours=1), 100.5))
        output = self.output / "skipped-close"
        with self.assertRaisesRegex(ValueError, "skips a market close"):
            write_report(rows, output, source="trends", metric="search_interest",
                         test_start=date(2026, 1, 5), threshold=1.0,
                         history=2, max_age_days=7, cost_bps=10,
                         synthetic=True, momentum_rows=momentum_for(rows),
                         momentum_lookback=1, market_bars=bars)
        self.assertFalse(output.exists())

    def test_report_writer_rejects_inconsistent_momentum_arithmetic(self):
        rows = make_rows("ABC", 5, [0.1, -0.02, 0.03])
        for index, field, value, error in (
            (1, "score", 0.5, "score disagrees"),
            (1, "position", 0, "position disagrees"),
            (1, "trading_cost", 0.0, "cost or return disagrees"),
            (1, "net_return", 0.0, "cost or return disagrees"),
            (0, "score", 0.0, "source fields present without a reference"),
        ):
            with self.subTest(index=index, field=field):
                momentum = momentum_for(rows)
                momentum[index][field] = value
                output = self.output / f"bad-{index}-{field}"
                with self.assertRaisesRegex(ValueError, error):
                    write_report(rows, output, source="trends", metric="search_interest",
                                 test_start=date(2026, 1, 5), threshold=1.0,
                                 history=2, max_age_days=7, cost_bps=10,
                                 synthetic=True, momentum_rows=momentum,
                                 momentum_lookback=1, market_bars=market_for(rows))
                self.assertFalse(output.exists())

    def test_compares_full_ordinary_report_with_all_diagnostics(self):
        self.write_sources(include_coverage=True, include_control=True,
                           include_momentum=True)
        json_path, html_path = compare_reports(self.us, self.india, self.output)
        result = json.loads(json_path.read_text())
        for market in result["markets"].values():
            self.assertIsNotNone(market["coverage"])
            self.assertIsNotNone(market["delayed_attention"])
            self.assertIsNotNone(market["momentum"])
            self.assertEqual(market["momentum"]["periods"], market["strategy"]["periods"])
            self.assertEqual(market["activity"]["strategy"]["periods"],
                             market["strategy"]["periods"])
        us = result["markets"]["us"]["activity"]
        india = result["markets"]["india"]["activity"]
        self.assertEqual(us["strategy"]["exits"], 1)
        self.assertEqual(india["strategy"]["entries"], 1)
        self.assertEqual(us["momentum"]["entries"], 1)
        self.assertEqual(us["momentum"]["exits"], 0)
        self.assertAlmostEqual(us["momentum"]["charged_cost_bps"], 10.0)
        self.assertAlmostEqual(india["momentum"]["charged_cost_bps"], 10.0)
        self.assertIn("Position activity", html_path.read_text())
        self.assertIn("preceding source-report period", html_path.read_text())

    def test_rejects_rehashed_invalid_strategy_ledger(self):
        for field, value, error in (
            ("signal_available_at", "2026-01-10T21:00:00+00:00", "unavailable at decision"),
            ("position", "0", "disagrees with rule"),
            ("trading_cost", "-0.001", "strategy position or trading cost"),
            ("net_return", "0.8", "disagrees with rule"),
        ):
            with self.subTest(field=field):
                self.write_sources()
                path = self.us / "periods.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                ledger[1][field] = value
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["periods_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_return_interval_or_split_edits(self):
        for field, value, error in (
            ("period_end", "2026-01-05T20:00:00+00:00", "must follow decision"),
            ("period_end", "2026-01-06T20:00:00+00:00", "end does not match"),
            ("period_end_session_date", "2026-01-07", "end does not match"),
            ("split", "train", "split disagrees"),
        ):
            with self.subTest(field=field, value=value):
                self.write_sources()
                path = self.us / "periods.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                ledger[0][field] = value
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["periods_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_market_close_or_benchmark_edits(self):
        for case, error in (
            ("benchmark", "benchmark return disagrees"),
            ("final close", "benchmark return disagrees"),
            ("close continuity", "market close changes"),
        ):
            with self.subTest(case=case):
                self.write_sources(include_coverage=True)
                path = self.us / "periods.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                if case == "benchmark":
                    ledger[2]["benchmark_return"] = "0.8"
                elif case == "final close":
                    ledger[2]["period_end_close"] = "999"
                else:
                    ledger[1]["execution_close"] = str(float(ledger[1]["execution_close"]) * 2)
                    ledger[1]["period_end_close"] = str(float(ledger[1]["period_end_close"]) * 2)
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["periods_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_changed_test_boundary_in_source_report(self):
        summary_path = self.us / "summary.json"
        summary = json.loads(summary_path.read_text())
        summary["config"]["test_start"] = "2026-01-06"
        summary_path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "split disagrees"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_summary_metrics_or_activity_not_in_period_ledger(self):
        for path, value, error in (
            (("metrics", "train", "benchmark", "periods"), 1, "metrics disagree"),
            (("metrics", "test", "strategy", "total_return"), 0.8, "metrics disagree"),
            (("metrics", "test", "momentum", "total_return"), 0.8, "metrics disagree"),
            (("metrics", "test", "delayed_attention", "total_return"), 0.8,
             "metrics disagree"),
            (("activity", "test", "strategy", "entries"), 99, "activity disagree"),
            (("activity", "all", "momentum", "charged_cost_bps"), 0.0,
             "activity disagree"),
        ):
            with self.subTest(path=path):
                self.write_sources(include_coverage=True, include_control=True,
                                   include_momentum=True)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                item = summary
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = value
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_compares_real_zero_score_and_later_missing_signal(self):
        for symbol, directory in (("ABC", self.us), ("XYZ", self.india)):
            bars = [MarketBar(symbol, datetime(2026, 1, 5 + offset, 21,
                                              tzinfo=timezone.utc), 100 + offset)
                    for offset in range(5)]
            signal = Signal(symbol, bars[0].close_at, "trends", "interest",
                            bars[0].close_at, bars[0].close_at, 50.0, 0.0)
            rows = run_backtest(bars, [signal], symbol=symbol,
                                test_start=date(2026, 1, 6), threshold=0.0,
                                cost_bps=10)
            write_report(rows, directory, source="trends", metric="interest",
                         test_start=date(2026, 1, 6), threshold=0.0, history=2,
                         cost_bps=10, synthetic=True)
        json_path, _ = compare_reports(self.us, self.india, self.output)
        result = json.loads(json_path.read_text())
        self.assertEqual(result["markets"]["us"]["strategy"]["periods"], 3)
        self.assertEqual(result["markets"]["us"]["activity"]["strategy"]["entries"], 1)
        self.assertEqual(result["markets"]["us"]["activity"]["strategy"]["exits"], 1)

    def test_rejects_unmatched_or_rehashed_invalid_momentum(self):
        self.write_sources(include_momentum=True, india_momentum=False)
        with self.assertRaisesRegex(ValueError, "momentum availability"):
            compare_reports(self.us, self.india, self.output)
        for field, value, error in (
            ("momentum_reference_close_at", "2026-01-09T21:00:00+00:00", "lookback or availability"),
            ("momentum_score", "0.8", "score does not match"),
            ("momentum_net_return", "0.8", "cost or return"),
        ):
            with self.subTest(field=field):
                self.write_sources(include_momentum=True)
                path = self.us / "periods.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                ledger[1][field] = value
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["periods_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_momentum_prices_outside_market_trace(self):
        for index, price_field, error in (
            (1, "momentum_decision_close", "decision close disagrees"),
            (2, "momentum_reference_close", "reference close disagrees"),
        ):
            with self.subTest(price_field=price_field):
                self.write_sources(include_momentum=True)
                path = self.us / "periods.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                ledger[index][price_field] = str(float(ledger[index][price_field]) + 1)
                decision_close = float(ledger[index]["momentum_decision_close"])
                reference_close = float(ledger[index]["momentum_reference_close"])
                ledger[index]["momentum_score"] = str(decision_close / reference_close - 1)
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["periods_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_tampered_or_rehashed_market_close_history(self):
        self.write_sources(include_momentum=True)
        path = self.us / "market_closes.csv"
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n")
        with self.assertRaisesRegex(ValueError, "market close ledger hash mismatch"):
            compare_reports(self.us, self.india, self.output)

        for case, error in (
            ("price", "momentum reference close disagrees"),
            ("extra history", "momentum source presence disagrees"),
            ("intermediate close", "skips a market close"),
        ):
            with self.subTest(case=case):
                self.write_sources(include_momentum=True)
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, trace = reader.fieldnames, list(reader)
                if case == "price":
                    trace[0]["close"] = "101"
                elif case == "extra history":
                    earlier = dict(trace[0])
                    earlier["close_at"] = "2026-01-03T21:00:00+00:00"
                    earlier["close"] = "99"
                    trace.insert(0, earlier)
                else:
                    intermediate = dict(trace[0])
                    intermediate["close_at"] = "2026-01-04T22:00:00+00:00"
                    intermediate["close"] = "100.5"
                    trace.insert(1, intermediate)
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(trace)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                metadata = summary["market_trace"]
                metadata["ledger_sha256"] = sha256_file(path)
                metadata["closes"] = len(trace)
                metadata["first_close_at"] = trace[0]["close_at"]
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_momentum_comparison_requires_market_close_metadata(self):
        self.write_sources(include_momentum=True)
        summary_path = self.us / "summary.json"
        summary = json.loads(summary_path.read_text())
        summary["market_trace"] = None
        summary_path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "invalid market close trace metadata"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_unmatched_or_rehashed_invalid_delayed_control(self):
        self.write_sources(include_control=True, india_control=False)
        with self.assertRaisesRegex(ValueError, "delayed-control availability"):
            compare_reports(self.us, self.india, self.output)
        for field, value, error in (
            ("control_source_decision_at", "2026-01-05T21:00:00+00:00", "lag or availability"),
            ("control_source_available_at", "2026-01-10T21:00:00+00:00", "lag or availability"),
            ("control_source_available_at", "2026-01-03T21:00:00+00:00", "lag or availability"),
            ("control_score", "3.0", "score disagrees"),
            ("control_net_return", "0.8", "cost or return"),
        ):
            with self.subTest(field=field):
                self.write_sources(include_control=True)
                path = self.us / "periods.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                ledger[1][field] = value
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["periods_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_compares_delayed_control_with_missing_earlier_signals(self):
        us_rows = make_rows("ABC", 5, [0.1, -0.02, 0.03],
                            ["usable", "stale", "usable"])
        india_rows = make_rows("XYZ", 6, [0.02, 0.04, -0.01],
                               ["usable", "stale", "usable"])
        us_path, india_path = self.us.parent / "missing-us", self.us.parent / "missing-india"
        for rows, path in ((us_rows, us_path), (india_rows, india_path)):
            write_report(rows, path, source="trends", metric="search_interest",
                         test_start=date(2026, 1, 5), threshold=1.0, history=2,
                         max_age_days=7, cost_bps=10, synthetic=True,
                         control_rows=control_for(rows), control_lag_sessions=1)
        json_path, _ = compare_reports(us_path, india_path, self.output)
        result = json.loads(json_path.read_text())
        self.assertEqual(result["markets"]["us"]["delayed_attention"]["periods"], 2)

    def test_rejects_tampered_or_unmatched_coverage_ledgers(self):
        self.write_sources(include_coverage=True)
        with (self.us / "coverage.csv").open("a", encoding="utf-8") as handle:
            handle.write("\n")
        with self.assertRaisesRegex(ValueError, "coverage ledger hash mismatch"):
            compare_reports(self.us, self.india, self.output)
        self.write_sources(include_coverage=True)
        india = json.loads((self.india / "summary.json").read_text())
        india.pop("coverage")
        (self.india / "summary.json").write_text(json.dumps(india))
        with self.assertRaisesRegex(ValueError, "coverage availability"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_future_availability_even_with_updated_ledger_digest(self):
        self.write_sources(include_coverage=True)
        path = self.us / "coverage.csv"
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fieldnames = reader.fieldnames
            ledger = list(reader)
        ledger[1]["latest_available_at"] = "2026-01-10T21:00:00+00:00"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(ledger)
        summary_path = self.us / "summary.json"
        summary = json.loads(summary_path.read_text())
        summary["coverage"]["ledger_sha256"] = sha256_file(path)
        summary_path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "future source value"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_coverage_that_disagrees_with_strategy_source(self):
        for index, field, value, error in (
            (1, "status", "stale", "status disagrees"),
            (2, "status", "usable", "status disagrees"),
            (1, "latest_observed_at", "2025-12-30T21:00:00+00:00", "source times disagree"),
            (1, "latest_available_at", "2026-01-03T21:00:00+00:00", "source times disagree"),
        ):
            with self.subTest(index=index, field=field):
                self.write_sources(include_coverage=True)
                path = self.us / "coverage.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                ledger[index][field] = value
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["coverage"]["ledger_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_coverage_summary_that_disagrees_with_hashed_ledger(self):
        for path, value, error in (
            (("all", "decisions"), 4, "summary counts"),
            (("test", "statuses", "stale"), 0, "summary counts"),
            (("test", "statuses", "usable"), True, "summary counts"),
            (("test", "usable_share"), 0.5, "usable share"),
            (("train", "usable_share"), 0.0, "usable share"),
        ):
            with self.subTest(path=path):
                self.write_sources(include_coverage=True)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                item = summary["coverage"]["summary"]
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = value
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_extra_coverage_decision_without_summary_update(self):
        self.write_sources(include_coverage=True)
        path = self.us / "coverage.csv"
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fields, ledger = reader.fieldnames, list(reader)
        extra = dict(ledger[0])
        extra.update({"decision_at": "2026-01-03T21:00:00+00:00",
                      "executed_at": "2026-01-04T21:00:00+00:00",
                      "session_date": "2026-01-04", "split": "train",
                      "status": "no_observation", "available_observations": "0",
                      "latest_observed_at": "", "latest_available_at": "",
                      "age_days": ""})
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows([extra, *ledger])
        summary_path = self.us / "summary.json"
        summary = json.loads(summary_path.read_text())
        summary["coverage"]["ledger_sha256"] = sha256_file(path)
        summary_path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "summary counts"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_coverage_classification_or_freshness_age(self):
        for index, field, value, error in (
            (1, "available_observations", "2", "history or freshness"),
            (2, "status", "insufficient_history", "history or freshness"),
            (2, "age_days", "7", "freshness age disagrees"),
            (2, "age_days", "", "missing freshness age"),
            (2, "age_days", "nan", "finite and nonnegative"),
        ):
            with self.subTest(index=index, field=field, value=value):
                self.write_sources(include_coverage=True)
                path = self.us / "coverage.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                ledger[index][field] = value
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["coverage"]["ledger_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_stale_status_becomes_invalid_at_freshness_boundary(self):
        self.write_sources(include_coverage=True)
        summary_path = self.us / "summary.json"
        summary = json.loads(summary_path.read_text())
        summary["config"]["max_age_days"] = 8
        summary_path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "history or freshness"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_coverage_count_or_source_regression(self):
        for updates, error in (
            ({1: {"available_observations": "4"}}, "count decreased"),
            ({2: {"latest_available_at": "2026-01-03T21:00:00+00:00"}},
             "source changed without a new observation"),
            ({2: {"available_observations": "4",
                  "latest_observed_at": "2025-12-28T21:00:00+00:00",
                  "age_days": "9"}}, "moved backward"),
            ({2: {"available_observations": "4",
                  "latest_observed_at": "2025-12-29T22:00:00+00:00",
                  "age_days": "7.958333333333333"}}, "already available earlier"),
        ):
            with self.subTest(updates=updates):
                self.write_sources(include_coverage=True)
                path = self.us / "coverage.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                for index, fields_to_change in updates.items():
                    ledger[index].update(fields_to_change)
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["coverage"]["ledger_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, error):
                    compare_reports(self.us, self.india, self.output)

    def test_rejects_reordered_coverage_decisions_with_updated_digest(self):
        self.write_sources(include_coverage=True)
        path = self.us / "coverage.csv"
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fields, ledger = reader.fieldnames, list(reader)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows([ledger[1], ledger[0], ledger[2]])
        summary_path = self.us / "summary.json"
        summary = json.loads(summary_path.read_text())
        summary["coverage"]["ledger_sha256"] = sha256_file(path)
        summary_path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "not chronological and continuous"):
            compare_reports(self.us, self.india, self.output)

    def test_rejects_rehashed_return_ledger_with_missing_coverage_period(self):
        for missing in ("first usable", "later stale"):
            with self.subTest(missing=missing):
                self.write_sources(include_coverage=True)
                path = self.us / "periods.csv"
                with path.open(newline="", encoding="utf-8") as handle:
                    reader = csv.DictReader(handle)
                    fields, ledger = reader.fieldnames, list(reader)
                if missing == "first usable":
                    ledger = ledger[1:]
                    ledger[0]["trading_cost"] = "0.001"
                    ledger[0]["net_return"] = "-0.021"
                else:
                    ledger = ledger[:-1]
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(ledger)
                summary_path = self.us / "summary.json"
                summary = json.loads(summary_path.read_text())
                summary["periods"] = len(ledger)
                summary["periods_sha256"] = sha256_file(path)
                summary_path.write_text(json.dumps(summary))
                with self.assertRaisesRegex(ValueError, "every decision from first usable"):
                    compare_reports(self.us, self.india, self.output)


if __name__ == "__main__":
    unittest.main()
