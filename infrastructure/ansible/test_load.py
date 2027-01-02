import subprocess
import tempfile
import unittest
from pathlib import Path
import yaml
from load_guard import prepare, credible


class LoadTests(unittest.TestCase):
    def test_load_monitoring_only_allows_the_application_node_before_connecting(self):
        # Исполняем только первое утверждение из site.yml, без ролей и удалённых команд.
        play = yaml.safe_load(Path("site.yml").read_text())[1]
        guard = {k: play[k] for k in ("hosts", "serial", "gather_facts", "vars", "any_errors_fatal")}
        guard["tasks"] = [play["pre_tasks"][0]]
        self.assertIn("ansible.builtin.assert", guard["tasks"][0])
        with tempfile.TemporaryDirectory() as tmp:
            check = Path(tmp) / "guard.yml"
            check.write_text(yaml.safe_dump([guard]))
            inventory = Path(tmp) / "inventory.yml"
            inventory.write_text(Path("inventory.yml").read_text().replace(".example.org", ".invalid"))
            for hosts in ("application", "database", "monitoring", "all"):
                result = subprocess.run(["ansible-playbook", "-i", str(inventory), str(check),
                                         "-c", "local", "--check", "--limit", hosts,
                                         "-e", "target=load-test operation=monitoring change_approved=true"],
                                        capture_output=True, text=True)
                with self.subTest(hosts=hosts):
                    self.assertIn("PLAY RECAP", result.stdout, result.stderr)
                    if hosts == "application":
                        self.assertEqual(result.returncode, 0, result.stdout)
                    else:
                        self.assertNotEqual(result.returncode, 0, result.stdout)
                        self.assertIn("ansible_play_hosts_all", result.stdout)

    def test_destination_and_space(self):
        inv = yaml.safe_load(Path("inventory.yml").read_text())
        record = dict(target="load-test", address="10.10.0.10", database="imageboard_load",
                      volume="ib-load-db", synthetic=True, sha="a" * 40, seed=42,
                      free=14_000_000_000, peak=2_000_000_000, telemetry=True,
                      mon_free=22_000_000_000, backup_busy=False)
        for k, v in dict(target="demo", address="127.0.0.1", database="imageboard_demo",
                         volume="ib-demo-db", free=10, telemetry=False, synthetic=False,
                         mon_free=21_999_999_999, backup_busy=True).items():
            with self.assertRaises(ValueError):
                prepare(inv, dict(record, **{k: v}))
        self.assertEqual("load.example.org", prepare(inv, record)["LOAD_DOMAIN"])
        self.assertFalse(credible(0.98, 0))
        self.assertFalse(credible(0.25, 1))
        self.assertTrue(credible(0.5, 0))
