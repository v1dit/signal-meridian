"""Historical-only, point-in-time signal construction."""

from datetime import timedelta
from statistics import mean, pstdev

from .models import MarketBar, Observation, Signal


def build_spike_signals(
    bars: list[MarketBar],
    observations: list[Observation],
    *,
    symbol: str,
    source: str,
    metric: str,
    history: int = 20,
    max_age_days: int = 7,
) -> list[Signal]:
    """Compare the latest available value with its preceding available values.

    The current value is excluded from the reference mean and deviation. No
    signal is emitted until `history` prior observations are available.
    """
    if history < 2:
        raise ValueError("history must be at least 2")
    if max_age_days < 0:
        raise ValueError("max_age_days must be nonnegative")
    symbol, source, metric = symbol.upper(), source.lower(), metric.lower()
    selected_bars = sorted((b for b in bars if b.symbol == symbol), key=lambda b: b.close_at)
    series = sorted(
        (o for o in observations if (o.symbol, o.source, o.metric) == (symbol, source, metric)),
        key=lambda o: (o.available_at, o.observed_at),
    )
    result: list[Signal] = []
    available_count = 0
    for bar in selected_bars:
        while available_count < len(series) and series[available_count].available_at <= bar.close_at:
            available_count += 1
        if available_count <= history:
            continue
        current = series[available_count - 1]
        if bar.close_at - current.available_at > timedelta(days=max_age_days):
            continue
        prior = [item.value for item in series[available_count - history - 1:available_count - 1]]
        deviation = pstdev(prior)
        score = (current.value - mean(prior)) / deviation if deviation else 0.0
        result.append(Signal(
            symbol=symbol,
            decision_at=bar.close_at,
            source=source,
            metric=metric,
            observed_at=current.observed_at,
            available_at=current.available_at,
            value=current.value,
            score=score,
        ))
    return result

