"""Past-only temporal control for a fixed attention rule."""

from math import isfinite

from .models import BacktestRow, Signal


def delayed_attention_control(rows: list[BacktestRow], signals: list[Signal], *,
                              lag_sessions: int, threshold: float,
                              cost_bps: float) -> list[dict]:
    """Trade a score from `lag_sessions` earlier executable decisions.

    The control starts in cash on the same first return interval as the primary
    strategy. Missing historical scores mean cash, including its initial lag.
    It uses the same future execution/return window and position-change cost.
    """
    if lag_sessions < 1:
        raise ValueError("control lag must be at least one session")
    if not isfinite(threshold) or not isfinite(cost_bps) or cost_bps < 0:
        raise ValueError("control threshold and cost must be finite; cost nonnegative")
    if not rows:
        raise ValueError("delayed control requires return periods")
    selected = [signal for signal in signals if signal.symbol == rows[0].symbol]
    by_decision = {signal.decision_at: signal for signal in selected}
    if len(by_decision) != len(selected):
        raise ValueError("duplicate signal decisions in delayed control")
    result: list[dict] = []
    previous_position = 0
    for index, row in enumerate(rows):
        earlier = rows[index - lag_sessions].decision_at if index >= lag_sessions else None
        source = by_decision.get(earlier) if earlier is not None else None
        position = int(source is not None and source.score >= threshold)
        cost = abs(position - previous_position) * cost_bps / 10_000.0
        gross = position * row.benchmark_return
        result.append({
            "decision_at": row.decision_at.isoformat(),
            "executed_at": row.executed_at.isoformat(),
            "period_end": row.period_end.isoformat(),
            "split": row.split,
            "source_decision_at": source.decision_at.isoformat() if source else "",
            "source_available_at": source.available_at.isoformat() if source else "",
            "score": source.score if source else "",
            "position": position,
            "trading_cost": cost,
            "net_return": gross - cost,
        })
        previous_position = position
    return result
