# Walk-forward threshold evaluation

The `walk-forward` command evaluates a fixed set of spike-score thresholds with
an expanding training history. At each fold's decision close, it selects the
candidate with the highest compounded training return after trading costs.
Only return windows already completed by that close enter the training score.
The chosen threshold then applies to the next block of executable periods.

```sh
PYTHONPATH=src python3 -m signal_meridian.cli walk-forward-demo \
  --initial-train-periods 60 --test-periods-per-fold 20 \
  --thresholds 0,0.5,1,1.5,2

PYTHONPATH=src python3 -m signal_meridian.cli walk-forward-verify \
  --report reports/generated/walk-forward
```

The command above generates synthetic inputs. For imported data, use
`walk-forward` with the same `--market`, `--observations`, `--calendar`, and
`--manifest` inputs as `run`, plus a symbol, signal source/metric, and the
fold settings. The imported-data path validates source hashes and the exchange
calendar before evaluating.

Use [a write-once experiment spec](experiment-spec.md) to record the exact
source bytes, candidate grid, cost, and fold plan before evaluating imported
data. The `walk-forward-spec-create` command does not calculate returns;
`walk-forward --spec` checks the record before evaluating. The spec's local
creation timestamp is an audit aid, not independent evidence that test outcomes
were unseen when the plan was made.

The output contains `walk-forward.json`, `walk-forward-periods.csv`, and an
offline `index.html` dashboard. The
JSON records each fold's threshold selection time, latest completed training
return, chosen threshold, train score, test metrics, overall test metrics, and
a SHA-256 digest of the period ledger. The first test fold starts in cash;
subsequent folds carry the actual previous position and charge the correct
cost when the threshold changes. A final incomplete test block is excluded.
The JSON also binds the rendered dashboard by SHA-256.
`walk-forward-verify` reads the saved files without modifying them. It checks
period chronology, fold boundaries, training cutoff times, position-change
costs, period returns, fold and overall metrics, and the dashboard digest.
Older reports without a dashboard digest display `dashboard: unbound`. The
saved test ledger does not include every training candidate's return or the
original market and observation files, so this check cannot independently
prove that the chosen threshold won its training fold or that source hashes
still match those original files.
When the original imported inputs are available, pass all four paths to replay
the full analysis and check the saved folds against the manifest-bound data:

```sh
PYTHONPATH=src python3 -m signal_meridian.cli walk-forward-verify \
  --report reports/generated/walk-forward \
  --market data/raw/market.csv --observations data/raw/observations.csv \
  --calendar data/raw/calendar.csv --manifest data/raw/manifest.json
```

Source replay verifies the manifest's exact CSV hashes and recomputes every
candidate's past-only training return, threshold selection, test period, and
fold summary. It does not authenticate a provider's claims or prove that the
experiment plan preceded inspection of outcomes. All four inputs are required
for this deeper check; synthetic reports have no imported manifest to replay.
When supplied, the experiment spec and its exact digest are included in the
JSON; otherwise `experiment_spec` is `null`.

The dashboard plots only the selected out-of-sample intervals against their
same-window market benchmark. Its fold ledger shows the threshold choice time,
latest completed training return time, test session bounds, and fold returns.
The source panel distinguishes synthetic fixtures from imported data and shows
provider retrieval times, availability basis, and the optional experiment-spec
digest. The complete period ledger remains in CSV; the dashboard shows its
latest 16 intervals and exact SHA-256 digest.

Choose the threshold grid, training length, test block length, source, and
metric **before** examining test performance. Repeatedly changing these after
seeing results is still overfitting, even with a walk-forward procedure. The
training objective is total return, which can be unstable for short windows;
report its sensitivity and compare with simple baselines before drawing any
conclusion. Synthetic output is for pipeline verification only.

