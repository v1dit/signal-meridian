"""As-of observation view ordered by measured period, gated by availability."""

from bisect import insort
from datetime import datetime

from .models import Observation


class ObservationTimeline:
    """Expose only records available at a decision, in observed-time order.

    A delayed historical row must not become the newest measurement merely
    because it arrived last. The CSV reader rejects repeated observed periods.
    """

    def __init__(self, observations: list[Observation]) -> None:
        self._pending = sorted(observations, key=lambda item: (item.available_at, item.observed_at))
        self._visible: list[Observation] = []
        self._seen_periods: set[datetime] = set()
        self._next = 0

    def advance(self, decision_at: datetime) -> None:
        while self._next < len(self._pending) and self._pending[self._next].available_at <= decision_at:
            item = self._pending[self._next]
            if item.observed_at in self._seen_periods:
                raise ValueError("duplicate available observation period")
            self._seen_periods.add(item.observed_at)
            insort(self._visible, item, key=lambda row: row.observed_at)
            self._next += 1

    @property
    def count(self) -> int:
        return len(self._visible)

    @property
    def latest(self) -> Observation | None:
        return self._visible[-1] if self._visible else None

    def prior_values(self, history: int) -> list[float]:
        """Return the previous measured periods, excluding the current one."""
        if len(self._visible) <= history:
            raise ValueError("not enough available observation periods")
        return [item.value for item in self._visible[-history - 1:-1]]
