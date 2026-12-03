#!/usr/bin/env python3
"""Reproducible Train/Validation research for the tsQQQ FVG study."""
from __future__ import annotations
import hashlib, json, sys
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "evidence"
sys.path.insert(0, str(ROOT / "scripts"))
import backtest as bt
from build_features import detect_fvgs

SEED, BOOTSTRAPS = 20261203, 2000
LEFT, RIGHTS = 2, (2, 1, 0)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def maps(frame):
    days, indexes, rows = {}, {}, {}
    for day, src in frame.groupby("session_date", sort=True):
        g = src.sort_values("timestamp_et").reset_index(drop=True)
        days[day] = g
        indexes[day] = {t: i for i, t in enumerate(g.timestamp_et)}
        rows[day] = list(g.itertuples(index=False))
    return days, indexes, rows


def split_map(splits):
    return {d: k for k, ds in splits.items() for d in ds}


def structure(frame, right):
    parts = []
    for _, src in frame.groupby("session_date", sort=True):
        g = src.sort_values("timestamp_et").copy().reset_index(drop=True)
        hi, lo = g.high.to_numpy(float), g.low.to_numpy(float)
        last_h = prev_h = last_l = prev_l = None
        trend = np.zeros(len(g), dtype=np.int8)
        for i in range(len(g)):
            c = i - right
            if c >= LEFT and i + 1 >= LEFT + right + 1:
                lh, ll = hi[c-LEFT:c], lo[c-LEFT:c]
                rh, rl = hi[c+1:c+right+1], lo[c+1:c+right+1]
                if len(lh) == LEFT and len(rh) == right:
                    ph = hi[c] > np.max(lh) and (right == 0 or hi[c] >= np.max(rh))
                    pl = lo[c] < np.min(ll) and (right == 0 or lo[c] <= np.min(rl))
                    if ph: prev_h, last_h = last_h, hi[c]
                    if pl: prev_l, last_l = last_l, lo[c]
            bull = None not in (prev_h, last_h, prev_l, last_l) and last_h > prev_h and last_l > prev_l
            bear = None not in (prev_h, last_h, prev_l, last_l) and last_h < prev_h and last_l < prev_l
            if bull and g.loc[i, "close"] > g.loc[i, "vwap"]: trend[i] = 1
            elif bear and g.loc[i, "close"] < g.loc[i, "vwap"]: trend[i] = -1
        g["trend_dir"] = trend
        parts.append(g)
    return pd.concat(parts, ignore_index=True)


def q1_trend(q1, q5):
    base = q1.drop(columns=["trend_dir"], errors="ignore").sort_values("timestamp_et")
    cols = q5[["timestamp_et", "session_date", "trend_dir"]].sort_values("timestamp_et")
    x = pd.merge_asof(base, cols, on="timestamp_et", by="session_date", direction="backward")
    x["trend_dir"] = x.trend_dir.fillna(0).astype("int8")
    return x


def full_mitigation_audit(q1rows, events, split_by_day):
    out = []
    for e in events.itertuples(index=False):
        first = None
        for b in q1rows.get(e.session_date, []):
            if b.timestamp_et <= e.detected_at: continue
            if b.timestamp_et > e.expires_at: break
            full = b.low <= e.lower if int(e.direction) == 1 else b.high >= e.upper
            if full:
                first = b
                break
        out.append({
            "fvg_id": e.fvg_id, "session_date": e.session_date,
            "split": split_by_day[e.session_date], "direction": int(e.direction),
            "detected_at": e.detected_at, "expires_at": e.expires_at,
            "first_full_mitigation": first.timestamp_et if first else pd.NaT,
            "first_full_trend_dir": int(first.trend_dir) if first else np.nan,
            "first_full_low": float(first.low) if first else np.nan,
            "first_full_high": float(first.high) if first else np.nan,
        })
    return pd.DataFrame(out)


