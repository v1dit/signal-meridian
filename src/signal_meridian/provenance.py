"""Dataset provenance and content-integrity checks for imported research data."""

import hashlib
import json
from pathlib import Path

from .io import load_market, load_observations, parse_timestamp


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _required_text(section: dict, key: str, label: str) -> str:
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}.{key} must be a nonempty string")
    return value.strip()


def load_manifest(path: str | Path, *, market_path: str | Path,
                  observations_path: str | Path, calendar_path: str | Path) -> dict:
    """Validate a provenance manifest and bind it to the exact CSV bytes used."""
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid manifest JSON: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 2:
        raise ValueError("manifest.schema_version must be 2; add a verified exchange calendar")
    for label, file_path in (("market", market_path), ("observations", observations_path),
                             ("calendar", calendar_path)):
        section = manifest.get(label)
        if not isinstance(section, dict):
            raise ValueError(f"manifest.{label} must be an object")
        for field in ("provider", "retrieved_at", "license_or_terms", "sha256"):
            _required_text(section, field, label)
        parse_timestamp(section["retrieved_at"])
        expected = section["sha256"].lower()
        if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
            raise ValueError(f"{label}.sha256 must be a 64-character hex digest")
        if sha256_file(file_path) != expected:
            raise ValueError(f"{label} CSV SHA-256 does not match manifest")
    market = manifest["market"]
    observations = manifest["observations"]
    calendar = manifest["calendar"]
    for field in ("exchange", "currency", "price_basis"):
        _required_text(market, field, "market")
    if market["price_basis"] != "adjusted_close":
        raise ValueError("market.price_basis must be adjusted_close for a research report")
    for field in ("exchange", "timezone"):
        _required_text(calendar, field, "calendar")
    if calendar["exchange"] != market["exchange"]:
        raise ValueError("calendar.exchange must match market.exchange")
    basis = _required_text(observations, "availability_basis", "observations")
    if basis not in {"provider_timestamp", "captured_at"}:
        raise ValueError("observations.availability_basis must be provider_timestamp or captured_at")
    market_retrieved = parse_timestamp(market["retrieved_at"])
    if any(bar.close_at > market_retrieved for bar in load_market(market_path)):
        raise ValueError("market.retrieved_at precedes a market close in the CSV")
    observations_retrieved = parse_timestamp(observations["retrieved_at"])
    if any(item.available_at > observations_retrieved
           for item in load_observations(observations_path)):
        raise ValueError("observations.retrieved_at precedes a value's available_at")
    return manifest
