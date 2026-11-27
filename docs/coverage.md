# Source coverage and missingness

Each ordinary `run` or `demo` report now contains `coverage.csv` and a
coverage section in `summary.json` and the offline dashboard. This shows when
the selected symbol, source, and metric could actually produce a signal.
It does not infer how many posts or searches happened outside the supplied
capture. For sampled Reddit data, "no observation" means no usable row in the
local input, not zero discussion on Reddit.

When there are no usable signals, use the standalone diagnostic. It validates
the same manifest and exchange calendar as `run` but does not require a
backtestable signal:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli coverage \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --history 20 --max-age-days 7 --test-start 2025-01-01
```

Check a saved coverage-only report without the original source files:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli coverage-verify \
  --report reports/generated/coverage
```

If the four imported inputs are still available, replay the diagnostic:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli coverage-verify \
  --report reports/generated/coverage \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json
```

The verifier reads without changing the report. It checks both CSV hashes,
their schemas and time bounds, the coverage classification and all/train/test
totals, and each decision's count and newest measured period against the
normalized observation trace. It also checks `index.html` against its digest
in `coverage.json`; older reports without a digest display `dashboard: unbound`.
A successful check establishes internal consistency of these local artifacts;
it cannot establish that a provider's data or availability timestamps were
authentic.
With all four source paths, it first checks the manifest's exact CSV hashes
and that the saved provenance matches the manifest. It then rebuilds the
diagnostic in temporary storage and compares every saved file byte for byte,
including the source trace and dashboard. This also works for a header-only
observation input. Source replay requires an imported-data report; it cannot
authenticate the provider's timestamp, adjusted-price, or completeness claims.

`coverage-demo` uses deterministic synthetic inputs and needs no credentials.
The standalone command writes `coverage.json`, `coverage.csv`, a normalized
`observations_trace.csv`, and an offline `index.html`. Its JSON sets
`backtest_performed` to false and binds both CSV files and the dashboard by
SHA-256. A header-only observations CSV is valid for this diagnostic and
produces `no_observation` for every executable decision; its report trace is
header-only too. An imported-data run requires an explicit `--test-start` date
and records the source manifest.
The standalone writer checks coverage status, source timing, age, count
progression, and summary totals before creating those files. It also recounts
each decision from the normalized trace, including when no usable signal or
source observation exists.

The ledger covers every market decision close for which a next-close fill and
a later return interval exist. At each decision, it considers only source
values with `available_at` at or before that close. The status is one of:

| Status | Meaning |
| --- | --- |
| `no_observation` | No source row was available yet. |
| `insufficient_history` | At least one row was available, but not more than the configured history length. |
| `stale` | Enough rows were available, but the newest measured period ended more than `max_age_days` before the decision close. |
| `usable` | Enough rows were available and the latest value was fresh enough to score. |

`coverage.csv` records decision and execution timestamps, the exchange-local
execution session date, train/test split, status, number of values available,
and the latest measured period's observed and available timestamps and age
since `observed_at`. A newly captured old row cannot refresh the period's age.
`summary.json`
records status counts and usable share for all, train, and test decisions, plus
a SHA-256 digest of the coverage ledger. An empty split has a null share.
The standalone `coverage.json` stores the same status summary and ledger
digest without any return or strategy metrics.

Coverage includes the history warm-up before the first signal. The return
ledger and benchmark begin at the first usable signal, so their period count
can be smaller than the number of candidate decisions shown here. After that
start, a stale or absent signal moves the strategy to cash at the next
executable close. Report creation checks that every executable coverage
decision from that first usable signal onward has a return row; later cash
periods cannot be omitted. The train/test split is based on the execution
session date, not the source's observed date or its UTC calendar date.
Before writing an ordinary report, the program also recalculates each status
and measured-period age from the ledger's count and source timestamps. It
checks that counts do not decrease, decisions and latest measured periods move
forward consistently, and the all/train/test counts and usable shares match
the decision rows. These checks validate ledger consistency; the report writer
does not independently recount the original provider export.

When an ordinary report includes both coverage and
`observations_trace.csv`, report creation and cross-market comparison also
recount the normalized source rows whose
availability time has passed at each decision. They check both the recorded
count and the newest measured period against that trace. A late-arriving older
period increases the count without replacing the newest period. The trace is
local, hash-bound report evidence; it cannot independently prove the upstream
provider's history.

The ordinary `periods.csv` separately records the observed and available
timestamps of the signal actually used on each return period. Empty signal
timestamps distinguish a missing signal from a real score of zero; both have
`score=0` in the numeric column, but only the real zero can pass a zero
threshold. The report writer checks that the used source was available by the
decision close and that a missing signal holds cash. For every return row, it
also requires a `usable` coverage status exactly when a signal exists, with
matching observed and available timestamps. A later stale period therefore
has no strategy signal and exits an open position under the recorded cost
rule. These checks do not independently verify the provider's original
availability claim.

Coverage is a diagnostic, not a pass/fail threshold. A test result with sparse
or uneven coverage can be misleading even when the timing and arithmetic are
correct. Review capture gaps, mapping, and source representativeness before
interpreting imported-data returns. Synthetic coverage only verifies the
pipeline's behavior.

The [US–India comparison](cross-market.md) also shows source status on its
shared, complete out-of-sample return intervals when both source reports have
coverage ledgers. Its denominator is the matched-window period count, rather
than every candidate decision in an ordinary report.
