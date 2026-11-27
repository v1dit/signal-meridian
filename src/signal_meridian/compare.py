"""Auditable US–India comparison over a shared out-of-sample date window."""

import csv
import json
import tempfile
from datetime import date, timedelta
from html import escape
from math import isclose, isfinite
from pathlib import Path

from .backtest import run_backtest
from .baselines import MOMENTUM_POLICY, aligned_momentum_ledger
from .calendar import load_calendar, validate_market_calendar
from .controls import delayed_attention_control
from .coverage import STATUSES, analyze_coverage
from .io import load_market, load_observations, parse_timestamp
from .market_trace import load_market_trace
from .observation_trace import (audit_coverage_against_trace,
                                audit_signals_against_trace, load_observation_trace)
from .metrics import position_activity, series_metrics
from .provenance import load_manifest, sha256_file
from .report import write_report
from .signals import build_spike_signals

MATCHED_SETTINGS = ("source", "metric", "signal_policy", "momentum_policy", "history", "max_age_days", "momentum_lookback", "control_lag_sessions", "threshold",
                    "cost_bps", "test_start", "execution")
REQUIRED_PERIOD_COLUMNS = {"symbol", "split", "decision_at", "executed_at",
                           "execution_close", "session_date", "period_end",
                           "period_end_close", "period_end_session_date",
                           "score", "signal_observed_at", "signal_available_at",
                           "position", "gross_return", "trading_cost",
                           "net_return", "benchmark_return"}
REQUIRED_CONTROL_COLUMNS = {"control_source_decision_at", "control_source_available_at",
                            "control_score", "control_position", "control_trading_cost",
                            "control_net_return"}
REQUIRED_MOMENTUM_COLUMNS = {"momentum_reference_close_at", "momentum_reference_close",
                             "momentum_decision_close", "momentum_available_at",
                             "momentum_score", "momentum_position", "momentum_trading_cost",
                             "momentum_net_return"}
REQUIRED_COVERAGE_COLUMNS = {"decision_at", "executed_at", "session_date",
                             "split", "status", "available_observations",
                             "latest_observed_at", "latest_available_at", "age_days"}


def _matches_numeric_tree(actual: object, expected: object) -> bool:
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(_matches_numeric_tree(actual[key], value)
                        for key, value in expected.items()))
    if expected is None:
        return actual is None
    if type(expected) is int:
        return type(actual) is int and actual == expected
    if type(expected) is float:
        return (type(actual) in (int, float) and isfinite(actual) and isfinite(expected)
                and isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-12))
    return False


def _load_coverage(directory: Path, metadata: object, periods: list[dict], *,
                   history: object, max_age_days: object) -> tuple[dict, str] | tuple[None, None]:
    if metadata is None:
        return None, None
    if not isinstance(metadata, dict) or not isinstance(metadata.get("ledger_sha256"), str):
        raise ValueError(f"{directory}: invalid coverage metadata")
    if (type(history) is not int or history < 2
            or type(max_age_days) is not int or not 0 <= max_age_days <= timedelta.max.days):
        raise ValueError(f"{directory}: invalid coverage history or freshness setting")
    path = directory / "coverage.csv"
    expected_hash = metadata["ledger_sha256"]
    if sha256_file(path) != expected_hash:
        raise ValueError(f"{directory}: coverage ledger hash mismatch; rerun the source report")
    rows = {}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not REQUIRED_COVERAGE_COLUMNS.issubset(reader.fieldnames):
            raise ValueError(f"{path}: missing coverage columns; rerun the source report")
        for line, row in enumerate(reader, start=2):
            try:
                if None in row or any(row.get(key) is None for key in REQUIRED_COVERAGE_COLUMNS):
                    raise ValueError("malformed coverage row")
                decision = parse_timestamp(row["decision_at"])
                execution = parse_timestamp(row["executed_at"])
                session = date.fromisoformat(row["session_date"])
                if execution <= decision:
                    raise ValueError("execution must follow decision")
                if row["split"] not in {"train", "test"} or row["status"] not in STATUSES:
                    raise ValueError("invalid split or coverage status")
                available_count = int(row["available_observations"])
                if available_count < 0 or (available_count == 0) != (row["status"] == "no_observation"):
                    raise ValueError("coverage count does not match status")
                observed = available = age_days = None
                if available_count:
                    if not row["latest_observed_at"] or not row["latest_available_at"]:
                        raise ValueError("coverage value is missing source timestamps")
                    observed = parse_timestamp(row["latest_observed_at"])
                    available = parse_timestamp(row["latest_available_at"])
                    if observed > available or available > decision:
                        raise ValueError("coverage uses a future source value")
                    if not row["age_days"]:
                        raise ValueError("coverage value is missing freshness age")
                    age_days = float(row["age_days"])
                    if not isfinite(age_days) or age_days < 0:
                        raise ValueError("coverage freshness age must be finite and nonnegative")
                elif row["latest_observed_at"] or row["latest_available_at"]:
                    raise ValueError("coverage without observations has source timestamps")
                elif row["age_days"]:
                    raise ValueError("coverage without observations has a freshness age")
                if execution in rows:
                    raise ValueError("duplicate coverage execution")
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
            rows[execution] = {"session": session, "split": row["split"],
                               "status": row["status"], "decision": decision,
                               "observed": observed, "available": available,
                               "count": available_count, "age_days": age_days}
    for period in periods:
        item = rows.get(period["execution"])
        if (item is None or item["session"] != period["start"]
                or item["split"] != period["split"]
                or item["decision"] != period["decision"]):
            raise ValueError(f"{directory}: coverage does not align with period ledger")
        if (item["status"] == "usable") != (period["signal_available"] is not None):
            raise ValueError(f"{directory}: coverage status disagrees with strategy signal")
        if item["status"] == "usable" and (
            item["observed"] != period["signal_observed"]
            or item["available"] != period["signal_available"]
        ):
            raise ValueError(f"{directory}: coverage source times disagree with strategy signal")
    for item in rows.values():
        if item["count"] == 0:
            expected_status = "no_observation"
        elif item["count"] <= history:
            expected_status = "insufficient_history"
        elif item["decision"] - item["observed"] > timedelta(days=max_age_days):
            expected_status = "stale"
        else:
            expected_status = "usable"
        if item["status"] != expected_status:
            raise ValueError(f"{directory}: coverage status disagrees with history or freshness")
        if item["count"] and not isclose(
            item["age_days"], (item["decision"] - item["observed"]).total_seconds() / 86_400,
            rel_tol=1e-9, abs_tol=1e-9,
        ):
            raise ValueError(f"{directory}: coverage freshness age disagrees with source time")
    ordered = list(rows.items())
    for (previous_execution, previous), (_, current) in zip(ordered, ordered[1:]):
        if (current["decision"] != previous_execution
                or current["session"] <= previous["session"]):
            raise ValueError(f"{directory}: coverage decisions are not chronological and continuous")
        if current["count"] < previous["count"]:
            raise ValueError(f"{directory}: available observation count decreased across decisions")
        if (current["count"] == previous["count"]
                and (current["observed"], current["available"])
                != (previous["observed"], previous["available"])):
            raise ValueError(f"{directory}: coverage source changed without a new observation")
        if previous["observed"] is not None and current["observed"] < previous["observed"]:
            raise ValueError(f"{directory}: newest measured period moved backward")
        if (current["observed"] == previous["observed"]
                and current["available"] != previous["available"]):
            raise ValueError(f"{directory}: newest measured period changed availability time")
        if (current["observed"] != previous["observed"]
                and current["available"] <= previous["decision"]):
            raise ValueError(f"{directory}: newer measured period was already available earlier")
    first_usable = next((index for index, (_, item) in enumerate(ordered)
                         if item["status"] == "usable"), None)
    if (first_usable is None
            or [execution for execution, _ in ordered[first_usable:]]
            != [period["execution"] for period in periods]):
        raise ValueError(f"{directory}: return ledger must cover every decision from first usable coverage")
    summary = metadata.get("summary")
    if not isinstance(summary, dict):
        raise ValueError(f"{directory}: missing coverage summary")
    for split in ("all", "train", "test"):
        selected = [row for row in rows.values() if split == "all" or row["split"] == split]
        counts = {status: sum(row["status"] == status for row in selected)
                  for status in STATUSES}
        expected_share = counts["usable"] / len(selected) if selected else None
        item = summary.get(split)
        if (not isinstance(item, dict)
                or type(item.get("decisions")) is not int
                or item["decisions"] != len(selected)
                or not isinstance(item.get("statuses"), dict)
                or set(item["statuses"]) != set(STATUSES)
                or any(type(item["statuses"][status]) is not int
                       or item["statuses"][status] != count
                       for status, count in counts.items())):
            raise ValueError(f"{directory}: coverage summary counts disagree with ledger")
        share = item.get("usable_share")
        if expected_share is None:
            valid_share = share is None
        else:
            valid_share = (type(share) in (int, float) and isfinite(share)
                           and isclose(share, expected_share, rel_tol=1e-12, abs_tol=1e-12))
        if not valid_share:
            raise ValueError(f"{directory}: coverage summary usable share disagrees with ledger")
    return rows, expected_hash


