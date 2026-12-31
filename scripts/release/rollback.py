"""Возвращает только API и Web из архива успешных публикаций данного окружения."""
import hashlib
import json
import os
from pathlib import Path
import re
import time

import deploy
from candidate import VERSION, require_main
from images import validate
from identity import job_history
from schema import compatible, digest, read, save


def require(condition):
    if not condition:
        raise ValueError("Нет подтверждения безопасного возврата")


def cancel_verified(root, data, repository, run, request, recovery, github):
    """Вернуть прежнюю публикацию, если GitHub прервал выпуск после проверки APP."""
    state = root / "state"
    failed = request["run"]
    number = failed.rsplit("/", 1)[-1]
    folder = state / "verified" / request["version"]
    active = read(folder / "manifest.json")
    require(github and active.get("build") and active["run"] == failed and active["version"] == request["version"]
            and active == read(state / "attempt.json") and data == read(state / "previous.json")
            and request["plan"] == digest(dict(manifest=active, notes=(folder / "notes.md").read_text()))
            and active["previousRelease"] == github("releases/latest")["tag_name"])
    origin = github("actions/runs/" + number)
    require(origin["id"] == int(number) and origin["path"] == ".github/workflows/create-release.yml"
            and origin["event"] == "workflow_dispatch" and origin["head_branch"] == "main"
            and origin["head_sha"] == active["control"] and origin["status"] == "completed"
            and origin["conclusion"] in ("failure", "cancelled", "timed_out"))
    jobs = job_history(github, number, origin["run_attempt"])
    require(not any(
        job["name"] == "configuration-confirmed-" + request["plan"] and job["conclusion"] == "success"
        for job in jobs))
    previous = read(state / "current.json")
    if not recovery:
        require(previous == active and not (root / "switch.json").exists())
        proof = deploy.verified_attempt(state, dict(operation="release", run=failed, target=active["version"]))
        require(proof and proof == read(folder / "verification.json") and proof["source"] == data["version"])
        require(compatible(data["schema"], deploy.rollback_schema(root, active)))
        require({k: v["ref"] for k, v in deploy.actual(root, active).items()} ==
                {k: active["images"][k] for k in ("api", "web")})
        recovery = dict(version=data["version"], run=run)
        save(deploy.request_path(state, failed), dict(request, recovery=recovery))
    require(recovery["version"] == data["version"] and recovery["run"] == run and previous in (active, data))
    return perform(root, data, repository, run, failed_run=failed)


