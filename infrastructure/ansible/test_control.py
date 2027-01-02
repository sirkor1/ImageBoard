import json
import subprocess
import sys
import unittest

import control


class ControlTests(unittest.TestCase):
    def test_old_environment_cannot_start_playbook(self):
        for target in ("demo", "load-test"):
            env = dict(TARGET=target, ROLE="application", OPERATION="monitoring",
                       GITHUB_REF="refs/heads/main", GITHUB_SHA="a"*40, APPROVED_CHANGE="DVP-138", PLAN="b"*64)
            result = subprocess.run([sys.executable, "-B", "control.py"], env=env, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Reconcile", result.stderr)

    def test_partial_change_never_discloses_item(self):
        report = ("TASK [backup : files] ********\nok: [DB-01] => (item=first)\n"
                  "changed: [DB-01] => (item=private-value)\n"
                  "PLAY RECAP ********\nDB-01  : ok=2 changed=1 unreachable=0 failed=0\n")
        changes = control.planned_changes(report, "DB-01")
        self.assertEqual(changes, [{"task": "backup : files", "positions": [2]}])
        self.assertNotIn("private-value", json.dumps(changes))

    def test_incomplete_or_unrecognized_plan_is_rejected(self):
        for report in ("", "DB-01 : ok=2 changed=1 unreachable=0 failed=0"):
            with self.assertRaises(ValueError):
                control.planned_changes(report, "DB-01")

    def test_plan_covers_every_change_and_handler(self):
        report = ("TASK [files] ********\nchanged: [APP-01]\nok: [APP-01]\nchanged: [APP-01]\n"
                  "RUNNING HANDLER [Reload proxy] ********\nchanged: [APP-01]\n"
                  "APP-01 : ok=3  changed=2  unreachable=0 failed=0\n")
        self.assertEqual(control.planned_changes(report, "APP-01"),
                         [{"task": "files", "positions": [1, 3]},
                          {"task": "Reload proxy", "positions": [1]}])
