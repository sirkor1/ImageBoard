import copy
from pathlib import Path
import tempfile
import unittest

import manifest
from operations import Blocked


class Manifest(unittest.TestCase):
    def test_inventory_covers_deployed_files_and_their_consumers(self):
        files = manifest.build()
        cases = {
            "infrastructure/monitoring/agent.yml": ("ib-telemetry", ["APP-01"]),
            "infrastructure/monitoring/collector.yml": ("collector", ["MON-01"]),
            "infrastructure/monitoring/rules.yml": ("prometheus", ["MON-01"]),
            "infrastructure/monitoring/grafana/api.json": ("grafana", ["MON-01"]),
            "infrastructure/monitoring/grafana/dotnet-runtime.json": ("grafana", ["MON-01"]),
            "infrastructure/ansible/roles/monitoring/tasks/dashboards.yml": ("grafana", ["MON-01"]),
            "infrastructure/monitoring/host.yml": ("host", ["APP-01", "DB-01", "MON-01"]),
            "infrastructure/ansible/roles/application/templates/site.conf.j2": ("nginx", ["APP-01"]),
            "infrastructure/ansible/roles/backup/files/imageboard-backup.timer": ("receiver", ["MON-01"]),
            "infrastructure/database/compose.yml": ("database", ["DB-01"]),
            "infrastructure/release/app.yml": ("application", ["APP-01"]),
            "scripts/release/remote.py": ("release", ["APP-01"]),
        }
        for path, (unit, hosts) in cases.items():
            with self.subTest(path=path):
                self.assertEqual(unit, files[path]["unit"])
                self.assertEqual(hosts, files[path]["nodes"])
                self.assertRegex(files[path]["sha256"], "^[a-f0-9]{64}$")
        self.assertNotIn("infrastructure/backup/trial.sh", files)

    def test_compare_to_installed_detects_deletion_and_rename_without_authorizing_them(self):
        desired = manifest.build()
        self.assertEqual([], manifest.compare(desired, desired))
        installed = copy.deepcopy(desired)
        path = "infrastructure/monitoring/agent.yml"
        old = "infrastructure/monitoring/legacy.yml"
        installed[old] = installed.pop(path)
        installed["infrastructure/monitoring/collector.yml"]["sha256"] = "0" * 64
        changes = manifest.compare(installed, desired)
        self.assertEqual(["added", "modified", "removed"], [c["action"] for c in changes])
        self.assertEqual(old, changes[-1]["file"])
        self.assertTrue(changes[-1]["review"])

    def test_unknown_file_is_not_silently_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "infrastructure/monitoring"
            path.mkdir(parents=True)
            (path / "future.yml").write_text("password: DO-NOT-LOG")
            with self.assertRaisesRegex(Blocked, "unclassified"):
                manifest.build(Path(tmp))

    def test_windows_checkout_and_linux_candidate_agree(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "infrastructure/monitoring/collector.yml"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"receivers: {}\r\n")
            windows = manifest.digest(path)
            path.write_bytes(b"receivers: {}\n")
            self.assertEqual(windows, manifest.digest(path))