def recover(root, data, repository, run, failed_run, delivery, github):
    """Вызывающий держит environment.lock. Отзываем только конкретный неудачный запрос."""
    state = root / "state"
    require(root.name == "staging" and re.fullmatch(r"[1-9][0-9]{0,19}", failed_run))
    failed = f"https://github.com/sirkor1/ImageBoard/actions/runs/{failed_run}"
    require(run != failed and not (state / "uncertain.json").exists()
            and not (state / "schema-request.json").exists())
    version = data["version"]
    require(data.get("delivery") and delivery)
    if data["delivery"] != delivery:
        import bundle
        require(bundle.current(bundle.BASE) == delivery and
                bundle.installed_contract(bundle.BASE, data["delivery"]) == bundle.installed_contract(bundle.BASE, delivery))
    record = deploy.request_path(state, failed)
    require(record.is_file())
    request = read(record)
    recovery = request.pop("recovery", None)
    candidate = request["version"]
    require(request["run"] == failed and re.fullmatch(VERSION, candidate) and candidate != version
            and not (state / "published" / (candidate + ".json")).exists())
    pending = state / "pending-release.json"
    if pending.exists():
        require(read(pending) == request)
    else:
        require(recovery and recovery.get("finished"))

    verified = state / "verified" / candidate
    if verified.exists():
        require(verified.is_dir() and not verified.is_symlink())
        event = cancel_verified(root, data, repository, run, request, recovery, github)
        save(record, dict(request, recovery=dict(version=version, run=run, finished=event["finished"])))
        pending.unlink(missing_ok=True)
        return event
    require(not (root / "switch.json").exists() and read(state / "current.json") == data)
    # При потере связи после записи результата не повторяем замену и не дублируем событие.
    with (state / "events.jsonl").open(encoding="utf-8") as log:
        last = None
        for line in log:
            require(line.endswith("\n"))
            last = json.loads(line)
    require(last and last["environment"] == root.name)
    completed = (last["operation"] == "rollback" and last["result"] == "verified"
                 and last.get("failedRun") == failed and last["target"] == version)
    if recovery:
        require(recovery["version"] == version and recovery["run"] == run)
        if recovery.get("finished"):
            require(completed)
    if completed:
        require(recovery and last["run"] == run)
    else:
        require(last["operation"] == "release" and last["run"] == failed and last["result"] == "failed"
                and last["target"] == candidate and last["source"] == version)

    attempt_path = state / "attempt.json"
    attempt = read(attempt_path)
    validate(attempt, repository)
    if attempt["run"] == failed:
        require(attempt["version"] == candidate and attempt.get("delivery") == delivery
                and hashlib.sha256(attempt_path.read_bytes()).hexdigest() == request["inputs"]["manifest.json"])
    else:
        # Отказ до сохранения attempt. После прежнего отката здесь может быть чужая версия.
        # Подтверждаем только работающую исходную пару, не доверяя образам той попытки.
        require(completed or "before" not in last or attempt == data)
        attempt = data
    started = int(time.time())
    ids = deploy.preflight(root, data, repository, rollback=True)
    schema = deploy.rollback_schema(root, attempt)
    require(compatible(data["schema"], schema))
    before = deploy.actual(root, data)
    require(set(before) == {"api", "web"} and all(
        before[k]["ref"] in (data["images"][k], attempt["images"][k]) for k in before))
    running = all(before[k] == dict(ref=data["images"][k], id=ids[k], status="running") for k in before)
    # На демостенде незавершённое переключение продолжает только его владелец.
    # Прекращение запроса допустимо при подтверждённой исходной паре.
    require(running or (root != deploy.preview.ROOT and attempt["run"] == failed))
    if completed:
        require(running and deploy.confirm(root, data, ids) == last["actual"])
    else:
        if recovery is None:
            recovery = dict(version=version, run=run)
            # С этого момента исходный план нельзя возобновить даже при обрыве возврата.
            save(record, dict(request, recovery=recovery))
        if not running:
            deploy.replace(root, data)
        confirmed = deploy.confirm(root, data, ids)
        last = dict(environment=root.name, operation="rollback", run=run, failedRun=failed,
                    source=candidate, target=version, result="verified", actualVersion=version,
                    before=before, actual=confirmed, started=started, finished=int(time.time()))
        deploy.record_event(state, last)
    if not recovery.get("finished"):
        save(record, dict(request, recovery=dict(recovery, finished=last["finished"])))
    if pending.exists():
        pending.unlink()
    return last


def rollback(root, version, repository, run, *, failed_run=None, delivery=None, github=None):
    if failed_run is None:
        deploy.assert_idle(root)
    if not re.fullmatch(VERSION, version):
        raise ValueError("Недопустимая версия")
    data = read(root / "state/published" / (version + ".json"))
    if data["version"] != version:
        raise ValueError("Версия не совпадает с манифестом")
    if failed_run is not None:
        return recover(root, data, repository, run, failed_run, delivery, github)
    return perform(root, data, repository, run)


def perform(root, data, repository, run, *, failed_run=None):
    proof = deploy.verified_attempt(root / "state", dict(
        operation="rollback", target=data["version"], run=run, environment=root.name))
    if proof is not None:
        require(proof.get("failedRun") == failed_run and read(root / "state/current.json") == data)
        ids = deploy.preflight(root, data, repository, rollback=True)
        require(deploy.confirm(root, data, ids) == proof["actual"])
        return proof
    if (root / "switch.json").exists():
        import traffic
        traffic.begin(root, data, run)
    return deploy.deploy(root, data, repository, rollback_run=run, failed_run=failed_run)


if __name__ == "__main__":
    require_main(os.environ["GITHUB_REF"])
    target = os.environ["TARGET"]
    if target not in ("staging", "production"):
        raise ValueError("Неизвестное окружение")
    root = Path("/srv/imageboard") / target
    repo = os.environ["GITHUB_REPOSITORY"]
    run = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    with deploy.locked(root):
        rollback(root, os.environ["VERSION"], "ghcr.io/" + repo.lower(), run)
