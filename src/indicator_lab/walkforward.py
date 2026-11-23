"""Expanding-window threshold selection with strictly past-only training."""

import csv
import json
from dataclasses import replace
from datetime import date, datetime
from math import isclose, isfinite
from pathlib import Path

from .backtest import run_backtest
from .calendar import load_calendar, validate_market_calendar
from .io import load_market, load_observations, parse_timestamp
from .metrics import series_metrics
from .models import BacktestRow, MarketBar, Signal
from .provenance import load_manifest, sha256_file
from .signals import SIGNAL_POLICY, build_spike_signals
from .walkforward_dashboard import write_walk_forward_dashboard

WALK_FORWARD_FIELDS = (
    "fold", "chosen_threshold", "decision_at", "executed_at", "session_date",
    "period_end", "period_end_session_date", "score", "position",
    "gross_return", "trading_cost", "net_return", "benchmark_return",
)
SELECTION_RULE = ("maximize compounded train return among prespecified "
                  "thresholds; ties choose lower threshold")
TIMING_RULE = ("training return windows end no later than threshold selection "
               "close; next-close execution")


def validated_thresholds(thresholds: list[float]) -> list[float]:
    """Return a canonical candidate grid shared by specs and evaluation."""
    if not thresholds or any(not isfinite(item) for item in thresholds):
        raise ValueError("thresholds must be a nonempty list of finite numbers")
    if len(set(thresholds)) != len(thresholds):
        raise ValueError("thresholds must be unique")
    return sorted(thresholds)


def run_walk_forward(
    bars: list[MarketBar],
    signals: list[Signal],
    *,
    symbol: str,
    source: str,
    metric: str,
    history: int,
    max_age_days: int,
    thresholds: list[float],
    initial_train_periods: int,
    test_periods_per_fold: int,
    cost_bps: float,
    session_dates: dict[datetime, date] | None = None,
) -> dict:
    """Select a threshold using completed returns, then trade later periods.

    At a fold's first decision close, only training periods whose return window
    has already ended are eligible. A row whose return ends after that close is
    excluded from training. Candidate thresholds must be fixed in advance.
    """
    if initial_train_periods < 2 or test_periods_per_fold < 1:
        raise ValueError("initial_train_periods must be >=2 and test_periods_per_fold >=1")
    if cost_bps < 0 or not isfinite(cost_bps):
        raise ValueError("cost_bps must be finite and nonnegative")
    symbol, source, metric = symbol.upper(), source.lower(), metric.lower()
    if any((signal.source, signal.metric) != (source, metric)
           for signal in signals if signal.symbol == symbol):
        raise ValueError("walk-forward signals contain a different source or metric")
    candidates = validated_thresholds(thresholds)
    by_threshold = {
        threshold: run_backtest(
            bars, signals, symbol=symbol, test_start=date.max,
            threshold=threshold, cost_bps=cost_bps, session_dates=session_dates,
        )
        for threshold in candidates
    }
    reference = by_threshold[candidates[0]]
    first = next((index for index, row in enumerate(reference)
                  if sum(previous.period_end <= row.decision_at for previous in reference[:index])
                  >= initial_train_periods), None)
    if first is None or first + test_periods_per_fold > len(reference):
        raise ValueError("not enough executable periods for one complete walk-forward fold")
    folds: list[dict] = []
    periods: list[dict] = []
    previous_position = 0
    for start in range(first, len(reference) - test_periods_per_fold + 1,
                       test_periods_per_fold):
        decision_at = reference[start].decision_at
        train_indices = [index for index, row in enumerate(reference[:start])
                         if row.period_end <= decision_at]
        scores = {
            threshold: series_metrics([by_threshold[threshold][index].net_return
                                       for index in train_indices])["total_return"]
            for threshold in candidates
        }
        # A tie is resolved by the lower prespecified threshold, deterministically.
        chosen = max(candidates, key=lambda threshold: (scores[threshold], -threshold))
        selected: list[BacktestRow] = []
        fold_number = len(folds) + 1
        for offset, candidate in enumerate(by_threshold[chosen][start:start + test_periods_per_fold]):
            if offset == 0:
                cost = abs(candidate.position - previous_position) * cost_bps / 10_000.0
                candidate = replace(candidate, trading_cost=cost,
                                    net_return=candidate.gross_return - cost)
            selected.append(candidate)
            previous_position = candidate.position
            periods.append({
                "fold": fold_number, "chosen_threshold": chosen,
                "decision_at": candidate.decision_at.isoformat(),
                "executed_at": candidate.executed_at.isoformat(),
                "session_date": candidate.session_date.isoformat(),
                "period_end": candidate.period_end.isoformat(),
                "period_end_session_date": candidate.period_end_session_date.isoformat(),
                "score": candidate.score, "position": candidate.position,
                "gross_return": candidate.gross_return,
                "trading_cost": candidate.trading_cost,
                "net_return": candidate.net_return,
                "benchmark_return": candidate.benchmark_return,
            })
        folds.append({
            "fold": fold_number,
            "threshold_chosen_at": decision_at.isoformat(),
            "train_completed_periods": len(train_indices),
            "latest_training_period_end": reference[train_indices[-1]].period_end.isoformat(),
            "chosen_threshold": chosen,
            "train_total_return": scores[chosen],
            "test_first_session": selected[0].session_date.isoformat(),
            "test_last_period_end": selected[-1].period_end_session_date.isoformat(),
            "test_strategy": series_metrics([row.net_return for row in selected]),
            "test_benchmark": series_metrics([row.benchmark_return for row in selected]),
        })
    return {
        "config": {"symbol": symbol.upper(), "source": source.lower(),
                   "signal_policy": SIGNAL_POLICY,
                   "metric": metric.lower(), "history": history,
                   "max_age_days": max_age_days, "thresholds": candidates,
                   "initial_train_periods": initial_train_periods,
                   "test_periods_per_fold": test_periods_per_fold,
                   "cost_bps": cost_bps,
                   "selection": SELECTION_RULE,
                   "timing": TIMING_RULE},
        "folds": folds,
        "periods": periods,
        "test_strategy": series_metrics([row["net_return"] for row in periods]),
        "test_benchmark": series_metrics([row["benchmark_return"] for row in periods]),
        "unused_tail_periods": len(reference) - (first + len(folds) * test_periods_per_fold),
    }


