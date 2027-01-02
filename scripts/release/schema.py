"""План, проверка и применение SQL. Файл состояния изменяется под блокировкой окружения."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
from datetime import datetime, timezone

from postgres import check_migration_tls, is_rehearsal, postgres_ca


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


ONLINE = {"read": "both", "write": "both", "retry": "reconcile"}


def sql_policy(sql, owner=None):
    """По умолчанию ничего не разрешаем. Распознаём ограниченную грамматику одного Up."""
    if re.search(r"(?im)^\s*--\s*\+goose\s+NO\s+TRANSACTION\b", sql):
        return "concurrent_index" if re.search(r"(?i)\bINDEX\s+CONCURRENTLY\b", sql) else "non_transactional"
    parts = re.split(r"(?m)^-- \+goose Down[ \t]*$", sql)
    if len(parts) > 2 or (len(parts) == 2 and re.search(r"(?i)--\s*\+goose", parts[1])):
        return "unknown"
    up = parts[0].strip()
    if up.startswith("-- +goose Up\n"):
        up = up.split("\n", 1)[1].strip()
    elif owner is not None:
        return "unknown"
    if not up.isascii():
        return "unknown"
    statement = " ".join(up.lower().split())
    identifier = r"[a-z_][a-z0-9_]{0,62}"
    prefix = re.escape(owner) + r"\." if owner else rf"(?:{identifier}\.)?"
    column = rf"{identifier} (?:int|integer|bigint|boolean|text|uuid|timestamptz)"
    if re.fullmatch(rf"create table {prefix}{identifier} *\( *{column}(?: *, *{column})* *\) *;", statement):
        return "create_table"
    if re.fullmatch(rf"alter table {prefix}{identifier} add column {column} *;", statement):
        return "add_nullable"
    if re.search(r"\bindex concurrently\b", statement):
        return "concurrent_index"
    if re.search(r"\bcreate (?:unique )?index\b", statement):
        return "blocking_index"
    if re.search(r"\b(update|insert|merge)\b", statement):
        return "backfill"
    if re.search(r"\b(rename|not null|drop|truncate|delete|alter column)\b", statement):
        return "contract"
    return "unknown"


def dangerous(sql):
    return sql_policy(sql) not in ("create_table", "add_nullable")


def migration(path, sql):
    phase = "bootstrap" if path.parts[0] == "database" else re.sub(
        r"(?<!^)(?=[A-Z])", "_", path.parts[2]).lower()
    version = path.name.split("_")[0]
    return f"{phase}/{version}", sql, hashlib.sha256(sql.encode()).hexdigest(), path.name


def sources():
    paths = [*Path("database/bootstrap").glob("*.sql"),
             *Path("src/Modules").glob("*/Persistence/Migrations/*.sql")]
    for path in sorted(paths):
        yield migration(path, path.read_text(encoding="utf-8"))


def catalog():
    return validate_catalog(read(Path("infrastructure/release/migrations.json")), sources())


def validate_catalog(reviews, entries, policies=None):
    if not isinstance(reviews, dict):
        raise ValueError("Нет реестра миграций SQL")
    result = {}
    for key, sql, checksum, filename in entries:
        record = reviews.get(key, {})
        risk = record.get("risk")
        kind = sql_policy(sql, key.split("/")[0])
        if policies is not None:
            policies[key] = kind
        if (key in result or record.get("hash") != checksum or record.get("file") != filename
                or risk not in ("initial", "expand", "breaking")
                or (risk == "expand" and (kind not in ("create_table", "add_nullable")
                                          or record.get("online") != ONLINE))
                or (risk == "initial" and key.split("/")[1] > "20261228033700")):
            raise ValueError(f"Неизвестный риск или изменённый SQL {key}")
        result[key] = record
    if not result or set(reviews) != set(result):
        raise ValueError("Неполный каталог SQL")
    return result


def compare(target, known, actual):
    if set(known) != set(actual) or len(actual) != len(known):
        raise ValueError("История goose расходится с журналом")
    verify_catalog(target, known)
    return sorted(set(target) - set(known))


def verify_catalog(target, known):
    for key in known:
        if target.get(key) != known[key]:
            raise ValueError(f"Изменена опубликованная миграция {key}")


def compatible(old, current):
    return bool(old) and all(current.get(k) == v for k, v in old.items()) and all(
        v["risk"] == "expand" for k, v in current.items() if k not in old)


def require_approval(proof, plan):
    if not proof or proof.get("plan") != plan or not proof.get("point") or not (
            proof.get("verified") is True and proof.get("approved") is True
            and datetime.fromisoformat(proof["expires"]) > datetime.now(timezone.utc)):
        raise ValueError("Нужны подтверждение и проверенная точка восстановления")


def migrator_command(root, image):
    check_migration_tls(root)
    env = dict(os.environ, APP_NETWORK=read(root / "config.json")["network"],
               MIGRATOR_ENV=str(root.resolve() / "roles.env"), MIGRATOR_IMAGE=image)
    command = ["docker", "compose", "-p", "ib-migrator", "-f", "infrastructure/release/migrator.yml"]
    ca = postgres_ca(root)
    if ca:
        env["PG_CA_FILE"] = str(ca)
        command.extend(["-f", "infrastructure/release/migrator-ca.yml"])
    return command, env


def migrator(root, image, mode):
    command, env = migrator_command(root, image)
    result = subprocess.run([*command, "run", "--rm", "--no-deps", "-T", "--pull", "never",
                             "migrator", "-phase", mode],
                            check=True, env=env, stdout=subprocess.PIPE, timeout=330)
    if mode in ("plan", "history", "inspect"):
        return json.loads(result.stdout)


def recorded(root):
    if (root / "state/uncertain.json").exists():
        raise ValueError("Нужна ручная сверка схемы после сбоя миграции")
    path = root / "state/schema.json"
    return read(path) if path.exists() else {}


def current(root, image):
    known = recorded(root)
    compare(known, known, migrator(root, image, "history"))
    return known


def release_plan(root, image, target):
    known = recorded(root)
    plan = migrator(root, image, "plan")
    if not isinstance(plan, dict) or set(plan) != {"applied", "pending"} or any(
            not isinstance(items, list) or not all(isinstance(k, str) for k in items) for items in plan.values()):
        raise ValueError("Некорректный план Migrator")
    compare(known, known, plan["applied"])
    verify_catalog(target, known)
    combined = plan["applied"] + plan["pending"]
    if len(combined) != len(target) or set(combined) != set(target):
        raise ValueError("План Migrator расходится с каталогом")
    return known, plan["pending"]


class WaitingForReview(ValueError):
    pass


class MaintenanceRequired(WaitingForReview):
    """Штатный выпуск запрещён, допуск на остановку не запрашивали."""


class InvalidEvidence(ValueError):
    pass


REVIEWER = Path("/etc/imageboard-release/review.pub")
ARCHIVE = re.compile(r"([0-9]{19})-([0-9a-f]{64})\.dump\.age")
DAY = 86400
TTL = 1800


def ensure(ok):
    if not ok:
        raise InvalidEvidence("Требуется полное доказательство восстановления")


def fingerprint(value):
    return (isinstance(value, dict) and set(value) == {"objects", "history", "data"}
            and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in value.values()))


def validate_report(job, proof, now):
    data = job["manifest"]
    fixed = dict(plan=job["plan"], environment="staging", version=data["version"],
                 source=digest(job["source"]), target=digest(data["schema"]))
    ensure(isinstance(proof, dict) and set(proof) == set(fixed) | {"before", "after", "archive", "issued", "expires"}
           and all(proof[k] == v for k, v in fixed.items()))
    archive = ARCHIVE.fullmatch(str(proof["archive"]))
    ensure(archive and fingerprint(proof["before"]) and fingerprint(proof["after"]))
    point = int(archive[1]) // 10**9
    issued, expires = proof["issued"], proof["expires"]
    ensure(type(issued) is type(expires) is int and job.get("held", 0) <= point <= issued <= now
           and now < expires <= issued + TTL and now < point + DAY)


def signed_bytes(proof):
    return b"imageboard/recovery/v1\n" + json.dumps(proof, sort_keys=True).encode()


def verified_report(job, report):
    from cryptography.hazmat.primitives.serialization import load_ssh_public_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        packet = base64.b64decode(report, validate=True)
        proof = json.loads(packet[64:])
        key = load_ssh_public_key(REVIEWER.read_bytes())
        ensure(isinstance(key, Ed25519PublicKey))
        key.verify(packet[:64], signed_bytes(proof))
        validate_report(job, proof, int(time.time()))
        return proof
    except Exception as exc:
        raise InvalidEvidence("Недействительный отчёт владельца") from exc


def match_state(root, job, proof, side, actual=None):
    data = job["manifest"]
    image = data["images"]["migrator"]
    expected = job["source"] if side == "before" else data["schema"]
    compare(expected, expected, migrator(root, image, "history") if actual is None else actual)
    ensure(migrator(root, image, "inspect") == proof[side])


def stopped(root):
    from deploy import actual
    live = read(root / "state/current.json")
    api = actual(root, live).get("api", {})
    ensure(api.get("status") == "exited" and api.get("ref") == live["images"]["api"])


def request(root, data, checksum):
    state = root / "state"
    if (state / "uncertain.json").exists():
        raise ValueError("Нужна сверка схемы")
    known = read(state / "schema.json")
    pending = compare(data["schema"], known, list(known))
    ensure(known and all(data["schema"][k]["risk"] in ("expand", "breaking") for k in pending))
    path = state / "schema-request.json"
    if path.exists():
        job = read(path)
        ensure(job["manifest"] == data and job["plan"] == checksum)
        if known == data["schema"] and (state / "pending-release.json").exists():
            return
        ensure(known == job["source"])
        if "report" not in job:
            raise WaitingForReview()
        verified_report(job, job["report"])
        return
    # Существующий допуск предыдущей версии выше доступен для отмены и сверки.
    if any(data["schema"][k]["risk"] != "expand" or data["schema"][k].get("online") != ONLINE
           for k in pending):
        raise MaintenanceRequired("Нужно отдельное обслуживание при работающей прежней версии")


def review(root, msg):
    from deploy import compose, confirm
    from images import verify

    state = root / "state"
    path = state / "schema-request.json"
    marker = state / "uncertain.json"
    action = msg["action"]
    ensure(root.name == "staging" and marker.exists() == (action == "reconcile"))
    job = read(marker if marker.exists() else path)
    data = job["manifest"]
    ensure(job["plan"] == msg["checksum"] and data["version"] == msg["version"]
           and not data["run"].endswith("/" + msg["run"]))
    if action == "reconcile":
        ensure(read(state / "attempt.json") == data and read(state / "pending-release.json")["plan"] == job["plan"])
        proof = verified_report(job, msg["report"])
        if "report" in job:
            stopped(root)
            ensure(job["approval"] != msg["run"] and proof["archive"] == job["archive"]
                   and proof["after"] == job["after"])
        actual = migrator(root, data["images"]["migrator"], "history")
        side = "after"
        if "report" not in job and set(actual) == set(job["source"]):
            # Откат одной или нескольких транзакций доказан только при полном совпадении
            # с исходным состоянием. Сверка не запускает SQL и не меняет резерв выпуска.
            source = job["source"]
            pending = compare(data["schema"], source, actual)
            ensure(source and pending and pending == sorted(job["pending"]) and read(state / "schema.json") == source
                   and all(data["schema"][k]["risk"] == "expand" and
                           data["schema"][k].get("online") == ONLINE for k in pending))
            side = "before"
        match_state(root, job, proof, side, actual)
        validate_report(job, proof, int(time.time()))
        dest = state / "reconciled"
        dest.mkdir(exist_ok=True)
        if side == "after":
            save(state / "schema.json", data["schema"])
        save(marker, dict(job, confirmed=msg["run"], reconciliation=msg["report"], observed=side))
        marker.replace(dest / (job["incident"] + ".json"))
        return
    ensure(read(state / "schema.json") == job["source"])
    live = read(state / "current.json")
    image = data["images"]["migrator"]
    if action == "cancel":
        ensure("consumed" not in job)
        if "hold" in job:
            ensure(current(root, image) == job["source"])
            compose(root, live, "start", "api")
            from images import inspect
            confirm(root, live, {k: inspect(live["images"][k])["Id"] for k in ("api", "web")})
        (state / "pending-release.json").unlink(missing_ok=True)
        path.unlink()
        return
    ensure("report" not in job)
    if action == "hold":
        ensure(REVIEWER.is_file())
        verify(image, data["sha"])
        ensure(current(root, image) == job["source"])
        if "held" in job:
            stopped(root)
            return
        # После потери ответа от Compose отмена должна проверить и запустить прежний API.
        save(path, dict(job, hold=msg["run"]))
        compose(root, live, "stop", "api")
        stopped(root)
        save(path, dict(job, held=int(time.time()) + 1, hold=msg["run"]))
        return
    ensure(action == "approve" and "held" in job and job["hold"] != msg["run"])
    stopped(root)
    proof = verified_report(job, msg["report"])
    match_state(root, job, proof, "before")
    validate_report(job, proof, int(time.time()))
    used = state / "approvals"
    used.mkdir(exist_ok=True)
    entry = dict(job, approval=msg["run"], report=msg["report"], archive=proof["archive"], after=proof["after"])
    with (used / (proof["archive"][20:84] + ".json")).open("x") as out:
        json.dump(entry, out)
    save(path, entry)


def migrate(root, data, *, reviewed_schema=None, first_install=False):
    rehearsal = is_rehearsal(root)
    image = data["images"]["migrator"]
    target = data["schema"]
    if target != (catalog() if reviewed_schema is None else reviewed_schema):
        raise ValueError("Каталог не соответствует кандидату")
    if first_install and "migratorPlan" not in data.get("build", {}):
        # Опубликованный до DVP-186 образ знает только history. На подтверждённой
        # пустой БД применяется весь утверждённый комплект, порядок задаёт сам goose.
        known = current(root, image)
        pending = list(target)
    else:
        known, pending = release_plan(root, image, target)
    if first_install and (known or (root / "state/current.json").exists()):
        raise ValueError("Для первой установки требуется пустая БД")
    if not pending:
        return
    plan = digest([root.name, data["sha"], target, pending])
    print("Migrate Up", plan, flush=True)
    print("Совместимость предыдущей схемы:", compatible(known, target) if known else "первая установка")
    for key in pending:
        print(key, target[key]["file"], target[key]["risk"], flush=True)
    # Исходные 30 файлов применяются только на проверенной пустой БД или при повторе
    # прерванной первой установки с тем же каталогом.
    state = root / "state"
    initial = state / "initial.json"
    if any(target[k]["risk"] == "initial" for k in pending):
        if known and (not initial.exists() or read(initial) != digest(target)):
            raise ValueError("Нужна сверка исходной схемы")
        if not known:
            save(initial, digest(target))
    marker = state / "uncertain.json"
    incident = dict(manifest=data, source=known, pending=pending, incident=secrets.token_hex(16), plan=plan)
    pending_release = state / "pending-release.json"
    if pending_release.exists():
        incident["plan"] = read(pending_release)["plan"]
    proof = None
    if not first_install and any(target[k]["risk"] == "breaking" for k in pending):
        if not rehearsal:
            path = state / "schema-request.json"
            ensure(root.name == "staging" and pending_release.exists() and path.exists())
            job = read(path)
            ensure(job["manifest"] == data and job["plan"] == incident["plan"] and job["source"] == known
                   and "report" in job and "consumed" not in job)
            stopped(root)
            proof = verified_report(job, job["report"])
            match_state(root, job, proof, "before")
            validate_report(job, proof, int(time.time()))
            incident.update(job, consumed=True)
        else:
            # Только локальная репетиция с одноразовыми синтетическими данными.
            fixture = root / "approval.json"
            require_approval(read(fixture) if fixture.exists() else None, plan)
    save(marker, incident)
    if proof:
        save(path, incident)
    try:
        migrator(root, image, "release")
    except subprocess.CalledProcessError as error:
        # Только Migrator до первого GRANT/Up сообщает эту пару. Таймаут, обрыв
        # Compose и любой неоднозначный ответ оставляют обязательную сверку.
        if error.returncode != 75 or error.stdout != b"IB_BACKUP_DEFERRED_V1\n":
            raise
        compare(known, known, migrator(root, image, "history"))
        if proof:
            save(path, job)
        marker.unlink()
        raise BlockingIOError("Окно копирования, повторите выпуск после выгрузки") from None
    if proof:
        match_state(root, incident, proof, "after")
    else:
        compare(target, target, migrator(root, image, "history"))
    save(state / "schema.json", target)
    marker.unlink()
