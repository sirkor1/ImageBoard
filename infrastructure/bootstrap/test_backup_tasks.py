from contextlib import nullcontext
import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import run
import backup_tasks
from manifest import ALL, APP, DB, MON, ROOT, digest
from operations import Blocked


class BackupOperatorTests(unittest.TestCase):
    def test_installed_scripts_have_the_manifest_digest(self):
        for name in ("backup.py", "watch.py"):
            script = ROOT / "infrastructure/backup" / name
            with self.subTest(script=name):
                self.assertEqual(hashlib.sha256(script.read_bytes()).hexdigest(), digest(script))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.files = {path: {"sha256": "a" * 64} for path in backup_tasks.SCOPE}
        self.machines = [SimpleNamespace(name=name, apply_role=Mock(),
                         inventory={"all": {"vars": {"profiles": {"demo": {}}}}}) for name in ALL]
        self.hook = self.root / "heartbeat.url"
        self.hook.write_text("https://observer.invalid/secret\n")

    def maintain(self, action, plan=False, approve=lambda _: True):
        with patch("reconcile.profile_revision", return_value="b" * 64), \
                patch("backup_tasks.build", return_value=self.files), \
                patch("reconcile.environment_lock", return_value=nullcontext(Mock(poll=lambda: None))):
            return backup_tasks.maintain(self.machines, self.state, self.files, None, plan, approve, action)

    def test_install_dispatches_observer_to_receiver_only(self):
        import install
        url = self.hook.read_text().strip()
        journal = dict(id="test", volumes={}, material={})
        with patch("install.material.unpack"), patch("install.storage", side_effect=[None, None, "test@1", "test@1"]):
            install.provision(self.machines, journal, Mock(), {"keys": "api", "db_volume": "database"},
                              {"telegram_chat": 1, "acme_email": "lab@example.org"}, 1, url)
        for node in self.machines:
            bootstrap, install_call = node.apply_role.call_args_list
            self.assertNotIn("heartbeat_url", bootstrap.kwargs)
            self.assertEqual(install_call.kwargs["heartbeat_url"], url if node.name == MON else "")
        self.assertNotIn(url, str(journal))

    def test_backup_cannot_be_a_release_or_install(self):
        for action in ("retry", "backup"):
            with self.assertRaisesRegex(Blocked, "operator_required"):
                run.run({}, "Install", None, True, trust=action)

    def test_heartbeat_remains_private_and_is_sent_only_to_mon(self):
        plan = self.maintain("backup", True)
        self.assertNotIn("secret", str(plan))
        for machine in self.machines:
            machine.apply_role.assert_not_called()
        with patch("backup_tasks.inspect"), patch("backup_tasks.protocol"):
            result = self.maintain("backup")
        self.assertEqual(result["changes"], [DB, MON, APP])
        for machine in self.machines:
            machine.apply_role.assert_called_once_with("backup_maintenance",
                heartbeat_url=self.hook.read_text().strip() if machine.name == MON else "", preserve_archive="")

    def test_no_interpreted_or_plain_http_endpoint(self):
        for bad in ("http://example.org/hook", "https://a:b@example.org", "https://example.org:90000",
                    "https://example.org/{{token}}"):
            self.hook.write_text(bad)
            with self.assertRaisesRegex(Blocked, "invalid_heartbeat"):
                self.maintain("backup", True)

    def test_retry_rechecks_source_and_cannot_start_regular_service(self):
        with patch("backup_tasks.inspect") as inspect, patch("backup_tasks.protocol") as protocol:
            report = self.maintain("retry")
            self.assertEqual(report["changes"], [MON])
            self.assertEqual(protocol.call_count, 2)
            inspect.assert_called_once()
            self.assertEqual(inspect.call_args.args[1], "systemctl start imageboard-backup-retry.service")
            inspect.reset_mock()
            protocol.side_effect = [None, Blocked("old_source")]
            with self.assertRaisesRegex(Blocked, "old_source"):
                self.maintain("retry")
            inspect.assert_not_called()
        for machine in self.machines:
            machine.apply_role.assert_not_called()
