"""Проверка допуска одноразового исполнителя без привилегий на хосте тестов."""
from pathlib import Path
import tempfile
import time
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

    def test_grant_cannot_outlive_standalone_approval(self):
        with self.assertRaises(ValueError):
            node_access.grant_deadline({}, time.time() - 1)
        _, deadline = node_access.grant_deadline({}, time.time() + 55)
        self.assertLessEqual(deadline, time.monotonic() + 56)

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

    def test_job_cannot_install_compose_or_its_own_handler_even_with_a_matching_grant(self):
        opts = dict(change_unit="delivery", change_phase="apply")
        grant = dict(self.context, node="APP-01", units={"delivery": limited.fingerprint(opts)})
        with self.assertRaises(ValueError):
            limited.authorize(dict(self.request, node="APP-01", options=opts), grant, 10)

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
                    node_access.grant(dict(self.context, key="test"), time.time() + 60)
                self.assertEqual({"lock", "execute.lock"}, {p.name for p in root.iterdir()})

    def test_read_only_plan_and_wrong_compose_target_cannot_stop_a_container(self):
        with patch.object(limited, "command", return_value="some-other-service") as call:
            with self.assertRaises(ValueError):
                limited.stop("ib-demo", "e"*64, lambda: None)
            self.assertEqual(call.call_count, 1)
            self.assertNotIn("stop", call.call_args.args)

    def test_disconnect_during_validation_cannot_write_or_restart(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"monitoring").mkdir()
            path = root/"monitoring/agent.yml"
            path.write_bytes(b"old")
            opts = dict(change_unit="agent", change_phase="apply", expected_marker="", proposal="after",
                        next_label="9"*64, previous_label="8"*64, expected_compose=limited.digest(b"old"),
                        telemetry_image="local/telemetry", expected_digest=limited.digest(b"old"))
            grant = dict(self.context, node="APP-01", deadline=limited.time.monotonic()+120,
                         units={"agent": limited.fingerprint(opts)})
            cfg = dict(node="APP-01", profile=dict(project="demo", root=tmp), mon_ip="10.0.0.2", address="10.0.0.3")
            revoked = False

            def validate(*args, **kwargs):
                nonlocal revoked
                self.assertIn("validate", args)
                revoked = True

            def current():
                if revoked:
                    raise ValueError("revoked")
                return grant

            def read(file):
                return json.dumps(cfg).encode() if file.name == "node.json" else b"old"

            with patch.dict(limited.os.environ, SUDO_USER="ib_job"), patch.object(limited.signal, "alarm"), \
                    patch.object(limited, "RUNTIME", root), patch.object(limited, "STASH", root/"stash"), \
                    patch.object(limited, "live_grant", current), patch.object(limited, "regular", read), \
                    patch.object(limited, "command", validate), self.assertRaisesRegex(ValueError, "revoked"):
                limited.execute(dict(node=cfg["node"], plan=grant["plan"], options=opts))
            self.assertTrue(revoked)
            self.assertEqual(path.read_bytes(), b"old")
            self.assertFalse((root/"stash/agent.json").exists())

    def test_no_grant_if_a_job_died_or_had_its_key_revoked(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(limited, "RUNTIME", Path(tmp)), self.assertRaises((ValueError, OSError)):
                limited.live_grant()
