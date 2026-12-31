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
        return scope
    if not re.fullmatch(r"[0-9]{10}:[a-f0-9]{64}", permit):
        raise ValueError("Неверная квитанция")
    expires, plan = permit.split(":")
    if not time.time() < int(expires) <= time.time() + 7200:
        raise ValueError("Истёк срок решения")
    if scope == "infra-apply" and plan == command.get("plan"):
        return scope
    if scope == "staging" and command["operation"] in ("promote", "proof", "finalize"):
        return scope
    raise ValueError("Область разрешения не совпадает")


def combined(candidate, plan):
    return hashlib.sha256(("staging:" + candidate + ":" + plan).encode()).hexdigest()


def latest_jobs(batch, name):
    # Re-run failed jobs не выполняет заново успешное подтверждение.
    # Не путать отсутствие задания в текущей попытке и его явный отказ.
    matching = [row for row in batch["jobs"] if row["name"] == name]
    attempt = max((row.get("run_attempt", 1) for row in matching), default=0)
    return [row for row in matching if row.get("run_attempt", 1) == attempt]


def configuration_confirmed(read, run, checksum):
    batch = read(f"actions/runs/{run}/jobs?filter=all&per_page=100")
    jobs = latest_jobs(batch, "configuration-confirmed-" + checksum)
    return (batch["total_count"] == len(batch["jobs"]) and len(jobs) == 1
            and jobs[0]["run_id"] == int(run) and jobs[0]["conclusion"] == "success")


def deadline(batch, run, sha, candidate, plan, now):
    return job_deadline(batch, run, sha, "release-approved-" + combined(candidate, plan), now)


class ApprovalExpired(ValueError):
    """Решение найдено и соответствует плану, но его срок закончился."""


def job_deadline(batch, run, sha, name, now):
    jobs = latest_jobs(batch, name)
    if (batch["total_count"] != len(batch["jobs"]) or len(jobs) != 1
            or jobs[0]["run_id"] != int(run) or jobs[0]["head_sha"] != sha
            or jobs[0]["conclusion"] != "success"):
        raise ValueError("Нет подтверждения общего плана. Откройте Create Release")
    start = int(datetime.fromisoformat(jobs[0]["completed_at"].replace("Z", "+00:00")).timestamp())
    if start > now:
        raise ValueError("Время подтверждения ещё не наступило")
    if now >= start + 7200:
        raise ApprovalExpired("Истёк срок решения. Сверьте Release Status до нового запуска")
    return start + 7200


def decision_name(command, workflow):
    """Точное имя задания approval для изменяющей команды из данного запуска."""
    op = command["operation"]
    if op in ("status", "observe", "targets", "loki", "nginx"):
        return None
    if op == "install" and workflow == "create-release":
        return "install-approved-" + command["request"]
    if op in ("lock", "grant", "agent", "promote", "proof", "finalize") and workflow == "create-release":
        permit = command.get("permit", "")
        if not re.fullmatch(r"[0-9]{10}:[a-f0-9]{64}", permit):
            raise ValueError("Нет разрешения на выпуск")
        plan = permit.split(":")[1]
        if op in ("lock", "grant", "agent") and command.get("plan") != plan:
            raise ValueError("План инфраструктуры изменился")
        return "release-approved-" + combined(command.get("candidate") or command["checksum"], plan)
    if workflow == "infrastructure":
        if op in ("lock", "grant", "agent"):
            return "infra-approved-" + command["plan"]
        if op == "infrastructure":
            if not command["plan"]:
                return None
            return "control-approved-" + "-".join(command[k] for k in ("target", "role", "action", "plan"))
    if op in ("proof", "finalize") and workflow == "publish-release":
        return "publish-approved-" + command["version"]
    if op == "rollback" and workflow == "rollback":
        return "rollback-approved-" + command["version"] + "-" + command.get("failed_run", "0")
    if op == "schema" and workflow == "schema-approval":
        return "schema-approved-" + "-".join(command[k] for k in ("action", "version", "checksum"))
    raise ValueError("Операция без правила подтверждения")


def check_active_run(command, workflow, run):
    expected = dict(id=int(command["run"]), head_sha=command["sha"], head_branch="main", event="workflow_dispatch",
                    path=".github/workflows/" + workflow + ".yml",
                    run_attempt=int(command["attempt"]), status="in_progress")
    if any(run.get(k) != value for k, value in expected.items()):
        raise ValueError("Нет действующего запуска из main")


def check_permission(command, workflow):
    name = decision_name(command, workflow)
    if name is None:
        return None
    run = command["run"]
    path = f"https://api.github.com/repos/sirkor1/ImageBoard/actions/runs/{run}"
    # Запросы к node_access и first_install не проходят через remote.dispatch.
    if command["operation"] in ("lock", "grant", "agent", "install"):
        with urlopen(path, timeout=15) as result:
            check_active_run(command, workflow, json.load(result))
    with urlopen(path + "/jobs?filter=all&per_page=100", timeout=15) as result:
        expires_at = job_deadline(json.load(result), run, command["sha"], name, time.time())
    if "permit" in command and expires_at != int(command["permit"].split(":")[0]):
        raise ValueError("Изменился срок подтверждения")
    return expires_at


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
    return check_permission(command, workflow)
