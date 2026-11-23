"""Conservative daily close-to-close backtesting with an execution lag."""

from datetime import date, datetime
from math import isfinite

from .models import BacktestRow, MarketBar, Signal


def run_backtest(
    bars: list[MarketBar],
    signals: list[Signal],
    *,
    symbol: str,
    test_start: date,
    threshold: float = 1.0,
    cost_bps: float = 10.0,
    session_dates: dict[datetime, date] | None = None,
) -> list[BacktestRow]:
    """Use a signal at close i to trade at close i+1 and earn i+1→i+2.

    The market benchmark uses the same i+1→i+2 intervals. A missing or stale
    signal moves the strategy to cash at the next executable close.
    """
    if not isfinite(threshold) or not isfinite(cost_bps) or cost_bps < 0:
        raise ValueError("threshold must be finite and cost_bps finite, nonnegative")
    symbol = symbol.upper()
    selected = sorted((bar for bar in bars if bar.symbol == symbol), key=lambda bar: bar.close_at)
    if len(selected) < 3:
        raise ValueError("at least three market bars are required")
    if len({bar.close_at for bar in selected}) != len(selected):
        raise ValueError("duplicate market bar close times")
    if session_dates is not None and any(bar.close_at not in session_dates for bar in selected):
        raise ValueError("session dates do not cover every market bar")
    signal_by_decision = {signal.decision_at: signal for signal in signals if signal.symbol == symbol}
    if not signal_by_decision:
        raise ValueError("no signals for the selected symbol")
    if len(signal_by_decision) != sum(signal.symbol == symbol for signal in signals):
        raise ValueError("duplicate signals at a decision time")
    bar_times = {bar.close_at for bar in selected}
    if any(decision not in bar_times for decision in signal_by_decision):
        raise ValueError("signal decision time is not a market close")
    first_signal = next((i for i, bar in enumerate(selected) if bar.close_at in signal_by_decision), None)
    if first_signal is None or first_signal + 2 >= len(selected):
        raise ValueError("no executable return period after the first signal")

    rows: list[BacktestRow] = []
    previous_position = 0
    for i in range(first_signal, len(selected) - 2):
        decision, execution, end = selected[i:i + 3]
        signal = signal_by_decision.get(decision.close_at)
        if signal is not None and signal.available_at > decision.close_at:
            raise ValueError("signal contains future information")
        position = int(signal is not None and signal.score >= threshold)
        session_date = (session_dates[execution.close_at] if session_dates is not None
                        else execution.close_at.date())
        market_return = end.close / execution.close - 1.0
        cost = abs(position - previous_position) * cost_bps / 10_000.0
        net_return = position * market_return - cost
        if not isfinite(market_return) or net_return < -1.0:
            raise ValueError("market return must be finite and net return cannot fall below -100%")
        rows.append(BacktestRow(
            symbol=symbol,
            decision_at=decision.close_at,
            executed_at=execution.close_at,
            execution_close=execution.close,
            session_date=session_date,
            period_end=end.close_at,
            period_end_close=end.close,
            period_end_session_date=(session_dates[end.close_at] if session_dates is not None
                                     else end.close_at.date()),
            score=signal.score if signal else 0.0,
            signal_observed_at=signal.observed_at if signal else None,
            signal_available_at=signal.available_at if signal else None,
            position=position,
            gross_return=position * market_return,
            trading_cost=cost,
            net_return=net_return,
            benchmark_return=market_return,
            split="test" if session_date >= test_start else "train",
        ))
        previous_position = position
    return rows

