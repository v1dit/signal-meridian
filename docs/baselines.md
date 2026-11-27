# Baselines on the same return windows

Each ordinary `run` or `demo` report includes four series for the train and
test splits:

- **Signal strategy:** long or cash according to the alternative-data spike
  score, after position-change costs.
- **Buy and hold:** the selected stock's close-to-close return on exactly the
  same executable periods. This simple benchmark has no trading-cost deduction.
- **Price momentum:** long when the latest close is at least the close from a
  fixed number of earlier exchange sessions; otherwise cash. It uses the same
  next-close execution lag and position-change cost as the signal strategy.
- **Delayed attention:** apply the same threshold to the attention score from
  a fixed number of earlier executable decisions. It starts in cash, holds
  cash when that earlier score is missing, and uses the same return windows
  and position-change cost.

Set the momentum lookback and attention lag before viewing the test period:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli demo \
  --momentum-lookback 5 --control-lag-sessions 5
```

The momentum score at decision close `i` is
`close[i] / close[i - lookback] - 1`. No later price enters that score. Before
enough closes exist, the baseline holds cash. The report aligns momentum
returns to every alternative-data period, including those early cash periods,
so train and test period counts are directly comparable. The baseline starts
in cash on the first alternative-data return period and pays an entry cost if
its first eligible score calls for a long position. This matched-window rule
is identified as `aligned_cash_start_v1` in the report and experiment spec;
older specs must be replaced before evaluating more test outcomes.

The hash-bound `periods.csv` records the reference close timestamp and price,
the decision close price, the score's availability time, position, transition
cost, and net return for every momentum period. The close is treated as
available at its decision close, while any trade fills at the next close.
The [US–India comparison](cross-market.md) validates this ledger before
recomputing momentum metrics on its selected shared test window. The price
inputs still come from the supplied adjusted market file; the ledger cannot
prove that those historical adjustments were known at each past decision.
An ordinary report with momentum also writes hash-bound `market_closes.csv`
from the supplied market bars. It begins up to the configured number of
sessions before the first return decision and ends at the final return close.
Report creation and comparison require each momentum reference and decision
price to match that trace, including prices before the first return period.
They also require the decision, execution, and ending closes of each return
period to be consecutive rows in the trace. The file makes the report
self-contained for this arithmetic audit; it cannot verify the provider's
original price adjustments or availability claims.
Before saving an ordinary report, the writer now also recomputes the
momentum score from those closes, checks the long-or-cash decision, carries
the prior position into the next cost charge, and verifies net return. A
blank source holds cash; a genuine zero score with source prices can go long
under the fixed nonnegative rule.

The momentum rule is a simple price-only check, not an optimized strategy or
market-index replacement. Its lookback is fixed by the command, and choosing
it after seeing test results would invalidate the test. A broad-market index
baseline requires a separate adjusted index dataset and its own point-in-time
calendar and provenance.

The delayed-attention check uses the score attached to the decision exactly
`control_lag_sessions` report rows earlier; each row corresponds to one
executable exchange session. It does not use a later capture or recompute the
score with future observations. `periods.csv` records the source decision,
source availability, position, cost, and return for every control period;
`summary.json` binds that ledger by SHA-256. Fix the lag before inspecting the
test set. A lagged score can still predict returns when attention persists, so
this is a temporal diagnostic, not a formal null experiment, p-value, or proof
of causal predictive power.

Report creation and cross-market comparison require the control's source to
be exactly the earlier return row's available strategy signal. They compare
the copied score and availability time, then recompute the position, transition
cost, and net return. A missing earlier signal holds cash; a recorded zero
score remains a real source and is evaluated against the fixed threshold.

## Position activity

Ordinary reports also show position activity for the attention strategy,
price momentum, and delayed attention on the same executable return periods.
For each train and test split, `summary.json` and the dashboard record long
periods, the fraction of periods held long, entries, exits, total position
changes, and the sum of charged trading costs in basis points. The `all`
summary is available in JSON. A change is counted on the execution period;
the position carries from train into test, so an exit on the first test period
is charged and counted there. All three rules start in cash on the first
report period.

Charged cost is a sum of the per-period fractions in `periods.csv` multiplied
by 10,000. It is not the difference between compounded gross and net returns.
Buy and hold is always long and has no trading-cost deduction in this report.
Exposure and trade counts describe what each rule did; neither establishes
predictive power.

