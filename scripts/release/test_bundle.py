"""Поставка команды APP. Каталог без Git, постоянного ключа и установочных секретов."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import bundle
import remote


class ReleaseFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.data = bundle.payload(Path(__file__).resolve().parents[2])
        self.revision = bundle.revision(self.data)

    def test_exact_application_inputs_and_no_client_or_secrets(self):
        self.assertIn("scripts/release/remote.py", self.data)
        self.assertIn("infrastructure/release/app.yml", self.data)
        for excluded in ("scripts/release/build_record.py", "infrastructure/bootstrap/actions.py",
                         "infrastructure/release/migrations.json", "state/install.json", ".git"):
            self.assertNotIn(excluded, self.data)
        with self.assertRaises(ValueError):
            bundle.revision({**self.data, "../file": ""})

    def test_previous_contract_can_be_upgraded_and_restored_but_not_installed(self):
        self.check_previous({"scripts/release/traffic.py"})
        added = {"scripts/release/traffic.py", "infrastructure/release/migrator.yml",
                 "infrastructure/release/migrator-ca.yml"}
        self.assertTrue(added <= self.data.keys())
        self.check_previous(added)
        self.check_previous(added | {"scripts/release/preview.py", "infrastructure/release/preview.yml"})

    def check_previous(self, added):
        base = self.base / f"old-{len(added)}"
        base.mkdir()
        legacy = {key:value for key,value in self.data.items() if key not in added}
        with patch.object(bundle, "smoke"), patch.object(bundle, "FILES", tuple(legacy)):
            previous = bundle.revision(legacy)
            bundle.change(base, "install", legacy, previous)
        self.assertEqual(bundle.current(base), previous)
        with self.assertRaises(ValueError):
            bundle.revision(legacy)
        with patch.object(bundle, "smoke"):
            bundle.change(base, "apply", self.data, self.revision, previous)
            bundle.change(base, "rollback", None, self.revision)
            self.assertEqual(bundle.current(base), previous)

    def test_repeat_and_revert_without_touching_data(self):
        with patch.object(bundle, "smoke"):
            bundle.change(self.base, "install", self.data, self.revision)
            link = self.base / "current"
            old = link.lstat().st_ino
            bundle.change(self.base, "install", self.data, self.revision)
            self.assertEqual(old, link.lstat().st_ino)
            updated = dict(self.data)
            updated["scripts/release/remote.py"] += "\n# approved\n"
            new = bundle.revision(updated)
            bundle.change(self.base, "apply", updated, new, self.revision)
            self.assertEqual(bundle.observe(self.base)["digest"], new)
            bundle.change(self.base, "rollback", None, new)
            self.assertEqual(link.resolve().name, self.revision)
            self.assertFalse(bundle.observe(self.base)["pending"])

    def test_incomplete_or_modified_installation_stops_before_execution(self):
        with patch.object(bundle, "smoke") as smoke:
            bundle.change(self.base, "install", self.data, self.revision)
            path = self.base / "current" / "scripts/release/remote.py"
            path.write_text("# modified")
            with self.assertRaises(ValueError):
                bundle.observe(self.base)
            smoke.assert_called_once()

    def test_handler_is_pinned_independently_of_the_application_checkout(self):
        with patch.object(bundle, "smoke"), patch.object(bundle, "BASE", self.base), \
                patch.object(bundle, "current", return_value=self.revision), \
                patch.object(remote, "INSTALLED", self.base / self.revision), \
                patch.object(remote.subprocess, "check_output") as git:
            for app in ("a" * 40, "b" * 40):
                remote.check_revision()
                with self.assertRaises(ValueError):
                    remote.check_revision(app)  # Новый каталог не запускает старый контроллер.
            git.assert_not_called()
            (self.base / ".pending").touch()
            with self.assertRaises(ValueError):
                remote.check_revision()

    def test_reject_stale_plan_and_failed_compose_without_switch(self):
        with patch.object(bundle, "smoke", side_effect=ValueError("compose")) as smoke:
            with self.assertRaises(ValueError):
                bundle.change(self.base, "apply", self.data, self.revision, "a" * 64)
            smoke.assert_not_called()
            with self.assertRaisesRegex(ValueError, "compose"):
                bundle.change(self.base, "apply", self.data, self.revision, bundle.EMPTY)
            self.assertEqual(bundle.observe(self.base)["digest"], bundle.EMPTY)
