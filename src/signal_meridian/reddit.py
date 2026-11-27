"""Offline conversion of authorized, timestamped Reddit JSONL captures."""

import csv
import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timezone
from math import isfinite
from pathlib import Path

from .io import parse_timestamp
from .provenance import sha256_file

OUTPUT_COLUMNS = ("source", "symbol", "metric", "observed_at", "available_at", "value")


def _read_mapping(path: str | Path) -> dict[str, list[re.Pattern]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid company mapping JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("company mapping schema_version must be 1")
    companies = data.get("companies")
    if not isinstance(companies, list) or not companies:
        raise ValueError("company mapping needs a nonempty companies list")
    patterns: dict[str, list[re.Pattern]] = {}
    assigned_aliases: set[str] = set()
    for entry in companies:
        if not isinstance(entry, dict):
            raise ValueError("each company mapping must be an object")
        symbol = entry.get("symbol")
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]{0,14}", symbol):
            raise ValueError("company symbol must be a valid nonempty ticker")
        symbol = symbol.upper()
        if symbol in patterns:
            raise ValueError(f"duplicate company symbol {symbol}")
        cashtags, phrases = entry.get("cashtags", []), entry.get("phrases", [])
        if not isinstance(cashtags, list) or not isinstance(phrases, list):
            raise ValueError("cashtags and phrases must be lists")
        if not cashtags and not phrases:
            raise ValueError(f"{symbol} needs at least one alias")
        compiled = []
        for kind, aliases in (("cashtag", cashtags), ("phrase", phrases)):
            for alias in aliases:
                if not isinstance(alias, str) or not alias.strip():
                    raise ValueError(f"{symbol}: aliases must be nonempty strings")
                alias = alias.strip()
                if kind == "cashtag" and (alias.startswith("$") or not re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]{0,14}", alias)):
                    raise ValueError(f"{symbol}: cashtag alias must omit the $ prefix")
                if kind == "phrase" and ("$" in alias or len(alias) < 4):
                    raise ValueError(f"{symbol}: phrase must have at least four characters and no $")
                key = f"{kind}:{alias.casefold()}"
                if key in assigned_aliases:
                    raise ValueError(f"alias {alias!r} is assigned more than once")
                assigned_aliases.add(key)
                token = rf"\${re.escape(alias)}" if kind == "cashtag" else re.escape(alias)
                compiled.append(re.compile(rf"(?<!\w){token}(?!\w)", re.IGNORECASE))
        patterns[symbol] = compiled
    return patterns


def _created_at(item: dict) -> datetime:
    value = item.get("created_at", item.get("createdAt", item.get("created_utc")))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not isfinite(value):
            raise ValueError("created_utc must be finite")
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError("created_utc is outside the supported range") from exc
    if isinstance(value, str):
        return parse_timestamp(value)
    raise ValueError("record needs created_at, createdAt, or numeric created_utc")


