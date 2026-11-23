# Development handoff

## Implemented so far

- Strict market and alternative-data CSV schemas with explicit UTC availability times.
- Historical-only search or mention spike scores for one symbol and one metric.
- Next-close execution, next-period returns, position-change costs, and train/test metrics.
- Finite-return and capital-loss guards prevent the unlevered model from
  reporting compounded returns after a period below −100%.
- Deterministic synthetic Google Trends and Reddit fixtures.
- JSON, CSV, and offline HTML reports.
- Unit and end-to-end tests run with Python 3.14.
- Imported-data provenance manifest with SHA-256 binding, price-basis and
  availability-basis checks, retrieval-time chronology, and CLI/report
  integration.
- Google Trends Explore CSV importer that records the actual capture time,
  skips incomplete periods, rejects censored values, and preserves hashes.
- Offline Reddit JSONL importer for explicit company aliases and sampled daily
  mention counts, with duplicate identity checks and availability delayed
  until the last capture of any record created that UTC day.
- Exchange session calendar validation for imported data, with exact closes,
  missing-session detection, and local-date train/test splits.
- US–India report comparison with matched rule settings, a shared test window,
  source-ledger hashes, local-currency metrics, and an offline dashboard.
- Expanding-window walk-forward threshold selection with completed-return
  cutoffs, fold transition costs, exact signal source/metric checks, and
  auditable JSON/CSV output.
- Offline walk-forward dashboard showing out-of-sample equity, every fold's
  selection and training cutoff, source provenance, and spec/ledger hashes.
- Point-in-time price-momentum baseline aligned with signal periods and charged
  the same execution lag and position-change costs.
- Prespecified history, threshold, and cost sensitivity grid with common
  executable periods, train/test metrics, and hash-bound CSV/JSON outputs.
- Offline sensitivity dashboard with every candidate shown in a matched-window
  matrix and full ledger, without selecting or emphasizing a test winner.
- Sensitivity breadth diagnostic that counts above/equal/below benchmark rules
  at each cost and across all costs, with an explicit correlated-tests caveat.
- Point-in-time source coverage by executable session, including warm-up,
  stale, and absent observations, with a hash-bound ledger and dashboard view.
- Cross-market coverage comparison on each market's complete return intervals
  inside the shared test window, with ledger verification and UTC alignment.
- Standalone imported and synthetic coverage diagnostics that work even with
  zero source observations, without presenting a nonexistent backtest.
- Write-once experiment specification for ordinary imported runs, binding
  exact source and manifest bytes to rule settings before backtesting.
- Sensitivity experiment specifications that bind the full candidate history,
  threshold, and cost grid before any test grid is calculated.
- Walk-forward experiment specifications that bind threshold candidates, fold
  lengths, signal settings, costs, and exact inputs before evaluating any fold.
- As-of signal ordering by measured period, with freshness measured from the
  period end, so delayed backfills and recently captured old values cannot
  masquerade as the current observation. Reports and specs identify the new
  signal policy.
- Prespecified delayed-attention temporal control for ordinary reports, with
  a fixed earlier-session lag bound by the experiment spec. Its source times,
  positions, costs, and matched-window returns are recorded in the period
  ledger; it is explicitly not a formal null or significance test.
- Cross-market delayed-attention comparison on each exchange's complete
  shared-window test intervals. It validates the full source ledger's lag,
  availability, positions, costs, and returns before recomputing metrics.
- Price-momentum price inputs, score, position, costs, and returns in the
  hash-bound ordinary ledger, with a cash start at the first matched period.
  Cross-market comparison validates that trace and recomputes momentum on
  complete shared-window test intervals.
- Train/test exposure, entry/exit, position-change, and charged-cost diagnostics
  for the attention strategy and both baselines, preserving the position at
  the split boundary and displaying the figures in the offline dashboard.
- Cross-market position activity on complete shared-window test intervals,
  with the opening position carried from the prior source-report period and
  each exchange's own session count retained.
- Strategy return rows now retain the selected signal's observed and available
  times, distinguishing a missing signal from a real zero. Ordinary reports
  and cross-market comparison verify position, cost, and return arithmetic
  against the recorded rule and benchmark before showing results.
- Ordinary reports and cross-market comparison reconcile each return row's
  signal presence and source timestamps with its hash-bound coverage status,
  including stale periods after a usable signal.
- Cross-market comparison verifies all/train/test coverage counts and usable
  shares against the complete hash-bound decision ledger, including warm-up
  decisions and empty splits.
- Cross-market comparison recomputes coverage status and measured-period age
  from observation counts, source timestamps, and the configured history and
  freshness limit before presenting results.
- Cross-market comparison verifies that coverage decisions follow consecutive
  fill closes and that available-observation counts and newest measured
  periods advance consistently across the complete ledger.
- Ordinary report creation and cross-market comparison require the return
  ledger to start at the first usable coverage decision and include every
  later executable decision, including stale cash periods.
