"""Проверка доступа к защищённым окружениям по графу заданий."""
from pathlib import Path
import unittest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"


class Workflows(unittest.TestCase):
    def test_direct_plan_and_apply_isolated_before_release(self):
        def jobs(name):
            return yaml.load((WORKFLOWS / (name + ".yml")).read_text(), Loader=yaml.BaseLoader)["jobs"]
        direct = jobs("direct-ansible")
        self.assertEqual(set(direct), {"plan", "apply"})
        for name, job in direct.items():
            self.assertEqual(job["environment"], "infra-" + name)
            self.assertEqual(job["permissions"], {"contents": "read", "id-token": "write"})
            for condition in ("workflow_dispatch", "refs/heads/main", "IMAGEBOARD_APPROVED_CHANGE"):
                self.assertIn(condition, job["if"])
            self.assertNotIn("ib_infra", str(job))
            self.assertIn("secrets.INFRA_CONNECTIONS", str(job))
        self.assertIn("needs.plan.outputs.changed", direct["apply"]["if"])
        self.assertIn("needs.plan.outputs.fingerprint", str(direct["apply"]["steps"]))
        self.assertNotIn("needs.plan", str(direct["plan"]))
        for name in ("infrastructure", "create-release"):
            job = jobs(name)["configure"]
            self.assertEqual(job["uses"], "./.github/workflows/direct-ansible.yml")
            self.assertNotIn("secrets", job)
        deploy = jobs("create-release")["deploy"]
        self.assertIn("configure", deploy["needs"])
        self.assertIn("needs.configure.outputs.verified", deploy["if"])

    def test_environment_checked_before_opening_tunnel_even_for_probe(self):
        path = WORKFLOWS.parent / "actions/wireguard/action.yml"
        steps = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["runs"]["steps"]
        first = steps[0]
        self.assertEqual(first.get("env"), {"SCOPE": "${{ inputs.scope }}"})
        self.assertEqual(first["run"].strip(),
                         'python3 -B scripts/release/check_environments.py --scope "$SCOPE"')
        self.assertNotIn("continue-on-error", first)
        self.assertNotIn("if", first)

    def test_install_never_reserves_a_version_or_receives_write_permissions(self):
        path = WORKFLOWS / "create-release.yml"
        jobs = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["jobs"]
        self.assertIn("inputs.install_id == ''", jobs["plan"]["if"])
        self.assertIn("inputs.install_id != ''", jobs["install"]["if"])
        self.assertEqual(jobs["install"]["environment"], "staging")
        self.assertEqual(jobs["install"]["permissions"], {"contents": "read", "id-token": "write"})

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
                        self.assertIn("refs/heads/main", job["if"])
                        self.assertIn("workflow_dispatch", job["if"])
                        self.assertIn("IMAGEBOARD_APPROVED_CHANGE", job["if"])
                        self.assertEqual(len(secured), 1)
                        if name != "probe":
                            self.assertEqual(job["permissions"]["id-token"], "write")
                        self.assertIn("secrets.WIREGUARD_PRIVATE_KEY", str(secured))
                        self.assertIn("secrets.DEPLOY_SSH_PRIVATE_KEY", str(secured))
                    elif path.stem != "direct-ansible":
                        self.assertNotIn("WIREGUARD_PRIVATE_KEY", str(job))
                        self.assertNotIn("DEPLOY_SSH_PRIVATE_KEY", str(job))
        self.assertEqual(found, {("create-release", "install"), ("create-release", "deploy"), ("publish-release", "apply"),
                                 ("rollback", "apply"), ("infrastructure", "control"),
                                 ("check-access", "probe")})
