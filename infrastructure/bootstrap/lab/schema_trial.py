"""Только на одноразовых ВМ. Проверка NO TRANSACTION с обрывом связи после DDL."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time
from unittest.mock import patch

import yaml

from lab import acceptance, actions_trial, release_trial as trial, status_trial
from lab.boot import LAB, PROFILE, KEYS, ssh_key
from lab.replacement import connected, seed
from lab.restore import ARCHIVES, OWNER
from install import inspect
from manifest import ROOT, APP, DB, MON
import recovery_proof
import recovery
import restore_db
from schema import ONLINE, digest, read

STATE = "/srv/imageboard/staging/state"
SQL = b"""-- +goose NO TRANSACTION
-- +goose Up
CREATE INDEX CONCURRENTLY ix_lab_profiles ON users.profiles(user_id);
SELECT pg_sleep(18);
"""
FILE = "src/Modules/Users/Persistence/Migrations/20310101010101_trial.sql"
NEW = "v1.2.4"
RUN = 15901


def register():
    actions_trial.issuer()
    path = PROFILE / "install.yml"
    settings = yaml.safe_load(path.read_text())
    if not settings.get("schema_reviewer"):
        settings.update(enable_releases=True, schema_reviewer=ssh_key("review"))
        path.write_text(yaml.safe_dump(settings))
    assert actions_trial.operator("register")["result"] == "verified"
    status_trial.update()
    print("OK регистрация и доставка на APP", flush=True)


def fixture(app):
    folder = LAB / "sql"
    if not folder.exists():
        for pattern in ("database/bootstrap/*.sql", "src/Modules/*/Persistence/Migrations/*.sql",
                        "infrastructure/release/migrations.json"):
            for path in ROOT.glob(pattern):
                target = folder / path.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        (folder / FILE).write_bytes(SQL)
        index = folder / "infrastructure/release/migrations.json"
        catalog = read(index)
        catalog["users/20310101010101"] = dict(file=Path(FILE).name, risk="breaking",
                                               hash=hashlib.sha256(SQL).hexdigest())
        index.write_text(json.dumps(catalog))
    if not (LAB / "commits").exists():
        (LAB / "commits").write_text(json.dumps(trial.source(app, folder)))
    return read(LAB / "commits"), read(folder / "infrastructure/release/migrations.json")


def evidence(nodes, plan, base, name):
    db = nodes[DB]
    certificate = base64.b64encode((LAB / "ghcr.io.crt").read_bytes()).decode()
    image = plan["manifest"]["images"]["migrator"]
    inspect(db, f"""
mkdir -p /etc/docker/certs.d/ghcr.io
echo {certificate} | base64 -d >/etc/docker/certs.d/ghcr.io/ca.crt
grep -q ' ghcr.io$' /etc/hosts || echo '{trial.OCI} ghcr.io' >>/etc/hosts
docker pull {image} >/dev/null""", "trial_image", timeout=240)

    # Контроллер ВМ не имеет Docker socket. Одноразовую изолированную БД размещаем на диске
    # лабораторной DB-01, ключи подписи и расшифровки остаются у тестового владельца.
    def local(*args, stream=None):
        with db.connection(True) as root:
            data = (db.keys["password"] + "\n").encode() + (stream.read() if stream else b"")
            return subprocess.run(restore_db.ssh(db, root, shlex.join(("docker", *args))), input=data,
                                  capture_output=True, timeout=600, check=True).stdout

    settings = yaml.safe_load((PROFILE / "install.yml").read_text())
    with patch.object(restore_db, "KEY", OWNER), restore_db.archive(nodes[MON], name, settings["recipient"]) as src:
        with (LAB / name).open("wb") as out:
            shutil.copyfileobj(src, out)
    with patch.object(recovery_proof, "docker", local):
        return recovery_proof.issue(plan, base, LAB / name, OWNER, KEYS / "review")


ADDITION = b"-- +goose Up\nALTER TABLE users.profiles ADD COLUMN lab_note text;\n"
CHECK_DDL = """import base64, json, sys, tempfile
from pathlib import Path
sys.path.insert(0,"scripts/release")
import schema
source = Path("/srv/imageboard/staging")
if sys.argv[1] == "rollback_history":
    import deploy
    attempt = json.loads(base64.b64decode(sys.argv[2]))
    assert deploy.rollback_schema(source, attempt) == schema.read(source / "state/schema.json")
    sys.exit(0)
