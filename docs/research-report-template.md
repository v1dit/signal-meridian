# Research report template

Use this template for a study on **imported data** after the input manifest,
exchange calendar, and experiment specification have been fixed. Copy it into
a dated report and replace every bracketed field with an observed value or an
explicit `not available`. The synthetic demo verifies code paths; it is not
evidence about markets or predictive power.

## Study record

| Item | Record |
| --- | --- |
| Author and review date | [name; date and UTC offset] |
| Research question | Does [source/metric] predict [symbol/market] next-period adjusted-close returns? |
| Primary hypothesis fixed before test review | [direction, threshold, and rationale] |
| Experiment specification | [path, SHA-256, creation timestamp, and independent proof of when it was fixed if available] |
| Market, observations, calendar, manifest | [paths and SHA-256 digests] |
| Ordinary report | [path and `summary.json` SHA-256] |
| Additional reports | [walk-forward, sensitivity, and cross-market paths or `not run`] |
| Data and report access | [who may inspect licensed raw files and outputs] |

The specification's local creation timestamp and a Git commit are audit aids.
Neither alone proves that the test outcomes were unseen when the hypothesis
was chosen. Describe any earlier exploratory work or prior knowledge of the
same dates here: [record].

## Data and eligibility

| Input | Provider, retrieval time, and scope | Known limitations |
| --- | --- | --- |
| Adjusted market closes | [provider, symbols, exchange, currency, date range, adjustment method] | [corporate actions, delistings, missing sessions] |
| Exchange calendar | [provider, exchange, IANA timezone, early closes] | [calendar corrections] |
| Alternative observations | [Trends or Reddit provider, metric, terms, capture or publication method] | [sampling, revisions, deleted content, rescaling, capture gaps] |

State how companies and symbols were selected, including delisted names,
renames, and exclusions: [record]. State whether the universe was fixed before
the test window. Report the number of market sessions, source observations,
missing sessions, and excluded records for each market. An absent source row
means only that the supplied capture has no usable row; it does not establish
zero search or discussion activity.

For Google Trends, record the exact query and export window. Explore values
are scaled within a request; a one-time historical export does not prove that
those values existed in that form on the dates they describe. For Reddit,
record the authorized capture scope, subreddits, company aliases, duplicate
policy, and whether sampled mention counts are comparable over time.

## Point-in-time rule

Record the following before interpreting performance:

| Setting | Prespecified value |
| --- | --- |
| Symbol, source, metric | [values] |
| History length and freshness limit | [values] |
| Spike-score threshold | [value] |
| Training period and first test execution session | [dates in exchange timezone] |
| Position-change cost | [basis points per entry or exit; state any slippage assumption] |
| Momentum lookback and delayed-attention lag | [values or `disabled`] |

`observed_at` marks the measured period; `available_at` marks the first claimed
usable time for that exact value. At a decision close, the signal may use only
rows already available. It scores the newest measured period against the
preceding visible periods. The implementation emits a score of zero when the
reference standard deviation is zero. A missing or stale signal holds cash;
it is distinct from a real score of zero. A decision at close *i* executes at
close *i+1* and earns the close *i+1* to *i+2* return. State any assumptions
that make this lag or the cost model optimistic for the instrument studied.

## Evaluation plan

1. Run the fixed ordinary rule on the locked train/test split. Compare its
   net return with buy and hold on identical executable periods.
2. Report source coverage and position activity for both splits. Sparse or
   changing coverage can explain apparent performance.
3. Compare the fixed price-momentum and delayed-attention controls on the
   same periods. The delayed control is descriptive, not a formal null test.
4. Report every prespecified sensitivity-grid cell and its common return
   window. Do not select the best test cell after seeing it.
5. If prespecified, report expanding-window walk-forward folds, their
   completed-return training cutoffs, choices, costs, and unused tail.
6. If both markets are available, compare US and India on complete return
   intervals within a shared test window. Preserve local currencies and each
   exchange's own session count; do not compare raw currency gains directly.

Any change to symbols, dates, data cleaning, grid, costs, or rule after test
review belongs in a separately labeled exploratory analysis. Record all such
changes and failed runs: [record].

## Results

Fill these tables from verified imported-data artifacts. Leave them blank
until real source files exist; do not copy synthetic-demo metrics here.

| Source coverage | Train | Test |
| --- | ---: | ---: |
| Executable decisions | [n] | [n] |
| Usable decisions and share | [n; %] | [n; %] |
| Insufficient history | [n] | [n] |
| Stale | [n] | [n] |
| No observation | [n] | [n] |

| Matched return window | Train | Test |
| --- | ---: | ---: |
| Return periods | [n] | [n] |
| Strategy net compounded return | [%] | [%] |
| Buy-and-hold compounded return | [%] | [%] |
| Price-momentum net return | [% or unavailable] | [% or unavailable] |
| Delayed-attention net return | [% or unavailable] | [% or unavailable] |
| Strategy max drawdown and volatility | [values] | [values] |
| Long exposure, entries, exits, charged costs | [values] | [values] |

Summarize the full sensitivity grid, walk-forward folds, and cross-market
comparison with links to their saved ledgers: [record]. Include negative and
inconclusive findings. Note when two metrics use different windows or when
missing source data prevents a fair comparison.

## Reproduction and checks

Record the exact commands and exit status for `report-verify` and any relevant
`coverage-verify`, `sensitivity-verify`, `walk-forward-verify`, or
`compare-verify` run: [record]. Where the original files are available, pass
all four source paths to the verifier for manifest-bound replay. Record the
test-suite result, Git commit, Python version, and SHA-256 digests of the
finished artifacts: [record].

A successful local replay establishes consistency with the supplied files.
It cannot authenticate a provider's availability claim, market adjustments,
sample completeness, or whether the hypothesis preceded outcome inspection.

## Interpretation and limitations

- **Finding:** [what the fixed test and controls actually show].
- **Alternative explanations:** [market drift, regimes, sparse capture,
  symbol selection, corporate actions, repeated testing, and costs].
- **Scope:** [markets, symbols, sources, dates, and data vintages covered].
- **Next falsification test:** [new unseen dates or independent market/source].
- **Decision:** [retain for independent testing, reject, or inconclusive].

Do not describe a positive backtest as a deployable trading strategy. State
what evidence would change the conclusion and who reviewed the data lineage.
