import fcntl
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import backup

# Только тесты приёмника. Подлинный формат и восстановление проверяет trial.sh.
STREAM = b"age-encryption.org/v1\n" + b"x" * 512


def sender(data=STREAM, code=0):
    return [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({data!r});sys.exit({code})"]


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