if sys.argv[1] == "lock":
    # Временный журнал использует те же защищённые подключения к испытательной БД.
    root = Path(tempfile.mkdtemp()) / "staging"
    state = root / "state"
    state.mkdir(parents=True)
    for name in ("config.json", "roles.env", "secrets"):
        (root / name).symlink_to(source / name)
    plan = json.loads(base64.b64decode(sys.argv[2]))
    data = plan["manifest"]
    schema.save(state / "schema.json", schema.read(source / "state/schema.json"))
    schema.save(state / "pending-release.json", dict(plan=schema.digest(plan)))
    schema.save(state / "attempt.json", data)
    import subprocess
    try:
        schema.migrate(root, data, reviewed_schema=data["schema"])
    except subprocess.CalledProcessError:
        assert (state / "uncertain.json").exists()
        print(root, flush=True)
        sys.exit(0)
    raise AssertionError("Не сработал lock_timeout")
else:
    root = Path(sys.argv[2])
    state = root / "state"
    marker = schema.read(state / "uncertain.json")
    schema.review(root, dict(action="reconcile", report=sys.argv[3], run="18142",
                             version=marker["manifest"]["version"], checksum=marker["plan"]))
    assert not (state / "uncertain.json").exists()
    assert schema.read(state / "schema.json") == marker["source"]
    assert schema.read(state / "reconciled" / (marker["incident"] + ".json"))["observed"] == "before"
    print("before")
"""


def ddl_command(*values):
    return "cd /opt/imageboard/current\n" + shlex.join(
        ("runuser", "-u", "ib_release", "--", "/usr/bin/python3", "-IB", "-c", CHECK_DDL, *values))


def lock_trial(app, db, sql, plan):
    image = plan["manifest"]["images"]["migrator"]
    inspect(app, "! docker image inspect " + shlex.quote(image) + " >/dev/null 2>&1 || exit 1",
            "cold_image")
    attempt = base64.b64encode(json.dumps(plan["manifest"]).encode()).decode()
    inspect(app, ddl_command("rollback_history", attempt), "rollback_history", timeout=360)
    print("OK при возврате получен и проверен отсутствовавший Migrator попытки", flush=True)
    inspect(db, """docker exec -d -e PGAPPNAME=ib_lab_181 -u postgres ib-demo-db-database-1 \
