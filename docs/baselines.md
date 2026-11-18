# Baselines on the same return windows

Each ordinary `run` or `demo` report now includes three series for the train
and test splits:

- **Signal strategy:** long or cash according to the alternative-data spike
  score, after position-change costs.
- **Buy and hold:** the selected stock's close-to-close return on exactly the
  same executable periods. This simple benchmark has no trading-cost deduction.
- **Price momentum:** long when the latest close is at least the close from a
  fixed number of earlier exchange sessions; otherwise cash. It uses the same
  next-close execution lag and position-change cost as the signal strategy.

Set the momentum lookback before viewing the test period:

```sh
PYTHONPATH=src python3 -m indicator_lab.cli demo --momentum-lookback 5
```

The momentum score at decision close `i` is
`close[i] / close[i - lookback] - 1`. No later price enters that score. Before
enough closes exist, the baseline holds cash. The report aligns momentum
returns to every alternative-data period, including those early cash periods,
so train and test period counts are directly comparable.

The momentum rule is a simple price-only check, not an optimized strategy or
market-index replacement. Its lookback is fixed by the command, and choosing
it after seeing test results would invalidate the test. A broad-market index
baseline requires a separate adjusted index dataset and its own point-in-time
calendar and provenance.

