"""Prespecified parameter and trading-cost stress analysis."""

import csv
import json
from datetime import date, datetime
from math import isfinite
from pathlib import Path

from .backtest import run_backtest
from .metrics import series_metrics
from .models import MarketBar, Observation
from .provenance import sha256_file
from .signals import SIGNAL_POLICY, build_spike_signals
from .sensitivity_dashboard import write_sensitivity_dashboard


def validated_grid(histories: list[int], thresholds: list[float],
                   costs_bps: list[float]) -> tuple[list[int], list[float], list[float]]:
    """Normalize the prespecified grid without evaluating outcomes."""
    if not histories or len(set(histories)) != len(histories) or any(
        isinstance(value, bool) or not isinstance(value, int) or value < 2 for value in histories
    ):
        raise ValueError("histories must be unique integers of at least two")
    if not thresholds or len(set(thresholds)) != len(thresholds) or any(
        not isfinite(value) for value in thresholds
    ):
        raise ValueError("thresholds must be unique finite numbers")
    if not costs_bps or len(set(costs_bps)) != len(costs_bps) or any(
        not isfinite(value) or value < 0 for value in costs_bps
    ):
        raise ValueError("costs_bps must be unique finite nonnegative numbers")
    if len(histories) * len(thresholds) * len(costs_bps) > 200:
        raise ValueError("sensitivity grid exceeds 200 scenarios")
    return sorted(histories), sorted(thresholds), sorted(costs_bps)


def _breadth_diagnostic(grid: list[dict], *, histories: list[int],
                        thresholds: list[float], costs_bps: list[float]) -> dict:
    """Describe the entire test grid without selecting or testing a winner."""
    rules = [(history, threshold) for history in histories for threshold in thresholds]
    by_key = {(row["history"], row["threshold"], row["cost_bps"]): row["test_return_gap"]
              for row in grid}
    by_cost = []
    for cost in costs_bps:
        gaps = [by_key[history, threshold, cost] for history, threshold in rules]
        above = sum(gap > 0 for gap in gaps)
        equal = sum(gap == 0 for gap in gaps)
        by_cost.append({"cost_bps": cost, "above_benchmark": above,
                        "equal_to_benchmark": equal,
                        "below_benchmark": len(rules) - above - equal})
    return {
        "unique_rules": len(rules),
        "scenario_count": len(grid),
        "by_cost": by_cost,
        "above_benchmark_at_all_costs": sum(
            all(by_key[history, threshold, cost] > 0 for cost in costs_bps)
            for history, threshold in rules
        ),
        "below_benchmark_at_all_costs": sum(
            all(by_key[history, threshold, cost] < 0 for cost in costs_bps)
            for history, threshold in rules
        ),
        "interpretation": ("Descriptive sign counts over correlated rules sharing one test window; "
                           "not independent trials, a multiple-testing correction, or evidence of predictive power"),
    }


def run_sensitivity(
    bars: list[MarketBar],
    observations: list[Observation],
    *,
    symbol: str,
    source: str,
    metric: str,
    test_start: date,
    histories: list[int],
    thresholds: list[float],
    costs_bps: list[float],
    max_age_days: int = 7,
    session_dates: dict[datetime, date] | None = None,
) -> dict:
    """Report every grid cell on identical return windows; select no winner."""
    histories, thresholds, costs_bps = validated_grid(histories, thresholds, costs_bps)
    scenarios = []
    for history in histories:
        signals = build_spike_signals(
            bars, observations, symbol=symbol, source=source, metric=metric,
            history=history, max_age_days=max_age_days,
        )
        for threshold in thresholds:
            for cost in costs_bps:
                rows = run_backtest(
                    bars, signals, symbol=symbol, test_start=test_start,
                    threshold=threshold, cost_bps=cost, session_dates=session_dates,
                )
                scenarios.append((history, threshold, cost, rows))
    common_start = max(rows[0].executed_at for _, _, _, rows in scenarios)
    common_end = min(rows[-1].period_end for _, _, _, rows in scenarios)
    if common_start >= common_end:
        raise ValueError("grid scenarios have no common executable return window")
    grid = []
    reference_windows = None
    for history, threshold, cost, rows in scenarios:
        selected = [row for row in rows
                    if row.executed_at >= common_start and row.period_end <= common_end]
        windows = [(row.executed_at, row.period_end) for row in selected]
        if not windows or (reference_windows is not None and windows != reference_windows):
            raise ValueError("grid scenarios do not share identical return windows")
        reference_windows = windows
        train = [row for row in selected if row.split == "train"]
        test = [row for row in selected if row.split == "test"]
        if not train or not test:
            raise ValueError("common window must contain train and test periods")
        train_metrics = series_metrics([row.net_return for row in train])
        test_metrics = series_metrics([row.net_return for row in test])
        benchmark = series_metrics([row.benchmark_return for row in test])
        previous_position = train[-1].position
        turnover = 0
        for row in test:
            turnover += abs(row.position - previous_position)
            previous_position = row.position
        grid.append({
            "history": history, "threshold": threshold, "cost_bps": cost,
            "train_periods": len(train), "test_periods": len(test),
            "train_total_return": train_metrics["total_return"],
            "test_total_return": test_metrics["total_return"],
            "test_max_drawdown": test_metrics["max_drawdown"],
            "test_benchmark_return": benchmark["total_return"],
            "test_return_gap": test_metrics["total_return"] - benchmark["total_return"],
            "test_exposure": sum(row.position for row in test) / len(test),
            "test_turnover": turnover,
            "test_total_cost": sum(row.trading_cost for row in test),
        })
    return {
        "config": {"symbol": symbol.upper(), "source": source.lower(),
                   "signal_policy": SIGNAL_POLICY,
                   "metric": metric.lower(), "test_start": test_start.isoformat(),
                   "histories": histories, "thresholds": thresholds,
                   "costs_bps": costs_bps, "max_age_days": max_age_days,
                   "purpose": "descriptive stress analysis; no best scenario selected"},
        "common_window": {"first_execution": common_start.isoformat(),
                          "last_period_end": common_end.isoformat(),
                          "train_periods": grid[0]["train_periods"],
                          "test_periods": grid[0]["test_periods"]},
        "breadth": _breadth_diagnostic(grid, histories=histories,
                                        thresholds=thresholds, costs_bps=costs_bps),
        "grid": grid,
    }


def write_sensitivity(result: dict, directory: str | Path, *,
                      provenance: dict | None = None,
                      synthetic: bool = False,
                      experiment_spec: dict | None = None) -> tuple[Path, Path, Path]:
    if not synthetic and provenance is None:
        raise ValueError("imported-data sensitivity report requires provenance")
    if synthetic and experiment_spec is not None:
        raise ValueError("synthetic sensitivity cannot attach an imported-data experiment spec")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    csv_path = directory / "sensitivity-grid.csv"
    json_path = directory / "sensitivity.json"
    html_path = directory / "index.html"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(result["grid"][0]))
        writer.writeheader()
        writer.writerows(result["grid"])
    payload = {key: value for key, value in result.items() if key != "grid"}
    payload["grid_count"] = len(result["grid"])
    payload["grid_sha256"] = sha256_file(csv_path)
    payload["provenance"] = provenance
    payload["synthetic"] = synthetic
    payload["experiment_spec"] = experiment_spec
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    write_sensitivity_dashboard(result, payload, html_path)
    return json_path, csv_path, html_path
