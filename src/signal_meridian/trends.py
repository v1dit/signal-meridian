"""Conservative importer for Google Trends Explore interest-over-time CSVs."""

import calendar
import csv
import json
from datetime import date, datetime, time, timezone
from math import isfinite
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .io import parse_timestamp
from .provenance import sha256_file

DATE_HEADERS = {"day", "week", "month", "year", "date"}
OUTPUT_COLUMNS = ("source", "symbol", "metric", "observed_at", "available_at", "value")


def _period_end(label: str, kind: str) -> date:
    label = label.strip()
    try:
        if kind == "week":
            parts = label.split(" - ")
            if len(parts) != 2:
                raise ValueError("weekly periods need 'YYYY-MM-DD - YYYY-MM-DD'")
            start, end = (date.fromisoformat(part) for part in parts)
            if end < start or (end - start).days > 7:
                raise ValueError("invalid weekly date range")
            return end
        if kind == "month":
            year, month = map(int, label.split("-"))
            return date(year, month, calendar.monthrange(year, month)[1])
        if kind == "year":
            return date(int(label), 12, 31)
        return date.fromisoformat(label)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"unsupported {kind} period {label!r}: {exc}") from exc


def convert_trends_export(
    input_path: str | Path,
    output_path: str | Path,
    *,
    symbol: str,
    captured_at: str,
    source_timezone: str,
    value_column: str | None = None,
    metric: str = "search_interest",
) -> dict:
    """Convert a Trends CSV without backdating its values.

    Explore values are scaled within a request. Every exported row is marked as
    available no earlier than the captured timestamp, even if its observed
    period is historical. Incomplete current periods are skipped.
    """
    symbol, metric = symbol.strip().upper(), metric.strip().lower()
    if not symbol or not metric:
        raise ValueError("symbol and metric must not be empty")
    captured = parse_timestamp(captured_at)
    try:
        zone = ZoneInfo(source_timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown source timezone: {source_timezone}") from exc
    input_path, output_path = Path(input_path), Path(output_path)
    with input_path.open(newline="", encoding="utf-8-sig") as handle:
        raw_rows = list(csv.reader(handle))
    header_index = next((i for i, row in enumerate(raw_rows)
                         if len(row) >= 2 and row[0].strip().lower() in DATE_HEADERS), None)
    if header_index is None:
        raise ValueError("could not find an interest-over-time date header")
    header = [part.strip() for part in raw_rows[header_index]]
    kind = header[0].lower()
    if value_column is None:
        if len(header) != 2:
            raise ValueError("multiple Trends series; select one with --value-column")
        column_index = 1
    else:
        if value_column not in header[1:]:
            raise ValueError(f"value column {value_column!r} not found")
        column_index = header.index(value_column)
    values: list[dict[str, str]] = []
    skipped_incomplete = 0
    seen: set[date] = set()
    for line, row in enumerate(raw_rows[header_index + 1:], start=header_index + 2):
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) <= column_index:
            raise ValueError(f"{input_path}:{line}: missing selected series value")
        period_end = _period_end(row[0], kind)
        if period_end in seen:
            raise ValueError(f"{input_path}:{line}: duplicate period {period_end}")
        seen.add(period_end)
        end_local = datetime.combine(period_end, time(23, 59, 59), tzinfo=zone)
        observed = end_local.astimezone(timezone.utc)
        if observed > captured:
            skipped_incomplete += 1
            continue
        raw_value = row[column_index].strip()
        if raw_value.startswith("<"):
            raise ValueError(f"{input_path}:{line}: censored value {raw_value!r}; no numeric guess made")
        try:
            value = float(raw_value)
        except ValueError as exc:
            raise ValueError(f"{input_path}:{line}: nonnumeric value {raw_value!r}") from exc
        if not isfinite(value) or not 0 <= value <= 100:
            raise ValueError(f"{input_path}:{line}: interest value must be between 0 and 100")
        values.append({"source": "trends", "symbol": symbol, "metric": metric,
                       "observed_at": observed.isoformat(),
                       "available_at": captured.isoformat(), "value": str(value)})
    if not values:
        raise ValueError("no completed numeric periods found in Trends export")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(values)
    metadata = {
        "source": "Google Trends Explore CSV",
        "input_sha256": sha256_file(input_path),
        "output_sha256": sha256_file(output_path),
        "captured_at": captured.isoformat(),
        "source_timezone": source_timezone,
        "selected_column": header[column_index],
        "symbol": symbol,
        "metric": metric,
        "completed_periods": len(values),
        "skipped_incomplete_periods": skipped_incomplete,
        "normalization": "Explore values are scaled per request; separate exports are not directly comparable",
    }
    output_path.with_suffix(".metadata.json").write_text(json.dumps(metadata, indent=2) + "\n",
                                                         encoding="utf-8")
    return metadata
