#!/usr/bin/env python3
"""Tests for safe, reproducible Train/Validation backtest run selection."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts import backtest


class BacktestRunSelectionTests(unittest.TestCase):
    def test_default_splits_exclude_historical_test_oos(self):
        args = backtest.parse_args([])
        self.assertEqual(args.splits, ["train", "validation"])

    def test_test_oos_requires_explicit_selection(self):
        args = backtest.parse_args(["--splits", "test_oos"])
        self.assertEqual(args.splits, ["test_oos"])

    def test_selected_splits_use_canonical_chronological_order(self):
        dates = [f"2026-01-{day:02d}" for day in range(1, 11)]
        all_splits = backtest.make_splits(dates)
        selected = backtest.select_splits(all_splits, ["validation", "train"])
        self.assertEqual(list(selected), ["train", "validation"])
        self.assertNotIn("test_oos", selected)

    def test_split_sessions_file_preserves_exact_assignments(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            path = backtest.write_split_sessions(
                output,
                {
                    "train": ["2026-01-01", "2026-01-02"],
                    "validation": ["2026-01-03"],
                },
            )
            frame = pd.read_csv(path)
            self.assertEqual(
                frame.to_dict("records"),
                [
                    {"split": "train", "session_date": "2026-01-01"},
                    {"split": "train", "session_date": "2026-01-02"},
                    {"split": "validation", "session_date": "2026-01-03"},
                ],
            )

    def test_default_output_directory_is_utc_run_scoped(self):
        fixed = pd.Timestamp("2026-12-04T03:00:00Z")
        output = backtest.resolve_output_dir(None, now=fixed)
        self.assertEqual(
            output,
            backtest.ROOT / "results" / "runs" / "backtest-20261204T030000000000Z",
        )

    def test_relative_output_directory_resolves_from_repository_root(self):
        output = backtest.resolve_output_dir(Path("results/runs/test-run"))
        self.assertEqual(output, (backtest.ROOT / "results/runs/test-run").resolve())

    def test_nonempty_output_directory_is_protected(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "existing-run"
            output.mkdir()
            marker = output / "preserve.txt"
            marker.write_text("preserve")
            with self.assertRaises(FileExistsError):
                backtest.prepare_output_dirs(output, overwrite=False)
            self.assertEqual(marker.read_text(), "preserve")

    def test_overwrite_permission_preserves_unrelated_files(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "existing-run"
            output.mkdir()
            marker = output / "preserve.txt"
            marker.write_text("preserve")
            backtest.prepare_output_dirs(output, overwrite=True)
            self.assertEqual(marker.read_text(), "preserve")
            self.assertTrue((output / "reports").is_dir())
            self.assertTrue((output / "trades").is_dir())
            self.assertTrue((output / "signals").is_dir())

    def test_help_is_handled_by_argument_parser(self):
        with self.assertRaises(SystemExit) as raised:
            backtest.parse_args(["--help"])
        self.assertEqual(raised.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