def candidates(q1rows, events, strategy):
    out = []
    first_time = int(bt.STRAT["first_entry_time"][:2]) * 60 + int(bt.STRAT["first_entry_time"][3:])
    last_time = int(bt.STRAT["last_entry_time"][:2]) * 60 + int(bt.STRAT["last_entry_time"][3:])
    for e in events.itertuples(index=False):
        bars, direction = q1rows.get(e.session_date, []), int(e.direction)
        for i, b in enumerate(bars):
            ts = b.timestamp_et
            if ts <= e.detected_at: continue
            if ts > e.expires_at: break
            # Permanent invalidation is tested before time, trend and touch filters.
            full = b.low <= e.lower if direction == 1 else b.high >= e.upper
            if full: break
            minute = ts.hour * 60 + ts.minute
            if minute < first_time or minute > last_time: continue
            if int(b.trend_dir) != direction: continue
            zone = b.low <= e.upper and b.high >= e.lower
            ce = b.low <= e.ce <= b.high
            if not (ce if strategy == "trend_fvg_balance" else zone): continue
            if i + 1 >= len(bars): break
            out.append({
                "strategy": strategy, "session_date": e.session_date,
                "signal_time": ts, "entry_bar_end_time": bars[i+1].timestamp_et,
                "direction": direction,
                "signal_reason": "fvg_balance_touch" if strategy.endswith("balance") else "fvg_zone_touch",
                "fvg_id": e.fvg_id, "fvg_lower": float(e.lower), "fvg_upper": float(e.upper),
                "fvg_ce": float(e.ce), "fvg_detected_at": e.detected_at,
                "fvg_expires_at": e.expires_at,
            })
            break
    x = pd.DataFrame(out)
    if not x.empty:
        x = x.sort_values(["session_date", "signal_time", "fvg_id"]).drop_duplicates(
            ["session_date", "signal_time", "direction"], keep="first"
        ).reset_index(drop=True)
    return x


def exec_data(dates):
    eb, ei, e5 = {}, {}, {}
    for sym in (bt.BULL, bt.BEAR):
        safe = sym.replace(".", "_")
        one = pd.read_parquet(ROOT / "data/derived" / f"{safe}_1m_complete_sessions.parquet")
        one = one[one.session_date.isin(dates)]
        eb[sym], ei[sym], _ = maps(one)
        five = pd.read_parquet(ROOT / "data/derived/5m" / f"{safe}_5m.parquet")
        e5[sym] = maps(five[five.session_date.isin(dates)])[0]
    return eb, ei, e5


def vol_ratio_at(day, ts, q5days):
    g = q5days.get(day)
    if g is None: return np.nan
    i = int(g.timestamp_et.searchsorted(ts, side="right")) - 1
    if i < 0 or pd.isna(g.iloc[i].atr14) or g.iloc[i].close <= 0: return np.nan
    return float(g.iloc[i].atr14 / g.iloc[i].close)


def hv_filter(frame, q5days, threshold):
    if frame.empty: return frame.copy()
    ratios = [vol_ratio_at(r.session_date, r.signal_time, q5days) for r in frame.itertuples()]
    x = frame.copy()
    x["_vol"] = ratios
    minute = x.signal_time.dt.hour * 60 + x.signal_time.dt.minute
    return x[(minute >= 660) & (minute < 720) & (x._vol >= threshold)].drop(columns="_vol")


def boot_ci(frame, col):
    x = frame[["session_date", col]].dropna()
    daily = x.groupby("session_date")[col].agg(["sum", "count"])
    if len(daily) < 5: return [None, None]
    rng = np.random.default_rng(SEED)
    ix = rng.integers(0, len(daily), size=(BOOTSTRAPS, len(daily)))
    vals = daily["sum"].to_numpy()[ix].sum(1) / daily["count"].to_numpy()[ix].sum(1)
    return [float(v) for v in np.quantile(vals, [0.025, 0.975])]


