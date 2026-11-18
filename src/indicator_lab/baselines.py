"""Simple point-in-time baselines on the same executable return windows."""

from datetime import date, datetime

from .backtest import run_backtest
from .models import BacktestRow, MarketBar, Signal


def price_momentum_signals(bars: list[MarketBar], *, symbol: str,
                           lookback: int = 5) -> list[Signal]:
    """At close i, compare that close with the close `lookback` sessions ago."""
    if lookback < 1:
        raise ValueError("momentum lookback must be at least one session")
    symbol = symbol.upper()
    selected = sorted((bar for bar in bars if bar.symbol == symbol),
                      key=lambda bar: bar.close_at)
    return [Signal(
        symbol=symbol, decision_at=selected[index].close_at,
        source="market", metric=f"price_momentum_{lookback}",
        observed_at=selected[index].close_at,
        available_at=selected[index].close_at,
        value=selected[index].close / selected[index - lookback].close - 1.0,
        score=selected[index].close / selected[index - lookback].close - 1.0,
    ) for index in range(lookback, len(selected))]


def aligned_momentum_returns(
    bars: list[MarketBar],
    target_rows: list[BacktestRow],
    *,
    symbol: str,
    lookback: int,
    cost_bps: float,
    session_dates: dict[datetime, date] | None = None,
) -> list[float]:
    """Match momentum net returns to target rows; cash before enough history."""
    momentum_rows = run_backtest(
        bars, price_momentum_signals(bars, symbol=symbol, lookback=lookback),
        symbol=symbol, test_start=date.max, threshold=0.0,
        cost_bps=cost_bps, session_dates=session_dates,
    )
    by_window = {(row.executed_at, row.period_end): row.net_return
                 for row in momentum_rows}
    return [by_window.get((row.executed_at, row.period_end), 0.0)
            for row in target_rows]
