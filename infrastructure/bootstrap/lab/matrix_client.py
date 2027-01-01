"""Обвязка одноразового рабочего места. Входы и команда поступают из штатного Start.ps1."""
import base64
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sys
from unittest.mock import patch

import run
import first_access
import recovery
import replace
import restore_db
from lab import acceptance
from lab.build_source import Source
from lab.boot import LAB, KEYS, command
from lab.matrix import clean
from lab.replacement import github, denied
from lab.services import prepare_images
from operations import Blocked
from promotion import Promotion, WORKFLOW, ROOT

FIXTURES = Path("/fixtures")


def main():
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    assert not command("ip", "route", "show", "default")
    assert socket.gethostbyname("lab.invalid") == "192.0.2.10"
    case = sys.argv.pop(1)
    shutil.copytree(FIXTURES / "external", LAB)
    (LAB / "gate").symlink_to(FIXTURES / "gate")
    (KEYS / "release").chmod(0o600)
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    path = FIXTURES / "github.json"
    source = Source.load(path)
    acceptance.SHA = source.run["head_sha"]

    def request(route, method="GET", body=None, upload=False):
        if route == replace.GATE or route.startswith("actions/runs?"):
            return github(route, method, body)
        if route == "actions/variables/IMAGEBOARD_DEPLOY_ENABLED":
            return {"value": "true"}
        if route == WORKFLOW:
            return {"state": "active"}
        workflow = ".github/workflows/create-release.yml"
        if route == f"contents/{workflow}?ref={acceptance.SHA}":
            return {"content": base64.b64encode((ROOT / workflow).read_bytes()).decode()}
        if route.startswith("environments/"):
            if route.endswith("/deployment-branch-policies"):
                return dict(total_count=1, branch_policies=[dict(type="branch", name="main")])
            return dict(can_admins_bypass=False, deployment_branch_policy=dict(custom_branch_policies=True),
                        protection_rules=[dict(type="required_reviewers", reviewers=[dict(type="User", reviewer=dict(id=192714948))])] if route == "environments/approval" else [])
        result = source.request(route, method, body, upload)
        if method != "GET":
            source.save(path)
        return result

    apply = first_access.Machine.apply_role
    restore = restore_db.restore
    approvals = []
    output = io.StringIO()

    def offline(machine, phase, **options):
        apply(machine, phase, **options)
        print(machine.name, phase, "OK", file=sys.stderr, flush=True)
        if phase == "bootstrap":
            prepare_images(machine)
        if case == "access-cut" and phase == "confirm":
            raise Blocked("lab_access_cut")

    def after_commit(*args):
        assert case == "data-cut", "Повторный pg_restore"
        restore(*args)
        raise Blocked("lab_commit_cut")

    def consent(_):
        report = json.loads(next(line for line in reversed(output.getvalue().splitlines())
                                 if line.startswith("{")))
        expected = "postgres-api" if "--rotate" in sys.argv else "demo"
        assert report["target"] == (sys.argv[sys.argv.index("--node") + 1] if "--node" in sys.argv else expected)
        assert "--plan-only" not in sys.argv and case not in ("repeat", "rotate-repeat")
        approvals.append(report["stage"])
        if report["stage"] == "enable_writes":
            probe = replace.read_state(run.STATE / "recovery.json")["probe"]
            recovery.check_probe("lab.invalid", probe)
            restore_db.check_fresh("lab.invalid", probe, run.read_yaml(run.INPUT / "replace.yml"))
            denied(lambda: recovery.request("lab.invalid", "posts", probe["cookie"],
                                            dict(communityId=None, text="Пока запись закрыта")),
                   "continuity:posts")
        return report["fingerprint"][:12]

    with patch.object(Promotion, "request", side_effect=request), \
            patch.object(Promotion, "download", side_effect=source.files.__getitem__), \
            patch.object(Promotion, "dispatch", side_effect=acceptance.deliver) as dispatch, \
            patch.object(first_access.Machine, "apply_role", offline), \
            patch.object(restore_db, "restore", side_effect=after_commit) as load, \
            patch("builtins.input", side_effect=consent), redirect_stdout(output):
        code = run.main()
    report = clean(json.loads(output.getvalue().splitlines()[-1]))
    if report["result"] != "blocked":
        if case == "before":
            expected = {"demo": ["APP-01", "DB-01", "MON-01"], "APP-01": ["APP-01", "MON-01:pin_recovery"],
                        "DB-01": ["APP-01:hold_api", "DB-01:restore", "MON-01:source_key", "APP-01:resume_api"],
                        "MON-01": ["MON-01", "DB-01:receiver_key", "APP-01:pin_recovery"]}
            assert report["changes"] == expected[report["target"]]
        if case == "install":
            assert report["changes"] == ["DB-01", "MON-01"]
            assert report["backup"] == "awaiting_first_night"
            published = Source.load(path)
            actual = published.api().bundle(report["version"])[0]
            assert actual["sha"] == acceptance.SHA and actual["build"]["id"] == source.run["id"]
            assert len(published.releases) == 1
        if case == "repeat":
            assert not source.writes
        if case == "apply" and report["target"] == "MON-01":
            assert report["archives"] == 1 and report["backup"] == "present"
    report.update(approvals=approvals, dispatches=dispatch.call_count, restores=load.call_count)
    print(json.dumps(report), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
