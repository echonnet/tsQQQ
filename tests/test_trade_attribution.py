#!/usr/bin/env python3
"""Focused tests for Train/Validation-only trade attribution."""
from __future__ import annotations

import unittest

import pandas as pd

from scripts import attribute_train_validation as attribution


class TradeAttributionTests(unittest.TestCase):
    def test_high_vol_time_window_is_half_open(self):
        times = pd.to_datetime(
            [
                "2026-12-03 10:59:00-05:00",
                "2026-12-03 11:00:00-05:00",
                "2026-12-03 11:59:00-05:00",
                "2026-12-03 12:00:00-05:00",
            ],
            utc=True,
        ).tz_convert("America/New_York")
        frame = pd.DataFrame(
            {
                "signal_time": times,
                "atr_pct_bps": [20.0, 20.0, 18.0, 20.0],
            }
        )

        result = attribution.classify_stratum(frame, threshold_bps=18.2917)

        self.assertEqual(
            result["stratum"].tolist(),
            [
                "high_vol_other_time",
                "high_vol_11_12",
                "other_vol_11_12",
                "high_vol_other_time",
            ],
        )

    def test_summary_strata_exclude_trades_outside_the_primary_time_window(self):
        frame = pd.DataFrame(
            {
                "in_11_12_et": [True, True, False],
                "stratum": [
                    "high_vol_11_12",
                    "other_vol_11_12",
                    "high_vol_other_time",
                ],
            }
        )

        groups = dict(attribution.frames_by_stratum(frame))

        self.assertEqual(len(groups["all_11_12"]), 2)
        self.assertEqual(len(groups["high_vol_11_12"]), 1)
        self.assertEqual(len(groups["other_vol_11_12"]), 1)
        self.assertNotIn("high_vol_other_time", groups)

    def test_validation_cutoff_rejects_historical_oos_date(self):
        allowed = pd.DataFrame({"session_date": ["2025-04-24"]})
        forbidden = pd.DataFrame({"session_date": ["2025-04-25"]})

        attribution.assert_tv_dates(allowed, "allowed fixture")
        with self.assertRaises(ValueError):
            attribution.assert_tv_dates(forbidden, "forbidden fixture")

    def test_q5_asof_join_does_not_cross_session_dates(self):
        q5 = pd.DataFrame(
            {
                "session_date": ["2024-01-02"],
                "timestamp_et": pd.to_datetime(
                    ["2024-01-02 11:00:00-05:00"], utc=True
                ).tz_convert("America/New_York"),
                "atr14": [1.0],
                "close": [100.0],
            }
        )
        trades = pd.DataFrame(
            {
                "session_date": ["2024-01-02", "2024-01-03"],
                "signal_time": pd.to_datetime(
                    ["2024-01-02 11:01:00-05:00", "2024-01-03 11:01:00-05:00"],
                    utc=True,
                ).tz_convert("America/New_York"),
            }
        )

        result = attribution.attach_q5_at_time(trades, q5, "signal_time", "test")

        self.assertAlmostEqual(result.loc[0, "test_atr_pct_bps"], 100.0)
        self.assertTrue(pd.isna(result.loc[1, "test_atr_pct_bps"]))

    def test_cost_components_reconcile_to_existing_net_r(self):
        frame = pd.DataFrame(
            {
                "entry_price_mid": [100.0],
                "exit_price_mid": [101.0],
                "shares": [1],
                "gross_pnl_usd": [1.0],
                "total_cost_usd": [0.1809],
                "initial_risk_usd": [1.0],
                "net_r": [0.8191],
            }
        )

        result = attribution.add_cost_components(frame)

        self.assertAlmostEqual(
            result.loc[0, "spread_cost_usd"]
            + result.loc[0, "slippage_cost_usd"]
            + result.loc[0, "fee_proxy_cost_usd"],
            result.loc[0, "total_cost_usd"],
            places=12,
        )
        self.assertLess(result.loc[0, "net_r_reconciliation_error"], 1e-12)

    def test_bootstrap_is_reproducible_and_day_clustered(self):
        frame = pd.DataFrame(
            {
                "session_date": ["d1", "d1", "d2", "d2"],
                "net_r": [-1.0, 1.0, 0.5, 1.5],
            }
        )

        first = attribution.cluster_bootstrap_ci(frame, "net_r", seed=17, replicates=200)
        second = attribution.cluster_bootstrap_ci(frame, "net_r", seed=17, replicates=200)

        self.assertEqual(first, second)
        self.assertLessEqual(first[0], frame["net_r"].mean())
        self.assertGreaterEqual(first[1], frame["net_r"].mean())

    def test_paired_outcomes_treat_floating_point_noise_as_equal(self):
        better, equal, worse = attribution.paired_outcome_fractions(
            pd.Series([0.25, 1e-14, 0.0, -0.5, -1e-14])
        )

        self.assertAlmostEqual(better, 0.2)
        self.assertAlmostEqual(equal, 0.6)
        self.assertAlmostEqual(worse, 0.2)

    def test_instrument_summary_keeps_tqqq_and_sqqq_separate(self):
        frame = pd.DataFrame(
            {
                "in_11_12_et": [True, True, False],
                "strategy": ["trend", "trend", "trend"],
                "split": ["train", "train", "train"],
                "stratum": ["high_vol_11_12", "high_vol_11_12", "high_vol_other_time"],
                "instrument": ["US.TQQQ", "US.SQQQ", "US.TQQQ"],
                "session_date": ["d1", "d2", "d3"],
                "gross_r": [0.5, -0.5, 1.0],
                "cost_r": [0.2, 0.2, 0.2],
                "net_r": [0.3, -0.7, 0.8],
                "net_pnl_usd": [0.3, -0.7, 0.8],
                "exit_reason": ["TARGET", "STOP", "TARGET"],
                "hold_minutes": [10.0, 20.0, 30.0],
            }
        )

        result = attribution.summarize_instruments(frame)

        self.assertEqual(set(result["instrument"]), {"US.TQQQ", "US.SQQQ"})
        self.assertEqual(result["trades"].sum(), 2)
        rates = result.set_index("instrument")["net_win_rate"].to_dict()
        self.assertEqual(rates, {"US.SQQQ": 0.0, "US.TQQQ": 1.0})


if __name__ == "__main__":
    unittest.main()
