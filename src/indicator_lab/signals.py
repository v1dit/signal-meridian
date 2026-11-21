"""Historical-only, point-in-time signal construction."""

from datetime import timedelta
from statistics import mean, pstdev

from .models import MarketBar, Observation, Signal
from .timeline import ObservationTimeline

SIGNAL_POLICY = "observed_period_asof_v2"


def spike_score(timeline: ObservationTimeline, history: int) -> float:
    """Score the latest measured value against earlier visible periods."""
    current = timeline.latest
    if current is None:
        raise ValueError("cannot score without a visible observation")
    prior = timeline.prior_values(history)
    deviation = pstdev(prior)
    return (current.value - mean(prior)) / deviation if deviation else 0.0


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
    """Compare the latest visible measured period with preceding periods.

    Availability gates each record. Recency and baseline order use observed_at,
    so a newly arriving old period cannot refresh a stale signal. The current
    value is excluded from its reference mean and deviation.
    """
    if history < 2:
        raise ValueError("history must be at least 2")
    if max_age_days < 0:
        raise ValueError("max_age_days must be nonnegative")
    symbol, source, metric = symbol.upper(), source.lower(), metric.lower()
    selected_bars = sorted((b for b in bars if b.symbol == symbol), key=lambda b: b.close_at)
    timeline = ObservationTimeline([
        item for item in observations
        if (item.symbol, item.source, item.metric) == (symbol, source, metric)
    ])
    result: list[Signal] = []
    for bar in selected_bars:
        timeline.advance(bar.close_at)
        if timeline.count <= history:
            continue
        current = timeline.latest
        if bar.close_at - current.observed_at > timedelta(days=max_age_days):
            continue
        score = spike_score(timeline, history)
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

