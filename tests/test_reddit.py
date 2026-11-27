import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from signal_meridian.cli import main
from signal_meridian.io import load_observations
from signal_meridian.reddit import convert_reddit_capture


class RedditImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.input = root / "posts.jsonl"
        self.mapping = root / "companies.json"
        self.output = root / "observations.csv"
        self.mapping.write_text(json.dumps({
            "schema_version": 1,
            "companies": [
                {"symbol": "AAPL", "cashtags": ["AAPL"], "phrases": ["Apple Inc"]},
                {"symbol": "MSFT", "cashtags": ["MSFT"], "phrases": ["Microsoft Corp"]},
            ],
        }), encoding="utf-8")

    def write_items(self, items):
        self.input.write_text("\n".join(json.dumps(item) for item in items) + "\n",
                              encoding="utf-8")

    def test_counts_each_post_once_and_delays_to_capture(self):
        self.write_items([
            {"kind": "post", "id": "t3_a", "createdAt": "2026-01-05T10:00:00Z",
             "capturedAt": "2026-01-05T10:05:00Z", "subredditName": "wallstreetbets",
             "title": "$AAPL earnings", "body": "Apple Inc and $MSFT"},
            {"kind": "post", "id": "t3_a", "createdAt": "2026-01-05T10:00:00Z",
             "capturedAt": "2026-01-06T09:00:00Z", "subredditName": "wallstreetbets",
             "title": "$MSFT edit", "body": ""},
            {"kind": "comment", "id": "t1_b", "created_utc": 1767628800,
             "captured_at": "2026-01-06T01:00:00Z", "subreddit": "stocks",
             "body": "Apple Inc looks interesting"},
            {"kind": "post", "id": "t3_c", "created_at": "2026-01-06T05:00:00Z",
             "captured_at": "2026-01-06T10:00:00Z", "subreddit": "stocks",
             "title": "$AAPL today", "body": ""},
        ])
        metadata = convert_reddit_capture(self.input, self.mapping, self.output)
        observations = load_observations(self.output)
        counts = {(item.symbol, item.observed_at.date().isoformat()): item.value
                  for item in observations}
        self.assertEqual(counts, {("AAPL", "2026-01-05"): 2.0,
                                  ("MSFT", "2026-01-05"): 1.0})
        self.assertEqual(metadata["duplicate_captures"], 1)
        self.assertEqual(metadata["skipped_incomplete_symbol_days"], 1)
        self.assertEqual(metadata["subreddits"], ["stocks", "wallstreetbets"])
        self.assertEqual(next(item for item in observations if item.symbol == "AAPL").available_at.isoformat(),
                         "2026-01-06T09:00:00+00:00")
        self.assertEqual(next(item for item in observations if item.symbol == "MSFT").available_at.isoformat(),
                         "2026-01-06T09:00:00+00:00")

    def test_late_unmatched_capture_delays_the_daily_sample_count(self):
        self.write_items([
            {"kind": "post", "id": "t3_a", "created_at": "2026-01-05T10:00:00Z",
             "captured_at": "2026-01-05T10:05:00Z", "subreddit": "stocks",
             "title": "$AAPL", "body": ""},
            {"kind": "post", "id": "t3_b", "created_at": "2026-01-05T11:00:00Z",
             "captured_at": "2026-01-06T04:00:00Z", "subreddit": "stocks",
             "title": "Unrelated discussion", "body": ""},
        ])
        metadata = convert_reddit_capture(self.input, self.mapping, self.output)
        observations = load_observations(self.output)
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0].value, 1)
        self.assertEqual(observations[0].available_at.isoformat(),
                         "2026-01-06T04:00:00+00:00")
        self.assertEqual(metadata["unmatched_records"], 1)

    def test_alias_boundaries_and_removed_posts(self):
        self.write_items([
            {"kind": "post", "id": "t3_a", "created_at": "2026-01-05T10:00:00Z",
             "captured_at": "2026-01-06T00:00:00Z", "subreddit": "stocks",
             "title": "AAPL and pineapple", "body": ""},
            {"kind": "post", "id": "t3_b", "created_at": "2026-01-05T11:00:00Z",
             "captured_at": "2026-01-06T00:00:00Z", "subreddit": "stocks",
             "title": "$AAPL", "body": "", "removed": True},
            {"kind": "post", "id": "t3_c", "created_at": "2026-01-05T12:00:00Z",
             "captured_at": "2026-01-06T01:00:00Z", "subreddit": "stocks",
             "title": "Apple Inc", "body": ""},
        ])
        metadata = convert_reddit_capture(self.input, self.mapping, self.output)
        items = load_observations(self.output)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].value, 1)
        self.assertEqual(metadata["unmatched_records"], 1)
        self.assertEqual(metadata["excluded_removed_or_spam"], 1)

    def test_duplicate_aliases_across_companies_are_rejected(self):
        self.mapping.write_text(json.dumps({"schema_version": 1, "companies": [
            {"symbol": "AAA", "phrases": ["Example Corp"]},
            {"symbol": "BBB", "phrases": ["example corp"]},
        ]}), encoding="utf-8")
        self.write_items([{"kind": "post", "id": "t3_a", "created_at": "2026-01-05T10:00:00Z",
                           "captured_at": "2026-01-06T00:00:00Z", "subreddit": "stocks",
                           "title": "Example Corp", "body": ""}])
        with self.assertRaisesRegex(ValueError, "assigned more than once"):
            convert_reddit_capture(self.input, self.mapping, self.output)

    def test_conflicting_creation_time_or_subreddit_for_one_id_is_rejected(self):
        first = {"kind": "post", "id": "t3_a", "created_at": "2026-01-05T10:00:00Z",
                 "captured_at": "2026-01-05T10:05:00Z", "subreddit": "stocks",
                 "title": "$AAPL", "body": ""}
        for change in ({"created_at": "2026-01-04T10:00:00Z"},
                       {"subreddit": "wallstreetbets"}):
            with self.subTest(change=change):
                second = {**first, **change,
                          "captured_at": "2026-01-06T10:00:00Z"}
                self.write_items([first, second])
                with self.assertRaisesRegex(ValueError, "conflicting duplicate ID metadata"):
                    convert_reddit_capture(self.input, self.mapping, self.output)
                self.assertFalse(self.output.exists())

    def test_cli_imports_authorized_capture(self):
        self.write_items([{"kind": "post", "id": "t3_a", "created_at": "2026-01-05T10:00:00Z",
                           "captured_at": "2026-01-06T00:00:00Z", "subreddit": "stocks",
                           "title": "$AAPL", "body": ""}])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["reddit-import", "--input", str(self.input),
                                   "--mapping", str(self.mapping), "--out", str(self.output)]), 0)
        self.assertTrue(self.output.exists())
        self.assertTrue(self.output.with_suffix(".metadata.json").exists())


if __name__ == "__main__":
    unittest.main()
