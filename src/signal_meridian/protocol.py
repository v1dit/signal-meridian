"""Auditable, content-bound settings for imported research analyses."""

import json
from datetime import date, datetime, timezone
from math import isfinite
from pathlib import Path

from .baselines import MOMENTUM_POLICY
from .io import parse_timestamp
from .provenance import load_manifest, sha256_file
from .sensitivity import validated_grid
from .signals import SIGNAL_POLICY
from .walkforward import validated_thresholds


def run_settings(*, symbol: str, source: str, metric: str, history: int,
                 max_age_days: int, threshold: float, cost_bps: float,
                 momentum_lookback: int, test_start: date,
                 control_lag_sessions: int = 5) -> dict:
    if not symbol.strip() or not source.strip() or not metric.strip():
        raise ValueError("symbol, source, and metric must be nonempty")
    if history < 2 or max_age_days < 0 or momentum_lookback < 1 or control_lag_sessions < 1:
        raise ValueError("invalid history, freshness limit, momentum lookback, or control lag")
    if not isfinite(threshold) or not isfinite(cost_bps) or cost_bps < 0:
        raise ValueError("threshold and cost must be finite; cost must be nonnegative")
    return {"signal_policy": SIGNAL_POLICY, "momentum_policy": MOMENTUM_POLICY,
            "symbol": symbol.upper(), "source": source.lower(),
            "metric": metric.lower(), "history": history,
            "max_age_days": max_age_days, "threshold": threshold,
            "cost_bps": cost_bps, "momentum_lookback": momentum_lookback,
            "control_lag_sessions": control_lag_sessions,
            "test_start": test_start.isoformat()}


def sensitivity_settings(*, symbol: str, source: str, metric: str,
                         histories: list[int], thresholds: list[float],
                         costs_bps: list[float], max_age_days: int,
                         test_start: date) -> dict:
    if not symbol.strip() or not source.strip() or not metric.strip():
        raise ValueError("symbol, source, and metric must be nonempty")
    if max_age_days < 0:
        raise ValueError("max_age_days must be nonnegative")
    histories, thresholds, costs_bps = validated_grid(histories, thresholds, costs_bps)
    return {"signal_policy": SIGNAL_POLICY,
            "symbol": symbol.upper(), "source": source.lower(),
            "metric": metric.lower(), "histories": histories,
            "thresholds": thresholds, "costs_bps": costs_bps,
            "max_age_days": max_age_days, "test_start": test_start.isoformat()}


def walk_forward_settings(*, symbol: str, source: str, metric: str,
                          history: int, max_age_days: int,
                          thresholds: list[float], initial_train_periods: int,
                          test_periods_per_fold: int, cost_bps: float) -> dict:
    if not symbol.strip() or not source.strip() or not metric.strip():
        raise ValueError("symbol, source, and metric must be nonempty")
    if history < 2 or max_age_days < 0:
        raise ValueError("invalid history or freshness limit")
    if initial_train_periods < 2 or test_periods_per_fold < 1:
        raise ValueError("initial_train_periods must be >=2 and test_periods_per_fold >=1")
    if not isfinite(cost_bps) or cost_bps < 0:
        raise ValueError("cost_bps must be finite and nonnegative")
    return {"signal_policy": SIGNAL_POLICY,
            "symbol": symbol.upper(), "source": source.lower(),
            "metric": metric.lower(), "history": history,
            "max_age_days": max_age_days,
            "thresholds": validated_thresholds(thresholds),
            "initial_train_periods": initial_train_periods,
            "test_periods_per_fold": test_periods_per_fold,
            "cost_bps": cost_bps}


def _input_hashes(*, market_path: str | Path, observations_path: str | Path,
                  calendar_path: str | Path, manifest_path: str | Path) -> dict:
    return {"market_sha256": sha256_file(market_path),
            "observations_sha256": sha256_file(observations_path),
            "calendar_sha256": sha256_file(calendar_path),
            "manifest_sha256": sha256_file(manifest_path)}


