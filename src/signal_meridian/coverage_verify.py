"""Read-only verification of saved coverage-only report artifacts."""

import csv
import json
import tempfile
from datetime import date
from pathlib import Path

from .calendar import load_calendar, validate_market_calendar
from .coverage import (COVERAGE_FIELDS, analyze_coverage,
                       validate_coverage_result, write_coverage_diagnostic)
from .io import load_market, load_observations, parse_timestamp
from .observation_trace import audit_coverage_against_trace, load_observation_trace
from .provenance import load_manifest, sha256_file
from .signals import SIGNAL_POLICY, build_spike_signals


def verify_coverage_diagnostic(
    directory: str | Path,
    *,
    market_path: str | Path | None = None,
    observations_path: str | Path | None = None,
    calendar_path: str | Path | None = None,
    manifest_path: str | Path | None = None,
) -> dict:
    """Check saved artifacts, optionally replaying manifest-bound inputs."""
    directory = Path(directory)
    json_path = directory / "coverage.json"
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    config = payload.get("config") if isinstance(payload, dict) else None
    if (not isinstance(config, dict)
            or not all(isinstance(config.get(field), str) and config[field]
                       for field in ("symbol", "source", "metric", "test_start"))
            or config.get("signal_policy") != SIGNAL_POLICY
            or payload.get("backtest_performed") is not False
            or type(payload.get("synthetic")) is not bool
            or (payload["synthetic"] is False
                and not isinstance(payload.get("provenance"), dict))
            or not isinstance(payload.get("definition"), str)
            or not payload["definition"]):
        raise ValueError(f"{json_path}: invalid standalone coverage metadata")
    try:
        test_start = date.fromisoformat(config["test_start"])
    except ValueError as exc:
        raise ValueError(f"{json_path}: invalid test-start date") from exc
    coverage_path = directory / "coverage.csv"
    if (not isinstance(payload.get("ledger_sha256"), str)
            or sha256_file(coverage_path) != payload["ledger_sha256"]):
        raise ValueError(f"{coverage_path}: coverage ledger hash mismatch")
    rows = []
    with coverage_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != list(COVERAGE_FIELDS):
            raise ValueError(f"{coverage_path}: invalid coverage columns")
        for line, row in enumerate(reader, start=2):
            try:
                if None in row or any(row.get(field) is None for field in COVERAGE_FIELDS):
                    raise ValueError("malformed coverage row")
                row["available_observations"] = int(row["available_observations"])
                row["age_days"] = float(row["age_days"]) if row["age_days"] else ""
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{coverage_path}:{line}: {exc}") from exc
            rows.append(row)
    result = {"definition": payload["definition"],
              "summary": payload.get("summary"), "rows": rows}
    validate_coverage_result(result, history=config.get("history"),
                             max_age_days=config.get("max_age_days"),
                             test_start=test_start)
    metadata = payload.get("observation_trace")
    if metadata is None:
        raise ValueError(f"{json_path}: missing observation trace metadata")
    trace = load_observation_trace(
        directory / "observations_trace.csv", metadata,
        source=config["source"], symbol=config["symbol"], metric=config["metric"],
    )
    if parse_timestamp(metadata["through_decision_at"]) != parse_timestamp(rows[-1]["decision_at"]):
        raise ValueError(f"{json_path}: observation trace boundary disagrees with coverage")
    audit_coverage_against_trace(trace, [
        (parse_timestamp(row["decision_at"]), row["available_observations"],
         parse_timestamp(row["latest_observed_at"]) if row["latest_observed_at"] else None,
         parse_timestamp(row["latest_available_at"]) if row["latest_available_at"] else None)
        for row in rows
    ])
    if "dashboard_sha256" in payload:
        dashboard_path = directory / "index.html"
        try:
            actual_hash = sha256_file(dashboard_path)
        except FileNotFoundError as exc:
            raise ValueError(f"{dashboard_path}: dashboard is missing") from exc
        if (not isinstance(payload["dashboard_sha256"], str)
                or actual_hash != payload["dashboard_sha256"]):
            raise ValueError(f"{dashboard_path}: dashboard hash mismatch")
    source_paths = (market_path, observations_path, calendar_path, manifest_path)
    if any(path is not None for path in source_paths) and not all(
            path is not None for path in source_paths):
        raise ValueError("source replay requires market, observations, calendar, and manifest")
    if all(path is not None for path in source_paths):
        if payload["synthetic"]:
            raise ValueError("source replay with a manifest requires an imported-data report")
        manifest = load_manifest(
            manifest_path, market_path=market_path,
            observations_path=observations_path, calendar_path=calendar_path,
        )
        if manifest != payload["provenance"]:
            raise ValueError(f"{directory}: source manifest differs from report provenance")
        bars = load_market(market_path)
        observations = load_observations(observations_path)
        sessions = load_calendar(
            calendar_path, exchange=manifest["calendar"]["exchange"],
            timezone=manifest["calendar"]["timezone"],
        )
        session_dates = validate_market_calendar(bars, sessions, symbol=config["symbol"])
        signals = build_spike_signals(
            bars, observations, symbol=config["symbol"], source=config["source"],
            metric=config["metric"], history=config["history"],
            max_age_days=config["max_age_days"],
        )
        result = analyze_coverage(
            bars, observations, signals, symbol=config["symbol"],
            source=config["source"], metric=config["metric"],
            history=config["history"], max_age_days=config["max_age_days"],
            test_start=test_start, session_dates=session_dates,
        )
        with tempfile.TemporaryDirectory(prefix="signal-meridian-coverage-verify-") as temporary:
            regenerated = write_coverage_diagnostic(
                result, temporary, symbol=config["symbol"], source=config["source"],
                metric=config["metric"], history=config["history"],
                max_age_days=config["max_age_days"], test_start=test_start,
                provenance=manifest, observations=observations,
            )
            for expected in regenerated:
                saved = directory / expected.name
                if not saved.is_file() or sha256_file(saved) != sha256_file(expected):
                    raise ValueError(f"{saved}: saved diagnostic disagrees with source replay")
    return payload
