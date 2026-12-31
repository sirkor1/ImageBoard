import fcntl
import hashlib
import time
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import backup

# Только тесты приёмника. Подлинный формат и восстановление проверяет trial.sh.
STREAM = b"age-encryption.org/v1\n" + b"x" * 512


def sender(data=STREAM, code=0, stamp=None, ack=0, digest=None):
    token = f"{stamp or time.time_ns()}-{digest or hashlib.sha256(data).hexdigest()}"
    return [sys.executable, "-c", f"""
import sys
request = sys.stdin.readline().strip()
if request == 'ack {token}':
    print("OK")
    sys.exit({ack})
assert request.startswith('scheduled ') or request == 'retry'
sys.stdout.buffer.write(b'IB1 {token}\\n' + {data!r})
sys.exit({code})
"""]


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.metrics = self.root / "text" / "backup.prom"
        self.metrics.parent.mkdir()
        available = patch("backup.available", return_value=backup.RESERVE * 2)
        self.space = available.start()
        self.addCleanup(available.stop)

    def run_copy(self, cmd=None, keep=3):
        return backup.run(self.root, self.metrics, keep, cmd or sender())

    def test_rotation_and_interrupted_transfer(self):
        first = self.run_copy()
        last = [self.run_copy() for _ in range(3)]
        self.assertFalse(first.exists())
        previous = self.metrics.read_text().splitlines()[0]
        for command in (sender(code=1), sender(b"PGDMP"), sender(b"")):
            with self.assertRaises(backup.Rejected):
                self.run_copy(command)
            self.assertEqual(backup.archives(self.root), last)
            self.assertFalse((self.root / ".incoming").exists())
            self.assertIn(previous, self.metrics.read_text())
            self.assertIn("imageboard_backup_last_run_success 0", self.metrics.read_text())
        for path in last:
            backup.verify(path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.run_copy()
        self.assertIn("imageboard_backup_last_run_success 1", self.metrics.read_text())

    def test_disk_quota_and_reserve_include_new_file(self):
        good = self.run_copy()
        with patch("backup.LIMIT", len(STREAM) * 2 - 1), self.assertRaises(backup.Rejected):
            self.run_copy()
        self.space.return_value = backup.RESERVE + len(STREAM) - 1
        with self.assertRaises(backup.Rejected):
            self.run_copy()
        self.assertEqual(backup.archives(self.root), [good])

    def test_ack_loss_replays_original_without_rotation(self):
        stamp = time.time_ns() - 3_600_000_000_000
        with self.assertRaisesRegex(backup.Rejected, "ack_failed"):
            self.run_copy(sender(stamp=stamp, ack=1))
        path, = backup.archives(self.root)
        prior = path.stat()
        result = backup.run(self.root, self.metrics, 3, sender(stamp=stamp), retry=True)
        self.assertEqual(result, path)
        self.assertEqual(path.stat().st_ino, prior.st_ino)
        self.assertEqual(path.stat().st_mtime_ns, prior.st_mtime_ns)
        self.assertIn(f"last_success_seconds {stamp // 10**9}", self.metrics.read_text())

    def test_reject_wrong_checksum_future_and_old_point(self):
        first = self.run_copy()
        for cmd in (sender(digest="0" * 64), sender(stamp=time.time_ns() + 10**12),
                    sender(stamp=time.time_ns() - 10**12)):
            with self.assertRaises(backup.Rejected):
                self.run_copy(cmd)
            self.assertEqual(backup.archives(self.root), [first])

    def test_pending_from_previous_window_before_24_hours_rechecks_schedule(self):
        day = 20000 * 86400
        # Вчерашняя попытка началась в 02:10. Сегодня ожидаем ещё десять минут.
        stamp = (day + 7800) * 10**9
        with patch("backup.time.time_ns", return_value=(day + 86400 + 7200) * 10**9):
            with self.assertRaisesRegex(backup.Rejected, "overdue"):
                self.run_copy(sender(stamp=stamp))
            self.assertEqual(len(backup.archives(self.root)), 1)
            backup.run(self.root, self.metrics, 3, sender(stamp=stamp), retry=True)

    def test_protected_recovery_point_survives_rotation(self):
        original = self.run_copy()
        pinned = self.root / "keep.archive"
        pinned.write_text(original.name)
        with patch("backup.PROTECTED", pinned):
            others = [self.run_copy() for _ in range(5)]
            self.assertEqual(backup.archives(self.root), [original, *others[-2:]])
            pinned.write_text("invalid")
            with self.assertRaisesRegex(backup.Rejected, "protected_point_missing"):
                self.run_copy()
            self.assertTrue(original.exists())

    def test_bad_retention_and_busy(self):
        for invalid in (2, 8):
            with self.assertRaises(ValueError):
                self.run_copy(keep=invalid)
        fd = os.open(self.root, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.assertRaises(BlockingIOError):
            self.run_copy()

    def test_corruption_is_detected_before_restore(self):
        path = self.run_copy(keep=7)
        path.write_bytes(STREAM[:-1])
        with self.assertRaises(backup.Rejected):
            backup.verify(path)

    def test_timeout_updates_status_before_systemd_kills_the_job(self):
        good = self.run_copy()
        hung = [sys.executable, "-c", "import time; time.sleep(3)"]
        with patch("backup.TIMEOUT", 1), self.assertRaisesRegex(backup.Rejected, "timeout"):
            self.run_copy(hung)
        self.assertEqual(backup.archives(self.root), [good])
        self.assertFalse((self.root / ".incoming").exists())
        self.assertIn("imageboard_backup_last_run_success 0", self.metrics.read_text())

    def test_unrelated_files_survive_and_failed_first_run_has_no_success(self):
        marker = self.root / "other.dump.age"
        marker.write_text("unrelated")
        (self.root / ".incoming").write_text("aborted")
        with self.assertRaises(backup.Rejected):
            self.run_copy(sender(code=255))
        self.assertNotIn("last_success_seconds", self.metrics.read_text())
        for _ in range(4):
            self.run_copy()
        self.assertEqual(marker.read_text(), "unrelated")
        self.assertNotIn("other", self.metrics.read_text())
