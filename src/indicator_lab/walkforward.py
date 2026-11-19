"""Expanding-window threshold selection with strictly past-only training."""

import csv
import json
from dataclasses import replace
from datetime import date, datetime
from math import isfinite
from pathlib import Path

from .backtest import run_backtest
from .metrics import series_metrics
from .models import BacktestRow, MarketBar, Signal
from .provenance import sha256_file
from .signals import SIGNAL_POLICY
from .walkforward_dashboard import write_walk_forward_dashboard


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
                   "selection": "maximize compounded train return among prespecified thresholds; ties choose lower threshold",
                   "timing": "training return windows end no later than threshold selection close; next-close execution"},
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
        writer = csv.DictWriter(handle, fieldnames=list(result["periods"][0]))
        writer.writeheader()
        writer.writerows(result["periods"])
    payload = {key: value for key, value in result.items() if key != "periods"}
    payload["provenance"] = provenance
    payload["synthetic"] = synthetic
    payload["experiment_spec"] = experiment_spec
    payload["periods_sha256"] = sha256_file(csv_path)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    write_walk_forward_dashboard(result, payload, html_path)
    return json_path, csv_path, html_path
