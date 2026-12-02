#!/usr/bin/env python3
"""Build 5m bars, intraday features, FVG events, and a session-level data quality audit."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config.json").read_text())
DATA_CFG = CONFIG["data"]
STRAT = CONFIG["strategy"]
TZ = DATA_CFG["timezone"]
SYMBOLS = list(DATA_CFG["symbols"].values())
RAW_ROOT = ROOT / "data" / "raw" / "1m_none"
DERIVED = ROOT / "data" / "derived"
FEATURES = DERIVED / "features"
FIVE_MIN = DERIVED / "5m"
SIGNALS = ROOT / "data" / "signals"
REPORTS = ROOT / "results" / "reports"


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def observed(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def market_holidays(year: int) -> set[date]:
    holidays: set[date] = set()
    for y in range(year - 1, year + 2):
        new_year = date(y, 1, 1)
        # NYSE does not close on the preceding Friday when New Year's Day is Saturday.
        if new_year.weekday() == 6:
            holidays.add(new_year + timedelta(days=1))
        elif new_year.weekday() < 5:
            holidays.add(new_year)
        holidays.add(observed(date(y, 12, 25)))
        holidays.add(nth_weekday(y, 1, 0, 3))   # MLK
        holidays.add(nth_weekday(y, 2, 0, 3))   # Presidents Day
        holidays.add(easter_sunday(y) - timedelta(days=2))  # Good Friday
        holidays.add(last_weekday(y, 5, 0))     # Memorial Day
        if y >= 2022:
            holidays.add(observed(date(y, 6, 19)))  # Juneteenth
        holidays.add(observed(date(y, 7, 4)))       # Independence Day
        holidays.add(nth_weekday(y, 9, 0, 1))       # Labor Day
        holidays.add(nth_weekday(y, 11, 3, 4))      # Thanksgiving
    holidays.update({date(2018, 12, 5), date(2025, 1, 9)})  # national days of mourning
    return holidays


def early_closes(year: int, holidays: set[date]) -> set[date]:
    thanksgiving = nth_weekday(year, 11, 3, 4)
    early = {thanksgiving + timedelta(days=1)}
    christmas_eve = date(year, 12, 24)
    if christmas_eve.weekday() < 5 and christmas_eve not in holidays:
        early.add(christmas_eve)
    # NYSE's scheduled Independence Day early close is July 3 when it is a trading day.
    july_third = date(year, 7, 3)
    if july_third.weekday() < 5 and july_third not in holidays:
        early.add(july_third)
    return early


def load_symbol(symbol: str) -> pd.DataFrame:
    paths = sorted((RAW_ROOT / symbol).glob("*.parquet"))
    if not paths:
        raise FileNotFoundError(f"No raw partitions found for {symbol} under {RAW_ROOT / symbol}")
    frames = [pd.read_parquet(path) for path in paths]
    df = pd.concat(frames, ignore_index=True)
    df = df.drop_duplicates(subset=["time_key"]).sort_values("time_key").reset_index(drop=True)
    df["timestamp_et"] = pd.to_datetime(df["time_key"]).dt.tz_localize(TZ)
    df["session_date"] = df["timestamp_et"].dt.strftime("%Y-%m-%d")
    for col in ["open", "high", "low", "close", "volume", "turnover"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close", "volume"])
    return df


def quality_for_symbol(symbol: str, df: pd.DataFrame, end_date: date) -> dict:
    actual_dates = sorted(date.fromisoformat(x) for x in df["session_date"].unique())
    start = date.fromisoformat(DATA_CFG["start_date"])
    holidays = set()
    early = set()
    for year in range(start.year, end_date.year + 1):
        holidays |= market_holidays(year)
        early |= early_closes(year, market_holidays(year))
    expected_dates = []
    d = start
    while d <= end_date:
        if d.weekday() < 5 and d not in holidays:
            expected_dates.append(d)
        d += timedelta(days=1)

    counts = df.groupby("session_date").size().to_dict()
    times_by_day = {
        day_text: set(pd.to_datetime(group["time_key"]).dt.strftime("%H:%M:%S"))
        for day_text, group in df.groupby("session_date", sort=False)
    }
    last_actual = max(actual_dates) if actual_dates else None
    partial_tail = None
    if last_actual and last_actual == end_date:
        expected_tail = 210 if last_actual in early else 390
        if counts.get(last_actual.isoformat(), 0) < expected_tail:
            partial_tail = last_actual

    missing_sessions = []
    incomplete_sessions = []
    missing_slots_total = 0
    daily_counts = {}
    for day in expected_dates:
        day_text = day.isoformat()
        expected_close = "13:00:00" if day in early else "16:00:00"
        expected_count = 210 if day in early else 390
        actual_count = int(counts.get(day_text, 0))
        daily_counts[str(actual_count)] = daily_counts.get(str(actual_count), 0) + 1
        if actual_count == 0:
            if day != partial_tail:
                missing_sessions.append(day_text)
            continue
        if day == partial_tail:
            continue
        actual_times = times_by_day.get(day_text, set())
        expected_times = set(
            pd.date_range(
                f"{day_text} 09:31:00",
                f"{day_text} {expected_close}",
                freq="min",
            ).strftime("%H:%M:%S")
        )
        missing = sorted(expected_times - actual_times)
        extra = sorted(actual_times - expected_times)
        if actual_count != expected_count or missing or extra:
            missing_slots_total += len(missing)
            incomplete_sessions.append(
                {
                    "date": day_text,
                    "expected_bars": expected_count,
                    "actual_bars": actual_count,
                    "missing_count": len(missing),
                    "missing_examples": missing[:8],
                    "unexpected_count": len(extra),
                    "unexpected_examples": extra[:8],
                }
            )

    expected_set = set(expected_dates)
    actual_set = set(actual_dates)
    unexpected_dates = sorted(x.isoformat() for x in actual_set - expected_set)
    complete_dates = []
    for day in expected_dates:
        text_day = day.isoformat()
        expected_count = 210 if day in early else 390
        if day == partial_tail:
            continue
        if counts.get(text_day, 0) != expected_count:
            continue
        if any(x["date"] == text_day for x in incomplete_sessions):
            continue
        complete_dates.append(text_day)

    return {
        "symbol": symbol,
        "rows": int(len(df)),
        "first_time_key": str(df["time_key"].min()),
        "last_time_key": str(df["time_key"].max()),
        "actual_sessions": len(actual_dates),
        "expected_sessions_in_range": len(expected_dates),
        "complete_sessions": len(complete_dates),
        "partial_tail_session": partial_tail.isoformat() if partial_tail else None,
        "missing_sessions": missing_sessions,
        "incomplete_sessions": incomplete_sessions,
        "missing_rth_minute_slots": int(missing_slots_total),
        "unexpected_dates": unexpected_dates,
        "daily_bar_count_distribution": daily_counts,
        "complete_session_dates": complete_dates,
    }


def add_1m_features(df: pd.DataFrame) -> pd.DataFrame:
    parts = []
    for day, group in df.groupby("session_date", sort=True):
        g = group.sort_values("timestamp_et").copy()
        typical = (g["high"] + g["low"] + g["close"]) / 3.0
        vol = g["volume"].clip(lower=0)
        cumulative_volume = vol.cumsum().replace(0, np.nan)
        g["vwap"] = (typical * vol).cumsum() / cumulative_volume

        time_text = g["timestamp_et"].dt.strftime("%H:%M")
        opening_mask = (time_text >= "09:31") & (time_text <= "10:00")
        opening = g.loc[opening_mask]
        if len(opening) >= STRAT["opening_range_minutes"]:
            or_high = float(opening["high"].max())
            or_low = float(opening["low"].min())
            or_complete = True
        else:
            or_high = np.nan
            or_low = np.nan
            or_complete = False
        g["opening_range_high"] = or_high
        g["opening_range_low"] = or_low
        g["opening_range_complete"] = or_complete
        g["or_breakout_up"] = g["close"] > or_high if or_complete else False
        g["or_breakout_down"] = g["close"] < or_low if or_complete else False
        parts.append(g)
    return pd.concat(parts, ignore_index=True)


def aggregate_5m(df: pd.DataFrame) -> pd.DataFrame:
    parts = []
    for day, group in df.groupby("session_date", sort=True):
        g = group.sort_values("timestamp_et").set_index("timestamp_et")
        resampled = g.resample("5min", origin="start_day", closed="right", label="right").agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
            turnover=("turnover", "sum"),
            minute_count=("close", "count"),
        )
        resampled = resampled.loc[resampled["minute_count"] == 5].copy()
        resampled["session_date"] = day
        resampled["time_key"] = resampled.index.tz_localize(None).strftime("%Y-%m-%d %H:%M:%S")
        parts.append(resampled.reset_index())
    if not parts:
        return pd.DataFrame()
    return pd.concat(parts, ignore_index=True).sort_values("timestamp_et").reset_index(drop=True)


def add_atr_by_session(df: pd.DataFrame, period: int) -> pd.DataFrame:
    parts = []
    for _, group in df.groupby("session_date", sort=True):
        g = group.sort_values("timestamp_et").copy()
        previous_close = g["close"].shift(1)
        true_range = pd.concat(
            [
                g["high"] - g["low"],
                (g["high"] - previous_close).abs(),
                (g["low"] - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        g["true_range"] = true_range
        g["atr14"] = true_range.rolling(period, min_periods=period).mean()
        parts.append(g)
    return pd.concat(parts, ignore_index=True)


def add_market_structure(df: pd.DataFrame) -> pd.DataFrame:
    left = int(STRAT["pivot_left"])
    right = int(STRAT["pivot_right"])
    parts = []
    for _, group in df.groupby("session_date", sort=True):
        g = group.sort_values("timestamp_et").copy().reset_index(drop=True)
        highs = g["high"].to_numpy()
        lows = g["low"].to_numpy()
        n = len(g)
        last_sh = prev_sh = None
        last_sl = prev_sl = None
        pivot_high = np.full(n, np.nan)
        pivot_low = np.full(n, np.nan)
        latest_sh = np.full(n, np.nan)
        previous_sh = np.full(n, np.nan)
        latest_sl = np.full(n, np.nan)
        previous_sl = np.full(n, np.nan)
        trend = np.zeros(n, dtype=np.int8)
        for i in range(n):
            center = i - right
            if center >= left and i + 1 >= left + right + 1:
                left_highs = highs[center-left:center]
                right_highs = highs[center+1:center+right+1]
                left_lows = lows[center-left:center]
                right_lows = lows[center+1:center+right+1]
                if len(left_highs) == left and len(right_highs) == right:
                    if highs[center] > np.max(left_highs) and highs[center] >= np.max(right_highs):
                        prev_sh, last_sh = last_sh, highs[center]
                        pivot_high[i] = highs[center]
                    if lows[center] < np.min(left_lows) and lows[center] <= np.min(right_lows):
                        prev_sl, last_sl = last_sl, lows[center]
                        pivot_low[i] = lows[center]
            if last_sh is not None:
                latest_sh[i] = last_sh
            if prev_sh is not None:
                previous_sh[i] = prev_sh
            if last_sl is not None:
                latest_sl[i] = last_sl
            if prev_sl is not None:
                previous_sl[i] = prev_sl

            bullish_structure = (
                prev_sh is not None and last_sh is not None
                and prev_sl is not None and last_sl is not None
                and last_sh > prev_sh and last_sl > prev_sl
            )
            bearish_structure = (
                prev_sh is not None and last_sh is not None
                and prev_sl is not None and last_sl is not None
                and last_sh < prev_sh and last_sl < prev_sl
            )
            if bullish_structure and g.loc[i, "close"] > g.loc[i, "vwap"]:
                trend[i] = 1
            elif bearish_structure and g.loc[i, "close"] < g.loc[i, "vwap"]:
                trend[i] = -1

        g["pivot_high_confirmed"] = pivot_high
        g["pivot_low_confirmed"] = pivot_low
        g["last_swing_high"] = latest_sh
        g["previous_swing_high"] = previous_sh
        g["last_swing_low"] = latest_sl
        g["previous_swing_low"] = previous_sl
        g["trend_dir"] = trend
        parts.append(g)
    return pd.concat(parts, ignore_index=True)


def detect_fvgs(qqq_5m: pd.DataFrame) -> pd.DataFrame:
    events = []
    threshold = float(STRAT["displacement_body_atr"])
    close_loc_min = float(STRAT["displacement_close_location"])
    expiry_bars = int(STRAT["fvg_expiry_5m_bars"])
    for day, group in qqq_5m.groupby("session_date", sort=True):
        g = group.sort_values("timestamp_et").reset_index(drop=True)
        for i in range(2, len(g)):
            direction = int(g.loc[i, "trend_dir"])
            if direction == 0:
                continue
            middle = i - 1
            atr = g.loc[middle, "atr14"]
            if pd.isna(atr) or atr <= 0:
                continue
            body = abs(float(g.loc[middle, "close"]) - float(g.loc[middle, "open"]))
            if body < threshold * float(atr):
                continue
            bar_range = float(g.loc[middle, "high"] - g.loc[middle, "low"])
            if bar_range <= 0:
                continue
            close_location = (
                (float(g.loc[middle, "close"]) - float(g.loc[middle, "low"])) / bar_range
            )
            if direction == 1:
                gap_exists = float(g.loc[i, "low"]) > float(g.loc[i-2, "high"])
                displacement = (
                    float(g.loc[middle, "close"]) > float(g.loc[middle, "open"])
                    and close_location >= close_loc_min
                )
                lower = float(g.loc[i-2, "high"])
                upper = float(g.loc[i, "low"])
            else:
                gap_exists = float(g.loc[i, "high"]) < float(g.loc[i-2, "low"])
                displacement = (
                    float(g.loc[middle, "close"]) < float(g.loc[middle, "open"])
                    and close_location <= (1.0 - close_loc_min)
                )
                lower = float(g.loc[i, "high"])
                upper = float(g.loc[i-2, "low"])
            if not (gap_exists and displacement and upper > lower):
                continue
            detected = g.loc[i, "timestamp_et"]
            events.append(
                {
                    "fvg_id": f"{day}-{len(events)+1:05d}",
                    "session_date": day,
                    "direction": direction,
                    "detected_at": detected,
                    "displacement_at": g.loc[middle, "timestamp_et"],
                    "lower": lower,
                    "upper": upper,
                    "ce": (lower + upper) / 2.0,
                    "gap_size": upper - lower,
                    "displacement_body": body,
                    "atr14_at_displacement": float(atr),
                    "expires_at": detected + pd.Timedelta(minutes=5 * expiry_bars),
                }
            )
    return pd.DataFrame(events)


def main():
    for path in [FIVE_MIN, FEATURES, SIGNALS, REPORTS]:
        path.mkdir(parents=True, exist_ok=True)

    raw = {symbol: load_symbol(symbol) for symbol in SYMBOLS}
    end_date = date.fromisoformat(DATA_CFG["end_date"])
    quality = {
        symbol: quality_for_symbol(symbol, frame, end_date)
        for symbol, frame in raw.items()
    }
    complete_sets = [set(item["complete_session_dates"]) for item in quality.values()]
    common_complete = sorted(set.intersection(*complete_sets)) if complete_sets else []
    partial_dates = sorted(
        {
            item["partial_tail_session"]
            for item in quality.values()
            if item["partial_tail_session"]
        }
    )

    one_minute_features = {}
    five_minute = {}
    for symbol, frame in raw.items():
        one = add_1m_features(frame)
        five = aggregate_5m(one)
        five = five.merge(
            one[["timestamp_et", "vwap", "opening_range_high", "opening_range_low",
                 "opening_range_complete", "or_breakout_up", "or_breakout_down"]],
            on="timestamp_et",
            how="left",
        )
        five = add_atr_by_session(five, int(STRAT["atr_period_5m"]))
        if symbol == DATA_CFG["symbols"]["signal"]:
            five = add_market_structure(five)
        else:
            five["trend_dir"] = 0
        one_minute_features[symbol] = one
        five_minute[symbol] = five
        five.to_parquet(FIVE_MIN / f"{symbol.replace('.', '_')}_5m.parquet", index=False, compression="zstd")

    qqq = DATA_CFG["symbols"]["signal"]
    qqq_1m = one_minute_features[qqq].copy()
    qqq_5m = five_minute[qqq].copy()
    trend_cols = ["timestamp_et", "session_date", "trend_dir", "atr14",
                  "last_swing_high", "previous_swing_high",
                  "last_swing_low", "previous_swing_low"]
    qqq_1m = pd.merge_asof(
        qqq_1m.sort_values("timestamp_et"),
        qqq_5m[trend_cols].sort_values("timestamp_et"),
        on="timestamp_et",
        by="session_date",
        direction="backward",
    )
    qqq_1m["trend_dir"] = qqq_1m["trend_dir"].fillna(0).astype("int8")
    qqq_1m.to_parquet(FEATURES / "US_QQQ_1m_features.parquet", index=False, compression="zstd")
    qqq_5m.to_parquet(FEATURES / "US_QQQ_5m_features.parquet", index=False, compression="zstd")

    fvg_events = detect_fvgs(qqq_5m)
    fvg_events.to_parquet(SIGNALS / "US_QQQ_fvg_events.parquet", index=False, compression="zstd")

    valid_dates = set(common_complete)
    if valid_dates:
        for symbol, frame in raw.items():
            frame.loc[frame["session_date"].isin(valid_dates)].to_parquet(
                DERIVED / f"{symbol.replace('.', '_')}_1m_complete_sessions.parquet",
                index=False,
                compression="zstd",
            )

    report = {
        "source": "Futu OpenD",
        "timezone": TZ,
        "adjustment": DATA_CFG["futu_adjustment"],
        "extended_hours": DATA_CFG["extended_hours"],
        "bar_timestamp_convention": "Futu time_key is treated as America/New_York bar-end time; 09:31 represents the first 09:30-09:31 RTH minute.",
        "opening_range": "First 30 RTH 1m bars, labels 09:31 through 10:00 ET inclusive.",
        "partial_tail_sessions_excluded_from_backtest": partial_dates,
        "common_complete_sessions": len(common_complete),
        "common_complete_session_dates": common_complete,
        "per_symbol": quality,
        "quality_status": (
            "PASS_WITH_PARTIAL_TAIL" if all(not q["missing_sessions"] and not q["incomplete_sessions"] for q in quality.values())
            else "INCOMPLETE_SESSIONS_FOUND"
        ),
        "fvg_event_count": int(len(fvg_events)),
        "built_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
    }
    (REPORTS / "data_quality.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({
        "quality_status": report["quality_status"],
        "common_complete_sessions": report["common_complete_sessions"],
        "partial_tail": partial_dates,
        "fvg_events": len(fvg_events),
        "per_symbol": {
            s: {
                "rows": q["rows"],
                "sessions": q["actual_sessions"],
                "complete": q["complete_sessions"],
                "missing_sessions": len(q["missing_sessions"]),
                "incomplete_sessions": len(q["incomplete_sessions"]),
                "missing_minute_slots": q["missing_rth_minute_slots"],
            } for s, q in quality.items()
        }
    }, default=str), flush=True)


if __name__ == "__main__":
    main()