def _create_spec(destination: str | Path, *, analysis: str,
                 market_path: str | Path, observations_path: str | Path,
                 calendar_path: str | Path, manifest_path: str | Path,
                 settings: dict) -> Path:
    """Write once; the command does not calculate or inspect outcome returns."""
    load_manifest(manifest_path, market_path=market_path,
                  observations_path=observations_path, calendar_path=calendar_path)
    payload = {"schema_version": 1, "analysis": analysis,
               "created_at": datetime.now(timezone.utc).isoformat(),
               "inputs": _input_hashes(market_path=market_path,
                                        observations_path=observations_path,
                                        calendar_path=calendar_path,
                                        manifest_path=manifest_path),
               "settings": settings}
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return destination


def _verify_spec(path: str | Path, *, analysis: str,
                 market_path: str | Path, observations_path: str | Path,
                 calendar_path: str | Path, manifest_path: str | Path,
                 settings: dict) -> dict:
    """Reject changed inputs or settings before any backtest is calculated."""
    path = Path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid experiment spec JSON: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != 1 or payload.get("analysis") != analysis:
        raise ValueError(f"experiment spec must be a schema-version-1 {analysis} spec")
    created_at = payload.get("created_at")
    if not isinstance(created_at, str):
        raise ValueError("experiment spec needs created_at with a UTC offset")
    parse_timestamp(created_at)
    expected_inputs = _input_hashes(market_path=market_path,
                                    observations_path=observations_path,
                                    calendar_path=calendar_path,
                                    manifest_path=manifest_path)
    if payload.get("inputs") != expected_inputs:
        raise ValueError("experiment spec input hashes do not match supplied files")
    if payload.get("settings") != settings:
        raise ValueError(f"experiment spec settings do not match {analysis} settings")
    return {"sha256": sha256_file(path), "payload": payload}


def create_run_spec(destination: str | Path, *, market_path: str | Path,
                    observations_path: str | Path, calendar_path: str | Path,
                    manifest_path: str | Path, settings: dict) -> Path:
    return _create_spec(destination, analysis="run", market_path=market_path,
                        observations_path=observations_path, calendar_path=calendar_path,
                        manifest_path=manifest_path, settings=settings)


def verify_run_spec(path: str | Path, *, market_path: str | Path,
                    observations_path: str | Path, calendar_path: str | Path,
                    manifest_path: str | Path, settings: dict) -> dict:
    return _verify_spec(path, analysis="run", market_path=market_path,
                        observations_path=observations_path, calendar_path=calendar_path,
                        manifest_path=manifest_path, settings=settings)


def create_sensitivity_spec(destination: str | Path, *, market_path: str | Path,
                            observations_path: str | Path, calendar_path: str | Path,
                            manifest_path: str | Path, settings: dict) -> Path:
    return _create_spec(destination, analysis="sensitivity", market_path=market_path,
                        observations_path=observations_path, calendar_path=calendar_path,
                        manifest_path=manifest_path, settings=settings)


def verify_sensitivity_spec(path: str | Path, *, market_path: str | Path,
                            observations_path: str | Path, calendar_path: str | Path,
                            manifest_path: str | Path, settings: dict) -> dict:
    return _verify_spec(path, analysis="sensitivity", market_path=market_path,
                        observations_path=observations_path, calendar_path=calendar_path,
                        manifest_path=manifest_path, settings=settings)


def create_walk_forward_spec(destination: str | Path, *, market_path: str | Path,
                             observations_path: str | Path, calendar_path: str | Path,
                             manifest_path: str | Path, settings: dict) -> Path:
    return _create_spec(destination, analysis="walk-forward", market_path=market_path,
                        observations_path=observations_path, calendar_path=calendar_path,
                        manifest_path=manifest_path, settings=settings)


def verify_walk_forward_spec(path: str | Path, *, market_path: str | Path,
                             observations_path: str | Path, calendar_path: str | Path,
                             manifest_path: str | Path, settings: dict) -> dict:
    return _verify_spec(path, analysis="walk-forward", market_path=market_path,
                        observations_path=observations_path, calendar_path=calendar_path,
                        manifest_path=manifest_path, settings=settings)
