import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import control
from control import require_plan, fingerprint, scope


class ControlTests(unittest.TestCase):
    def test_partial_change_and_drift_before_apply(self):
        # У второго элемента изменился результат. Значение item в план не попадает.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "inventory.yml").write_bytes(Path("inventory.yml").read_bytes())
            (root / "settings.json").write_text("{}")
            revision = root / "secrets/demo/database/revision"
            revision.parent.mkdir(parents=True)
            revision.write_text("v1")
            env = dict(TARGET="demo", ROLE="database", OPERATION="backup",
                       GITHUB_REF="refs/heads/main", GITHUB_SHA="a" * 40,
                       APPROVED_CHANGE="DVP-138", PLAN="")
            report = (b"TASK [backup : files] ********\nok: [DB-01] => (item=first)\n"
                      b"changed: [DB-01] => (item=private-value)\n"
                      b"PLAY RECAP ********\nDB-01  : ok=2 changed=1 unreachable=0 failed=0\n")
            with patch.dict(os.environ, env), patch.object(control, "CONTROL", root), \
                    patch.object(control, "run") as run, patch.object(control, "confirm") as confirm:
                run.side_effect = [env["GITHUB_SHA"].encode(), report]
                confirm.return_value = False
                control.main()
                plan = confirm.call_args.args[0]
                self.assertEqual([{"task": "backup : files", "positions": [2]}], plan["changes"])
                self.assertNotIn("private-value", json.dumps(plan))
                run.side_effect = [env["GITHUB_SHA"].encode(), report, b""]

                def rotate(data, approval):
                    revision.write_text("v2")
                    return True

                confirm.side_effect = rotate
                with self.assertRaises(ValueError):
                    control.main()
                self.assertEqual(4, run.call_count)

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

    def test_drift(self):
        data = {"sha": "abc", "target": "demo", "host": "APP-01", "changes": ["files"]}
        approved = fingerprint(data)
        require_plan(approved, data)
        for key in data:
            with self.assertRaises(ValueError):
                require_plan(approved, {**data, key: "different"})

    def test_backup_demo_only(self):
        for role in ("database", "monitoring"):
            scope(role, "backup")
            with self.assertRaises(ValueError):
                scope(role, "backup", "load-test")
        for role, action in (("application", "backup"), ("storage", "storage")):
            with self.assertRaises(ValueError):
                scope(role, action)

    def test_scope(self):
        for role, action in [("all", "maintain"), ("application", "database"), ("database", "shell")]:
            with self.assertRaises(ValueError):
                scope(role, action)
        scope("application", "bootstrap")

    def test_compose_drift(self):
        from control import services
        state = {"container": "app-db-1", "state": "running", "id": "abc", "image": "postgres:18"}
        snapshot = services([state])
        with self.assertRaises(ValueError):
            require_plan(fingerprint(snapshot), services([dict(state, state="exited")]))
        self.assertNotIn("secret", str(services([dict(state, command="secret")])))

    def test_load_cannot_target_central_monitoring(self):
        with self.assertRaises(ValueError):
            scope("monitoring", "monitoring", "load-test")
        scope("application", "monitoring", "load-test")
