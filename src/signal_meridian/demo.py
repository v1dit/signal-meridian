"""Deterministic synthetic inputs for exercising the full pipeline."""

import csv
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path


def write_demo_data(directory: str | Path, sessions: int = 180) -> tuple[Path, Path]:
    if sessions < 40:
        raise ValueError("demo needs at least 40 sessions")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    market_path = directory / "market.csv"
    observations_path = directory / "observations.csv"
    rng = random.Random(47)
    day = datetime(2024, 1, 2, tzinfo=timezone.utc)
    price = 100.0
    market_rows = []
    observation_rows = []
    for index in range(sessions):
        while day.weekday() >= 5:
            day += timedelta(days=1)
        price *= 1.0 + rng.gauss(0.0002, 0.013)
        close_at = day.replace(hour=21)
        market_rows.append({"symbol": "DEMO", "close_at": close_at.isoformat(),
                            "close": f"{price:.6f}"})
        search = min(100, max(0, 50 + rng.gauss(0, 14) + (32 if index % 37 == 0 else 0)))
        reddit = max(0, int(45 + rng.gauss(0, 17) + (80 if index % 29 == 0 else 0)))
        for source, metric, value in (("trends", "search_interest", search),
                                      ("reddit", "mention_count", reddit)):
            observation_rows.append({
                "source": source, "symbol": "DEMO", "metric": metric,
                "observed_at": day.replace(hour=0).isoformat(),
                "available_at": day.replace(hour=18).isoformat(),
                "value": f"{value:.6f}",
            })
        day += timedelta(days=1)
    with market_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["symbol", "close_at", "close"])
        writer.writeheader()
        writer.writerows(market_rows)
    with observations_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["source", "symbol", "metric",
                                                      "observed_at", "available_at", "value"])
        writer.writeheader()
        writer.writerows(observation_rows)
    return market_path, observations_path

