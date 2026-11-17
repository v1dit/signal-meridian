"""Performance summaries on explicitly selected backtest periods."""

from math import sqrt
from statistics import mean, pstdev

from .models import BacktestRow


def _series_metrics(returns: list[float]) -> dict[str, float | int | None]:
    if not returns:
        return {"periods": 0, "total_return": None, "annualized_return": None,
                "annualized_volatility": None, "sharpe": None, "max_drawdown": None}
    equity = 1.0
    peak = 1.0
    max_drawdown = 0.0
    for value in returns:
        equity *= 1.0 + value
        peak = max(peak, equity)
        max_drawdown = min(max_drawdown, equity / peak - 1.0)
    volatility = pstdev(returns) * sqrt(252) if len(returns) > 1 else 0.0
    annualized = equity ** (252 / len(returns)) - 1 if equity > 0 else -1.0
    return {
        "periods": len(returns),
        "total_return": equity - 1.0,
        "annualized_return": annualized,
        "annualized_volatility": volatility,
        "sharpe": mean(returns) / pstdev(returns) * sqrt(252) if volatility else None,
        "max_drawdown": max_drawdown,
    }


def summarize(rows: list[BacktestRow]) -> dict[str, dict[str, dict[str, float | int | None]]]:
    return {
        split: {
            "strategy": _series_metrics([row.net_return for row in selected]),
            "benchmark": _series_metrics([row.benchmark_return for row in selected]),
        }
        for split, selected in (
            ("all", rows),
            ("train", [row for row in rows if row.split == "train"]),
            ("test", [row for row in rows if row.split == "test"]),
        )
    }


def equity_curve(rows: list[BacktestRow], field: str) -> list[float]:
    equity = 1.0
    points = [equity]
    for row in rows:
        equity *= 1.0 + getattr(row, field)
        points.append(equity)
    return points