psql -XAtq -v ON_ERROR_STOP=1 -d imageboard_demo -c \
'BEGIN; LOCK TABLE users.profiles IN ACCESS SHARE MODE; SELECT pg_sleep(180); COMMIT;'""", "lock")
    session = "FROM pg_stat_activity WHERE application_name='ib_lab_181'"
    try:
        for _ in range(30):
            if sql("SELECT count(*) " + session + " AND wait_event='PgSleep'") == "1":
                break
            time.sleep(1)
        else:
            raise AssertionError("Нет ожидаемой блокировки")
        result = inspect(app, ddl_command("lock", base64.b64encode(json.dumps(plan).encode()).decode()) +
                         " 2>&1", "bounded_lock", timeout=100)
        assert "55P03" in result or "canceling statement due to lock timeout" in result
        location = result.splitlines()[-1]
        assert location.startswith("/tmp/tmp") and location.endswith("/staging")
        assert sql("SELECT count(*) " + session + " AND wait_event='PgSleep'") == "1"
        assert sql("SELECT count(*) FROM users.goose_db_version WHERE version_id=20310101010101") == "0"
        assert sql("SELECT count(*) FROM information_schema.columns WHERE table_schema='users' "
                   "AND table_name='profiles' AND column_name='lab_note'") == "0"
        recovery.request("lab.invalid", "feed/fresh?limit=1")
    finally:
        sql("SELECT pg_terminate_backend(pid) " + session)
    print("OK таймаут ADD COLUMN при работающем API, запись goose отсутствует", flush=True)
    return location


def exercise(start="request"):
    entries = {}
    with status_trial.github(entries), connected() as nodes:
        app, db, mon = nodes[APP], nodes[DB], nodes[MON]
        (sha, control), catalog = fixture(app)
        layers = {sha: (FILE, SQL), control: (FILE, ADDITION)}
        with trial.mirrors(app, [sha, control], sql=layers) as refs, trial.staging(app) as ssh:
            plan = trial.candidate(entries, NEW, "v1.2.3", RUN, sha, control, refs[sha], catalog)
            checksum = digest(plan)

            permit = status_trial.permit(entries, dict(sha=control, run=str(RUN), attempt="1",
                                                       candidate=checksum), "7"*64)

            def promote(expected=0):
                trial.invoke(ssh, entries, "promote", RUN, control, expected=expected, checksum=checksum, permit=permit,
                             plan=base64.b64encode(json.dumps(plan).encode()).decode())

            def review(action, run, report="", code=0):
                trial.invoke(ssh, entries, "schema", run, control, workflow="schema-approval", action=action,
                             version=NEW, checksum=checksum, report=report, expected=code)

            def status():
                return trial.invoke(ssh, entries, "status", RUN+80, control, workflow="release-status", query=str(RUN))

            def sql(query):
                return inspect(db, "docker exec -u postgres ib-demo-db-database-1 psql -v ON_ERROR_STOP=1 "
                               "-XAtq -d imageboard_demo -c " + shlex.quote(query), "sql")

            if start == "request":
                before = trial.snapshot(nodes)
                base = json.loads(inspect(app, f"cat {STATE}/current.json", "installed"))
                restore_db.history(app, base, app.inventory["all"]["vars"]["profiles"]["demo"])
                old = json.loads(json.dumps(plan))
                del old["manifest"]["build"]["migratorPlan"]
                trial.reject_manifest(ssh, entries, RUN, control, old)
                print("OK история восстановления через Compose и отказ старой сборке до записи", flush=True)
                promote(18)
                assert status()["next"] != "hold"
                inspect(app, f"test ! -e {STATE}/schema-request.json && test ! -e {STATE}/pending-release.json",
                        "no_hold")
                inspect(db, "test ! -e /var/lib/imageboard-last-dump", "no_release_dump")
                online = json.loads(json.dumps(plan))
                online["manifest"].update(sha=control, images=refs[control], version="v1.2.5")
                online["manifest"]["schema"]["users/20310101010101"] = dict(
                    file=Path(FILE).name, risk="expand", online=ONLINE, hash=hashlib.sha256(ADDITION).hexdigest())
                location = lock_trial(app, db, sql, online)
                assert before == trial.snapshot(nodes)
                print("OK несовместимый выпуск отклонён без остановки, дампа и создания допуска", flush=True)

                # Отдельная репетиция старого допуска, открытого до перехода на DVP-181.
                base = json.loads(inspect(app, f"cat {STATE}/current.json", "old_schema"))
                job = dict(manifest=plan["manifest"], plan=checksum, source=base["schema"])
                raw = base64.b64encode(json.dumps(job).encode()).decode()
                old_request = (f"echo {raw} | base64 -d | runuser -u ib_release -- "
                               f"sh -c 'umask 077; set -C; cat > {STATE}/schema-request.json'")
                inspect(app, old_request, "existing_maintenance")
                assert status()["next"] == "hold"
                review("hold", RUN+1)
                review("cancel", RUN+2)
                inspect(app, old_request, "existing_maintenance")
                review("hold", RUN+3)
                assert status()["next"] == "approve"
                print("OK ожидание, отмена и повторная остановка API до DDL", flush=True)
                time.sleep(3)
                inspect(db, "test ! -e /var/lib/imageboard-last-dump", "no_dump")
                inspect(mon, f'test -z "$(ls -A {ARCHIVES})"\nsystemctl start imageboard-backup.service',
                        "scheduled_backup", timeout=300)
            name = inspect(mon, f"ls -1 {ARCHIVES}", "archive")
            assert "\n" not in name
            attempt = restore_db.stamp(db)
            base = json.loads(inspect(app, f"cat {STATE}/current.json", "base"))
            if start == "request":
                signed = evidence(nodes, online, base, name)
                assert inspect(app, ddl_command("confirm", location, signed), "confirm_before", timeout=180) == "before"
                print("OK исходное состояние после отменённого DDL подтверждено без повторного Up", flush=True)
            if start in ("request", "proof"):
                report = evidence(nodes, plan, base, name)
                (LAB / "signed").write_text(report)
                print("OK восстановление в пустую PostgreSQL, сверка и пробный Up", flush=True)
                review("approve", RUN+4, "AAAA", 17)
                sql("CREATE TABLE users.late_write(id int); ALTER TABLE users.late_write OWNER TO ib_users")
                review("approve", RUN+5, report, 17)
                sql("DROP TABLE users.late_write")
                sql("UPDATE posts.posts SET is_hidden=true")
                assert sql("SELECT count(*) FROM posts.posts WHERE is_hidden") == "3"
                review("approve", RUN+6, report, 17)
                sql("UPDATE posts.posts SET is_hidden=false")
                review("approve", RUN+7, report)
                review("approve", RUN+8, report, 17)
                print("OK неполный отчёт, дрейф объектов, запись после копии и повтор отклонены", flush=True)
            report = (LAB / "signed").read_text()
            if start != "reconcile":
                with ThreadPoolExecutor() as pool:
                    # При завершении удалённой команды сигналом клиент OpenSSH сообщает потерю сеанса.
                    task = pool.submit(promote, 255)
                    for _ in range(160):
                        if task.done():
                            task.result()
                            raise AssertionError("Нет ожидания DDL")
                        if sql("SELECT to_regclass('users.ix_lab_profiles') IS NOT NULL") == "t":
                            break
                        time.sleep(1)
                    else:
                        raise AssertionError("Нет индекса")
                    inspect(app, f"""test -s {STATE}/uncertain.json
