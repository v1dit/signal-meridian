"""Performance summaries on explicitly selected backtest periods."""

from math import isfinite, sqrt
from statistics import mean, pstdev

from .models import BacktestRow


def series_metrics(returns: list[float]) -> dict[str, float | int | None]:
    if not returns:
        return {"periods": 0, "total_return": None, "annualized_return": None,
                "annualized_volatility": None, "sharpe": None, "max_drawdown": None}
    if any(not isfinite(value) or value < -1.0 for value in returns):
        raise ValueError("returns must be finite and cannot fall below -100%")
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1.0 + value
        if not isfinite(equity):
            raise ValueError("compounded equity must remain finite")
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1.0)
    deviation = pstdev(returns) if len(returns) > 1 else 0.0
    volatility = deviation * sqrt(252)
    if not isfinite(volatility):
        raise ValueError("annualized volatility must remain finite")
    try:
        annualized = equity ** (252 / len(returns)) - 1 if equity > 0 else -1.0
    except OverflowError as exc:
        raise ValueError("annualized return must remain finite") from exc
    if not isfinite(annualized):
        raise ValueError("annualized return must remain finite")
    sharpe = mean(returns) / deviation * sqrt(252) if deviation else None
    if sharpe is not None and not isfinite(sharpe):
        raise ValueError("Sharpe ratio must remain finite")
    return {
        "periods": len(returns),
        "total_return": equity - 1.0,
        "annualized_return": annualized,
        "annualized_volatility": volatility,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
    }


def summarize(rows: list[BacktestRow]) -> dict[str, dict[str, dict[str, float | int | None]]]:
    return {
        split: {
            "strategy": series_metrics([row.net_return for row in selected]),
            "benchmark": series_metrics([row.benchmark_return for row in selected]),
        }
        for split, selected in (
            ("all", rows),
            ("train", [row for row in rows if row.split == "train"]),
            ("test", [row for row in rows if row.split == "test"]),
        )
    }


def position_activity(periods: list[tuple[str, int, float]], *,
                      initial_position: int = 0) -> dict[str, dict]:
    """Summarize exposure and costs, carrying the supplied opening position."""
    if type(initial_position) is not int or initial_position not in (0, 1):
        raise ValueError("activity opening position must be binary")
    result = {
        split: {"periods": 0, "long_periods": 0, "entries": 0, "exits": 0,
                "position_changes": 0, "charged_cost_bps": 0.0}
        for split in ("all", "train", "test")
    }
    previous_position = initial_position
    for split, position, cost in periods:
        if split not in ("train", "test") or type(position) is not int or position not in (0, 1):
            raise ValueError("activity requires train/test splits and binary positions")
        if not isfinite(cost) or cost < 0:
            raise ValueError("activity costs must be finite and nonnegative")
        entry = int(previous_position == 0 and position == 1)
        exit_ = int(previous_position == 1 and position == 0)
        for key in ("all", split):
            item = result[key]
            item["periods"] += 1
            item["long_periods"] += position
            item["entries"] += entry
            item["exits"] += exit_
            item["position_changes"] += entry + exit_
            item["charged_cost_bps"] += cost * 10_000.0
        previous_position = position
    for item in result.values():
        item["exposure_share"] = (item["long_periods"] / item["periods"]
                                  if item["periods"] else None)
    return result


def equity_curve(rows: list[BacktestRow], field: str) -> list[float]:
    equity = 1.0
    points = [equity]
    for row in rows:
        equity *= 1.0 + getattr(row, field)
        points.append(equity)
    return points