def write_walk_forward(result: dict, directory: str | Path, *,
                       provenance: dict | None = None,
                       synthetic: bool = False,
                       experiment_spec: dict | None = None) -> tuple[Path, Path, Path]:
    if not synthetic and provenance is None:
        raise ValueError("imported-data walk-forward report requires provenance")
    if synthetic and experiment_spec is not None:
        raise ValueError("synthetic walk-forward report cannot attach an imported-data spec")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    csv_path = directory / "walk-forward-periods.csv"
    json_path = directory / "walk-forward.json"
    html_path = directory / "index.html"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=WALK_FORWARD_FIELDS)
        writer.writeheader()
        writer.writerows(result["periods"])
    payload = {key: value for key, value in result.items() if key != "periods"}
    payload["provenance"] = provenance
    payload["synthetic"] = synthetic
    payload["experiment_spec"] = experiment_spec
    payload["periods_sha256"] = sha256_file(csv_path)
    write_walk_forward_dashboard(result, payload, html_path)
    payload["dashboard_sha256"] = sha256_file(html_path)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return json_path, csv_path, html_path


def verify_walk_forward(
    directory: str | Path, *,
    market_path: str | Path | None = None,
    observations_path: str | Path | None = None,
    calendar_path: str | Path | None = None,
    manifest_path: str | Path | None = None,
) -> dict:
    """Audit saved folds; optionally replay exact hash-bound imported inputs."""
    directory = Path(directory)
    json_path = directory / "walk-forward.json"
    try:
        payload = json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{json_path}: invalid JSON: {exc}") from exc
    config = payload.get("config") if isinstance(payload, dict) else None
    folds = payload.get("folds") if isinstance(payload, dict) else None
    if (not isinstance(config, dict) or not isinstance(folds, list) or not folds
            or any(not isinstance(fold, dict) for fold in folds)
            or config.get("signal_policy") != SIGNAL_POLICY
            or config.get("selection") != SELECTION_RULE
            or config.get("timing") != TIMING_RULE
            or any(not isinstance(config.get(key), str) or not config[key]
                   for key in ("symbol", "source", "metric"))
            or any(type(config.get(key)) is not int or config[key] < minimum
                   for key, minimum in (("history", 2), ("max_age_days", 0),
                                        ("initial_train_periods", 2),
                                        ("test_periods_per_fold", 1)))
            or type(config.get("cost_bps")) not in (int, float)
            or not isfinite(config["cost_bps"]) or config["cost_bps"] < 0
            or type(payload.get("synthetic")) is not bool
            or (not payload["synthetic"] and not isinstance(payload.get("provenance"), dict))):
        raise ValueError(f"{json_path}: invalid walk-forward metadata")
    candidates = config.get("thresholds")
    if (not isinstance(candidates, list)
            or any(type(item) not in (int, float) for item in candidates)):
        raise ValueError(f"{json_path}: invalid threshold candidates")
    try:
        ordered = validated_thresholds(candidates)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{json_path}: invalid threshold candidates: {exc}") from exc
    if candidates != ordered:
        raise ValueError(f"{json_path}: threshold candidates are not sorted")
    csv_path = directory / "walk-forward-periods.csv"
    if (not isinstance(payload.get("periods_sha256"), str)
            or sha256_file(csv_path) != payload["periods_sha256"]):
        raise ValueError(f"{csv_path}: walk-forward period hash mismatch")
    periods = []
    csv_rows = []
    with csv_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != list(WALK_FORWARD_FIELDS):
            raise ValueError(f"{csv_path}: invalid period columns")
        for line, raw in enumerate(reader, start=2):
            try:
                if None in raw or any(raw.get(field) in (None, "")
                                      for field in WALK_FORWARD_FIELDS):
                    raise ValueError("malformed period row")
                row = {key: int(raw[key]) for key in ("fold", "position")}
                row.update({key: float(raw[key]) for key in
                            ("chosen_threshold", "score", "gross_return",
                             "trading_cost", "net_return", "benchmark_return")})
                row.update({key: parse_timestamp(raw[key]) for key in
                            ("decision_at", "executed_at", "period_end")})
                row.update({key: date.fromisoformat(raw[key]) for key in
                            ("session_date", "period_end_session_date")})
                if any(not isfinite(row[key]) for key in
                       ("chosen_threshold", "score", "gross_return",
                        "trading_cost", "net_return", "benchmark_return")):
                    raise ValueError("nonfinite period value")
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{csv_path}:{line}: {exc}") from exc
            periods.append(row)
            csv_rows.append(raw)
    fold_size = config["test_periods_per_fold"]
    if len(periods) != len(folds) * fold_size:
        raise ValueError(f"{csv_path}: period count disagrees with complete folds")
    previous = None
    previous_position = 0
    for row in periods:
        if (row["position"] not in (0, 1)
                or not row["decision_at"] < row["executed_at"] < row["period_end"]
                or row["session_date"] >= row["period_end_session_date"]
                or (previous is not None and (
                    row["decision_at"] != previous["executed_at"]
                    or row["executed_at"] != previous["period_end"]
                    or row["session_date"] != previous["period_end_session_date"]))
                or not isclose(row["gross_return"],
                               row["position"] * row["benchmark_return"],
                               rel_tol=1e-10, abs_tol=1e-12)
                or not isclose(row["trading_cost"],
                               abs(row["position"] - previous_position)
                               * config["cost_bps"] / 10_000,
                               rel_tol=1e-10, abs_tol=1e-12)
                or not isclose(row["net_return"],
                               row["gross_return"] - row["trading_cost"],
                               rel_tol=1e-10, abs_tol=1e-12)):
            raise ValueError(f"{csv_path}: period timing, position cost, or return disagrees")
        if row["score"] != 0 and row["position"] != int(
                row["score"] >= row["chosen_threshold"]):
            raise ValueError(f"{csv_path}: nonzero signal score disagrees with position")
        previous, previous_position = row, row["position"]
    previous_train_count = 0
    for number, fold in enumerate(folds, start=1):
        selected = periods[(number - 1) * fold_size:number * fold_size]
        try:
            chosen_at = parse_timestamp(fold["threshold_chosen_at"])
            training_end = parse_timestamp(fold["latest_training_period_end"])
            train_count = fold["train_completed_periods"]
            chosen = fold["chosen_threshold"]
            train_return = fold["train_total_return"]
            first_session = date.fromisoformat(fold["test_first_session"])
            last_session = date.fromisoformat(fold["test_last_period_end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{json_path}: invalid fold {number}: {exc}") from exc
        prior_eligible = [row["period_end"] for row in periods[:(number - 1) * fold_size]
                          if row["period_end"] <= chosen_at]
        if (type(fold.get("fold")) is not int or fold["fold"] != number
                or type(train_count) is not int
                or train_count < config["initial_train_periods"]
                or train_count < previous_train_count
                or type(chosen) not in (int, float) or chosen not in candidates
                or type(train_return) not in (int, float) or not isfinite(train_return)
                or training_end > chosen_at
                or (prior_eligible and training_end != max(prior_eligible))
                or chosen_at != selected[0]["decision_at"]
                or first_session != selected[0]["session_date"]
                or last_session != selected[-1]["period_end_session_date"]
                or any(row["fold"] != number or row["chosen_threshold"] != chosen
                       for row in selected)
                or fold.get("test_strategy") != series_metrics([
                    row["net_return"] for row in selected])
                or fold.get("test_benchmark") != series_metrics([
                    row["benchmark_return"] for row in selected])):
            raise ValueError(f"{json_path}: fold {number} timing or metrics disagree")
        previous_train_count = train_count
    if (payload.get("test_strategy") != series_metrics([
            row["net_return"] for row in periods])
            or payload.get("test_benchmark") != series_metrics([
                row["benchmark_return"] for row in periods])
            or type(payload.get("unused_tail_periods")) is not int
            or not 0 <= payload["unused_tail_periods"] < fold_size):
        raise ValueError(f"{json_path}: overall test metrics or unused tail disagree")
    dashboard_bound = "dashboard_sha256" in payload
    if dashboard_bound:
        dashboard_path = directory / "index.html"
        try:
            actual_hash = sha256_file(dashboard_path)
        except FileNotFoundError as exc:
            raise ValueError(f"{dashboard_path}: dashboard is missing") from exc
        if (not isinstance(payload["dashboard_sha256"], str)
                or actual_hash != payload["dashboard_sha256"]):
            raise ValueError(f"{dashboard_path}: dashboard hash mismatch")
    source_paths = (market_path, observations_path, calendar_path, manifest_path)
    if any(path is not None for path in source_paths) and not all(
            path is not None for path in source_paths):
        raise ValueError("source replay requires market, observations, calendar, and manifest")
    source_replayed = all(path is not None for path in source_paths)
    if source_replayed:
        if payload["synthetic"]:
            raise ValueError("source replay with a manifest requires an imported-data report")
        manifest = load_manifest(
            manifest_path, market_path=market_path,
            observations_path=observations_path, calendar_path=calendar_path,
        )
        if manifest != payload["provenance"]:
            raise ValueError(f"{json_path}: source manifest differs from report provenance")
        bars = load_market(market_path)
        observations = load_observations(observations_path)
        sessions = load_calendar(
            calendar_path, exchange=manifest["calendar"]["exchange"],
            timezone=manifest["calendar"]["timezone"],
        )
        session_dates = validate_market_calendar(
            bars, sessions, symbol=config["symbol"])
        signals = build_spike_signals(
            bars, observations, symbol=config["symbol"], source=config["source"],
            metric=config["metric"], history=config["history"],
            max_age_days=config["max_age_days"],
        )
        replay = run_walk_forward(
            bars, signals, symbol=config["symbol"], source=config["source"],
            metric=config["metric"], history=config["history"],
            max_age_days=config["max_age_days"], thresholds=candidates,
            initial_train_periods=config["initial_train_periods"],
            test_periods_per_fold=fold_size, cost_bps=config["cost_bps"],
            session_dates=session_dates,
        )
        expected_rows = [{field: str(row[field]) for field in WALK_FORWARD_FIELDS}
                         for row in replay["periods"]]
        expected_summary = {key: value for key, value in replay.items()
                            if key != "periods"}
        if (csv_rows != expected_rows
                or any(payload.get(key) != value
                       for key, value in expected_summary.items())):
            raise ValueError(f"{directory}: saved folds disagree with source replay")
    return {"symbol": config["symbol"], "folds": len(folds),
            "periods": len(periods), "synthetic": payload["synthetic"],
            "dashboard_verified": dashboard_bound,
            "source_replayed": source_replayed}
