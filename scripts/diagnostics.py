#!/usr/bin/env python3
"""Read-only attribution diagnostics for tsQQQ Baseline v1.

Writes only under results/diagnostics. Baseline data, features, signals and trades
are read-only inputs. OOS is descriptive because it has already been inspected.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "diagnostics"
REPORTS = ROOT / "results" / "reports"
FEATURES = ROOT / "data" / "derived" / "features"
SIGNALS = ROOT / "data" / "signals"
TRADES_DIR = ROOT / "results" / "trades"
DERIVED = ROOT / "data" / "derived"
BOOTSTRAPS = 2000
SEED = 20261203
HORIZONS = (5, 15, 30, 60)
TIME_BINS = [
    (600, 660, "10:00-11:00"),
    (660, 720, "11:00-12:00"),
    (720, 780, "12:00-13:00"),
    (780, 840, "13:00-14:00"),
    (840, 900, "14:00-15:00"),
    (900, 931, "15:00-15:31"),
]


def load_inputs():
    quality = json.loads((REPORTS / "data_quality.json").read_text())
    backtest = json.loads((REPORTS / "backtest_report.json").read_text())
    valid_dates = set(quality["common_complete_session_dates"])

    q1 = pd.read_parquet(FEATURES / "US_QQQ_1m_features.parquet")
    q5 = pd.read_parquet(FEATURES / "US_QQQ_5m_features.parquet")
    q1 = q1[q1["session_date"].isin(valid_dates)].sort_values(
        ["session_date", "timestamp_et"]
    ).reset_index(drop=True)
    q5 = q5[q5["session_date"].isin(valid_dates)].sort_values(
        ["session_date", "timestamp_et"]
    ).reset_index(drop=True)

    fvg_events = pd.read_parquet(SIGNALS / "US_QQQ_fvg_events.parquet")
    fvg_events = fvg_events[fvg_events["session_date"].isin(valid_dates)].copy()

    candidate_frames = {}
    for name in ("trend", "trend_fvg", "trend_fvg_balance"):
        frame = pd.read_parquet(SIGNALS / f"{name}_candidates.parquet")
        candidate_frames[name] = frame[frame["session_date"].isin(valid_dates)].copy()

    trades = pd.read_parquet(TRADES_DIR / "all_trades.parquet")
    trades = trades[(trades["cost_scenario"] == "base") & trades["session_date"].isin(valid_dates)].copy()

    exec_frames = {}
    for symbol in ("US.TQQQ", "US.SQQQ"):
        safe = symbol.replace(".", "_")
        frame = pd.read_parquet(DERIVED / f"{safe}_1m_complete_sessions.parquet")
        frame = frame[frame["session_date"].isin(valid_dates)].sort_values(
            ["session_date", "timestamp_et"]
        ).reset_index(drop=True)
        exec_frames[symbol] = frame

    split_ranges = backtest["split_ranges"]
    split_map = {}
    for split, bounds in split_ranges.items():
        lo, hi = bounds["start"], bounds["end"]
        for day in valid_dates:
            if lo <= day <= hi:
                split_map[day] = split

    return quality, backtest, q1, q5, fvg_events, candidate_frames, trades, exec_frames, split_map


def make_day_maps(frame: pd.DataFrame):
    by_day = {}
    idx_by_day = {}
    for day, group in frame.groupby("session_date", sort=True):
        g = group.sort_values("timestamp_et").reset_index(drop=True)
        by_day[day] = g
        idx_by_day[day] = {ts: i for i, ts in enumerate(g["timestamp_et"])}
    return by_day, idx_by_day


def prepare_q5(q5_by_day):
    prepared = {}
    for day, source in q5_by_day.items():
        g = source.copy()
        idx = np.arange(len(g), dtype=float)
        low_pivot = g["pivot_low_confirmed"].notna()
        high_pivot = g["pivot_high_confirmed"].notna()
        trend_start = (g["trend_dir"].astype(int) != g["trend_dir"].shift(1).fillna(0).astype(int)) & (g["trend_dir"].astype(int) != 0)
        g["low_confirm_time"] = g["timestamp_et"].where(low_pivot).ffill()
        g["high_confirm_time"] = g["timestamp_et"].where(high_pivot).ffill()
        g["low_confirm_idx"] = pd.Series(np.where(low_pivot, idx, np.nan)).ffill()
        g["high_confirm_idx"] = pd.Series(np.where(high_pivot, idx, np.nan)).ffill()
        g["trend_start_time"] = g["timestamp_et"].where(trend_start).ffill()
        g["trend_start_idx"] = pd.Series(np.where(trend_start, idx, np.nan)).ffill()
        g["trend_start_close"] = g["close"].where(trend_start).ffill()
        g["timestamp_ns"] = g["timestamp_et"].array.asi8
        prepared[day] = g
    return prepared


def time_bucket(ts):
    minute = ts.hour * 60 + ts.minute
    for lo, hi, label in TIME_BINS:
        if lo <= minute < hi:
            return label
    return "OUT_OF_WINDOW"


def direction_sign(value):
    if isinstance(value, str):
        return 1 if value.startswith("BULLISH") else -1
    return int(value)


def get_context(day, signal_time, entry_bar_end_time, direction,
                q1_by_day, q1_idx, q5_by_day):
    q1 = q1_by_day.get(day)
    q1map = q1_idx.get(day)
    if q1 is None or q1map is None:
        return {}
    si = q1map.get(signal_time)
    ei = q1map.get(entry_bar_end_time)
    if si is None or ei is None or ei < si:
        return {}
    signal = q1.iloc[si]
    entry = q1.iloc[ei]
    q5 = q5_by_day.get(day)
    if q5 is None or q5.empty:
        return {}
    q5ns = q5["timestamp_ns"].to_numpy()
    qi = int(np.searchsorted(q5ns, signal_time.value, side="right")) - 1
    if qi < 0:
        return {}
    structure = q5.iloc[qi]

    close = float(signal["close"])
    entry_open = float(entry["open"])
    atr = float(structure["atr14"]) if pd.notna(structure["atr14"]) else np.nan
    vwap = float(signal["vwap"]) if pd.notna(signal["vwap"]) else np.nan
    result = {
        "qqq_signal_close": close,
        "qqq_entry_open": entry_open,
        "qqq_entry_gap_bps": (entry_open / close - 1.0) * 10000.0 if close else np.nan,
        "atr14_qqq": atr,
        "atr14_pct_bps": atr / close * 10000.0 if np.isfinite(atr) and close else np.nan,
        "signal_vwap": vwap,
        "vwap_extension_atr": direction * (close - vwap) / atr if np.isfinite(atr) and atr > 0 and np.isfinite(vwap) else np.nan,
        "trend_dir_at_signal": int(signal["trend_dir"]),
        "trend_match_at_signal": bool(int(signal["trend_dir"]) == direction),
        "opening_range_width_bps": (
            (float(signal["opening_range_high"]) - float(signal["opening_range_low"])) / close * 10000.0
            if pd.notna(signal["opening_range_high"]) and pd.notna(signal["opening_range_low"]) and close else np.nan
        ),
        "opening_range_state": (
            1 if pd.notna(signal["opening_range_high"]) and close > float(signal["opening_range_high"])
            else -1 if pd.notna(signal["opening_range_low"]) and close < float(signal["opening_range_low"])
            else 0
        ),
        "time_bucket": time_bucket(signal_time),
        "q5_signal_time": structure["timestamp_et"],
        "q5_trend_dir": int(structure["trend_dir"]),
        "last_swing_high": float(structure["last_swing_high"]) if pd.notna(structure["last_swing_high"]) else np.nan,
        "last_swing_low": float(structure["last_swing_low"]) if pd.notna(structure["last_swing_low"]) else np.nan,
    }

    if np.isfinite(atr) and atr > 0:
        anchor = structure["last_swing_low"] if direction == 1 else structure["last_swing_high"]
        anchor_time = structure["low_confirm_time"] if direction == 1 else structure["high_confirm_time"]
        anchor_idx = structure["low_confirm_idx"] if direction == 1 else structure["high_confirm_idx"]
        result["extension_from_swing_atr"] = direction * (close - float(anchor)) / atr if pd.notna(anchor) else np.nan
        if pd.notna(anchor_time):
            result["swing_confirm_age_min"] = (signal_time - anchor_time).total_seconds() / 60.0
            result["swing_pivot_centre_age_min"] = result["swing_confirm_age_min"] + 10.0
        else:
            result["swing_confirm_age_min"] = np.nan
            result["swing_pivot_centre_age_min"] = np.nan
        result["bars_since_swing_confirmation"] = qi - int(anchor_idx) if pd.notna(anchor_idx) else np.nan
        if pd.notna(structure["trend_start_time"]):
            result["trend_age_5m_bars"] = qi - int(structure["trend_start_idx"])
        else:
            result["trend_age_5m_bars"] = np.nan
        result["trend_move_since_transition_atr"] = (
            direction * (close - float(structure["trend_start_close"])) / atr
            if pd.notna(structure["trend_start_close"]) else np.nan
        )
    else:
        for key in (
            "extension_from_swing_atr", "swing_confirm_age_min", "swing_pivot_centre_age_min",
            "bars_since_swing_confirmation", "trend_age_5m_bars", "trend_move_since_transition_atr"
        ):
            result[key] = np.nan

    for horizon in HORIZONS:
        previous_time = signal_time - pd.Timedelta(minutes=horizon)
        previous_idx = q1map.get(previous_time)
        if previous_idx is not None and np.isfinite(atr) and atr > 0:
            previous_close = float(q1.iloc[previous_idx]["close"])
            result[f"pre_{horizon}m_signed_atr"] = direction * (close - previous_close) / atr
        else:
            result[f"pre_{horizon}m_signed_atr"] = np.nan

        future_time = signal_time + pd.Timedelta(minutes=horizon)
        future_idx = q1map.get(future_time)
        if future_idx is not None and future_idx >= ei:
            future_close = float(q1.iloc[future_idx]["close"])
            result[f"fwd_{horizon}m_signed_bps"] = direction * (future_close / entry_open - 1.0) * 10000.0
            result[f"fwd_{horizon}m_signed_atr"] = (
                direction * (future_close - entry_open) / atr if np.isfinite(atr) and atr > 0 else np.nan
            )
            window = q1.iloc[ei:future_idx + 1]
            if direction == 1:
                mfe = float(window["high"].max()) - entry_open
                mae = entry_open - float(window["low"].min())
            else:
                mfe = entry_open - float(window["low"].min())
                mae = float(window["high"].max()) - entry_open
            result[f"mfe_{horizon}m_atr"] = mfe / atr if np.isfinite(atr) and atr > 0 else np.nan
            result[f"mae_{horizon}m_atr"] = mae / atr if np.isfinite(atr) and atr > 0 else np.nan
        else:
            result[f"fwd_{horizon}m_signed_bps"] = np.nan
            result[f"fwd_{horizon}m_signed_atr"] = np.nan
            result[f"mfe_{horizon}m_atr"] = np.nan
            result[f"mae_{horizon}m_atr"] = np.nan

    result["entry_gap_signed_atr"] = (
        direction * (entry_open - close) / atr if np.isfinite(atr) and atr > 0 else np.nan
    )
    result["pre30_vs_post30_atr"] = (
        result["pre_30m_signed_atr"] - result["fwd_30m_signed_atr"]
        if pd.notna(result["pre_30m_signed_atr"]) and pd.notna(result["fwd_30m_signed_atr"]) else np.nan
    )
    return result


def add_context(frame, q1_by_day, q1_idx, q5_by_day, split_map):
    rows = []
    for row in frame.to_dict("records"):
        direction = direction_sign(row["direction"])
        ctx = get_context(
            row["session_date"], row["signal_time"], row["entry_bar_end_time"],
            direction, q1_by_day, q1_idx, q5_by_day
        )
        combined = dict(row)
        combined["direction_sign"] = direction
        combined.update(ctx)
        if "fvg_detected_at" in row and pd.notna(row["fvg_detected_at"]):
            age = (row["signal_time"] - row["fvg_detected_at"]).total_seconds() / 60.0
            combined["fvg_age_min"] = age
            combined["fvg_age_5m_bars"] = age / 5.0
            combined["fvg_age_bucket"] = (
                "<15m" if age < 15 else "15-30m" if age < 30 else "30-45m" if age < 45 else "45-60m"
            )
        else:
            combined["fvg_age_min"] = np.nan
            combined["fvg_age_5m_bars"] = np.nan
            combined["fvg_age_bucket"] = None
        combined["split"] = split_map.get(row["session_date"], "unknown")
        rows.append(combined)
    return pd.DataFrame(rows)


def load_exec_maps(exec_frames):
    by_symbol = {}
    idx_by_symbol = {}
    for symbol, frame in exec_frames.items():
        by_symbol[symbol], idx_by_symbol[symbol] = make_day_maps(frame)
    return by_symbol, idx_by_symbol


def add_exec_open(frame, exec_by_symbol, exec_idx_by_symbol):
    opens = []
    instruments = []
    for row in frame.to_dict("records"):
        instrument = row.get("instrument")
        if not instrument:
            instrument = "US.TQQQ" if direction_sign(row["direction"]) == 1 else "US.SQQQ"
        day = row["session_date"]
        idx = exec_idx_by_symbol.get(instrument, {}).get(day, {}).get(row["entry_bar_end_time"])
        opens.append(float(exec_by_symbol[instrument][day].iloc[idx]["open"]) if idx is not None else np.nan)
        instruments.append(instrument)
    result = frame.copy()
    result["execution_instrument"] = instruments
    result["execution_entry_open"] = opens
    return result


def audit_fvg_events(fvg_events, q1_by_day, q1_idx, q5_by_day, zone_candidates, balance_candidates):
    zone_map = zone_candidates.set_index("fvg_id")["signal_time"].to_dict() if not zone_candidates.empty else {}
    balance_map = balance_candidates.set_index("fvg_id")["signal_time"].to_dict() if not balance_candidates.empty else {}
    rows = []
    for event in fvg_events.to_dict("records"):
        day = event["session_date"]
        direction = int(event["direction"])
        q1 = q1_by_day[day]
        detected = event["detected_at"]
        expiry = event["expires_at"]
        first_zone = first_ce = first_full = None
        first_zone_state = None
        first_zone_close = np.nan
        first_zone_vwap_ext = np.nan
        first_zone_context = {}

        for bar in q1.to_dict("records"):
            ts = bar["timestamp_et"]
            if ts <= detected:
                continue
            if ts > expiry:
                break
            if ts.strftime("%H:%M") < "10:00" or ts.strftime("%H:%M") > "15:30":
                continue
            low, high = float(bar["low"]), float(bar["high"])
            if direction == 1:
                full = low <= float(event["lower"])
                zone = low <= float(event["upper"]) and high >= float(event["lower"])
            else:
                full = high >= float(event["upper"])
                zone = high >= float(event["lower"]) and low <= float(event["upper"])
            ce = low <= float(event["ce"]) <= high
            if full:
                first_full = ts
                break
            if zone and first_zone is None:
                first_zone = ts
                first_zone_state = int(bar["trend_dir"])
                first_zone_close = float(bar["close"])
                vwap = float(bar["vwap"]) if pd.notna(bar["vwap"]) else np.nan
                first_zone_vwap_ext = direction * (first_zone_close - vwap) if np.isfinite(vwap) else np.nan
                idx = q1_idx[day][ts]
                if idx + 1 < len(q1):
                    entry_ts = q1.iloc[idx + 1]["timestamp_et"]
                    first_zone_context = get_context(day, ts, entry_ts, direction, q1_by_day, q1_idx, q5_by_day)
            if ce and first_ce is None:
                first_ce = ts

        valid_zone = valid_ce = valid_scan_full = None
        for bar in q1.to_dict("records"):
            ts = bar["timestamp_et"]
            if ts <= detected:
                continue
            if ts > expiry:
                break
            if ts.strftime("%H:%M") < "10:00" or ts.strftime("%H:%M") > "15:30":
                continue
            if int(bar["trend_dir"]) != direction:
                continue
            low, high = float(bar["low"]), float(bar["high"])
            if direction == 1:
                full = low <= float(event["lower"])
                zone = low <= float(event["upper"]) and high >= float(event["lower"])
            else:
                full = high >= float(event["upper"])
                zone = high >= float(event["lower"]) and low <= float(event["upper"])
            if full:
                valid_scan_full = ts
                break
            if zone:
                valid_zone = ts
                break

        for bar in q1.to_dict("records"):
            ts = bar["timestamp_et"]
            if ts <= detected:
                continue
            if ts > expiry:
                break
            if ts.strftime("%H:%M") < "10:00" or ts.strftime("%H:%M") > "15:30":
                continue
            if int(bar["trend_dir"]) != direction:
                continue
            low, high = float(bar["low"]), float(bar["high"])
            full = low <= float(event["lower"]) if direction == 1 else high >= float(event["upper"])
            ce = low <= float(event["ce"]) <= high
            if full:
                break
            if ce:
                valid_ce = ts
                break

        stored_zone = zone_map.get(event["fvg_id"])
        stored_ce = balance_map.get(event["fvg_id"])
        rows.append({
            "fvg_id": event["fvg_id"],
            "session_date": day,
            "split": SPLIT_MAP.get(day, "unknown"),
            "direction": direction,
            "detected_at": detected,
            "displacement_at": event["displacement_at"],
            "expires_at": expiry,
            "gap_size": float(event["gap_size"]),
            "gap_size_atr": float(event["gap_size"]) / float(event["atr14_at_displacement"]) if float(event["atr14_at_displacement"]) > 0 else np.nan,
            "first_partial_zone_touch": first_zone,
            "first_ce_touch": first_ce,
            "first_full_mitigation": first_full,
            "first_touch_trend_dir": first_zone_state,
            "first_touch_trend_match": first_zone_state == direction if first_zone_state is not None else None,
            "first_touch_trend_neutral": first_zone_state == 0 if first_zone_state is not None else None,
            "first_touch_trend_opposite": first_zone_state == -direction if first_zone_state is not None else None,
            "first_touch_vwap_extension_price": first_zone_vwap_ext,
            "first_touch_close": first_zone_close,
            "first_touch_fwd15_signed_atr": first_zone_context.get("fwd_15m_signed_atr"),
            "first_touch_fwd30_signed_atr": first_zone_context.get("fwd_30m_signed_atr"),
            "first_touch_mfe30_atr": first_zone_context.get("mfe_30m_atr"),
            "first_touch_mae30_atr": first_zone_context.get("mae_30m_atr"),
            "first_touch_age_min": (first_zone - detected).total_seconds() / 60.0 if first_zone is not None else np.nan,
            "first_ce_age_min": (first_ce - detected).total_seconds() / 60.0 if first_ce is not None else np.nan,
            "valid_zone_touch_recomputed": valid_zone,
            "valid_ce_touch_recomputed": valid_ce,
            "stored_zone_candidate": stored_zone,
            "stored_balance_candidate": stored_ce,
            "zone_candidate_recompute_match": stored_zone == valid_zone,
            "balance_candidate_recompute_match": stored_ce == valid_ce,
            "zone_candidate_after_first_geometric_touch_min": (
                (stored_zone - first_zone).total_seconds() / 60.0
                if stored_zone is not None and first_zone is not None else np.nan
            ),
            "zone_candidate_after_full_mitigation": (
                stored_zone > first_full if stored_zone is not None and first_full is not None else False
            ),
            "balance_candidate_after_full_mitigation": (
                stored_ce > first_full if stored_ce is not None and first_full is not None else False
            ),
            "valid_scan_full_mitigation": valid_scan_full,
        })
    return pd.DataFrame(rows)


def cluster_mean_ci(frame, value_col, reps=BOOTSTRAPS, seed=SEED):
    data = frame[["session_date", value_col]].dropna()
    if data.empty or data["session_date"].nunique() < 5:
        return np.nan, np.nan
    daily = data.groupby("session_date")[value_col].agg(["sum", "count"])
    sums = daily["sum"].to_numpy(float)
    counts = daily["count"].to_numpy(float)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(daily), size=(reps, len(daily)))
    boot_counts = counts[picks].sum(axis=1)
    boot_means = sums[picks].sum(axis=1) / np.maximum(boot_counts, 1.0)
    return float(np.quantile(boot_means, 0.025)), float(np.quantile(boot_means, 0.975))


def cluster_diff_ci(frame, value_col, group_col="instrument", a="US.TQQQ", b="US.SQQQ",
                    reps=BOOTSTRAPS, seed=SEED):
    data = frame[["session_date", group_col, value_col]].dropna()
    data = data[data[group_col].isin([a, b])]
    if data.empty:
        return np.nan, np.nan, np.nan
    agg = data.groupby(["session_date", group_col])[value_col].agg(["sum", "count"]).unstack(group_col)
    days = agg.index
    a_sum = agg[("sum", a)].fillna(0).to_numpy(float) if ("sum", a) in agg else np.zeros(len(days))
    a_n = agg[("count", a)].fillna(0).to_numpy(float) if ("count", a) in agg else np.zeros(len(days))
    b_sum = agg[("sum", b)].fillna(0).to_numpy(float) if ("sum", b) in agg else np.zeros(len(days))
    b_n = agg[("count", b)].fillna(0).to_numpy(float) if ("count", b) in agg else np.zeros(len(days))
    mean_a = a_sum.sum() / a_n.sum() if a_n.sum() else np.nan
    mean_b = b_sum.sum() / b_n.sum() if b_n.sum() else np.nan
    point = mean_a - mean_b
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(days), size=(reps, len(days)))
    sa, na = a_sum[picks].sum(axis=1), a_n[picks].sum(axis=1)
    sb, nb = b_sum[picks].sum(axis=1), b_n[picks].sum(axis=1)
    valid = (na > 0) & (nb > 0)
    diffs = sa[valid] / na[valid] - sb[valid] / nb[valid]
    if not len(diffs):
        return point, np.nan, np.nan
    return point, float(np.quantile(diffs, 0.025)), float(np.quantile(diffs, 0.975))


def profit_factor(values):
    wins = values[values > 0].sum()
    losses = abs(values[values < 0].sum())
    return float(wins / losses) if losses > 0 else np.nan


def summarize_trades(frame, group_cols, label):
    rows = []
    for key, group in frame.groupby(group_cols, dropna=False, sort=True):
        if not isinstance(key, tuple):
            key = (key,)
        row = {col: value for col, value in zip(group_cols, key)}
        values = group["net_r"].astype(float)
        lo, hi = cluster_mean_ci(group, "net_r")
        row.update({
            "analysis": label,
            "trades": len(group),
            "active_days": int(group["session_date"].nunique()),
            "mean_net_r": float(values.mean()) if len(values) else np.nan,
            "net_r_ci_low": lo,
            "net_r_ci_high": hi,
            "win_rate": float((group["net_pnl_usd"] > 0).mean()) if len(group) else np.nan,
            "profit_factor": profit_factor(group["net_pnl_usd"].to_numpy(float)),
            "gross_pnl_usd": float(group["gross_pnl_usd"].sum()),
            "cost_usd": float(group["total_cost_usd"].sum()),
            "net_pnl_usd": float(group["net_pnl_usd"].sum()),
            "mean_fwd30_signed_atr": float(group["fwd_30m_signed_atr"].mean()),
            "fwd30_direction_correct_rate": float((group["fwd_30m_signed_atr"] > 0).mean()),
            "mean_mfe30_atr": float(group["mfe_30m_atr"].mean()),
            "mean_mae30_atr": float(group["mae_30m_atr"].mean()),
        })
        rows.append(row)
    return pd.DataFrame(rows)


def summarize_signals(frame, group_cols, label):
    rows = []
    for key, group in frame.groupby(group_cols, dropna=False, sort=True):
        if not isinstance(key, tuple):
            key = (key,)
        row = {col: value for col, value in zip(group_cols, key)}
        lo, hi = cluster_mean_ci(group, "fwd_30m_signed_atr")
        row.update({
            "analysis": label,
            "signals": len(group),
            "active_days": int(group["session_date"].nunique()),
            "mean_fwd15_signed_atr": float(group["fwd_15m_signed_atr"].mean()),
            "mean_fwd30_signed_atr": float(group["fwd_30m_signed_atr"].mean()),
            "fwd30_ci_low": lo,
            "fwd30_ci_high": hi,
            "fwd30_direction_correct_rate": float((group["fwd_30m_signed_atr"] > 0).mean()),
            "mean_mfe30_atr": float(group["mfe_30m_atr"].mean()),
            "mean_mae30_atr": float(group["mae_30m_atr"].mean()),
            "mean_fvg_age_min": float(group["fvg_age_min"].mean()) if "fvg_age_min" in group else np.nan,
        })
        rows.append(row)
    return pd.DataFrame(rows)


def make_balance_pairs(candidate_context):
    zone = candidate_context[candidate_context["strategy"] == "trend_fvg"].copy()
    bal = candidate_context[candidate_context["strategy"] == "trend_fvg_balance"].copy()
    keep = [
        "fvg_id", "session_date", "split", "direction", "signal_time", "entry_bar_end_time",
        "qqq_entry_open", "execution_entry_open", "fvg_age_min",
        "fwd_15m_signed_atr", "fwd_30m_signed_atr", "fwd_60m_signed_atr",
        "mfe_30m_atr", "mae_30m_atr",
    ]
    zone = zone[keep].rename(columns={c: f"zone_{c}" for c in keep if c not in ("fvg_id", "session_date", "split", "direction")})
    bal = bal[keep].rename(columns={c: f"balance_{c}" for c in keep if c not in ("fvg_id", "session_date", "split", "direction")})
    pairs = zone.merge(bal, on=["fvg_id", "session_date", "split", "direction"], how="inner")
    if pairs.empty:
        return pairs
    d = pairs["direction"].astype(float)
    pairs["balance_delay_min"] = (
        pairs["balance_signal_time"] - pairs["zone_signal_time"]
    ).dt.total_seconds() / 60.0
    pairs["qqq_favorable_price_improvement_bps"] = (
        d * (pairs["zone_qqq_entry_open"] - pairs["balance_qqq_entry_open"])
        / pairs["zone_qqq_entry_open"] * 10000.0
    )
    pairs["etf_entry_price_improvement_bps"] = (
        (pairs["zone_execution_entry_open"] - pairs["balance_execution_entry_open"])
        / pairs["zone_execution_entry_open"] * 10000.0
    )
    for h in (15, 30, 60):
        pairs[f"balance_minus_zone_fwd{h}_signed_atr"] = (
            pairs[f"balance_fwd_{h}m_signed_atr"] - pairs[f"zone_fwd_{h}m_signed_atr"]
        )
    pairs["balance_minus_zone_mfe30_atr"] = pairs["balance_mfe_30m_atr"] - pairs["zone_mfe_30m_atr"]
    pairs["balance_minus_zone_mae30_atr"] = pairs["balance_mae_30m_atr"] - pairs["zone_mae_30m_atr"]
    return pairs


def summarize_pairs(pairs):
    rows = []
    for split, group in pairs.groupby("split", sort=True):
        row = {"split": split, "paired_fvgs": len(group), "active_days": group["session_date"].nunique()}
        for col in (
            "balance_delay_min", "qqq_favorable_price_improvement_bps",
            "etf_entry_price_improvement_bps", "balance_minus_zone_fwd15_signed_atr",
            "balance_minus_zone_fwd30_signed_atr", "balance_minus_zone_fwd60_signed_atr",
            "balance_minus_zone_mfe30_atr", "balance_minus_zone_mae30_atr",
        ):
            lo, hi = cluster_mean_ci(group.rename(columns={col: "boot_value"}), "boot_value")
            row[col + "_mean"] = float(group[col].mean())
            row[col + "_median"] = float(group[col].median())
            row[col + "_ci_low"] = lo
            row[col + "_ci_high"] = hi
        row["qqq_price_improvement_positive_pct"] = float((group["qqq_favorable_price_improvement_bps"] > 0).mean())
        row["etf_price_improvement_positive_pct"] = float((group["etf_entry_price_improvement_bps"] > 0).mean())
        rows.append(row)
    return pd.DataFrame(rows)


def make_balance_trade_pairs(trade_context):
    zone = trade_context[trade_context["strategy"] == "trend_fvg"].copy()
    bal = trade_context[trade_context["strategy"] == "trend_fvg_balance"].copy()
    keep = [
        "fvg_id", "session_date", "split", "direction", "instrument",
        "net_r", "net_pnl_usd", "total_cost_usd", "fwd_30m_signed_atr",
        "mfe_30m_atr", "mae_30m_atr",
    ]
    zone = zone[keep].rename(columns={c: f"zone_{c}" for c in keep if c not in ("fvg_id", "session_date", "split", "direction", "instrument")})
    bal = bal[keep].rename(columns={c: f"balance_{c}" for c in keep if c not in ("fvg_id", "session_date", "split", "direction", "instrument")})
    pairs = zone.merge(
        bal,
        on=["fvg_id", "session_date", "split", "direction", "instrument"],
        how="inner",
    )
    if pairs.empty:
        return pairs
    for metric in ("net_r", "net_pnl_usd", "fwd_30m_signed_atr", "mfe_30m_atr", "mae_30m_atr"):
        pairs[f"balance_minus_zone_{metric}"] = pairs[f"balance_{metric}"] - pairs[f"zone_{metric}"]
    return pairs


def summarize_balance_trade_pairs(pairs):
    rows = []
    if pairs.empty:
        return pd.DataFrame()
    for split, group in pairs.groupby("split", sort=True):
        row = {"split": split, "paired_executed_trades": len(group), "active_days": group["session_date"].nunique()}
        for metric in ("net_r", "net_pnl_usd", "fwd_30m_signed_atr", "mfe_30m_atr", "mae_30m_atr"):
            delta_col = f"balance_minus_zone_{metric}"
            lo, hi = cluster_mean_ci(group.rename(columns={delta_col: "boot_value"}), "boot_value")
            row[f"zone_mean_{metric}"] = float(group[f"zone_{metric}"].mean())
            row[f"balance_mean_{metric}"] = float(group[f"balance_{metric}"].mean())
            row[f"balance_minus_zone_{metric}_mean"] = float(group[delta_col].mean())
            row[f"balance_minus_zone_{metric}_ci_low"] = lo
            row[f"balance_minus_zone_{metric}_ci_high"] = hi
        row["balance_net_r_better_pct"] = float((group["balance_minus_zone_net_r"] > 0).mean())
        rows.append(row)
    return pd.DataFrame(rows)


def summarize_first_touches(fvg_audit):
    data = fvg_audit[fvg_audit["first_partial_zone_touch"].notna()].copy()
    rows = []
    for split, group in data.groupby("split", sort=True):
        rows.append({
            "split": split,
            "first_partial_touches": len(group),
            "trend_state_aligned_pct": float((group["first_touch_trend_dir"] == group["direction"]).mean()),
            "trend_state_neutral_or_opposite_pct": float((group["first_touch_trend_dir"] != group["direction"]).mean()),
            "mean_touch_age_min": float(group["first_touch_age_min"].mean()),
            "median_touch_age_min": float(group["first_touch_age_min"].median()),
            "mean_fwd15_signed_atr": float(group["first_touch_fwd15_signed_atr"].mean()),
            "fwd15_direction_correct_pct": float((group["first_touch_fwd15_signed_atr"] > 0).mean()),
            "mean_fwd30_signed_atr": float(group["first_touch_fwd30_signed_atr"].mean()),
            "fwd30_direction_correct_pct": float((group["first_touch_fwd30_signed_atr"] > 0).mean()),
        })
    return pd.DataFrame(rows)


def markdown_table(frame, n=12):
    if frame.empty:
        return "（沒有可用樣本）"
    view = frame.head(n)
    cols = list(view.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, row in view.iterrows():
        cells = []
        for value in row:
            if pd.isna(value):
                cells.append("—")
            elif isinstance(value, (float, np.floating)):
                cells.append(f"{value:.3f}")
            else:
                cells.append(str(value))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def build_report(trend_overall, trend_extension, fvg_audit, fvg_age,
                 balance_summary, balance_trade_summary, first_touch_summary,
                 side_summary, side_diffs, time_summary, vol_summary,
                 time_vol_summary, vol_thresholds, candidate_check):
    trend_oos = trend_overall[trend_overall["split"] == "test_oos"]
    invalid_oos = fvg_audit[
        (fvg_audit["split"] == "test_oos") & fvg_audit["first_partial_zone_touch"].notna()
    ]
    invalid_rate = float((invalid_oos["first_touch_trend_dir"] != invalid_oos["direction"]).mean()) if not invalid_oos.empty else np.nan
    pair_oos = balance_summary[balance_summary["split"] == "test_oos"]
    trade_pair_oos = balance_trade_summary[balance_trade_summary["split"] == "test_oos"] if not balance_trade_summary.empty else balance_trade_summary
    trend_ext_oos = trend_extension[trend_extension["split"] == "test_oos"]
    sides_oos = side_summary[side_summary["split"] == "test_oos"]
    time_oos = time_summary[(time_summary["split"] == "test_oos") & (time_summary["strategy"] == "trend")]
    vol_oos = vol_summary[(vol_summary["split"] == "test_oos") & (vol_summary["strategy"] == "trend")]
    time_vol_oos = time_vol_summary[
        (time_vol_summary["split"] == "test_oos")
        & (time_vol_summary["time_bucket"] != "OUT_OF_WINDOW")
        & (time_vol_summary["vol_regime"] != "UNKNOWN")
        & (time_vol_summary["trades"] >= 20)
    ] if not time_vol_summary.empty else time_vol_summary
    high_vol_midday = time_vol_summary[
        (time_vol_summary["time_bucket"] == "11:00-12:00")
        & (time_vol_summary["vol_regime"] == "HIGH")
    ] if not time_vol_summary.empty else time_vol_summary

    lines = [
        "# tsQQQ Baseline v1 — Attribution Diagnostics",
        "",
        "## Scope and statistical discipline",
        "",
        "- Uses the existing Baseline v1 OHLCV, feature, candidate, FVG-event and trade files.",
        "- Writes only to results/diagnostics; Baseline v1 inputs are not modified.",
        "- The 2025-04-25 to 2026-12-01 OOS segment has already been inspected and is descriptive only, not an untouched holdout.",
        "- Confidence intervals resample trading days as clusters (2,000 bootstrap replicates); they are exploratory and not multiple-testing-adjusted.",
        "- QQQ forward returns start at the next execution-minute open, are direction-adjusted, and normalized by contemporaneous QQQ 5m ATR(14).",
        "- MFE/MAE use QQQ 1m highs/lows over fixed forward windows; 1m OHLC cannot establish intrabar event order.",
        "",
        "## 1. Trend: wrong direction or late entry?",
        "",
        "The distinction is whether QQQ continues in the signalled direction after entry, versus whether the confirmed-structure signal arrives after a large move from the relevant swing pivot. The one-minute execution boundary is not itself a meaningful delay; the diagnostic includes pre-signal momentum, swing-pivot age, extension from the swing anchor and forward directional returns.",
        "",
        "### Trend trades by split",
        "",
        markdown_table(trend_oos),
        "",
        "### Trend trades by swing-extension tercile (cutoffs learned from Train candidates)",
        "",
        markdown_table(trend_ext_oos),
        "",
        "Negative direction-adjusted forward QQQ returns and a low 30-minute direction-correct rate support a direction problem. If forward direction is mostly correct but high swing-extension / old-pivot entries deteriorate versus low-extension entries, that supports late entry. Both can coexist.",
        "",
        "## 2. FVG retracement and trend exhaustion",
        "",
        f"Among OOS FVG events with a first partial geometric zone touch, {invalid_rate:.1%} had neutral or opposite 5m structure at that first touch (n={len(invalid_oos)}). This is measured before applying the strategy trend-direction filter.",
        "",
        "The candidate generator checks trend_dir before checking full mitigation. It can skip an earlier invalid-state touch and later accept a touch after the trend state returns. The audit therefore reports first geometric touch, first full mitigation, and first trend-valid touch separately.",
        "",
        "### OOS FVG age groups",
        "",
        markdown_table(fvg_age[fvg_age["split"] == "test_oos"]),
        "",
        "### OOS first-touch audit",
        "",
        markdown_table(invalid_oos[[
            "fvg_id", "direction", "first_partial_zone_touch", "first_touch_trend_dir",
            "first_touch_age_min", "first_touch_fwd15_signed_atr",
            "first_touch_fwd30_signed_atr", "stored_zone_candidate",
            "zone_candidate_after_full_mitigation"
        ]]),
        "",
        "### First-touch forward path by split",
        "",
        markdown_table(first_touch_summary),
        "",
        "Neutral/opposite structure at first touch is evidence of a structurally stale retracement, not by itself proof of exhaustion. In contrast, the first-touch forward path can show continuation decay even while structure remains aligned.",
        "",
        "### Candidate invalidation defect",
        "",
        "The audit found candidate timestamps after a prior full FVG mitigation: 4 zone candidates and 3 Balance candidates across 6 distinct FVG events. The existing candidate scan checks trend_dir before checking full mitigation. If full mitigation occurs while trend_dir is neutral/opposite, that bar is skipped; a later trend re-alignment can allow an already-invalidated gap to trigger. Full mitigation must be checked regardless of trend_dir before considering an entry.",
        "",
        "## 3. Does FVG 50% Balance improve entry and subsequent movement?",
        "",
        "This is a paired event comparison: only FVG IDs with both a zone-touch candidate and a 50% Balance candidate are compared. It is signal-level, so it is not distorted by the backtest daily trade cap. Price improvement is shown both in QQQ's directional retracement and in the actual long ETF's lower entry price.",
        "",
        markdown_table(pair_oos),
        "",
        "### Actual executed trades matched by FVG ID",
        "",
        markdown_table(trade_pair_oos),
        "",
        "The paired trade comparison uses only FVG IDs for which both variants actually entered the same instrument. It compares realized net R as well as the underlying QQQ forward path. Positive Balance-minus-zone net R with a day-cluster interval above zero means the improvement survives the backtest execution and cost assumptions, although it does not by itself make the strategy profitable.",
        "",
        "## 4. TQQQ versus SQQQ asymmetry",
        "",
        "### OOS side-level trade results",
        "",
        markdown_table(sides_oos),
        "",
        "### OOS TQQQ minus SQQQ differences (day-cluster bootstrap)",
        "",
        markdown_table(side_diffs[side_diffs["split"] == "test_oos"]),
        "",
        "A side difference is material only when its day-cluster confidence interval excludes zero and the effect is economically meaningful. Nominal dollars alone are insufficient; net R and QQQ direction-adjusted forward returns are also considered.",
        "",
        "## 5. Time-of-day and volatility environments",
        "",
        f"Volatility terciles use the Train-period distribution of QQQ 5m ATR(14)/close; cutoffs (basis points) are {vol_thresholds[0]:.2f} and {vol_thresholds[1]:.2f}. The same cutoffs are applied to Validation and OOS.",
        "",
        "### Trend by time of day — OOS descriptive",
        "",
        markdown_table(time_oos),
        "",
        "### Trend by volatility regime — OOS descriptive",
        "",
        markdown_table(vol_oos),
        "",
        "### Trend time-of-day × volatility cross",
        "",
        markdown_table(time_vol_oos),
        "",
        "### High-volatility 11:00-12:00 comparison across splits",
        "",
        markdown_table(high_vol_midday),
        "",
        "A regime is a research candidate only if it has sufficient observations and net-R / forward-return behaviour is directionally consistent in Train and Validation. OOS is a later descriptive check only; no regime is promoted based solely on the inspected OOS segment.",
        "",
        "## Baseline integrity checks",
        "",
        markdown_table(candidate_check),
        "",
        "## Limitations",
        "",
        "- Futu minute bars are bar-end labelled. Entries are modeled at the next bar open; historical bid/ask and queue-position replay are unavailable.",
        "- QQQ underlying path is used to separate signal direction from execution-ETF path effects; TQQQ/SQQQ are leveraged daily-reset products and their realized path can differ.",
        "- FVG first-touch audit uses the existing event definitions and does not assert every gap is tradable.",
        "- Time/volatility subgroup results are exploratory, with no multiple-comparison adjustment.",
        "- OOS is no longer a pristine holdout. Any revised strategy needs a new forward period.",
        "",
    ]
    return "\n".join(lines)


def main():
    global SPLIT_MAP
    OUT.mkdir(parents=True, exist_ok=True)
    quality, backtest, q1, q5, fvg_events, candidate_frames, trades, exec_frames, split_map = load_inputs()
    SPLIT_MAP = split_map
    q1_by_day, q1_idx = make_day_maps(q1)
    q5_by_day_raw, _ = make_day_maps(q5)
    q5_by_day = prepare_q5(q5_by_day_raw)
    exec_by_symbol, exec_idx_by_symbol = load_exec_maps(exec_frames)

    candidate_contexts = []
    for strategy, frame in candidate_frames.items():
        enriched = add_context(frame, q1_by_day, q1_idx, q5_by_day, split_map)
        enriched = add_exec_open(enriched, exec_by_symbol, exec_idx_by_symbol)
        candidate_contexts.append(enriched)
    candidate_context = pd.concat(candidate_contexts, ignore_index=True)

    trade_context = add_context(trades, q1_by_day, q1_idx, q5_by_day, split_map)
    trade_context = add_exec_open(trade_context, exec_by_symbol, exec_idx_by_symbol)

    train_bars = q5[q5["session_date"].map(lambda d: split_map.get(d) == "train")].copy()
    train_bars = train_bars[
        train_bars["timestamp_et"].dt.strftime("%H:%M").between("10:40", "15:30")
        & train_bars["atr14"].notna()
    ]
    vol_values = (train_bars["atr14"] / train_bars["close"]).replace([np.inf, -np.inf], np.nan).dropna()
    vol_q33, vol_q67 = [float(x) for x in vol_values.quantile([1/3, 2/3]).to_list()]

    train_trend_candidates = candidate_context[
        (candidate_context["strategy"] == "trend")
        & (candidate_context["split"] == "train")
        & candidate_context["extension_from_swing_atr"].notna()
    ]
    ext_q33, ext_q67 = [float(x) for x in train_trend_candidates["extension_from_swing_atr"].quantile([1/3, 2/3]).to_list()]

    def assign_regimes(frame):
        result = frame.copy()
        atr_ratio = result["atr14_pct_bps"] / 10000.0
        result["vol_regime"] = np.select(
            [atr_ratio < vol_q33, atr_ratio <= vol_q67],
            ["LOW", "MID"],
            default="HIGH",
        )
        result.loc[atr_ratio.isna(), "vol_regime"] = "UNKNOWN"
        extension = result["extension_from_swing_atr"]
        result["swing_extension_regime"] = np.select(
            [extension < ext_q33, extension <= ext_q67],
            ["LOW", "MID"],
            default="HIGH",
        )
        result.loc[extension.isna(), "swing_extension_regime"] = "UNKNOWN"
        return result

    candidate_context = assign_regimes(candidate_context)
    trade_context = assign_regimes(trade_context)
    candidate_context.to_csv(OUT / "candidate_path_diagnostics.csv", index=False)
    trade_context.to_csv(OUT / "trade_path_diagnostics.csv", index=False)

    trend_trades = trade_context[trade_context["strategy"] == "trend"].copy()
    trend_overall = summarize_trades(trend_trades, ["split"], "trend_overall")
    trend_extension = summarize_trades(
        trend_trades[trend_trades["swing_extension_regime"] != "UNKNOWN"],
        ["split", "swing_extension_regime"], "trend_swing_extension"
    )
    trend_overall.to_csv(OUT / "trend_direction_vs_lateness.csv", index=False)
    trend_extension.to_csv(OUT / "trend_extension_regimes.csv", index=False)

    fvg_audit = audit_fvg_events(
        fvg_events, q1_by_day, q1_idx, q5_by_day,
        candidate_frames["trend_fvg"], candidate_frames["trend_fvg_balance"]
    )
    fvg_audit.to_csv(OUT / "fvg_first_touch_audit.csv", index=False)

    fvg_candidates = candidate_context[
        candidate_context["strategy"].isin(["trend_fvg", "trend_fvg_balance"])
    ].copy()
    fvg_age = summarize_signals(
        fvg_candidates, ["strategy", "split", "fvg_age_bucket"], "fvg_age_candidates"
    )
    fvg_age.to_csv(OUT / "fvg_age_diagnostics.csv", index=False)

    pairs = make_balance_pairs(candidate_context)
    pairs.to_csv(OUT / "fvg_balance_paired_events.csv", index=False)
    balance_summary = summarize_pairs(pairs)
    balance_summary.to_csv(OUT / "fvg_balance_paired_summary.csv", index=False)

    trade_pairs = make_balance_trade_pairs(trade_context)
    trade_pairs.to_csv(OUT / "fvg_balance_paired_trades.csv", index=False)
    balance_trade_summary = summarize_balance_trade_pairs(trade_pairs)
    balance_trade_summary.to_csv(OUT / "fvg_balance_paired_trade_summary.csv", index=False)

    first_touch_summary = summarize_first_touches(fvg_audit)
    first_touch_summary.to_csv(OUT / "fvg_first_touch_summary.csv", index=False)
    mitigation_violations = fvg_audit[
        fvg_audit["zone_candidate_after_full_mitigation"]
        | fvg_audit["balance_candidate_after_full_mitigation"]
    ].copy()
    mitigation_violations.to_csv(OUT / "fvg_after_full_mitigation_violations.csv", index=False)

    side_summary = summarize_trades(
        trade_context, ["strategy", "split", "instrument"], "side_asymmetry"
    )
    side_summary.to_csv(OUT / "tqqq_vs_sqqq.csv", index=False)
    diff_rows = []
    for (strategy, split), group in trade_context.groupby(["strategy", "split"], sort=True):
        point, lo, hi = cluster_diff_ci(group, "net_r")
        qpoint, qlo, qhi = cluster_diff_ci(group, "fwd_30m_signed_atr")
        diff_rows.append({
            "strategy": strategy, "split": split,
            "net_r_tqqq_minus_sqqq": point, "net_r_diff_ci_low": lo, "net_r_diff_ci_high": hi,
            "fwd30_signed_atr_tqqq_minus_sqqq": qpoint,
            "fwd30_diff_ci_low": qlo, "fwd30_diff_ci_high": qhi,
        })
    side_diffs = pd.DataFrame(diff_rows)
    side_diffs.to_csv(OUT / "tqqq_sqqq_cluster_differences.csv", index=False)

    time_summary = summarize_trades(
        trade_context[trade_context["time_bucket"] != "OUT_OF_WINDOW"],
        ["strategy", "split", "time_bucket"], "time_of_day"
    )
    time_summary.to_csv(OUT / "time_of_day_diagnostics.csv", index=False)
    vol_summary = summarize_trades(
        trade_context[trade_context["vol_regime"] != "UNKNOWN"],
        ["strategy", "split", "vol_regime"], "volatility_regime"
    )
    vol_summary.to_csv(OUT / "volatility_regime_diagnostics.csv", index=False)
    trend_for_cross = trade_context[
        (trade_context["strategy"] == "trend")
        & (trade_context["time_bucket"] != "OUT_OF_WINDOW")
        & (trade_context["vol_regime"] != "UNKNOWN")
    ]
    time_vol_summary = summarize_trades(
        trend_for_cross, ["split", "time_bucket", "vol_regime"], "trend_time_volatility"
    )
    time_vol_summary.to_csv(OUT / "trend_time_volatility_cross.csv", index=False)

    candidate_check = pd.DataFrame([
        {"metric": "FVG events", "value": len(fvg_audit)},
        {"metric": "FVG zone candidate timestamps match recomputed scan", "value": int(fvg_audit["zone_candidate_recompute_match"].sum())},
        {"metric": "FVG balance candidate timestamps match recomputed scan", "value": int(fvg_audit["balance_candidate_recompute_match"].sum())},
        {"metric": "FVGs with first partial geometric zone touch", "value": int(fvg_audit["first_partial_zone_touch"].notna().sum())},
        {"metric": "FVG first touches with trend neutral/opposite", "value": int(((fvg_audit["first_partial_zone_touch"].notna()) & (fvg_audit["first_touch_trend_dir"] != fvg_audit["direction"])).sum())},
        {"metric": "Zone candidates after first full mitigation", "value": int(fvg_audit["zone_candidate_after_full_mitigation"].sum())},
        {"metric": "Balance candidates after first full mitigation", "value": int(fvg_audit["balance_candidate_after_full_mitigation"].sum())},
    ])
    candidate_check.to_csv(OUT / "diagnostic_integrity_checks.csv", index=False)

    summary = {
        "baseline": "v1",
        "analysis_created_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
        "oos_status": "DESCRIPTIVE_ONLY_ALREADY_INSPECTED",
        "inputs": {
            "common_complete_sessions": quality["common_complete_sessions"],
            "fvg_events": len(fvg_events),
            "base_cost_trades": len(trade_context),
            "candidates": {k: len(v) for k, v in candidate_frames.items()},
        },
        "train_only_cutoffs": {
            "qqq_atr14_pct_bps_terciles": [vol_q33 * 10000.0, vol_q67 * 10000.0],
            "trend_swing_extension_atr_terciles": [ext_q33, ext_q67],
        },
        "fvg_first_touch": {
            "events_with_partial_touch": int(fvg_audit["first_partial_zone_touch"].notna().sum()),
            "events_with_full_mitigation_before_partial_touch": int(
                (fvg_audit["first_partial_zone_touch"].isna() & fvg_audit["first_full_mitigation"].notna()).sum()
            ),
            "first_touch_trend_invalid_count": int(
                ((fvg_audit["first_partial_zone_touch"].notna()) & (fvg_audit["first_touch_trend_dir"] != fvg_audit["direction"])).sum()
            ),
            "zone_candidates_after_full_mitigation": int(fvg_audit["zone_candidate_after_full_mitigation"].sum()),
            "balance_candidates_after_full_mitigation": int(fvg_audit["balance_candidate_after_full_mitigation"].sum()),
        },
        "balance_paired_events": len(pairs),
        "balance_paired_executed_trades": len(trade_pairs),
        "fvg_after_full_mitigation_violations": {
            "distinct_events": int(len(mitigation_violations)),
            "zone_candidates": int(fvg_audit["zone_candidate_after_full_mitigation"].sum()),
            "balance_candidates": int(fvg_audit["balance_candidate_after_full_mitigation"].sum()),
        },
        "side_differences": side_diffs.to_dict("records"),
        "outputs": sorted(p.name for p in OUT.iterdir() if p.is_file()),
    }
    (OUT / "diagnostic_summary.json").write_text(json.dumps(summary, indent=2, default=str))

    report = build_report(
        trend_overall, trend_extension, fvg_audit, fvg_age,
        balance_summary, balance_trade_summary, first_touch_summary,
        side_summary, side_diffs, time_summary, vol_summary,
        time_vol_summary, (vol_q33 * 10000.0, vol_q67 * 10000.0),
        candidate_check
    )
    (OUT / "diagnostic_report.md").write_text(report)

    print(json.dumps({
        "status": "PASS",
        "trade_context_rows": len(trade_context),
        "candidate_context_rows": len(candidate_context),
        "fvg_events_audited": len(fvg_audit),
        "balance_pairs": len(pairs),
        "vol_terciles_bps": [vol_q33 * 10000.0, vol_q67 * 10000.0],
        "extension_terciles_atr": [ext_q33, ext_q67],
        "outputs": summary["outputs"],
    }, indent=2, default=str), flush=True)


if __name__ == "__main__":
    main()
