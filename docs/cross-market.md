# US–India comparison

Run the same indicator rule separately on a US stock and an Indian stock, using
each exchange's own adjusted prices, session calendar, alternative-data
observations, and provenance manifest. Keep the settings identical: source,
metric, signal policy, history, stale-data limit, threshold, cost, momentum
lookback, delayed-attention control lag, test start, and execution rule. A
research report includes a SHA-256 digest of its period ledger.

```sh
PYTHONPATH=src python3 -m signal_meridian.cli run \
  --market data/raw/us-market.csv \
  --observations data/raw/us-observations.csv \
  --calendar data/raw/us-calendar.csv \
  --manifest data/raw/us-manifest.json \
  --symbol AAPL --source trends --metric search_interest \
  --test-start 2025-01-01 --out reports/generated/us

PYTHONPATH=src python3 -m signal_meridian.cli run \
  --market data/raw/india-market.csv \
  --observations data/raw/india-observations.csv \
  --calendar data/raw/india-calendar.csv \
  --manifest data/raw/india-manifest.json \
  --symbol YOUR_INDIAN_SYMBOL --source trends --metric search_interest \
  --test-start 2025-01-01 --out reports/generated/india

PYTHONPATH=src python3 -m signal_meridian.cli compare \
  --us reports/generated/us --india reports/generated/india \
  --out reports/generated/us-india

PYTHONPATH=src python3 -m signal_meridian.cli compare-verify \
  --report reports/generated/us-india \
  --us reports/generated/us --india reports/generated/india
```

The comparison verifies each source period ledger's hash, checks matching
research settings, and requires USD and INR as the respective report
currencies. It selects complete out-of-sample return intervals inside the
shared local-date window, then recomputes strategy, local benchmark, price
momentum, and delayed-attention control metrics for each market. The output is
`comparison.json` and an offline `index.html` dashboard.
`compare-verify` rereads both source reports and recomputes the comparison
without changing files. It checks the saved settings, window, metrics, activity,
coverage, and exact source report hashes. It also checks the dashboard against
the digest in `comparison.json`; older comparisons without a digest display
`dashboard: unbound`. The verifier checks local consistency, not provider
authenticity or when the original test outcomes were first inspected.

Before selecting a shared window, comparison validates the strategy's
hash-bound return ledger: each populated signal source must have been observed
and available by its decision close; a missing source means cash even if the
threshold is zero. It checks the recorded position against the score and
threshold, then recomputes transition cost, gross return, and net return from
the benchmark interval. It recomputes each benchmark return from the recorded
execution and period-end market closes, requires the close path to be
continuous, and checks the final interval as well. This audits the reported
rule arithmetic and timing; it does not independently rebuild each attention
score from the original provider observations, verify the provider's adjusted
price history, or prove the provider's historical availability claim.
It also recomputes all/train/test performance metrics and position activity
for the strategy, benchmark, and included baselines from the complete source
period ledger. Edited or stale `summary.json` figures are rejected before
the shared-window comparison.
Every return period must end after its execution close. Except for the final
row, its end timestamp must equal the next row's execution close, and its end
session date must equal that row's execution session date. The train/test
label must agree with the execution session and the
report's fixed test start. These checks protect the shared-window selection
from edited interval dates, but cannot independently verify the final close
without the original market data.

The comparison also recomputes position activity for the signal strategy and
both baselines on those selected intervals. `comparison.json` and the dashboard
show long exposure, entries, exits, position changes, and the sum of recorded
cost charges in basis points. The first selected interval uses the position
from the immediately preceding source-report period, even when that period
falls before the shared window or in training. This keeps an already-open
position from looking like a new entry. Cost charges are summed from selected
periods and are not a compounded return difference. Activity denominators
remain market-specific because exchange sessions can differ.

For price momentum, comparison validates the complete hash-bound source
ledger's price ratio, reference close timing, decision-time availability,
position, transition cost, and net return. The position starts in cash on the
first source-report period, so any entry cost there is included before the
shared window is selected. The dashboard shows each market's local momentum
return and the descriptive signal-minus-momentum return difference. Both
reports must include the same momentum policy and lookback, or both omit the
momentum ledger. A price-only baseline does not prove that an attention signal
adds predictive power.
The source report's SHA-256-bound `market_closes.csv` includes the configured
lookback before its first return decision. Comparison verifies each momentum
reference time and price against this trace, checks decision-time prices and
source presence, and requires consecutive decision, execution, and ending
market closes for every return interval. The comparison output records the
source market trace digest. This verifies internal consistency of the
supplied history, not the market provider's original adjustments.

For the delayed-attention control, comparison validates the full hash-bound
period ledger before selecting the shared window. It checks that each source
score came from exactly the configured number of earlier executable decisions,
was available by its source decision, and produces the recorded position,
transition cost, and net return. This retains costs incurred when entering a
position before the selected window. Both reports must include the control and
use the same lag, or both must omit it. The dashboard shows the control's local
return and the descriptive signal-minus-control return difference for each
market. An older attention score may retain predictive information, so this
timing check is not a formal null or a significance test.

When both source reports contain a coverage ledger, the comparison verifies
its SHA-256 digest, checks that every reported return interval matches its
coverage row, and reports usable, warm-up, stale, and absent counts on the
**selected return intervals**. This denominator can differ between exchanges
and excludes decisions before a source report's first usable signal. Coverage
status is tied to the UTC execution timestamp while the shared window uses
each exchange's local session dates. A future `available_at` in a coverage
row is rejected. The comparison records each source coverage digest.
It also reconciles every return row's signal presence and source timestamps
with the coverage status and latest available observation, including periods
that become stale after a usable signal. A rehashed ledger with a conflicting
status or source time is rejected before shared-window metrics are computed.
The source report's all/train/test coverage totals and usable shares must
also agree with the complete hashed coverage ledger, including warm-up
decisions outside the return ledger. An empty split must have a null usable
share.
For each coverage decision, comparison also recomputes the status from the
available observation count, configured history, and exact age of the newest
measured period at the decision close. It verifies the ledger's `age_days`
against those timestamps. A capture time alone cannot make an old measured
period fresh; this audit still depends on the source report's recorded
observations and does not prove their provider provenance.
The complete coverage ledger must also follow its execution chain: each fill
close becomes the next decision close, local session dates advance, and the
number of observations available never falls. The newest measured period
cannot move backward or change availability time without a newly available
observation. These checks reject rehashed, reordered, or internally
contradictory ledgers before comparison.
It also requires the return ledger to start at the first usable coverage
decision and continue through every later executable decision, even when the
source becomes stale and the strategy holds cash. A shortened, rehashed
period ledger fails this check before shared-window results are shown.

Two reports using the current signal policy can compare without coverage, but
the dashboard marks coverage as not recorded. Reports from an older signal
policy must be rerun. If only one report has coverage, rerun the other
report before comparison. Counts describe available rows in the supplied
captures, not completeness of either underlying platform.

The two exchanges can have different numbers of sessions inside that window.
Returns are measured in each market's local currency. There is no currency
conversion or same-day pairing. A positive return gap in both markets is not
proof that a US-developed signal transfers to India: different search terms,
Reddit coverage, company mapping, costs, liquidity, corporate actions, and
survivorship can all change the interpretation. Fix the rule before observing
the Indian test set and document that decision separately.

Reports made before the period-ledger digest, hash-bound market close trace, signal source
timestamps, delayed-attention setting, or momentum policy was added need to be rerun
before comparison. Generated reports are excluded from Git.

