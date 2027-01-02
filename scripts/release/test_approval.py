"""Разрешение GitHub и повтор после потери подтверждения."""
from datetime import datetime, timezone
from pathlib import Path
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import approval
from identity import combined
import promote


class Gate(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.inputs = dict(GITHUB_REPOSITORY="sirkor1/ImageBoard", GITHUB_RUN_ID="11",
                           GITHUB_REF="refs/heads/main", GITHUB_REF_PROTECTED="true",
                           GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_SHA="d"*40, GITHUB_RUN_ATTEMPT="2",
                           IB_CANDIDATE="a"*64, IB_APPROVED="b"*64, IB_ENVIRONMENT="staging")
        self.job = dict(id=101, run_attempt=1, name="release-approved-"+combined("a"*64, "b"*64),
                        run_id=11, head_sha="d"*40,
                        conclusion="success", completed_at=datetime.fromtimestamp(self.now, timezone.utc).isoformat())
        self.run = dict(id=11, path=".github/workflows/create-release.yml", event="workflow_dispatch",
                        head_branch="main", head_sha="d"*40, run_attempt=2, status="in_progress")
        self.data = {"actions/runs/11": self.run, "actions/runs/11/jobs?filter=all&per_page=100":
                     dict(total_count=1, jobs=[self.job])}

    def permit(self, **kw):
        return approval.authorize(self.data.__getitem__, dict(self.inputs, **kw), self.now)

    def test_same_worker_identity_never_substitutes_for_the_approved_plan(self):
        import identity
        msg = dict(sha=self.run["head_sha"], run="11", operation="grant", candidate="a"*64, plan="b"*64)
        with self.assertRaises(ValueError):
            identity.check_permission(msg, "create-release")
        msg["permit"] = f"{self.now + 7200}:" + msg["plan"]
        with patch("identity.time.time", return_value=self.now):
            self.assertEqual(identity.credential_scope("infra-apply", msg, "create-release"), "infra-apply")
            with self.assertRaises(ValueError):
                identity.credential_scope("infra-apply", dict(msg, plan="c"*64), "create-release")
        for op in ("promote", "proof", "finalize"):
            with self.assertRaises(ValueError):
                identity.check_permission(dict(msg, operation=op, permit=""), "create-release")

    def test_nodes_reject_cancelled_runs_and_old_attempts_even_with_successful_decision(self):
        import identity
        import io
        for op in ("lock", "grant", "agent", "install"):
            workflow = "install" if op == "install" else "infrastructure"
            msg = dict(sha=self.run["head_sha"], run="11", attempt="2", operation=op, plan="b"*64, request="c"*64)
            job = dict(self.job, name=identity.decision_name(msg, workflow), run_attempt=1)
            run = dict(self.run, path=f".github/workflows/{workflow}.yml")

            def read(url, **kwargs):
                data = dict(total_count=1, jobs=[job]) if "/jobs?" in url else run
                return io.BytesIO(json.dumps(data).encode())

            with self.subTest(operation=op), patch("identity.urlopen", side_effect=read), \
                    patch("identity.time.time", return_value=self.now):
                self.assertEqual(identity.check_permission(msg, workflow), self.now + 7200)
                for change in (dict(id=12), dict(run_attempt=1), dict(status="completed"),
                               dict(head_sha="1"*40), dict(path=".github/workflows/rollback.yml")):
                    with patch.dict(run, change), self.assertRaises(ValueError):
                        identity.check_permission(msg, workflow)

    def test_separate_commands_need_their_own_decision(self):
        import identity
        with self.assertRaises(ValueError):
            identity.decision_name(dict(operation="install", request="f"*64), "create-release")
        for plan in ("", "b"*64):
            with self.assertRaises(ValueError):
                identity.decision_name(dict(operation="infrastructure", target="demo", role="database",
                                            action="backup", plan=plan), "infrastructure")
        with self.assertRaises(ValueError):
            approval.operation_workflow("control-approved-demo-database-backup-"+"b"*64)
        cases = [
            ("install", dict(operation="install", request="f"*64), "install-approved-"+"f"*64),
            ("rollback", dict(operation="rollback", version="v1.0.2"), "rollback-approved-v1.0.2-0"),
            ("rollback", dict(operation="rollback", version="v1.0.2", failed_run="7"), "rollback-approved-v1.0.2-7"),
            ("publish-release", dict(operation="finalize", version="v1.0.2"), "publish-approved-v1.0.2"),
            ("schema-approval", dict(operation="schema", action="hold", version="v1.0.2", checksum="a"*64),
             "schema-approved-hold-v1.0.2-"+"a"*64),
            ("infrastructure", dict(operation="grant", plan="b"*64), "infra-approved-"+"b"*64),
        ]
        for workflow, command, name in cases:
            with self.subTest(operation=name), patch("identity.urlopen") as get, \
                    patch("identity.time.time", return_value=self.now):
                batch = get.return_value.__enter__.return_value
                command.update(run="11", sha=self.run["head_sha"], attempt="2")
                for job, valid in ((dict(self.job, name=name), True), (self.job, False),
                                   (dict(self.job, name=name, head_sha="0"*40), False),
                                   (dict(self.job, name=name, conclusion="skipped"), False)):
                    answers = [json.dumps(dict(total_count=1, jobs=[job]))]
                    if command["operation"] in ("grant", "install"):
                        answers.insert(0, json.dumps(dict(self.run, path=f".github/workflows/{workflow}.yml")))
                    batch.read.side_effect = answers
                    if valid:
                        self.assertEqual(identity.check_permission(command, workflow), self.now + 7200)
                    else:
                        with self.assertRaises(ValueError):
                            identity.check_permission(command, workflow)
        with patch("identity.urlopen") as get:
            identity.check_permission({"operation": "status"}, "release-status")
            identity.check_permission({"operation": "observe"}, "infrastructure")
            get.assert_not_called()

    def test_manual_approval_is_bound_to_operation_run_and_sha(self):
        env = dict(self.inputs, IB_DECISION="rollback-approved-v1.2.3-0")
        env.pop("IB_APPROVED")
        env.pop("IB_CANDIDATE")
        self.run["path"] = ".github/workflows/rollback.yml"
        self.job["name"] = env["IB_DECISION"]
        self.data["actions/runs/11/approvals"] = [
            dict(state="approved", user=dict(id=192714948), environments=[dict(name="approval")])]
        approval.approval(self.data.__getitem__, env, standalone=True)
        self.assertGreater(approval.authorize(self.data.__getitem__, env, self.now, standalone=True), self.now)
        for key in ("rollback-approved-v1.2.4-0", "rollback-approved-v1.2.3-1", "unknown", "release-approved-"+"a"*64):
            with self.assertRaises(ValueError):
                approval.authorize(self.data.__getitem__, dict(env, IB_DECISION=key), self.now, standalone=True)
        self.run["path"] = ".github/workflows/publish-release.yml"
        with self.assertRaises(ValueError):
            approval.authorize(self.data.__getitem__, env, self.now, standalone=True)

    def test_retry_uses_the_most_recent_matching_decision(self):
        batch = self.data["actions/runs/11/jobs?filter=all&per_page=100"]
        batch.update(total_count=2, jobs=[dict(self.job, id=1, run_attempt=1, conclusion="failure"),
                                          dict(self.job, run_attempt=2)])
        self.assertGreater(self.permit(), self.now)
        batch["jobs"].reverse()
        batch["jobs"][0]["conclusion"] = "failure"
        batch["jobs"][1]["conclusion"] = "success"
        with self.assertRaises(ValueError):
            self.permit()

    def test_partial_retry_uses_the_original_deadline_across_pages(self):
        path = "actions/runs/11/jobs?filter=all&per_page=100"
        rows = [dict(self.job, id=i, name="install", run_attempt=2) for i in range(1, 101)]
        rows.append(self.job)
        self.now += 7100
        for order in (rows, rows[::-1]):
            self.data[path] = dict(total_count=101, jobs=order[:100])
            self.data[path+"&page=2"] = dict(total_count=101, jobs=order[100:])
            self.assertEqual(self.permit(), self.now + 100)
        for last in (dict(total_count=101, jobs=[]), dict(total_count=102, jobs=[rows[0]]),
                     dict(total_count=101, jobs=[self.job]),
                     dict(total_count=101, jobs=[dict(self.job, id=1, run_attempt=2, conclusion="skipped")])):
            self.data[path+"&page=2"] = last
            with self.assertRaises(ValueError):
                self.permit()

    def test_partial_retry_copy_with_new_job_id_does_not_extend_approval(self):
        # При повторе одного задания GitHub также возвращает копии успешных зависимостей.
        batch = self.data["actions/runs/11/jobs?filter=all&per_page=100"]
        batch.update(total_count=2, jobs=[self.job, dict(self.job, id=102, run_attempt=2)])
        self.now += 7199
        self.assertEqual(self.permit(), self.now + 1)
        self.now += 1
        with self.assertRaisesRegex(ValueError, "срок"):
            self.permit()

    def test_attempt_cannot_be_missing_invalid_or_in_the_future(self):
        for attempt in (0, True, "1", 3, None):
            with patch.dict(self.job, run_attempt=attempt), self.assertRaises(ValueError):
                self.permit()
        del self.job["run_attempt"]
        with self.assertRaises(ValueError):
            self.permit()

    def test_only_one_complete_approved_pair_for_this_run_and_stand(self):
        self.assertGreater(self.permit(), self.now)
        for key, value in (("IB_ENVIRONMENT", "production"), ("IB_APPROVED", "c"*64),
                           ("IB_CANDIDATE", "f"*64), ("GITHUB_RUN_ATTEMPT", "1"), ("GITHUB_SHA","a"*40),
                           ("GITHUB_REF", "refs/heads/topic")):
            with self.assertRaises(ValueError):
                self.permit(**{key: value})
        for key, value in (("run_id", 9), ("conclusion","skipped"), ("head_sha","9"*40)):
            with patch.dict(self.job, {key: value}), self.assertRaises(ValueError):
                self.permit()
        self.now += 7201
        with self.assertRaisesRegex(ValueError, "срок"):
            self.permit()

    def test_approval_is_rechecked_against_github_and_prior_return_prevents_deploy(self):
        decision = dict(state="approved", user=dict(id=192714948), environments=[dict(name="approval")])
        history = {"actions/runs/11/approvals": [decision]}
        approval.approval(history.__getitem__, self.inputs)
        for change in (dict(user={}), dict(user=dict(id=42)), dict(state="rejected"),
                       dict(environments=[dict(name="staging")])):
            with self.subTest(change=change), patch.dict(decision, change), self.assertRaises(ValueError):
                approval.approval(history.__getitem__, self.inputs)
        with self.assertRaises(ValueError):
            approval.approval(lambda _: [], self.inputs)
        self.data["actions/runs/11/jobs?filter=all&per_page=100"] = dict(total_count=2, jobs=[
            self.job, dict(self.job, id=1, name="restore-configuration-"+"a"*64+" / apply")])
        with self.assertRaisesRegex(ValueError, "возврат"):
            self.permit(IB_PHASE="deploy")

    def test_missing_and_limited_api_never_permit_or_leak_details(self):
        for error in [TimeoutError("secret"), HTTPError("secret", 403, "", {}, None),
                      HTTPError("secret", 429, "", {}, None)]:
            with self.assertRaises(ValueError) as problem:
                approval.authorize(Mock(side_effect=error), self.inputs, self.now)
            self.assertNotIn("secret", str(problem.exception))
            self.assertIn("API", str(problem.exception))
            if isinstance(error, HTTPError):
                self.assertIn("Лимит" if error.code == 429 else "запретил", str(problem.exception))
        limited = HTTPError("secret", 403, "", {"X-RateLimit-Remaining":"0"}, None)
        with self.assertRaisesRegex(ValueError, "Лимит"):
            approval.authorize(Mock(side_effect=limited), self.inputs, self.now)

    def test_three_staging_workflows_queue_without_eviction(self):
        folder = Path(__file__).resolve().parents[2] / ".github/workflows"
        for name in ("install", "create-release", "publish-release", "rollback", "schema-approval", "infrastructure"):
            lines = (folder/(name+".yml")).read_text().splitlines()
            for i, line in enumerate(lines):
                if line.strip().startswith("group:") and "imageboard-" in line:
                    self.assertEqual(lines[i+1].strip(), "queue: max", name)
            self.assertIn("queue: max", [s.strip() for s in lines])

    def test_resume_only_original_run_and_digest_after_lost_reply(self):
        api = Mock()
        data = dict(version="v0.1.2", sha="a"*40, previousRelease="v0.1.1", run="run-1")
        refs, commits = {}, {"a"*40: dict(tree=dict(sha="c"*40))}
        api.ref.side_effect = refs.get

        def request(path, method="GET", body=None):
            if path == "git/commits":
                commits["d"*40] = dict(message=body["message"], parents=[dict(sha=data["sha"])],
                                        tree=dict(sha=body["tree"]))
                return dict(sha="d"*40)
            if path.startswith("git/commits/"):
                return commits[path.split("/")[-1]]
            if path == "git/refs":
                name = body["ref"].removeprefix("refs/")
                self.assertNotIn(name, refs)
                refs[name] = body["sha"]
                raise TimeoutError
            self.fail(path)
        api.request.side_effect = request
        with patch.object(promote, "latest", return_value=data["previousRelease"]):
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    promote.reserve(api, data, "1"*64)
            promote.reserve(api, data, "1"*64)
            api.reset_mock()
            promote.reserve(api, data, "1"*64, resume_only=True)
            self.assertEqual(api.ref.call_count, 4)  # Квитанцию сверяем повторно после чтения коммита.
            self.assertTrue(all(len(c.args) == 1 for c in api.request.call_args_list))
            with self.assertRaises(ValueError):
                promote.reserve(api, dict(data,run="run-2"), "1"*64)
            with self.assertRaises(ValueError):
                promote.reserve(api, data, "2"*64)
        self.assertEqual(len(refs), 2)
