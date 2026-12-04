#!/usr/bin/env python3
"""Append-only daily 1m capture for the locked tsQQQ Forward OOS holdout."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_features import early_closes, market_holidays

CONFIG = json.loads((ROOT / "config.json").read_text())
PROTOCOL_PATH = ROOT / "research" / "fvg-study" / "forward_oos_protocol.json"
PROTOCOL = json.loads(PROTOCOL_PATH.read_text())
DATA = CONFIG["data"]
SYMBOLS = [
    DATA["symbols"]["signal"],
    DATA["symbols"]["bullish_execution"],
    DATA["symbols"]["bearish_execution"],
]
COLUMNS = ["code", "name", "time_key", "open", "high", "low", "close", "volume", "turnover"]
FORWARD_ROOT = ROOT / "data" / "forward"
RAW_ROOT = FORWARD_ROOT / "raw" / "1m_none"
MANIFEST_PATH = FORWARD_ROOT / "manifest.json"
RSA_PATH = os.environ.get("FUTU_RSA_PATH", "/etc/opend/keys/opend_rsa_private.pem")
HOST = os.environ.get("FUTU_OPEND_HOST", "opend")
PORT = int(os.environ.get("FUTU_OPEND_PORT", "11111"))
FORWARD_START = date.fromisoformat(PROTOCOL["forward_oos"]["start_date"])


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def expected_session_times(session_date: str | date) -> pd.DatetimeIndex:
    day = date.fromisoformat(session_date) if isinstance(session_date, str) else session_date
    if day.weekday() >= 5:
        return pd.DatetimeIndex([])
    holidays = market_holidays(day.year)
    if day in holidays:
        return pd.DatetimeIndex([])
    early = early_closes(day.year, holidays)
    close_time = "13:00:00" if day in early else "16:00:00"
    return pd.date_range(f"{day.isoformat()} 09:31:00", f"{day.isoformat()} {close_time}", freq="min")


def validate_date_range(start_text: str, end_text: str, today: date | None = None) -> tuple[date, date]:
    start = date.fromisoformat(start_text)
    end = date.fromisoformat(end_text)
    if start < FORWARD_START:
        raise ValueError(f"Forward OOS data must start on or after {FORWARD_START.isoformat()}.")
    if end < start:
        raise ValueError("End date must not precede start date.")
    if end > (today or date.today()):
        raise ValueError("Forward OOS capture cannot request future dates.")
    return start, end


def validate_session_frame(frame: pd.DataFrame | None, session_date: str | date) -> dict:
    expected = expected_session_times(session_date)
    if expected.empty:
        return {"status": "market_closed", "rows": 0, "expected_rows": 0}
    if frame is None or frame.empty:
        return {
            "status": "no_data",
            "rows": 0,
            "expected_rows": int(len(expected)),
            "missing_slots": int(len(expected)),
            "unexpected_slots": 0,
        }

    actual_frame = frame.copy()
    actual_frame["time_key"] = pd.to_datetime(actual_frame["time_key"]).dt.strftime("%Y-%m-%d %H:%M:%S")
    before_dedup = len(actual_frame)
    actual_frame = actual_frame.drop_duplicates(subset=["time_key"]).sort_values("time_key")
    actual = set(actual_frame["time_key"].astype(str))
    expected_text = set(expected.strftime("%Y-%m-%d %H:%M:%S"))
    missing = expected_text - actual
    unexpected = actual - expected_text
    complete = not missing and not unexpected and len(actual_frame) == len(expected)
    return {
        "status": "complete" if complete else "incomplete",
        "rows": int(len(actual_frame)),
        "expected_rows": int(len(expected)),
        "missing_slots": int(len(missing)),
        "unexpected_slots": int(len(unexpected)),
        "duplicates_removed": int(before_dedup - len(actual_frame)),
        "first": str(actual_frame["time_key"].min()),
        "last": str(actual_frame["time_key"].max()),
    }


def normalize_frame(frame: pd.DataFrame) -> pd.DataFrame:
    missing = [column for column in COLUMNS if column not in frame.columns]
    if missing:
        raise RuntimeError(f"Missing expected Futu columns: {missing}")
    result = frame[COLUMNS].copy()
    result["time_key"] = result["time_key"].astype(str)
    duplicate_rows = result[result.duplicated(subset=["time_key"], keep=False)]
    if not duplicate_rows.empty:
        value_columns = [column for column in COLUMNS if column != "time_key"]
        conflicting = (
            duplicate_rows.groupby("time_key")[value_columns]
            .nunique(dropna=False)
            .gt(1)
            .any(axis=1)
        )
        if conflicting.any():
            raise RuntimeError("Conflicting duplicate Futu bars found for one or more timestamps.")
    result = (
        result.drop_duplicates(subset=["time_key"])
        .sort_values("time_key")
        .reset_index(drop=True)
    )
    return result


def target_path(symbol: str, session_date: str) -> Path:
    return RAW_ROOT / symbol / f"{session_date}.parquet"


def staging_path(target: Path) -> Path:
    return target.with_name(f".{target.name}.pending")


def sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def stage_partition(frame: pd.DataFrame, target: Path, audit: dict) -> dict:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Refusing to overwrite Forward OOS partition: {target}")
    staged = staging_path(target)
    # Only the capture lock holder can stage. The caller has checked for a
    # pending manifest record before discarding any unpublished scratch file.
    staged.unlink(missing_ok=True)
    with staged.open("xb") as handle:
        frame.to_parquet(handle, index=False, compression="zstd")
        handle.flush()
        os.fsync(handle.fileno())
    sync_directory(target.parent)
    return {
        **audit,
        "status": "pending",
        "path": str(target.relative_to(ROOT)),
        "sha256": sha256_file(staged),
    }


def finish_pending_partition(target: Path, record: dict) -> dict:
    staged = staging_path(target)
    if record.get("path") != str(target.relative_to(ROOT)):
        raise RuntimeError(f"Pending Forward OOS partition path mismatch: {target}")
    candidate = target if target.exists() else staged
    if not candidate.is_file() or sha256_file(candidate) != record.get("sha256"):
        raise RuntimeError(f"Pending Forward OOS partition missing or hash mismatch: {candidate}")
    if candidate == staged:
        # A hard link publishes atomically and never replaces an existing file.
        target.hardlink_to(staged)
    staged.unlink(missing_ok=True)
    sync_directory(target.parent)
    return {**record, "status": "complete"}


def load_manifest(protocol_sha: str) -> dict:
    if not MANIFEST_PATH.exists():
        return {
            "schema_version": 1,
            "protocol_path": str(PROTOCOL_PATH.relative_to(ROOT)),
            "protocol_sha256": protocol_sha,
            "source": "Futu OpenD",
            "interval": "1m",
            "session": "RTH",
            "adjustment": "NONE",
            "symbols": SYMBOLS,
            "sessions": {},
        }
    manifest = json.loads(MANIFEST_PATH.read_text())
    if manifest.get("protocol_sha256") != protocol_sha:
        raise RuntimeError("Forward OOS protocol hash changed; refusing to mix capture protocols.")
    if manifest.get("symbols") != SYMBOLS:
        raise RuntimeError("Forward OOS symbol set changed; refusing to mix capture universes.")
    return manifest


def write_manifest(manifest: dict) -> None:
    FORWARD_ROOT.mkdir(parents=True, exist_ok=True)
    manifest["updated_at_utc"] = pd.Timestamp.now(tz="UTC").isoformat()
    temporary = MANIFEST_PATH.with_name(f".{MANIFEST_PATH.name}.{os.getpid()}.tmp")
    with temporary.open("w") as handle:
        handle.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(MANIFEST_PATH)
    sync_directory(FORWARD_ROOT)


def verify_existing_partition(symbol: str, session_date: str, record: dict) -> None:
    target = target_path(symbol, session_date)
    if not target.is_file():
        raise RuntimeError(f"Manifested Forward OOS partition is missing: {target}")
    if record.get("status") != "complete":
        raise RuntimeError(f"Unmanifested or incomplete partition exists; refusing reuse: {target}")
    if record.get("path") != str(target.relative_to(ROOT)):
        raise RuntimeError(f"Manifest path mismatch for {target}")
    if record.get("sha256") != sha256_file(target):
        raise RuntimeError(f"Forward OOS partition hash mismatch: {target}")


def connect():
    from futu import OpenQuoteContext, RET_OK, SysConfig

    if not Path(RSA_PATH).is_file():
        raise FileNotFoundError(f"Futu RSA private key not found: {RSA_PATH}")
    SysConfig.set_init_rsa_file(RSA_PATH)
    context = OpenQuoteContext(host=HOST, port=PORT, is_encrypt=True, is_async_connect=True)
    deadline = time.time() + 30
    last_state = None
    while time.time() < deadline:
        last_state = context.get_global_state()
        if last_state[0] == RET_OK:
            return context
        time.sleep(1)
    context.close()
    raise RuntimeError(f"OpenD connection did not become ready: {last_state}")


def quota_snapshot(context) -> dict:
    from futu import RET_OK

    ret, data = context.get_history_kl_quota(get_detail=True)
    if ret != RET_OK:
        return {"error": str(data)}
    used, remain, details = data
    return {
        "used": int(used),
        "remain": int(remain),
        "total": int(used + remain),
        "requested_symbols_seen": [row.get("code") for row in details if row.get("code") in SYMBOLS],
    }


def fetch_symbol_day(context, symbol: str, session_date: str) -> tuple[dict, pd.DataFrame | None]:
    from futu import AuType, KLType, RET_OK

    start_time = f"{session_date} 09:30:00"
    end_time = f"{session_date} 16:00:00"
    ret, frame, page_key = context.request_history_kline(
        symbol,
        start=start_time,
        end=end_time,
        ktype=KLType.K_1M,
        autype=AuType.NONE,
        max_count=None,
        extended_time=False,
    )
    if ret != RET_OK:
        return {"status": "error", "error": str(frame)}, None
    if page_key is not None:
        return {"status": "error", "error": "Unexpected pagination key with max_count=None."}, None
    if frame is None or frame.empty:
        return {"status": "no_data", "rows": 0}, None
    audit = validate_session_frame(frame, session_date)
    if audit["status"] != "complete":
        return audit, None
    return audit, normalize_frame(frame)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Append-only capture of complete daily RTH 1m bars for the locked Forward OOS holdout."
    )
    parser.add_argument("--start-date", help="First Forward OOS session date, YYYY-MM-DD.")
    parser.add_argument("--end-date", help="Last Forward OOS session date, YYYY-MM-DD.")
    parser.add_argument("--quota-only", action="store_true", help="Read Futu historical-kline quota without downloading data.")
    return parser.parse_args(argv)


def capture(context, start: date, end: date) -> int:
    quota_before = quota_snapshot(context)
    protocol_sha = sha256_file(PROTOCOL_PATH)
    manifest = load_manifest(protocol_sha)
    session_results = []

    current = start
    while current <= end:
        session_date = current.isoformat()
        expected = expected_session_times(current)
        if expected.empty:
            manifest["sessions"][session_date] = {
                "status": "market_closed",
                "expected_rows": 0,
                "symbols": {},
            }
            write_manifest(manifest)
            session_results.append({"session_date": session_date, "status": "market_closed"})
            current += timedelta(days=1)
            continue

        existing_session = manifest["sessions"].get(session_date, {})
        symbol_records = dict(existing_session.get("symbols", {}))
        if existing_session.get("status") == "complete":
            for symbol in SYMBOLS:
                verify_existing_partition(symbol, session_date, symbol_records.get(symbol, {}))
            session_results.append({"session_date": session_date, "status": "already_complete"})
            current += timedelta(days=1)
            continue

        session = {"status": "incomplete", "expected_rows": int(len(expected)), "symbols": symbol_records}
        manifest["sessions"][session_date] = session
        for symbol in SYMBOLS:
            target = target_path(symbol, session_date)
            previous = symbol_records.get(symbol)
            if previous and previous.get("status") == "pending":
                symbol_records[symbol] = finish_pending_partition(target, previous)
                continue
            if target.exists():
                if previous is None:
                    raise RuntimeError(f"Existing Forward OOS file has no manifest record: {target}")
                verify_existing_partition(symbol, session_date, previous)
                continue
            if previous and previous.get("status") == "complete":
                raise RuntimeError(f"Manifest says complete but partition is missing: {target}")
            try:
                audit, frame = fetch_symbol_day(context, symbol, session_date)
            except Exception as exc:
                symbol_records[symbol] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
                continue
            if frame is None:
                symbol_records[symbol] = audit
                continue
            pending = stage_partition(frame, target, audit)
            symbol_records[symbol] = pending
            write_manifest(manifest)
            symbol_records[symbol] = finish_pending_partition(target, pending)

        status = "complete" if all(
            symbol_records.get(symbol, {}).get("status") == "complete" for symbol in SYMBOLS
        ) else "incomplete"
        session["status"] = status
        write_manifest(manifest)
        session_results.append({"session_date": session_date, "status": status})
        current += timedelta(days=1)

    quota_after = quota_snapshot(context)
    manifest["last_run"] = {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "quota_before": quota_before,
        "quota_after": quota_after,
        "sessions": session_results,
    }
    write_manifest(manifest)
    print(json.dumps({
        "event": "forward_oos_capture",
        "protocol_sha256": protocol_sha,
        "quota_before": quota_before,
        "quota_after": quota_after,
        "sessions": session_results,
        "manifest": str(MANIFEST_PATH.relative_to(ROOT)),
    }, indent=2))
    return 0 if all(item["status"] in {"complete", "already_complete", "market_closed"} for item in session_results) else 2


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.quota_only:
        if args.start_date or args.end_date:
            raise ValueError("--quota-only cannot be combined with date arguments.")
        with closing(connect()) as context:
            print(json.dumps({"event": "quota_snapshot", "quota": quota_snapshot(context)}, indent=2))
        return 0
    if not args.start_date or not args.end_date:
        raise ValueError("Both --start-date and --end-date are required.")
    start, end = validate_date_range(args.start_date, args.end_date)

    FORWARD_ROOT.mkdir(parents=True, exist_ok=True)
    with (FORWARD_ROOT / ".capture.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("A Forward OOS capture is already running.") from exc
        with closing(connect()) as context:
            return capture(context, start, end)


if __name__ == "__main__":
    raise SystemExit(main())
