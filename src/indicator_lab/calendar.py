"""Validate market bars against a supplied exchange session calendar."""

import csv
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .io import parse_timestamp
from .models import MarketBar


@dataclass(frozen=True)
class Session:
    exchange: str
    session_date: date
    close_at: datetime


def load_calendar(path: str | Path, *, exchange: str, timezone: str) -> list[Session]:
    """Read the exact exchange schedule rather than infer weekdays/holidays."""
    try:
        local_zone = ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown exchange timezone: {timezone}") from exc
    sessions: list[Session] = []
    seen_dates: set[date] = set()
    seen_closes: set[datetime] = set()
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not {"exchange", "session_date", "close_at"}.issubset(reader.fieldnames):
            raise ValueError("calendar needs exchange,session_date,close_at columns")
        for line, row in enumerate(reader, start=2):
            try:
                if None in row or any(row.get(key) is None for key in ("exchange", "session_date", "close_at")):
                    raise ValueError("malformed calendar row")
                if row["exchange"].strip() != exchange:
                    raise ValueError(f"calendar exchange does not match {exchange}")
                session_date = date.fromisoformat(row["session_date"].strip())
                close_at = parse_timestamp(row["close_at"])
                if close_at.astimezone(local_zone).date() != session_date:
                    raise ValueError("close_at is not on session_date in exchange timezone")
                if session_date in seen_dates or close_at in seen_closes:
                    raise ValueError("duplicate calendar session date or close time")
            except ValueError as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
            seen_dates.add(session_date)
            seen_closes.add(close_at)
            sessions.append(Session(exchange, session_date, close_at))
    if not sessions:
        raise ValueError("calendar contains no sessions")
    if sessions != sorted(sessions, key=lambda item: item.session_date):
        raise ValueError("calendar sessions must be ordered by date")
    if any(left.close_at >= right.close_at for left, right in zip(sessions, sessions[1:])):
        raise ValueError("calendar close times must strictly increase")
    return sessions


def validate_market_calendar(bars: list[MarketBar], sessions: list[Session], *,
                             symbol: str) -> dict[datetime, date]:
    """Require one exact-price bar for every scheduled session in its span."""
    symbol = symbol.upper()
    selected = [bar for bar in bars if bar.symbol == symbol]
    if not selected:
        raise ValueError(f"no market bars for {symbol}")
    by_close = {session.close_at: session for session in sessions}
    unknown = [bar.close_at for bar in selected if bar.close_at not in by_close]
    if unknown:
        raise ValueError(f"market close is absent from calendar: {unknown[0].isoformat()}")
    first = min(by_close[bar.close_at].session_date for bar in selected)
    last = max(by_close[bar.close_at].session_date for bar in selected)
    actual = {bar.close_at for bar in selected}
    missing = [session.session_date for session in sessions
               if first <= session.session_date <= last and session.close_at not in actual]
    if missing:
        raise ValueError(f"missing market bar for scheduled session {missing[0]}")
    return {session.close_at: session.session_date for session in sessions}