- Cross-market comparison recomputes all/train/test performance metrics and
  position activity for the strategy, benchmark, and available baselines from
  each source report's hash-bound return ledger.
- Report creation and cross-market comparison verify return-end chronology,
  adjacent interval continuity, and train/test labels from execution session
  dates before showing or comparing results.
- Each return row records its execution and ending market closes. Report
  creation and comparison recompute benchmark returns from those prices and
  require a continuous close path, including the final return interval.
- Price-momentum decision and reference closes are reconciled with the
  ordinary market close trace wherever those timestamps overlap, both when
  writing a report and when loading it for cross-market comparison.
- Momentum reports now include a SHA-256-bound market close ledger from the
  configured lookback before the first return decision through the final
  return close. Report writing and comparison audit all momentum price inputs
  and require consecutive market closes for each return interval.
- Ordinary report creation recomputes momentum score, position, transition
  cost, and net return from its market close trace, keeping a real zero score
  distinct from a missing source.
- Ordinary report creation and cross-market comparison bind each delayed
  control source to the exact earlier strategy signal, including its score and
  availability time. Report creation checks control position, transition cost,
  and net return before publishing the dashboard.
- Ordinary report creation audits the coverage ledger's status, freshness age,
  source timing, count progression, chronology, and all/train/test summaries
  before publishing a coverage dashboard.
- Standalone coverage-only diagnostics use the same ledger audit before writing
  files, including valid runs with zero usable signals.
- Ordinary CLI reports retain a SHA-256-bound trace of selected normalized
  source observations available by the final decision. Cross-market comparison
  checks its schema, hash, ordering, source identity, and time bounds; local
  `reports/` outputs are excluded from Git.
- Report creation and cross-market comparison recount available observations
  and the newest measured period at every coverage decision from the
  hash-bound observation trace, including delayed backfills.
- Report creation and cross-market comparison recompute each attention score
  and signal presence from that trace at its decision time, checking source
  timestamps and long-or-cash positions, including genuine zero scores.
- Standalone coverage-only CLI reports now bind a normalized observation trace
  and recount each decision against it. A source with no visible observations
  produces a hash-bound header-only trace instead of a fictitious signal.
- The read-only `coverage-verify` command checks saved coverage-only JSON and
  both CSV ledgers, recomputing classification and summary totals without raw
  provider files, including header-only observation traces.
- The read-only `report-verify` command checks one ordinary report without a
  second market or raw source files, reusing the cross-market audit of return,
  coverage, market-close, and normalized observation ledgers, baselines,
  performance metrics, and position activity.
- Ordinary report summaries bind the generated HTML dashboard by SHA-256.
  `report-verify` checks it for missing or changed bytes and labels older
  reports without a dashboard digest as unbound.
- Standalone coverage metadata also binds its HTML dashboard by SHA-256.
  `coverage-verify` detects a missing or changed page while allowing older
  reports to identify the page as unbound.
- `compare-verify` recomputes a saved cross-market comparison from its two
  audited source reports, checking the fixed settings, shared window, all
  metrics, source report hashes, and the hash-bound HTML dashboard without
  writing files.
- `sensitivity-verify` checks the saved grid's hashes, candidate completeness,
  common-window counts and benchmark, gap and cost arithmetic, breadth counts,
  and hash-bound HTML dashboard. Aggregate-only reports cannot independently
  reproduce total returns and drawdowns without the original inputs.
- `walk-forward-verify` checks saved period chronology, fold and training
  cutoff timing, costs, period returns, fold and overall metrics, and the
  hash-bound dashboard. It cannot independently reproduce candidate training
  scores or authenticate original source data from the saved test ledger.
- Optional four-file source replay checks a walk-forward report against its
  imported manifest's exact market, observation, and calendar hashes, then
  reruns all candidate training scores, threshold choices, and test folds.
- Optional four-file source replay also checks a sensitivity report against
  its imported manifest hashes and recalculates every grid cell, common
  return window, benchmark, and breadth count.
- Optional four-file source replay rebuilds an ordinary report in temporary
  storage from its imported manifest-bound inputs, then checks the saved
  summary, return ledger, baselines, source traces, coverage, and dashboard
  byte for byte without modifying the source report.
- Optional four-file source replay rebuilds a standalone coverage diagnostic
  from its imported manifest-bound inputs, including header-only observations,
  then checks every saved artifact byte for byte without modifying the report.
- A research report template records the fixed hypothesis, data lineage,
  point-in-time rule, all train/test results and controls, verification evidence,
  and limitations without presenting synthetic outputs as real findings.

## Next valuable work

1. Add live provider adapters only after checking current APIs, terms,
   credentials, and rate limits.
2. Add AWS infrastructure only after an account, region, and cost budget are
   provided.
3. Verify the exact Vibe-Trading upstream before proposing patches.

The current sample is synthetic. Generated data and reports are intentionally excluded from Git. Any research result on real data needs source provenance, adjusted prices, survivorship checks, and an immutable test split.
