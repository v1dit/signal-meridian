import csv
import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from signal_meridian.io import load_observations
from signal_meridian.cli import main
from signal_meridian.models import MarketBar
from signal_meridian.signals import build_spike_signals
from signal_meridian.trends import convert_trends_export


class TrendsImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.input = Path(self.temp.name) / "multiTimeline.csv"
        self.output = Path(self.temp.name) / "observations.csv"

    def test_historical_rows_become_available_only_at_capture(self):
        self.input.write_text(
            "Category: All categories\n\nDay,Apple: (United States)\n"
            "2026-01-01,10\n2026-01-02,20\n2026-01-03,100\n"
            "2026-01-04,90\n", encoding="utf-8"
        )
        metadata = convert_trends_export(
            self.input, self.output, symbol="AAPL",
            captured_at="2026-01-04T20:00:00Z", source_timezone="UTC",
        )
        self.assertEqual(metadata["completed_periods"], 3)
        self.assertEqual(metadata["skipped_incomplete_periods"], 1)
        observations = load_observations(self.output)
        self.assertEqual({item.available_at.isoformat() for item in observations},
                         {"2026-01-04T20:00:00+00:00"})
        bars = [MarketBar("AAPL", datetime(2026, 1, day, 21, tzinfo=timezone.utc), 100)
                for day in range(1, 5)]
        signals = build_spike_signals(bars, observations, symbol="AAPL", source="trends",
                                      metric="search_interest", history=2)
        self.assertEqual([signal.decision_at for signal in signals], [bars[-1].close_at])
        self.assertEqual(metadata["input_sha256"], json.loads(
            self.output.with_suffix(".metadata.json").read_text())["input_sha256"])

    def test_requires_explicit_series_selection_for_comparison_export(self):
        self.input.write_text(
            "Week,Apple: (United States),Microsoft: (United States)\n"
            "2026-01-04 - 2026-01-10,25,40\n", encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "select one"):
            convert_trends_export(self.input, self.output, symbol="AAPL",
                                  captured_at="2026-01-11T08:00:00Z",
                                  source_timezone="America/Los_Angeles")
        convert_trends_export(
            self.input, self.output, symbol="MSFT", captured_at="2026-01-11T08:00:00Z",
            source_timezone="America/Los_Angeles",
            value_column="Microsoft: (United States)",
        )
        with self.output.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[0]["value"], "40.0")
        self.assertEqual(rows[0]["observed_at"], "2026-01-11T07:59:59+00:00")

    def test_rejects_censored_values_instead_of_guessing(self):
        self.input.write_text("Day,Search\n2026-01-01,<1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "censored"):
            convert_trends_export(self.input, self.output, symbol="ABC",
                                  captured_at="2026-01-03T00:00:00Z",
                                  source_timezone="UTC")
        self.assertFalse(self.output.exists())

    def test_cli_import_writes_normalized_data_and_metadata(self):
        self.input.write_text("Day,Search\n2026-01-01,42\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "trends-import", "--input", str(self.input), "--out", str(self.output),
                "--symbol", "ABC", "--captured-at", "2026-01-03T00:00:00Z",
                "--source-timezone", "UTC",
            ]), 0)
        self.assertEqual(len(load_observations(self.output)), 1)
        self.assertTrue(self.output.with_suffix(".metadata.json").exists())


if __name__ == "__main__":
    unittest.main()
