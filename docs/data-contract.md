# Imported-data contract

The `run` command needs two CSV files and a JSON manifest. Keep provider exports
and their manifest under `data/raw/` so private or licensed data is not pushed
to Git.

## Market CSV

Columns: `symbol,close_at,close`. One row per symbol and market close. All
timestamps need an ISO 8601 UTC offset. `close` must be a positive, finite,
corporate-action-adjusted close. The market calendar and exchange are declared
in the manifest. The current engine does not independently validate holiday
calendars or the provider's adjustment method.

## Observation CSV

Columns: `source,symbol,metric,observed_at,available_at,value`.

- `observed_at` is when the activity occurred or the measurement period ended.
- `available_at` is the earliest time that *this exact value* was available to
  the strategy. It cannot precede `observed_at`.
- `value` must be finite. The engine currently scores one numeric metric at a
  time for one symbol.

Historical Google Trends exports can be normalized over the requested window,
so exporting a series today does not establish that each historical value was
available in that form on its historical date. Unless the provider documents a
publication time for each value, use the time it was actually captured for
`available_at`. A one-time historical export alone is insufficient for a
credible historical alternative-data backtest.

## Manifest

Compute the exact CSV hashes with `shasum -a 256 data/raw/market.csv` and
`shasum -a 256 data/raw/observations.csv`, then replace the example digests.

```json
{
  "schema_version": 1,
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
  }
}
```

`availability_basis` is `provider_timestamp` when the provider documents when
each value was published, or `captured_at` when values were recorded by your
own collector. Guessed timestamps are rejected. The manifest records claims
about provenance; SHA-256 verifies that the source files have not changed
since those claims were written.

