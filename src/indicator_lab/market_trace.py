"""Hash-bound market closes needed to audit report and momentum price inputs."""

import csv
from pathlib import Path

from .io import parse_timestamp
from .models import BacktestRow, MarketBar
from .provenance import sha256_file


def select_market_trace(bars: list[MarketBar], rows: list[BacktestRow], *,
                        lookback: int) -> list[MarketBar]:
    """Keep the lookback before the first decision through the final return close."""
    if not rows or lookback < 1:
        raise ValueError("market close trace needs return rows and a positive lookback")
    selected = sorted((bar for bar in bars if bar.symbol == rows[0].symbol),
                      key=lambda bar: bar.close_at)
    by_time = {bar.close_at: index for index, bar in enumerate(selected)}
    if len(by_time) != len(selected):
        raise ValueError("market close trace contains duplicate close times")
    try:
        first = by_time[rows[0].decision_at]
        last = by_time[rows[-1].period_end]
    except KeyError as exc:
        raise ValueError("market close trace misses a report boundary") from exc
    if last <= first:
        raise ValueError("market close trace ends before return periods")
    trace = selected[max(0, first - lookback):last + 1]
    prices = {bar.close_at: bar.close for bar in trace}
    trace_index = {bar.close_at: index for index, bar in enumerate(trace)}
    for row in rows:
        if (row.decision_at not in prices
                or prices.get(row.executed_at) != row.execution_close
                or prices.get(row.period_end) != row.period_end_close):
            raise ValueError("market close trace disagrees with return periods")
        if (trace_index[row.executed_at] != trace_index[row.decision_at] + 1
                or trace_index[row.period_end] != trace_index[row.executed_at] + 1):
            raise ValueError("return interval skips a market close")
    return trace


def write_market_trace(trace: list[MarketBar], path: str | Path, *, lookback: int) -> dict:
    path = Path(path)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["symbol", "close_at", "close"])
        writer.writeheader()
        writer.writerows({"symbol": bar.symbol, "close_at": bar.close_at.isoformat(),
                          "close": bar.close} for bar in trace)
    return {"ledger_sha256": sha256_file(path), "closes": len(trace),
            "first_close_at": trace[0].close_at.isoformat(),
            "last_close_at": trace[-1].close_at.isoformat(),
            "lookback_sessions": lookback}


def load_market_trace(path: str | Path, metadata: object, *, symbol: str,
                      lookback: int) -> list[MarketBar]:
    path = Path(path)
    if (not isinstance(metadata, dict)
            or not isinstance(metadata.get("ledger_sha256"), str)
            or type(metadata.get("closes")) is not int or metadata["closes"] < 1
            or not isinstance(metadata.get("first_close_at"), str)
            or not isinstance(metadata.get("last_close_at"), str)
            or type(metadata.get("lookback_sessions")) is not int
            or metadata.get("lookback_sessions") != lookback):
        raise ValueError(f"{path}: invalid market close trace metadata")
    if sha256_file(path) != metadata["ledger_sha256"]:
        raise ValueError(f"{path}: market close ledger hash mismatch")
    trace = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not {"symbol", "close_at", "close"}.issubset(reader.fieldnames):
            raise ValueError(f"{path}: missing market close columns")
        for line, row in enumerate(reader, start=2):
            try:
                if None in row or any(row.get(key) is None for key in ("symbol", "close_at", "close")):
                    raise ValueError("malformed market close row")
                bar = MarketBar(row["symbol"], parse_timestamp(row["close_at"]),
                                float(row["close"]))
                if bar.symbol != symbol:
                    raise ValueError("market close symbol disagrees with report")
                if trace and bar.close_at <= trace[-1].close_at:
                    raise ValueError("market closes are not strictly ordered")
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
            trace.append(bar)
    if (not trace or metadata["closes"] != len(trace)
            or parse_timestamp(metadata.get("first_close_at", "")) != trace[0].close_at
            or parse_timestamp(metadata.get("last_close_at", "")) != trace[-1].close_at):
        raise ValueError(f"{path}: market close trace metadata disagrees with ledger")
    return trace
