#!/usr/bin/env python3
"""Focused regression tests for FVG full-mitigation invalidation ordering.

Full mitigation must be permanent and must be tested before entry-window,
trend-direction and touch eligibility, matching research/fvg-study/analyze.py.
Synthetic frames only; no raw market data or generated results are required.
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import backtest  # noqa: E402

DAY = "2026-01-05"
TZ = backtest.TZ


def ts(hhmm: str) -> pd.Timestamp:
    return pd.Timestamp(datetime.strptime(f"{DAY} {hhmm}", "%Y-%m-%d %H:%M"), tz=TZ)


def bars(*rows: tuple[str, float, float, int]) -> pd.DataFrame:
    return pd.DataFrame([
        {"timestamp_et": ts(hhmm), "low": low, "high": high, "trend_dir": trend}
        for hhmm, low, high, trend in rows
    ])


def event(direction: int, *, lower: float = 100.0, upper: float = 101.0, ce: float = 100.5,
          detected: str = "09:55", expires: str = "11:00") -> pd.DataFrame:
    return pd.DataFrame([{
        "fvg_id": f"fvg-{direction}",
        "session_date": DAY,
        "direction": direction,
        "lower": lower,
        "upper": upper,
        "ce": ce,
        "detected_at": ts(detected),
        "expires_at": ts(expires),
    }])


def run(frame: pd.DataFrame, ev: pd.DataFrame, variant: str) -> pd.DataFrame:
    return backtest.make_fvg_candidates({DAY: frame}, ev, variant)


class BullishFullMitigationTest(unittest.TestCase):
    def test_full_mitigation_with_neutral_trend_never_reactivates(self):
        frame = bars(
            ("10:05", 99.5, 100.6, 0),   # low <= lower: permanently fully mitigated
            ("10:10", 100.1, 100.9, 1),  # later otherwise-valid trend + zone touch
            ("10:11", 100.2, 100.8, 1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(1), variant).empty)

    def test_full_mitigation_with_opposite_trend_never_reactivates(self):
        frame = bars(
            ("10:05", 99.9, 100.6, -1),  # fully mitigated while trend is opposite
            ("10:20", 100.2, 101.0, 1),  # later valid trend and zone touch
            ("10:21", 100.3, 100.9, 1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(1), variant).empty)

    def test_full_mitigation_outside_entry_window_never_reactivates(self):
        frame = bars(
            ("09:45", 99.0, 100.4, 0),   # before first_entry_time 10:00, fully mitigated
            ("10:15", 100.1, 100.8, 1),  # later in-window valid touch
            ("10:16", 100.2, 100.9, 1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(1, detected="09:35"), variant).empty)

    def test_touching_lower_boundary_exactly_is_full_mitigation(self):
        frame = bars(
            ("10:05", 100.0, 100.7, 0),  # low == lower
            ("10:15", 100.2, 100.9, 1),
            ("10:16", 100.3, 100.8, 1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(1), variant).empty)

    def test_full_mitigation_at_expiry_bar_invalidates(self):
        ev = event(1, expires="10:30")
        frame = bars(
            ("10:30", 99.5, 100.8, 0),   # expires_at is inclusive
            ("10:31", 100.1, 100.9, 1),  # outside expiry, must not revive the FVG
            ("10:32", 100.2, 100.8, 1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, ev, variant).empty)


class BearishFullMitigationTest(unittest.TestCase):
    def test_full_mitigation_with_neutral_trend_never_reactivates(self):
        frame = bars(
            ("10:05", 100.4, 101.5, 0),   # high >= upper: permanently fully mitigated
            ("10:10", 100.2, 100.9, -1),  # later otherwise-valid trend + zone touch
            ("10:11", 100.3, 100.8, -1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(-1), variant).empty)

    def test_full_mitigation_with_opposite_trend_never_reactivates(self):
        frame = bars(
            ("10:05", 100.4, 101.0, 1),   # fully mitigated while trend is opposite
            ("10:20", 100.1, 100.9, -1),  # later valid trend and zone touch
            ("10:21", 100.2, 100.8, -1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(-1), variant).empty)

    def test_full_mitigation_outside_entry_window_never_reactivates(self):
        frame = bars(
            ("09:40", 100.5, 101.2, 0),   # before entry window, fully mitigated
            ("10:15", 100.2, 100.9, -1),  # later in-window valid touch
            ("10:16", 100.1, 100.8, -1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(-1, detected="09:35"), variant).empty)

    def test_touching_upper_boundary_exactly_is_full_mitigation(self):
        frame = bars(
            ("10:05", 100.3, 101.0, 0),  # high == upper
            ("10:15", 100.2, 100.9, -1),
            ("10:16", 100.1, 100.8, -1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                self.assertTrue(run(frame, event(-1), variant).empty)


class StillEligibleFvgTest(unittest.TestCase):
    def test_valid_bullish_fvg_produces_candidate_with_next_minute_entry(self):
        frame = bars(
            ("10:05", 100.2, 100.8, 0),
            ("10:06", 100.3, 101.2, 0),
            ("10:07", 100.1, 100.9, 1),  # zone touch, no full mitigation
            ("10:08", 100.0, 100.7, 1),
        )
        expected_entry = ts("10:08")
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                result = run(frame, event(1), variant)
                self.assertEqual(len(result), 1)
                row = result.iloc[0]
                self.assertEqual(row["strategy"], variant)
                self.assertEqual(row["signal_time"], ts("10:07"))
                self.assertEqual(row["entry_bar_end_time"], expected_entry)
                self.assertEqual(int(row["direction"]), 1)
                self.assertEqual(row["fvg_id"], "fvg-1")
                self.assertEqual(float(row["fvg_lower"]), 100.0)
                self.assertEqual(float(row["fvg_upper"]), 101.0)
                self.assertEqual(float(row["fvg_ce"]), 100.5)
                self.assertEqual(
                    row["signal_reason"],
                    "fvg_balance_touch" if variant.endswith("balance") else "fvg_zone_touch",
                )

    def test_valid_bearish_fvg_produces_candidate_for_both_strategies(self):
        frame = bars(
            ("10:05", 100.3, 100.9, 0),
            ("10:06", 100.0, 100.8, -1),  # zone touch only
            ("10:07", 100.1, 100.9, -1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                result = run(frame, event(-1), variant)
                self.assertEqual(len(result), 1)
                self.assertEqual(result.iloc[0]["signal_time"], ts("10:06"))
                self.assertEqual(result.iloc[0]["entry_bar_end_time"], ts("10:07"))

    def test_partial_mitigation_remains_eligible(self):
        frame = bars(
            ("10:05", 100.1, 100.7, 0),   # inside zone, above lower: partial only
            ("10:06", 100.2, 100.8, 0),   # still no full mitigation, no trend
            ("10:07", 100.1, 100.6, 1),   # eligible zone + CE touch, still partial
            ("10:08", 100.2, 100.6, 1),
        )
        for variant in ("trend_fvg", "trend_fvg_balance"):
            with self.subTest(variant=variant):
                result = run(frame, event(1), variant)
                self.assertEqual(len(result), 1)
                self.assertEqual(result.iloc[0]["signal_time"], ts("10:07"))
                self.assertEqual(result.iloc[0]["entry_bar_end_time"], ts("10:08"))

    def test_zone_touch_without_ce_touch_is_balance_specific(self):
        # Bullish zone touched but centre (100.5) never traded: trend_fvg eligible,
        # trend_fvg_balance must wait for a real CE touch.
        frame = bars(
            ("10:05", 100.2, 100.45, 1),   # zone touch, no CE touch, no full mitigation
            ("10:06", 100.2, 100.4, 1),
            ("10:07", 100.3, 100.6, 1),    # CE touched
            ("10:08", 100.4, 100.7, 1),
        )
        ev = event(1, ce=100.5)
        zone = run(frame, ev, "trend_fvg")
        balance = run(frame, ev, "trend_fvg_balance")
        self.assertEqual(len(zone), 1)
        self.assertEqual(zone.iloc[0]["signal_time"], ts("10:05"))
        self.assertEqual(len(balance), 1)
        self.assertEqual(balance.iloc[0]["signal_time"], ts("10:07"))

    def test_bar_at_detected_at_is_not_evaluated(self):
        # A bar whose low pierces the lower boundary but sits at detected_at is ignored.
        frame = bars(
            ("09:55", 99.0, 100.4, 1),
            ("10:05", 100.1, 100.9, 1),
            ("10:06", 100.2, 100.9, 1),
        )
        result = run(frame, event(1, detected="09:55"), "trend_fvg")
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["signal_time"], ts("10:05"))
        self.assertEqual(result.iloc[0]["entry_bar_end_time"], ts("10:06"))


if __name__ == "__main__":
    unittest.main()
