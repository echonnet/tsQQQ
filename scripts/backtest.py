#!/usr/bin/env python3
"""Deterministic intraday backtests: Trend, Trend+FVG, and Trend+FVG Balance."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config.json").read_text())
DATA_CFG = CONFIG["data"]
STRAT = CONFIG["strategy"]
COSTS = CONFIG["costs"]
VALIDATION = CONFIG["validation"]
TZ = DATA_CFG["timezone"]
QQQ = DATA_CFG["symbols"]["signal"]
BULL = DATA_CFG["symbols"]["bullish_execution"]
BEAR = DATA_CFG["symbols"]["bearish_execution"]
INPUT_REPORTS_DIR = ROOT / "results" / "reports"
INPUT_SIGNALS_DIR = ROOT / "data" / "signals"
FEATURES_DIR = ROOT / "data" / "derived" / "features"
FIVE_MIN_DIR = ROOT / "data" / "derived" / "5m"


def load_raw(symbol: str, valid_dates: set[str]) -> pd.DataFrame:
    folder = ROOT / "data" / "raw" / "1m_none" / symbol
    paths = sorted(folder.glob("*.parquet"))
    if not paths:
        raise FileNotFoundError(f"No raw minute data for {symbol}")
    df = pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)
    df = df.drop_duplicates(subset=["time_key"]).sort_values("time_key").reset_index(drop=True)
    df["timestamp_et"] = pd.to_datetime(df["time_key"]).dt.tz_localize(TZ)
    df["session_date"] = df["timestamp_et"].dt.strftime("%Y-%m-%d")
    df = df[df["session_date"].isin(valid_dates)].copy()
    return df.sort_values("timestamp_et").reset_index(drop=True)


def add_exec_atr_to_1m(symbol: str, valid_dates: set[str]) -> pd.DataFrame:
    one = load_raw(symbol, valid_dates)
    five = pd.read_parquet(FIVE_MIN_DIR / f"{symbol.replace('.', '_')}_5m.parquet")
    five = five[five["session_date"].isin(valid_dates)][
        ["timestamp_et", "session_date", "atr14"]
    ].sort_values("timestamp_et")
    one = pd.merge_asof(
        one.sort_values("timestamp_et"),
        five,
        on="timestamp_et",
        by="session_date",
        direction="backward",
    )
    return one.sort_values("timestamp_et").reset_index(drop=True)


def next_minute_entry(day_rows: pd.DataFrame, signal_idx: int):
    if signal_idx + 1 >= len(day_rows):
        return None
    return day_rows.iloc[signal_idx + 1]["timestamp_et"]


def make_trend_candidates(qqq_1m_by_day: dict[str, pd.DataFrame], qqq_5m: pd.DataFrame) -> pd.DataFrame:
    rows = []
    first_time = STRAT["first_entry_time"]
    last_time = STRAT["last_entry_time"]
    for day, group in qqq_5m.groupby("session_date", sort=True):
        g = group.sort_values("timestamp_et").reset_index(drop=True)
        previous = g["trend_dir"].shift(1).fillna(0).astype(int)
        starts = g[
            (g["trend_dir"].astype(int) != 0)
            & (g["trend_dir"].astype(int) != previous)
            & (g["timestamp_et"].dt.strftime("%H:%M") >= first_time)
            & (g["timestamp_et"].dt.strftime("%H:%M") <= last_time)
        ]
        minute_day = qqq_1m_by_day.get(day)
        if minute_day is None or minute_day.empty:
            continue
        minute_index = {ts: i for i, ts in enumerate(minute_day["timestamp_et"])}
        for _, signal in starts.iterrows():
            ts = signal["timestamp_et"]
            idx = minute_index.get(ts)
            if idx is None:
                continue
            entry_time = next_minute_entry(minute_day, idx)
            if entry_time is None:
                continue
            rows.append({
                "strategy": "trend",
                "session_date": day,
                "signal_time": ts,
                "entry_bar_end_time": entry_time,
                "direction": int(signal["trend_dir"]),
                "signal_reason": "first_confirmed_5m_trend_transition",
                "fvg_id": None,
            })
    return pd.DataFrame(rows)


def make_fvg_candidates(
    qqq_1m_by_day: dict[str, pd.DataFrame],
    fvg_events: pd.DataFrame,
    variant: str,
) -> pd.DataFrame:
    rows = []
    if fvg_events.empty:
        return pd.DataFrame(rows)
    last_time = STRAT["last_entry_time"]
    for _, event in fvg_events.iterrows():
        day = event["session_date"]
        direction = int(event["direction"])
        minute_day = qqq_1m_by_day.get(day)
        if minute_day is None or minute_day.empty:
            continue
        detected_at = event["detected_at"]
        expires_at = event["expires_at"]
        for idx, bar in minute_day.iterrows():
            ts = bar["timestamp_et"]
            if ts <= detected_at or ts > expires_at:
                continue

            low = float(bar["low"])
            high = float(bar["high"])
            lower = float(event["lower"])
            upper = float(event["upper"])
            ce = float(event["ce"])
            # Permanent invalidation is tested before time, trend and touch filters.
            fully_mitigated = low <= lower if direction == 1 else high >= upper
            if fully_mitigated:
                break

            if ts.strftime("%H:%M") < STRAT["first_entry_time"] or ts.strftime("%H:%M") > last_time:
                continue
            if int(bar.get("trend_dir", 0)) != direction:
                continue

            zone_touched = low <= upper and high >= lower
            touched = (low <= ce <= high) if variant == "trend_fvg_balance" else zone_touched
            if not touched:
                continue

            entry_time = next_minute_entry(minute_day, idx)
            if entry_time is None:
                continue
            rows.append({
                "strategy": variant,
                "session_date": day,
                "signal_time": ts,
                "entry_bar_end_time": entry_time,
                "direction": direction,
                "signal_reason": "fvg_balance_touch" if variant.endswith("balance") else "fvg_zone_touch",
                "fvg_id": event["fvg_id"],
                "fvg_lower": lower,
                "fvg_upper": upper,
                "fvg_ce": ce,
                "fvg_detected_at": detected_at,
                "fvg_expires_at": expires_at,
            })
            break
    result = pd.DataFrame(rows)
    if not result.empty:
        result = (
            result.sort_values(["session_date", "signal_time", "fvg_id"])
            .drop_duplicates(subset=["session_date", "signal_time", "direction"], keep="first")
            .reset_index(drop=True)
        )
    return result

def make_splits(valid_dates: list[str]) -> dict[str, list[str]]:
    n = len(valid_dates)
    train_end = int(n * float(VALIDATION["train_fraction"]))
    val_end = int(n * (float(VALIDATION["train_fraction"]) + float(VALIDATION["validation_fraction"])))
    return {
        "train": valid_dates[:train_end],
        "validation": valid_dates[train_end:val_end],
        "test_oos": valid_dates[val_end:],
    }


SPLIT_ORDER = ("train", "validation", "test_oos")
STRATEGY_ORDER = ("trend", "trend_fvg", "trend_fvg_balance")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Run deterministic tsQQQ backtests on explicitly selected chronological splits."
    )
    parser.add_argument(
        "--splits",
        nargs="+",
        choices=SPLIT_ORDER,
        default=["train", "validation"],
        metavar="SPLIT",
        help="Splits to run. Defaults to train and validation; historical test_oos must be requested explicitly.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory. Defaults to a new UTC-stamped directory under results/runs/.",
    )
    parser.add_argument(
        "--source-commit",
        default=None,
        help="Git commit SHA identifying the source revision used for this run.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Allow writing into a non-empty output directory; unrelated existing files are preserved.",
    )
    return parser.parse_args(argv)


def select_splits(
    all_splits: dict[str, list[str]],
    requested: list[str],
) -> dict[str, list[str]]:
    requested_set = set(requested)
    unknown = requested_set.difference(all_splits)
    if unknown:
        raise ValueError(f"Unknown split(s): {sorted(unknown)}")
    selected = {
        name: dates
        for name, dates in all_splits.items()
        if name in requested_set
    }
    if not selected:
        raise ValueError("At least one split must be selected.")
    return selected


def select_session_dates(
    valid_dates: list[str],
    requested_splits: list[str],
) -> tuple[dict[str, list[str]], set[str]]:
    selected_splits = select_splits(make_splits(valid_dates), requested_splits)
    selected_dates = {
        session_date
        for split_dates in selected_splits.values()
        for session_date in split_dates
    }
    return selected_splits, selected_dates


def write_split_sessions(output_root: Path, splits: dict[str, list[str]]) -> Path:
    rows = [
        {"split": name, "session_date": session_date}
        for name, dates in splits.items()
        for session_date in dates
    ]
    path = output_root / "split_sessions.csv"
    pd.DataFrame(rows, columns=["split", "session_date"]).to_csv(path, index=False)
    return path


def resolve_output_dir(output_dir: Path | None, now: pd.Timestamp | None = None) -> Path:
    if output_dir is None:
        timestamp = (now or pd.Timestamp.now(tz="UTC")).strftime("%Y%m%dT%H%M%S%fZ")
        return ROOT / "results" / "runs" / f"backtest-{timestamp}"
    path = Path(output_dir)
    return (path if path.is_absolute() else ROOT / path).resolve()


def generated_output_paths(output_root: Path) -> list[Path]:
    reports_dir = output_root / "reports"
    trades_dir = output_root / "trades"
    signals_dir = output_root / "signals"
    paths = [
        output_root / "split_sessions.csv",
        output_root / "run_manifest.json",
        reports_dir / "backtest_summary.csv",
        reports_dir / "backtest_summary.json",
        reports_dir / "backtest_report.json",
        trades_dir / "all_trades.csv",
        trades_dir / "all_trades.parquet",
        trades_dir / "skipped_candidates.csv",
    ]
    for cost_name, cost_cfg in COSTS.items():
        if not isinstance(cost_cfg, dict):
            continue
        for strategy in STRATEGY_ORDER:
            for split in SPLIT_ORDER:
                paths.append(trades_dir / f"{strategy}_{cost_name}_{split}.csv")
    paths.extend(
        signals_dir / f"{strategy}_candidates.parquet"
        for strategy in STRATEGY_ORDER
    )
    return paths


def remove_generated_output_files(output_root: Path) -> None:
    root = output_root.resolve()
    for path in generated_output_paths(output_root):
        if any(parent.is_symlink() for parent in path.parents if parent != output_root):
            raise RuntimeError(
                f"Refusing to overwrite generated output through a symlink parent: {path}"
            )
        if path.is_symlink():
            path.unlink()
            continue
        if not path.exists():
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise RuntimeError(f"Refusing to remove output outside the run directory: {path}")
        if not path.is_file():
            raise IsADirectoryError(f"Expected generated output file, found directory: {path}")
        path.unlink()


def existing_generated_output_files(output_root: Path) -> list[Path]:
    return [path for path in generated_output_paths(output_root) if path.is_file()]


def resolve_source_commit(source_commit: str | None = None) -> str:
    if source_commit and source_commit.strip():
        return source_commit.strip()
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    resolved = result.stdout.strip()
    if not resolved:
        raise RuntimeError("Git returned an empty source commit; pass --source-commit explicitly.")
    return resolved


def prepare_output_dirs(output_root: Path, overwrite: bool = False):
    if output_root.exists():
        if not output_root.is_dir():
            raise NotADirectoryError(f"Output path is not a directory: {output_root}")
        if any(output_root.iterdir()) and not overwrite:
            raise FileExistsError(
                f"Refusing to overwrite non-empty output directory: {output_root}. "
                "Choose a new --output-dir or pass --overwrite explicitly."
            )
        if overwrite:
            remove_generated_output_files(output_root)
    reports_dir = output_root / "reports"
    trades_dir = output_root / "trades"
    signals_dir = output_root / "signals"
    for path in (reports_dir, trades_dir, signals_dir):
        path.mkdir(parents=True, exist_ok=True)
    return reports_dir, trades_dir, signals_dir


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_fingerprint(path: Path) -> dict:
    return {
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
    }


def build_run_manifest(
    output_root: Path,
    args,
    split_ranges: dict,
    candidate_counts: dict,
    fvg_event_count: int,
    quality_path: Path,
) -> dict:
    raw_paths = []
    for symbol in (QQQ, BULL, BEAR):
        raw_paths.extend(sorted((ROOT / "data" / "raw" / "1m_none" / symbol).glob("*.parquet")))

    input_paths = [
        Path(__file__).resolve(),
        ROOT / "config.json",
        quality_path,
        FEATURES_DIR / "US_QQQ_1m_features.parquet",
        FEATURES_DIR / "US_QQQ_5m_features.parquet",
        INPUT_SIGNALS_DIR / "US_QQQ_fvg_events.parquet",
        FIVE_MIN_DIR / f"{BULL.replace('.', '_')}_5m.parquet",
        FIVE_MIN_DIR / f"{BEAR.replace('.', '_')}_5m.parquet",
        *raw_paths,
    ]
    input_paths = list(dict.fromkeys(path.resolve() for path in input_paths))
    missing = [str(path) for path in input_paths if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Missing run-manifest input(s): {missing}")

    input_files = {
        str(path.relative_to(ROOT)): file_fingerprint(path)
        for path in input_paths
    }
    output_paths = [
        path for path in existing_generated_output_files(output_root)
        if path.name != "run_manifest.json"
    ]
    output_files = {
        str(path.relative_to(output_root)): file_fingerprint(path)
        for path in output_paths
    }
    config_fingerprint = file_fingerprint(ROOT / "config.json")
    script_fingerprint = file_fingerprint(Path(__file__).resolve())

    return {
        "run_id": output_root.name,
        "generated_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
        "source_commit": args.source_commit,
        "backtest_script_sha256": script_fingerprint["sha256"],
        "config_sha256": config_fingerprint["sha256"],
        "selected_splits": split_ranges,
        "split_sessions_file": {
            "path": "split_sessions.csv",
            **file_fingerprint(output_root / "split_sessions.csv"),
        },
        "strategy_parameters": STRAT,
        "cost_scenarios": {
            name: value for name, value in COSTS.items() if isinstance(value, dict)
        },
        "candidate_counts": candidate_counts,
        "fvg_events": fvg_event_count,
        "inputs": input_files,
        "outputs": output_files,
    }


def simulate_variant(
    strategy: str,
    candidates: pd.DataFrame,
    exec_by_symbol: dict[str, dict[str, pd.DataFrame]],
    exec_index_by_symbol: dict[str, dict[str, dict]],
    exec5_by_symbol: dict[str, dict[str, pd.DataFrame]],
    split_dates: list[str],
    cost_name: str,
    cost_cfg: dict,
) -> tuple[list[dict], list[dict]]:
    split_set = set(split_dates)
    selected = candidates[candidates["session_date"].isin(split_set)].copy()
    if not selected.empty:
        selected = selected.sort_values(["entry_bar_end_time", "signal_time"]).reset_index(drop=True)

    spread = float(cost_cfg["spread_bps_per_side"])
    slippage = float(cost_cfg["slippage_bps_per_side"])
    fees = float(cost_cfg["fees_bps_per_side"])
    variable_bps = spread + slippage + fees
    variable_rate = variable_bps / 10000.0
    fixed_fee = float(cost_cfg.get("fixed_fee_per_order_usd", 0.0))

    initial_capital = float(STRAT["initial_capital_usd"])
    risk_budget = float(STRAT["risk_per_trade_usd"])
    daily_loss_limit = float(STRAT["daily_loss_limit_usd"])
    max_trades = int(STRAT["max_trades_per_day"])
    stop_multiple = float(STRAT["stop_atr_multiple"])
    min_stop_pct = float(STRAT["minimum_stop_pct"])
    target_multiple = float(STRAT["target_r_multiple"])

    trades: list[dict] = []
    skipped: list[dict] = []
    equity = initial_capital
    trade_id = 0

    for day, day_candidates in selected.groupby("session_date", sort=True):
        daily_realized = 0.0
        daily_count = 0
        last_exit_ts = None
        day_candidates = day_candidates.sort_values(["entry_bar_end_time", "signal_time"])
        for _, signal in day_candidates.iterrows():
            direction = int(signal["direction"])
            instrument = BULL if direction == 1 else BEAR
            exec_day = exec_by_symbol[instrument].get(day)
            if exec_day is None or exec_day.empty:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "no_execution_data"})
                continue
            if daily_count >= max_trades:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "daily_trade_limit"})
                continue
            if daily_realized <= -daily_loss_limit:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "daily_loss_limit"})
                continue
            if last_exit_ts is not None and signal["signal_time"] < last_exit_ts:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "position_overlap"})
                continue

            entry_idx = exec_index_by_symbol[instrument].get(day, {}).get(signal["entry_bar_end_time"])
            if entry_idx is None:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "entry_bar_missing"})
                continue
            entry_idx = int(entry_idx)
            entry_bar = exec_day.iloc[entry_idx]
            entry_price = float(entry_bar["open"])
            if not np.isfinite(entry_price) or entry_price <= 0:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "invalid_entry_price"})
                continue

            exec5_day = exec5_by_symbol[instrument].get(day)
            if exec5_day is None or exec5_day.empty:
                atr = np.nan
            else:
                atr_pos = int(exec5_day["timestamp_et"].searchsorted(signal["signal_time"], side="right")) - 1
                atr = float(exec5_day.iloc[atr_pos]["atr14"]) if atr_pos >= 0 else np.nan
            if not np.isfinite(atr) or atr <= 0:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "atr_not_ready"})
                continue

            stop_distance = max(atr * stop_multiple, entry_price * min_stop_pct)
            stop_price = entry_price - stop_distance
            target_price = entry_price + stop_distance * target_multiple
            estimated_variable_roundtrip_per_share = (entry_price + stop_price) * variable_rate
            cash_shares = int(math.floor(equity / (entry_price * (1.0 + variable_rate) + fixed_fee)))
            shares = 0
            for quantity in range(1, cash_shares + 1):
                planned_risk = (
                    stop_distance * quantity
                    + estimated_variable_roundtrip_per_share * quantity
                    + 2.0 * fixed_fee
                )
                if planned_risk <= risk_budget + 1e-9:
                    shares = quantity
            if shares <= 0:
                skipped.append({"strategy": strategy, "cost_scenario": cost_name, "session_date": day,
                                "signal_time": signal["signal_time"], "reason": "one_share_exceeds_risk_budget"})
                continue

            exit_idx = None
            raw_exit_price = None
            exit_reason = None
            ambiguous_bar = False
            for j in range(entry_idx, len(exec_day)):
                bar = exec_day.iloc[j]
                stop_hit = float(bar["low"]) <= stop_price
                target_hit = float(bar["high"]) >= target_price
                if stop_hit:
                    # If price gaps below the stop at the minute open, use the worse open.
                    raw_exit_price = min(float(bar["open"]), stop_price)
                    exit_idx = j
                    exit_reason = "STOP"
                    ambiguous_bar = bool(target_hit)
                    break
                if target_hit:
                    # Do not assume favorable price improvement through a target limit.
                    raw_exit_price = target_price
                    exit_idx = j
                    exit_reason = "TARGET"
                    break

            if exit_idx is None:
                exit_idx = len(exec_day) - 1
                raw_exit_price = float(exec_day.iloc[exit_idx]["close"])
                exit_reason = "EOD"

            exit_bar = exec_day.iloc[exit_idx]
            gross_pnl = (raw_exit_price - entry_price) * shares
            variable_cost = (entry_price + raw_exit_price) * shares * variable_rate
            fixed_cost = 2.0 * fixed_fee
            total_cost = variable_cost + fixed_cost
            net_pnl = gross_pnl - total_cost
            initial_risk = (
                stop_distance * shares
                + estimated_variable_roundtrip_per_share * shares
                + fixed_cost
            )
            net_r = net_pnl / initial_risk if initial_risk > 0 else np.nan
            entry_fill = entry_price * (1.0 + variable_rate)
            exit_fill = raw_exit_price * (1.0 - variable_rate)
            hold_minutes = (exit_bar["timestamp_et"] - signal["signal_time"]).total_seconds() / 60.0

            trade_id += 1
            trade = {
                "trade_id": trade_id,
                "strategy": strategy,
                "cost_scenario": cost_name,
                "session_date": day,
                "direction": "BULLISH_QQQ" if direction == 1 else "BEARISH_QQQ",
                "instrument": instrument,
                "signal_time": signal["signal_time"],
                "entry_time": signal["signal_time"],
                "entry_bar_end_time": signal["entry_bar_end_time"],
                "exit_time": exit_bar["timestamp_et"],
                "signal_reason": signal["signal_reason"],
                "fvg_id": signal.get("fvg_id"),
                "entry_price_mid": entry_price,
                "entry_fill_est": entry_fill,
                "stop_price": stop_price,
                "target_price": target_price,
                "exit_price_mid": raw_exit_price,
                "exit_fill_est": exit_fill,
                "shares": shares,
                "stop_distance_per_share": stop_distance,
                "initial_risk_usd": initial_risk,
                "gross_pnl_usd": gross_pnl,
                "variable_cost_usd": variable_cost,
                "fixed_cost_usd": fixed_cost,
                "total_cost_usd": total_cost,
                "net_pnl_usd": net_pnl,
                "net_r": net_r,
                "return_on_notional_pct": net_pnl / (entry_price * shares) * 100.0,
                "hold_minutes": hold_minutes,
                "exit_reason": exit_reason,
                "same_bar_stop_target_ambiguous": ambiguous_bar,
                "equity_after_trade": equity + net_pnl,
            }
            trades.append(trade)
            equity += net_pnl
            daily_realized += net_pnl
            daily_count += 1
            last_exit_ts = exit_bar["timestamp_et"]

    return trades, skipped


def bootstrap_expectancy(trades: pd.DataFrame) -> tuple[float | None, float | None]:
    if trades.empty:
        return None, None
    daily = trades.groupby("session_date").agg(
        total_r=("net_r", "sum"),
        count=("net_r", "count"),
    )
    if len(daily) < 5:
        return None, None
    rng = np.random.default_rng(int(VALIDATION["bootstrap_seed"]))
    reps = int(VALIDATION["bootstrap_replicates"])
    values = daily[["total_r", "count"]].to_numpy(dtype=float)
    estimates = np.empty(reps, dtype=float)
    n = len(values)
    for i in range(reps):
        sample = values[rng.integers(0, n, size=n)]
        total_count = sample[:, 1].sum()
        estimates[i] = sample[:, 0].sum() / total_count if total_count else np.nan
    estimates = estimates[np.isfinite(estimates)]
    if not len(estimates):
        return None, None
    return float(np.quantile(estimates, 0.025)), float(np.quantile(estimates, 0.975))


def metrics_for(trades: pd.DataFrame, initial_capital: float, split: str, strategy: str, cost_name: str) -> dict:
    if trades.empty:
        return {
            "strategy": strategy, "cost_scenario": cost_name, "split": split,
            "trades": 0, "win_rate": None, "gross_pnl_usd": 0.0,
            "total_cost_usd": 0.0, "net_pnl_usd": 0.0, "return_pct": 0.0,
            "expectancy_usd": None, "expectancy_r": None, "expectancy_r_ci_low": None,
            "expectancy_r_ci_high": None, "profit_factor": None,
            "max_drawdown_pct": 0.0, "avg_hold_minutes": None,
            "avg_trades_per_active_day": None, "edge_status": "NO_TRADES",
        }

    net = trades["net_pnl_usd"].astype(float)
    wins = net[net > 0]
    losses = net[net < 0]
    gross_profit = float(wins.sum())
    gross_loss = float(abs(losses.sum()))
    pf = gross_profit / gross_loss if gross_loss > 0 else None
    equity = initial_capital + net.cumsum()
    peak = equity.cummax().clip(lower=initial_capital)
    drawdown = equity / peak - 1.0
    ci_low, ci_high = bootstrap_expectancy(trades)
    n = len(trades)
    expectancy_r = float(trades["net_r"].mean())
    if split == "test_oos":
        if n >= 100 and ci_high is not None and ci_high < 0:
            status = "NEGATIVE_EDGE_EVIDENCE"
        elif n < int(VALIDATION["minimum_oos_trades_for_preliminary_review"]):
            status = "INSUFFICIENT_SAMPLE"
        elif expectancy_r <= 0 or pf is None or pf < float(VALIDATION["target_profit_factor"]) or (ci_low is not None and ci_low <= 0):
            status = "NO_EDGE_EVIDENCE"
        else:
            status = "PRELIMINARY_EDGE_CANDIDATE"
    else:
        status = "DESCRIPTIVE_ONLY"
    active_days = trades["session_date"].nunique()
    return {
        "strategy": strategy,
        "cost_scenario": cost_name,
        "split": split,
        "trades": n,
        "active_days": int(active_days),
        "win_rate": float((net > 0).mean()),
        "gross_pnl_usd": float(trades["gross_pnl_usd"].sum()),
        "total_cost_usd": float(trades["total_cost_usd"].sum()),
        "net_pnl_usd": float(net.sum()),
        "return_pct": float(net.sum() / initial_capital * 100.0),
        "expectancy_usd": float(net.mean()),
        "expectancy_r": expectancy_r,
        "expectancy_r_ci_low": ci_low,
        "expectancy_r_ci_high": ci_high,
        "profit_factor": pf,
        "max_drawdown_pct": float(drawdown.min() * 100.0),
        "avg_hold_minutes": float(trades["hold_minutes"].mean()),
        "avg_trades_per_active_day": float(n / active_days) if active_days else None,
        "avg_cost_per_trade_usd": float(trades["total_cost_usd"].mean()),
        "edge_status": status,
    }


def main(argv=None):
    args = parse_args(argv)
    args.source_commit = resolve_source_commit(args.source_commit)
    quality_path = INPUT_REPORTS_DIR / "data_quality.json"
    if not quality_path.is_file():
        raise FileNotFoundError(f"Data-quality report not found: {quality_path}")
    output_root = resolve_output_dir(args.output_dir)
    reports_dir, trades_dir, signals_out_dir = prepare_output_dirs(output_root, args.overwrite)
    quality = json.loads(quality_path.read_text())
    valid_dates = quality["common_complete_session_dates"]
    if len(valid_dates) < 100:
        raise RuntimeError(f"Too few complete sessions for research: {len(valid_dates)}")
    splits, selected_dates = select_session_dates(valid_dates, args.splits)

    qqq_1m = pd.read_parquet(FEATURES_DIR / "US_QQQ_1m_features.parquet")
    qqq_5m = pd.read_parquet(FEATURES_DIR / "US_QQQ_5m_features.parquet")
    fvg_events = pd.read_parquet(INPUT_SIGNALS_DIR / "US_QQQ_fvg_events.parquet")
    qqq_1m = qqq_1m[qqq_1m["session_date"].isin(selected_dates)].copy()
    qqq_5m = qqq_5m[qqq_5m["session_date"].isin(selected_dates)].copy()
    fvg_events = fvg_events[fvg_events["session_date"].isin(selected_dates)].copy()

    qqq_1m_by_day = {
        day: group.sort_values("timestamp_et").reset_index(drop=True)
        for day, group in qqq_1m.groupby("session_date", sort=True)
    }
    trend_candidates = make_trend_candidates(qqq_1m_by_day, qqq_5m)
    fvg_candidates = make_fvg_candidates(qqq_1m_by_day, fvg_events, "trend_fvg")
    balance_candidates = make_fvg_candidates(qqq_1m_by_day, fvg_events, "trend_fvg_balance")
    candidate_map = {
        "trend": trend_candidates,
        "trend_fvg": fvg_candidates,
        "trend_fvg_balance": balance_candidates,
    }
    for name, frame in candidate_map.items():
        frame.to_parquet(signals_out_dir / f"{name}_candidates.parquet", index=False, compression="zstd")

    exec_frames = {
        BULL: add_exec_atr_to_1m(BULL, selected_dates),
        BEAR: add_exec_atr_to_1m(BEAR, selected_dates),
    }
    exec_by_symbol = {
        symbol: {
            day: group.sort_values("timestamp_et").reset_index(drop=True)
            for day, group in frame.groupby("session_date", sort=True)
        }
        for symbol, frame in exec_frames.items()
    }
    exec_index_by_symbol = {
        symbol: {
            day: {ts: i for i, ts in enumerate(group["timestamp_et"])}
            for day, group in days.items()
        }
        for symbol, days in exec_by_symbol.items()
    }
    exec5_by_symbol = {}
    for symbol in [BULL, BEAR]:
        frame = pd.read_parquet(FIVE_MIN_DIR / f"{symbol.replace('.', '_')}_5m.parquet")
        frame = frame[frame["session_date"].isin(selected_dates)]
        exec5_by_symbol[symbol] = {
            day: group.sort_values("timestamp_et").reset_index(drop=True)
            for day, group in frame.groupby("session_date", sort=True)
        }
    summary_rows = []
    all_trade_frames = []
    all_skipped = []

    for cost_name, cost_cfg in COSTS.items():
        if not isinstance(cost_cfg, dict):
            continue
        for strategy, candidates in candidate_map.items():
            for split, dates in splits.items():
                trades, skipped = simulate_variant(
                    strategy, candidates, exec_by_symbol, exec_index_by_symbol, exec5_by_symbol,
                    dates, cost_name, cost_cfg
                )
                trade_df = pd.DataFrame(trades)
                if not trade_df.empty:
                    trade_df["split"] = split
                    trade_df.to_csv(trades_dir / f"{strategy}_{cost_name}_{split}.csv", index=False)
                    all_trade_frames.append(trade_df)
                else:
                    pd.DataFrame().to_csv(trades_dir / f"{strategy}_{cost_name}_{split}.csv", index=False)
                if skipped:
                    for item in skipped:
                        item["split"] = split
                    all_skipped.extend(skipped)
                summary_rows.append(
                    metrics_for(
                        trade_df,
                        float(STRAT["initial_capital_usd"]),
                        split,
                        strategy,
                        cost_name,
                    )
                )
                print(json.dumps({
                    "strategy": strategy, "cost_scenario": cost_name, "split": split,
                    "trades": len(trade_df),
                    "net_pnl_usd": float(trade_df["net_pnl_usd"].sum()) if not trade_df.empty else 0.0,
                }), flush=True)

    summary = pd.DataFrame(summary_rows)
    summary.to_csv(reports_dir / "backtest_summary.csv", index=False)
    (reports_dir / "backtest_summary.json").write_text(summary.to_json(orient="records", indent=2))

    if all_trade_frames:
        all_trades = pd.concat(all_trade_frames, ignore_index=True)
        all_trades.to_csv(trades_dir / "all_trades.csv", index=False)
        all_trades.to_parquet(trades_dir / "all_trades.parquet", index=False, compression="zstd")
    else:
        all_trades = pd.DataFrame()
    pd.DataFrame(all_skipped).to_csv(trades_dir / "skipped_candidates.csv", index=False)

    split_ranges = {
        name: {
            "sessions": len(dates),
            "start": dates[0] if dates else None,
            "end": dates[-1] if dates else None,
        }
        for name, dates in splits.items()
    }
    write_split_sessions(output_root, splits)
    report = {
        "methodology": {
            "signal_source": "QQQ",
            "execution": {"bullish": BULL, "bearish": BEAR},
            "position_side": "Long-only ETF purchases; bearish QQQ signals buy SQQQ.",
            "opening_range": "09:30-10:00 ET; no entry signal before 10:00 ET.",
            "trend": "5m QQQ confirmed 2-left/2-right swing HH+HL or LH+LL, filtered by session VWAP.",
            "fvg": "Three-candle 5m FVG with middle-bar displacement body >= 1.0 x session ATR(14), close-location confirmation; first retracement touch within 12 bars.",
            "balance": "FVG 50% midpoint (consequent encroachment) touch.",
            "entry": "Fill at the next 1m execution-ETF bar open, at the signal bar's close-time boundary; entry_bar_end_time records the next bar's Futu end label.",
            "stop": "1.0 x execution-ETF 5m ATR(14), minimum 0.3% of entry price.",
            "target": "2.0R.",
            "exit": "Stop/target or session close; if stop and target both touch in one 1m bar, assume stop first.",
            "risk": "USD 200 initial capital, USD 1 risk budget per trade, USD 2 daily loss limit, max 2 trades/day, cash-only share sizing.",
            "data_adjustment": "AuType.NONE; historical unadjusted prices preserve actual historical per-share price for USD 200 cash sizing. ATR and structure reset each session to avoid overnight split gaps.",
            "cost_model": "Variable cost charged each side: 5 bps spread proxy + 3 bps slippage + 1 bp fee proxy. Stress scenario adds USD 0.99 fixed fee per order; not an assertion of actual Futu fees. Under the USD 1 planned-risk cap, that fixed-fee stress permits no one-share entry.",
            "validation": "Chronological 60% train / 20% validation / final 20% historical test_oos by complete trading sessions; Train and Validation are the default selected splits. Historical test_oos is excluded unless explicitly requested and is not used for candidate selection.",
            "limitations": [
                "Historical Bid/Ask and queue position are unavailable; spread/slippage are modeled, not replayed.",
                "Intrabar stop/target ordering is unknown; ambiguous bars are resolved pessimistically as stop-first.",
                "Futu minute-bar timestamp is treated as America/New_York bar-end time.",
                "This is a research baseline, not a recommendation or a live trading system."
            ],
        },
        "split_ranges": split_ranges,
        "selected_splits": list(splits),
        "source_commit": args.source_commit,
        "output_dir": str(output_root),
        "backtest_script_sha256": sha256_file(Path(__file__).resolve()),
        "config_sha256": sha256_file(ROOT / "config.json"),
        "candidate_counts": {name: int(len(frame)) for name, frame in candidate_map.items()},
        "fvg_events": int(len(fvg_events)),
        "summary_rows": summary_rows,
        "trades_written": int(len(all_trades)),
        "skipped_candidates": int(len(all_skipped)),
        "completed_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
    }
    (reports_dir / "backtest_report.json").write_text(json.dumps(report, indent=2, default=str))
    run_manifest = build_run_manifest(
        output_root,
        args,
        split_ranges,
        report["candidate_counts"],
        report["fvg_events"],
        quality_path,
    )
    (output_root / "run_manifest.json").write_text(json.dumps(run_manifest, indent=2, default=str))
    print(json.dumps({
        "output_dir": str(output_root),
        "selected_splits": list(splits),
        "split_ranges": split_ranges,
        "candidate_counts": report["candidate_counts"],
        "trades_written": report["trades_written"],
        "summary": summary_rows,
    }, default=str), flush=True)


if __name__ == "__main__":
    main()
