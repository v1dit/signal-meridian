"""Hash-bound normalized observations visible by a report's last decision."""

import csv
from datetime import datetime, timedelta
from math import isclose, isfinite
from pathlib import Path

from .io import parse_timestamp
from .models import BacktestRow, Observation
from .provenance import sha256_file
from .signals import spike_score
from .timeline import ObservationTimeline

FIELDS = ("source", "symbol", "metric", "observed_at", "available_at", "value")


def select_observation_trace(observations: list[Observation], rows: list[BacktestRow], *,
                             source: str, metric: str) -> list[Observation]:
    """Keep matching normalized values usable by at least the final decision."""
    if not rows:
        raise ValueError("observation trace requires report periods")
    return select_available_observations(
        observations, source=source, symbol=rows[0].symbol, metric=metric,
        through_decision_at=rows[-1].decision_at, allow_empty=False,
    )


def select_available_observations(observations: list[Observation], *,
                                  source: str, symbol: str, metric: str,
                                  through_decision_at: datetime,
                                  allow_empty: bool = False) -> list[Observation]:
    """Select one normalized series through an availability cutoff."""
    key = (source.lower(), symbol.upper(), metric.lower())
    selected = sorted((item for item in observations
                       if (item.source, item.symbol, item.metric) == key
                       and item.available_at <= through_decision_at),
                      key=lambda item: (item.available_at, item.observed_at))
    if not selected and not allow_empty:
        raise ValueError("observation trace has no values available by the last decision")
    if len({item.observed_at for item in selected}) != len(selected):
        raise ValueError("observation trace contains duplicate measured periods")
    return selected


def audit_coverage_against_trace(
    trace: list[Observation],
    decisions: list[tuple[datetime, int, datetime | None, datetime | None]],
) -> None:
    """Recount source values visible at each decision in measured-period order."""
    timeline = ObservationTimeline(trace)
    for decision_at, recorded_count, recorded_observed, recorded_available in decisions:
        timeline.advance(decision_at)
        if recorded_count != timeline.count:
            raise ValueError("observation trace count disagrees with coverage decision")
        latest = timeline.latest
        expected_observed = latest.observed_at if latest is not None else None
        expected_available = latest.available_at if latest is not None else None
        if ((recorded_observed, recorded_available)
                != (expected_observed, expected_available)):
            raise ValueError("observation trace latest measured period disagrees with coverage")


def audit_signals_against_trace(
    trace: list[Observation],
    decisions: list[tuple[datetime, float, datetime | None, datetime | None, int]],
    *,
    history: int,
    max_age_days: int,
    threshold: float,
) -> None:
    """Recompute the fixed signal rule using only observations visible then."""
    if (type(history) is not int or history < 2 or type(max_age_days) is not int
            or not 0 <= max_age_days <= timedelta.max.days
            or not isfinite(threshold)):
        raise ValueError("invalid observation trace signal settings")
    timeline = ObservationTimeline(trace)
    for decision_at, recorded_score, recorded_observed, recorded_available, position in decisions:
        timeline.advance(decision_at)
        current = timeline.latest
        usable = (timeline.count > history and current is not None
                  and decision_at - current.observed_at <= timedelta(days=max_age_days))
        if (recorded_observed is None) != (recorded_available is None):
            raise ValueError("observation trace signal source timestamps are incomplete")
        if (recorded_available is not None) != usable:
            raise ValueError("observation trace signal presence disagrees with source values")
        if usable:
            if ((recorded_observed, recorded_available)
                    != (current.observed_at, current.available_at)):
                raise ValueError("observation trace signal source disagrees with latest period")
            expected_score = spike_score(timeline, history)
            if (not isfinite(recorded_score)
                    or not isclose(recorded_score, expected_score,
                                   rel_tol=1e-10, abs_tol=1e-12)):
                raise ValueError("observation trace signal score disagrees with source values")
            expected_position = int(expected_score >= threshold)
        else:
            if recorded_score != 0.0:
                raise ValueError("observation trace missing signal has nonzero score")
            expected_position = 0
        if position != expected_position:
            raise ValueError("observation trace strategy position disagrees with source score")


