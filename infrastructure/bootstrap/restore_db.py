"""Замена DB-01 с отдельно выданным ключом владельца. Закрытый ключ читается только на ПК."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time

from control import fingerprint
from first_access import cmd
from inputs import require
from install import inspect, storage
import manifest
from manifest import ALL, APP, DB, MON
import material
import reconcile
import recovery

DAY = 86400
KEY = Path("/owner/age")
FIELDS = {"archive", "checkpoint", "incident_at", "last_write_at", "last_attempt_at", "accept_loss_seconds"}


def validate(proof):
    match = re.fullmatch(r"([0-9]{19})-([0-9a-f]{64})\.dump\.age", str(proof["archive"]))
    require((match or proof["archive"] == "latest") and
            re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", str(proof["checkpoint"])),
            "recovery_point")
    incident, last, limit = (proof[k] for k in ("incident_at", "last_write_at", "accept_loss_seconds"))
    stamp = proof["last_attempt_at"]
    require(all(type(v) is int for v in (incident, last, limit)) and
            0 < last <= incident and 0 <= limit <= DAY, "loss_not_approved")
    require(stamp is None or (type(stamp) is int and 0 < stamp <= incident), "attempt_time")
    if match:
        point = int(match[1]) // 10**9
        require(point <= incident <= point + DAY and last - point <= limit, "loss_not_approved")
        require(stamp is None or point <= stamp, "attempt_time")


def select_archive(proof, job, latest):
    name = job.get("archive", latest) if proof["archive"] == "latest" else proof["archive"]
    require(name and name != "latest", "MON-01:archive_missing")
    validate(dict(proof, archive=name))
    return name


def metrics(proof, recovered, now):
    loss = proof["last_write_at"] - recovered
    elapsed = now - proof["incident_at"]
    require(0 <= loss <= proof["accept_loss_seconds"] <= DAY, "rpo_exceeded")
    require(0 <= elapsed <= DAY, "rto_exceeded")
    return dict(rpo_seconds=loss, rto_seconds=elapsed)


def throttle(proof, now, recorded=None):
    value = proof["last_attempt_at"] if proof["last_attempt_at"] is not None else now
    require(recorded is None or value >= recorded, "attempt_regression")
    return value


def load_once(job, persist, empty, send):
    if job.get("restore_started"):
        # Обрыв после COMMIT распознаётся по данным, правам и полной истории ниже.
        require(not empty(), "restore_uncertain")
        return
    require(empty(), "occupied_database")
    job["restore_started"] = True
    persist()
    send()


def ssh(node, folder, script):
    return ["ssh", "-T", "-F", folder / "ssh", node.name, "sudo -k -S -p '' sh -ec " + shlex.quote(script)]


@contextmanager
def archive(mon, name, recipient):
    """Сохраняем только шифротекст. Проверяем весь поток age до любых изменений."""
    require(KEY.is_file() and not KEY.is_symlink() and
            cmd("age-keygen", "-y", KEY, reason="owner_key").decode() == recipient, "owner_key")
    path = "/var/lib/imageboard-backup/" + name
    with tempfile.TemporaryFile() as encrypted, mon.connection(True) as folder:
        result = subprocess.run(ssh(mon, folder, f"test -f {path} && test ! -L {path} && cat {path}"),
                                input=(mon.keys["password"] + "\n").encode(), stdout=encrypted,
                                stderr=subprocess.DEVNULL, timeout=3600)
        require(not result.returncode, "MON-01:archive_missing")
        encrypted.seek(0)
        require(hashlib.file_digest(encrypted, "sha256").hexdigest() == name[20:84], "archive_checksum")
        encrypted.seek(0)
        with subprocess.Popen(["age", "-d", "-i", KEY], stdin=encrypted, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as reader:
            header = reader.stdout.read(5)
            while reader.stdout.read(1024 * 1024):
                pass
            require(not reader.wait() and header == b"PGDMP", "invalid_archive")
        encrypted.seek(0)
        yield encrypted


def restore(db, container, demo, encrypted):
    # Пароль sudo и архив идут в stdin одной привязанной к host key сессии.
    script = (f"exec docker exec -i -u postgres {container} pg_restore --exit-on-error "
              f"--single-transaction -d {demo['database']}")
    with db.connection(True) as folder, subprocess.Popen(
            ssh(db, folder, script), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL) as writer:
        writer.stdin.write((db.keys["password"] + "\n").encode())
        writer.stdin.flush()
        result = subprocess.run(["age", "-d", "-i", KEY], stdin=encrypted, stdout=writer.stdin,
                                stderr=subprocess.DEVNULL, timeout=7200)
        writer.stdin.close()
        require(writer.wait(timeout=1800) == 0 and not result.returncode, "DB-01:restore_uncertain")


def sql(db, container, demo, statement):
    args = ["docker", "exec", "-u", "postgres", container, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
            "-d", demo["database"], "-c", statement]
    return inspect(db, shlex.join(args), "recovery_check")


def history(app, data, demo):
    from schema import compare, compatible
    root = demo["root"]
    # Тот же образ и режим history, что при выпуске. Без применения миграций.
    script = f"""
