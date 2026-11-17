# Indicator Lab

Indicator Lab is a research workspace for testing whether search interest and online discussion contain useful stock-market signals. The first implementation focuses on a point-in-time, reproducible backtest using local CSV data. It does not claim that any strategy is profitable.

The research workflow is:

1. Collect Google Trends, Reddit, and market data with recorded source and availability times.
2. Validate and align observations with market sessions.
3. Construct transparent, historical-only indicators.
4. Backtest with an execution lag, costs, and an out-of-sample split.
5. Produce a machine-readable report and a local HTML dashboard.

The project overview supplied on November 17, 2026 describes a conceptual DS3 architecture. It does not confirm current team assignments, data access, or an upstream Vibe-Trading repository. This repository implements an independent research foundation until those details are verified.

## Development

Python 3.11 or newer is required. The core pipeline uses only the standard library.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m unittest discover -s tests
```

See [the research plan](docs/research-plan.md) for methodology and upcoming work.

