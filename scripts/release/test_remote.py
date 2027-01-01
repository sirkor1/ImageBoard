import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check_environments
import remote
from deploy import locked
from schema import catalog
from test_images import sample


def request(**changes):
    data = dict(oidc="test", operation="deploy", target="staging", sha="a"*40, run="123", attempt="1",
                checksum="b"*64, token="example", artifact="candidate-" + "a"*40 + "-1")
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

    def test_preflight_covers_release_environments_and_reports_missing_workers(self):
        names = ["infra-plan", "approval", "infra-apply", "staging"]

        def check_profile(scope):
            if scope == "infra-plan":
                raise KeyError("missing")

        with patch("sys.argv", ["check_environments.py"]), \
                patch.object(check_environments, "check_environment", side_effect=check_profile) as check:
            self.assertEqual(check_environments.main(), 1)
            self.assertEqual([call.args[0] for call in check.call_args_list], names)
            check.reset_mock()
            check.side_effect = None
            with patch("sys.argv", ["check_environments.py", "--production"]):
                self.assertEqual(check_environments.main(), 0)
                self.assertEqual([call.args[0] for call in check.call_args_list], names + ["production"])

    def test_before_switch_requires_the_four_existing_protections(self):
        protected = dict(can_admins_bypass=False, protection_rules=[
            dict(type="required_reviewers", reviewers=[dict(type="User", reviewer=dict(id=192714948))])],
            deployment_branch_policy=dict(custom_branch_policies=True))
        branch = dict(total_count=1, branch_policies=[dict(name="main", type="branch")])
        with patch("sys.argv", ["check_environments.py", "--before-switch"]), \
                patch.object(remote, "public", side_effect=[protected, branch] * 4):
            self.assertEqual(check_environments.main(), 0)
        for missing in range(4):
            replies = [protected, branch] * 4
            replies[2 * missing] = dict(protected, protection_rules=[])
            with patch("sys.argv", ["check_environments.py", "--before-switch"]), \
                    patch.object(remote, "public", side_effect=replies):
                self.assertEqual(check_environments.main(), 1)

    def test_cli_reports_redundant_approval_without_dumping_api_data(self):
        env = dict(can_admins_bypass=False, protection_rules=[dict(
            type="required_reviewers", reviewers=[dict(type="User", login="sensitive")])],
            deployment_branch_policy=dict(custom_branch_policies=True))
        branch = dict(total_count=1, branch_policies=[dict(name="main", type="branch")])
        with patch("sys.argv", ["check_environments.py", "--scope", "staging"]), \
                patch.object(remote, "public", side_effect=[env, branch]), patch("sys.stdout", new=io.StringIO()) as out:
            self.assertEqual(check_environments.main(), 1)
            self.assertIn("Повторное подтверждение вне approval", out.getvalue())
            self.assertNotIn("sensitive", out.getvalue())

    def test_release_workers_do_not_ask_for_a_second_approval(self):
        env = dict(can_admins_bypass=False, protection_rules=[],
                   deployment_branch_policy={"custom_branch_policies": True})
        branch = dict(total_count=1, branch_policies=[dict(name="main", type="branch")])
        reviewed = dict(env, protection_rules=[dict(type="required_reviewers", reviewers=[dict(type="User", reviewer=dict(id=192714948))])])
        for scope in ("infra-plan", "infra-apply", "staging", "approval"):
            good, bad = (reviewed, env) if scope == "approval" else (env, reviewed)
            with self.subTest(scope=scope), patch.object(remote, "public", side_effect=[good, branch, bad, branch]):
                remote.check_environment(scope)
                with self.assertRaises(ValueError):
                    remote.check_environment(scope)

    def test_missing_or_invalid_reviewer_data_is_not_a_valid_policy(self):
        branch = dict(total_count=1, branch_policies=[dict(name="main", type="branch")])
        for rules in ({}, None, [None], [dict(type="required_reviewers")],
                      [dict(type="required_reviewers", reviewers=[])],
                      [dict(type="required_reviewers", reviewers="user")],
                      [dict(type="required_reviewers", reviewers=[dict(type="User", reviewer=dict(id=42))])],
                      [dict(type="required_reviewers", reviewers=[dict(type="Team", reviewer=dict(id=192714948))])],
                      [dict(type="required_reviewers", reviewers=[dict(type="User", reviewer=dict(id=192714948)),
                                                                  dict(type="User", reviewer=dict(id=42))])]):
            env = dict(can_admins_bypass=False, protection_rules=rules,
                       deployment_branch_policy={"custom_branch_policies": True})
            for worker in (True, False):
                with self.subTest(worker=worker, rules=rules), self.assertRaises(ValueError):
                    remote.check_policy(env, branch, worker=worker)

    def test_check_worker_environment_before_connecting(self):
        with patch("sys.argv", ["check_environments.py", "--scope", "staging"]), \
                patch.dict("os.environ", IB_PERMIT="1"*10+":"+"a"*64), \
                patch.object(check_environments, "check_environment") as check:
            self.assertEqual(check_environments.main(), 0)
            check.assert_called_once_with("staging")

    def test_runner_checks_only_the_selected_environment_and_fails_closed(self):
        with patch("sys.argv", ["check_environments.py", "--scope", "infra-plan"]), \
                patch.object(check_environments, "check_environment") as check:
            self.assertEqual(check_environments.main(), 0)
            check.assert_called_once_with("infra-plan")
            check.side_effect = ValueError()
            self.assertEqual(check_environments.main(), 1)

    def test_release_uses_pinned_handler_independent_of_run_sha(self):
        pinned = "b" * 40
        with TemporaryDirectory() as folder, patch.object(remote, "ROOT", Path(folder)), \
                patch.object(remote, "authenticate"), patch.object(remote, "check_environment"), \
                patch.object(remote, "public"), patch.object(remote, "check_run"), \
                patch.object(remote, "rollback") as rollback, patch.object(remote, "complete") as publish, \
                patch.object(remote, "GitHub"), patch.object(remote, "control") as control, \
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
                remote.dispatch("staging", dict(msg, operation="publish"))
            rollback.assert_called_once()
            publish.assert_called_once()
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
                       dict(artifact="../notes.md"), dict(extra="x"), dict(token=""), dict(oidc=""),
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

    def test_rollback_publish_and_infra_are_disjoint(self):
        common = dict(oidc="test", sha="a"*40, run="42", attempt="1")
        for op in ("rollback", "publish"):
            msg = dict(common, operation=op, target="production", version="v0.1.0")
            if op == "publish":
                msg["token"] = "example"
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

    def test_environment_requires_review_no_bypass_and_only_main(self):
        env = dict(can_admins_bypass=False, protection_rules=[
            dict(type="required_reviewers", reviewers=[dict(type="User", reviewer=dict(id=192714948))])],
            deployment_branch_policy={"custom_branch_policies": True})
        branch = dict(total_count=1, branch_policies=[dict(name="main", type="branch")])
        remote.check_policy(env, branch)
        for override in [dict(can_admins_bypass=True), dict(protection_rules=[]),
                         dict(deployment_branch_policy=None), dict(protection_rules=[
                             dict(type="required_reviewers", reviewers=[])])]:
            with self.assertRaises(ValueError):
                remote.check_policy(dict(env, **override), branch)
        for change in (dict(total_count=2), dict(branch_policies=[dict(name="main", type="tag")]),
                       dict(branch_policies=[dict(name="*")])):
            with self.assertRaises(ValueError):
                remote.check_policy(env, dict(branch, **change))

    def test_check_exact_candidate_before_install(self):
        data = dict(sample(), version="v1.0.0", run="https://github.com/sirkor1/ImageBoard/actions/runs/123",
                    schema=catalog())
        data["images"] = {k: v.replace("example/", "sirkor1/") for k, v in data["images"].items()}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps(data))
            notes = root / "notes.md"
            notes.write_bytes(b"notes")
            listing = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n"
                              for f in [manifest, notes])
            msg = request(checksum=hashlib.sha256(listing.encode()).hexdigest())
            reviewed = catalog()
            self.assertEqual(remote.candidate(root, msg, reviewed), data)
            with self.assertRaises(ValueError):
                remote.candidate(root, msg, {})
            for change in (dict(sha="f"*40), dict(run="43")):
                with self.assertRaises(ValueError):
                    remote.candidate(root, dict(msg, **change), reviewed)
            notes.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                remote.candidate(root, msg, reviewed)

    @unittest.skipIf(os.name == "nt", "flock используется на Linux")
    def test_control_and_release_contend_on_staging(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "staging").mkdir()
            with locked(root / "staging"), self.assertRaises(BlockingIOError):
                with remote.operation_lock(root, "infra-apply"):
                    self.fail("Одновременный доступ к стенду")