def _read_items(path: str | Path) -> tuple[list[dict], int, dict[date, datetime]]:
    earliest: dict[str, dict] = {}
    duplicates = 0
    latest_capture_by_day: dict[date, datetime] = {}
    with Path(path).open(encoding="utf-8") as handle:
        for line, raw in enumerate(handle, start=1):
            if not raw.strip():
                continue
            try:
                item = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line}: invalid JSON: {exc}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"{path}:{line}: record must be an object")
            kind = item.get("kind")
            identifier = item.get("id")
            if kind not in {"post", "comment"} or not isinstance(identifier, str) or not identifier:
                raise ValueError(f"{path}:{line}: kind must be post/comment and id must be nonempty")
            if kind == "post" and not identifier.startswith("t3_"):
                raise ValueError(f"{path}:{line}: post id must start with t3_")
            if kind == "comment" and not identifier.startswith("t1_"):
                raise ValueError(f"{path}:{line}: comment id must start with t1_")
            try:
                created = _created_at(item)
                captured_raw = item.get("captured_at", item.get("capturedAt"))
                if not isinstance(captured_raw, str):
                    raise ValueError("record needs captured_at")
                captured = parse_timestamp(captured_raw)
                if captured < created:
                    raise ValueError("captured_at cannot precede creation")
                title = item.get("title", "")
                body = item.get("body", item.get("selftext", ""))
                if not isinstance(title, str) or not isinstance(body, str):
                    raise ValueError("title and body must be strings")
                subreddit = item.get("subreddit", item.get("subredditName"))
                if not isinstance(subreddit, str) or not subreddit.strip():
                    raise ValueError("record needs a nonempty subreddit")
                if not isinstance(item.get("removed", False), bool) or not isinstance(item.get("spam", False), bool):
                    raise ValueError("removed and spam must be booleans when present")
            except ValueError as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
            normalized = {"id": identifier, "kind": kind, "created": created,
                          "captured": captured, "text": title + "\n" + body,
                          "subreddit": subreddit.strip().lower(),
                          "removed": item.get("removed", False), "spam": item.get("spam", False)}
            previous = earliest.get(identifier)
            if previous is not None and any(normalized[key] != previous[key]
                                            for key in ("kind", "created", "subreddit")):
                raise ValueError(f"{path}:{line}: conflicting duplicate ID metadata for {identifier}")
            created_day = created.date()
            latest_capture_by_day[created_day] = max(
                captured, latest_capture_by_day.get(created_day, captured))
            if previous is not None:
                duplicates += 1
                if captured >= previous["captured"]:
                    continue
            earliest[identifier] = normalized
    return list(earliest.values()), duplicates, latest_capture_by_day


def convert_reddit_capture(
    input_path: str | Path,
    mapping_path: str | Path,
    output_path: str | Path,
) -> dict:
    """Count captured posts/comments by symbol and UTC creation day.

    A daily sample count becomes available only after the UTC day ends and the
    last capture of any record created that day, including nonmatches and
    duplicates. There is no claim that the capture covers all Reddit posts;
    metadata reports matched and unmatched records.
    """
    patterns = _read_mapping(mapping_path)
    items, duplicates, latest_capture_by_day = _read_items(input_path)
    if not items:
        raise ValueError("capture contains no records")
    capture_end = max(latest_capture_by_day.values())
    buckets: dict[tuple[str, datetime], int] = defaultdict(int)
    unmatched = 0
    excluded = 0
    for item in items:
        if item["removed"] or item["spam"]:
            excluded += 1
            continue
        matches = {symbol for symbol, aliases in patterns.items()
                   if any(pattern.search(item["text"]) for pattern in aliases)}
        if not matches:
            unmatched += 1
            continue
        day_end = datetime.combine(item["created"].date(), time(23, 59, 59), tzinfo=timezone.utc)
        for symbol in matches:
            buckets[(symbol, day_end)] += 1
    rows = []
    skipped_incomplete = 0
    for (symbol, day_end), count in sorted(buckets.items()):
        if day_end > capture_end:
            skipped_incomplete += 1
            continue
        available = max(day_end, latest_capture_by_day[day_end.date()])
        rows.append({"source": "reddit", "symbol": symbol, "metric": "mention_count",
                     "observed_at": day_end.isoformat(),
                     "available_at": available.isoformat(), "value": str(count)})
    if not rows:
        raise ValueError("no completed matched daily buckets in capture")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    metadata = {"source": "authorized Reddit JSONL capture",
                "input_sha256": sha256_file(input_path),
                "mapping_sha256": sha256_file(mapping_path),
                "output_sha256": sha256_file(output_path),
                "capture_end": capture_end.isoformat(),
                "subreddits": sorted({item["subreddit"] for item in items}),
                "unique_records": len(items), "duplicate_captures": duplicates,
                "unmatched_records": unmatched, "excluded_removed_or_spam": excluded,
                "completed_symbol_days": len(rows), "skipped_incomplete_symbol_days": skipped_incomplete,
                "availability_policy": "UTC day end or last capture of any record created that day, whichever is later",
                "coverage": "sampled capture; completeness is not established"}
    output_path.with_suffix(".metadata.json").write_text(json.dumps(metadata, indent=2) + "\n",
                                                         encoding="utf-8")
    return metadata