pid=$(pgrep -u ib_release -f '^/usr/bin/python3 -E -s -B scripts/release/remote.py staging$')
test "$(echo "$pid" | wc -l)" = 1
kill -KILL "$pid" """, "disconnect")
                    task.result()
                print("OK потеря процесса после CREATE INDEX CONCURRENTLY", flush=True)
            assert status()["next"] == "review_schema"
            promote(10)
            trial.invoke(ssh, entries, "rollback", RUN+10, control, workflow="rollback", version="v1.2.3", fail=True)
            review("reconcile", RUN+11, "AAAA", 17)
            assert status()["next"] == "review_schema"
            for _ in range(60):
                if sql("SELECT count(*) FROM users.goose_db_version WHERE version_id=20310101010101") == "1":
                    break
                time.sleep(1)
            else:
                raise AssertionError("Не завершилась запись goose")
            sql("UPDATE posts.posts SET is_hidden=true")
            review("reconcile", RUN+12, report, 17)
            sql("UPDATE posts.posts SET is_hidden=false")
            review("reconcile", RUN+13, report)
            promote()
            entries[trial.PREFIX + f"actions/runs/{RUN}/jobs?filter=all&per_page=100"] = dict(
                total_count=1, jobs=[dict(name="configuration-confirmed-" + checksum, run_id=int(RUN),
                                         run_attempt=1, id=1, conclusion="success")])
            assert status()["stage"] == "publication_pending"
            assert trial.invoke(ssh, entries, "proof", RUN, control, version=NEW, caller="create-release",
                                checksum=checksum, permit=permit)["manifest"] == plan["manifest"]
            assert sql("SELECT count(*) FROM users.goose_db_version WHERE version_id=20310101010101") == "1"
            assert restore_db.stamp(db) == attempt and inspect(mon, f"ls -1 {ARCHIVES}", "one_archive") == name
            print("OK обрыв, блокировка выпуска и отката, отдельная сверка, продолжение без повтора DDL, одна копия")


def main():
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    if not (LAB / "ready").exists():
        acceptance.main(OWNER)
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    register()
    seed()
    exercise()


if __name__ == "__main__":
    main()