def write_observation_trace(trace: list[Observation], path: str | Path, *,
                            through_decision_at: datetime,
                            source: str | None = None, symbol: str | None = None,
                            metric: str | None = None) -> dict:
    if any(item.available_at > through_decision_at for item in trace):
        raise ValueError("observation trace includes a value unavailable by the last decision")
    if trace:
        key = (trace[0].source, trace[0].symbol, trace[0].metric)
    elif source is not None and symbol is not None and metric is not None:
        key = (source.lower(), symbol.upper(), metric.lower())
    else:
        raise ValueError("empty observation trace requires source, symbol, and metric")
    if (source is not None and symbol is not None and metric is not None
            and key != (source.lower(), symbol.upper(), metric.lower())):
        raise ValueError("observation trace source disagrees with report")
    if any((item.source, item.symbol, item.metric) != key for item in trace):
        raise ValueError("observation trace mixes source series")
    path = Path(path)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows({"source": item.source, "symbol": item.symbol,
                          "metric": item.metric, "observed_at": item.observed_at.isoformat(),
                          "available_at": item.available_at.isoformat(),
                          "value": item.value} for item in trace)
    return {"ledger_sha256": sha256_file(path), "observations": len(trace),
            "source": key[0], "symbol": key[1], "metric": key[2],
            "first_available_at": trace[0].available_at.isoformat() if trace else "",
            "last_available_at": trace[-1].available_at.isoformat() if trace else "",
            "through_decision_at": through_decision_at.isoformat()}


def load_observation_trace(path: str | Path, metadata: object, *,
                           source: str, symbol: str, metric: str) -> list[Observation]:
    path = Path(path)
    if (not isinstance(metadata, dict)
            or not isinstance(metadata.get("ledger_sha256"), str)
            or type(metadata.get("observations")) is not int or metadata["observations"] < 0
            or (metadata.get("source"), metadata.get("symbol"), metadata.get("metric"))
            != (source.lower(), symbol, metric.lower())
            or not all(isinstance(metadata.get(field), str) for field in
                       ("first_available_at", "last_available_at", "through_decision_at"))):
        raise ValueError(f"{path}: invalid observation trace metadata")
    if sha256_file(path) != metadata["ledger_sha256"]:
        raise ValueError(f"{path}: observation trace hash mismatch")
    through = parse_timestamp(metadata["through_decision_at"])
    trace = []
    seen_periods = set()
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not set(FIELDS).issubset(reader.fieldnames):
            raise ValueError(f"{path}: missing observation trace columns")
        for line, row in enumerate(reader, start=2):
            try:
                if None in row or any(row.get(field) is None for field in FIELDS):
                    raise ValueError("malformed observation trace row")
                item = Observation(row["source"], row["symbol"], row["metric"],
                                   parse_timestamp(row["observed_at"]),
                                   parse_timestamp(row["available_at"]), float(row["value"]))
                if (item.source, item.symbol, item.metric) != (
                        source.lower(), symbol, metric.lower()):
                    raise ValueError("observation trace source disagrees with report")
                if item.available_at > through:
                    raise ValueError("observation trace uses information after the last decision")
                if item.observed_at in seen_periods:
                    raise ValueError("duplicate observation trace measured period")
                if trace and (item.available_at, item.observed_at) <= (
                        trace[-1].available_at, trace[-1].observed_at):
                    raise ValueError("observation trace is not ordered by availability")
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
            trace.append(item)
            seen_periods.add(item.observed_at)
    if (len(trace) != metadata["observations"]
            or (trace and (parse_timestamp(metadata["first_available_at"])
                           != trace[0].available_at
                           or parse_timestamp(metadata["last_available_at"])
                           != trace[-1].available_at))
            or (not trace and (metadata["first_available_at"] != ""
                               or metadata["last_available_at"] != ""))):
        raise ValueError(f"{path}: observation trace metadata disagrees with ledger")
    return trace
