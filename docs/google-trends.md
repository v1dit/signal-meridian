# Importing a Google Trends Explore export

Google [documents CSV export from an Explore chart](https://support.google.com/trends/answer/4365538).
The `trends-import` command reads an interest-over-time CSV downloaded from that
chart. It accepts a header beginning with `Day`, `Week`, `Month`, `Year`, or
`Date`, with ISO dates or ISO weekly ranges. Google does not promise one fixed
CSV column layout, so the importer rejects unrecognized layouts rather than
guessing.

```sh
PYTHONPATH=src python3 -m signal_meridian.cli trends-import \
  --input data/raw/multiTimeline.csv \
  --out data/processed/trends_aapl.csv \
  --symbol AAPL \
  --captured-at 2026-11-18T10:00:00-08:00 \
  --source-timezone America/Los_Angeles
```

Use the actual download time for `--captured-at`. For a comparison export,
select the exact series heading with `--value-column`. The importer converts
date labels to the end of each completed period in the specified IANA time
zone and skips an incomplete current period. It rejects censored values such
as `<1` rather than assigning a made-up number. It writes the standard
observations CSV and a `.metadata.json` sidecar with source and output hashes.

## Point-in-time limitation

[Google says Explore values are rescaled from 0 to 100 for each request](https://developers.google.com/search/blog/2025/07/trends-api),
and its [FAQ describes normalization by time and location](https://support.google.com/trends/answer/4365533).
An old row in a CSV downloaded today was **not necessarily available in that
form on the old date**. The importer therefore sets every row's `available_at`
to the actual capture time. This intentionally prevents a historical export
from masquerading as a point-in-time trading history.

The signal engine also measures freshness from the exported period end,
not the capture timestamp. Capturing an old completed period today makes it
available today, but does not make that measurement current. A single old
export can therefore have no usable decisions under a short freshness limit;
use `coverage` to inspect this before attempting a backtest.

Do not concatenate exports from different windows and treat their 0–100 values
as one comparable series. A valid longitudinal study needs a documented,
consistently scaled provider feed or a carefully designed prospective capture
process. The [Google Trends API alpha](https://developers.google.com/search/apis/trends)
describes consistent scaling, but access and suitability must be verified
before an API adapter is built.

The importer does not download data, guess availability, or create a research
manifest automatically. Follow the [imported-data contract](data-contract.md)
when combining converted observations with market data.

