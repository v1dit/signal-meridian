# Prespecified sensitivity analysis

The `sensitivity` command reports a fixed grid of spike-history lengths,
score thresholds, and trading-cost assumptions. It evaluates every cell on
the same executable return windows, after all requested histories have warmed
up. The grid is sorted and capped at 200 scenarios. No cell is selected as a
winner, and the program does not optimize against the test period.

Choose the symbol, source, metric, grid, and out-of-sample start **before**
examining test returns. Retuning the grid after seeing the output turns the
test set into training data. The command is a descriptive stress check; it is
not a multiple-testing correction or proof of predictive value.
For imported studies, use the
[write-once experiment specification](experiment-spec.md) to bind the candidate
grid and input hashes before running `sensitivity --spec`.

For a pipeline check with deterministic synthetic data:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli sensitivity-demo \
  --histories 10,20,30 --thresholds 0,0.5,1,1.5,2 \
  --costs-bps 0,10,25 --test-start 2024-07-01

PYTHONPATH=src python3 -m signal_meridian.cli sensitivity-verify \
  --report reports/generated/sensitivity
```

For imported data, supply `--market`, `--observations`, `--calendar`, and
`--manifest` as with `run`, plus an explicit `--test-start` exchange session
date. The imported-data path verifies the three file hashes, adjusted-price
declaration, observation availability basis, and session calendar before
evaluation. Example:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli sensitivity \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --histories 10,20,30 --thresholds 0,0.5,1,1.5,2 \
  --costs-bps 0,10,25 --test-start 2025-01-01
```

The output is `sensitivity-grid.csv`, `sensitivity.json`, and an offline
`index.html` dashboard. Each grid row
records train and test period counts, compounded returns, test drawdown,
buy-and-hold return, return gap, exposure, turnover, and charged cost. Every
row uses the same market return windows and benchmark. Costs are charged for
each position change, including a change at the train/test boundary. Positions
are carried from the earlier warm-up portion of each scenario into the common
window; the window truncation does not invent a new flat start. The JSON
records the common window, grid settings, provenance, synthetic flag, and a
SHA-256 digest binding it to the grid CSV. It also binds the rendered dashboard
by SHA-256.
`sensitivity-verify` reads these saved files without changing them. It checks
the CSV and dashboard digests, the complete candidate grid, shared train/test
period counts and benchmark, return-gap and turnover-cost arithmetic, and
breadth counts. Older reports without a dashboard digest display
`dashboard: unbound`. The saved grid contains aggregate metrics rather than
per-period returns, so this audit cannot independently recompute each total
return or drawdown without the original inputs.
When the original imported inputs are available, pass all four files to replay
the full grid from the manifest-bound data:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli sensitivity-verify \
  --report reports/generated/sensitivity \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json
```

Source replay verifies the manifest's exact CSV hashes and independently
recomputes every scenario's common window, train and test metrics, benchmark,
and breadth counts. It cannot authenticate provider claims or establish that
the candidate grid was fixed before outcomes were inspected. All four files
are required; synthetic reports have no imported manifest to replay.
When an imported spec is provided, the JSON also records the exact spec file
digest and contents. A missing spec is represented as null; the local spec
timestamp by itself cannot prove advance registration.

The dashboard displays every history–threshold combination in a separate
panel for each cost assumption. Color encodes the compounded test-return gap
versus the common market benchmark in percentage points, using one symmetric
scale across all panels. Each cell also prints its numeric gap. The full table
below includes training and test returns, exposure, turnover, drawdown, and
cost. It preserves candidate order and highlights no test winner. Its audit
panel shows provider retrieval times, the optional experiment-spec digest, and
the exact grid CSV digest.

The JSON and dashboard also include a grid-breadth diagnostic: at each tested
cost, they count unique history–threshold rules above, equal to, and below the
same market benchmark, plus counts that remain above or below at every tested
cost. This makes a single favorable cell harder to mistake for the entire
result. Rules share a source and return windows, so these are correlated counts,
not independent trials, p-values, or a multiple-testing correction. A strategy
can beat a falling benchmark by holding cash without proving that attention
predicts returns.

Synthetic output demonstrates the mechanics only. A real-data interpretation
also needs representative source coverage, source licensing, timestamp
evidence, adjusted prices, and a split that was held back before analysis.
