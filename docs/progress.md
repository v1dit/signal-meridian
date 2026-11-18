# Development handoff

## Implemented so far

- Strict market and alternative-data CSV schemas with explicit UTC availability times.
- Historical-only search or mention spike scores for one symbol and one metric.
- Next-close execution, next-period returns, position-change costs, and train/test metrics.
- Deterministic synthetic Google Trends and Reddit fixtures.
- JSON, CSV, and offline HTML reports.
- Unit and end-to-end tests run with Python 3.14.
- Imported-data provenance manifest with SHA-256 binding, price-basis and
  availability-basis checks, plus CLI/report integration.
- Google Trends Explore CSV importer that records the actual capture time,
  skips incomplete periods, rejects censored values, and preserves hashes.
- Offline Reddit JSONL importer for explicit company aliases and sampled daily
  mention counts, with duplicate handling and capture-aware availability.

## Next valuable work

1. Handle market-specific trading calendars and timezone-aware US/India comparisons.
2. Add walk-forward evaluation, sensitivity analyses, and stronger baselines.
3. Add live provider adapters only after checking current APIs, terms, credentials, and rate limits.
4. Add AWS infrastructure only after an account, region, and cost budget are provided.
5. Verify the exact Vibe-Trading upstream before proposing patches.

The current sample is synthetic. Generated data and reports are intentionally excluded from Git. Any research result on real data needs source provenance, adjusted prices, survivorship checks, and an immutable test split.
