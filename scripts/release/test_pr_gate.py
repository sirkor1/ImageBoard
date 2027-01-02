"""Статус verify уже обязателен для main. Любой пропущенный этап должен его остановить."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
GROUPS = ("verify", "sql", "docs", "web", "infrastructure", "images", "java")
SHA = "a" * 40


class GateTests(unittest.TestCase):
    def setUp(self):
        self.results = {}
        for name in GROUPS:
            key = "receipts" if name == "java" else "receipt"
            self.results[name] = {"result": "success", "outputs": {key: f"{name}:{SHA}:42:2"}}

    def check_gate(self, data, expected):
        proc = subprocess.run(
            [sys.executable, "-IB", ROOT / "scripts/release/pr_gate.py"],
            env=dict(os.environ, GITHUB_SHA=SHA, GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="2"),
            input=json.dumps(data), text=True, capture_output=True)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        self.assertNotIn("PRIVATE", proc.stdout + proc.stderr)

    def test_require_exact_results(self):
        for name in GROUPS:
            with self.subTest(missing=name):
                data = self.results.copy()
                del data[name]
                self.check_gate(data, 1)
            for result in ("skipped", "failure", "cancelled"):
                with self.subTest(group=name, result=result):
                    self.check_gate({**self.results, name: dict(self.results[name], result=result)}, 1)
        self.check_gate(dict(self.results, unexpected={"result": "success"}), 1)
        self.check_gate(self.results, 0)

    def test_require_evidence_of_the_checked_revision_and_run(self):
        for name in GROUPS:
            key = "receipts" if name == "java" else "receipt"
            for receipt in ("", "PRIVATE", f"{name}:{'b' * 40}:42:2", f"{name}:{SHA}:41:2",
                            f"other:{SHA}:42:2", f"{name}:{SHA}:42:3"):
                with self.subTest(group=name, receipt=receipt):
                    job = {"result": "success", "outputs": {key: receipt}}
                    self.check_gate({**self.results, name: job}, 1)

    def test_retry_can_reuse_a_success_of_the_same_run_and_revision(self):
        self.results["web"]["outputs"]["receipt"] = f"web:{SHA}:42:1"
        self.check_gate(self.results, 0)

    def test_required_name_covers_builds_migrator_and_roles_without_pr_secrets(self):
        content = (ROOT / ".github/workflows/imageboard-ci.yml").read_text()
        self.assertIn("  pull_request:\n  workflow_call:", content)
        self.assertIn("  required:\n    name: verify\n", content)
        self.assertIn("always()", content)
        self.assertIn("toJSON(needs)", content)
        self.assertIn("scripts/release/pr_gate.py", content)
        self.assertIn("./.github/actions/check-infrastructure", content)
        self.assertIn("go test -mod=readonly ./...", content)
        self.assertIn("for image in api web migrator", content)
        self.assertNotIn("secrets.", content)
        self.assertNotIn("packages: write", content)

    def test_sources_are_pinned(self):
        for file in (ROOT / ".github").rglob("*.yml"):
            for action in re.findall(r"(?m)^\s*(?:- )?uses: (\S+)", file.read_text()):
                if not action.startswith("./"):
                    self.assertRegex(action, r"^[^@]+@[a-f0-9]{40}$", str(file))
        for file in (ROOT / "infrastructure/release").glob("*.Dockerfile"):
            for base in re.findall(r"(?m)^FROM (\S+)", file.read_text()):
                if base != "scratch":
                    self.assertRegex(base, r"@sha256:[a-f0-9]{64}$")
        owners = (ROOT / ".github/CODEOWNERS").read_text()
        for path in ("/.github/", "/infrastructure/", "/scripts/release/", "/database/migrator/"):
            self.assertIn(path + " @sirkor1", owners)