cd {root}
test ! -e state/uncertain.json
ca=state/pg-ca-$(sha256sum secrets/pg-ca.pem | cut -d' ' -f1).pem
test -f "$ca" && test ! -L "$ca" && cmp "$ca" secrets/pg-ca.pem
files=/opt/imageboard/current/infrastructure/release
runuser -u ib_release -- env APP_NETWORK={shlex.quote(demo['project'] + '-app')} \
 MIGRATOR_ENV="$PWD/roles.env" PG_CA_FILE="$PWD/$ca" MIGRATOR_IMAGE={shlex.quote(data['images']['migrator'])} \
 docker compose --env-file /dev/null -p ib-migrator -f "$files/migrator.yml" -f "$files/migrator-ca.yml" \
 run --rm --no-deps -T --pull never migrator -phase history"""
    actual = json.loads(inspect(app, script, "goose_history", timeout=360))
    known = json.loads(inspect(app, f"cat {root}/state/schema.json", "schema"))
    require(compatible(data["schema"], known), "different_schema")
    try:
        compare(known, known, actual)
    except ValueError:
        require(False, "goose_history")


def verify_rows(db, container, demo, proof):
    stamp = sql(db, container, demo, f"""
    SELECT floor(extract(epoch from published_at))::bigint
    FROM posts.posts p JOIN identity.accounts a ON a.id=p.author_id
    WHERE p.id='{proof["checkpoint"]}' AND NOT p.is_hidden
          AND p.published_at=(SELECT max(published_at) FROM posts.posts);
    """)
    require(stamp.isdigit(), "checkpoint_missing")
    roles = ", ".join("'ib_" + phase + "'" for phase in material.PHASES)
    require(sql(db, container, demo, f"""
      SELECT pg_has_role('ib_exporter','pg_monitor','member')
         AND pg_has_role('ib_backup','pg_read_all_data','member')
         AND (SELECT count(*)={len(material.PHASES)} FROM pg_roles WHERE rolname IN ({roles}) AND rolcanlogin)
         AND NOT (SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                  FROM pg_roles WHERE rolname='imageboard_api')
         AND NOT has_database_privilege('imageboard_api', current_database(), 'CREATE')
         AND NOT EXISTS (SELECT FROM pg_namespace WHERE has_schema_privilege('imageboard_api',oid,'CREATE'))
         AND has_table_privilege('imageboard_api','posts.posts','SELECT')
         AND has_table_privilege('imageboard_api','posts.posts','INSERT')
         AND has_table_privilege('imageboard_api','identity.accounts','SELECT')
         AND NOT pg_has_role('imageboard_api','ib_backup','member');
    """) == "t", "restore_permissions")
    url = f"http://{db.config['ansible_host']}:{demo['exporter_port']}/metrics"
    inspect(db, 'python3 -c "from urllib.request import urlopen; '
            f"assert b'pg_up 1' in urlopen('{url}',timeout=10).read()\"", "pg_up")
    return int(stamp)


def api_status(app, demo):
    row = inspect(app, f"docker ps -a --no-trunc --filter label=com.docker.compose.project={demo['project']}-app "
                  "--filter label=com.docker.compose.service=api --format '{{.ID}} {{.State}} {{.Image}}'",
                  "api_identity").split()
    require(len(row) == 3 and re.fullmatch("[0-9a-f]{64}", row[0]) and row[1] in ("running", "exited"),
            "api_identity")
    return row


def peers(nodes, demo):
    app = nodes[APP]
    root = demo["root"]
    release = json.loads(inspect(app, f"test ! -e {root}/state/uncertain.json\ncat {root}/state/current.json",
                                 "release_state"))
    api = api_status(app, demo)
    require(inspect(app, "docker inspect -f '{{.Config.Image}}' " + api[0], "api_image") ==
            release["images"]["api"], "api_image")
    latest = inspect(nodes[MON], """cd /var/lib/imageboard-backup
