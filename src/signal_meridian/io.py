"""Strict CSV readers; malformed source data fails before research starts."""

import csv
from datetime import datetime, timezone
from pathlib import Path

from .models import MarketBar, Observation

MARKET_COLUMNS = {"symbol", "close_at", "close"}
OBSERVATION_COLUMNS = {
    "source", "symbol", "metric", "observed_at", "available_at", "value"
}


def parse_timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"invalid ISO 8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"timestamp needs a UTC offset: {value!r}")
    return parsed.astimezone(timezone.utc)


def _rows(path: str | Path, required: set[str]):
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path}: missing CSV header")
        missing = required - set(reader.fieldnames)
        if missing:
            raise ValueError(f"{path}: missing columns: {', '.join(sorted(missing))}")
        for line, row in enumerate(reader, start=2):
            if None in row or any(row[key] is None for key in required):
                raise ValueError(f"{path}:{line}: malformed CSV row")
            yield line, row


def load_market(path: str | Path) -> list[MarketBar]:
    bars: list[MarketBar] = []
    seen: set[tuple[str, datetime]] = set()
    for line, row in _rows(path, MARKET_COLUMNS):
        try:
            bar = MarketBar(
                symbol=row["symbol"].strip().upper(),
                close_at=parse_timestamp(row["close_at"]),
                close=float(row["close"]),
            )
        except ValueError as exc:
            raise ValueError(f"{path}:{line}: {exc}") from exc
        key = (bar.symbol, bar.close_at)
        if key in seen:
            raise ValueError(f"{path}:{line}: duplicate market bar {key}")
        seen.add(key)
        bars.append(bar)
    return sorted(bars, key=lambda bar: (bar.symbol, bar.close_at))


def load_observations(path: str | Path) -> list[Observation]:
    observations: list[Observation] = []
    seen: set[tuple[str, str, str, datetime]] = set()
    for line, row in _rows(path, OBSERVATION_COLUMNS):
        try:
            item = Observation(
                source=row["source"].strip().lower(),
                symbol=row["symbol"].strip().upper(),
                metric=row["metric"].strip().lower(),
                observed_at=parse_timestamp(row["observed_at"]),
                available_at=parse_timestamp(row["available_at"]),
                value=float(row["value"]),
            )
        except ValueError as exc:
            raise ValueError(f"{path}:{line}: {exc}") from exc
        key = (item.source, item.symbol, item.metric, item.observed_at)
        if key in seen:
            raise ValueError(f"{path}:{line}: duplicate observation {key}")
        seen.add(key)
        observations.append(item)
    return sorted(observations, key=lambda item: (item.symbol, item.source, item.metric, item.available_at, item.observed_at))

