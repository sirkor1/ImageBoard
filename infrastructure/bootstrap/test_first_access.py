import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import run
import first_access as access
from operations import Blocked


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.policy = run.read_yaml(Path("access.example.yml"))
        self.profile = run.read_yaml(Path("profile.example.yml"))

    def test_distinct_approval_read_and_apply_peers(self):
        peers = access.permissions(self.policy, self.profile["nodes"], None)
        self.assertEqual({"ib_apply": "10.20.0.6", "ib_plan": "10.20.0.5"},
                         {name: p["address"] for name, p in peers.items()})
        for item in ("wireguard", "ssh"):
            with self.subTest(item=item):
                bad = copy.deepcopy(self.policy)
                bad["peers"]["ib_apply"][item] = bad["peers"]["ib_plan"][item]
                with self.assertRaisesRegex(Blocked, "shared_ci_identity"):
                    access.permissions(bad, self.profile["nodes"], None)

    def test_console_confirmation_is_for_one_exact_machine(self):
        self.policy["console"].pop("DB-01")
        with self.assertRaisesRegex(Blocked, "console"):
            access.permissions(self.policy, self.profile["nodes"], None)

    def test_domain_change_does_not_invalidate_access_but_pending_peer_change_does(self):
        source = run.read_yaml(Path("../ansible/inventory.yml"))
        with tempfile.TemporaryDirectory() as tmp:
            def app():
                host = self.profile["nodes"]["APP-01"]
                config = source["all"]["children"]["application"]["hosts"]["APP-01"]
                return access.Machine("APP-01", host, config, Path(tmp), Path(tmp),
                                      self.policy["peers"], source)
            initial = app()
            initial.path.write_text(json.dumps({"approval": initial.revision}))
            source["all"]["vars"]["profiles"]["demo"]["domain"] = "new.example.org"
            self.assertEqual(initial.revision, app().revision)
            self.policy["peers"]["ib_plan"]["ssh"] = "other"
            with self.assertRaisesRegex(Blocked, "access_drift"):
                app()

    def test_ansible_error_keeps_task_but_never_copies_stderr(self):
        stdout = "TASK [base : Проверить всю конфигурацию SSH] ***\n".encode()
        error = subprocess.CompletedProcess([], 2, stdout, b"DO-NOT-LOG: validation failed")
        self.assertEqual("Проверить всю конфигурацию SSH (validation)", access.failure(error))
        error.stdout = b"TASK [network : DO-NOT-LOG]\n"
        self.assertEqual("site.yml (validation)", access.failure(error))