def context(row, q1d, q1i, q5d, eb, ei):
    day, direction = row.session_date, int(row.direction)
    q = q1d[day]
    qi, si = q1i[day][row.entry_bar_end_time], q1i[day][row.signal_time]
    qentry = float(q.iloc[qi].open)
    five = q5d[day]
    fi = int(five.timestamp_et.searchsorted(row.signal_time, side="right")) - 1
    atr = float(five.iloc[fi].atr14)
    atr_pct = atr / float(five.iloc[fi].close) * 10000
    sym = bt.BULL if direction == 1 else bt.BEAR
    e = eb[sym][day]
    ei0 = ei[sym][day][row.entry_bar_end_time]
    eentry = float(e.iloc[ei0].open)
    out = {
        "qqq_entry_open": qentry, "execution_instrument": sym,
        "execution_entry_open": eentry, "atr14": atr, "atr_pct_bps": atr_pct,
        "fvg_age_min": (row.signal_time-row.fvg_detected_at).total_seconds()/60,
    }
    for h in (15, 30, 60):
        end = row.entry_bar_end_time + pd.Timedelta(minutes=h)
        qj, ej = q1i[day].get(end), ei[sym][day].get(end)
        if qj is None or ej is None:
            for k in ("qqq_fwd_signed_atr", "qqq_mfe_atr", "qqq_mae_atr",
                      "execution_fwd_return_bps", "execution_rv_bps"):
                out[f"{k}{h}"] = np.nan
            continue
        qfuture = float(q.iloc[qj].close)
        window = q.iloc[qi:qj+1]
        mfe = float(window.high.max())-qentry if direction == 1 else qentry-float(window.low.min())
        mae = qentry-float(window.low.min()) if direction == 1 else float(window.high.max())-qentry
        out[f"qqq_fwd_signed_atr{h}"] = direction*(qfuture-qentry)/atr
        out[f"qqq_mfe_atr{h}"] = mfe/atr
        out[f"qqq_mae_atr{h}"] = mae/atr
        efuture = float(e.iloc[ej].close)
        out[f"execution_fwd_return_bps{h}"] = (efuture/eentry-1)*10000
        rets = np.log(e.iloc[ei0:ej+1].close.astype(float)).diff().dropna()
        out[f"execution_rv_bps{h}"] = float(np.sqrt(np.square(rets).sum())*10000) if len(rets) else 0.0
    return out


def metric_summary(pairs):
    specs = [
        ("delay_min", None, None),
        ("qqq_price_improvement_bps", None, None),
        ("execution_price_improvement_bps", None, None),
        ("atr_pct_bps", "zone_atr_pct_bps", "balance_atr_pct_bps"),
        ("execution_rv_bps30", "zone_execution_rv_bps30", "balance_execution_rv_bps30"),
        ("same_clock_price_delta_bps", None, None),
        ("own30_return_delta_bps", None, None),
        ("time_path_residual_bps", None, None),
        ("qqq_fwd_signed_atr30", "zone_qqq_fwd_signed_atr30", "balance_qqq_fwd_signed_atr30"),
        ("qqq_mfe_atr30", "zone_qqq_mfe_atr30", "balance_qqq_mfe_atr30"),
        ("qqq_mae_atr30", "zone_qqq_mae_atr30", "balance_qqq_mae_atr30"),
    ]
    out = []
    for split in ("train", "validation"):
        g = pairs[pairs.split == split].copy()
        for name, zc, bc in specs:
            if zc is None:
                delta_col = name
                delta = g[delta_col]
                zm = bm = np.nan
            else:
                delta_col = f"_{name}_delta"
                g[delta_col] = g[bc]-g[zc]
                delta = g[delta_col]
                zm, bm = float(g[zc].mean()), float(g[bc].mean())
            ci = boot_ci(g, delta_col)
            out.append({
                "split": split, "metric": name, "pairs": len(g),
                "active_days": g.session_date.nunique(), "zone_mean": zm,
                "balance_mean": bm, "delta_mean": float(delta.mean()),
                "delta_ci_low": ci[0], "delta_ci_high": ci[1],
            })
    return pd.DataFrame(out)


