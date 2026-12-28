from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy import locked, install
from schema import read, save
from test_images import sample


class Deploy(unittest.TestCase):
    def test_lock_excludes_other_operation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with locked(root), self.assertRaises(OSError), locked(root):
                self.fail("Две операции получили блокировку")

    def test_migration_failure_preserves_working_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "state").mkdir()
            live = {"version": "v0.1.0"}
            save(root / "state/current.json", live)
            data = dict(sample(), version="v0.2.0")
            with patch("deploy.migrate", side_effect=ValueError), patch("deploy.replace") as replace:
                with self.assertRaises(ValueError):
                    install(root, data)
                replace.assert_not_called()
            self.assertEqual(live, read(root / "state/previous.json"))
            self.assertEqual(live, read(root / "state/current.json"))
