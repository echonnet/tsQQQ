#!/usr/bin/env python3
"""Download 1-minute RTH OHLCV from Futu OpenD into resumable yearly Parquet partitions."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import time
from datetime import date
from pathlib import Path

import pandas as pd
import futu
from futu import AuType, KLType, OpenQuoteContext, RET_OK, SysConfig

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config.json").read_text())
DATA = CONFIG["data"]
SYMBOLS = list(DATA["symbols"].values())
RSA_PATH = os.environ.get("FUTU_RSA_PATH", "/etc/opend/keys/opend_rsa_private.pem")
HOST = os.environ.get("FUTU_OPEND_HOST", "opend")
PORT = int(os.environ.get("FUTU_OPEND_PORT", "11111"))
COLUMNS = ["code", "name", "time_key", "open", "high", "low", "close", "volume", "turnover"]


def connect() -> OpenQuoteContext:
    ctx = OpenQuoteContext(host=HOST, port=PORT, is_encrypt=True, is_async_connect=True)
    deadline = time.time() + 30
    last_state = None
    while time.time() < deadline:
        last_state = ctx.get_global_state()
        if last_state[0] == RET_OK:
            return ctx
        time.sleep(1)
    ctx.close()
    raise RuntimeError(f"OpenD connection did not become ready: {last_state}")


def quota_snapshot() -> dict:
    ctx = connect()
    try:
        ret, data = ctx.get_history_kl_quota(get_detail=True)
        if ret != RET_OK:
            return {"error": str(data)}
        used, remain, details = data
        return {
            "used": int(used),
            "remain": int(remain),
            "total": int(used + remain),
            "requested_symbols_seen": [
                row.get("code") for row in details if row.get("code") in SYMBOLS
            ],
        }
    finally:
        ctx.close()


def year_ranges(start_text: str, end_text: str):
    start = date.fromisoformat(start_text)
    end = date.fromisoformat(end_text)
    for year in range(start.year, end.year + 1):
        left = max(start, date(year, 1, 1))
        right = min(end, date(year, 12, 31))
        yield str(year), left.isoformat(), right.isoformat()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_symbol(symbol: str) -> dict:
    out_dir = ROOT / "data" / "raw" / "1m_none" / symbol
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest = {
        "symbol": symbol,
        "interval": "1m",
        "session": "RTH",
        "adjustment": DATA["futu_adjustment"],
        "extended_hours": DATA["extended_hours"],
        "start_date": DATA["start_date"],
        "end_date": DATA["end_date"],
        "sdk_version": getattr(futu, "__version__", "unknown"),
        "partitions": [],
    }
    if manifest_path.exists():
        try:
            old = json.loads(manifest_path.read_text())
            manifest["partitions"] = old.get("partitions", [])
        except Exception:
            pass

    ctx = connect()
    try:
        for year, start, end in year_ranges(DATA["start_date"], DATA["end_date"]):
            target = out_dir / f"{year}.parquet"
            if target.exists():
                try:
                    existing = pd.read_parquet(target, columns=["time_key"])
                    if not existing.empty:
                        record = {
                            "year": year,
                            "rows": int(len(existing)),
                            "first": str(existing["time_key"].min()),
                            "last": str(existing["time_key"].max()),
                            "sha256": sha256(target),
                            "status": "reused_existing",
                        }
                        manifest["partitions"] = [
                            x for x in manifest["partitions"] if x.get("year") != year
                        ] + [record]
                        print(json.dumps({"symbol": symbol, **record}), flush=True)
                        continue
                except Exception:
                    pass

            last_error = None
            for attempt in range(1, 4):
                try:
                    ret, frame, page_key = ctx.request_history_kline(
                        symbol,
                        start=f"{start} 09:30:00",
                        end=f"{end} 16:00:00",
                        ktype=KLType.K_1M,
                        autype=AuType.NONE,
                        max_count=None,
                        extended_time=False,
                    )
                    if ret != RET_OK:
                        raise RuntimeError(f"RET={ret}: {frame}")
                    if page_key is not None:
                        raise RuntimeError(
                            "max_count=None unexpectedly returned a page key; refusing silent truncation"
                        )
                    if frame is None or frame.empty:
                        raise RuntimeError(f"No 1m rows returned for {start} to {end}")
                    missing_cols = [col for col in COLUMNS if col not in frame.columns]
                    if missing_cols:
                        raise RuntimeError(f"Missing expected columns: {missing_cols}")
                    frame = frame[COLUMNS].copy()
                    frame["time_key"] = frame["time_key"].astype(str)
                    frame = (
                        frame.drop_duplicates(subset=["time_key"])
                        .sort_values("time_key")
                        .reset_index(drop=True)
                    )
                    tmp = target.with_suffix(".parquet.tmp")
                    frame.to_parquet(tmp, index=False, compression="zstd")
                    tmp.replace(target)
                    record = {
                        "year": year,
                        "rows": int(len(frame)),
                        "first": str(frame["time_key"].min()),
                        "last": str(frame["time_key"].max()),
                        "sha256": sha256(target),
                        "status": "downloaded",
                    }
                    manifest["partitions"] = [
                        x for x in manifest["partitions"] if x.get("year") != year
                    ] + [record]
                    manifest["partitions"].sort(key=lambda x: x["year"])
                    manifest_path.write_text(json.dumps(manifest, indent=2))
                    print(json.dumps({"symbol": symbol, **record}), flush=True)
                    last_error = None
                    break
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    print(
                        json.dumps(
                            {"symbol": symbol, "year": year, "attempt": attempt, "error": last_error}
                        ),
                        flush=True,
                    )
                    time.sleep(5 * attempt)
            if last_error:
                raise RuntimeError(f"{symbol} {year} failed after retries: {last_error}")

        manifest["partitions"].sort(key=lambda x: x["year"])
        manifest["total_rows"] = sum(x["rows"] for x in manifest["partitions"])
        manifest_path.write_text(json.dumps(manifest, indent=2))
        return {
            "symbol": symbol,
            "rows": manifest["total_rows"],
            "partitions": len(manifest["partitions"]),
            "first": min((x["first"] for x in manifest["partitions"]), default=None),
            "last": max((x["last"] for x in manifest["partitions"]), default=None),
        }
    finally:
        ctx.close()


def main():
    if not Path(RSA_PATH).exists():
        raise SystemExit(f"RSA private key not found at {RSA_PATH}")
    SysConfig.set_init_rsa_file(RSA_PATH)
    (ROOT / "results" / "reports").mkdir(parents=True, exist_ok=True)
    before = quota_snapshot()
    print(json.dumps({"event": "download_start", "quota_before": before}), flush=True)

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fetch_symbol, symbol): symbol for symbol in SYMBOLS}
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            results.append(result)
            print(json.dumps({"event": "symbol_complete", **result}), flush=True)

    after = quota_snapshot()
    report = {
        "source": "Futu OpenD",
        "sdk_version": getattr(futu, "__version__", "unknown"),
        "interval": "1m",
        "session": "RTH",
        "adjustment": DATA["futu_adjustment"],
        "extended_hours": DATA["extended_hours"],
        "start_date": DATA["start_date"],
        "end_date": DATA["end_date"],
        "quota_before": before,
        "quota_after": after,
        "symbols": sorted(results, key=lambda x: x["symbol"]),
        "completed_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
    }
    report_path = ROOT / "results" / "reports" / "download_report.json"
    report_path.write_text(json.dumps(report, indent=2))
    print(json.dumps({"event": "download_complete", "report": str(report_path), "quota_after": after}), flush=True)


if __name__ == "__main__":
    main()
