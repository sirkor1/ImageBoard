"""Статус verify уже обязателен для main. Любой пропущенный этап должен его остановить."""
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]


class GateTests(unittest.TestCase):
    def test_require_exact_results(self):
        required = ("verify", "sql", "docs", "web", "infrastructure", "images")
        ok = {k: {"result": "success"} for k in required}
        script = ROOT / "scripts/release/pr_gate.py"
        for name in (*required, None):
            cases = [None, "skipped", "failure", "cancelled"] if name else ["success"]
            for result in cases:
                data = ok.copy()
                if name:
                    if result:
                        data[name] = dict(result=result)
                    else:
                        del data[name]
                proc = subprocess.run(["python3", "-B", script], input=json.dumps(data), text=True, capture_output=True)
                self.assertEqual(proc.returncode, 1 if name else 0, (name, result))

    def test_required_name_covers_builds_migrator_and_roles_without_pr_secrets(self):
        content = (ROOT / ".github/workflows/imageboard-ci.yml").read_text()
        self.assertIn("  pull_request:\n  workflow_call:", content)
        self.assertIn("  required:\n    name: verify\n", content)
        self.assertIn("needs: [verify, sql, docs, web, infrastructure, images]", content)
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
