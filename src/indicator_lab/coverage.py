"""Point-in-time source coverage across every executable decision session."""

from datetime import date, datetime, timedelta

from .models import MarketBar, Observation, Signal


STATUSES = ("usable", "insufficient_history", "stale", "no_observation")


def analyze_coverage(
    bars: list[MarketBar],
    observations: list[Observation],
    signals: list[Signal],
    *,
    symbol: str,
    source: str,
    metric: str,
    history: int,
    max_age_days: int,
    test_start: date,
    session_dates: dict[datetime, date] | None = None,
) -> dict:
    """Classify only records available by each decision close.

    Decisions are included when a next-close execution and a subsequent
    close-to-close return are possible. The split follows the execution
    session, exactly as in the backtest.
    """
    if history < 2 or max_age_days < 0:
        raise ValueError("history must be >=2 and max_age_days must be nonnegative")
    symbol, source, metric = symbol.upper(), source.lower(), metric.lower()
    selected = sorted((bar for bar in bars if bar.symbol == symbol),
                      key=lambda bar: bar.close_at)
    if len(selected) < 3:
        raise ValueError("coverage needs at least three market bars")
    if session_dates is not None and any(bar.close_at not in session_dates for bar in selected):
        raise ValueError("session dates do not cover every market bar")
    series = sorted((item for item in observations
                     if (item.symbol, item.source, item.metric) == (symbol, source, metric)),
                    key=lambda item: (item.available_at, item.observed_at))
    signal_times = {item.decision_at for item in signals if item.symbol == symbol
                    and item.source == source and item.metric == metric}
    rows = []
    available_count = 0
    for decision, execution in zip(selected[:-2], selected[1:-1]):
        while (available_count < len(series)
               and series[available_count].available_at <= decision.close_at):
            available_count += 1
        latest = series[available_count - 1] if available_count else None
        age = decision.close_at - latest.available_at if latest else None
        if latest is None:
            status = "no_observation"
        elif available_count <= history:
            status = "insufficient_history"
        elif age > timedelta(days=max_age_days):
            status = "stale"
        else:
            status = "usable"
        if (decision.close_at in signal_times) != (status == "usable"):
            raise ValueError("coverage classification disagrees with built signals")
        session = (session_dates[execution.close_at] if session_dates is not None
                   else execution.close_at.date())
        rows.append({
            "decision_at": decision.close_at.isoformat(),
            "executed_at": execution.close_at.isoformat(),
            "session_date": session.isoformat(),
            "split": "test" if session >= test_start else "train",
            "status": status,
            "available_observations": available_count,
            "latest_observed_at": latest.observed_at.isoformat() if latest else "",
            "latest_available_at": latest.available_at.isoformat() if latest else "",
            "age_days": age.total_seconds() / 86_400 if age is not None else "",
        })
    summary = {}
    for split in ("all", "train", "test"):
        selected_rows = [row for row in rows if split == "all" or row["split"] == split]
        counts = {status: sum(row["status"] == status for row in selected_rows)
                  for status in STATUSES}
        summary[split] = {
            "decisions": len(selected_rows),
            "usable_share": counts["usable"] / len(selected_rows) if selected_rows else None,
            "statuses": counts,
        }
    return {
        "definition": "all executable decision sessions; source records available by decision close; split by execution session",
        "summary": summary,
        "rows": rows,
    }
