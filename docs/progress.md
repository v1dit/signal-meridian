# Development handoff

## Implemented in the first session

- Strict market and alternative-data CSV schemas with explicit UTC availability times.
- Historical-only search or mention spike scores for one symbol and one metric.
- Next-close execution, next-period returns, position-change costs, and train/test metrics.
- Deterministic synthetic Google Trends and Reddit fixtures.
- JSON, CSV, and offline HTML reports.
- Seven unit and end-to-end tests, all passing on Python 3.14.
- Imported-data provenance manifest with SHA-256 binding, price-basis and
  availability-basis checks, plus CLI/report integration and ten passing tests.
- Google Trends Explore CSV importer that records the actual capture time,
  skips incomplete periods, rejects censored values, and preserves hashes.

## Next valuable work

1. Add Reddit export ingestion with unambiguous company mapping and published/available timestamps.
2. Handle market-specific trading calendars and timezone-aware US/India comparisons.
3. Add walk-forward evaluation, sensitivity analyses, and stronger baselines.
4. Add live provider adapters only after checking current APIs, terms, credentials, and rate limits.
5. Add AWS infrastructure only after an account, region, and cost budget are provided.
6. Verify the exact Vibe-Trading upstream before proposing patches.

The current sample is synthetic. Generated data and reports are intentionally excluded from Git. Any research result on real data needs source provenance, adjusted prices, survivorship checks, and an immutable test split.
