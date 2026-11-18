# Exchange session calendars

The imported-data backtest requires an explicit market calendar. It does not
infer sessions from weekdays. This matters for exchange holidays, half days,
daylight saving changes, and missing price rows.

The CSV format is:

```csv
exchange,session_date,close_at
XTEST,2026-01-05,2026-01-05T21:00:00Z
XTEST,2026-01-06,2026-01-06T21:00:00Z
```

`session_date` is the date in the exchange's local time zone. `close_at` is
an exact ISO 8601 timestamp with a UTC offset. The corresponding manifest
section identifies the exchange, IANA time zone, calendar provider, terms,
retrieval time, and file SHA-256. A single `run` evaluates one symbol on one
exchange. Use separate manifests and calendars for US and Indian exchanges.

The validator checks that every supplied price bar matches a scheduled close,
that no scheduled session is missing between the first and last price bar, and
that each close falls on its declared local session date. The train/test split
uses that local session date rather than the UTC date. The validator does not
know whether the provider's schedule itself is complete or correct; keep the
source and version in the manifest.
