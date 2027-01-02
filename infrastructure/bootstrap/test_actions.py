import base64
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from unittest.mock import Mock, patch

import run
import actions
import reconcile
from manifest import APP, DB, MON, build
from operations import Blocked


class ActionsTests(unittest.TestCase):
    APPLY_ENV = dict(IB_SCOPE="infra-apply", IB_WORKFLOW="create-release", IB_TARGET="demo",
                     GITHUB_RUN_ID="19", GITHUB_RUN_ATTEMPT="2", GITHUB_SHA="a" * 40,
                     IB_CONNECTIONS="{}", IB_APPROVED="b" * 64, IB_CANDIDATE="c" * 64,
                     WIREGUARD_PRIVATE_KEY="test-wg", DEPLOY_SSH_PRIVATE_KEY="test-ssh")

    def test_only_first_published_demo_can_plan_a_cold_update(self):
        source = dict(version="v0.1.1", release_run="https://github.com/sirkor1/ImageBoard/actions/runs/52500291562",
                      contract="", capacity="runtime")
        actions.check_release(source, "v0.1.2", "new")
        for field in ("version", "release_run", "capacity", "contract"):
            with self.subTest(field=field), self.assertRaises(Blocked):
                actions.check_release({**source, field: "unexpected"}, "v0.1.2", "new")
        with self.assertRaises(Blocked):
            actions.check_release(source, "v0.1.3", "new")
        for reason in ("runtime", "memory", "unavailable"):
            with self.assertRaisesRegex(Blocked, "capacity_" + reason):
                actions.check_release(dict(version="v0.1.2", contract="new", capacity=reason), "v0.1.3", "new")
        actions.check_release(dict(version="v0.1.2", contract="new", capacity="ok"), "v0.1.3", "new")

    def test_only_the_operator_can_change_the_installed_bundle(self):
        state = dict(digest="a"*64, live=True, pending=False)
        actions.check_delivery(state, state["digest"])
        for change in (dict(live=False), dict(pending=True), dict(digest="b"*64)):
            with self.assertRaisesRegex(Blocked, "operator_application"):
                actions.check_delivery(dict(state, **change), state["digest"])

    def test_apply_waits_only_for_a_short_history_read(self):
        import fcntl
        import tempfile
        from node_access import lock_environment

        with tempfile.NamedTemporaryFile() as other, open(other.name, "r+b") as app:
            fcntl.flock(other, fcntl.LOCK_EX)
            with patch("node_access.time.sleep") as pause, self.assertRaises(BlockingIOError):
                lock_environment(app)
            pause.assert_not_called()
            fcntl.flock(other, fcntl.LOCK_SH)
            with patch("node_access.time.monotonic", side_effect=[10, 12]), self.assertRaises(BlockingIOError):
                lock_environment(app)
            with patch("node_access.time.sleep", side_effect=lambda _: fcntl.flock(other, fcntl.LOCK_UN)):
                lock_environment(app)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def test_one_bound_request_goes_directly_to_the_temporary_key(self):
        from pathlib import Path
        remote = actions.Remote(APP, dict(host_key="pinned"), {}, {}, "ib_apply", "key", {}, "b"*64, None)
        guard = Mock()
        guard.poll.return_value = None
        remote.job = (Path("/session"), guard)
        options = dict(change_unit="nginx", change_phase="apply", proposal="checked")
        remote.units["nginx"] = actions.limited.fingerprint(remote.bind(options))
        with patch.object(actions.access, "cmd", return_value=b"verified") as ssh, \
                patch.object(actions.access, "playbook", side_effect=AssertionError("unexpected playbook")):
            remote.apply_role("reconcile", **options)
            self.assertEqual(ssh.call_args.args, ("ssh", "-T", "-F", Path("/session/ssh"), APP, "imageboard"))
            self.assertEqual(json.loads(base64.b64decode(ssh.call_args.kwargs["data"])),
                             dict(node=APP, plan="b"*64, options=remote.bind(options)))
            with self.assertRaisesRegex(Blocked, "outside_plan"):
                remote.apply_role("reconcile", **dict(options, proposal="other"))
            ssh.assert_called_once()
            ssh.return_value = b""
            with self.assertRaises(Blocked):
                remote.apply_role("reconcile", **options)
            guard.poll.return_value = 1
            with self.assertRaisesRegex(Blocked, "permission_expired"):
                remote.apply_role("reconcile", **options)
            self.assertEqual(ssh.call_count, 2)

    def test_active_api_must_be_ready_even_when_login_and_nginx_are_healthy(self):
        profile = dict(api_port=18080)
        with patch("subprocess.run"), patch("http.client.HTTPConnection") as connect:
            client = connect.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.side_effect = [b"Healthy", b"Unhealthy"]
            with self.assertRaises(ValueError):
                actions.node_access.probe(profile, dict(operation="nginx"))
            self.assertEqual([call.args[1] for call in client.request.call_args_list],
                             ["/health/live", "/health/ready"])
            response.read.side_effect = [b"Healthy", b"Healthy"]
            actions.node_access.probe(profile, dict(operation="nginx"))

    def test_confirm_installed_plan_only_reopens_its_own_checkpoints(self):
        context = dict(workflow="create-release", run="18", attempt="2", candidate="d"*64)
        item = dict(node=APP, service="nginx", unit="nginx", before="0"*64, after="a"*64, label="")
        review = dict(previous="v1.0.0", changes=[item])
        approved = actions.fingerprint(review)
        row = dict(live=True, held=approved, pending=True, digest=item["after"], label="", checkpoint="saved")
        app = dict(version="v1.0.1", publishing="v1.0.1", application="new", verified_plan=context["candidate"],
                   release_run="https://github.com/sirkor1/ImageBoard/actions/runs/18", units={"nginx": row})
        facts = {APP: app, DB: dict(units={}), MON: dict(units={})}
        def resume():
            return actions.resume_confirmation(context, approved, "v1.0.1", review, facts, [item])
        self.assertEqual(resume()["units"], [dict(item, checkpoint="saved")])
        for change in (dict(verified_plan="c"*64), dict(release_run="other"), dict(publishing="v1.0.2")):
            with patch.dict(app, change), self.assertRaises(Blocked):
                resume()
        with patch.dict(row, held="other"), self.assertRaises(Blocked):
            resume()
        with patch.dict(facts[MON]["units"], rules=row), self.assertRaises(Blocked):
            resume()
        with patch.dict(review, previous="v0.9.9"), self.assertRaises(Blocked):
            resume()
        with self.assertRaises(Blocked):
            actions.resume_confirmation(context, approved, "v1.0.1", review, facts, [item, item])

    def test_completed_apply_requires_original_inputs_and_held_service(self):
        item = dict(node=APP, service="ib-telemetry", unit="agent", before="0"*64,
                    after="a"*64, label="b"*64)
        facts = {APP: dict(units=dict(agent={}), services={"api": "1", "ib-telemetry": "2"})}
        inputs = dict(release="v1.0.1", context=dict(run="11"))
        plan = dict(fingerprint="1"*64, changes=[item])
        review = actions.review_plan(plan, facts, inputs, {})
        key = actions.fingerprint(review)
        self.assertFalse(actions.completed_apply(review, facts, inputs, {}, plan, key))
        facts[APP]["services"]["ib-telemetry"] = "3"
        facts[APP]["units"]["agent"] = dict(held=key, live=True, pending=True,
                                             digest=item["after"], label=item["label"])
        retry = dict(plan, fingerprint="2"*64)
        self.assertTrue(actions.completed_apply(review, facts, inputs, {}, retry, key))
        for change in (dict(held=""), dict(pending=False), dict(digest="9"*64), dict(live=False)):
            with patch.dict(facts[APP]["units"]["agent"], change), self.assertRaises(Blocked):
                actions.completed_apply(review, facts, inputs, {}, retry, key)
        with self.assertRaises(Blocked):
            actions.completed_apply(review, facts, dict(inputs, context=dict(run="12")), {}, retry, key)
        facts[APP]["services"]["api"] = "changed"
        with self.assertRaises(Blocked):
            actions.completed_apply(review, facts, inputs, {}, retry, key)

    def test_invalid_inputs_stop_before_network_without_printing_secrets(self):
        for change, reason in ((dict(IB_SCOPE="unknown"), "profile"),
                               (dict(IB_REVIEW="private-input"), "invalid_review"),
                               (dict(IB_CONNECTIONS="private-input"), "invalid_connections"),
                               (dict(IB_RELEASE="v0.1.2", IB_SETTLEMENT="{"), "invalid_settlement")):
            with self.subTest(reason=reason), patch.dict(os.environ, self.APPLY_ENV | change, clear=True), \
                    patch.object(actions, "execute") as execute, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(actions.main(), 2)
                execute.assert_not_called()
                self.assertEqual(json.loads(output.getvalue()), {"result": "blocked", "reason": reason})

    def test_controller_errors_identify_the_boundary_without_leaking_details(self):
        for error, reason in ((TimeoutError, "controller_timeout"), (OSError, "controller_io"),
                              (KeyError, "controller_data"), (RuntimeError, "controller_error")):
            with patch.dict(os.environ, self.APPLY_ENV, clear=True), redirect_stdout(io.StringIO()) as output, \
                    patch.object(actions, "execute", side_effect=error("private-input")):
                self.assertEqual(actions.main(), 2)
                self.assertEqual(json.loads(output.getvalue()), dict(result="blocked", reason=reason))
        client = actions.Remote(MON, dict(host_key="pinned"), {}, {}, "ib_apply", "key", {}, "b"*64, None)
        with patch.object(actions, "proof", side_effect=OSError("private-input")), \
                self.assertRaisesRegex(Blocked, "^MON-01:oidc_request$"):
            client.message("observe")

    def test_inspect_publishes_the_same_fingerprint_as_approval(self):
        import hashlib
        env = dict(self.APPLY_ENV, IB_SCOPE="infra-plan", IB_APPROVED="")
        report = dict(result="planned", fingerprint="d"*64)
        with patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()) as output, \
                patch.object(actions, "execute", return_value=report):
            self.assertEqual(actions.main(), 0)
            self.assertEqual(os.environ["IB_PERMIT"], "read")
        expected = hashlib.sha256(("staging:" + "c"*64 + ":" + "d"*64).encode()).hexdigest()
        self.assertEqual(json.loads(output.getvalue())["combined"], expected)

    def test_ephemeral_key_and_sudo_expire_with_the_parent_permit(self):
        from datetime import datetime, timezone
        from node_access import grant_deadline
        now = datetime.fromtimestamp(1800000000, timezone.utc)
        with patch("node_access.datetime", wraps=datetime) as clock, patch("node_access.time.monotonic", return_value=7):
            clock.now.return_value = now
            self.assertEqual(grant_deadline({})[1], 907)
            expiry, limit = grant_deadline(dict(permit="1800000003:"+"a"*64))
            self.assertEqual(limit, 10)
            self.assertEqual(expiry, datetime.fromtimestamp(1800000003, timezone.utc).strftime("%Y%m%d%H%M%SZ"))
            with self.assertRaises(ValueError):
                grant_deadline(dict(permit="1800000000:"+"a"*64))

    def test_apply_receives_the_reviewed_fingerprint_and_no_reusable_keys_in_child_environment(self):
        output = io.StringIO()
        with patch.dict(os.environ, self.APPLY_ENV, clear=True), \
                patch.object(actions, "execute", return_value={"result": "verified"}) as execute, \
                redirect_stdout(output):
            self.assertEqual(actions.main(), 0)
            self.assertFalse({"WIREGUARD_PRIVATE_KEY", "DEPLOY_SSH_PRIVATE_KEY"} & os.environ.keys())
        execute.assert_called_once_with({}, dict(workflow="create-release", run="19", attempt="2", sha="a" * 40,
                                                 target="demo", candidate="c" * 64),
                                        "infra-apply", "b" * 64, "test-wg", "test-ssh")
        self.assertEqual(json.loads(output.getvalue()), {"result": "verified"})

    def test_scope_and_release_bound_to_calculation(self):
        context = dict(workflow="create-release", run="123", attempt="1", sha="a" * 40,
                       target="demo", candidate="b" * 64)
        actions.validate_context(context)
        for field, value in (("target", "production"), ("sha", "HEAD"), ("attempt", "0"),
                             ("candidate", ""), ("workflow", "run-tests"), ("extra", "x")):
            with self.subTest(field=field), self.assertRaises(Blocked):
                actions.validate_context({**context, field: value})

    def test_partial_snapshot_and_wrong_machine_stop_apply(self):
        for facts in ({}, {APP: {}}, {APP: {}, DB: {}, MON: {}}):
            with self.assertRaises(Blocked):
                reconcile.require_snapshot(facts)
        with self.assertRaises(Blocked):
            actions.check_receipt(APP, {"node": MON, "facts": {}, "version": "r"})

    def test_upgrade_from_previous_access_does_not_treat_oidc_tests_as_node_configuration(self):
        files = build()
        before = deepcopy(files)
        del before["infrastructure/ansible/limited.py"]
        before["infrastructure/access/verify_identity.py"]["sha256"] = "0"*64
        before["scripts/release/identity.py"]["sha256"] = "1"*64
        self.assertEqual(reconcile.review_files(before, files), [])
        self.assertNotEqual(actions.baseline(files), actions.baseline(before))
        before["infrastructure/access/access.py"]["sha256"] = "2"*64
        before[".github/workflows/check-access.yml"] = dict(unit="pipeline", nodes=[], sha256="3"*64)
        before["infrastructure/access/controller.ssh.example"] = dict(unit="transport", nodes=[], sha256="4"*64)
        self.assertEqual(reconcile.review_files(before, files), [])
        self.assertEqual(actions.deferred_monitoring(before, files), [])
        before["infrastructure/access/access.py"]["nodes"] = [DB]
        with self.assertRaisesRegex(Blocked, "review_removed_or_reassigned"):
            actions.deferred_monitoring(before, files)

    def test_baseline_rejects_unsupported_changes(self):
        files = build()
        before = deepcopy(files)
        before["infrastructure/monitoring/agent.yml"]["sha256"] = "1" * 64
        self.assertEqual(reconcile.review_files(before, files), [])
        path = "infrastructure/monitoring/rules.yml"
        before[path]["sha256"] = "2" * 64
        self.assertEqual(reconcile.review_files(before, files), [path])
        dashboard = "infrastructure/monitoring/grafana/api.json"
        before[dashboard]["sha256"] = "4" * 64
        self.assertEqual(actions.deferred_monitoring(before, files), [dashboard, path])
        before["infrastructure/backup/backup.py"]["sha256"] = "3" * 64
        with self.assertRaisesRegex(Blocked, "baseline"):
            actions.deferred_monitoring(before, files)
        before[path]["nodes"] = [APP]
        with self.assertRaises(Blocked):
            reconcile.review_files(before, files)

    def test_infrastructure_retry_keeps_reviewed_context_but_never_changes_run_or_sha(self):
        context = dict(workflow="infrastructure", run="11", attempt="1", sha="a"*40, target="demo", candidate="")
        plan = actions.plan_context(context)
        self.assertEqual(actions.plan_context(dict(context, attempt="2")), plan)
        self.assertEqual(context["attempt"], "1")
        for changed in (dict(run="12"), dict(sha="b"*40), dict(target="load-test"),
                        dict(workflow="create-release", candidate="d"*64)):
            self.assertNotEqual(actions.plan_context(dict(context, **changed)), plan)

    def test_stale_plan_does_not_enter_role(self):
        with patch.object(reconcile, "converge") as apply, patch.object(
                reconcile, "build_plan", return_value=dict(fingerprint="new", changes=[{}])):
            with self.assertRaisesRegex(Blocked, "stale_plan"):
                reconcile.apply_verified({}, {}, {}, {}, {}, dict(fingerprint="old", changes=[{}]),
                                         lambda: {}, None)
            apply.assert_not_called()

    def test_only_apply_can_request_an_exact_target_and_key(self):
        from node_access import validate
        request = dict(workflow="infrastructure", run="1", attempt="1", sha="a" * 40, target="demo",
                       candidate="", node=APP, operation="grant", plan="d" * 64, units={"agent": "5" * 64},
                       key="invalid", oidc="")
        key = base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + b"a" * 32).decode()
        request["key"] = "ssh-ed25519 " + key
        validate("ib_apply", APP, request)
        for user, change in (("ib_plan", {}), ("ib_apply", {"target": "other"}),
                             ("ib_apply", {"node": DB}), ("ib_apply", {"units": ["database"]}),
                             ("ib_apply", {"plan": ""}), ("ib_apply", {"key": "invalid"}),
                             ("ib_apply", {"command": "other"}), ("ib_release", {})):
            with self.subTest(user=user, change=change), self.assertRaises(ValueError):
                validate(user, APP, dict(request, **change))

    def test_plan_is_read_only_even_with_correct_identity(self):
        from node_access import validate
        request = dict(workflow="infrastructure", run="1", attempt="1", sha="a" * 40, target="demo",
                       candidate="", node=MON, operation="observe", plan="", oidc="test")
        validate("ib_plan", MON, request)
        for action in ("grant", "lock", "agent", "targets", "nginx", "loki"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                validate("ib_plan", MON, dict(request, operation=action))

    def test_approval_cannot_be_reused_for_another_job_or_role_revision(self):
        desired = {APP: {"agent": "a", "nginx": "b"}, MON: {"collector": "c"}, DB: {}}
        facts = {node: dict(units={unit: dict(digest="", label="", pending=False, live=False)
                                  for unit in files}, forwarding=False) for node, files in desired.items()}
        versions = {name: "1" for name in desired}
        meta = dict(target="demo", revision="roles", inventory="first", candidate="A")
        first = reconcile.build_plan(desired, facts, meta, versions)["fingerprint"]
        for name in meta:
            with self.subTest(name=name):
                self.assertNotEqual(first, reconcile.build_plan(
                    desired, facts, {**meta, name: "changed"}, versions)["fingerprint"])
        for node in versions:
            self.assertNotEqual(first, reconcile.build_plan(
                desired, facts, meta, {**versions, node: "2"})["fingerprint"])

    def test_trust_baseline_tracks_local_code_and_unsupported_config(self):
        files = build()
        expected = actions.baseline(files)
        for path in ("infrastructure/ansible/node_access.py", "infrastructure/monitoring/compose.yml"):
            candidate = deepcopy(files)
            candidate[path]["sha256"] = "0" * 64
            self.assertNotEqual(actions.baseline(candidate), expected)
        files["infrastructure/monitoring/collector.yml"]["sha256"] = "0" * 64
        files["infrastructure/monitoring/rules.yml"]["sha256"] = "0" * 64
        self.assertEqual(actions.baseline(files), expected)