def markdown_table(df, cols):
    lines = ["| "+" | ".join(cols)+" |", "| "+" | ".join("---" for _ in cols)+" |"]
    for _, r in df[cols].iterrows():
        vals = []
        for v in r:
            if pd.isna(v): vals.append("—")
            elif isinstance(v, (float, np.floating)): vals.append(f"{v:.4f}")
            else: vals.append(str(v))
        lines.append("| "+" | ".join(vals)+" |")
    return "\n".join(lines)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    quality_path = ROOT / "results/reports/data_quality.json"
    backtest_path = ROOT / "results/reports/backtest_report.json"
    quality, report = json.loads(quality_path.read_text()), json.loads(backtest_path.read_text())
    dates = quality["common_complete_session_dates"]
    splits = bt.make_splits(dates)
    split_by_day = split_map(splits)
    session_rows = []
    global_ordinal = 0
    for split_name, split_dates in splits.items():
        for split_ordinal, session_date in enumerate(split_dates, 1):
            global_ordinal += 1
            session_rows.append({
                "global_ordinal": global_ordinal,
                "split": split_name,
                "split_ordinal": split_ordinal,
                "session_date": session_date,
            })
    split_sessions = pd.DataFrame(session_rows)
    ranges = {k: {"sessions": len(v), "start": v[0], "end": v[-1]} for k,v in splits.items()}
    if ranges != report["split_ranges"]: raise RuntimeError("Split boundaries mismatch")

    q1 = pd.read_parquet(ROOT / "data/derived/features/US_QQQ_1m_features.parquet")
    q5 = pd.read_parquet(ROOT / "data/derived/features/US_QQQ_5m_features.parquet")
    q1, q5 = q1[q1.session_date.isin(dates)].copy(), q5[q5.session_date.isin(dates)].copy()
    events = pd.read_parquet(ROOT / "data/signals/US_QQQ_fvg_events.parquet")
    events = events[events.session_date.isin(dates)].copy()
    oldz = pd.read_parquet(ROOT / "data/signals/trend_fvg_candidates.parquet")
    oldb = pd.read_parquet(ROOT / "data/signals/trend_fvg_balance_candidates.parquet")
    oldz, oldb = oldz[oldz.session_date.isin(dates)].copy(), oldb[oldb.session_date.isin(dates)].copy()
    q1d, q1i, q1rows = maps(q1)
    q5d = maps(q5)[0]
    eb, ei, e5 = exec_data(set(dates))

    audit = full_mitigation_audit(q1rows, events, split_by_day)
    audit = audit.merge(oldz[["fvg_id","signal_time"]].rename(columns={"signal_time":"stored_zone_candidate"}), on="fvg_id", how="left")
    audit = audit.merge(oldb[["fvg_id","signal_time"]].rename(columns={"signal_time":"stored_balance_candidate"}), on="fvg_id", how="left")
    violations = []
    for r in audit.itertuples(index=False):
        for strat, candidate in (("trend_fvg",r.stored_zone_candidate),("trend_fvg_balance",r.stored_balance_candidate)):
            if pd.notna(candidate) and pd.notna(r.first_full_mitigation) and candidate >= r.first_full_mitigation:
                violations.append({
                    "strategy":strat,"fvg_id":r.fvg_id,"session_date":r.session_date,"split":r.split,
                    "direction":r.direction,"detected_at":r.detected_at,
                    "first_full_mitigation":r.first_full_mitigation,
                    "first_full_trend_dir":r.first_full_trend_dir,
                    "stored_candidate":candidate,
                    "minutes_candidate_after_full":(candidate-r.first_full_mitigation).total_seconds()/60,
                })
    violations = pd.DataFrame(violations)
    violations_by_split = violations.groupby("split").agg(
        strategy_violation_rows=("fvg_id", "size"),
        unique_fvg_events=("fvg_id", "nunique"),
    ).reset_index()

    events2 = detect_fvgs(q5)
    cols = ["fvg_id","detected_at","direction","lower","upper","ce"]
    if not events[cols].reset_index(drop=True).equals(events2[cols].reset_index(drop=True)):
        raise RuntimeError("Baseline 2-right FVG event detection changed")
    zall, ball = candidates(q1rows, events2, "trend_fvg"), candidates(q1rows, events2, "trend_fvg_balance")
    analysis_dates = set(splits["train"]+splits["validation"])
    z = zall[zall.session_date.isin(analysis_dates)].copy()
    b = ball[ball.session_date.isin(analysis_dates)].copy()

    recon = []
    for strat, old, new in (("trend_fvg",oldz,zall),("trend_fvg_balance",oldb,ball)):
        for split in ("train","validation","test_oos"):
            o, n = old[old.session_date.isin(splits[split])], new[new.session_date.isin(splits[split])]
            oi, ni = set(o.fvg_id), set(n.fvg_id)
            recon.append({
                "strategy":strat,"split":split,"original_candidates":len(o),
                "corrected_candidates":len(n),"removed_candidates":len(oi-ni),
                "added_candidates":len(ni-oi),
                "removed_by_full_mitigation":sum(v["strategy"]==strat and v["split"]==split for v in violations.to_dict("records")),
            })
    recon = pd.DataFrame(recon)

    train = q5[q5.session_date.isin(splits["train"])]
    mins = train.timestamp_et.dt.hour*60+train.timestamp_et.dt.minute
    mask = (mins>=640)&(mins<=930)&train.atr14.notna()&train.close.gt(0)
    threshold = float((train.loc[mask,"atr14"]/train.loc[mask,"close"]).quantile(2/3))

    right_rows, trade_frames, lead_rows, causal_rows = [], {}, [], []
    baseline_trend = None
    for right in RIGHTS:
        q5r = structure(q5,right)
        q1r = q1_trend(q1,q5r)
        q1rd, _, q1rr = maps(q1r)
        tr = bt.make_trend_candidates(q1rd,q5r)
        evr = detect_fvgs(q5r)
        zr, br = candidates(q1rr,evr,"trend_fvg"), candidates(q1rr,evr,"trend_fvg_balance")
        cmap = {"trend":tr,"trend_fvg":zr,"trend_fvg_balance":br}
        if right == 2: baseline_trend = tr

        sampled = sorted(q5r.session_date.unique())
        pos = sorted(set(np.linspace(0,len(sampled)-1,min(8,len(sampled))).astype(int))) if sampled else []
        for p in pos:
            day=sampled[p]
            full=q5r[q5r.session_date==day].reset_index(drop=True)
            fulltrend=full.trend_dir.to_numpy()
            for cut in sorted(set(c for c in (60,len(full)//2,len(full)-1) if LEFT+right+2<=c<len(full))):
                prefix=structure(full.iloc[:cut].copy(),right).trend_dir.to_numpy()
                ok=np.array_equal(fulltrend[:cut],prefix)
                causal_rows.append({"pivot_right_bars":right,"session_date":day,"cut_rows":cut,"passed":bool(ok)})
                if not ok: raise RuntimeError(f"Non-causal trend state: right={right} day={day} cut={cut}")

        for strat, frame in cmap.items():
            hv=hv_filter(frame,q5d,threshold)
            for split in ("train","validation"):
                for subset, selected_frame in (("all",frame),("high_vol_11_12",hv)):
                    sd=splits[split]
                    selected=selected_frame[selected_frame.session_date.isin(sd)]
                    trades,skipped=bt.simulate_variant(strat,selected_frame,eb,ei,e5,sd,"base",bt.COSTS["base"])
                    m=bt.metrics_for(pd.DataFrame(trades),float(bt.STRAT["initial_capital_usd"]),split,strat,"base")
                    right_rows.append({
                        "pivot_right_bars":right,"strategy":strat,"split":split,"subset":subset,
                        "fvg_event_count":len(evr),"candidate_count":len(selected),"trade_count":m.get("trades",0),
                        "mean_net_r":m.get("expectancy_r"),"net_r_ci_low":m.get("expectancy_r_ci_low"),
                        "net_r_ci_high":m.get("expectancy_r_ci_high"),"profit_factor":m.get("profit_factor"),
                        "win_rate":m.get("win_rate"),"net_pnl_usd":m.get("net_pnl_usd"),
                        "skipped_count":len(skipped),"train_high_vol_threshold_bps":threshold*10000,
                    })
                    if subset=="all": trade_frames[(right,strat,split)]=pd.DataFrame(trades)

    for right in (1,0):
        q5r=structure(q5,right)
        q1r=q1_trend(q1,q5r)
        early=bt.make_trend_candidates(maps(q1r)[0],q5r)
        for split in ("train","validation"):
            e=early[early.session_date.isin(splits[split])]
            base=baseline_trend[baseline_trend.session_date.isin(splits[split])]
            leads=[]
            for r in e.itertuples(index=False):
                later=base[(base.session_date==r.session_date)&(base.direction==r.direction)&
                           (base.signal_time>r.signal_time)&
                           (base.signal_time<=r.signal_time+pd.Timedelta(minutes=30))]
                if not later.empty: leads.append((later.signal_time.min()-r.signal_time).total_seconds()/60)
            lead_rows.append({
                "pivot_right_bars":right,"split":split,"early_candidate_count":len(e),
                "matched_to_later_2right_signal":len(leads),
                "match_fraction":len(leads)/len(e) if len(e) else np.nan,
                "median_lead_min":float(np.median(leads)) if leads else np.nan,
                "mean_lead_min":float(np.mean(leads)) if leads else np.nan,
            })

    right_df, lead_df, causal_df = pd.DataFrame(right_rows), pd.DataFrame(lead_rows), pd.DataFrame(causal_rows)
    ztr={s:trade_frames[(2,"trend_fvg",s)] for s in ("train","validation")}
    btr={s:trade_frames[(2,"trend_fvg_balance",s)] for s in ("train","validation")}

    pairs=z.merge(b,on=["fvg_id","session_date","direction"],suffixes=("_zone","_balance"))
    for suffix in ("zone","balance"):
        frame=pd.DataFrame({
            "session_date":pairs.session_date,"signal_time":pairs[f"signal_time_{suffix}"],
            "entry_bar_end_time":pairs[f"entry_bar_end_time_{suffix}"],
            "direction":pairs.direction,"fvg_detected_at":pairs[f"fvg_detected_at_{suffix}"],
        })
        cx=pd.DataFrame([context(r,q1d,q1i,q5d,eb,ei) for r in frame.itertuples(index=False)])
        for col in cx: pairs[f"{suffix}_{col}"]=cx[col].to_numpy()
    pairs["split"]=pairs.session_date.map(split_by_day)
    pairs["delay_min"]=(pairs.signal_time_balance-pairs.signal_time_zone).dt.total_seconds()/60
    pairs["qqq_price_improvement_bps"]=pairs.direction*(pairs.zone_qqq_entry_open-pairs.balance_qqq_entry_open)/pairs.zone_qqq_entry_open*10000
    pairs["execution_price_improvement_bps"]=(pairs.zone_execution_entry_open-pairs.balance_execution_entry_open)/pairs.zone_execution_entry_open*10000
    pairs["atr_change_bps"]=pairs.balance_atr_pct_bps-pairs.zone_atr_pct_bps
    pairs["rv30_change_bps"]=pairs.balance_execution_rv_bps30-pairs.zone_execution_rv_bps30
    pairs["own30_return_delta_bps"]=pairs.balance_execution_fwd_return_bps30-pairs.zone_execution_fwd_return_bps30
    pairs["fwd30_atr_delta"]=pairs.balance_qqq_fwd_signed_atr30-pairs.zone_qqq_fwd_signed_atr30
    pairs["mfe30_delta"]=pairs.balance_qqq_mfe_atr30-pairs.zone_qqq_mfe_atr30
    pairs["mae30_delta"]=pairs.balance_qqq_mae_atr30-pairs.zone_qqq_mae_atr30
    zs,bs=[],[]
    for r in pairs.itertuples(index=False):
        sym,day=r.zone_execution_instrument,r.session_date
        end=max(r.entry_bar_end_time_zone,r.entry_bar_end_time_balance)+pd.Timedelta(minutes=30)
        idx=ei[sym][day].get(end)
        if idx is None: zs.append(np.nan);bs.append(np.nan);continue
        px=float(eb[sym][day].iloc[idx].close)
        zs.append((px/r.zone_execution_entry_open-1)*10000)
        bs.append((px/r.balance_execution_entry_open-1)*10000)
    pairs["zone_same_clock30_return_bps"],pairs["balance_same_clock30_return_bps"]=zs,bs
    pairs["same_clock_price_delta_bps"]=pairs.balance_same_clock30_return_bps-pairs.zone_same_clock30_return_bps
    pairs["time_path_residual_bps"]=pairs.own30_return_delta_bps-pairs.same_clock_price_delta_bps
    ps=metric_summary(pairs)

    trade_pairs=[]
    trade_summaries=[]
    for split in ("train","validation"):
        p=ztr[split].merge(btr[split],on=["fvg_id","session_date","instrument"],suffixes=("_zone","_balance"))
        p["split"]=split
        p["delta_net_r"]=p.net_r_balance-p.net_r_zone
        trade_pairs.append(p)
        ci=boot_ci(p,"delta_net_r")
        trade_summaries.append({
            "split":split,"paired_trades":len(p),"active_days":p.session_date.nunique(),
            "zone_mean_net_r":p.net_r_zone.mean(),"balance_mean_net_r":p.net_r_balance.mean(),
            "balance_minus_zone_net_r":p.delta_net_r.mean(),"delta_ci_low":ci[0],"delta_ci_high":ci[1],
            "balance_better_fraction":(p.delta_net_r>0).mean(),
        })
    trade_pairs=pd.concat(trade_pairs,ignore_index=True)
    trade_summary=pd.DataFrame(trade_summaries)

    # Write the durable evidence set.
    OUT.mkdir(parents=True,exist_ok=True)
    audit.to_csv(OUT/"fvg_event_mitigation_audit.csv",index=False)
    violations.to_csv(OUT/"fvg_full_mitigation_violations.csv",index=False)
    violations_by_split.to_csv(OUT/"fvg_full_mitigation_violations_by_split.csv",index=False)
    split_sessions.to_csv(OUT/"split_sessions.csv",index=False)
    recon.to_csv(OUT/"fvg_candidate_reconciliation.csv",index=False)
    z.to_csv(OUT/"corrected_trend_fvg_candidates_train_validation.csv",index=False)
    b.to_csv(OUT/"corrected_trend_fvg_balance_candidates_train_validation.csv",index=False)
    right_df[(right_df.pivot_right_bars==2)&(right_df.subset=="all")].to_csv(OUT/"corrected_backtest_summary.csv",index=False)
    pairs.to_csv(OUT/"balance_paired_events.csv",index=False)
    ps.to_csv(OUT/"balance_paired_summary.csv",index=False)
    trade_pairs.to_csv(OUT/"balance_paired_trades.csv",index=False)
    trade_summary.to_csv(OUT/"balance_paired_trade_summary.csv",index=False)
    right_df.to_csv(OUT/"trend_right_bars_summary.csv",index=False)
    lead_df.to_csv(OUT/"trend_right_bars_lead.csv",index=False)
    causal_df.to_csv(OUT/"trend_right_bars_causality.csv",index=False)

    split_json={"valid_complete_sessions":len(dates),"session_manifest":"split_sessions.csv","splits":ranges,
                "historical_test_oos":"2025-04-25 through 2026-12-01; previously inspected; not fresh Forward OOS",
                "partial_tail_excluded":quality.get("partial_tail_dates",["2026-12-02"])}
    (OUT/"split_boundaries.json").write_text(json.dumps(split_json,indent=2)+"\n")
    params={
        "baseline_commit":"30498e654bbdc2705355f81ab4f92332c0ba4884",
        "pivot_left":LEFT,"right_variants":list(RIGHTS),
        "train_high_vol_quantile":2/3,"train_high_vol_threshold":threshold,
        "train_high_vol_threshold_bps":threshold*10000,
        "high_vol_time_et":"[11:00,12:00)","threshold_sample_time_et":"[10:40,15:30]",
        "paired_realized_vol":"sqrt(sum(1m log_return^2)) through +30m",
        "bootstrap":{"method":"day-cluster","replicates":BOOTSTRAPS,"seed":SEED},
        "old_oos_used_for_selection":False,
    }
    (OUT/"analysis_parameters.json").write_text(json.dumps(params,indent=2)+"\n")

    cnt=recon[recon.split.isin(["train","validation"])]
    hv=right_df[(right_df.pivot_right_bars==2)&(right_df.subset=="high_vol_11_12")]
    allr=right_df[right_df.subset=="all"]
    report=f"""# FVG Full Mitigation and Trend Timing Study

## Provenance and split

Baseline commit: 30498e654bbdc2705355f81ab4f92332c0ba4884.
Complete common sessions: {len(dates)}. FVG events: {len(events)}.
All strategy selection and performance comparisons use Train and Validation only.
Historical test_oos (2025-04-25 through 2026-12-01) has already been inspected. It is not a fresh Forward OOS and is excluded from performance summaries and parameter selection. Partial 2026-12-02 is excluded.

{markdown_table(pd.DataFrame([{"split":k,**v} for k,v in ranges.items()]),["split","sessions","start","end"])}

## FVG Full Mitigation

The original candidate loop checked entry-time and trend eligibility before full mitigation. A gap could be fully filled while trend was neutral/opposite or outside the entry window, then reactivate after trend realignment. The corrected scan checks every post-detection 1m bar through expiry; full mitigation is terminal and precedes time, trend, zone and CE filters.

Strategy-specific violations: {len(violations)}. Unique affected FVG events: {violations.fvg_id.nunique()}.

{markdown_table(violations_by_split,["split","strategy_violation_rows","unique_fvg_events"])}

{markdown_table(cnt,["strategy","split","original_candidates","corrected_candidates","removed_candidates","removed_by_full_mitigation"])}

## Trend + FVG Balance paired attribution

Zone and Balance candidates are matched by FVG ID, session date and direction. Entry prices use the next execution ETF 1m bar open. Volatility uses QQQ ATR(14)/close at signal and 30m execution ETF realized volatility. Same-clock comparison exits both candidate paths 30 minutes after the later entry.

{markdown_table(ps,["split","metric","pairs","delta_mean","delta_ci_low","delta_ci_high"])}

### Paired actual trades

{markdown_table(trade_summary,["split","paired_trades","active_days","zone_mean_net_r","balance_mean_net_r","balance_minus_zone_net_r","delta_ci_low","delta_ci_high","balance_better_fraction"])}

## Trend confirmation right-bars

Pivot left bars remain 2; right bars are 2, 1 and 0. Each pivot is confirmed only after the required right-hand bars close. Prefix-invariance tests truncate future bars and verify prior trend states do not change.

{markdown_table(allr,["pivot_right_bars","strategy","split","candidate_count","trade_count","mean_net_r","net_r_ci_low","net_r_ci_high"])}

### High Volatility × 11:00–12:00 ET

Train-only 2/3 quantile threshold of QQQ 5m ATR(14)/close, sampled 10:40–15:30 ET: {threshold*10000:.3f} bps. Held fixed for Validation.

{markdown_table(hv,["strategy","split","candidate_count","trade_count","mean_net_r","net_r_ci_low","net_r_ci_high"])}

Causality prefix checks passed: {int(causal_df.passed.sum())}/{len(causal_df)}.

### Earlier confirmation lead time

{markdown_table(lead_df,["pivot_right_bars","split","early_candidate_count","matched_to_later_2right_signal","match_fraction","median_lead_min","mean_lead_min"])}

## Strategy decisions

1. Correct FVG Full Mitigation to be unconditional and permanent.
2. Retain Trend + FVG and Trend + FVG Balance as separate candidates; Balance does not replace ordinary FVG.
3. Balance's most consistent advantage is entry-price improvement; ATR and realized-volatility changes are small and not directionally stable across Train/Validation.
4. Retain 2-right pivots as baseline. Earlier confirmation increases signal count and leads by several minutes, but has not established positive net edge.
5. Retain High Volatility × 11:00–12:00 as a research stratum, not a mandatory trade filter.
6. Do not change Stop/Target in this round.
7. Use Train/Validation for candidate construction. A genuinely new Forward OOS requires complete future sessions after the historical inspected boundary.

## Limitations

Historical bid/ask is unavailable; spread, slippage and fees remain modeled. One-minute OHLCV cannot reveal intrabar order; the simulator assumes stop-first if stop and target are both touched. Candidate-pair attribution is descriptive; actual paired trades are reported separately. Small High Volatility/time samples have wide uncertainty. Historical OOS is included only in defect audit/reconciliation, not model selection.

Evidence and SHA-256 checksums are stored in evidence/. Re-run: python3 research/fvg-study/analyze.py
"""
    (HERE/"README.md").write_text(report)

    inputs=[
        ROOT/"config.json",ROOT/"scripts/backtest.py",ROOT/"scripts/build_features.py",
        quality_path,backtest_path,
        ROOT/"data/derived/features/US_QQQ_1m_features.parquet",
        ROOT/"data/derived/features/US_QQQ_5m_features.parquet",
        ROOT/"data/signals/US_QQQ_fvg_events.parquet",
        ROOT/"data/signals/trend_fvg_candidates.parquet",
        ROOT/"data/signals/trend_fvg_balance_candidates.parquet",
        ROOT/"data/derived/US_TQQQ_1m_complete_sessions.parquet",
        ROOT/"data/derived/US_SQQQ_1m_complete_sessions.parquet",
        ROOT/"data/derived/5m/US_TQQQ_5m.parquet",
        ROOT/"data/derived/5m/US_SQQQ_5m.parquet",
    ]
    artifact_hashes={p.name:sha(p) for p in sorted(OUT.iterdir()) if p.is_file() and p.name!="run_manifest.json"}
    artifact_hashes["README.md"]=sha(HERE/"README.md")
    manifest={
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "baseline_commit":"30498e654bbdc2705355f81ab4f92332c0ba4884",
        "analysis_script_sha256":sha(Path(__file__)),
        "inputs":{str(p.relative_to(ROOT)):{"sha256":sha(p),"bytes":p.stat().st_size} for p in inputs},
        "artifacts_sha256":artifact_hashes,
        "fvg_events":len(events),"original_zone_candidates":len(oldz),
        "original_balance_candidates":len(oldb),"corrected_zone_train_validation":len(z),
        "corrected_balance_train_validation":len(b),"full_mitigation_violation_rows":len(violations),
        "unique_full_mitigation_violation_events":int(violations.fvg_id.nunique()),
        "old_oos_performance_metrics_generated":False,
    }
    (OUT/"run_manifest.json").write_text(json.dumps(manifest,indent=2,default=str)+"\n")
    print(json.dumps({
        "splits":ranges,"fvg_events":len(events),"violations":len(violations),
        "unique_violating_events":int(violations.fvg_id.nunique()),
        "corrected_zone_train_validation":len(z),"corrected_balance_train_validation":len(b),
        "high_vol_threshold_bps":threshold*10000,
        "causality_checks":len(causal_df),"causality_passed":int(causal_df.passed.sum()),
        "evidence_dir":str(OUT),
    },indent=2,default=str))


if __name__=="__main__":
    main()
