# Imported-data contract

The `run` command needs three CSV files and a JSON manifest. Keep provider exports
and their manifest under `data/raw/` so private or licensed data is not pushed
to Git.

## Market CSV

Columns: `symbol,close_at,close`. One row per symbol and market close. All
timestamps need an ISO 8601 UTC offset. `close` must be a positive, finite,
corporate-action-adjusted close. The market calendar and exchange are declared
in the manifest. The engine checks bars against a supplied
[session calendar](calendar.md); it cannot independently prove that calendar
or the provider's price adjustment is correct.

## Calendar CSV

Columns: `exchange,session_date,close_at`. One row per exchange trading
session, sorted by local session date. The calendar's exchange and IANA time
zone are declared in the manifest. Every market bar must have an exact calendar
close, and every scheduled session between the first and last bar must have a
bar. Source the calendar from a trusted provider; weekdays alone do not
capture holidays or half days.

## Observation CSV

Columns: `source,symbol,metric,observed_at,available_at,value`.

- `observed_at` is when the activity occurred or the measurement period ended.
- `available_at` is the earliest time that *this exact value* was available to
  the strategy. It cannot precede `observed_at`.
- `value` must be finite. The engine currently scores one numeric metric at a
  time for one symbol.

At each decision, `available_at` decides which rows may enter the calculation.
Among those rows, `observed_at` orders measured periods: the newest measured
period is scored against preceding measured periods. A delayed older row may
enter the historical baseline after it arrives, but cannot become the current
value. `max_age_days` measures time since that current period's `observed_at`,
so downloading an old period today does not make it fresh. Repeated rows for
the same source, symbol, metric, and observed period are rejected; revisions
need a separately designed vintage-aware data contract.

Ordinary CLI reports save `observations_trace.csv` with the same six normalized
columns for the selected symbol, source, and metric. It includes rows whose
`available_at` is no later than the final report decision, ordered by
availability time. `summary.json` records its SHA-256 digest, row count, and
time bounds. Cross-market comparison checks that file and its metadata before
loading a source report. The trace retains delayed backfills with their real
availability times, so an old measured period cannot appear in an earlier
decision. It is a report-local copy of normalized source values, not proof
that the provider's original timestamps or values were correct. Ordinary
report writing and cross-market comparison now recount visible observations
and identify the latest measured period at each coverage decision from this
trace. They also recompute each recorded signal score, source period, and
long-or-cash decision from the values visible at that decision. A missing
signal remains distinct from a real zero score. This verifies the report
against its local trace, not against an independently retrieved provider feed.
Standalone coverage-only CLI reports use the same trace format in
`coverage.json`; zero visible observations produce a hash-bound header-only
trace with a recorded count of zero.
Keep report outputs with licensed source data out of Git; `reports/` is ignored.

Historical Google Trends exports can be normalized over the requested window,
so exporting a series today does not establish that each historical value was
available in that form on its historical date. Unless the provider documents a
publication time for each value, use the time it was actually captured for
`available_at`. A one-time historical export alone is insufficient for a
credible historical alternative-data backtest.

## Manifest

Compute the exact CSV hashes with `shasum -a 256` for each of the market,
observations, and calendar files, then replace the example digests. Manifest
schema version 2 adds the required verified calendar; version 1 manifests need
to be updated before an imported-data run.

```json
{
  "schema_version": 2,
  "market": {
    "provider": "Documented market data provider",
    "retrieved_at": "2026-11-17T20:00:00Z",
    "license_or_terms": "Your applicable data agreement",
    "sha256": "REPLACE_WITH_64_HEX_CHARACTERS",
    "exchange": "XNYS",
    "currency": "USD",
    "price_basis": "adjusted_close"
  },
  "observations": {
    "provider": "Documented alternative-data provider",
    "retrieved_at": "2026-11-17T20:00:00Z",
    "license_or_terms": "Your applicable data agreement",
    "sha256": "REPLACE_WITH_64_HEX_CHARACTERS",
    "availability_basis": "captured_at"
  },
  "calendar": {
    "provider": "Documented exchange session schedule",
    "retrieved_at": "2026-11-17T20:00:00Z",
    "license_or_terms": "Your applicable data agreement",
    "sha256": "REPLACE_WITH_64_HEX_CHARACTERS",
    "exchange": "XNYS",
    "timezone": "America/New_York"
  }
}
```

`availability_basis` is `provider_timestamp` when the provider documents when
each value was published, or `captured_at` when values were recorded by your
own collector. Guessed timestamps are rejected. The manifest records claims
about provenance; SHA-256 verifies that the source files have not changed
since those claims were written. `market.retrieved_at` must be no earlier than
every contained market close, and `observations.retrieved_at` must be no earlier
than every contained `available_at`. These checks catch impossible manifest
chronology; they do not authenticate the stated retrieval or release times.

## Return ledger

An ordinary report writes `periods.csv`, with its SHA-256 digest in
`summary.json`. The same summary binds the generated `index.html` dashboard
by SHA-256, so `report-verify` detects a replaced or stale page. Older reports
without this digest can still have their machine-readable ledgers audited, but
the verifier labels their dashboard `unbound`. The digest checks local file
consistency; it does not authenticate the data provider or prove when the
report was created. With all four imported source paths, `report-verify` also
checks the manifest's exact CSV hashes and rebuilds the report in a temporary
directory, comparing its saved artifacts byte for byte. This does not
authenticate the provider's claims or establish when outcomes were first
examined. Each strategy return row records the signal's measured-period
`signal_observed_at` and first usable `signal_available_at`. Both are empty
when the decision has no usable signal. In that case `score` is a zero
placeholder and the strategy holds cash, even when the rule threshold is zero.
A real zero score has populated source timestamps and can open a position at
a zero threshold. The writer checks the source times, threshold decision,
position-change cost, and gross and net return against the same executable
benchmark interval before saving a report.
Returns below −100% are rejected because the long-or-cash, unlevered equity
model cannot fund such a loss or continue compounding from negative capital.

Each row also records `execution_close` and `period_end_close`, the adjusted
market prices at the two closes that bound its return. The benchmark return
must equal `period_end_close / execution_close - 1`, and a period's ending
close must be the next period's execution close. This checks the final
interval's arithmetic without needing a following return row. It does not
independently establish that the supplied price history was adjusted or
available from the named provider at that time.
When price momentum is included, the report also writes `market_closes.csv`
with `symbol,close_at,close`, starting up to the configured lookback before
the first return decision and ending at the final period close. Its digest,
row count, boundary timestamps, and lookback appear in `summary.json`.
The writer checks the trace against the return rows and momentum inputs;
comparison reloads and independently verifies those relationships. Missing
or edited trace bytes require regenerating the source report.
The writer also requires each recorded period end to follow execution and to
be the next row's execution close. Its local period-end session date must be
the next row's execution session date, and the train/test label must follow
the execution session relative to the configured test start. The final
period end has no later return row; its timestamp and local session date must
still follow the execution close and session.