find . -maxdepth 1 -type f -name '*.dump.age' -printf '%f\\n' | sort | tail -1""", "archive_list")
    return dict(release=release, api=api, latest=latest,
                schema=json.loads(inspect(app, f"cat {root}/state/schema.json", "schema")),
                pin=inspect(nodes[MON], "sha256sum /etc/imageboard-backup/known_hosts", "source_pin").split()[0])


def preflight(nodes, proof, job):
    require(0 <= int(time.time()) - proof["incident_at"] <= DAY, "rto_exceeded")
    if not job.get("started"):
        address = nodes[DB].config["ansible_host"]
        port = nodes[DB].inventory["all"]["vars"]["profiles"]["demo"]["db_port"]
        # Отказ до присвоения приватного адреса, если с APP всё ещё виден старый PostgreSQL.
        inspect(nodes[APP], f"""python3 -c "import socket; s=socket.socket(); s.settimeout(4)
assert s.connect_ex(('{address}',{port})) != 0" """, "old_database_reachable")


def prepare(job, journal, db, proof, before):
    source = journal["material"]
    address = db.config["ansible_host"]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "postgres.key").write_text(source["issuers"]["postgres"])
        (folder / "postgres.crt").write_text(source["files"]["application"]["pg-ca.pem"])
        key, cert = material.certificate(folder, "server", address, "postgres")
        job["certificate"].update({"server.key": key, "server.crt": cert})
    previous = source["files"]["monitoring"]["known_hosts"]
    require(before["pin"] == hashlib.sha256(previous.encode()).hexdigest(), "source_pin")
    job.update(api_id=before["api"][0], previous_pin=before["pin"], archive=proof["archive"],
               pin=f"[{address}]:2222 {db.host['host_key']}\n", previous_volume=journal["volumes"][DB],
               stamp=throttle(proof, int(time.time())))


def hold(nodes, before, job):
    require(job["api_id"] == before["api"][0], "api_changed")
    if not job.get("switching") and before["api"][1] == "running":
        nodes[APP].apply_role("db_hold", api_id=job["api_id"])


def stamp(db):
    value = inspect(db, """stamp=/var/lib/imageboard-last-dump
test ! -L "$stamp"
read -r value < "$stamp"
printf '%s' "$value" """, "dump_stamp")
    require(value.isdigit(), "dump_stamp")
    return int(value)


def set_stamp(db, job):
    db.apply_role("db_stamp", dump_epoch=job["stamp"])
    require(stamp(db) == job["stamp"], "dump_changed")


