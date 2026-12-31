"""Короткоживущее подтверждение конкретной операции защищённым заданием Actions."""
import hashlib
import json
from datetime import datetime
import re
import time
from urllib.request import urlopen

ISSUER = "https://token.actions.githubusercontent.com"


def audience(command):
    fields = {k: v for k, v in command.items() if k not in ("token", "oidc")}
    return "urn:imageboard:" + hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def credential_scope(scope, command, workflow):
    if "permit" not in command:
        return scope
    if workflow != "create-release":
        raise ValueError("Разрешение только на Create Release")
    permit = command["permit"]
    if scope == "infra-plan" and permit == "read" and command["operation"] == "observe":
        return "release-plan"
    if not re.fullmatch(r"[0-9]{10}:[a-f0-9]{64}", permit):
        raise ValueError("Неверная квитанция")
    expires, plan = permit.split(":")
    if not time.time() < int(expires) <= time.time() + 7200:
        raise ValueError("Истёк срок решения")
    if scope == "infra-apply" and plan == command.get("plan"):
        return "release-apply"
    if scope == "staging" and command["operation"] in ("promote", "proof", "finalize"):
        return "release-staging"
    raise ValueError("Область разрешения не совпадает")


def combined(candidate, plan):
    return hashlib.sha256(("staging:" + candidate + ":" + plan).encode()).hexdigest()


def latest_jobs(batch, name):
    # Re-run failed jobs не выполняет заново успешное подтверждение.
    # Не путать отсутствие задания в текущей попытке и его явный отказ.
    matching = [row for row in batch["jobs"] if row["name"] == name]
    attempt = max((row.get("run_attempt", 1) for row in matching), default=0)
    return [row for row in matching if row.get("run_attempt", 1) == attempt]


def deadline(batch, run, sha, candidate, plan, now):
    name = "release-approved-" + combined(candidate, plan)
    jobs = latest_jobs(batch, name)
    if (batch["total_count"] != len(batch["jobs"]) or len(jobs) != 1
            or jobs[0]["run_id"] != int(run) or jobs[0]["head_sha"] != sha
            or jobs[0]["conclusion"] != "success"):
        raise ValueError("Нет подтверждения общего плана. Откройте Create Release")
    start = int(datetime.fromisoformat(jobs[0]["completed_at"].replace("Z", "+00:00")).timestamp())
    if not start <= now < start + 7200:
        raise ValueError("Истёк срок решения. Сверьте Release Status до нового запуска")
    return start + 7200


def check_permission(command):
    if "permit" not in command or command["operation"] not in ("lock", "grant", "promote", "proof", "finalize"):
        return
    expires, plan = command["permit"].split(":")
    run = command["run"]
    with urlopen(f"https://api.github.com/repos/sirkor1/ImageBoard/actions/runs/{run}/jobs?filter=all&per_page=100",
                 timeout=15) as result:
        expires_at = deadline(json.load(result), run, command["sha"], command.get("candidate") or command["checksum"],
                              plan, time.time())
    if expires_at != int(expires):
        raise ValueError("Изменился срок подтверждения")


def verify(token, key, scope, command, workflow):
    import jwt

    expected = dict(repository="sirkor1/ImageBoard", repository_id="1511668061",
                    workflow_ref=f"sirkor1/ImageBoard/.github/workflows/{workflow}.yml@refs/heads/main",
                    environment=credential_scope(scope, command, workflow), runner_environment="github-hosted", event_name="workflow_dispatch",
                    run_id=command["run"], run_attempt=command["attempt"], ref="refs/heads/main",
                    sha=command["sha"], workflow_sha=command["sha"])
    claims = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER, audience=audience(command),
                        options={"require": ["exp", "iat", "nbf", "aud", "iss"]})
    called = None
    if scope in ("infra-plan", "infra-apply") and command.get("node"):
        called = "direct-ansible"
    elif workflow == "create-release" and command.get("operation") in ("proof", "finalize"):
        called = "publish-release"
    if called or "job_workflow_ref" in claims or "job_workflow_sha" in claims:
        expected["job_workflow_ref"] = f"sirkor1/ImageBoard/.github/workflows/{called or workflow}.yml@refs/heads/main"
        expected["job_workflow_sha"] = command["sha"]
    if any(claims.get(k) != v for k, v in expected.items()):
        raise ValueError("Неверное задание GitHub Actions")


def authenticate(scope, command, workflow):
    import jwt

    token = command["oidc"]
    provider = jwt.PyJWKClient(ISSUER + "/.well-known/jwks")
    key = provider.get_signing_key_from_jwt(token)
    verify(token, key.key, scope, command, workflow)
    check_permission(command)
