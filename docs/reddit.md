# Importing a Reddit capture

The offline importer converts an already authorized JSONL capture into daily
company mention counts. It makes no network requests. Reddit's
[Responsible Builder Policy](https://support.reddithelp.com/hc/en-us/articles/42728983564564-Responsible-Builder-Policy)
requires explicit approval before accessing Reddit data through its API.
Confirm access and applicable terms before building or running a collector.

## Capture contract

Each line is one post or comment captured by a permitted source. This is the
project's JSONL exchange format, not a claim that Reddit emits JSONL directly:

```json
{"kind":"post","id":"t3_example","created_at":"2026-01-05T10:00:00Z","captured_at":"2026-01-05T10:05:00Z","subreddit":"stocks","title":"$AAPL earnings","body":"Apple Inc discussed"}
```

`kind` is `post` or `comment`; IDs begin with `t3_` or `t1_` respectively.
`created_at` is the publication timestamp, and `captured_at` is when the
collector actually obtained that version. A capture may use the Reddit model
field names `createdAt`, `capturedAt`, and `subredditName`; numeric
`created_utc` seconds are also accepted. Reddit's developer docs describe
post and comment fields such as IDs, title/body, subreddit, and creation time
([posts](https://developers.reddit.com/docs/api/public-api/classes/Post),
[comments](https://developers.reddit.com/docs/api/public-api/classes/Comment)).

The importer validates time order, discards removed or spam records, and uses
the earliest captured version of a duplicate ID so later edits cannot rewrite
an earlier signal. It rejects duplicate IDs with conflicting creation times or
subreddits, which would make a daily count ambiguous. It does not write post
text, authors, or IDs to the normalized observations CSV.

## Company mapping

Create a local JSON file with explicit aliases. Cashtags omit `$` in the
mapping and require `$` in the captured text. Phrases match whole words and
should be specific company names, not ambiguous common words. A post may count
for multiple companies if it explicitly names them. Duplicate aliases across
companies are rejected.

```json
{
  "schema_version": 1,
  "companies": [
    {"symbol": "AAPL", "cashtags": ["AAPL"], "phrases": ["Apple Inc"]},
    {"symbol": "MSFT", "cashtags": ["MSFT"], "phrases": ["Microsoft Corp"]}
  ]
}
```

```sh
PYTHONPATH=src python3 -m signal_meridian.cli reddit-import \
  --input data/raw/reddit-capture.jsonl \
  --mapping data/raw/companies.json \
  --out data/processed/reddit-mentions.csv
```

The output uses `source=reddit` and `metric=mention_count`. Counts are grouped
by UTC creation date. A bucket cannot become available before the UTC day ends
or before the last capture of **any** record created that day, including
unmatched, excluded, or duplicate records. This avoids treating a daily sample
count as final before later captured records from the same creation day arrive.
Incomplete current days are skipped. The metadata sidecar records input,
mapping, and output hashes; it also reports duplicate, unmatched, excluded,
and incomplete counts.

These are **observed capture counts**, not a census of Reddit discussion.
Missing collection windows, deleted content, search ranking, subreddit choice,
and mapping errors can change the result. A historical download captured now
is marked available now, not backdated to each post's creation time. The
importer does not infer sentiment.

Before backtesting the converted CSV, create the
[imported-data manifest](data-contract.md) with
`observations.availability_basis` set to `captured_at`.

