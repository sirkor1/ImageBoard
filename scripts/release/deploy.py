"""Выполняется на узле APP-01. БД и мониторинг вне проекта."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import shutil
import tempfile
import time

from candidate import VERSION, require_main
from images import validate, verify
from postgres import CA_PATH, postgres_ca
import preview
from publish import complete
from schema import compatible, current, digest, migrate, read, save
from stand import wait_http


@contextmanager
def locked(root):
    with (root / "environment.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def api_connection(root):
    # Единственный адрес БД для API и мигратора. Пароль остаётся в отдельном файле.
    secret = (root / "api.env").read_text(encoding="utf-8").splitlines()
    if not secret or not re.fullmatch(r"PGPASSWORD=.+", secret[0]) or secret[1:] not in (
            [], ["PGUSER=imageboard_api_b"]):
        raise ValueError("Недопустимый профиль входа API")
    username = "imageboard_api_b" if len(secret) == 2 else "imageboard_api"
    lines = (root / "roles.env").read_text(encoding="utf-8").splitlines()
    candidates = [s for s in lines if s.startswith("IMAGEBOARD_DSN_BOOTSTRAP=")]
    pattern = (r"IMAGEBOARD_DSN_BOOTSTRAP=postgres://ib_bootstrap:[^@/?#]+@([a-zA-Z0-9.-]+)"
               r"(?::([0-9]+))?/([a-zA-Z0-9_]+)\?sslmode=(verify-full|disable)")
    match = re.fullmatch(pattern, candidates[0]) if len(candidates) == 1 else None
    if not match or (match[4] == "disable" and root.name in ("staging", "production")):
        raise ValueError("Недопустимый адрес БД или режим TLS")
    mode = "VerifyFull" if match[4] == "verify-full" else "Disable"
    return (f"Host={match[1]};Port={match[2] or 5432};Database={match[3]};"
            f"Username={username};SSL Mode={mode}")


def compose(root, data, *args, candidate=False, serving=False, **kwargs):
    config = read(root / "config.json")
    endpoint = "http://ib-telemetry:4318" if config.get("telemetry") is True else ""
    env = dict(os.environ, APP_OTLP_ENDPOINT=endpoint, API_CONNECTION=api_connection(root), APP_NETWORK=config["network"], KEY_VOLUME=config["keys"],
               API_ENV=str(root / "api.env"), WEB_PORT=str(config["webPort"]),
               API_PORT=str(config["apiPort"]), API_IMAGE=data["images"]["api"],
               WEB_IMAGE=data["images"]["web"], APP_REVISION=data.get("sha", ""))
    files = ["-f", "infrastructure/release/app.yml"]
    if config["project"] == "ib-demo-app":
        env["API_CONNECTION"] += f";Maximum Pool Size={preview.POOL}"
    if candidate:
        config["project"] = preview.PROJECT
        env.update(PREVIEW_SERVING="true" if serving else "false",
                   PREVIEW_API_CPUS=preview.api_cpus(serving, len(os.sched_getaffinity(0))),
                   APP_NETWORK=preview.PROJECT, API_PORT="19080", WEB_PORT="14000", PREVIEW_SHA=data["sha"])
        files.extend(["-f", "infrastructure/release/preview.yml"])
    ca = postgres_ca(root)
    if ca:
        files.extend(["-f", "infrastructure/release/postgres-ca.yml"])
        env["PG_CA_FILE"] = str(ca)
        env["API_CONNECTION"] += ";Root Certificate=" + CA_PATH
    return subprocess.run(["docker", "compose", "-p", config["project"], *files, *args],
                          check=True, env=env, timeout=180, text=True, **kwargs)


def actual(root, data):
    result = {}
    for service in ("api", "web"):
        container = compose(root, data, "ps", "-aq", service, capture_output=True).stdout.strip()
        if container:
            raw = subprocess.check_output(["docker", "inspect", "-f",
                "{{.Config.Image}} {{.Image}} {{.State.Status}}", container], text=True, timeout=10)
            ref, image, status = raw.strip().split()
            result[service] = dict(ref=ref, id=image, status=status)
    return result


def checked_config(root):
    config = read(root / "config.json")
    login = config["login"]
    # HTTP разрешён только на одноразовом локальном стенде.
    local = root.name not in ("staging", "production") and re.fullmatch(
        r"http://127\.0\.0\.1:[0-9]+/login", login)
    if not local and not re.fullmatch(r"https://(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]+(?::[0-9]+)?/login", login):
        raise ValueError("Проверьте внешний адрес входа HTTPS")
    return config


def preflight(root, data, repository, rollback=False):
    if not re.fullmatch(VERSION, data["version"]):
        raise ValueError("Недопустимая версия")
    validate(data, repository)
    config = checked_config(root)
    for kind, field in (("network", "network"), ("volume", "keys")):
        subprocess.run(["docker", kind, "inspect", config[field]], check=True,
                       stdout=subprocess.DEVNULL, timeout=15)
    compose(root, data, "config", "-q")
    services = ("api", "web") if rollback else ("api", "web", "migrator")
    return {k: verify(data["images"][k], data["sha"]) for k in services}


def replace(root, data):
    compose(root, data, "up", "-d", "--no-build", "--pull", "never", "--no-deps", "api", "web")


def replace_first(root, active, data, ids, reviewed_schema):
    """Разовая замена без параллельного запуска старого и нового пулов PostgreSQL."""
    from schema import release_plan
    previous = {k: preview.inspect("image", active["images"][k])["Id"] for k in ("api", "web")}
    confirm(root, active, previous)
    known, pending = release_plan(root, data["images"]["migrator"], data["schema"])
    labels = preview.inspect("image", ids["api"])["Config"]["Labels"]
    preview.check(not pending and known == reviewed_schema == active["schema"]
                  and labels.get("io.imageboard.switch") == labels.get("io.imageboard.preview") == "1",
                  "first_update_preflight")
    compose(root, active, "config", "-q")
    preview.consumers(root, active, paired=False)
    save(root / "state/previous.json", active)
    try:
        compose(root, active, "stop", "web", "api")
        replace(root, data)
        actual_pair = confirm(root, data, ids)
        preview.ensure()
        return actual_pair
    except Exception:
        replace(root, active)
        confirm(root, active, previous)
        raise


def install(root, data, *, reviewed_schema=None, initial=False, ids=None):
    state = root / "state"
    if (state / "current.json").exists() and not (root / "switch.json").exists():
        active = read(state / "current.json")
        # Повтор одного deploy может использовать результат configure прежней попытки.
        if root == preview.ROOT and not initial and not (state / "schema-request.json").exists():
            confirm(root, active, {k: preview.inspect("image", active["images"][k])["Id"] for k in ("api", "web")})
        save(state / "previous.json", active)
    migrate(root, data, reviewed_schema=reviewed_schema, first_install=initial)
    if (not initial and root == preview.ROOT and (state / "current.json").exists()
            and not (state / "schema-request.json").exists()):
        import traffic
        return traffic.switch(root, data, ids, data["run"])
    if root == preview.ROOT and not initial and (state / "current.json").exists():
        preview.consumers(root, data, paired=False, allow_missing=preview.accepted(root, data))
    replace(root, data)


def confirm(root, data, ids, *, finishing=None, restoring=False):
    config = checked_config(root)
    for route in ("live", "ready"):
        wait_http(f"http://127.0.0.1:{config['apiPort']}/health/{route}", healthy=True)
    wait_http(config["login"])
    observed = actual(root, data)
    for k in ("api", "web"):
        if observed.get(k) != dict(ref=data["images"][k], id=ids[k], status="running"):
            raise ValueError(f"Фактический образ {k} не совпадает с манифестом")
    if root == preview.ROOT:
        import traffic
        if (root / "switch.json").exists() and (not finishing or
                traffic.begin(root, data, finishing)["phase"] != "cleanup"):
            raise ValueError("switch_pending")
        if traffic.command("status") != "primary":
            raise ValueError("switch_pending")
        if preview.inspect("image", ids["api"])["Config"]["Labels"].get("io.imageboard.switch") == "1":
            # При замене APP журнал возвращён с MON до первого запроса к новой паре.
            if restoring or not (root / "state/current.json").exists():
                traffic.check_pair(root, data, ids)
            traffic.public(root, data, "primary")
    return observed


def record_event(state, event):
    with (state / "events.jsonl").open("a", encoding="utf-8") as log:
        print(json.dumps(event), file=log)
    print(json.dumps(event))


def rollback_schema(root, attempt):
    # После замены APP на узле может остаться только комплект выбранной версии.
    image = attempt["images"]["migrator"]
    verify(image, attempt["sha"])
    return current(root, image)


def deploy(root, data, repository, rollback_run=None, *, failed_run=None, reviewed_schema=None, initial=False):
    state = root / "state"
    previous = read(state / "current.json") if (state / "current.json").exists() else {}
    event = dict(environment=root.name, source=previous.get("version"), target=data["version"],
                 run=rollback_run or data["run"], result="failed",
                 operation="rollback" if rollback_run else "release", started=int(time.time()))
    print("Начало", event["operation"], root.name, event["source"], event["target"], flush=True)
    try:
        ids = preflight(root, data, repository, rollback=bool(rollback_run))
        event["before"] = actual(root, data)
        attempt = state / "attempt.json"
        if not previous and event["before"] and not attempt.exists():
            raise ValueError("Контейнеры без манифеста")
        if rollback_run:
            latest = read(attempt)
            validate(latest, repository)
            live_schema = rollback_schema(root, latest)
            if not compatible(data["schema"], live_schema):
                raise ValueError("Схема несовместима с выбранной версией")
            if root == preview.ROOT and (previous != data or (root / "switch.json").exists()):
                import traffic
                traffic.switch(root, data, ids, rollback_run)
            elif root != preview.ROOT:
                replace(root, data)
        else:
            save(attempt, data)
            if not initial and preview.cold_update(root, data):
                event["actual"] = replace_first(root, previous, data, ids, reviewed_schema)
            else:
                install(root, data, reviewed_schema=reviewed_schema, initial=initial, ids=ids)
        journal = root / "switch.json"
        if root == preview.ROOT and journal.exists():
            event["actual"] = confirm(root, data, ids, finishing=event["run"])
            save(state / "current.json", data)
            journal.unlink()
        else:
            if "actual" not in event:
                event["actual"] = confirm(root, data, ids)
            save(state / "current.json", data)
        event["result"] = "verified"
        event["actualVersion"] = data["version"]
        if rollback_run and failed_run:
            event.update(failedRun=failed_run, source=latest["version"])
    finally:
        if "actual" not in event:
            try:
                event["actual"] = actual(root, data)
            except Exception:
                event["actual"] = None
        event["finished"] = int(time.time())
        record_event(state, event)
    return event


def assert_idle(root):
    state = root / "state"
    if any((state / name).exists() for name in ("uncertain.json", "pending-release.json", "schema-request.json")):
        raise ValueError("Требуется завершить прежний выпуск или сверить схему")


def verified_attempt(state, identity):
    """До повторной установки исключаем уже зафиксированный успех и разрыв истории."""
    history = state / "events.jsonl"
    if not history.exists():
        return None
    success = None
    with history.open(encoding="utf-8") as log:
        for line in log:
            event = json.loads(line)
            if not isinstance(event, dict) or not line.endswith("\n") or success is not None:
                raise ValueError("Повреждён журнал выпуска")
            if event.get("run") != identity["run"]:
                continue
            if any(event.get(k) != v for k, v in identity.items()):
                raise ValueError("Журнал не соответствует выпуску")
            if event.get("result") == "verified":
                success = event
            elif event.get("result") != "failed":
                raise ValueError("Неизвестный результат выпуска")
    return success


def resume(root, data, ids, repository, reviewed_schema, *, verify_only=False):
    state = root / "state"
    started = int(time.time())
    identity = dict(environment=root.name, operation="release", run=data["run"], target=data["version"])
    success = verified_attempt(state, identity)
    observed = actual(root, data)
    running = all(observed.get(k) == dict(ref=data["images"][k], id=ids[k], status="running")
                  for k in ("api", "web"))
    if ((root / "switch.json").exists() or not running
            or current(root, data["images"]["migrator"]) != data["schema"]):
        if verify_only or success is not None:
            raise ValueError("Состояние изменилось после проверки")
        return deploy(root, data, repository, reviewed_schema=reviewed_schema)

    confirmed = confirm(root, data, ids)
    if success is not None:
        if (success.get("actualVersion") != data["version"] or success.get("actual") != confirmed
                or read(state / "current.json") != data):
            raise ValueError("Состояние изменилось после проверки")
        return success
    previous = state / "previous.json"
    proof = dict(identity, result="verified", source=read(previous)["version"] if previous.exists() else None,
                 actualVersion=data["version"], actual=confirmed, started=started, finished=int(time.time()))
    save(state / "current.json", data)
    record_event(state, proof)
    return proof


def request_path(state, run):
    return state / "requests" / (hashlib.sha256(run.encode()).hexdigest() + ".json")


def prepare(root, directory, data, repository, *, reviewed_schema=None):
    """Вызывающий держит environment.lock. Повтор сверяет тот же запрос и работающие сервисы."""
    state = root / "state"
    version = data["version"]
    if (not re.fullmatch(VERSION, version) or (state / "uncertain.json").exists()
            or read(directory / "manifest.json") != data):
        raise ValueError("Невозможно начать выпуск")
    pending = state / "pending-release.json"
    folder = state / "verified" / version
    inputs = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
              for name in ("manifest.json", "notes.md")}
    plan = digest(dict(manifest=data, notes=(directory / "notes.md").read_text(encoding="utf-8")))
    request = dict(run=data["run"], version=version, inputs=inputs, plan=plan)
    receipt = request_path(state, data["run"])
    if receipt.exists() and read(receipt) != request:
        raise ValueError("Параметры запуска уже зафиксированы")
    resumed = pending.exists()
    if resumed and read(pending) != request:
        raise ValueError("Другой незавершённый выпуск")
    if not resumed and not folder.exists():
        receipt.parent.mkdir(exist_ok=True)
        if not receipt.exists():
            save(receipt, request)
        save(pending, request)
    if resumed or folder.exists():
        ids = preflight(root, data, repository)
        if folder.exists():
            if (read(state / "current.json") != data or
                    any(hashlib.sha256((folder / k).read_bytes()).hexdigest() != v for k, v in inputs.items())
                    or current(root, data["images"]["migrator"]) != data["schema"]):
                raise ValueError("Состояние изменилось после проверки")
            confirm(root, data, ids)
            return read(folder / "verification.json")
        # Потеря ответа после Compose, но до сохранения квитанции.
        proof = resume(root, data, ids, repository, reviewed_schema)
    else:
        proof = deploy(root, data, repository, reviewed_schema=reviewed_schema)
    folder.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "ready"
        stage.mkdir()
        for name in inputs:
            shutil.copyfile(directory / name, stage / name)
        save(stage / "verification.json", proof)
        stage.rename(folder)
    return proof


def release(root, directory, data, repository, api=None, *, reviewed_schema=None):
    prepare(root, directory, data, repository, reviewed_schema=reviewed_schema)
    complete(root, data["version"], api)


def finish_install(root, data, repository, reviewed):
    state = root / "state"
    attempt, marker = state / "attempt.json", state / "initial.json"
    active = state / "current.json"
    if ((state / "uncertain.json").exists() or (active.exists() and read(active) != data)
            or (attempt.exists() and read(attempt) != data)):
        raise ValueError("Установка не совпадает с состоянием APP")
    if (state / "schema.json").exists():
        # После подтверждённого Up повторяем проверку той же пары без повторного DDL.
        if (not attempt.exists() or not marker.exists() or read(marker) != digest(reviewed)
                or data["schema"] != reviewed or current(root, data["images"]["migrator"]) != reviewed):
            raise ValueError("Не подтверждена исходная схема установки")
        ids = preflight(root, data, repository)
        actual_pair = actual(root, data)
        if any(row["ref"] != data["images"][name] or row["id"] != ids[name]
               for name, row in actual_pair.items()):
            raise ValueError("На APP уже есть другой выпуск")
        if not active.exists() and (len(actual_pair) != 2 or any(
                row["status"] != "running" for row in actual_pair.values())):
            replace(root, data)
        proof = resume(root, data, ids, repository, reviewed, verify_only=True)
    elif active.exists():
        raise ValueError("Нет схемы подтверждённого выпуска")
    else:
        proof = deploy(root, data, repository, reviewed_schema=reviewed, initial=True)
    save(state / "installation.json", proof)


def first_install(request=None):
    """Однократная поставка через тот же deploy, без назначения нового номера."""
    from identity import authenticate

    root = Path("/srv/imageboard/staging")
    repository = "ghcr.io/sirkor1/imageboard"
    data = read(Path("candidate/manifest.json"))
    reviewed = read(Path("infrastructure/release/migrations.json"))
    if data["schema"] != reviewed:
        raise ValueError("Каталог установки не совпадает с выбранным комплектом")
    if request is None:
        preflight(root, data, repository)
        return
    message = json.loads(sys.stdin.buffer.read(65537))
    if (set(message) != {"operation", "run", "sha", "attempt", "target", "request", "oidc"}
            or message["operation"] != "install" or message["target"] != "staging"
            or message["request"] != request or message["sha"] != read(Path("main.json"))):
        raise ValueError("Другой план установки")
    authenticate("staging", message, "create-release")
    with locked(root):
        finish_install(root, data, repository, reviewed)


if __name__ == "__main__" and sys.argv[1:] == ["--pull-install"]:
    first_install()
elif __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--install":
    first_install(sys.argv[2])
elif __name__ == "__main__":
    require_main(os.environ["GITHUB_REF"])
    target = sys.argv[1]
    if target not in ("staging", "production"):
        raise ValueError("Неизвестное окружение")
    root = Path("/srv/imageboard") / target
    with locked(root):
        data = read(Path("candidate/manifest.json"))
        if data["sha"] != os.environ["GITHUB_SHA"]:
            raise ValueError("Неверная ревизия кандидата")
        release(root, Path("candidate"), data, "ghcr.io/" + os.environ["GITHUB_REPOSITORY"].lower())
