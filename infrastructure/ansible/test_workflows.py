"""Проверка доступа к защищённым окружениям по графу заданий."""
from pathlib import Path
import unittest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"


class Workflows(unittest.TestCase):
    def test_release_summary_distinguishes_an_empty_plan_from_missing_receipts(self):
        import subprocess
        from tempfile import TemporaryDirectory

        jobs = yaml.load((WORKFLOWS / "create-release.yml").read_text(), Loader=yaml.BaseLoader)["jobs"]
        report, = jobs["summary"]["steps"]
        self.assertIn("needs.publish.outputs.finalized", report["env"]["PUBLISH"])
        for condition in ("inputs.configuration_only", "needs.inspect.result == 'success'",
                          "needs.inspect.outputs.changed == 'false'", "needs.inspect.outputs.fingerprint != ''"):
            self.assertIn(condition, report["env"]["NO_CHANGES"])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "summary"
            base = dict.fromkeys(report["env"], "skipped")
            base.update(PLAN="success", INSPECT="success", GITHUB_RUN_ID="1", GITHUB_STEP_SUMMARY=str(path))
            applied = dict(APPROVE="success", APPLY="success", VERIFIED="true")
            for case, success in ((dict(CONFIG="true", NO_CHANGES="true"), True),
                                  (dict(CONFIG="true"), False),
                                  (dict(CONFIG="true", **applied), True),
                                  (dict(CONFIG="true", APPROVE="success", APPLY="success"), False),
                                  (dict(CONFIG="false", RESERVE="success", **applied), False),
                                  (dict(CONFIG="false", RESERVE="success", DEPLOY="success",
                                        CONFIRM="success", PUBLISH="success", **applied), True)):
                with self.subTest(case=case):
                    result = subprocess.run(["bash", "-eu", "-c", report["run"]], env={**base, **case})
                    self.assertEqual(result.returncode == 0, success)

    def test_only_older_ci_of_the_same_pull_request_is_cancelled(self):
        ci = yaml.load((WORKFLOWS / "imageboard-ci.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(ci["concurrency"], {
            "group": "ci-${{ github.event_name }}-${{ github.event.pull_request.number || github.run_id }}",
            "cancel-in-progress": "${{ github.event_name == 'pull_request' }}"})

    def test_pr_gate_requires_parallel_java_on_the_merge_revision(self):
        ci = yaml.load((WORKFLOWS / "imageboard-ci.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(ci["on"]["pull_request"], "")
        jobs = ci["jobs"]
        gate, = [job for name, job in jobs.items() if job.get("name", name) == "verify"]
        self.assertEqual(gate["if"], "always() && github.event_name == 'pull_request'")
        self.assertCountEqual(gate["needs"], ["verify", "sql", "docs", "web", "infrastructure", "images", "java"])
        self.assertEqual(jobs["java"], {
            "if": "github.event_name == 'pull_request'",
            "uses": "./.github/workflows/java-http-checks.yml",
            "with": {"sha": "${{ github.sha }}"}})
        java = yaml.load((WORKFLOWS / "java-http-checks.yml").read_text(), Loader=yaml.BaseLoader)
        checks, = java["jobs"].values()
        steps = checks["steps"]
        run, = [s for s in steps if "test-java.ps1 -Suite Fast" in s.get("run", "")]
        report, = [s for s in steps if "reports.py Java-HTTP" in s.get("run", "")]
        self.assertIn("surefire-reports/TEST-*.xml", report["run"])
        for step in (run, report):
            self.assertNotIn("if", step)
            self.assertNotIn("continue-on-error", step)
        self.assertLess(steps.index(run), steps.index(report))
        self.assertLess(steps.index(report), next(i for i, s in enumerate(steps) if s.get("id") == "complete"))

    def test_pr_has_no_privileged_label_handler_or_deployment_access(self):
        for path in WORKFLOWS.glob("*.yml"):
            wf = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
            self.assertFalse({"pull_request_target", "workflow_run"} & wf["on"].keys(), path.name)
            if "pull_request" in wf["on"]:
                self.assertEqual(path.name, "imageboard-ci.yml")
            for entry in [wf, *wf["jobs"].values()]:
                self.assertNotEqual(entry.get("permissions", {}).get("pull-requests"), "write", path.name)
            if path.name not in ("imageboard-ci.yml", "java-http-checks.yml", "run-tests.yml"):
                continue
            self.assertEqual(wf["permissions"], {"contents": "read"})
            self.assertNotIn("secrets.", str(wf))
            for job in wf["jobs"].values():
                self.assertFalse({"environment", "secrets", "permissions", "continue-on-error"} & job.keys())
                for step in job.get("steps", []):
                    if step.get("uses", "").startswith("actions/checkout@"):
                        self.assertEqual(step["with"]["persist-credentials"], "false")

    def test_run_tests_keeps_one_java_call_for_java_and_all(self):
        import subprocess
        from tempfile import TemporaryDirectory

        manual = yaml.load((WORKFLOWS / "run-tests.yml").read_text(), Loader=yaml.BaseLoader)
        jobs = manual["jobs"]
        java, = [j for j in jobs.values() if j.get("uses") == "./.github/workflows/java-http-checks.yml"]
        self.assertEqual(java["if"], "!inputs.suite || inputs.suite == 'all' || inputs.suite == 'java'")
        self.assertEqual(jobs["checks"]["if"], "inputs.suite != 'java'")
        self.assertEqual(java["with"]["sha"], jobs["checks"]["with"]["sha"])
        self.assertCountEqual(jobs["report"]["needs"], ["checks", "java"])
        report, = jobs["report"]["steps"]
        with TemporaryDirectory() as folder:
            for suite, checks in (("java", "skipped"), ("all", "success")):
                self.assertIn(suite, manual["on"]["workflow_dispatch"]["inputs"]["suite"]["options"])
                for result in ("success", "failure", "skipped", "cancelled"):
                    with self.subTest(suite=suite, java=result):
                        env = dict(SUITE=suite, CHECKS=checks, JAVA=result, GITHUB_STEP_SUMMARY=folder + "/summary")
                        proc = subprocess.run(["bash", "-ec", report["run"]], env=env)
                        self.assertEqual(proc.returncode == 0, result == "success")

    def test_release_suite_runs_once_in_automatic_and_manual_checks(self):
        ci = yaml.load((WORKFLOWS / "imageboard-ci.yml").read_text(), Loader=yaml.BaseLoader)
        suite = "unittest discover -s scripts/release"
        docs = ci["jobs"]["docs"]
        step, = [s for s in docs["steps"] if suite in s.get("run", "")]
        self.assertEqual(step["if"], "github.event_name == 'workflow_dispatch'")
        self.assertIn("inputs.group == 'all' || inputs.group == 'docs'", docs["if"])
        self.assertEqual(ci["jobs"]["infrastructure"]["if"], "github.event_name == 'pull_request'")
        action = "actions/check-infrastructure"
        self.assertEqual((WORKFLOWS.parent / action / "action.yml").read_text().count(suite), 1)
        for name in ("imageboard-ci", "build-candidate"):
            self.assertEqual((WORKFLOWS / (name + ".yml")).read_text().count(action), 1)

        manual = (WORKFLOWS / "infrastructure.yml").read_text()
        self.assertNotIn(action, manual)
        self.assertIn("head_sha=$GITHUB_SHA", manual)
        self.assertIn("status=success", manual)

    def test_build_only_from_main_and_no_transport_or_git_write(self):
        wf = yaml.load((WORKFLOWS / "build-candidate.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(wf["on"], {"push": {"branches": ["main"]}})
        self.assertNotIn("concurrency", wf)
        self.assertEqual(wf["permissions"], {"contents": "read"})
        self.assertNotIn("secrets.", str(wf))
        jobs = wf["jobs"]
        self.assertEqual(set(jobs), {"origin", "tests", "infrastructure", "build", "candidate"})
        self.assertEqual(jobs["origin"]["if"], "github.run_attempt == 1")
        self.assertEqual(jobs["origin"]["permissions"],
                         {"actions": "read", "pull-requests": "read", "contents": "read"})
        for job in ("tests", "infrastructure"):
            self.assertEqual(jobs[job]["if"], "github.run_attempt > 1")
        self.assertEqual(jobs["tests"]["uses"], "./.github/workflows/run-tests.yml")
        for name, job in jobs.items():
            rights = job.get("permissions", wf["permissions"])
            self.assertNotIn("environment", job)
            self.assertEqual(rights["contents"], "read")
            self.assertEqual(rights.get("packages") == "write", name == "build")
            self.assertNotIn("id-token", rights)
        self.assertEqual(set(jobs["build"]["needs"]), {"origin", "tests", "infrastructure"})
        self.assertEqual(set(jobs["candidate"]["needs"]), {"origin", "tests", "infrastructure", "build"})
        self.assertIn("needs.build.result == 'success'", jobs["candidate"]["if"])
        build = str(jobs["build"]["steps"])
        self.assertLess(build.index("build_record.py authorize"), build.index("actions/build-images"))
        self.assertNotIn("download-artifact", str(wf))
        self.assertNotIn("rerun", str(wf))
        steps = str(jobs["candidate"]["steps"])
        self.assertLess(steps.index("build_record.py check"), steps.index("stand.py"))
        self.assertLess(steps.index("rehearse.py"), steps.index("build_record.py record"))
        self.assertNotIn("candidate.py", steps)
        self.assertIn("artifact-digest", str(jobs["candidate"]["outputs"]))

    def test_build_action_rejects_pull_request_and_unprotected_ref(self):
        import os
        import subprocess
        action = WORKFLOWS.parent / "actions/build-images/action.yml"
        script = yaml.load(action.read_text(), Loader=yaml.BaseLoader)["runs"]["steps"][0]["run"]
        guard = script.split('test "$(git rev-parse HEAD)"')[0]
        self.assertNotIn("docker", guard)
        base = dict(GITHUB_REPOSITORY="sirkor1/ImageBoard", GITHUB_REF="refs/heads/main",
                    GITHUB_REF_PROTECTED="true", GITHUB_EVENT_NAME="push",
                    GITHUB_WORKFLOW_REF="sirkor1/ImageBoard/.github/workflows/build-candidate.yml@refs/heads/main")
        for overrides in ({}, {"GITHUB_EVENT_NAME": "pull_request"}, {"GITHUB_REF": "refs/heads/dev"},
                          {"GITHUB_REF_PROTECTED": "false"}, {"GITHUB_EVENT_NAME": "workflow_dispatch"},
                          {"GITHUB_EVENT_NAME": "workflow_dispatch",
                           "GITHUB_WORKFLOW_REF": base["GITHUB_WORKFLOW_REF"].replace("build-candidate", "create-release")}):
            p = subprocess.run(["bash", "-ec", guard], env={**os.environ, **base, **overrides})
            self.assertEqual(p.returncode == 0, not overrides)

    def test_queue_is_validated_for_every_workflow_until_actionlint_knows_the_key(self):
        groups = []
        for path in WORKFLOWS.glob("*.yml"):
            workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
            for entry in [workflow, *workflow["jobs"].values()]:
                policy = entry.get("concurrency")
                if isinstance(policy, dict) and ("queue" in policy or "imageboard-" in policy["group"]):
                    self.assertEqual(set(policy), {"group", "queue"}, path.name)
                    self.assertEqual(policy["queue"], "max", path.name)
                    groups.append(path.stem)
        self.assertCountEqual(groups, ["create-release", "publish-release", "rollback",
                                       "schema-approval", "infrastructure", "install", "release-status"])
        status = yaml.load((WORKFLOWS / "release-status.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(status["concurrency"], {"group": "imageboard-staging", "queue": "max"})

    def test_exact_profiles_and_single_manual_decision(self):
        def read(name):
            return yaml.load((WORKFLOWS / (name + ".yml")).read_text(), Loader=yaml.BaseLoader)["jobs"]
        expected = {"create-release": {"approve"}, "install": {"approve"}, "infrastructure": {"approve"},
                    "rollback": {"approve"}, "schema-approval": {"approve"}, "publish-release": {"approve"}}
        for path in WORKFLOWS.glob("*.yml"):
            jobs = read(path.stem)
            self.assertEqual({key for key, job in jobs.items() if job.get("environment") == "approval"},
                             expected.get(path.stem, set()), path.name)
            for key, job in jobs.items():
                if job.get("environment") == "approval":
                    self.assertNotIn("secrets.", str(job))
                    self.assertNotIn("id-token", job["permissions"])
                    self.assertEqual(job["permissions"], {"contents": "read", "actions": "read"})
                    self.assertIn("approval.py", str(job["steps"]))
                    self.assertIn("github.ref_protected", job["if"])
                self.assertNotIn("release-staging", str(job))
                self.assertNotIn("release-approval", str(job))
        for flow, job, gate in (("install", "install", "approve"), ("rollback", "apply", "approve"),
                                ("schema-approval", "schema", "approve"), ("publish-release", "proof", "approve"),
                                ("infrastructure", "configure", "approve")):
            jobs = read(flow)
            self.assertIn(gate, jobs[job]["needs"])
            if "uses" not in jobs[job]:
                self.assertIn("approval.py check-operation", str(jobs[job]["steps"]))
        for name in ("rollback", "publish-release"):
            self.assertNotIn("guard", read(name))
            self.assertIn("IMAGEBOARD_DEPLOY_ENABLED", str(read(name)["approve"]["steps"]))
        infra = read("infrastructure")
        self.assertIn("needs.inspect.outputs.changed == 'true'", infra["approve"]["if"])
        self.assertIn("needs.inspect.outputs.fingerprint", infra["configure"]["with"]["approved"])
        self.assertIn("inputs.checksum == ''", read("publish-release")["approve"]["if"])
        self.assertIn("needs.approve.result == 'success'", read("publish-release")["proof"]["if"])
        self.assertIn("approval.py check-operation", str(read("publish-release")["publisher"]))
        self.assertFalse((WORKFLOWS / "check-access.yml").exists())
        self.assertFalse((WORKFLOWS.parent / "actionlint.yaml").exists())
        status = read("release-status")["status"]
        self.assertEqual(status["environment"], "staging")
        self.assertIn("github.ref_protected", status["if"])
        self.assertIn("inputs.run_id == ''", status["if"])
        self.assertEqual(status["steps"][-1]["with"]["scope"], "staging")
        self.assertEqual(status["steps"][-1]["with"]["operation"], "status")

    def test_only_explicit_direct_demo_can_request_apply(self):
        import json
        import subprocess
        doc = yaml.load((WORKFLOWS / "infrastructure.yml").read_text(), Loader=yaml.BaseLoader)
        fields = doc["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(set(fields), {"mode"})
        self.assertEqual(fields["mode"]["options"], ["plan", "apply"])
        self.assertEqual(fields["mode"]["default"], "plan")
        jobs = doc["jobs"]
        self.assertEqual(set(jobs), {"validate", "inspect", "approve", "configure"})
        self.assertEqual(jobs["inspect"]["needs"], "validate")
        for job in ("inspect", "configure"):
            self.assertEqual(jobs[job]["with"]["target"], "demo")
        validate, build = jobs["validate"]["steps"]
        self.assertEqual(build["if"], "inputs.mode == 'apply'")
        self.assertIn("inputs.mode == 'apply'", jobs["approve"]["if"])
        env = dict(GITHUB_REF="refs/heads/main", GITHUB_REF_PROTECTED="true", CHANGE="DVP-138",
                   DIRECT="true", INPUTS=json.dumps({"mode": "apply"}))
        for change, allowed in (({}, True), (dict(INPUTS='{"mode":"plan"}'), True),
                                (dict(DIRECT="false"), False), (dict(DIRECT=""), False),
                                (dict(CHANGE=""), False), (dict(GITHUB_REF_PROTECTED="false"), False),
                                (dict(GITHUB_REF="refs/heads/topic"), False),
                                (dict(INPUTS='{"mode":"APPLY"}'), False),
                                (dict(INPUTS='{"target":"load-test","apply":true}'), False),
                                (dict(INPUTS='{"mode":"apply","role":"database"}'), False),
                                (dict(INPUTS='{"mode":"apply","plan":""}'), False)):
            with self.subTest(change=change):
                result = subprocess.run(["bash", "-eu", "-c", validate["run"]], env={**env, **change},
                                        capture_output=True)
                self.assertEqual(result.returncode == 0, allowed, result.stderr)

    def test_direct_plan_and_apply_isolated_before_release(self):
        def jobs(name):
            return yaml.load((WORKFLOWS / (name + ".yml")).read_text(), Loader=yaml.BaseLoader)["jobs"]
        direct = jobs("direct-ansible")
        self.assertEqual(set(direct), {"execute"})
        job = direct["execute"]
        self.assertNotIn("needs", job)
        self.assertNotIn("permissions", job)
        self.assertEqual(job["environment"], "${{ inputs.apply && 'infra-apply' || 'infra-plan' }}")
        self.assertEqual(job["steps"][-1]["env"]["IB_SCOPE"], job["environment"])
        for condition in ("workflow_dispatch", "refs/heads/main", "IMAGEBOARD_APPROVED_CHANGE",
                          "inputs.approved != ''", "!inputs.apply", "inputs.approved == ''"):
            self.assertIn(condition, job["if"])
        checks = [step for step in job["steps"] if "approval.py check" in step.get("run", "")]
        self.assertEqual(len(checks), 2)
        for step in checks:
            self.assertIn("inputs.apply", step["if"])
        self.assertNotIn("ib_infra", str(job))
        self.assertIn("secrets.INFRA_CONNECTIONS", str(job))
        expected = {"INFRA_CONNECTIONS", "WIREGUARD_PRIVATE_KEY", "DEPLOY_SSH_PRIVATE_KEY"}
        contract = yaml.load((WORKFLOWS / "direct-ansible.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(contract["on"]["workflow_call"].get("secrets", {})), expected)
        self.assertNotIn("permissions", contract)
        for parent in ("infrastructure", "create-release"):
            self.assertEqual(jobs(parent)["configure"]["uses"], "./.github/workflows/direct-ansible.yml")
            for name, caller in jobs(parent).items():
                if caller.get("uses") != "./.github/workflows/direct-ansible.yml":
                    continue
                self.assertEqual(caller.get("secrets"), {k: "${{ secrets." + k + " }}" for k in expected},
                                 (parent, name))
                rights = {"contents": "read", "id-token": "write"}
                if caller["with"]["apply"] == "true":
                    rights["actions"] = "read"
                self.assertEqual(caller["permissions"], rights, (parent, name))
        deploy = jobs("create-release")["deploy"]
        self.assertIn("configure", deploy["needs"])
        self.assertIn("needs.configure.outputs.verified", deploy["if"])

    def test_promotion_has_no_rebuild_and_separates_publication(self):
        create, publish = [yaml.load((WORKFLOWS / (name + "-release.yml")).read_text(),
                                     Loader=yaml.BaseLoader)["jobs"] for name in ("create", "publish")]
        self.assertNotIn("build-images", str(create))
        self.assertEqual(create["inspect"]["with"]["apply"], "false")
        self.assertEqual(create["approve"]["environment"], "approval")
        self.assertNotIn("secrets.", str(create["approve"]))
        self.assertIn("inspect", create["approve"]["needs"])
        self.assertIn("approve", create["reserve"]["needs"])
        self.assertIn("approve", create["configure"]["needs"])
        self.assertIn("reserve", create["configure"]["needs"])
        for job in (create["reserve"], create["deploy"], publish["proof"], publish["publisher"], publish["finalize"]):
            self.assertIn("approval.py check", str(job["steps"]))
        self.assertEqual(create["deploy"]["environment"], "staging")
        transport = {"WIREGUARD_PRIVATE_KEY", "DEPLOY_SSH_PRIVATE_KEY"}
        contract = yaml.load((WORKFLOWS / "publish-release.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertIn("steps.finish.outcome", publish["finalize"]["outputs"]["finalized"])
        self.assertEqual(publish["finalize"]["steps"][-1]["id"], "finish")
        self.assertIn("jobs.finalize.outputs.finalized", contract["on"]["workflow_call"]["outputs"]["finalized"]["value"])
        self.assertEqual(set(contract["on"]["workflow_call"].get("secrets", {})), transport)
        self.assertEqual(create["publish"].get("secrets"), {k: "${{ secrets." + k + " }}" for k in transport})
        self.assertIn("!inputs.configuration_only || needs.inspect.outputs.changed == 'true'", create["approve"]["if"])
        self.assertIn("configuration_only", create["reserve"]["if"])
        self.assertIn("reserve", create["deploy"]["needs"])
        for job in (create["deploy"], publish["proof"], publish["finalize"]):
            self.assertEqual(job["permissions"]["contents"], "read")
            self.assertIn("wireguard", str(job))
        for job in (create["reserve"], publish["publisher"]):
            self.assertEqual(job["permissions"], {"contents": "write", "actions": "read"})
            self.assertNotIn("wireguard", str(job))
            self.assertNotIn("secrets.", str(job))
        self.assertNotIn("GH_TOKEN", (WORKFLOWS.parent / "actions/wireguard/action.yml").read_text())

    def test_install_never_reserves_a_version_or_receives_write_permissions(self):
        self.assertNotIn("install", (WORKFLOWS / "create-release.yml").read_text())
        path = WORKFLOWS / "install.yml"
        jobs = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["jobs"]
        self.assertEqual(set(jobs), {"approve", "install"})
        self.assertIn("inputs.install_id != ''", jobs["approve"]["if"])
        self.assertEqual(jobs["install"]["environment"], "staging")
        self.assertEqual(jobs["install"]["permissions"], {"contents": "read", "actions": "read", "id-token": "write"})

    def test_only_manual_jobs_receive_transport(self):
        found = set()
        for path in WORKFLOWS.glob("*.yml"):
            doc = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
            for name, job in doc["jobs"].items():
                with self.subTest(path=path.name, job=name):
                    if "runs-on" in job:
                        self.assertRegex(job["runs-on"] if isinstance(job["runs-on"], str) else "",
                                         r"^(ubuntu|windows)-")
                    steps = job.get("steps", [])
                    secured = [s for s in steps if s.get("uses") == "./.github/actions/wireguard"]
                    if secured:
                        found.add((path.stem, name))
                        self.assertIn("environment", job)
                        source = job
                        if job.get("needs") == "approve":
                            source = doc["jobs"]["approve"]
                        self.assertIn("refs/heads/main", source["if"])
                        self.assertIn("workflow_dispatch", source["if"])
                        self.assertIn("IMAGEBOARD_APPROVED_CHANGE", job["if"])
                        self.assertEqual(len(secured), 1)
                        self.assertEqual(job["permissions"]["id-token"], "write")
                        self.assertIn("secrets.WIREGUARD_PRIVATE_KEY", str(secured))
                        self.assertIn("secrets.DEPLOY_SSH_PRIVATE_KEY", str(secured))
                    elif job.get("uses") == "./.github/workflows/direct-ansible.yml":
                        self.assertIn(path.stem, ("infrastructure", "create-release"))
                        if name == "settle":
                            self.assertIn("needs.configure.result == 'success'", job["if"])
                        self.assertEqual(job["with"]["caller"], path.stem)
                        self.assertNotIn("secrets.", str(job["with"]))
                    elif (path.stem, name) == ("create-release", "publish"):
                        self.assertEqual(job["uses"], "./.github/workflows/publish-release.yml")
                        self.assertIn("needs.confirmed.result == 'success'", job["if"])
                        self.assertNotIn("secrets.", str(job["with"]))
                    elif path.stem != "direct-ansible":
                        self.assertNotIn("WIREGUARD_PRIVATE_KEY", str(job))
                        self.assertNotIn("DEPLOY_SSH_PRIVATE_KEY", str(job))
        self.assertEqual(found, {("install", "install"), ("create-release", "deploy"),
                                 ("publish-release", "proof"), ("publish-release", "finalize"),
                                 ("rollback", "apply"), ("release-status", "status"),
                                 ("schema-approval", "schema")})
