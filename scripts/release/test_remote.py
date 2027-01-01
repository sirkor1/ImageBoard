import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import remote
from deploy import locked


def request(**changes):
    data = dict(oidc="test", operation="promote", target="staging", sha="a"*40, run="123", attempt="1",
                checksum="b"*64, plan="YQ==")
    return dict(data, **changes)


def encoded(data):
    return io.BytesIO(json.dumps(data).encode() + b"\n")


class Remote(unittest.TestCase):
    def test_wait_for_new_recovery_ack_rejects_stale_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "state").mkdir()
            ack = root / "ack"
            with patch.object(remote, "RECOVERY_ACK", ack):
                self.assertIsNone(remote.recovery_request(root, "11"))
                ack.mkdir()
                token = remote.recovery_request(root, "11")
                self.assertEqual(json.loads((root / "state/recovery-sync").read_text()), token)
                remote.save(ack / "confirmed.json", "f"*64)
                with self.assertRaises(remote.RecoveryPending) as error:
                    remote.wait_recovery(token, timeout=0)
                self.assertEqual(remote.failure_code(error.exception), 19)
                remote.save(ack / "confirmed.json", token)
                remote.wait_recovery(token, timeout=0)

    def test_recover_only_specific_staging_run(self):
        msg = dict(oidc="test", operation="rollback", target="staging", sha="a"*40, run="12",
                   attempt="1", version="v1.0.0", failed_run="11")
        self.assertEqual(remote.parse("staging", "imageboard", encoded(msg)), msg)
        for values in (dict(failed_run=""), dict(failed_run="../11"), dict(target="production"),
                       dict(operation="publish", token="example")):
            data = dict(msg, **values)
            with self.assertRaises(ValueError):
                remote.parse(data["target"], "imageboard", encoded(data))

    def test_release_uses_pinned_handler_independent_of_run_sha(self):
        pinned = "b" * 40
        with TemporaryDirectory() as folder, patch.object(remote, "ROOT", Path(folder)), \
                patch.object(remote, "authenticate"), \
                patch.object(remote, "public"), patch.object(remote, "check_run"), \
                patch.object(remote, "rollback") as rollback, patch.object(remote, "receipt") as receipt, \
                patch.object(remote, "control") as control, \
                patch.object(remote, "INSTALLED", Path("/opt/imageboard") / pinned):
            root = Path(folder) / "staging"
            root.mkdir()
            (root / "environment.lock").touch()
            msg = request(operation="rollback", version="v0.1.0")
            for head, changes in ((msg["sha"], ""), (pinned, " M scripts/release/deploy.py")):
                with patch("remote.subprocess.check_output", side_effect=[head+"\n", changes]), \
                        self.assertRaisesRegex(ValueError, "ревиз"):
                    remote.dispatch("staging", msg)
            rollback.assert_not_called()
            with patch("remote.subprocess.check_output", side_effect=[pinned+"\n", ""] * 2):
                remote.dispatch("staging", msg)
                remote.dispatch("staging", dict(msg, operation="proof", caller="create-release"))
            rollback.assert_called_once()
            receipt.assert_called_once()
            for scope in ("infra-plan", "infra-apply"):
                infra = dict(msg, operation="infrastructure")
                with patch("remote.subprocess.check_output", side_effect=[pinned+"\n", ""]), \
                        self.assertRaisesRegex(ValueError, "ревиз"):
                    remote.dispatch(scope, infra)
                control.assert_not_called()
            with patch("remote.subprocess.check_output", side_effect=[pinned+"\n", ""]):
                remote.dispatch("infra-plan", dict(infra, sha=pinned))
            control.assert_called_once()

    def test_scope_binds_peer_command_and_request(self):
        data = request()
        self.assertEqual(remote.parse("staging", "imageboard", encoded(data)), data)
        for fields in (dict(target="production"), dict(sha="a"*39), dict(run="1/abc"),
                       dict(plan="../notes.md"), dict(extra="x"), dict(token=""), dict(oidc=""),
                       dict(operation="apply"), dict(checksum="a"*63)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                remote.parse("staging", "imageboard", encoded(request(**fields)))
        for role, command in (("other", "imageboard"), ("infra-plan", "imageboard"),
                              ("staging", "bash"), ("staging", "")):
            with self.assertRaises(ValueError):
                remote.parse(role, command, encoded(data))
        for value in (b"{}\n{}", b"x"*65537, b"[]\n"):
            with self.assertRaises(ValueError):
                remote.parse("staging", "imageboard", io.BytesIO(value))

    def test_rollback_and_infra_are_disjoint(self):
        common = dict(oidc="test", sha="a"*40, run="42", attempt="1")
        msg = dict(common, operation="rollback", target="production", version="v0.1.0")
        self.assertEqual(remote.parse("production", "imageboard", encoded(msg)), msg)
        with self.assertRaises(ValueError):
            remote.parse("production", "imageboard", encoded(dict(msg, version="../bad")))
        msg = dict(common, operation="infrastructure", target="demo", role="database",
                   action="backup", plan="")
        self.assertEqual(remote.parse("infra-plan", "imageboard", encoded(msg)), msg)
        with self.assertRaises(ValueError):
            remote.parse("infra-apply", "imageboard", encoded(msg))
        msg["plan"] = "b"*64
        self.assertEqual(remote.parse("infra-apply", "imageboard", encoded(msg)), msg)
        for scope in ["infra-plan", "staging"]:
            with self.assertRaises(ValueError):
                remote.parse(scope, "imageboard", encoded(msg))

    def test_only_active_main_dispatch_of_the_right_workflow(self):
        run = dict(id=123, head_sha="a"*40, head_branch="main", event="workflow_dispatch",
                   path=".github/workflows/create-release.yml", run_attempt=1, status="in_progress")
        remote.check_run(request(), run)
        for change in (dict(head_sha="b"*40), dict(head_branch="other"), dict(event="pull_request"),
                       dict(path=".github/workflows/rollback.yml"), dict(run_attempt=2),
                       dict(status="completed")):
            with self.assertRaises(ValueError):
                remote.check_run(request(), dict(run, **change))

    def test_old_commands_with_repository_token_are_rejected(self):
        for op, extra in (("deploy", dict(artifact="candidate-" + "a"*40 + "-1", checksum="b"*64)),
                          ("publish", dict(version="v0.1.0"))):
            msg = dict(operation=op, run="123", attempt="1", sha="a"*40, target="staging",
                       token="example", oidc="test", **extra)
            with self.subTest(op=op), self.assertRaises(ValueError):
                remote.parse("staging", "imageboard", encoded(msg))

    @unittest.skipIf(os.name == "nt", "flock используется на Linux")
    def test_control_and_release_contend_on_staging(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "staging").mkdir()
            with locked(root / "staging"), self.assertRaises(BlockingIOError):
                with remote.operation_lock(root, "infra-apply"):
                    self.fail("Одновременный доступ к стенду")
