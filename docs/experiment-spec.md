# Experiment specifications for imported analyses

`spec-create` records the exact input file hashes and ordinary `run` settings
without computing signals or returns. It writes a versioned JSON file once
and refuses to overwrite an existing file. Make this record before inspecting
test outcomes, then preserve it in a timestamped project history or another
independent record. The local `created_at` field and SHA-256 digest alone
cannot prove when anyone first looked at the data.

```sh
PYTHONPATH=src python3 -m signal_meridian.cli spec-create \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --history 20 --max-age-days 7 --threshold 1 \
  --cost-bps 10 --momentum-lookback 5 --control-lag-sessions 5 \
  --test-start 2025-01-01 \
  --spec-out experiments/aapl-trends-001.json
```

The command checks the provenance manifest and stores SHA-256 digests of the
market, observations, calendar, and manifest files. Its settings include the
symbol, source, metric, signal history, freshness limit, threshold, position
change cost, momentum baseline lookback and policy, delayed-attention control
lag, first test session date, and signal policy identifier. The current signal
policy uses the newest available measured period and measures freshness from
its `observed_at` timestamp. The momentum policy starts in cash on the first
matched return period. A spec created under an older signal or momentum
policy, or without the control lag, will fail verification and needs a new
research plan before another test evaluation.

Use the same values and the saved spec when running the imported analysis:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli run \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --history 20 --max-age-days 7 --threshold 1 \
  --cost-bps 10 --momentum-lookback 5 --control-lag-sessions 5 \
  --test-start 2025-01-01 \
  --spec experiments/aapl-trends-001.json
```

Before calculating results, `run` rejects changed source bytes, changed
manifest bytes, or changed settings. `summary.json` records the full spec and
the SHA-256 digest of the exact spec file; the dashboard shows the digest and
recorded creation time. Imported runs without `--spec` remain possible for
exploration and are explicitly marked as lacking an attached spec. A spec is
an audit aid, not proof of point-in-time source validity, absence of earlier
experiments, or statistical significance.

For a sensitivity study, use `sensitivity-spec-create` to record the complete
grid and test split before viewing any grid results:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli sensitivity-spec-create \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --histories 10,20,30 --thresholds 0,0.5,1,1.5,2 \
  --costs-bps 0,10,25 --max-age-days 7 --test-start 2025-01-01 \
  --spec-out experiments/aapl-trends-sensitivity-001.json
```

Pass the same source files, rule identity, grid, freshness limit, and split to
`sensitivity --spec experiments/aapl-trends-sensitivity-001.json`. The grid
lists are sorted before writing and verification, so their command-line order
does not matter; changing any candidate or cost assumption does. The spec
file is write-once, and `sensitivity.json` records its exact digest and
contents. A sensitivity report still evaluates every cell and selects no
test winner.

For a walk-forward study, record the complete threshold grid and fold plan
before reviewing any test folds:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli walk-forward-spec-create \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --history 20 --max-age-days 7 --thresholds 0,0.5,1,1.5,2 \
  --initial-train-periods 60 --test-periods-per-fold 20 --cost-bps 10 \
  --spec-out experiments/aapl-trends-walk-forward-001.json
```

Pass the same inputs and settings to `walk-forward` with
`--spec experiments/aapl-trends-walk-forward-001.json`. Candidate order is
canonicalized, so `1,0` and `0,1` describe the same grid. A changed candidate,
training length, test block length, cost, signal setting, or source file is
rejected before results are calculated. `walk-forward.json` records the full
spec and SHA-256 digest of the exact spec bytes. Imported walk-forward reports
without an attached spec are possible for exploration and record `null` in
`experiment_spec`.
