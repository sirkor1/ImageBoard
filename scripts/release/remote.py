"""Ограниченная команда OpenSSH на APP-01. Доверяем ключу и его области, а не параметрам клиента."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

from candidate import PREFIX, VERSION
from deploy import locked, prepare, release, request_path
from images import validate
from identity import OWNER_ID, authenticate, check_active_run, configuration_confirmed, credential_scope
from publish import GitHub, complete, published, verified
from rollback import rollback
from revision import checked_catalog
from schema import InvalidEvidence, MaintenanceRequired, WaitingForReview, digest, read, request, review, save

REPO = "sirkor1/ImageBoard"
REGISTRY = "ghcr.io/" + REPO.lower()
ROOT = Path("/srv/imageboard")
INSTALLED = Path(__file__).resolve().parents[2]
WORKFLOWS = dict(promote="create-release", deploy="create-release", publish="publish-release", status="release-status",
                 rollback="rollback", infrastructure="infrastructure", schema="schema-approval")
HEX = r"[0-9a-f]{64}"


def parse(scope, command, stream):
    raw = stream.read(65537)
    if command != "imageboard" or len(raw) > 65536:
        raise ValueError("Недопустимая команда")
    msg = json.loads(raw)
    if not isinstance(msg, dict) or any(not isinstance(v, str) for v in msg.values()):
        raise ValueError("Недопустимый запрос")
    op = msg.get("operation")
    number = r"[1-9][0-9]{0,19}"
    fields = dict(operation=r"[a-z]+", run=number, attempt=number, sha=r"[a-f0-9]{40}",
                  oidc=r"[a-zA-Z0-9_.-]{1,32768}")
    if scope == "staging" and op == "status":
        fields.update(target="staging", query=number)
    elif scope == "staging" and op == "schema":
        fields.update(target=scope, action="hold|approve|cancel|reconcile", version=VERSION, checksum=HEX,
                      report=r"[a-zA-Z0-9+/]{1,4096}={0,2}" if msg.get("action") in ("approve", "reconcile") else "")
    elif scope == "staging" and op == "promote":
        fields.update(target=scope, checksum=HEX, plan=r"[a-zA-Z0-9+/]{1,54000}={0,2}")
    elif scope == "staging" and op in ("proof", "finalize"):
        fields.update(target=scope, caller="create-release|publish-release", version=VERSION,
                      checksum=HEX if op == "finalize" or msg.get("caller") == "create-release" else "")
    elif scope in ("infra-plan", "infra-apply") and op == "infrastructure":
        fields.update(role="application|database|monitoring", target="demo|load-test",
                      action="address|bootstrap|restrict|maintain|database|application|monitoring|backup",
                      plan=HEX if scope == "infra-apply" else "")
    elif scope in ("staging", "production") and op in ("deploy", "publish", "rollback"):
        fields["target"] = scope
        if op in ("deploy", "publish"):
            fields["token"] = r"[a-zA-Z0-9_.-]{1,4096}"
        if op == "deploy":
            fields.update(checksum=HEX, artifact="candidate-" + re.escape(msg.get("sha", "")) + "-" + number)
        else:
            fields["version"] = VERSION
            if op == "rollback" and scope == "staging" and "failed_run" in msg:
                fields["failed_run"] = number
    else:
        raise ValueError("Недопустимая область")
    if "permit" in msg and (op == "promote" or op in ("proof", "finalize") and msg.get("caller") == "create-release"):
        fields["permit"] = r"[0-9]{10}:[a-f0-9]{64}"
    if set(fields) != set(msg) or any(not re.fullmatch(p, msg[k], re.ASCII) for k, p in fields.items()):
        raise ValueError("Недопустимые параметры")
    return msg


def workflow(msg):
    return msg["caller"] if msg["operation"] in ("proof", "finalize") else WORKFLOWS[msg["operation"]]


def check_run(msg, run):
    check_active_run(msg, workflow(msg), run)


RELEASE_SCOPES = ("infra-plan", "approval", "infra-apply", "staging")


class PolicyError(ValueError):
    """Фиксированная причина без содержимого ответа GitHub."""


def check_policy(env, branches, *, worker=False):
    protections = env.get("protection_rules")
    if not isinstance(protections, list) or not all(
            isinstance(rule, dict) and isinstance(rule.get("type"), str) and rule["type"] for rule in protections):
        raise PolicyError("Неполный ответ о защите окружения")
    approvals = [rule.get("reviewers") for rule in protections if rule["type"] == "required_reviewers"]
    if worker and approvals:
        raise PolicyError("Повторное подтверждение вне approval")
    if not worker:
        match approvals:
            case [[{"type": "User", "reviewer": {"id": reviewer}}]] if reviewer == OWNER_ID:
                pass
            case _:
                raise PolicyError("Нужно обязательное подтверждение владельца")
    policy = env.get("deployment_branch_policy") or {}
    rules = branches["branch_policies"]
    if (env.get("can_admins_bypass") is not False
            or policy.get("custom_branch_policies") is not True
            or branches["total_count"] != 1 or len(rules) != 1
            or rules[0].get("type") != "branch" or rules[0].get("name") != "main"):
        raise PolicyError("Нужны запрет обхода и допуск только ветки main")


def public(path):
    with urlopen(f"https://api.github.com/repos/{REPO}/{path}", timeout=20) as reply:
        return json.load(reply)


def check_environment(scope):
    path = "environments/" + scope
    check_policy(public(path), public(path + "/deployment-branch-policies"),
                 worker=scope in RELEASE_SCOPES and scope != "approval")


def candidate(folder, msg, reviewed_schema):
    listing = ""
    for name in ("manifest.json", "notes.md"):
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2**20:
            raise ValueError("Недопустимый файл кандидата")
        listing += f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {name}\n"
    if hashlib.sha256(listing.encode()).hexdigest() != msg["checksum"]:
        raise ValueError("Изменён артефакт")
    data = read(folder / "manifest.json")
    validate(data, REGISTRY)
    if (data["sha"] != msg["sha"] or data["schema"] != reviewed_schema
            or not re.fullmatch(VERSION, data["version"], re.ASCII)
            or data["run"] != f"https://github.com/{REPO}/actions/runs/{msg['run']}"):
        raise ValueError("Кандидат другого запуска или каталога SQL")
    return data


def operation_lock(base, scope):
    root = base / ("staging" if scope.startswith("infra-") else scope)
    if not (root / "environment.lock").is_file():
        raise ValueError("Отсутствует общая блокировка")
    return locked(root)


def check_revision(required_sha=None):
    """На новой установке сверяем фактический комплект. Старый Git-каталог проверяем до перехода."""
    if re.fullmatch("[0-9a-f]{64}", INSTALLED.name):
        import bundle
        if (required_sha is not None or INSTALLED.parent != bundle.BASE or
                bundle.current(bundle.BASE) != INSTALLED.name or (bundle.BASE / ".pending").exists()):
            raise ValueError("Неактивная ревизия команды выпуска")
        return
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=15).strip()
    if (not re.fullmatch("[a-f0-9]{40}", head) or INSTALLED != Path("/opt/imageboard") / head
            or (required_sha is not None and head != required_sha)
            or subprocess.check_output(
                ["git", "--no-optional-locks", "status", "--porcelain"], text=True, timeout=30)):
        raise ValueError("Неверная ревизия или изменённая установка APP")


def control(msg):
    # Установленный контроллер независимо сверяет git HEAD, параметры и план.
    env = dict(os.environ, GITHUB_REF="refs/heads/main", GITHUB_SHA=msg["sha"],
               TARGET=msg["target"], ROLE=msg["role"], OPERATION=msg["action"],
               PLAN=msg["plan"], APPROVED_CHANGE="DVP-138", ANSIBLE_HOST_KEY_CHECKING="True",
               ANSIBLE_NOCOLOR="1", ANSIBLE_STDOUT_CALLBACK="default",
               ANSIBLE_DISPLAY_OK_HOSTS="true", ANSIBLE_DISPLAY_SKIPPED_HOSTS="true",
               PATH="/srv/ib-control/venv/bin:/usr/bin:/bin")
    subprocess.run(["/srv/ib-control/venv/bin/python", "-B", "infrastructure/ansible/control.py"],
                   env=env, check=True, timeout=2600)


def status(root, query):
    """Запрос читает только существующие записи и никогда не возвращает текст журнала."""
    if not re.fullmatch(r"[1-9][0-9]{0,19}", query):
        raise ValueError("Неверный ID")
    run = f"https://github.com/{REPO}/actions/runs/{query}"
    state = root / "state"
    version, op, stage, result, action = "", "release", "absent", "unknown", "inspect_run"
    history = state / "events.jsonl"
    if history.exists():
        with history.open() as stream:
            for line in stream:
                event = json.loads(line)
                if event.get("run") != run:
                    continue
                op = event["operation"]
                version = event["target"]
                stage, result, action = "containers", "failed", "reconcile"
                if event["result"] == "verified":
                    stage, result, action = "verified", "verified", "none" if op == "rollback" else "publish"
    marker = state / "pending-release.json"
    active = read(marker) if marker.exists() else None
    if active and active["run"] == run:
        version = active["version"]
        stage = "attempt_failed" if result == "failed" else "applying"
        result, action = "pending", "retry_same"
    installed = state / "current.json"
    entry = read(installed) if installed.exists() else {}
    if entry.get("run") == run:
        version = entry["version"]
    if op not in ("rollback", "release") or (version and not re.fullmatch(VERSION, version, re.ASCII)):
        raise ValueError("Повреждён журнал выпуска")
    if version and op == "release":
        proof = state / "verified" / version / "verification.json"
        published = state / "published" / (version + ".json")
        if proof.exists() and read(proof)["result"] == "verified":
            stage, result, action = "publication_pending", "verified", "publish"
        if published.exists() and read(published)["run"] == run:
            stage, result, action = "published", "verified", "none"
        elif active and active["run"] == run and entry.get("build") and entry.get("run") == run and result == "verified":
            if not configuration_confirmed(public, query, active["plan"]):
                stage, result, action = "configuration_pending", "pending", "retry_confirmation"
    details = {}
    record = request_path(state, run)
    if record.exists() and read(record).get("recovery", {}).get("finished"):
        stage, result, action = "aborted", "failed", "new_release"
    if active:
        source = request_path(state, active["run"])
        recovery = read(source).get("recovery") if source.exists() else None
        if recovery and run in (active["run"], recovery["run"]):
            number = recovery["run"].removeprefix(f"https://github.com/{REPO}/actions/runs/")
            if not re.fullmatch(r"[1-9][0-9]{0,19}", number) or not re.fullmatch(VERSION, recovery["version"]):
                raise ValueError("Повреждена запись о возврате")
            if recovery["run"] == run:
                op, version = "rollback", recovery["version"]
            stage, result, action = "recovering", "pending", "retry_rollback"
            details["rollback_run"] = number
    challenge = state / "recovery-sync"
    if action == "none" and challenge.exists():
        token = read(challenge)
        ack = RECOVERY_ACK / "confirmed.json"
        if token.startswith(digest(query)[:32]) and (not ack.is_file() or read(ack) != token):
            stage, result, action = "recovery_copy_pending", "pending", "check_copy"
    pending = state / "schema-request.json"
    if pending.exists() and (job := read(pending))["manifest"]["run"] == run:
        version = job["manifest"]["version"]
        stage, result = "schema", "pending"
        action = "retry_same" if "report" in job else "approve" if "held" in job else "hold"
    if (state / "uncertain.json").exists():
        stage, result, action = "schema", "blocked", "review_schema"
    return dict(run=query, operation=op, version=version, stage=stage, result=result, next=action, **details)


RECOVERY_ACK = Path("/var/lib/imageboard-ack")


class RecoveryPending(ValueError):
    pass


def recovery_request(root, run):
    # Старые установки подключают подтверждения при принятии настройки владельцем.
    if not RECOVERY_ACK.is_dir():
        return None
    # Сохраняем формат 64 hex для отправителя. Повтор требует свежей квитанции.
    token = digest(run)[:32] + secrets.token_hex(16)
    save(root / "state/recovery-sync", token)
    return token


def wait_recovery(token, timeout=180):
    if token is None:
        return
    deadline = time.monotonic() + timeout
    receipt = RECOVERY_ACK / "confirmed.json"
    while True:
        if receipt.is_file() and read(receipt) == token:
            return
        if time.monotonic() >= deadline:
            raise RecoveryPending("Нет квитанции зашифрованной копии на MON")
        time.sleep(1)


def failure_code(error):
    if isinstance(error, MaintenanceRequired):
        return 18
    if isinstance(error, RecoveryPending):
        return 19
    if isinstance(error, WaitingForReview):
        return 16
    if isinstance(error, InvalidEvidence):
        return 17
    if isinstance(error, HTTPError):
        if error.code == 429 or (error.code == 403 and (
                error.headers.get("X-RateLimit-Remaining") == "0" or error.headers.get("Retry-After"))):
            return 13
        if error.code == 403:
            return 12
    if isinstance(error, BlockingIOError):
        return 15
    if isinstance(error, (TimeoutError, ConnectionError, URLError, subprocess.TimeoutExpired)):
        return 14
    if isinstance(error, PermissionError):
        return 11
    return 10


def promote(root, msg):
    plan = json.loads(base64.b64decode(msg["plan"], validate=True))
    data = plan["manifest"]
    validate(data, REGISTRY)
    build = data["build"]
    if (set(plan) != {"manifest", "notes"} or digest(plan) != msg["checksum"]
            or data["control"] != msg["sha"] or data["delivery"] != INSTALLED.name
            or not re.fullmatch(VERSION, data["version"], re.ASCII)
            or data["run"] != f"https://github.com/{REPO}/actions/runs/{msg['run']}"
            or build.get("migratorPlan") != 1
            or not all(type(build[k]) is int and build[k] > 0 for k in ("id", "attempt", "artifact"))):
        raise ValueError("Другой план выпуска")
    attempt = public(f"actions/runs/{build['id']}/attempts/{build['attempt']}")
    expected = dict(id=build["id"], run_attempt=build["attempt"], event="push", head_branch="main",
                    path=".github/workflows/build-candidate.yml", status="completed",
                    conclusion="success", head_sha=data["sha"])
    if (any(attempt.get(k) != v for k, v in expected.items())
            or attempt["head_repository"]["id"] != 1511668061
            or public("git/ref/heads/" + PREFIX + data["version"])["object"]["sha"] != data["sha"]
            or public("releases/latest")["tag_name"] != data["previousRelease"]):
        raise ValueError("Сборка, резерв или база выпуска изменились")
    sql = checked_catalog(data["sha"])
    if sql != data["schema"]:
        raise ValueError("Недопустимый переход схемы")
    record = request_path(root / "state", data["run"])
    if record.exists() and "recovery" in read(record):
        raise ValueError("Выпуск передан на возврат")
    switching = (root / "switch.json").exists()
    if switching:
        import traffic
        traffic.begin(root, data, data["run"])
        if not (root / "state/pending-release.json").is_file():
            raise ValueError("switch_conflict")
    request(root, data, msg["checksum"])
    if not switching and root == Path("/srv/imageboard/staging") and not (root / "state/schema-request.json").exists():
        import preview
        preview.admit(root, data, msg["checksum"])
        preview.consumers(root, data, paired=False, allow_missing=preview.accepted(root, data))
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        save(folder / "manifest.json", data)
        (folder / "notes.md").write_text(plan["notes"], encoding="utf-8")
        prepare(root, folder, data, REGISTRY, reviewed_schema=sql)
        (root / "state/schema-request.json").unlink(missing_ok=True)


def receipt(root, msg):
    version = msg["version"]
    folder, data = verified(root, version)
    notes = (folder / "notes.md").read_text(encoding="utf-8")
    checksum = digest(dict(manifest=data, notes=notes))
    if not data.get("build") or (msg["checksum"] and checksum != msg["checksum"]):
        raise ValueError("Нет согласованной сборки")
    proof = dict(environment="staging", result="verified", actualVersion=version, sha=data["sha"],
                 run=data["run"], schema=digest(data["schema"]), images=data["images"], plan=checksum)
    if msg["operation"] == "proof":
        return dict(manifest=data, notes=notes, proof=proof)
    result = public("releases/tags/" + version)
    assets = {asset["name"]: asset["digest"] for asset in result["assets"]}
    if (len(result["assets"]) != 2 or set(assets) != {"manifest.json", "verification.json"}
            or result["draft"] or result["prerelease"] or result["tag_name"] != version
            or public("git/ref/tags/" + version)["object"]["sha"] != data["sha"]):
        raise ValueError("Не подтверждена публикация")
    for name, value in (("manifest.json", data), ("verification.json", proof)):
        if assets[name] != "sha256:" + hashlib.sha256(json.dumps(value, indent=2).encode()).hexdigest():
            raise ValueError("Не подтверждены файлы публикации")
    token = recovery_request(root, data["run"].rsplit("/", 1)[-1])
    published(root, data)
    return token


def dispatch(scope, msg):
    with operation_lock(ROOT, scope):
        if msg["operation"] != "status" and Path("/etc/imageboard-release/rotation").exists():
            raise BlockingIOError("rotation_pending")
        # Общедоступные метаданные. Отказ API останавливает операцию до любых изменений.
        try:
            authenticate(scope, msg, workflow(msg))
        except (URLError, TimeoutError, ConnectionError):
            raise
        except Exception as exc:
            raise PermissionError("OIDC") from exc
        check_revision(msg["sha"] if msg["operation"] == "infrastructure" else None)
        check_environment(credential_scope(scope, msg, workflow(msg)))
        check_run(msg, public("actions/runs/" + msg["run"]))
        if msg["operation"] == "infrastructure":
            return control(msg)
        root = ROOT / scope
        if msg["operation"] == "status":
            return status(root, msg["query"])
        if msg["operation"] == "schema":
            return review(root, msg)
        if msg["operation"] == "promote":
            return promote(root, msg)
        if msg["operation"] == "proof":
            return receipt(root, msg)
        if msg["operation"] == "finalize":
            return receipt(root, msg)
        if msg["operation"] == "rollback":
            run = f"https://github.com/{REPO}/actions/runs/{msg['run']}"
            rollback(root, msg["version"], REGISTRY, run, failed_run=msg.get("failed_run"),
                     delivery=INSTALLED.name, github=public)
            return recovery_request(root, msg["run"])
        if re.fullmatch(HEX, INSTALLED.name):
            raise ValueError("Прежний протокол отключён")
        # Совместимость с прежним каталогом Git до перехода на роль application.
        api = GitHub(REPO, msg["token"])
        if msg["operation"] == "publish":
            return complete(root, msg["version"], api)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            subprocess.run(["gh", "run", "download", msg["run"], "-R", REPO,
                            "--name", msg["artifact"], "--dir", tmp], check=True, timeout=120,
                           env={"PATH": "/usr/bin:/bin", "HOME": tmp, "GH_TOKEN": api.token,
                                "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"})
            reviewed_schema = checked_catalog(msg["sha"])
            data = candidate(folder, msg, reviewed_schema)
            if api.ref("heads/" + PREFIX + data["version"]) != data["sha"]:
                raise ValueError("Не подтверждён резерв версии")
            release(root, folder, data, REGISTRY, api, reviewed_schema=reviewed_schema)


def main(scope):
    os.umask(0o077)
    os.chdir(INSTALLED)
    if os.getenv("SSH_ORIGINAL_COMMAND") == "imageboard-check":
        print("imageboard", scope)
        return
    msg = parse(scope, os.getenv("SSH_ORIGINAL_COMMAND"), sys.stdin.buffer)
    if msg["operation"] == "status":
        print(json.dumps(dispatch(scope, msg)))
        return
    # На публичный runner выдаём только план контроллера и исход, диагностику оставляем у оператора.
    if scope.startswith("infra-"):
        dispatch(scope, msg)
    else:
        log = ROOT / scope / "state/remote.log"
        response = os.dup(1) if msg["operation"] == "proof" else None
        with log.open("a", encoding="utf-8") as out:
            os.dup2(out.fileno(), 1)
            os.dup2(out.fileno(), 2)
            print("Запуск", msg["run"], msg["operation"], flush=True)
            result = dispatch(scope, msg)
            if msg["operation"] in ("finalize", "rollback"):
                # Обработчик копии берёт общую блокировку только после освобождения environment.lock.
                wait_recovery(result)
            if response is not None:
                with os.fdopen(response, "w") as stream:
                    print(json.dumps(result), file=stream)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        print("Операция отклонена:", type(exc).__name__, file=sys.stderr)
        sys.exit(failure_code(exc))
