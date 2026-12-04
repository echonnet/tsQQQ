#!/usr/bin/env python3
"""Tests for safe, reproducible Train/Validation backtest run selection."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_candidate_session_dates_exclude_unselected_historical_test_oos(self):
        dates = [f"2026-01-{day:02d}" for day in range(1, 11)]

        selected_splits, selected_dates = backtest.select_session_dates(
            dates, ["train", "validation"]
        )

        self.assertEqual(list(selected_splits), ["train", "validation"])
        self.assertEqual(selected_dates, set(dates[:8]))
        self.assertTrue(set(dates[8:]).isdisjoint(selected_dates))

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

    def test_overwrite_removes_stale_generated_outputs_and_preserves_unrelated_files(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "existing-run"
            output.mkdir()
            marker = output / "preserve.txt"
            marker.write_text("preserve")
            unrelated_report = output / "reports" / "operator-notes.txt"
            unrelated_report.parent.mkdir(parents=True)
            unrelated_report.write_text("keep this note")

            generated = backtest.generated_output_paths(output)
            for stale_path in generated:
                stale_path.parent.mkdir(parents=True, exist_ok=True)
                stale_path.write_text("stale output")

            self.assertEqual(
                set(backtest.existing_generated_output_files(output)),
                set(generated),
            )
            backtest.prepare_output_dirs(output, overwrite=True)

            self.assertEqual(marker.read_text(), "preserve")
            self.assertEqual(unrelated_report.read_text(), "keep this note")
            self.assertTrue((output / "reports").is_dir())
            self.assertTrue((output / "trades").is_dir())
            self.assertTrue((output / "signals").is_dir())
            self.assertTrue(all(not stale_path.exists() for stale_path in generated))

    def test_source_commit_defaults_to_current_git_head(self):
        with patch("scripts.backtest.subprocess.run") as run:
            run.return_value.stdout = "abc123def456\n"

            self.assertEqual(backtest.resolve_source_commit(), "abc123def456")

        run.assert_called_once_with(
            ["git", "rev-parse", "HEAD"],
            cwd=backtest.ROOT,
            check=True,
            capture_output=True,
            text=True,
        )

    def test_explicit_source_commit_is_preserved_without_git_lookup(self):
        with patch("scripts.backtest.subprocess.run") as run:
            self.assertEqual(backtest.resolve_source_commit("  deadbeef  "), "deadbeef")

        run.assert_not_called()

    def test_help_is_handled_by_argument_parser(self):
        with self.assertRaises(SystemExit) as raised:
            backtest.parse_args(["--help"])
        self.assertEqual(raised.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
