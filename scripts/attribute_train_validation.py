#!/usr/bin/env python3
"""Attribute existing tsQQQ Train/Validation trades without rerunning strategies or reading OOS."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
TZ = "America/New_York"
TRAIN_START = "2018-11-27"
TRAIN_END = "2023-09-14"
VALIDATION_START = "2023-09-15"
VALIDATION_END = "2025-04-24"
MAX_ALLOWED_DATE = VALIDATION_END
HIGH_VOL_QUANTILE = 2.0 / 3.0
HIGH_VOL_SAMPLE_START_MINUTE = 10 * 60 + 40
HIGH_VOL_SAMPLE_END_MINUTE = 15 * 60 + 30
STRATUM_START_MINUTE = 11 * 60
STRATUM_END_MINUTE = 12 * 60
BOOTSTRAP_REPLICATES = 2000
BOOTSTRAP_SEED = 20261204

TRADE_FILES = {
    ("trend", "train"): "results/trades/trend_base_train.csv",
    ("trend", "validation"): "results/trades/trend_base_validation.csv",
    ("trend_fvg", "train"): "results/trades/trend_fvg_base_train.csv",
    ("trend_fvg", "validation"): "results/trades/trend_fvg_base_validation.csv",
    ("trend_fvg_balance", "train"): "results/trades/trend_fvg_balance_base_train.csv",
    ("trend_fvg_balance", "validation"): "results/trades/trend_fvg_balance_base_validation.csv",
}
CANDIDATE_FILES = {
    "trend_fvg": "research/fvg-study/evidence/corrected_trend_fvg_candidates_train_validation.csv",
    "trend_fvg_balance": "research/fvg-study/evidence/corrected_trend_fvg_balance_candidates_train_validation.csv",
}
PAIR_FILE = "research/fvg-study/evidence/balance_paired_trades.csv"
Q5_FILE = "data/derived/features/US_QQQ_5m_features.parquet"
ONE_MINUTE_FILES = {
    "US.QQQ": "data/derived/US_QQQ_1m_complete_sessions.parquet",
    "US.TQQQ": "data/derived/US_TQQQ_1m_complete_sessions.parquet",
    "US.SQQQ": "data/derived/US_SQQQ_1m_complete_sessions.parquet",
}
PRIOR_ISOLATED_STRATUM_COUNTS = {
    ("trend", "train"): 415,
    ("trend", "validation"): 100,
    ("trend_fvg", "train"): 58,
    ("trend_fvg", "validation"): 14,
    ("trend_fvg_balance", "train"): 33,
    ("trend_fvg_balance", "validation"): 11,
}
DATETIME_COLUMNS = ["signal_time", "entry_time", "entry_bar_end_time", "exit_time"]


def parse_et(values: pd.Series) -> pd.Series:
    return pd.to_datetime(values, utc=True).dt.tz_convert(TZ)


def assert_tv_dates(frame: pd.DataFrame, name: str, date_col: str = "session_date") -> None:
    if frame.empty:
        raise ValueError(f"{name} is empty")
    dates = frame[date_col].astype(str)
    if dates.min() < TRAIN_START or dates.max() > MAX_ALLOWED_DATE:
        raise ValueError(
            f"{name} escaped Train/Validation date guard: {dates.min()}..{dates.max()}"
        )


def read_filtered_parquet(path: Path, columns: list[str]) -> pd.DataFrame:
    frame = pd.read_parquet(
        path,
        engine="pyarrow",
        columns=columns,
        filters=[
            ("session_date", ">=", TRAIN_START),
            ("session_date", "<=", MAX_ALLOWED_DATE),
        ],
    )
    frame["session_date"] = frame["session_date"].astype(str)
    frame["timestamp_et"] = pd.to_datetime(frame["timestamp_et"], utc=True).dt.tz_convert(TZ)
    assert_tv_dates(frame, str(path))
    return frame


def load_q5_features() -> pd.DataFrame:
    frame = read_filtered_parquet(
        ROOT / Q5_FILE,
        ["timestamp_et", "session_date", "atr14", "close"],
    )
    return frame.sort_values("timestamp_et").reset_index(drop=True)


def load_one_minute(symbol: str) -> pd.DataFrame:
    frame = read_filtered_parquet(
        ROOT / ONE_MINUTE_FILES[symbol],
        ["timestamp_et", "session_date", "open", "close"],
    )
    return frame.sort_values("timestamp_et").reset_index(drop=True)


def compute_high_vol_threshold(q5: pd.DataFrame) -> float:
    train = q5[q5["session_date"].between(TRAIN_START, TRAIN_END)].copy()
    minute = train["timestamp_et"].dt.hour * 60 + train["timestamp_et"].dt.minute
    sample = train[
        minute.between(HIGH_VOL_SAMPLE_START_MINUTE, HIGH_VOL_SAMPLE_END_MINUTE)
        & train["atr14"].notna()
        & train["close"].gt(0)
    ]
    if sample.empty:
        raise ValueError("No Train observations available for the frozen volatility threshold")
    return float((sample["atr14"] / sample["close"]).quantile(HIGH_VOL_QUANTILE) * 10000.0)


def attach_q5_at_time(
    frame: pd.DataFrame, q5: pd.DataFrame, time_col: str, prefix: str
) -> pd.DataFrame:
    left = frame.copy()
    left["__row_order"] = np.arange(len(left))
    right = q5[
        ["session_date", "timestamp_et", "atr14", "close"]
    ].rename(
        columns={
            "timestamp_et": f"{prefix}_atr_timestamp_et",
            "atr14": f"{prefix}_atr14",
            "close": f"{prefix}_qqq_close",
        }
    )
    left = left.sort_values(time_col)
    right = right.sort_values(f"{prefix}_atr_timestamp_et")
    merged = pd.merge_asof(
        left,
        right,
        left_on=time_col,
        right_on=f"{prefix}_atr_timestamp_et",
        by="session_date",
        direction="backward",
        tolerance=pd.Timedelta(minutes=5),
    )
    merged = merged.sort_values("__row_order").drop(columns="__row_order")
    merged[f"{prefix}_atr_pct_bps"] = (
        merged[f"{prefix}_atr14"] / merged[f"{prefix}_qqq_close"] * 10000.0
    )
    return merged


def classify_stratum(frame: pd.DataFrame, threshold_bps: float, time_col: str = "signal_time") -> pd.DataFrame:
    result = frame.copy()
    minute = result[time_col].dt.hour * 60 + result[time_col].dt.minute
    in_window = minute.ge(STRATUM_START_MINUTE) & minute.lt(STRATUM_END_MINUTE)
    high_vol = result["atr_pct_bps"].ge(threshold_bps)
    result["in_11_12_et"] = in_window
    result["high_vol"] = high_vol
    result["stratum"] = np.select(
        [
            high_vol & in_window,
            ~high_vol & in_window,
            high_vol & ~in_window,
        ],
        [
            "high_vol_11_12",
            "other_vol_11_12",
            "high_vol_other_time",
        ],
        default="other",
    )
    return result


def load_trades() -> pd.DataFrame:
    frames = []
    for (strategy, split), relative_path in TRADE_FILES.items():
        path = ROOT / relative_path
        frame = pd.read_csv(path)
        if frame.empty:
            raise ValueError(f"Expected existing Train/Validation trades in {relative_path}")
        for column in DATETIME_COLUMNS:
            frame[column] = parse_et(frame[column])
        frame["session_date"] = frame["session_date"].astype(str)
        if set(frame["split"].astype(str)) != {split}:
            raise ValueError(f"Unexpected split label in {relative_path}")
        if set(frame["strategy"].astype(str)) != {strategy}:
            raise ValueError(f"Unexpected strategy label in {relative_path}")
        if set(frame["cost_scenario"].astype(str)) != {"base"}:
            raise ValueError(f"Non-base cost scenario found in {relative_path}")
        assert_tv_dates(frame, relative_path)
        if split == "train" and frame["session_date"].max() > TRAIN_END:
            raise ValueError(f"Train file crossed the frozen Train boundary: {relative_path}")
        if split == "validation" and frame["session_date"].min() < VALIDATION_START:
            raise ValueError(f"Validation file crossed the frozen Validation boundary: {relative_path}")
        frames.append(frame)
    trades = pd.concat(frames, ignore_index=True)
    direction_map = {"BULLISH_QQQ": 1, "BEARISH_QQQ": -1}
    trades["direction_sign"] = trades["direction"].map(direction_map)
    if trades["direction_sign"].isna().any():
        raise ValueError("Unknown QQQ direction in existing trade file")
    trades["entry_latency_min"] = (
        trades["entry_time"] - trades["signal_time"]
    ).dt.total_seconds() / 60.0
    trades["execution_label_offset_min"] = (
        trades["entry_bar_end_time"] - trades["signal_time"]
    ).dt.total_seconds() / 60.0
    return trades


def load_candidates() -> pd.DataFrame:
    frames = []
    for strategy, relative_path in CANDIDATE_FILES.items():
        frame = pd.read_csv(ROOT / relative_path)
        for column in ["signal_time", "entry_bar_end_time", "fvg_detected_at", "fvg_expires_at"]:
            frame[column] = parse_et(frame[column])
        frame["session_date"] = frame["session_date"].astype(str)
        frame["direction_sign"] = frame["direction"].astype(int)
        frame["strategy"] = strategy
        assert_tv_dates(frame, relative_path)
        frames.append(
            frame[
                [
                    "strategy",
                    "session_date",
                    "signal_time",
                    "direction_sign",
                    "fvg_id",
                    "fvg_detected_at",
                    "fvg_expires_at",
                ]
            ]
        )
    return pd.concat(frames, ignore_index=True)


def join_bar(
    frame: pd.DataFrame,
    bars: pd.DataFrame,
    time_col: str,
    prefix: str,
    fields: list[str],
) -> pd.DataFrame:
    lookup = bars[["session_date", "timestamp_et", *fields]].rename(
        columns={
            "timestamp_et": time_col,
            **{field: f"{prefix}_{field}" for field in fields},
        }
    )
    return frame.merge(
        lookup,
        on=["session_date", time_col],
        how="left",
        validate="many_to_one",
    )


def attach_execution_alignment(
    trades: pd.DataFrame,
    qqq_bars: pd.DataFrame,
    execution_bars: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    result = join_bar(trades, qqq_bars, "signal_time", "qqq_signal", ["open", "close"])
    result = join_bar(result, qqq_bars, "entry_bar_end_time", "qqq_entry", ["open", "close"])
    parts = []
    for instrument, group in result.groupby("instrument", sort=False):
        if instrument not in execution_bars:
            raise ValueError(f"Unexpected execution instrument: {instrument}")
        part = join_bar(group, execution_bars[instrument], "signal_time", "etf_prev", ["close"])
        part = join_bar(
            part,
            execution_bars[instrument],
            "entry_bar_end_time",
            "etf_entry",
            ["open", "close"],
        )
        parts.append(part)
    result = pd.concat(parts, ignore_index=True).sort_values(
        ["strategy", "split", "session_date", "signal_time"]
    )
    result["entry_open_match_bps"] = (
        result["etf_entry_open"] / result["entry_price_mid"] - 1.0
    ) * 10000.0
    result["qqq_signal_minute_signed_return_bps"] = (
        result["direction_sign"] * (result["qqq_signal_close"] / result["qqq_signal_open"] - 1.0) * 10000.0
    )
    result["qqq_boundary_gap_bps"] = (
        result["direction_sign"] * (result["qqq_entry_open"] / result["qqq_signal_close"] - 1.0) * 10000.0
    )
    result["etf_boundary_gap_bps"] = (
        result["etf_entry_open"] / result["etf_prev_close"] - 1.0
    ) * 10000.0
    result["qqq_entry_minute_signed_return_bps"] = (
        result["direction_sign"] * (result["qqq_entry_close"] / result["qqq_entry_open"] - 1.0) * 10000.0
    )
    result["etf_entry_minute_return_bps"] = (
        result["etf_entry_close"] / result["etf_entry_open"] - 1.0
    ) * 10000.0
    result["etf_vs_3x_qqq_residual_bps"] = (
        result["etf_entry_minute_return_bps"] - 3.0 * result["qqq_entry_minute_signed_return_bps"]
    )
    result["etf_boundary_vs_3x_qqq_bps"] = (
        result["etf_boundary_gap_bps"] - 3.0 * result["qqq_boundary_gap_bps"]
    )
    result["execution_data_complete"] = result[
        [
            "qqq_signal_open",
            "qqq_signal_close",
            "qqq_entry_open",
            "qqq_entry_close",
            "etf_prev_close",
            "etf_entry_open",
            "etf_entry_close",
        ]
    ].notna().all(axis=1)
    result["instrument_mapping_ok"] = np.where(
        result["direction_sign"].eq(1),
        result["instrument"].eq("US.TQQQ"),
        result["instrument"].eq("US.SQQQ"),
    )
    result["entry_open_exact_match"] = np.isclose(
        result["entry_price_mid"], result["etf_entry_open"], rtol=0.0, atol=1e-10
    )
    return result


def add_cost_components(trades: pd.DataFrame) -> pd.DataFrame:
    result = trades.copy()
    costs = json.loads((ROOT / "config.json").read_text())["costs"]["base"]
    round_trip_value = (
        result["entry_price_mid"] + result["exit_price_mid"]
    ) * result["shares"]
    for component, config_key in (
        ("spread", "spread_bps_per_side"),
        ("slippage", "slippage_bps_per_side"),
        ("fee_proxy", "fees_bps_per_side"),
    ):
        result[f"{component}_cost_usd"] = (
            round_trip_value * float(costs[config_key]) / 10000.0
        )
    result["gross_r"] = result["gross_pnl_usd"] / result["initial_risk_usd"]
    result["cost_r"] = result["total_cost_usd"] / result["initial_risk_usd"]
    result["cost_bps_roundtrip"] = (
        result["total_cost_usd"] / (result["entry_price_mid"] * result["shares"]) * 10000.0
    )
    result["net_r_reconciliation_error"] = (
        (result["gross_pnl_usd"] - result["total_cost_usd"]) / result["initial_risk_usd"]
        - result["net_r"]
    ).abs()
    return result


def paired_outcome_fractions(
    values: pd.Series, tolerance: float = 1e-9
) -> tuple[float, float, float]:
    numeric = values.to_numpy(dtype=float)
    better = numeric > tolerance
    worse = numeric < -tolerance
    equal = ~(better | worse)
    return float(better.mean()), float(equal.mean()), float(worse.mean())


def cluster_bootstrap_ci(
    frame: pd.DataFrame,
    value_column: str,
    seed: int,
    replicates: int = BOOTSTRAP_REPLICATES,
) -> tuple[float | None, float | None]:
    day_groups = [
        group[value_column].dropna().to_numpy(dtype=float)
        for _, group in frame.groupby("session_date", sort=True)
    ]
    day_groups = [values for values in day_groups if len(values)]
    if len(day_groups) < 2:
        return None, None
    rng = np.random.default_rng(seed)
    estimates = np.empty(replicates, dtype=float)
    for index in range(replicates):
        selected = rng.integers(0, len(day_groups), size=len(day_groups))
        sample = np.concatenate([day_groups[item] for item in selected])
        estimates[index] = float(sample.mean())
    low, high = np.quantile(estimates, [0.025, 0.975])
    return float(low), float(high)


STRATA = ["high_vol_11_12", "other_vol_11_12"]


def frames_by_stratum(frame: pd.DataFrame):
    in_window = frame[frame["in_11_12_et"]]
    yield "all_11_12", in_window
    for stratum in STRATA:
        yield stratum, in_window[in_window["stratum"].eq(stratum)]


def summarize_trades(trades: pd.DataFrame) -> pd.DataFrame:
    rows = []
    seed_offset = 0
    for (strategy, split), subset in trades.groupby(["strategy", "split"], sort=True):
        for stratum, group in frames_by_stratum(subset):
            if group.empty:
                continue
            low, high = cluster_bootstrap_ci(
                group, "net_r", BOOTSTRAP_SEED + seed_offset
            )
            seed_offset += 1
            prior_isolated_count = (
                PRIOR_ISOLATED_STRATUM_COUNTS.get((strategy, split))
                if stratum == "high_vol_11_12"
                else None
            )
            rows.append(
                {
                    "strategy": strategy,
                    "split": split,
                    "stratum": stratum,
                    "trades": len(group),
                    "prior_isolated_stratum_trade_count": prior_isolated_count,
                    "difference_vs_prior_isolated_stratum": (
                        len(group) - prior_isolated_count
                        if prior_isolated_count is not None
                        else None
                    ),
                    "active_days": group["session_date"].nunique(),
                    "mean_gross_r": group["gross_r"].mean(),
                    "mean_cost_r": group["cost_r"].mean(),
                    "mean_net_r": group["net_r"].mean(),
                    "median_net_r": group["net_r"].median(),
                    "net_r_ci_low": low,
                    "net_r_ci_high": high,
                    "net_win_rate": group["net_pnl_usd"].gt(0).mean(),
                    "mean_hold_min": group["hold_minutes"].mean(),
                    "median_hold_min": group["hold_minutes"].median(),
                    "stop_count": group["exit_reason"].eq("STOP").sum(),
                    "target_count": group["exit_reason"].eq("TARGET").sum(),
                    "eod_count": group["exit_reason"].eq("EOD").sum(),
                    "ambiguous_stop_target_count": group["same_bar_stop_target_ambiguous"].astype(bool).sum(),
                }
            )
    return pd.DataFrame(rows)


def summarize_exits(trades: pd.DataFrame) -> pd.DataFrame:
    trades = trades[trades["in_11_12_et"]].copy()
    rows = []
    for keys, group in trades.groupby(
        ["strategy", "split", "stratum", "instrument", "exit_reason"], sort=True
    ):
        strategy, split, stratum, instrument, reason = keys
        rows.append(
            {
                "strategy": strategy,
                "split": split,
                "stratum": stratum,
                "instrument": group["instrument"].iloc[0],
                "exit_reason": reason,
                "trades": len(group),
                "share": len(group) / int(
                    (
                        (trades["strategy"] == strategy)
                        & (trades["split"] == split)
                        & (trades["stratum"] == stratum)
                        & (trades["instrument"] == instrument)
                    ).sum()
                ),
                "mean_gross_r": group["gross_r"].mean(),
                "mean_net_r": group["net_r"].mean(),
                "net_win_rate": group["net_pnl_usd"].gt(0).mean(),
                "mean_hold_min": group["hold_minutes"].mean(),
                "median_hold_min": group["hold_minutes"].median(),
                "ambiguous_stop_target_count": group["same_bar_stop_target_ambiguous"].astype(bool).sum(),
            }
        )
    return pd.DataFrame(rows)


def summarize_instruments(trades: pd.DataFrame) -> pd.DataFrame:
    window = trades[trades["in_11_12_et"]].copy()
    rows = []
    seed_offset = 500
    for keys, group in window.groupby(
        ["strategy", "split", "stratum", "instrument"], sort=True
    ):
        strategy, split, stratum, instrument = keys
        low, high = cluster_bootstrap_ci(
            group, "net_r", BOOTSTRAP_SEED + seed_offset
        )
        seed_offset += 1
        rows.append(
            {
                "strategy": strategy,
                "split": split,
                "stratum": stratum,
                "instrument": instrument,
                "trades": len(group),
                "mean_gross_r": group["gross_r"].mean(),
                "mean_cost_r": group["cost_r"].mean(),
                "mean_net_r": group["net_r"].mean(),
                "median_net_r": group["net_r"].median(),
                "net_r_ci_low": low,
                "net_r_ci_high": high,
                "net_win_rate": group["net_pnl_usd"].gt(0).mean(),
                "stop_rate": group["exit_reason"].eq("STOP").mean(),
                "target_rate": group["exit_reason"].eq("TARGET").mean(),
                "mean_hold_min": group["hold_minutes"].mean(),
            }
        )
    return pd.DataFrame(rows)


def summarize_costs(trades: pd.DataFrame) -> pd.DataFrame:
    trades = trades[trades["in_11_12_et"]].copy()
    rows = []
    for keys, group in trades.groupby(["strategy", "split", "stratum"], sort=True):
        strategy, split, stratum = keys
        rows.append(
            {
                "strategy": strategy,
                "split": split,
                "stratum": stratum,
                "trades": len(group),
                "mean_spread_cost_usd": group["spread_cost_usd"].mean(),
                "mean_slippage_cost_usd": group["slippage_cost_usd"].mean(),
                "mean_fee_proxy_cost_usd": group["fee_proxy_cost_usd"].mean(),
                "mean_total_cost_usd": group["total_cost_usd"].mean(),
                "total_cost_usd": group["total_cost_usd"].sum(),
                "mean_cost_r": group["cost_r"].mean(),
                "mean_cost_bps_roundtrip": group["cost_bps_roundtrip"].mean(),
                "mean_gross_r": group["gross_r"].mean(),
                "mean_net_r": group["net_r"].mean(),
                "mean_net_r_drag": (group["gross_r"] - group["net_r"]).mean(),
                "max_net_r_reconciliation_error": group["net_r_reconciliation_error"].max(),
            }
        )
    return pd.DataFrame(rows)


def summarize_execution(trades: pd.DataFrame) -> pd.DataFrame:
    trades = trades[trades["in_11_12_et"]].copy()
    rows = []
    for keys, group in trades.groupby(
        ["strategy", "split", "stratum", "instrument"], sort=True
    ):
        strategy, split, stratum, instrument = keys
        paired = group[
            ["qqq_entry_minute_signed_return_bps", "etf_entry_minute_return_bps"]
        ].dropna()
        corr = (
            paired.corr().iloc[0, 1]
            if len(paired) >= 2 and paired.nunique().min() > 1
            else np.nan
        )
        direction_rows = paired[
            paired["qqq_entry_minute_signed_return_bps"].ne(0)
            & paired["etf_entry_minute_return_bps"].ne(0)
        ]
        rows.append(
            {
                "strategy": strategy,
                "split": split,
                "stratum": stratum,
                "instrument": instrument,
                "trades": len(group),
                "complete_execution_bars": int(group["execution_data_complete"].sum()),
                "instrument_mapping_ok": bool(group["instrument_mapping_ok"].all()),
                "entry_open_exact_matches": int(group["entry_open_exact_match"].sum()),
                "max_abs_entry_open_mismatch_bps": group["entry_open_match_bps"].abs().max(),
                "median_qqq_signal_minute_signed_bps": group["qqq_signal_minute_signed_return_bps"].median(),
                "median_qqq_boundary_gap_bps": group["qqq_boundary_gap_bps"].median(),
                "median_etf_boundary_gap_bps": group["etf_boundary_gap_bps"].median(),
                "median_qqq_entry_minute_signed_bps": group["qqq_entry_minute_signed_return_bps"].median(),
                "median_etf_entry_minute_return_bps": group["etf_entry_minute_return_bps"].median(),
                "median_etf_vs_3x_qqq_residual_bps": group["etf_vs_3x_qqq_residual_bps"].median(),
                "entry_minute_return_correlation": corr,
                "entry_minute_direction_agreement": (
                    np.sign(direction_rows["qqq_entry_minute_signed_return_bps"])
                    == np.sign(direction_rows["etf_entry_minute_return_bps"])
                ).mean() if len(direction_rows) else np.nan,
            }
        )
    return pd.DataFrame(rows)


def summarize_fvg_timing(trades: pd.DataFrame) -> pd.DataFrame:
    trades = trades[trades["in_11_12_et"]].copy()
    fvg = trades[trades["strategy"].isin(CANDIDATE_FILES)].copy()
    fvg = fvg[fvg["fvg_detected_at"].notna()]
    rows = []
    for keys, group in fvg.groupby(["strategy", "split", "stratum"], sort=True):
        strategy, split, stratum = keys
        rows.append(
            {
                "strategy": strategy,
                "split": split,
                "stratum": stratum,
                "trades": len(group),
                "mean_fvg_age_min": group["fvg_age_min"].mean(),
                "median_fvg_age_min": group["fvg_age_min"].median(),
                "p90_fvg_age_min": group["fvg_age_min"].quantile(0.90),
                "mean_expiry_remaining_min": group["fvg_expiry_remaining_min"].mean(),
                "median_entry_latency_min": group["entry_latency_min"].median(),
                "median_execution_label_offset_min": group["execution_label_offset_min"].median(),
            }
        )
    return pd.DataFrame(rows)


def summarize_balance_pairs(q5: pd.DataFrame, threshold_bps: float) -> pd.DataFrame:
    pairs = pd.read_csv(ROOT / PAIR_FILE)
    for column in ["signal_time_zone", "entry_time_zone", "signal_time_balance", "entry_time_balance"]:
        pairs[column] = parse_et(pairs[column])
    pairs["session_date"] = pairs["session_date"].astype(str)
    if not set(pairs["split"].astype(str)).issubset({"train", "validation"}):
        raise ValueError("Paired evidence contains a non-Train/Validation split")
    assert_tv_dates(pairs, PAIR_FILE)
    pairs = attach_q5_at_time(pairs, q5, "signal_time_zone", "zone")
    pairs = attach_q5_at_time(pairs, q5, "signal_time_balance", "balance")
    for prefix, time_col in (("zone", "signal_time_zone"), ("balance", "signal_time_balance")):
        minute = pairs[time_col].dt.hour * 60 + pairs[time_col].dt.minute
        pairs[f"{prefix}_high_vol"] = pairs[f"{prefix}_atr_pct_bps"].ge(threshold_bps)
        pairs[f"{prefix}_in_11_12"] = minute.ge(STRATUM_START_MINUTE) & minute.lt(STRATUM_END_MINUTE)
    pairs["delay_min"] = (
        pairs["signal_time_balance"] - pairs["signal_time_zone"]
    ).dt.total_seconds() / 60.0
    pairs["entry_price_improvement_bps"] = (
        pairs["entry_price_mid_zone"] - pairs["entry_price_mid_balance"]
    ) / pairs["entry_price_mid_zone"] * 10000.0
    pairs["zone_anchor_high_vol_11_12"] = pairs["zone_high_vol"] & pairs["zone_in_11_12"]
    pairs["both_entries_high_vol_11_12"] = (
        pairs["zone_anchor_high_vol_11_12"]
        & pairs["balance_high_vol"]
        & pairs["balance_in_11_12"]
    )
    rows = []
    cohorts = {
        "all_pairs": pd.Series(True, index=pairs.index),
        "zone_anchor_high_vol_11_12": pairs["zone_anchor_high_vol_11_12"],
        "both_entries_high_vol_11_12": pairs["both_entries_high_vol_11_12"],
    }
    for split in ["train", "validation"]:
        split_frame = pairs[pairs["split"].eq(split)]
        for cohort, mask in cohorts.items():
            group = split_frame.loc[mask.reindex(split_frame.index, fill_value=False)].copy()
            if group.empty:
                continue
            low, high = cluster_bootstrap_ci(
                group, "delta_net_r", BOOTSTRAP_SEED + len(rows) + 100
            )
            rows.append(
                {
                    "split": split,
                    "cohort": cohort,
                    "paired_trades": len(group),
                    "active_days": group["session_date"].nunique(),
                    "mean_balance_delay_min": group["delay_min"].mean(),
                    "median_balance_delay_min": group["delay_min"].median(),
                    "mean_balance_entry_price_improvement_bps": group["entry_price_improvement_bps"].mean(),
                    "mean_zone_net_r": group["net_r_zone"].mean(),
                    "mean_balance_net_r": group["net_r_balance"].mean(),
                    "mean_balance_minus_zone_net_r": group["delta_net_r"].mean(),
                    "median_balance_minus_zone_net_r": group["delta_net_r"].median(),
                    "p25_delta_net_r": group["delta_net_r"].quantile(0.25),
                    "p75_delta_net_r": group["delta_net_r"].quantile(0.75),
                    "p90_delta_net_r": group["delta_net_r"].quantile(0.90),
                    "delta_net_r_ci_low": low,
                    "delta_net_r_ci_high": high,
                    "balance_better_fraction": paired_outcome_fractions(group["delta_net_r"])[0],
                    "balance_equal_fraction": paired_outcome_fractions(group["delta_net_r"])[1],
                    "balance_worse_fraction": paired_outcome_fractions(group["delta_net_r"])[2],
                }
            )
    return pd.DataFrame(rows)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def format_table(frame: pd.DataFrame, columns: list[str]) -> str:
    if frame.empty:
        return "_No observations._"
    return frame[columns].to_string(index=False)


def build_report(
    threshold_bps: float,
    summary: pd.DataFrame,
    exits: pd.DataFrame,
    costs: pd.DataFrame,
    execution: pd.DataFrame,
    instrument_summary: pd.DataFrame,
    fvg_timing: pd.DataFrame,
    pairs: pd.DataFrame,
    stale_trade_counts: dict[str, int],
) -> str:
    high = summary[summary["stratum"].eq("high_vol_11_12")]
    lines = [
        "# tsQQQ Trade Failure Attribution — Train / Validation",
        "",
        "## Scope and safeguards",
        "",
        "- Uses only the existing base-cost Train and Validation trade CSVs.",
        "- Market data is filtered to 2018-11-27 through 2025-04-24; no row after the frozen Validation boundary is returned to the analysis.",
        "- Does not read data/forward/, historical test_oos trade files, combined all-trades files, or aggregate diagnostics that may contain OOS.",
        "- Does not rerun signal generation, backtests, or previously adjudicated strategy hypotheses.",
        "- QQQ remains the signal instrument; bullish signals execute in TQQQ and bearish signals execute in SQQQ.",
        "- Trend remains fixed at 2-left / 2-right. Trend, Trend + FVG, and Trend + FVG Balance remain independent.",
        "",
        "## Source trade reconciliation",
        "",
        f"- Excluded {sum(stale_trade_counts.values())} pre-correction FVG trade rows that no longer match the corrected candidate evidence: {', '.join(f'{key}={value}' for key, value in sorted(stale_trade_counts.items())) or 'none'}.",
        "- Every excluded row is at or after 12:00 ET. The 11:00–12:00 cohort is therefore unaffected; no all-day performance summary is produced from these unreconciled trade files.",
        "",
        "## Method distinction from the frozen isolated-stratum study",
        "",
        "- The frozen study filtered high-volatility candidates before running the simulator; its 415/100 Trend, 58/14 FVG and 33/11 Balance trade counts are standalone stratum simulations.",
        "- This attribution filters already-executed full-day portfolio trades after simulation. Earlier trades and daily portfolio constraints can consume capacity, so the cohort is intentionally smaller and is not a rerun or a like-for-like count comparison.",
        "",
        "## Frozen stratum",
        "",
        f"- High-volatility threshold: {threshold_bps:.6f} bps, recomputed from Train-only QQQ 5m ATR(14)/close observations sampled 10:40–15:30 ET at the 2/3 quantile.",
        "- Primary time window: [11:00, 12:00) ET.",
        "",
        "## Primary high-volatility / time-window results",
        "",
        format_table(
            high,
            [
                "strategy", "split", "trades", "prior_isolated_stratum_trade_count", "difference_vs_prior_isolated_stratum",
                "active_days", "mean_gross_r", "mean_cost_r", "mean_net_r", "net_r_ci_low",
                "net_r_ci_high", "median_net_r", "net_win_rate", "mean_hold_min", "stop_count", "target_count", "eod_count",
            ],
        ),
        "",
        "## Same-window lower-volatility control",
        "",
        format_table(
            summary[summary["stratum"].eq("other_vol_11_12")],
            ["strategy", "split", "trades", "active_days", "mean_gross_r", "mean_cost_r",
             "mean_net_r", "net_r_ci_low", "net_r_ci_high", "net_win_rate", "mean_hold_min"],
        ),
        "",
        "## TQQQ / SQQQ result by instrument",
        "",
        format_table(
            instrument_summary[instrument_summary["stratum"].eq("high_vol_11_12")],
            ["strategy", "split", "instrument", "trades", "mean_gross_r", "mean_cost_r",
             "mean_net_r", "median_net_r", "net_r_ci_low", "net_r_ci_high",
             "net_win_rate", "stop_rate", "target_rate", "mean_hold_min"],
        ),
        "",
        "## Exit attribution",
        "",
        format_table(
            exits[exits["stratum"].eq("high_vol_11_12")],
            ["strategy", "split", "instrument", "exit_reason", "trades", "share", "mean_net_r", "mean_hold_min", "ambiguous_stop_target_count"],
        ),
        "",
        "## Cost attribution",
        "",
        format_table(
            costs[costs["stratum"].eq("high_vol_11_12")],
            ["strategy", "split", "trades", "mean_spread_cost_usd", "mean_slippage_cost_usd",
             "mean_fee_proxy_cost_usd", "mean_cost_r", "mean_cost_bps_roundtrip", "mean_gross_r", "mean_net_r"],
        ),
        "",
        "## QQQ-to-ETF execution-bar alignment",
        "",
        "- Across all 3,645 reconciled Train/Validation trades, all 3,645 have complete QQQ/ETF execution bars and the recorded entry price exactly matches the next ETF one-minute bar open; entry timestamp equals signal time and the bar-end label is one minute later.",
        "",
        format_table(
            execution[execution["stratum"].eq("high_vol_11_12")],
            ["strategy", "split", "instrument", "trades", "complete_execution_bars",
             "entry_open_exact_matches", "max_abs_entry_open_mismatch_bps",
             "median_qqq_entry_minute_signed_bps", "median_etf_entry_minute_return_bps",
             "median_etf_vs_3x_qqq_residual_bps", "entry_minute_return_correlation", "entry_minute_direction_agreement"],
        ),
        "",
        "## FVG entry timing",
        "",
        format_table(
            fvg_timing[fvg_timing["stratum"].eq("high_vol_11_12")],
            ["strategy", "split", "trades", "mean_fvg_age_min", "median_fvg_age_min",
             "p90_fvg_age_min", "mean_expiry_remaining_min", "median_entry_latency_min",
             "median_execution_label_offset_min"],
        ),
        "",
        "## FVG Zone versus Balance paired actual trades",
        "",
        format_table(
            pairs[pairs["cohort"].ne("all_pairs")],
            ["split", "cohort", "paired_trades", "active_days", "mean_balance_delay_min",
             "mean_balance_entry_price_improvement_bps", "mean_balance_minus_zone_net_r",
             "median_balance_minus_zone_net_r", "p25_delta_net_r", "p75_delta_net_r",
             "delta_net_r_ci_low", "delta_net_r_ci_high", "balance_better_fraction",
             "balance_equal_fraction", "balance_worse_fraction"],
        ),
        "",
        "## Interpretation limits",
        "",
        "- One-minute OHLCV verifies the simulator's selected ETF open against the source bar; it does not prove a real broker fill or measure queue position.",
        "- Historical bid/ask is unavailable. Spread, slippage and fee proxy remain modeled at 5 / 3 / 1 bps per side; cost decomposition is arithmetic over that existing model, not observed execution cost.",
        "- Balance-versus-Zone paired differences use a 1e-9 R tolerance when classifying better / equal / worse outcomes, preventing floating-point noise from counting identical outcomes as improvements.",
        "- The ETF-versus-3x-QQQ one-minute residual is descriptive. Daily-reset leveraged ETFs are not expected to track exactly 3x over every minute.",
        "- Stop/target ordering inside a one-minute bar is unknown; the existing stop-first assumption is retained.",
        "- Small FVG and Balance samples require wide uncertainty. These results are attribution, not evidence of a deployable edge.",
        "- The fixed-fee stress scenario has no eligible trades: its USD 0.99 fee per order implies USD 1.98 round-trip fixed fees against a USD 1.00 planned-risk budget. The stress trade CSVs contain headers only, so no stress-scenario expectancy is inferred.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Attribute existing Train/Validation trades without reading OOS data."
    )
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    if args.output_dir:
        output = Path(args.output_dir)
        if not output.is_absolute():
            output = ROOT / output
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        output = ROOT / "results" / "attribution" / f"train-validation-{stamp}"
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)

    q5 = load_q5_features()
    threshold_bps = compute_high_vol_threshold(q5)
    qqq_bars = load_one_minute("US.QQQ")
    execution_bars = {
        "US.TQQQ": load_one_minute("US.TQQQ"),
        "US.SQQQ": load_one_minute("US.SQQQ"),
    }

    trades = load_trades()
    source_trade_rows_before_reconciliation = len(trades)
    trades = attach_q5_at_time(trades, q5, "signal_time", "signal")
    if trades["signal_atr_pct_bps"].isna().any():
        raise ValueError("A Train/Validation trade could not be matched to a prior QQQ 5m ATR value")
    trades = trades.rename(columns={"signal_atr_pct_bps": "atr_pct_bps"})
    trades = classify_stratum(trades, threshold_bps)

    candidates = load_candidates()
    trades = trades.merge(
        candidates,
        on=["strategy", "session_date", "signal_time", "direction_sign", "fvg_id"],
        how="left",
        validate="many_to_one",
    )
    fvg_trades = trades["strategy"].isin(CANDIDATE_FILES)
    stale_mask = fvg_trades & trades["fvg_detected_at"].isna()
    stale = trades.loc[stale_mask].copy()
    stale_trade_counts = {
        f"{strategy}:{split}": int(count)
        for (strategy, split), count in stale.groupby(["strategy", "split"]).size().items()
    }
    if not stale.empty:
        stale_minute = stale["signal_time"].dt.hour * 60 + stale["signal_time"].dt.minute
        if not stale_minute.ge(STRATUM_END_MINUTE).all():
            raise ValueError("A stale pre-correction FVG trade overlaps or precedes the primary 11:00-12:00 ET cohort")
        trades = trades.loc[~stale_mask].copy()
    trades["fvg_age_min"] = (
        trades["signal_time"] - trades["fvg_detected_at"]
    ).dt.total_seconds() / 60.0
    trades["fvg_expiry_remaining_min"] = (
        trades["fvg_expires_at"] - trades["signal_time"]
    ).dt.total_seconds() / 60.0

    trades = attach_execution_alignment(trades, qqq_bars, execution_bars)
    trades = add_cost_components(trades)

    if not trades["entry_latency_min"].abs().le(1e-9).all():
        raise ValueError("Entry timestamp is no longer aligned to the signal-time boundary")
    if not trades["execution_label_offset_min"].sub(1.0).abs().le(1e-9).all():
        raise ValueError("Execution bar-end label is not one minute after the signal boundary")
    if not trades["instrument_mapping_ok"].all():
        raise ValueError("A QQQ direction maps to the wrong ETF execution instrument")
    if not trades["execution_data_complete"].all():
        raise ValueError("A Train/Validation trade is missing one-minute QQQ/ETF execution bars")
    if not trades["entry_open_exact_match"].all():
        raise ValueError("Recorded simulated entry price differs from the ETF execution bar open")
    if trades["net_r_reconciliation_error"].max() > 1e-8:
        raise ValueError("Gross/cost/net R reconciliation failed")

    summary = summarize_trades(trades)
    exits = summarize_exits(trades)
    costs = summarize_costs(trades)
    execution = summarize_execution(trades)
    instrument_summary = summarize_instruments(trades)
    fvg_timing = summarize_fvg_timing(trades)
    pair_summary = summarize_balance_pairs(q5, threshold_bps)

    outputs = {
        "stratum_summary.csv": summary,
        "exit_attribution.csv": exits,
        "cost_attribution.csv": costs,
        "execution_alignment.csv": execution,
        "instrument_attribution.csv": instrument_summary,
        "fvg_entry_timing.csv": fvg_timing,
        "balance_pair_attribution.csv": pair_summary,
        "high_vol_11_12_trade_details.csv": trades[trades["stratum"].eq("high_vol_11_12")].copy(),
    }
    for name, frame in outputs.items():
        frame.to_csv(output / name, index=False)

    report = build_report(
        threshold_bps, summary, exits, costs, execution, instrument_summary,
        fvg_timing, pair_summary, stale_trade_counts
    )
    (output / "report.md").write_text(report, encoding="utf-8")

    source_commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    safe_csvs = list(TRADE_FILES.values()) + list(CANDIDATE_FILES.values()) + [PAIR_FILE]
    config = json.loads((ROOT / "config.json").read_text())
    actual_counts = {
        f"{row.strategy}:{row.split}": int(row.trades)
        for row in summary[summary["stratum"].eq("high_vol_11_12")].itertuples()
    }
    prior_isolated_counts = {
        f"{strategy}:{split}": count
        for (strategy, split), count in PRIOR_ISOLATED_STRATUM_COUNTS.items()
    }
    differences_vs_prior = {
        key: actual_counts.get(key, 0) - count
        for key, count in prior_isolated_counts.items()
    }
    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_commit": source_commit,
        "scope": "Train and Validation only",
        "analysis_mode": "post-simulation cohort extracted from existing full-day base portfolio trades; no strategy re-simulation",
        "allowed_session_date_range": [TRAIN_START, VALIDATION_END],
        "train_session_date_range": [TRAIN_START, TRAIN_END],
        "validation_session_date_range": [VALIDATION_START, VALIDATION_END],
        "forward_oos_data_read": False,
        "historical_test_oos_data_read": False,
        "forbidden_inputs_not_read": [
            "data/forward/",
            "results/trades/*test_oos.csv",
            "results/trades/all_trades.csv",
            "results/trades/all_trades.parquet",
            "results/diagnostics/",
        ],
        "strategy_constraints": {
            "signal_instrument": "US.QQQ",
            "bullish_execution_instrument": "US.TQQQ",
            "bearish_execution_instrument": "US.SQQQ",
            "pivot_left_bars": 2,
            "pivot_right_bars": 2,
            "strategies": ["trend", "trend_fvg", "trend_fvg_balance"],
        },
        "base_cost_model": config["costs"]["base"],
        "config_json_sha256": sha256_file(ROOT / "config.json"),
        "high_volatility": {
            "quantile": HIGH_VOL_QUANTILE,
            "threshold_bps": threshold_bps,
            "threshold_sample_time_et": "[10:40, 15:30]",
            "primary_time_window_et": "[11:00, 12:00)",
        },
        "bootstrap": {
            "method": "session-day cluster bootstrap",
            "replicates": BOOTSTRAP_REPLICATES,
            "seed": BOOTSTRAP_SEED,
        },
        "paired_delta_zero_tolerance_r": 1e-9,
        "market_data_rows": {
            "qqq_5m_features": len(q5),
            "qqq_1m_complete_sessions": len(qqq_bars),
            "tqqq_1m_complete_sessions": len(execution_bars["US.TQQQ"]),
            "sqqq_1m_complete_sessions": len(execution_bars["US.SQQQ"]),
        },
        "source_trade_rows_before_reconciliation": int(source_trade_rows_before_reconciliation),
        "trade_rows_after_stale_reconciliation": int(len(trades)),
        "excluded_pre_correction_fvg_trade_rows": int(sum(stale_trade_counts.values())),
        "excluded_pre_correction_fvg_trade_counts": stale_trade_counts,
        "high_vol_11_12_trade_counts": actual_counts,
        "prior_isolated_stratum_reference_counts": prior_isolated_counts,
        "differences_vs_prior_isolated_stratum": differences_vs_prior,
        "input_csv_sha256": {
            relative: sha256_file(ROOT / relative) for relative in safe_csvs
        },
        "output_sha256": {
            path.name: sha256_file(path)
            for path in sorted(output.iterdir())
            if path.is_file()
        },
    }
    (output / "run_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    print(f"output_dir={output}")
    print(f"source_commit={source_commit}")
    print(f"high_vol_threshold_bps={threshold_bps:.6f}")
    print(f"train_validation_trades={len(trades)}")
    print("high_vol_11_12_counts:")
    print(
        summary[summary["stratum"].eq("high_vol_11_12")][
            ["strategy", "split", "trades", "prior_isolated_stratum_trade_count",
             "difference_vs_prior_isolated_stratum", "mean_net_r", "net_r_ci_low", "net_r_ci_high"]
        ].to_string(index=False)
    )
    print(f"entry_open_exact_matches={int(trades['entry_open_exact_match'].sum())}/{len(trades)}")
    print(f"execution_data_complete={int(trades['execution_data_complete'].sum())}/{len(trades)}")
    print(f"max_net_r_reconciliation_error={trades['net_r_reconciliation_error'].max():.12g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
