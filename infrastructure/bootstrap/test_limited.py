"""Проверка допуска одноразового исполнителя без привилегий на хосте тестов."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run
import node_access
import limited


class LimitedTests(unittest.TestCase):
    def setUp(self):
        self.body = dict(change_unit="forward", change_phase="apply", forward_id="e"*64)
        self.request = dict(node="DB-01", plan="1"*64, options=self.body)
        self.context = dict(node="DB-01", plan="1"*64, units={"forward": limited.fingerprint(self.body)},
                            deadline=15, pid=111)

    def test_digest_binds_each_parameter_and_lifetime(self):
        limited.authorize(self.request, self.context, 10)
        for k, v in (("change_unit", "nginx"), ("forward_id", "f"*64), ("change_phase", "shell"),
                     ("command", "docker")):
            with self.subTest(field=k), self.assertRaises(ValueError):
                limited.authorize(dict(self.request, options=dict(self.body, **{k: v})), self.context, 10)
        for k, v in (("node", "APP-01"), ("plan", "9"*64)):
            with self.assertRaises(ValueError):
                limited.authorize(dict(self.request, **{k: v}), self.context, 10)
        with self.assertRaises(ValueError):
            limited.authorize(self.request, self.context, 15)

    def test_no_unrestricted_sudo_and_forced_command_removed_after_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(node_access, "RUNTIME", root), patch.object(node_access, "PERMISSION", root/"sudo"):
                def interrupt():
                    sudo = (root/"sudo").read_text()
                    self.assertNotIn("NOPASSWD: ALL", sudo)
                    self.assertIn("limited.py", sudo)
                    self.assertIn('command="sudo -n ', (root/"ib_job").read_text())
                    self.assertTrue((root/"grant.json").is_file())
                    raise InterruptedError()
                with patch.object(node_access, "wait", side_effect=interrupt), self.assertRaises(InterruptedError):
                    node_access.grant(dict(self.context, key="test"))
                self.assertEqual(["lock"], [p.name for p in root.iterdir()])

    def test_read_only_plan_and_wrong_compose_target_cannot_stop_a_container(self):
        with patch.object(limited, "command", return_value="some-other-service") as call:
            with self.assertRaises(ValueError):
                limited.stop("ib-demo", "e"*64)
            self.assertEqual(call.call_count, 1)
            self.assertNotIn("stop", call.call_args.args)

    def test_no_grant_if_a_job_died_or_had_its_key_revoked(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(limited, "RUNTIME", Path(tmp)), self.assertRaises((ValueError, OSError)):
                limited.live_grant()
