"""Simple point-in-time baselines on the same executable return windows."""

from datetime import date, datetime
from math import isclose, isfinite

from .models import BacktestRow, MarketBar, Signal

MOMENTUM_POLICY = "aligned_cash_start_v1"
MOMENTUM_FIELDS = ("reference_close_at", "reference_close", "decision_close",
                   "available_at", "score", "position", "trading_cost", "net_return")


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


def aligned_momentum_ledger(
    bars: list[MarketBar],
    target_rows: list[BacktestRow],
    *,
    symbol: str,
    lookback: int,
    cost_bps: float,
    session_dates: dict[datetime, date] | None = None,
) -> list[dict]:
    """Trade past-only momentum on target windows, starting in cash."""
    if lookback < 1 or not isfinite(cost_bps) or cost_bps < 0:
        raise ValueError("momentum lookback must be positive and cost finite, nonnegative")
    if not target_rows:
        raise ValueError("momentum requires target return periods")
    symbol = symbol.upper()
    selected = sorted((bar for bar in bars if bar.symbol == symbol), key=lambda bar: bar.close_at)
    if len({bar.close_at for bar in selected}) != len(selected):
        raise ValueError("duplicate market bar close times")
    index_by_decision = {bar.close_at: index for index, bar in enumerate(selected)}
    signals = {signal.decision_at: signal for signal in
               price_momentum_signals(bars, symbol=symbol, lookback=lookback)}
    ledger: list[dict] = []
    previous_position = 0
    for row_index, row in enumerate(target_rows):
        if row.symbol != symbol or row.decision_at not in index_by_decision:
            raise ValueError("momentum target does not match selected market bars")
        if row_index and row.decision_at != target_rows[row_index - 1].executed_at:
            raise ValueError("momentum target periods must be consecutive")
        index = index_by_decision[row.decision_at]
        if (index + 2 >= len(selected) or row.executed_at != selected[index + 1].close_at
                or row.period_end != selected[index + 2].close_at):
            raise ValueError("momentum target return window does not match market bars")
        expected_return = selected[index + 2].close / selected[index + 1].close - 1.0
        if not isclose(row.benchmark_return, expected_return, rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError("momentum target benchmark does not match market bars")
        if session_dates is not None and session_dates.get(row.executed_at) != row.session_date:
            raise ValueError("momentum target session date does not match calendar")
        signal = signals.get(row.decision_at)
        reference = selected[index - lookback] if signal is not None else None
        position = int(signal is not None and signal.score >= 0)
        cost = abs(position - previous_position) * cost_bps / 10_000.0
        ledger.append({
            "decision_at": row.decision_at.isoformat(),
            "executed_at": row.executed_at.isoformat(),
            "period_end": row.period_end.isoformat(),
            "split": row.split,
            "reference_close_at": reference.close_at.isoformat() if reference else "",
            "reference_close": reference.close if reference else "",
            "decision_close": selected[index].close if signal else "",
            "available_at": signal.available_at.isoformat() if signal else "",
            "score": signal.score if signal else "",
            "position": position,
            "trading_cost": cost,
            "net_return": position * row.benchmark_return - cost,
        })
        previous_position = position
    return ledger


def aligned_momentum_returns(
    bars: list[MarketBar], target_rows: list[BacktestRow], *, symbol: str,
    lookback: int, cost_bps: float,
    session_dates: dict[datetime, date] | None = None,
) -> list[float]:
    """Net-return convenience view of the aligned momentum ledger."""
    return [item["net_return"] for item in aligned_momentum_ledger(
        bars, target_rows, symbol=symbol, lookback=lookback, cost_bps=cost_bps,
        session_dates=session_dates)]
