from __future__ import annotations

import fcntl
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

from scripts import download_forward_oos as forward


class ForwardOOSCaptureTests(unittest.TestCase):
    def test_regular_session_has_390_bar_end_labels(self):
        times = forward.expected_session_times("2026-12-03")
        self.assertEqual(len(times), 390)
        self.assertEqual(times[0].strftime("%H:%M:%S"), "09:31:00")
        self.assertEqual(times[-1].strftime("%H:%M:%S"), "16:00:00")

    def test_thanksgiving_friday_early_close_has_210_labels(self):
        times = forward.expected_session_times("2026-11-27")
        self.assertEqual(len(times), 210)
        self.assertEqual(times[-1].strftime("%H:%M:%S"), "13:00:00")

    def test_weekend_and_market_holiday_have_no_session(self):
        self.assertEqual(len(forward.expected_session_times("2026-12-05")), 0)
        self.assertEqual(len(forward.expected_session_times("2026-11-26")), 0)

    def test_complete_regular_session_passes_exact_timestamp_audit(self):
        times = forward.expected_session_times("2026-12-03")
        frame = pd.DataFrame({"time_key": times.strftime("%Y-%m-%d %H:%M:%S")})
        result = forward.validate_session_frame(frame, "2026-12-03")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["rows"], 390)
        self.assertEqual(result["missing_slots"], 0)
        self.assertEqual(result["unexpected_slots"], 0)

    def test_missing_minute_is_not_accepted_as_complete(self):
        times = forward.expected_session_times("2026-12-03").delete(120)
        frame = pd.DataFrame({"time_key": times.strftime("%Y-%m-%d %H:%M:%S")})
        result = forward.validate_session_frame(frame, "2026-12-03")
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["missing_slots"], 1)

    def test_forward_date_range_cannot_reuse_historical_oos(self):
        with self.assertRaises(ValueError):
            forward.validate_date_range("2026-12-02", "2026-12-03", today=date(2026, 12, 4))
        start, end = forward.validate_date_range(
            "2026-12-03", "2026-12-04", today=date(2026, 12, 4)
        )
        self.assertEqual(start, date(2026, 12, 3))
        self.assertEqual(end, date(2026, 12, 4))

    def test_forward_date_range_rejects_future_dates(self):
        with self.assertRaises(ValueError):
            forward.validate_date_range("2026-12-03", "2026-12-05", today=date(2026, 12, 4))

    def test_partition_publisher_never_overwrites_a_concurrent_destination(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(forward, "ROOT", Path(temp)):
            target = Path(temp) / "2026-12-03.parquet"
            frame = pd.DataFrame({"close": [100.0]})
            pending = forward.stage_partition(frame, target, {})
            publish = Path.hardlink_to

            def compete(destination, staged):
                destination.write_bytes(b"other writer")
                publish(destination, staged)

            with patch.object(Path, "hardlink_to", compete), self.assertRaises(FileExistsError):
                forward.finish_pending_partition(target, pending)
            self.assertEqual(target.read_bytes(), b"other writer")
            with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                forward.finish_pending_partition(target, pending)

    def test_capture_recovers_interruption_before_and_after_partition_publication(self):
        day = date(2026, 12, 3)
        day_text = day.isoformat()
        first_symbol = forward.SYMBOLS[0]
        frame = self._full_session_frame()
        audit = forward.validate_session_frame(frame, day)
        finish = forward.finish_pending_partition

        for published in (False, True):
            with self.subTest(published=published), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                protocol = root / "protocol.json"
                protocol.write_text("{}")

                def interrupted(target, pending):
                    if published:
                        finish(target, pending)
                    raise KeyboardInterrupt

                with (
                    patch.multiple(
                        forward,
                        ROOT=root,
                        RAW_ROOT=root / "raw",
                        FORWARD_ROOT=root,
                        MANIFEST_PATH=root / "manifest.json",
                        PROTOCOL_PATH=protocol,
                    ),
                    patch.object(forward, "quota_snapshot", return_value={}),
                    patch.object(forward, "fetch_symbol_day", return_value=(audit, frame)) as fetch,
                ):
                    with patch.object(forward, "finish_pending_partition", interrupted):
                        with self.assertRaises(KeyboardInterrupt):
                            forward.capture(None, day, day)

                    manifest = forward.load_manifest(forward.sha256_file(protocol))
                    record = manifest["sessions"][day_text]["symbols"][first_symbol]
                    self.assertEqual(record["status"], "pending")
                    fetch.reset_mock()
                    self.assertEqual(forward.capture(None, day, day), 0)
                    self.assertEqual([call.args[1] for call in fetch.call_args_list], forward.SYMBOLS[1:])
                    manifest = forward.load_manifest(forward.sha256_file(protocol))
                    session = manifest["sessions"][day_text]
                    self.assertEqual(session["status"], "complete")
                    self.assertEqual(session["symbols"][first_symbol]["sha256"], record["sha256"])
                    forward.verify_existing_partition(first_symbol, day_text, session["symbols"][first_symbol])

    def test_second_capture_stops_before_connecting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            connect = Mock()
            with (root / ".capture.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.multiple(forward, FORWARD_ROOT=root, connect=connect):
                    with self.assertRaisesRegex(RuntimeError, "already running"):
                        forward.main(["--start-date", "2026-12-03", "--end-date", "2026-12-03"])
            connect.assert_not_called()

    def _full_session_frame(self):
        times = forward.expected_session_times("2026-12-03")
        return pd.DataFrame({
            "code": ["US.QQQ"] * len(times),
            "name": ["QQQ"] * len(times),
            "time_key": times.strftime("%Y-%m-%d %H:%M:%S"),
            "open": [100.0] * len(times),
            "high": [101.0] * len(times),
            "low": [99.0] * len(times),
            "close": [100.5] * len(times),
            "volume": [1000] * len(times),
            "turnover": [100500.0] * len(times),
        })

    def test_identical_duplicate_bar_is_removed_and_counted(self):
        frame = self._full_session_frame()
        frame = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)
        audit = forward.validate_session_frame(frame, "2026-12-03")
        normalized = forward.normalize_frame(frame)
        self.assertEqual(audit["status"], "complete")
        self.assertEqual(audit["duplicates_removed"], 1)
        self.assertEqual(len(normalized), 390)

    def test_conflicting_duplicate_bar_is_rejected(self):
        frame = self._full_session_frame()
        duplicate = frame.iloc[[0]].copy()
        duplicate.loc[:, "close"] = 100.75
        frame = pd.concat([frame, duplicate], ignore_index=True)
        with self.assertRaises(RuntimeError):
            forward.normalize_frame(frame)


if __name__ == "__main__":
    unittest.main()
