"""Validated records shared by the import, signal, and backtest stages."""

from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite


def require_utc(value: datetime, field: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must include a UTC offset")


@dataclass(frozen=True)
class MarketBar:
    symbol: str
    close_at: datetime
    close: float

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("symbol must not be empty")
        require_utc(self.close_at, "close_at")
        if not isfinite(self.close) or self.close <= 0:
            raise ValueError("close must be a finite positive number")


@dataclass(frozen=True)
class Observation:
    source: str
    symbol: str
    metric: str
    observed_at: datetime
    available_at: datetime
    value: float

    def __post_init__(self) -> None:
        if not all((self.source.strip(), self.symbol.strip(), self.metric.strip())):
            raise ValueError("source, symbol, and metric must not be empty")
        require_utc(self.observed_at, "observed_at")
        require_utc(self.available_at, "available_at")
        if self.available_at < self.observed_at:
            raise ValueError("available_at cannot precede observed_at")
        if not isfinite(self.value):
            raise ValueError("value must be finite")


@dataclass(frozen=True)
class Signal:
    symbol: str
    decision_at: datetime
    source: str
    metric: str
    observed_at: datetime
    available_at: datetime
    value: float
    score: float

    def __post_init__(self) -> None:
        require_utc(self.decision_at, "decision_at")
        require_utc(self.observed_at, "observed_at")
        require_utc(self.available_at, "available_at")
        if self.observed_at > self.available_at:
            raise ValueError("signal available_at cannot precede observed_at")
        if self.available_at > self.decision_at:
            raise ValueError("signal uses information unavailable at decision time")
        if not isfinite(self.value) or not isfinite(self.score):
            raise ValueError("signal value and score must be finite")


@dataclass(frozen=True)
class BacktestRow:
    symbol: str
    decision_at: datetime
    executed_at: datetime
    execution_close: float
    session_date: date
    period_end: datetime
    period_end_close: float
    period_end_session_date: date
    score: float
    signal_observed_at: datetime | None
    signal_available_at: datetime | None
    position: int
    gross_return: float
    trading_cost: float
    net_return: float
    benchmark_return: float
    split: str

    def __post_init__(self) -> None:
        if (not isfinite(self.execution_close) or self.execution_close <= 0
                or not isfinite(self.period_end_close) or self.period_end_close <= 0):
            raise ValueError("backtest market closes must be finite and positive")
        if (self.signal_observed_at is None) != (self.signal_available_at is None):
            raise ValueError("backtest signal timestamps must both be present or absent")
        if self.signal_observed_at is not None:
            require_utc(self.signal_observed_at, "signal_observed_at")
            require_utc(self.signal_available_at, "signal_available_at")
            if (self.signal_observed_at > self.signal_available_at
                    or self.signal_available_at > self.decision_at):
                raise ValueError("backtest signal uses information after its decision")

