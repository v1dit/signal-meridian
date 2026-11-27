"""Command-line entry point for local research runs."""

import argparse
from datetime import date
from pathlib import Path

from .backtest import run_backtest
from .baselines import aligned_momentum_ledger
from .calendar import load_calendar, validate_market_calendar
from .compare import compare_reports, verify_comparison, verify_report
from .controls import delayed_attention_control
from .coverage import analyze_coverage, write_coverage_diagnostic
from .coverage_verify import verify_coverage_diagnostic
from .demo import write_demo_data
from .io import load_market, load_observations
from .protocol import (create_run_spec, create_sensitivity_spec,
                       create_walk_forward_spec, run_settings, sensitivity_settings,
                       verify_run_spec, verify_sensitivity_spec,
                       verify_walk_forward_spec, walk_forward_settings)
from .provenance import load_manifest
from .reddit import convert_reddit_capture
from .report import write_report
from .sensitivity import run_sensitivity, verify_sensitivity, write_sensitivity
from .signals import build_spike_signals
from .trends import convert_trends_export
from .walkforward import run_walk_forward, verify_walk_forward, write_walk_forward


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 2:
        raise argparse.ArgumentTypeError("must be at least 2")
    return number


def _at_least_one_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _nonnegative_float(value: str) -> float:
    number = float(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return number


def _add_research_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--symbol", default="DEMO")
    parser.add_argument("--source", default="trends")
    parser.add_argument("--metric", default="search_interest")
    parser.add_argument("--history", type=_positive_int, default=20)
    parser.add_argument("--max-age-days", type=int, default=7)
    parser.add_argument("--threshold", type=float, default=1.0)
    parser.add_argument("--cost-bps", type=_nonnegative_float, default=10.0)
    parser.add_argument("--momentum-lookback", type=_at_least_one_int, default=5)
    parser.add_argument("--control-lag-sessions", type=_at_least_one_int, default=5,
                        help="older attention-score lag for a past-only temporal control")
    parser.add_argument("--test-start", type=date.fromisoformat, default=date(2024, 7, 1))
    parser.add_argument("--out", type=Path, default=Path("reports/generated"))


def _add_walk_forward_options(parser: argparse.ArgumentParser, *, for_spec: bool = False) -> None:
    parser.add_argument("--symbol", required=for_spec, default=None if for_spec else "DEMO")
    parser.add_argument("--source", default="trends")
    parser.add_argument("--metric", default="search_interest")
    parser.add_argument("--history", type=_positive_int, default=20)
    parser.add_argument("--max-age-days", type=int, default=7)
    parser.add_argument("--cost-bps", type=_nonnegative_float, default=10.0)
    parser.add_argument("--thresholds", default="0,0.5,1,1.5,2",
                        help="comma-separated candidate thresholds fixed before testing")
    parser.add_argument("--initial-train-periods", type=_positive_int, default=60)
    parser.add_argument("--test-periods-per-fold", type=_at_least_one_int, default=20)
    if for_spec:
        parser.add_argument("--spec-out", type=Path, required=True)
    else:
        parser.add_argument("--out", type=Path, default=Path("reports/generated/walk-forward"))


def _add_sensitivity_options(parser: argparse.ArgumentParser, *, for_spec: bool = False) -> None:
    parser.add_argument("--symbol", required=for_spec, default=None if for_spec else "DEMO")
    parser.add_argument("--source", default="trends")
    parser.add_argument("--metric", default="search_interest")
    parser.add_argument("--max-age-days", type=int, default=7)
    parser.add_argument("--histories", default="10,20,30",
                        help="comma-separated spike history lengths fixed before testing")
    parser.add_argument("--thresholds", default="0,0.5,1,1.5,2",
                        help="comma-separated score thresholds fixed before testing")
    parser.add_argument("--costs-bps", default="0,10,25",
                        help="comma-separated one-way position-change costs in basis points")
    parser.add_argument("--test-start", type=date.fromisoformat, required=for_spec,
                        help="first out-of-sample exchange session date; required for imported data")
    if for_spec:
        parser.add_argument("--spec-out", type=Path, required=True)
    else:
        parser.add_argument("--out", type=Path, default=Path("reports/generated/sensitivity"))


def _add_coverage_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--symbol", default="DEMO")
    parser.add_argument("--source", default="trends")
    parser.add_argument("--metric", default="search_interest")
    parser.add_argument("--history", type=_positive_int, default=20)
    parser.add_argument("--max-age-days", type=int, default=7)
    parser.add_argument("--test-start", type=date.fromisoformat,
                        help="first out-of-sample exchange session date; required for imported data")
    parser.add_argument("--out", type=Path, default=Path("reports/generated/coverage"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="signal-meridian", description="Point-in-time signal research")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="generate synthetic data and run an example")
    demo.add_argument("--data-dir", type=Path, default=Path("data/processed/demo"))
    _add_research_options(demo)
    run = commands.add_parser("run", help="run on supplied market and observation CSVs")
    run.add_argument("--market", type=Path, required=True)
    run.add_argument("--observations", type=Path, required=True)
    run.add_argument("--calendar", type=Path, required=True,
                     help="exchange sessions with exact close timestamps")
    run.add_argument("--manifest", type=Path, required=True,
                     help="JSON provenance manifest with exact CSV SHA-256 hashes")
    _add_research_options(run)
    run.add_argument("--spec", type=Path,
                     help="verify a previously written experiment spec before backtesting")
    spec = commands.add_parser("spec-create", help="record run settings and input hashes without backtesting")
    spec.add_argument("--market", type=Path, required=True)
    spec.add_argument("--observations", type=Path, required=True)
    spec.add_argument("--calendar", type=Path, required=True)
    spec.add_argument("--manifest", type=Path, required=True)
    spec.add_argument("--symbol", required=True)
    spec.add_argument("--source", default="trends")
    spec.add_argument("--metric", default="search_interest")
    spec.add_argument("--history", type=_positive_int, default=20)
    spec.add_argument("--max-age-days", type=int, default=7)
    spec.add_argument("--threshold", type=float, default=1.0)
    spec.add_argument("--cost-bps", type=_nonnegative_float, default=10.0)
    spec.add_argument("--momentum-lookback", type=_at_least_one_int, default=5)
    spec.add_argument("--control-lag-sessions", type=_at_least_one_int, default=5)
    spec.add_argument("--test-start", type=date.fromisoformat, required=True)
    spec.add_argument("--spec-out", type=Path, required=True)
    trends = commands.add_parser("trends-import", help="convert one captured Trends Explore CSV")
    trends.add_argument("--input", type=Path, required=True)
    trends.add_argument("--out", type=Path, required=True)
    trends.add_argument("--symbol", required=True)
    trends.add_argument("--captured-at", required=True,
                        help="actual download time, ISO 8601 with UTC offset")
    trends.add_argument("--source-timezone", required=True,
                        help="IANA zone used to interpret export period labels")
    trends.add_argument("--value-column", help="exact column name when export has multiple series")
    trends.add_argument("--metric", default="search_interest")
    reddit = commands.add_parser("reddit-import", help="convert an authorized Reddit JSONL capture")
    reddit.add_argument("--input", type=Path, required=True)
    reddit.add_argument("--mapping", type=Path, required=True,
                        help="explicit company alias mapping JSON")
    reddit.add_argument("--out", type=Path, required=True)
    compare = commands.add_parser("compare", help="compare US and India test reports")
    compare.add_argument("--us", type=Path, required=True, help="US report directory")
    compare.add_argument("--india", type=Path, required=True, help="India report directory")
    compare.add_argument("--out", type=Path, required=True)
    compare_verify = commands.add_parser(
        "compare-verify", help="audit a saved comparison against its source reports")
    compare_verify.add_argument("--report", type=Path, required=True)
    compare_verify.add_argument("--us", type=Path, required=True, help="US report directory")
    compare_verify.add_argument("--india", type=Path, required=True, help="India report directory")
    report_verify = commands.add_parser(
        "report-verify", help="audit one saved report; optionally replay source files")
    report_verify.add_argument("--report", type=Path, required=True)
    report_verify.add_argument("--market", type=Path)
    report_verify.add_argument("--observations", type=Path)
    report_verify.add_argument("--calendar", type=Path)
    report_verify.add_argument("--manifest", type=Path)
    walk = commands.add_parser("walk-forward", help="past-only threshold selection on imported data")
    walk.add_argument("--market", type=Path, required=True)
    walk.add_argument("--observations", type=Path, required=True)
    walk.add_argument("--calendar", type=Path, required=True)
    walk.add_argument("--manifest", type=Path, required=True)
    _add_walk_forward_options(walk)
    walk.add_argument("--spec", type=Path,
                      help="verify candidate thresholds, fold settings, and input hashes before testing")
    walk_demo = commands.add_parser("walk-forward-demo", help="run walk-forward on synthetic data")
    walk_demo.add_argument("--data-dir", type=Path, default=Path("data/processed/demo"))
    _add_walk_forward_options(walk_demo)
    walk_verify = commands.add_parser(
        "walk-forward-verify", help="audit saved walk-forward folds and dashboard")
    walk_verify.add_argument("--report", type=Path, required=True)
    walk_verify.add_argument("--market", type=Path)
    walk_verify.add_argument("--observations", type=Path)
    walk_verify.add_argument("--calendar", type=Path)
    walk_verify.add_argument("--manifest", type=Path)
    walk_spec = commands.add_parser(
        "walk-forward-spec-create", help="record walk-forward candidates and input hashes without testing")
    walk_spec.add_argument("--market", type=Path, required=True)
    walk_spec.add_argument("--observations", type=Path, required=True)
    walk_spec.add_argument("--calendar", type=Path, required=True)
    walk_spec.add_argument("--manifest", type=Path, required=True)
    _add_walk_forward_options(walk_spec, for_spec=True)
    sensitivity = commands.add_parser("sensitivity", help="stress a prespecified grid on imported data")
    sensitivity.add_argument("--market", type=Path, required=True)
    sensitivity.add_argument("--observations", type=Path, required=True)
    sensitivity.add_argument("--calendar", type=Path, required=True)
    sensitivity.add_argument("--manifest", type=Path, required=True)
    _add_sensitivity_options(sensitivity)
    sensitivity.add_argument("--spec", type=Path,
                             help="verify a prespecified grid and source hashes before testing")
    sensitivity_demo = commands.add_parser("sensitivity-demo", help="stress a synthetic grid")
    sensitivity_demo.add_argument("--data-dir", type=Path, default=Path("data/processed/demo"))
    _add_sensitivity_options(sensitivity_demo)
    sensitivity_verify = commands.add_parser(
        "sensitivity-verify", help="audit a saved sensitivity grid and dashboard")
    sensitivity_verify.add_argument("--report", type=Path, required=True)
    sensitivity_verify.add_argument("--market", type=Path)
    sensitivity_verify.add_argument("--observations", type=Path)
    sensitivity_verify.add_argument("--calendar", type=Path)
    sensitivity_verify.add_argument("--manifest", type=Path)
    sensitivity_spec = commands.add_parser(
        "sensitivity-spec-create", help="record a sensitivity grid and input hashes without testing")
    sensitivity_spec.add_argument("--market", type=Path, required=True)
    sensitivity_spec.add_argument("--observations", type=Path, required=True)
    sensitivity_spec.add_argument("--calendar", type=Path, required=True)
    sensitivity_spec.add_argument("--manifest", type=Path, required=True)
    _add_sensitivity_options(sensitivity_spec, for_spec=True)
    coverage = commands.add_parser("coverage", help="diagnose imported source availability without a backtest")
    coverage.add_argument("--market", type=Path, required=True)
    coverage.add_argument("--observations", type=Path, required=True)
    coverage.add_argument("--calendar", type=Path, required=True)
    coverage.add_argument("--manifest", type=Path, required=True)
    _add_coverage_options(coverage)
    coverage_demo = commands.add_parser("coverage-demo", help="diagnose synthetic source availability")
    coverage_demo.add_argument("--data-dir", type=Path, default=Path("data/processed/demo"))
    _add_coverage_options(coverage_demo)
    coverage_verify = commands.add_parser(
        "coverage-verify", help="check a saved coverage-only report; optionally replay source files")
    coverage_verify.add_argument("--report", type=Path, required=True)
    coverage_verify.add_argument("--market", type=Path)
    coverage_verify.add_argument("--observations", type=Path)
    coverage_verify.add_argument("--calendar", type=Path)
    coverage_verify.add_argument("--manifest", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "spec-create":
            settings = run_settings(
                symbol=args.symbol, source=args.source, metric=args.metric,
                history=args.history, max_age_days=args.max_age_days,
                threshold=args.threshold, cost_bps=args.cost_bps,
                momentum_lookback=args.momentum_lookback, test_start=args.test_start,
                control_lag_sessions=args.control_lag_sessions,
            )
            path = create_run_spec(
                args.spec_out, market_path=args.market,
                observations_path=args.observations, calendar_path=args.calendar,
                manifest_path=args.manifest, settings=settings,
            )
            print(path.resolve())
            return 0
        if args.command == "sensitivity-spec-create":
            settings = sensitivity_settings(
                symbol=args.symbol, source=args.source, metric=args.metric,
                histories=[int(value.strip()) for value in args.histories.split(",")],
                thresholds=[float(value.strip()) for value in args.thresholds.split(",")],
                costs_bps=[float(value.strip()) for value in args.costs_bps.split(",")],
                max_age_days=args.max_age_days, test_start=args.test_start,
            )
            path = create_sensitivity_spec(
                args.spec_out, market_path=args.market,
                observations_path=args.observations, calendar_path=args.calendar,
                manifest_path=args.manifest, settings=settings,
            )
            print(path.resolve())
            return 0
        if args.command == "walk-forward-spec-create":
            settings = walk_forward_settings(
                symbol=args.symbol, source=args.source, metric=args.metric,
                history=args.history, max_age_days=args.max_age_days,
                thresholds=[float(value.strip()) for value in args.thresholds.split(",")],
                initial_train_periods=args.initial_train_periods,
                test_periods_per_fold=args.test_periods_per_fold,
                cost_bps=args.cost_bps,
            )
            path = create_walk_forward_spec(
                args.spec_out, market_path=args.market,
                observations_path=args.observations, calendar_path=args.calendar,
                manifest_path=args.manifest, settings=settings,
            )
            print(path.resolve())
            return 0
        if args.command == "trends-import":
            metadata = convert_trends_export(
                args.input, args.out, symbol=args.symbol,
                captured_at=args.captured_at, source_timezone=args.source_timezone,
                value_column=args.value_column, metric=args.metric,
            )
            print(args.out.resolve())
            print(args.out.with_suffix(".metadata.json").resolve())
            print(f"Converted {metadata['completed_periods']} completed periods; "
                  f"skipped {metadata['skipped_incomplete_periods']} incomplete periods")
            return 0
        if args.command == "reddit-import":
            metadata = convert_reddit_capture(args.input, args.mapping, args.out)
            print(args.out.resolve())
            print(args.out.with_suffix(".metadata.json").resolve())
            print(f"Converted {metadata['unique_records']} unique records into "
                  f"{metadata['completed_symbol_days']} completed symbol-days")
            return 0
        if args.command == "compare":
            for output in compare_reports(args.us, args.india, args.out):
                print(output.resolve())
            return 0
        if args.command == "compare-verify":
            result = verify_comparison(args.report, args.us, args.india)
            kind = " (synthetic)" if result["synthetic"] else ""
            print(f"Verified comparison{kind}: {result['symbols'][0]} / "
                  f"{result['symbols'][1]}, {result['window']['start']} to "
                  f"{result['window']['end']}; dashboard: "
                  f"{'verified' if result['dashboard_verified'] else 'unbound'}")
            return 0
        if args.command == "report-verify":
            result = verify_report(
                args.report, market_path=args.market,
                observations_path=args.observations,
                calendar_path=args.calendar, manifest_path=args.manifest,
            )
            kind = " (synthetic)" if result["synthetic"] else ""
            print(f"Verified {result['symbol']}{kind}: {result['periods']} return periods "
                  f"({result['test_periods']} test); "
                  f"ledgers: {', '.join(result['verified_ledgers'])}; "
                  f"dashboard: {'verified' if result['dashboard_verified'] else 'unbound'}; "
                  f"sources: {'replayed' if result['source_replayed'] else 'not checked'}")
            return 0
        if args.command == "coverage-verify":
            payload = verify_coverage_diagnostic(
                args.report, market_path=args.market,
                observations_path=args.observations,
                calendar_path=args.calendar, manifest_path=args.manifest,
            )
            print(f"Verified {payload['summary']['all']['decisions']} coverage decisions and "
                  f"{payload['observation_trace']['observations']} source observations; "
                  f"dashboard: {'verified' if 'dashboard_sha256' in payload else 'unbound'}; "
                  f"sources: {'replayed' if args.manifest is not None else 'not checked'}; "
                  "no backtest performed")
            return 0
        if args.command == "sensitivity-verify":
            result = verify_sensitivity(
                args.report, market_path=args.market,
                observations_path=args.observations,
                calendar_path=args.calendar, manifest_path=args.manifest,
            )
            kind = " (synthetic)" if result["synthetic"] else ""
            print(f"Verified {result['symbol']}{kind}: {result['scenarios']} sensitivity "
                  f"scenarios; dashboard: "
                  f"{'verified' if result['dashboard_verified'] else 'unbound'}; "
                  f"sources: {'replayed' if result['source_replayed'] else 'not checked'}")
            return 0
        if args.command == "walk-forward-verify":
            result = verify_walk_forward(
                args.report, market_path=args.market,
                observations_path=args.observations,
                calendar_path=args.calendar, manifest_path=args.manifest,
            )
            kind = " (synthetic)" if result["synthetic"] else ""
            print(f"Verified {result['symbol']}{kind}: {result['folds']} complete folds, "
                  f"{result['periods']} test periods; dashboard: "
                  f"{'verified' if result['dashboard_verified'] else 'unbound'}; "
                  f"sources: {'replayed' if result['source_replayed'] else 'not checked'}")
            return 0
        if args.command in {"coverage", "coverage-demo"}:
            synthetic = args.command == "coverage-demo"
            if synthetic:
                market_path, observations_path = write_demo_data(args.data_dir)
                provenance, session_dates = None, None
            else:
                if args.test_start is None:
                    raise ValueError("--test-start is required for imported-data coverage")
                market_path, observations_path = args.market, args.observations
                provenance = load_manifest(args.manifest, market_path=market_path,
                                           observations_path=observations_path,
                                           calendar_path=args.calendar)
            bars = load_market(market_path)
            observations = load_observations(observations_path)
            if not synthetic:
                sessions = load_calendar(args.calendar,
                                         exchange=provenance["calendar"]["exchange"],
                                         timezone=provenance["calendar"]["timezone"])
                session_dates = validate_market_calendar(bars, sessions, symbol=args.symbol)
            signals = build_spike_signals(
                bars, observations, symbol=args.symbol, source=args.source,
                metric=args.metric, history=args.history, max_age_days=args.max_age_days,
            )
            start = args.test_start or date(2024, 7, 1)
            result = analyze_coverage(
                bars, observations, signals, symbol=args.symbol, source=args.source,
                metric=args.metric, history=args.history, max_age_days=args.max_age_days,
                test_start=start, session_dates=session_dates,
            )
            for output in write_coverage_diagnostic(
                result, args.out, symbol=args.symbol, source=args.source,
                metric=args.metric, history=args.history,
                max_age_days=args.max_age_days, test_start=start,
                provenance=provenance, synthetic=synthetic,
                observations=observations,
            ):
                print(output.resolve())
            return 0
        if args.command in {"sensitivity", "sensitivity-demo"}:
            synthetic = args.command == "sensitivity-demo"
            histories = [int(value.strip()) for value in args.histories.split(",")]
            thresholds = [float(value.strip()) for value in args.thresholds.split(",")]
            costs_bps = [float(value.strip()) for value in args.costs_bps.split(",")]
            experiment_spec = None
            if synthetic:
                market_path, observations_path = write_demo_data(args.data_dir)
                provenance, session_dates = None, None
            else:
                if args.test_start is None:
                    raise ValueError("--test-start is required for imported-data sensitivity")
                market_path, observations_path = args.market, args.observations
                provenance = load_manifest(args.manifest, market_path=market_path,
                                           observations_path=observations_path,
                                           calendar_path=args.calendar)
                settings = sensitivity_settings(
                    symbol=args.symbol, source=args.source, metric=args.metric,
                    histories=histories, thresholds=thresholds, costs_bps=costs_bps,
                    max_age_days=args.max_age_days, test_start=args.test_start,
                )
                if args.spec is not None:
                    experiment_spec = verify_sensitivity_spec(
                        args.spec, market_path=market_path,
                        observations_path=observations_path, calendar_path=args.calendar,
                        manifest_path=args.manifest, settings=settings,
                    )
            bars = load_market(market_path)
            observations = load_observations(observations_path)
            if not synthetic:
                sessions = load_calendar(args.calendar,
                                         exchange=provenance["calendar"]["exchange"],
                                         timezone=provenance["calendar"]["timezone"])
                session_dates = validate_market_calendar(bars, sessions, symbol=args.symbol)
            result = run_sensitivity(
                bars, observations, symbol=args.symbol, source=args.source,
                metric=args.metric,
                test_start=args.test_start or date(2024, 7, 1),
                histories=histories, thresholds=thresholds,
                costs_bps=costs_bps,
                max_age_days=args.max_age_days, session_dates=session_dates,
            )
            for output in write_sensitivity(result, args.out, provenance=provenance,
                                            synthetic=synthetic,
                                            experiment_spec=experiment_spec):
                print(output.resolve())
            return 0
        if args.command in {"walk-forward", "walk-forward-demo"}:
            synthetic = args.command == "walk-forward-demo"
            thresholds = [float(value.strip()) for value in args.thresholds.split(",")]
            experiment_spec = None
            if synthetic:
                market_path, observations_path = write_demo_data(args.data_dir)
                provenance, session_dates = None, None
            else:
                market_path, observations_path = args.market, args.observations
                provenance = load_manifest(args.manifest, market_path=market_path,
                                           observations_path=observations_path,
                                           calendar_path=args.calendar)
                settings = walk_forward_settings(
                    symbol=args.symbol, source=args.source, metric=args.metric,
                    history=args.history, max_age_days=args.max_age_days,
                    thresholds=thresholds,
                    initial_train_periods=args.initial_train_periods,
                    test_periods_per_fold=args.test_periods_per_fold,
                    cost_bps=args.cost_bps,
                )
                if args.spec is not None:
                    experiment_spec = verify_walk_forward_spec(
                        args.spec, market_path=market_path,
                        observations_path=observations_path, calendar_path=args.calendar,
                        manifest_path=args.manifest, settings=settings,
                    )
            bars = load_market(market_path)
            observations = load_observations(observations_path)
            if not synthetic:
                sessions = load_calendar(args.calendar,
                                         exchange=provenance["calendar"]["exchange"],
                                         timezone=provenance["calendar"]["timezone"])
                session_dates = validate_market_calendar(bars, sessions, symbol=args.symbol)
            signals = build_spike_signals(
                bars, observations, symbol=args.symbol, source=args.source,
                metric=args.metric, history=args.history, max_age_days=args.max_age_days,
            )
            result = run_walk_forward(
                bars, signals, symbol=args.symbol, source=args.source, metric=args.metric,
                history=args.history, max_age_days=args.max_age_days,
                thresholds=thresholds, initial_train_periods=args.initial_train_periods,
                test_periods_per_fold=args.test_periods_per_fold,
                cost_bps=args.cost_bps, session_dates=session_dates,
            )
            for output in write_walk_forward(result, args.out, provenance=provenance,
                                             synthetic=synthetic,
                                             experiment_spec=experiment_spec):
                print(output.resolve())
            return 0
        if args.command == "demo":
            market_path, observations_path = write_demo_data(args.data_dir)
        else:
            market_path, observations_path = args.market, args.observations
        provenance = (load_manifest(args.manifest, market_path=market_path,
                                    observations_path=observations_path,
                                    calendar_path=args.calendar)
                      if args.command == "run" else None)
        experiment_spec = None
        if args.command == "run":
            settings = run_settings(
                symbol=args.symbol, source=args.source, metric=args.metric,
                history=args.history, max_age_days=args.max_age_days,
                threshold=args.threshold, cost_bps=args.cost_bps,
                momentum_lookback=args.momentum_lookback, test_start=args.test_start,
                control_lag_sessions=args.control_lag_sessions,
            )
            if args.spec is not None:
                experiment_spec = verify_run_spec(
                    args.spec, market_path=market_path,
                    observations_path=observations_path, calendar_path=args.calendar,
                    manifest_path=args.manifest, settings=settings,
                )
        bars = load_market(market_path)
        observations = load_observations(observations_path)
        session_dates = None
        if args.command == "run":
            sessions = load_calendar(args.calendar, exchange=provenance["calendar"]["exchange"],
                                     timezone=provenance["calendar"]["timezone"])
            session_dates = validate_market_calendar(bars, sessions, symbol=args.symbol)
        signals = build_spike_signals(
            bars, observations, symbol=args.symbol, source=args.source,
            metric=args.metric, history=args.history, max_age_days=args.max_age_days,
        )
        coverage = analyze_coverage(
            bars, observations, signals, symbol=args.symbol, source=args.source,
            metric=args.metric, history=args.history, max_age_days=args.max_age_days,
            test_start=args.test_start, session_dates=session_dates,
        )
        rows = run_backtest(
            bars, signals, symbol=args.symbol, test_start=args.test_start,
            threshold=args.threshold, cost_bps=args.cost_bps, session_dates=session_dates,
        )
        if not any(row.split == "train" for row in rows) or not any(row.split == "test" for row in rows):
            raise ValueError("test-start must leave at least one train and one test period")
        momentum_rows = aligned_momentum_ledger(
            bars, rows, symbol=args.symbol, lookback=args.momentum_lookback,
            cost_bps=args.cost_bps, session_dates=session_dates,
        )
        control_rows = delayed_attention_control(
            rows, signals, lag_sessions=args.control_lag_sessions,
            threshold=args.threshold, cost_bps=args.cost_bps,
        )
        outputs = write_report(
            rows, args.out, source=args.source, metric=args.metric,
            test_start=args.test_start, threshold=args.threshold,
            history=args.history, max_age_days=args.max_age_days, cost_bps=args.cost_bps,
            synthetic=args.command == "demo",
            provenance=provenance,
            momentum_rows=momentum_rows,
            momentum_lookback=args.momentum_lookback,
            market_bars=bars,
            observations=observations,
            control_rows=control_rows,
            control_lag_sessions=args.control_lag_sessions,
            coverage=coverage,
            experiment_spec=experiment_spec,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    for output in outputs:
        print(output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