def _load_report(directory: str | Path) -> dict:
    directory = Path(directory)
    summary_path, periods_path = directory / "summary.json", directory / "periods.csv"
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{summary_path}: invalid JSON: {exc}") from exc
    if not isinstance(summary, dict) or not isinstance(summary.get("config"), dict):
        raise ValueError(f"{summary_path}: missing report config")
    if any(setting not in summary["config"] for setting in MATCHED_SETTINGS):
        raise ValueError(f"{summary_path}: missing comparable research settings; rerun the source report")
    if not isinstance(summary["config"].get("symbol"), str) or not summary["config"]["symbol"]:
        raise ValueError(f"{summary_path}: missing symbol")
    if not isinstance(summary["config"].get("synthetic"), bool):
        raise ValueError(f"{summary_path}: synthetic flag must be a boolean")
    if (type(summary["config"].get("threshold")) not in (int, float)
            or not isfinite(summary["config"]["threshold"])
            or type(summary["config"].get("cost_bps")) not in (int, float)
            or not isfinite(summary["config"]["cost_bps"])
            or summary["config"]["cost_bps"] < 0):
        raise ValueError(f"{summary_path}: invalid strategy threshold or cost")
    try:
        test_start = date.fromisoformat(summary["config"]["test_start"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{summary_path}: invalid test-start date") from exc
    control_metadata = summary.get("control")
    control_lag = summary["config"]["control_lag_sessions"]
    if (control_metadata is None) != (control_lag is None):
        raise ValueError(f"{summary_path}: control metadata and lag must appear together")
    if control_metadata is not None:
        if (not isinstance(control_metadata, dict) or type(control_lag) is not int
                or control_lag < 1 or control_metadata.get("lag_sessions") != control_lag
                or not isinstance(control_metadata.get("definition"), str)
                or not control_metadata["definition"]
                or type(control_metadata.get("source_signal_periods")) is not int
                or control_metadata["source_signal_periods"] < 0
                or type(summary["config"].get("threshold")) not in (int, float)
                or not isfinite(summary["config"]["threshold"])
                or type(summary["config"].get("cost_bps")) not in (int, float)
                or not isfinite(summary["config"]["cost_bps"])
                or summary["config"]["cost_bps"] < 0):
            raise ValueError(f"{summary_path}: invalid delayed-control metadata")
    momentum_metadata = summary.get("momentum")
    momentum_lookback = summary["config"]["momentum_lookback"]
    if (momentum_metadata is None) != (momentum_lookback is None):
        raise ValueError(f"{summary_path}: momentum metadata and lookback must appear together")
    if momentum_metadata is not None:
        if (not isinstance(momentum_metadata, dict) or type(momentum_lookback) is not int
                or momentum_lookback < 1
                or summary["config"]["momentum_policy"] != MOMENTUM_POLICY
                or momentum_metadata.get("policy") != MOMENTUM_POLICY
                or momentum_metadata.get("lookback_sessions") != momentum_lookback
                or not isinstance(momentum_metadata.get("definition"), str)
                or not momentum_metadata["definition"]
                or type(momentum_metadata.get("source_signal_periods")) is not int
                or momentum_metadata["source_signal_periods"] < 0
                or type(summary["config"].get("cost_bps")) not in (int, float)
                or not isfinite(summary["config"]["cost_bps"])
                or summary["config"]["cost_bps"] < 0):
            raise ValueError(f"{summary_path}: invalid momentum metadata")
    expected_hash = summary.get("periods_sha256")
    if not isinstance(expected_hash, str) or sha256_file(periods_path) != expected_hash:
        raise ValueError(f"{directory}: period ledger hash mismatch; rerun the source report")
    if momentum_metadata is None:
        if summary.get("market_trace") is not None:
            raise ValueError(f"{summary_path}: market trace requires momentum metadata")
        market_trace = None
    else:
        market_trace = load_market_trace(
            directory / "market_closes.csv", summary.get("market_trace"),
            symbol=summary["config"]["symbol"], lookback=momentum_lookback,
        )
    market_index = ({bar.close_at: index for index, bar in enumerate(market_trace)}
                    if market_trace is not None else {})
    observation_metadata = summary.get("observation_trace")
    observation_trace = (load_observation_trace(
        directory / "observations_trace.csv", observation_metadata,
        source=summary["config"]["source"], symbol=summary["config"]["symbol"],
        metric=summary["config"]["metric"],
    ) if observation_metadata is not None else None)
    rows = []
    previous_strategy_position = 0
    previous_control_position = 0
    control_source_count = 0
    previous_momentum_position = 0
    momentum_source_count = 0
    with periods_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not REQUIRED_PERIOD_COLUMNS.issubset(reader.fieldnames):
            raise ValueError(f"{periods_path}: missing period columns")
        if control_metadata is not None and not REQUIRED_CONTROL_COLUMNS.issubset(reader.fieldnames):
            raise ValueError(f"{periods_path}: missing delayed-control columns")
        if momentum_metadata is not None and not REQUIRED_MOMENTUM_COLUMNS.issubset(reader.fieldnames):
            raise ValueError(f"{periods_path}: missing momentum columns")
        required = (REQUIRED_PERIOD_COLUMNS
                    | (REQUIRED_CONTROL_COLUMNS if control_metadata else set())
                    | (REQUIRED_MOMENTUM_COLUMNS if momentum_metadata else set()))
        for line, row in enumerate(reader, start=2):
            try:
                if None in row or any(row.get(key) is None for key in required):
                    raise ValueError("malformed period row")
                start = date.fromisoformat(row["session_date"])
                end = date.fromisoformat(row["period_end_session_date"])
                decision = parse_timestamp(row["decision_at"])
                execution = parse_timestamp(row["executed_at"])
                period_end = parse_timestamp(row["period_end"])
                if end <= start:
                    raise ValueError("period end must follow execution session")
                if execution <= decision or period_end <= execution:
                    raise ValueError("return interval must follow decision and execution")
                if row["split"] != ("test" if start >= test_start else "train"):
                    raise ValueError("period split disagrees with execution session and test start")
                if rows and (rows[-1]["period_end"] != execution
                             or rows[-1]["end"] != start):
                    raise ValueError("return period end does not match next execution session")
                net, benchmark = float(row["net_return"]), float(row["benchmark_return"])
                gross, strategy_score = float(row["gross_return"]), float(row["score"])
                position, trading_cost = int(row["position"]), float(row["trading_cost"])
                execution_close = float(row["execution_close"])
                period_end_close = float(row["period_end_close"])
                if not all(isfinite(value) for value in
                           (net, benchmark, gross, strategy_score, execution_close, period_end_close)):
                    raise ValueError("strategy values and returns must be finite")
                if execution_close <= 0 or period_end_close <= 0:
                    raise ValueError("market closes must be positive")
                if not isclose(benchmark, period_end_close / execution_close - 1.0,
                               rel_tol=1e-10, abs_tol=1e-12):
                    raise ValueError("benchmark return disagrees with market closes")
                if rows and rows[-1]["period_end_close"] != execution_close:
                    raise ValueError("market close changes across consecutive return periods")
                if market_trace is not None:
                    if any(time not in market_index for time in (decision, execution, period_end)):
                        raise ValueError("market close trace misses a return period")
                    if (market_index[execution] != market_index[decision] + 1
                            or market_index[period_end] != market_index[execution] + 1):
                        raise ValueError("return interval skips a market close")
                    if (not isclose(execution_close, market_trace[market_index[execution]].close,
                                    rel_tol=1e-10, abs_tol=1e-12)
                            or not isclose(period_end_close, market_trace[market_index[period_end]].close,
                                           rel_tol=1e-10, abs_tol=1e-12)):
                        raise ValueError("return prices disagree with market close trace")
                if position not in (0, 1) or not isfinite(trading_cost) or trading_cost < 0:
                    raise ValueError("strategy position or trading cost is invalid")
                observed_at, available_at = row["signal_observed_at"], row["signal_available_at"]
                if bool(observed_at) != bool(available_at):
                    raise ValueError("strategy source timestamps are incomplete")
                observed = available = None
                if observed_at:
                    observed = parse_timestamp(observed_at)
                    available = parse_timestamp(available_at)
                    if observed > available or available > decision:
                        raise ValueError("strategy uses a source unavailable at decision")
                    expected_position = int(strategy_score >= summary["config"]["threshold"])
                else:
                    if strategy_score != 0.0:
                        raise ValueError("missing strategy signal has nonzero score")
                    expected_position = 0
                expected_cost = abs(expected_position - previous_strategy_position) * summary["config"]["cost_bps"] / 10_000.0
                expected_gross = expected_position * benchmark
                if (position != expected_position
                        or not isclose(trading_cost, expected_cost, rel_tol=1e-10, abs_tol=1e-12)
                        or not isclose(gross, expected_gross, rel_tol=1e-10, abs_tol=1e-12)
                        or not isclose(net, expected_gross - expected_cost,
                                       rel_tol=1e-10, abs_tol=1e-12)):
                    raise ValueError("strategy position, cost, or return disagrees with rule and benchmark")
                previous_strategy_position = position
                if row["split"] not in {"train", "test"}:
                    raise ValueError("invalid split")
                if row["symbol"] != summary["config"].get("symbol"):
                    raise ValueError("period symbol does not match report config")
                if rows and decision <= rows[-1]["decision"]:
                    raise ValueError("period decisions are not strictly ordered")
                if rows and decision != rows[-1]["execution"]:
                    raise ValueError("period decisions do not follow prior executions")
                momentum_net = momentum_position = momentum_cost = None
                if momentum_metadata is not None:
                    reference_at = row["momentum_reference_close_at"]
                    reference_close_text = row["momentum_reference_close"]
                    decision_close_text = row["momentum_decision_close"]
                    available_at = row["momentum_available_at"]
                    score_text = row["momentum_score"]
                    decision_index = market_index[decision]
                    trace_reference = (market_trace[decision_index - momentum_lookback]
                                       if decision_index >= momentum_lookback else None)
                    if bool(reference_at) != (trace_reference is not None):
                        raise ValueError("momentum source presence disagrees with market lookback")
                    if reference_at:
                        reference_time = parse_timestamp(reference_at)
                        expected_reference = (rows[len(rows) - momentum_lookback]["decision"]
                                              if len(rows) >= momentum_lookback else None)
                        if (reference_time >= decision or parse_timestamp(available_at) != decision
                                or (expected_reference is not None and reference_time != expected_reference)
                                or (expected_reference is None and rows
                                    and reference_time >= rows[0]["decision"])):
                            raise ValueError("momentum reference violates lookback or availability")
                        reference_close = float(reference_close_text)
                        decision_close = float(decision_close_text)
                        score = float(score_text)
                        if (not all(isfinite(value) for value in (reference_close, decision_close, score))
                                or reference_close <= 0 or decision_close <= 0):
                            raise ValueError("momentum score does not match source closes")
                        if not isclose(decision_close, market_trace[decision_index].close,
                                       rel_tol=1e-10, abs_tol=1e-12):
                            raise ValueError("momentum decision close disagrees with market close trace")
                        if (reference_time != trace_reference.close_at
                                or not isclose(reference_close, trace_reference.close,
                                               rel_tol=1e-10, abs_tol=1e-12)):
                            raise ValueError("momentum reference close disagrees with market close trace")
                        expected_score = (market_trace[decision_index].close
                                          / trace_reference.close - 1)
                        if not isclose(score, expected_score, rel_tol=1e-10, abs_tol=1e-12):
                            raise ValueError("momentum score does not match source closes")
                        momentum_source_count += 1
                    elif (reference_close_text or decision_close_text or available_at or score_text
                          or len(rows) >= momentum_lookback):
                        raise ValueError("momentum source is missing or incomplete")
                    momentum_position = int(row["momentum_position"])
                    expected_position = int(expected_score >= 0) if reference_at else 0
                    if momentum_position not in (0, 1) or momentum_position != expected_position:
                        raise ValueError("momentum position does not match source score")
                    momentum_cost = float(row["momentum_trading_cost"])
                    momentum_net = float(row["momentum_net_return"])
                    expected_cost = abs(momentum_position - previous_momentum_position) * summary["config"]["cost_bps"] / 10_000.0
                    if (not isfinite(momentum_cost) or not isfinite(momentum_net)
                            or not isclose(momentum_cost, expected_cost, rel_tol=1e-10, abs_tol=1e-12)
                            or not isclose(momentum_net, momentum_position * benchmark - momentum_cost,
                                           rel_tol=1e-10, abs_tol=1e-12)):
                        raise ValueError("momentum cost or return does not match period ledger")
                    previous_momentum_position = momentum_position
                control_net = control_position = control_cost = None
                if control_metadata is not None:
                    source_at = row["control_source_decision_at"]
                    available_at = row["control_source_available_at"]
                    score_text = row["control_score"]
                    if bool(source_at) != bool(available_at):
                        raise ValueError("delayed control source timestamps are incomplete")
                    earlier = rows[len(rows) - control_lag] if len(rows) >= control_lag else None
                    expected_source = (earlier if earlier is not None
                                       and earlier["signal_available"] is not None else None)
                    if bool(source_at) != (expected_source is not None):
                        raise ValueError("delayed control source presence disagrees with earlier signal")
                    if source_at:
                        source_decision = parse_timestamp(source_at)
                        source_available = parse_timestamp(available_at)
                        if (source_decision != expected_source["decision"]
                                or source_available != expected_source["signal_available"]
                                or source_decision >= decision):
                            raise ValueError("delayed control source violates lag or availability")
                        score = float(score_text)
                        if not isfinite(score) or score != expected_source["score"]:
                            raise ValueError("delayed control score disagrees with earlier signal")
                        control_source_count += 1
                    elif score_text != "":
                        raise ValueError("delayed control score has no source")
                    control_position = int(row["control_position"])
                    expected_position = (int(expected_source["score"] >= summary["config"]["threshold"])
                                         if expected_source is not None else 0)
                    if control_position not in (0, 1) or control_position != expected_position:
                        raise ValueError("delayed control position does not match source score")
                    control_cost = float(row["control_trading_cost"])
                    control_net = float(row["control_net_return"])
                    expected_cost = abs(control_position - previous_control_position) * summary["config"]["cost_bps"] / 10_000.0
                    if (not isfinite(control_cost) or not isfinite(control_net)
                            or not isclose(control_cost, expected_cost, rel_tol=1e-10, abs_tol=1e-12)
                            or not isclose(control_net, control_position * benchmark - control_cost,
                                           rel_tol=1e-10, abs_tol=1e-12)):
                        raise ValueError("delayed control cost or return does not match period ledger")
                    previous_control_position = control_position
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{periods_path}:{line}: {exc}") from exc
            rows.append({"start": start, "end": end, "decision": decision,
                         "execution": execution, "execution_close": execution_close,
                         "period_end": period_end, "period_end_close": period_end_close,
                         "net": net,
                         "score": strategy_score,
                         "signal_observed": observed, "signal_available": available,
                         "position": position, "cost": trading_cost,
                         "benchmark": benchmark, "control_net": control_net,
                         "control_position": control_position, "control_cost": control_cost,
                         "momentum_net": momentum_net,
                         "momentum_position": momentum_position, "momentum_cost": momentum_cost,
                         "split": row["split"]})
    if len(rows) != summary.get("periods"):
        raise ValueError(f"{directory}: period count does not match report summary")
    if control_metadata is not None and control_source_count != control_metadata["source_signal_periods"]:
        raise ValueError(f"{directory}: delayed-control source count does not match report summary")
    if momentum_metadata is not None and momentum_source_count != momentum_metadata["source_signal_periods"]:
        raise ValueError(f"{directory}: momentum source count does not match report summary")
    if market_trace is not None and rows and market_trace[-1].close_at != rows[-1]["period_end"]:
        raise ValueError(f"{directory}: market close trace does not end at final return close")
    if (observation_trace is not None and parse_timestamp(
            observation_metadata["through_decision_at"]) != rows[-1]["decision"]):
        raise ValueError(f"{directory}: observation trace boundary disagrees with final decision")
    test_rows = [row for row in rows if row["split"] == "test"]
    if not test_rows:
        raise ValueError(f"{directory}: no out-of-sample periods")
    if any(left["start"] >= right["start"] for left, right in zip(test_rows, test_rows[1:])):
        raise ValueError(f"{directory}: test sessions are not strictly ordered")
    coverage, coverage_hash = _load_coverage(
        directory, summary.get("coverage"), rows,
        history=summary["config"]["history"],
        max_age_days=summary["config"]["max_age_days"],
    )
    if observation_trace is not None and coverage is not None:
        audit_coverage_against_trace(observation_trace, [
            (item["decision"], item["count"], item["observed"], item["available"])
            for item in coverage.values()
        ])
    if observation_trace is not None:
        audit_signals_against_trace(observation_trace, [
            (row["decision"], row["score"], row["signal_observed"],
             row["signal_available"], row["position"]) for row in rows
        ], history=summary["config"]["history"],
            max_age_days=summary["config"]["max_age_days"],
            threshold=summary["config"]["threshold"])
    expected_metrics = {}
    for split in ("all", "train", "test"):
        selected = [row for row in rows if split == "all" or row["split"] == split]
        series = {"strategy": [row["net"] for row in selected],
                  "benchmark": [row["benchmark"] for row in selected]}
        if momentum_metadata is not None:
            series["momentum"] = [row["momentum_net"] for row in selected]
        if control_metadata is not None:
            series["delayed_attention"] = [row["control_net"] for row in selected]
        expected_metrics[split] = {name: series_metrics(values)
                                   for name, values in series.items()}
    if not _matches_numeric_tree(summary.get("metrics"), expected_metrics):
        raise ValueError(f"{directory}: source report metrics disagree with period ledger")
    activity_series = {"strategy": ("position", "cost")}
    if momentum_metadata is not None:
        activity_series["momentum"] = ("momentum_position", "momentum_cost")
    if control_metadata is not None:
        activity_series["delayed_attention"] = ("control_position", "control_cost")
    activity_by_series = {
        name: position_activity([(row["split"], row[position], row[cost]) for row in rows])
        for name, (position, cost) in activity_series.items()
    }
    expected_activity = {
        split: {name: values[split] for name, values in activity_by_series.items()}
        for split in ("all", "train", "test")
    }
    if not _matches_numeric_tree(summary.get("activity"), expected_activity):
        raise ValueError(f"{directory}: source report activity disagrees with period ledger")
    return {"config": summary["config"], "provenance": summary.get("provenance"),
            "experiment_spec": summary.get("experiment_spec"),
            "rows": rows, "test_rows": test_rows, "summary_sha256": sha256_file(summary_path),
            "periods_sha256": expected_hash, "coverage": coverage,
            "coverage_sha256": coverage_hash, "control": control_metadata,
            "momentum": momentum_metadata,
            "dashboard_bound": "dashboard_sha256" in summary,
            "dashboard_sha256": summary.get("dashboard_sha256"),
            "market_trace_sha256": (summary["market_trace"]["ledger_sha256"]
                                    if market_trace is not None else None),
            "observation_trace_sha256": (observation_metadata["ledger_sha256"]
                                          if observation_trace is not None else None)}


def verify_report(
    directory: str | Path, *,
    market_path: str | Path | None = None,
    observations_path: str | Path | None = None,
    calendar_path: str | Path | None = None,
    manifest_path: str | Path | None = None,
) -> dict:
    """Audit one report; optionally replay exact hash-bound imported inputs."""
    directory = Path(directory)
    report = _load_report(directory)
    if report["dashboard_bound"]:
        dashboard = Path(directory) / "index.html"
        try:
            actual_hash = sha256_file(dashboard)
        except FileNotFoundError as exc:
            raise ValueError(f"{dashboard}: dashboard is missing") from exc
        if (not isinstance(report["dashboard_sha256"], str)
                or actual_hash != report["dashboard_sha256"]):
            raise ValueError(f"{dashboard}: dashboard hash mismatch")
    ledgers = ["periods"]
    for name, present in (
        ("coverage", report["coverage"] is not None),
        ("market_closes", report["market_trace_sha256"] is not None),
        ("observations_trace", report["observation_trace_sha256"] is not None),
    ):
        if present:
            ledgers.append(name)
    source_paths = (market_path, observations_path, calendar_path, manifest_path)
    if any(path is not None for path in source_paths) and not all(
            path is not None for path in source_paths):
        raise ValueError("source replay requires market, observations, calendar, and manifest")
    source_replayed = all(path is not None for path in source_paths)
    if source_replayed:
        if report["config"]["synthetic"]:
            raise ValueError("source replay with a manifest requires an imported-data report")
        manifest = load_manifest(
            manifest_path, market_path=market_path,
            observations_path=observations_path, calendar_path=calendar_path,
        )
        if manifest != report["provenance"]:
            raise ValueError(f"{directory}: source manifest differs from report provenance")
        config = report["config"]
        bars = load_market(market_path)
        observations = load_observations(observations_path)
        sessions = load_calendar(
            calendar_path, exchange=manifest["calendar"]["exchange"],
            timezone=manifest["calendar"]["timezone"],
        )
        session_dates = validate_market_calendar(
            bars, sessions, symbol=config["symbol"])
        test_start = date.fromisoformat(config["test_start"])
        signals = build_spike_signals(
            bars, observations, symbol=config["symbol"], source=config["source"],
            metric=config["metric"], history=config["history"],
            max_age_days=config["max_age_days"],
        )
        coverage = analyze_coverage(
            bars, observations, signals, symbol=config["symbol"],
            source=config["source"], metric=config["metric"],
            history=config["history"], max_age_days=config["max_age_days"],
            test_start=test_start, session_dates=session_dates,
        )
        rows = run_backtest(
            bars, signals, symbol=config["symbol"], test_start=test_start,
            threshold=config["threshold"], cost_bps=config["cost_bps"],
            session_dates=session_dates,
        )
        lookback = config["momentum_lookback"]
        momentum_rows = (aligned_momentum_ledger(
            bars, rows, symbol=config["symbol"], lookback=lookback,
            cost_bps=config["cost_bps"], session_dates=session_dates,
        ) if lookback is not None else None)
        lag = config["control_lag_sessions"]
        control_rows = (delayed_attention_control(
            rows, signals, lag_sessions=lag, threshold=config["threshold"],
            cost_bps=config["cost_bps"],
        ) if lag is not None else None)
        with tempfile.TemporaryDirectory(prefix="signal-meridian-report-verify-") as temporary:
            regenerated = write_report(
                rows, temporary, source=config["source"], metric=config["metric"],
                test_start=test_start, threshold=config["threshold"],
                history=config["history"], max_age_days=config["max_age_days"],
                cost_bps=config["cost_bps"], provenance=manifest,
                momentum_rows=momentum_rows, momentum_lookback=lookback,
                market_bars=bars, observations=observations,
                control_rows=control_rows, control_lag_sessions=lag,
                coverage=coverage, experiment_spec=report["experiment_spec"],
            )
            for expected in regenerated:
                saved = directory / expected.name
                if not saved.is_file() or sha256_file(saved) != sha256_file(expected):
                    raise ValueError(f"{saved}: saved report disagrees with source replay")
    return {"symbol": report["config"]["symbol"],
            "periods": len(report["rows"]),
            "test_periods": len(report["test_rows"]),
            "synthetic": report["config"]["synthetic"],
            "verified_ledgers": ledgers,
            "dashboard_verified": report["dashboard_bound"],
            "source_replayed": source_replayed,
            "momentum": report["momentum"] is not None,
            "delayed_attention": report["control"] is not None}


def _pct(value: float | int | None) -> str:
    return "—" if value is None else f"{value * 100:+.2f}%"


def _comparison_payload(us: dict, india: dict) -> dict:
    """Recompute matched-window results from two audited source reports."""
    if (us["control"] is None) != (india["control"] is None):
        raise ValueError("source reports differ in delayed-control availability; rerun both reports")
    if (us["momentum"] is None) != (india["momentum"] is None):
        raise ValueError("source reports differ in momentum availability; rerun both reports")
    if (us["observation_trace_sha256"] is None) != (india["observation_trace_sha256"] is None):
        raise ValueError("source reports differ in observation trace availability; rerun both reports")
    for setting in MATCHED_SETTINGS:
        if us["config"].get(setting) != india["config"].get(setting):
            raise ValueError(f"research settings differ: {setting}")
    if us["config"].get("synthetic") != india["config"].get("synthetic"):
        raise ValueError("cannot compare a synthetic report with an imported-data report")
    if (us["coverage"] is None) != (india["coverage"] is None):
        raise ValueError("source reports differ in coverage availability; rerun both reports")
    synthetic = bool(us["config"].get("synthetic"))
    if not synthetic:
        for label, report, currency in (("US", us, "USD"), ("India", india, "INR")):
            provenance = report["provenance"]
            if not isinstance(provenance, dict) or not isinstance(provenance.get("market"), dict):
                raise ValueError(f"{label} report needs market provenance")
            if provenance["market"].get("currency") != currency:
                raise ValueError(f"{label} report currency must be {currency}")
            if not isinstance(provenance["market"].get("exchange"), str) or not provenance["market"]["exchange"]:
                raise ValueError(f"{label} report needs a market exchange")
    start = max(report["test_rows"][0]["start"] for report in (us, india))
    end = min(report["test_rows"][-1]["end"] for report in (us, india))
    if end <= start:
        raise ValueError("reports have no overlapping out-of-sample date window")
    results = {}
    for label, report in (("us", us), ("india", india)):
        selected_indices = [index for index, row in enumerate(report["rows"])
                            if row["split"] == "test" and row["start"] >= start
                            and row["end"] <= end]
        if not selected_indices:
            raise ValueError(f"{label} report has no complete interval in shared window")
        if selected_indices != list(range(selected_indices[0], selected_indices[-1] + 1)):
            raise ValueError(f"{label} selected return periods are not consecutive")
        selected = [report["rows"][index] for index in selected_indices]
        previous = report["rows"][selected_indices[0] - 1] if selected_indices[0] else None
        strategy = series_metrics([row["net"] for row in selected])
        benchmark = series_metrics([row["benchmark"] for row in selected])
        control = (series_metrics([row["control_net"] for row in selected])
                   if report["control"] is not None else None)
        momentum = (series_metrics([row["momentum_net"] for row in selected])
                    if report["momentum"] is not None else None)
        activity = {}
        for name, position_key, cost_key in (
            ("strategy", "position", "cost"),
            ("momentum", "momentum_position", "momentum_cost"),
            ("delayed_attention", "control_position", "control_cost"),
        ):
            if name == "momentum" and momentum is None:
                continue
            if name == "delayed_attention" and control is None:
                continue
            activity[name] = position_activity(
                [("test", row[position_key], row[cost_key]) for row in selected],
                initial_position=previous[position_key] if previous is not None else 0,
            )["test"]
        coverage = None
        if report["coverage"] is not None:
            counts = {status: sum(report["coverage"][row["execution"]]["status"] == status
                                  for row in selected) for status in STATUSES}
            coverage = {"selected_periods": len(selected), "statuses": counts,
                        "usable_share": counts["usable"] / len(selected)}
        results[label] = {
            "symbol": report["config"]["symbol"],
            "exchange": ("SYNTHETIC" if synthetic else report["provenance"]["market"]["exchange"]),
            "currency": ("N/A" if synthetic else report["provenance"]["market"]["currency"]),
            "first_session": selected[0]["start"].isoformat(),
            "last_period_end": selected[-1]["end"].isoformat(),
            "strategy": strategy,
            "benchmark": benchmark,
            "momentum": momentum,
            "delayed_attention": control,
            "activity": activity,
            "return_gap": strategy["total_return"] - benchmark["total_return"],
            "signal_control_gap": (strategy["total_return"] - control["total_return"]
                                   if control is not None else None),
            "signal_momentum_gap": (strategy["total_return"] - momentum["total_return"]
                                    if momentum is not None else None),
            "coverage": coverage,
            "source_summary_sha256": report["summary_sha256"],
            "source_periods_sha256": report["periods_sha256"],
            "source_coverage_sha256": report["coverage_sha256"],
            "source_market_trace_sha256": report["market_trace_sha256"],
            "source_observation_trace_sha256": report["observation_trace_sha256"],
        }
    comparison = {
        "window": {"start": start.isoformat(), "end": end.isoformat(),
                   "definition": "full test return intervals within shared local-date bounds"},
        "settings": {key: us["config"][key] for key in MATCHED_SETTINGS},
        "synthetic": synthetic,
        "markets": results,
        "coverage_definition": "source status on selected complete test return intervals; excludes earlier warm-up decisions",
        "control_definition": ("fixed earlier-decision attention score on the selected complete test return intervals, with continuous position-change costs"
                               if us["control"] is not None else None),
        "momentum_definition": ("past-only price momentum, starting in cash at the first source-report period and evaluated on the selected complete test return intervals"
                                if us["momentum"] is not None else None),
        "activity_definition": "long exposure, position changes, and recorded cost charges on selected complete test intervals; opening position comes from the preceding source-report period",
        "interpretation": "Local-currency returns on each exchange's own sessions; no FX conversion or matched-day claim",
    }
    return comparison


def _matches_comparison(actual: object, expected: object) -> bool:
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return (actual.keys() == expected.keys()
                and all(_matches_comparison(actual[key], value)
                        for key, value in expected.items()))
    if isinstance(expected, list):
        return (len(actual) == len(expected)
                and all(_matches_comparison(left, right)
                        for left, right in zip(actual, expected)))
    if isinstance(expected, float):
        return isfinite(actual) and isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-12)
    return actual == expected


def verify_comparison(directory: str | Path, us_directory: str | Path,
                      india_directory: str | Path) -> dict:
    """Recompute a saved comparison and check its bound dashboard without writes."""
    us, india = _load_report(us_directory), _load_report(india_directory)
    expected = _comparison_payload(us, india)
    directory = Path(directory)
    json_path = directory / "comparison.json"
    try:
        saved = json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{json_path}: invalid JSON: {exc}") from exc
    dashboard_bound = isinstance(saved, dict) and "dashboard_sha256" in saved
    body = ({key: value for key, value in saved.items() if key != "dashboard_sha256"}
            if isinstance(saved, dict) else saved)
    if not _matches_comparison(body, expected):
        raise ValueError(f"{json_path}: comparison or source report hashes disagree")
    if dashboard_bound:
        dashboard_path = directory / "index.html"
        try:
            actual_hash = sha256_file(dashboard_path)
        except FileNotFoundError as exc:
            raise ValueError(f"{dashboard_path}: dashboard is missing") from exc
        if (not isinstance(saved["dashboard_sha256"], str)
                or actual_hash != saved["dashboard_sha256"]):
            raise ValueError(f"{dashboard_path}: dashboard hash mismatch")
    return {"window": expected["window"],
            "symbols": (expected["markets"]["us"]["symbol"],
                        expected["markets"]["india"]["symbol"]),
            "synthetic": expected["synthetic"],
            "dashboard_verified": dashboard_bound}


def compare_reports(us_directory: str | Path, india_directory: str | Path,
                    output_directory: str | Path) -> tuple[Path, Path]:
    us, india = _load_report(us_directory), _load_report(india_directory)
    comparison = _comparison_payload(us, india)
    results = comparison["markets"]
    start, end = comparison["window"]["start"], comparison["window"]["end"]
    synthetic = comparison["synthetic"]
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    json_path, html_path = output_directory / "comparison.json", output_directory / "index.html"
    cards = []
    for label, caption in (("us", "United States"), ("india", "India")):
        item = results[label]
        if item["coverage"] is None:
            coverage_detail = '<div class="detail"><span>Source coverage</span><b>Not recorded</b></div>'
        else:
            counts = item["coverage"]["statuses"]
            coverage_detail = (
                '<div class="detail"><span>Usable source periods</span><b>'
                f"{counts['usable']} / {item['coverage']['selected_periods']} "
                f"({item['coverage']['usable_share']:.1%})</b></div>"
                '<div class="detail"><span>Warm-up / stale / absent</span><b>'
                f"{counts['insufficient_history']} / {counts['stale']} / "
                f"{counts['no_observation']}</b></div>"
            )
        if item["delayed_attention"] is None:
            control_detail = '<div class="detail"><span>Delayed attention</span><b>Not recorded</b></div>'
        else:
            control_detail = (
                '<div class="return"><span>Delayed attention</span><strong>'
                f"{_pct(item['delayed_attention']['total_return'])}</strong></div>"
                '<div class="detail"><span>Signal − delayed check</span><b>'
                f"{_pct(item['signal_control_gap'])}</b></div>"
            )
        if item["momentum"] is None:
            momentum_detail = '<div class="detail"><span>Price momentum</span><b>Not recorded</b></div>'
        else:
            momentum_detail = (
                '<div class="return"><span>Price momentum</span><strong>'
                f"{_pct(item['momentum']['total_return'])}</strong></div>"
                '<div class="detail"><span>Signal − momentum</span><b>'
                f"{_pct(item['signal_momentum_gap'])}</b></div>"
            )
        cards.append(f"""<article class="market {label}"><div class="eyebrow">{caption} / {escape(item['exchange'])}</div>
<h2>{escape(item['symbol'])}</h2><p class="currency">{escape(item['currency'])} · {item['strategy']['periods']} local sessions</p>
<div class="return"><span>Signal strategy</span><strong>{_pct(item['strategy']['total_return'])}</strong></div>
<div class="return"><span>Local benchmark</span><strong>{_pct(item['benchmark']['total_return'])}</strong></div>
{momentum_detail}
{control_detail}
<div class="gap"><span>Return gap</span><b>{_pct(item['return_gap'])}</b></div>
<div class="detail"><span>Strategy drawdown</span><b>{_pct(item['strategy']['max_drawdown'])}</b></div>
<div class="detail"><span>Strategy volatility</span><b>{_pct(item['strategy']['annualized_volatility'])}</b></div>
{coverage_detail}
<div class="detail"><span>Sessions covered</span><b>{item['first_session']} – {item['last_period_end']}</b></div></article>""")
    activity_rows = []
    for label, caption in (("us", "United States"), ("india", "India")):
        item = results[label]
        for name, display_name in (("strategy", "Signal strategy"),
                                   ("momentum", "Price momentum"),
                                   ("delayed_attention", "Delayed attention")):
            activity = item["activity"].get(name)
            if activity is None:
                continue
            activity_rows.append(
                f"<tr><td>{caption} / {escape(item['symbol'])}</td><td>{display_name}</td>"
                f"<td>{activity['long_periods']} / {activity['periods']}</td>"
                f"<td>{activity['exposure_share']:.1%}</td>"
                f"<td>{activity['entries']}</td><td>{activity['exits']}</td>"
                f"<td>{activity['position_changes']}</td>"
                f"<td>{activity['charged_cost_bps']:.2f}</td></tr>"
            )
    warning = ("SYNTHETIC COMPARISON · NOT MARKET EVIDENCE" if synthetic
               else "IMPORTED DATA · CHECK SOURCE COVERAGE AND MAPPING")
    control_note = (
        f"Delayed attention uses a score from {us['config']['control_lag_sessions']} earlier "
        "executable decisions in both markets. The figures above recompute its returns on "
        "the selected complete test intervals, including position-change costs from preceding "
        "sessions. Persistence can make an older score predictive; this is a temporal diagnostic, "
        "not a formal null test or significance claim."
        if us["control"] is not None else
        "Neither source report recorded a delayed-attention control."
    )
    momentum_note = (
        f"Price momentum compares each decision close with the close {us['config']['momentum_lookback']} "
        "exchange sessions earlier. It starts in cash at the first source-report period, then "
        "uses the same execution windows and position-change costs. The source-report ledger "
        "records both price inputs and the resulting score for audit."
        if us["momentum"] is not None else
        "Neither source report recorded a price-momentum ledger."
    )
    html_path.write_text(f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Signal Meridian · Market comparison</title><style>
:root {{ --paper:#f6f3ea;--ink:#172624;--muted:#63716b;--line:#bec9bf;--red:#d44b32;--green:#0d746a }}
* {{box-sizing:border-box}} body {{margin:0;background:var(--paper);color:var(--ink);font-family:Georgia,'Times New Roman',serif}}
main {{max-width:1200px;margin:auto;padding:32px 42px 80px}} header {{display:flex;justify-content:space-between;gap:24px;border-bottom:2px solid var(--ink);padding-bottom:16px}}
.brand,.eyebrow,.stamp,.currency,.return span,.gap span,.detail,footer {{font-family:ui-monospace,SFMono-Regular,monospace}}
.brand {{font-size:18px;font-weight:700;letter-spacing:-.07em}} .brand em {{font-style:normal;color:var(--red)}}
.stamp,.eyebrow {{font-size:11px;font-weight:700;letter-spacing:.09em;text-transform:uppercase;color:var(--muted)}} .stamp {{text-align:right}}
.intro {{padding:65px 0 45px;display:grid;grid-template-columns:1.4fr .6fr;gap:55px;align-items:end}}
h1 {{font-size:clamp(54px,8vw,102px);line-height:.89;letter-spacing:-.07em;font-weight:500;margin:20px 0 0}}
.intro p {{font-size:17px;line-height:1.5;color:#40504b;border-left:2px solid var(--red);padding-left:20px;margin:0}}
.markets {{display:grid;grid-template-columns:1fr 1fr;gap:1px;background:var(--ink);border:1px solid var(--ink)}}
.market {{background:var(--paper);padding:32px 33px 40px}} .market.india {{background:#e9eee7}} .market h2 {{font-size:70px;font-weight:500;letter-spacing:-.07em;margin:14px 0 0}}
.currency {{font-size:12px;color:var(--muted);margin:0 0 45px}} .return,.gap,.detail {{display:flex;justify-content:space-between;align-items:baseline;gap:18px;border-top:1px solid var(--line);padding:17px 0}}
.return span,.gap span {{font-size:12px;color:var(--muted)}} .return strong {{font-size:37px;font-weight:500;letter-spacing:-.06em}} .gap {{border-top:2px solid var(--ink);margin-top:12px}} .gap b {{font-size:29px;font-weight:500;color:var(--red)}}
.detail {{font-size:12px}} .detail span {{color:var(--muted)}} .detail b {{font-weight:500;text-align:right}}
.notes {{display:grid;grid-template-columns:1fr 1fr;gap:55px;padding:50px 0;border-bottom:2px solid var(--ink)}} .notes h2 {{font-size:30px;font-weight:500;margin:10px 0}}
.activity {{padding:48px 0 30px;border-bottom:2px solid var(--ink)}} .activity h2 {{font-size:34px;font-weight:500;margin:8px 0 20px}} .activity-table {{overflow-x:auto}} .activity table {{width:100%;border-collapse:collapse;font:12px ui-monospace,SFMono-Regular,monospace;min-width:760px}} .activity th,.activity td {{text-align:left;border-top:1px solid var(--line);padding:12px 10px}} .activity th {{color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.07em}} .activity p {{font-size:13px;line-height:1.5;color:#40504b;max-width:850px}}
.notes p {{font-size:16px;line-height:1.5;color:#40504b;margin:0}} .control-note {{font-size:14px;line-height:1.6;color:#40504b;border-bottom:1px solid var(--line);padding:20px 0;margin:0}} footer {{display:flex;justify-content:space-between;gap:20px;margin-top:20px;color:var(--muted);font-size:11px;text-transform:uppercase}}
@media(max-width:760px) {{main {{padding:22px}} .intro,.markets,.notes {{grid-template-columns:1fr;gap:25px}} .intro {{padding:48px 0}} .market {{padding:26px}} .market h2 {{font-size:55px}} footer {{flex-direction:column}}}}
</style></head><body><main><header><div class="brand">SIGNAL<em> / </em>MERIDIAN</div><div class="stamp">MARKET COMPARISON 001<br>{escape(warning)}</div></header>
<section class="intro"><div><div class="eyebrow">Out-of-sample / cross-market review</div><h1>One rule.<br>Two markets.</h1></div>
<p>Shared window: {start} to {end}. The signal definition and costs match; each market uses its own exchange sessions and local-currency benchmark.</p></section>
<section class="markets">{''.join(cards)}</section>
<section class="activity"><div class="eyebrow">Selected complete test intervals</div><h2>Position activity</h2><div class="activity-table"><table><thead><tr><th>Market</th><th>Rule</th><th>Long periods</th><th>Exposure</th><th>Entries</th><th>Exits</th><th>Changes</th><th>Charged cost (bp)</th></tr></thead><tbody>{''.join(activity_rows)}</tbody></table></div><p>Position changes use the immediately preceding source-report period, even when it lies outside the shared window. Charged costs sum the recorded basis-point deductions on selected intervals; they are not compounded return drag. Buy and hold is continuously long and uncharged.</p></section>
<p class="control-note">{momentum_note}</p>
<p class="control-note">{control_note}</p>
<section class="notes"><div><div class="eyebrow">01 / What is comparable</div><h2>A fixed research rule.</h2><p>Source, metric, signal policy, history, stale-data limit, threshold, cost, and test start match across the two reports. Each strategy period's source times, position, cost, and return are checked before results are recomputed on complete test intervals inside the shared date window.</p></div>
<div><div class="eyebrow">02 / What remains open</div><h2>Different market clocks.</h2><p>Session counts can differ. Returns remain in USD and INR, without FX conversion or same-day pairing. Shown source coverage uses the selected return intervals only; representativeness, company mapping, adjusted prices, and survivorship require separate review. Matching settings alone do not prove transferability.</p></div></section>
<footer><span>Signal Meridian · research comparison</span><span>Source hashes and full metrics: comparison.json</span></footer></main></body></html>""", encoding="utf-8")
    comparison["dashboard_sha256"] = sha256_file(html_path)
    json_path.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    return json_path, html_path
