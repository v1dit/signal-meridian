# Research plan

## Research question

Do Google Trends or Reddit attention signals predict stock returns on genuinely unseen dates after timing constraints and trading costs?

## Initial contract

- Each alternative-data observation records both when it describes activity (`observed_at`) and when a researcher could have used it (`available_at`).
- A signal may use only observations whose `available_at` is no later than the decision time.
- Record the selected signal's observed and availability times on each return
  row; an absent signal must remain distinct from a real zero score.
- Among available observations, select the newest measured period by
  `observed_at`; measure freshness from that period end, not its capture time.
- A daily decision executes at a later market close. This deliberately conservative lag avoids assuming access to a same-close fill.
- The test period is selected before inspecting its performance.
- Record the planned rule, split, and input hashes before inspecting test
  outcomes; a local file timestamp alone is not evidence of prior commitment.
- Compare a signal strategy with a buy-and-hold benchmark over the same executable return periods.
- Prespecify a fixed delayed-attention temporal check and price-momentum
  baseline on those periods; neither establishes statistical significance.
- Report how many periods each rule is long and how many transitions and
  cost charges produce its net return, keeping position state across splits.
- Keep raw provider exports outside Git. Record provenance and licensing in a manifest when importing real data.

## Phases

1. Local CSV schema, validation, deterministic fixture, and point-in-time backtest.
2. Signal diagnostics, out-of-sample reports, and dashboard.
3. Verified provider adapters for Google Trends, Reddit, and market prices.
4. Reproducible storage and scheduled cloud jobs, after AWS account and cost constraints are known.
5. US–India comparisons, with explicit market calendars, currencies, and source coverage.

Live collection, AWS deployment, and a Vibe-Trading pull request depend on credentials or a confirmed upstream repository and are not represented as complete by the local prototype.