def check_fresh(domain, probe, proof):
    page, _ = recovery.request(domain, "feed/fresh?limit=1", probe["cookie"])
    require([item["id"] for item in page["items"]] == [proof["checkpoint"]], "checkpoint_not_visible")


def check_site(nodes, demo, data, settings, probe):
    from health import check
    backup = check([nodes[k] for k in ALL], demo, data, settings["release_peer"], settings.get("enable_releases", False))
    recovery.check_probe(demo["domain"], probe)
    return backup


def recover(nodes, demo, data, proof, job, journal, settings, persist, encrypted, probe, report, approve, lock, guard):
    from health import containers
    app, db, mon = (nodes[k] for k in ALL)
    volume = storage(db, demo["db_volume"])
    require(volume and volume.startswith(journal["id"] + "@") and volume != job["previous_volume"] and
            job.get("volume", volume) == volume, "recovery_volume")
    job["volume"] = journal["volumes"][DB] = volume
    container = containers(db, demo["project"] + "-db", ["database", "exporter"])["database"]
    require(stamp(db) == job["stamp"], "dump_changed")
    facts = reconcile.observe(db, demo)
    require(not facts["forwarding"] and facts["volume"]["name"] == demo["db_volume"] and
            facts["volume"]["consumer"] == "database" and facts["volume"]["number"] == 1, "db_identity")
    if not job.get("switching"):
        require(api_status(app, demo)[:2] == [job["api_id"], "exited"], "write_not_closed")
        db.apply_role("db_read", database_id=container)

        def empty():
            return sql(db, container, demo, """SELECT NOT EXISTS
                (SELECT FROM pg_class WHERE relnamespace IN
                 (SELECT oid FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'))
                AND NOT EXISTS (SELECT FROM pg_namespace WHERE nspname NOT IN
                    ('public','information_schema') AND nspname !~ '^pg_')""") == "t"

        load_once(job, persist, empty, lambda: restore(db, container, demo, encrypted))
        recovered = verify_rows(db, container, demo, proof)
        history(app, data, demo)
        metrics(proof, recovered, int(time.time()))
        require(lock.poll() is None, "environment_lock_lost")
        guard()
        db.apply_role("db_visibility", database_id=container)
        require(sql(db, container, demo, "SELECT bool_and(pg_visible_in_snapshot(created_xid, "
                    "pg_current_snapshot())) FROM posts.posts") == "t", "restore_visibility")
        mon.apply_role("db_pin", previous_digest=job["previous_pin"], new_pin=job["pin"])
        mon.apply_role("enable_receiver", check_receiver=True)
        app.apply_role("db_start", api_id=job["api_id"])
        check_site(nodes, demo, data, settings, probe)
        check_fresh(demo["domain"], probe, proof)
        actual = metrics(proof, recovered, int(time.time()))
        switch = dict(report, stage="enable_writes", **actual)
        switch["fingerprint"] = fingerprint(switch)
        require(approve(switch), "write_not_approved")
        metrics(proof, recovered, int(time.time()))
        job.update(switching=True, recovered=recovered)
        persist()
    require(lock.poll() is None, "environment_lock_lost")
    guard()
    if not job.get("opened"):
        metrics(proof, job["recovered"], int(time.time()))
        db.apply_role("db_write", database_id=container)
        app.apply_role("db_restart", api_id=job["api_id"])
        job["opened"] = True
        persist()


def finish(nodes, demo, data, settings, job, journal, proof, probe, report):
    facts = reconcile.snapshot(nodes, demo, manifest.build(), journal)
    require(not facts[DB]["forwarding"] and storage(nodes[DB], demo["db_volume"]) == job["volume"],
            "db_identity")
    require(stamp(nodes[DB]) >= job["stamp"], "dump_changed")
    backup = check_site(nodes, demo, data, settings, probe)
    if "result" not in job:
        job["result"] = dict(**metrics(proof, job["recovered"], int(time.time())), site="verified")
    report.update(job["result"])
    return backup
