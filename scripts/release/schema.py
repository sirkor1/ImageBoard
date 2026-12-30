"""План, проверка и применение SQL. Файл состояния изменяется под блокировкой окружения."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from datetime import datetime, timezone

from postgres import CA_PATH, check_migration_tls, postgres_ca


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def dangerous(sql):
    up = sql.split("-- +goose Down", 1)[0]
    return bool(re.search(r"\b(drop|truncate|delete|update|alter\s+column|merge|execute)\b|NO TRANSACTION",
                          up, re.I))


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


def validate_catalog(reviews, entries):
    if not isinstance(reviews, dict):
        raise ValueError("Нет реестра миграций SQL")
    result = {}
    for key, sql, checksum, filename in entries:
        record = reviews.get(key, {})
        risk = record.get("risk")
        if (key in result or record.get("hash") != checksum or record.get("file") != filename
                or risk not in ("initial", "expand", "breaking")
                or (risk == "expand" and dangerous(sql))
                or (risk == "initial" and key.split("/")[1] > "20261228033700")):
            raise ValueError(f"Неизвестный риск или изменённый SQL {key}")
        result[key] = record
    if not result or set(reviews) != set(result):
        raise ValueError("Неполный каталог SQL")
    return result


def compare(target, known, actual):
    if set(known) != set(actual) or len(actual) != len(known):
        raise ValueError("История goose расходится с журналом")
    for key in known:
        if target.get(key) != known[key]:
            raise ValueError(f"Изменена опубликованная миграция {key}")
    return sorted(set(target) - set(known))


def compatible(old, current):
    return bool(old) and all(current.get(k) == v for k, v in old.items()) and all(
        v["risk"] == "expand" for k, v in current.items() if k not in old)


def require_approval(proof, plan):
    if not proof or proof.get("plan") != plan or not proof.get("point") or not (
            proof.get("verified") is True and proof.get("approved") is True
            and datetime.fromisoformat(proof["expires"]) > datetime.now(timezone.utc)):
        raise ValueError("Нужны подтверждение и проверенная точка восстановления")


def migrator(root, image, mode):
    network = read(root / "config.json")["network"]
    check_migration_tls(root)
    ca = postgres_ca(root)
    trust = ["--mount", f"type=bind,src={ca},dst={CA_PATH},readonly",
             "--env", f"PGSSLROOTCERT={CA_PATH}"] if ca else []
    result = subprocess.run(["docker", "run", "--rm", "--network", network,
                             "--env-file", str(root / "roles.env"), *trust, image, "-phase", mode],
                            check=True, stdout=subprocess.PIPE, timeout=330)
    if mode == "history":
        return json.loads(result.stdout)


def current(root, image):
    if (root / "state/uncertain.json").exists():
        raise ValueError("Нужна ручная сверка схемы после сбоя миграции")
    path = root / "state/schema.json"
    known = read(path) if path.exists() else {}
    compare(known, known, migrator(root, image, "history"))
    return known


def migrate(root, data, *, reviewed_schema=None):
    image = data["images"]["migrator"]
    target = data["schema"]
    if target != (catalog() if reviewed_schema is None else reviewed_schema):
        raise ValueError("Каталог не соответствует кандидату")
    known = current(root, image)
    pending = compare(target, known, list(known))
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
    if any(target[k]["risk"] == "breaking" for k in pending):
        proof = root / "approval.json"
        require_approval(read(proof) if proof.exists() else None, plan)
    # При сбое или прерывании DDL мог выполниться без записи в goose.
    marker = state / "uncertain.json"
    save(marker, {"plan": plan, "pending": pending})
    try:
        migrator(root, image, "release")
    finally:
        actual = migrator(root, image, "history")
        if not set(known) <= set(actual) <= set(target) or len(set(actual)) != len(actual):
            raise ValueError("Неизвестная история после миграции")
        save(state / "schema.json", {k: target[k] for k in actual})
    compare(target, target, actual)
    marker.unlink()
