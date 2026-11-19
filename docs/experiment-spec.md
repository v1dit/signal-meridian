# Experiment specification for an imported run

`spec-create` records the exact input file hashes and ordinary `run` settings
without computing signals or returns. It writes a versioned JSON file once
and refuses to overwrite an existing file. Make this record before inspecting
test outcomes, then preserve it in a timestamped project history or another
independent record. The local `created_at` field and SHA-256 digest alone
cannot prove when anyone first looked at the data.

```sh
PYTHONPATH=src python3 -m indicator_lab.cli spec-create \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --history 20 --max-age-days 7 --threshold 1 \
  --cost-bps 10 --momentum-lookback 5 --test-start 2025-01-01 \
  --spec-out experiments/aapl-trends-001.json
```

The command checks the provenance manifest and stores SHA-256 digests of the
market, observations, calendar, and manifest files. Its settings include the
symbol, source, metric, signal history, freshness limit, threshold, position
change cost, momentum baseline lookback, and first test session date.

Use the same values and the saved spec when running the imported analysis:

```sh
PYTHONPATH=src python3 -m indicator_lab.cli run \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --history 20 --max-age-days 7 --threshold 1 \
  --cost-bps 10 --momentum-lookback 5 --test-start 2025-01-01 \
  --spec experiments/aapl-trends-001.json
```

Before calculating results, `run` rejects changed source bytes, changed
manifest bytes, or changed settings. `summary.json` records the full spec and
the SHA-256 digest of the exact spec file; the dashboard shows the digest and
recorded creation time. Imported runs without `--spec` remain possible for
exploration and are explicitly marked as lacking an attached spec. A spec is
an audit aid, not proof of point-in-time source validity, absence of earlier
experiments, or statistical significance.

The current spec workflow applies to ordinary single-rule `run` reports.
Sensitivity and walk-forward studies still need their candidate grids and
fold choices recorded separately before inspecting their test outputs.
