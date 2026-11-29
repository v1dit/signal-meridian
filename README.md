# Signal Meridian

Signal Meridian is a research workspace for testing whether search interest and online discussion contain useful stock-market signals. The first implementation focuses on a point-in-time, reproducible backtest using local CSV data. It does not claim that any strategy is profitable.

**Status:** This is a research prototype. Demo outputs use synthetic data and
are not evidence of market predictability. Live data collection, AWS deployment,
and Vibe-Trading integration remain future work.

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

Generate a synthetic example and open the report locally:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli demo
PYTHONPATH=src python3 -m signal_meridian.cli report-verify --report reports/generated
open reports/generated/index.html
```

`report-verify` checks a saved ordinary report's hash-bound return, coverage,
market-close, and normalized observation ledgers when present. It recomputes
the strategy, available baselines, summary metrics, and position activity. It
reads without changing the report or requiring the original source files. It
also checks the HTML dashboard against its digest in `summary.json`; older
reports without that digest display `dashboard: unbound`. This audit checks
internal consistency, not whether a provider supplied authentic data or
timestamps. If the original imported files are available, supply all four
source paths to replay the report from manifest-bound inputs in a temporary
directory. Source replay still cannot authenticate the provider's claims.

Run on your own exports:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli run \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv \
  --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --test-start 2025-01-01

PYTHONPATH=src python3 -m signal_meridian.cli report-verify \
  --report reports/generated \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json
```

`market.csv` needs `symbol,close_at,close`. `observations.csv` needs
`source,symbol,metric,observed_at,available_at,value`. Times must be ISO 8601
with a UTC offset. `available_at` is when the value could first be used, not
merely the date it describes. Prices should be adjusted for corporate actions
before running a serious study. The initial engine handles one symbol and one
source metric per run. Signal freshness is measured from the observed period,
while availability controls when its value may first be used.

Imported-data runs require a [provenance manifest](docs/data-contract.md) and
an [exchange session calendar](docs/calendar.md) that name the providers,
record how availability was determined, declare adjusted prices, and bind all
three CSV files by SHA-256. The program checks the declaration
and hashes; it cannot independently prove a provider's adjustment or timestamp
claims.

For a Google Trends Explore CSV, use the conservative
[Trends importer](docs/google-trends.md). It records the actual capture time as
the availability time for every exported value.

For authorized, timestamped Reddit JSONL captures, use the
[Reddit importer](docs/reddit.md) to produce daily mention counts with explicit
company aliases and capture-aware availability.

To compare the same fixed rule across US and Indian reports, use the
[cross-market comparison workflow](docs/cross-market.md). It computes a shared
out-of-sample window while preserving each exchange's own sessions and currency,
and compares source coverage, price momentum, delayed attention, and position
activity when both reports include those diagnostics.

For repeated past-only threshold selection, use the
[walk-forward workflow](docs/walk-forward.md). The synthetic demo runs without
credentials; imported-data runs use the same manifest and calendar checks.
Both produce an offline fold dashboard alongside JSON and CSV ledgers.

Ordinary reports also include [price momentum and a delayed-attention temporal
check](docs/baselines.md) on the same return windows and a buy-and-hold
benchmark. The delayed check is diagnostic, not a formal null test. Reports
also show each rule's long exposure, position changes, and charged costs by
train and test split.

Use the [sensitivity workflow](docs/sensitivity.md) to report a prespecified
grid of signal history, threshold, and trading costs over matched train and
test return windows. It reports every scenario without choosing a test winner.
The offline sensitivity dashboard shows the complete grid on a shared color
scale, with the full CSV ledger and a descriptive count of rules above and
below the common benchmark alongside it.

Ordinary reports include [source coverage diagnostics](docs/coverage.md) for
every executable decision, including signal warm-up and stale-data periods.
Use `coverage` when an imported source has no usable signal and a backtest
cannot run. The [return ledger](docs/data-contract.md) records the observed and
available times of the signal used for each strategy decision. CLI reports
also save a hash-bound trace of the selected normalized observations visible
by the final decision for later source-level audits.

For imported single-rule, sensitivity, and walk-forward analyses, create an
[experiment specification](docs/experiment-spec.md) before reviewing test
outcomes. Pass it to `run --spec`, `sensitivity --spec`, or
`walk-forward --spec` to check source hashes and settings.

See [the research plan](docs/research-plan.md) for methodology and upcoming work.

Use the [research report template](docs/research-report-template.md) to write up
an imported-data study without treating synthetic examples as market evidence.

## License

MIT. See [LICENSE](LICENSE).

