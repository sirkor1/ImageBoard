"""DVP-161. Только одноразовые APP, DB и MON без внешней сети."""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shlex
import ssl
import subprocess
import threading
import time

from lab import acceptance, actions_trial, registry
from install import inspect
from lab.boot import LAB, PROFILE
from lab.replacement import connected
from lab.restore import OWNER
from manifest import APP, DB, MON, ROOT


ARCHIVES = "/var/lib/imageboard-backup"
OUTBOX = "/var/lib/imageboard-outbox"
STAMP = "/var/lib/imageboard-last-dump"


@contextmanager
def receiver():
    states = []

    class Observer(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            assert self.path == "/test"
            state = self.rfile.read(int(self.headers["Content-Length"]))
            assert state in (b"ok", b"risk", b"missing", b"expired", b"failed", b"tls", b"drift", b"disk", b"clock")
            states.append((time.monotonic(), state))
            self.send_response(204)
            self.end_headers()

    cert, key = registry.issue("observer.invalid")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    with ThreadingHTTPServer(("192.0.2.1", 9443), Observer) as server:
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield states
        finally:
            server.shutdown()


def setup():
    with connected() as nodes:
        data = ""
        for name in ("observer.invalid", "lab.invalid"):
            cert = base64.b64encode(registry.issue(name)[0].read_bytes()).decode()
            data += f"echo {cert} | base64 -d >/usr/local/share/ca-certificates/{name}.crt\n"
        inspect(nodes[MON], data + """
grep -qw observer.invalid /etc/hosts || echo '192.0.2.1 observer.invalid' >>/etc/hosts
grep -qw lab.invalid /etc/hosts || echo '192.0.2.10 lab.invalid' >>/etc/hosts
update-ca-certificates >/dev/null""", "test_receiver")
    (PROFILE / "heartbeat.url").write_text("https://observer.invalid:9443/test\n")


def maintenance(states):
    assert actions_trial.operator("backup", plan=True)["result"] == "planned"
    assert actions_trial.operator("backup")["result"] == "verified"
    assert states and states[-1][1] == b"missing"
    print("OK Reconcile, heartbeat без GitHub и отсутствие первой точки", flush=True)


def sql(db, query):
    return inspect(db, "docker exec -u postgres ib-demo-db-database-1 psql -XAtq -v ON_ERROR_STOP=1 "
                   "-d imageboard_demo -c " + shlex.quote(query), "sql").strip()


@contextmanager
def holding(db, query):
    inspect(db, "docker exec -d -e PGAPPNAME=ib_lab_161 -u postgres ib-demo-db-database-1 "
            "psql -XAtq -v ON_ERROR_STOP=1 -d imageboard_demo -c " +
            shlex.quote(query + "; SELECT pg_sleep(150)"), "lock")
    session = "FROM pg_stat_activity WHERE application_name='ib_lab_161'"
    try:
        for _ in range(20):
            if sql(db, "SELECT count(*) " + session + " AND wait_event='PgSleep'") == "1":
                break
            time.sleep(1)
        else:
            raise AssertionError("postgres_lock")
        yield
    finally:
        sql(db, "SELECT pg_terminate_backend(pid) " + session)


def rules():
    actions_trial.issuer()
    assert actions_trial.operator("register")["result"] == "verified"
    context = dict(actions_trial.CONTEXT, workflow="infrastructure", candidate="")
    plan = actions_trial.invoke(context=context)
    assert plan["backup"] == "missing"
    if plan["changes"]:
        assert actions_trial.maintenance.targets(plan) == [(MON, "prometheus", "recreate")]
        assert actions_trial.invoke(plan["fingerprint"], context=context)["result"] == "verified"
        actions_trial.assert_revoked()
    actions_trial.pristine(context=context)
    print("OK сводка задания и активные правила Prometheus, пустой повтор", flush=True)


def guard():
    with connected() as nodes:
        db = nodes[DB]
        with holding(db, "SELECT pg_advisory_lock(4962560060)"):
            inspect(db, f"""test ! -e {STAMP}
out=$(echo "scheduled $(date +%s)" | /usr/local/sbin/imageboard-dump) && exit 1 || test "$?" = 75
test "$out" = BUSY
test ! -e {STAMP}""", "ddl_guard")
        print("OK занятая блокировка DDL не расходует суточную попытку", flush=True)


MIGRATE = """import json,sys,subprocess
from pathlib import Path
sys.path.insert(0, "scripts/release")
import schema
root = Path("/srv/imageboard/staging")
image = json.loads((root / "state/current.json").read_text())["images"]["migrator"]
cmd,env = schema.migrator_command(root, image)
result = subprocess.run([*cmd, "run", "--rm", "--no-deps", "-T", "--pull", "never", "migrator", "-phase", "release"],
                        env=env, capture_output=True, timeout=50)
assert result.returncode == 75 and result.stdout == b'IB_BACKUP_DEFERRED_V1\\n'
"""


def interrupt():
    with connected() as nodes:
        app, db, mon = (nodes[n] for n in (APP, DB, MON))
        # Попытка накануне стартовала на пять секунд позже. Меняем только метку ВМ.
        inspect(db, f"""test ! -e {STAMP}
echo "$(( $(date +%s) - 86400 + 5 ))" > {STAMP}
chmod 600 {STAMP}""", "shift")
        with holding(db, "BEGIN; LOCK TABLE users.profiles IN ACCESS EXCLUSIVE MODE"):
            inspect(mon, "systemctl start --no-block imageboard-backup.service", "timer")
            for _ in range(25):
                if sql(db, "SELECT count(*) FROM pg_stat_activity WHERE application_name='pg_dump' "
                       "AND wait_event_type='Lock'") == "1":
                    break
                time.sleep(1)
            else:
                raise AssertionError("dump_lock")
            inspect(app, "cd /opt/imageboard/current\nrunuser -u ib_release -- /usr/bin/python3 -IB -c "
                    + shlex.quote(MIGRATE), "migration_guard", timeout=65)
            # Убиваем локальный приёмник. DB завершает шифрование, подтверждения ещё нет.
            inspect(mon, "systemctl kill -s KILL imageboard-backup.service", "interrupt")
        print("OK активная выгрузка исключила Migrate Up, на MON потерян канал", flush=True)
        inspect(db, f"""for i in $(seq 1 90); do
    if ls {OUTBOX}/*.dump.age >/dev/null 2>&1; then exit 0; fi
    sleep 1
done
exit 1""", "pending", timeout=120)
        inspect(mon, f"test -z \"$(find {ARCHIVES} -name '*.dump.age')\"", "interrupted")

def replay():
    with connected() as nodes:
        before = inspect(nodes[DB], f"cat {STAMP}", "attempt")
        archive = inspect(nodes[DB], f"cd {OUTBOX} && ls *.dump.age", "ready").strip()
        assert archive.endswith(".dump.age") and int(archive[:10]) == int(before)
    assert actions_trial.operator("retry", plan=True)["result"] == "planned"
    previous = None
    for _ in range(2):
        assert actions_trial.operator("retry")["result"] == "verified"
        with connected() as nodes:
            mon, db = nodes[MON], nodes[DB]
            assert inspect(db, f"cat {STAMP}", "attempt") == before
            assert inspect(mon, f"cd {ARCHIVES} && ls *.dump.age", "single").strip() == archive
            data = inspect(mon, f"""cd {ARCHIVES}
python3 -I /usr/local/lib/imageboard-backup.py --verify {archive}
grep -qx 'imageboard_backup_last_success_seconds {before.strip()}' /var/lib/imageboard-text/backup.prom
stat -c '%i %s %Y' {archive}""", "received")
            assert previous is None or previous == data
            previous = data
            inspect(db, f"""test ! -e {OUTBOX}/{archive}
echo "scheduled $(date +%s)" | /usr/local/sbin/imageboard-dump >/dev/null && exit 1 || test "$?" = 75
test "$(cat {STAMP})" = "{before.strip()}" """, "throttle")
    print("OK два повтора, один файл, сохранены размер, inode, digest и исходное время", flush=True)


def external(age, previous):
    result = subprocess.run(["sh", ROOT / "infrastructure/monitoring/external.sh", "--heartbeat"],
                            env=dict(MON_LAST_SEEN=str(int(time.time()) - age), MON_PREVIOUS=previous),
                            capture_output=True, text=True)
    return result.returncode, result.stdout.strip() or result.stderr.strip()


def watch(states):
    with connected() as nodes:
        mon = nodes[MON]
        probe = "systemctl start imageboard-backup-watch.service"
        inspect(mon, probe, "watch")
        assert states[-1][1] == b"tls"  # У лабораторного сертификата осталось меньше 14 дней.
        inspect(mon, """systemctl stop imageboard-backup-watch.timer
systemctl stop imageboard-backup.timer
systemctl start imageboard-backup-watch.service""", "drift")
        assert states[-1][1] == b"drift"
        last = states[-1][0]
        # Оценка пропуска по независимым часам получателя, GitHub отключён.
        assert external(301, "ok") == (1, "Нет сигнала MON-01")
        inspect(mon, "systemctl start imageboard-backup.timer imageboard-backup-watch.timer\n" + probe, "recovery")
        assert states[-1][0] > last and states[-1][1] == b"tls"
        assert external(int(time.monotonic() - states[-1][0]), "missing") == (0, "Сигнал MON-01 восстановлен")
        inspect(nodes[APP], "nginx -t && systemctl is-active --quiet certbot.timer", "certificate")
    print("OK TLS, отключение таймера, пропуск сигнала и возврат MON без GitHub", flush=True)


def lost_guard():
    """Моделируем следующие сутки только в одноразовой ВМ с синтетическим журналом."""
    assert Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    with connected() as nodes:
        app, db, mon = (nodes[n] for n in (APP, DB, MON))
        previous = inspect(mon, f"cd {ARCHIVES} && ls *.dump.age", "original")
        inspect(db, f"""test -f {STAMP}
test -f {OUTBOX}/acknowledged
test -z "$(find {OUTBOX} -name '*.dump.age')"
echo "$(( $(date +%s) - 86402 ))" > {STAMP}
unlink {OUTBOX}/attempt
unlink /run/imageboard-dump.uptime""", "next_day")
        with holding(db, "BEGIN; LOCK TABLE users.profiles IN ACCESS EXCLUSIVE MODE"):
            inspect(mon, "systemctl start --no-block imageboard-backup.service", "timer")
            for _ in range(25):
                if sql(db, "SELECT count(*) FROM pg_stat_activity WHERE application_name='pg_dump' "
                       "AND wait_event_type='Lock'") == "1":
                    break
                time.sleep(1)
            else:
                raise AssertionError("dump_lock")
            assert sql(db, "SELECT pg_terminate_backend(pid,5000) FROM pg_stat_activity "
                       "WHERE usename='ib_backup' AND application_name='psql'") == "t"
            inspect(app, "cd /opt/imageboard/current\nrunuser -u ib_release -- /usr/bin/python3 -IB -c "
                    + shlex.quote(MIGRATE), "orphan_dump", timeout=65)
        inspect(mon, """for i in $(seq 1 60); do
    if systemctl is-failed --quiet imageboard-backup.service; then
        grep -qx 'imageboard_backup_last_run_success 0' /var/lib/imageboard-text/backup.prom
        exit
    fi
    sleep 1
done
exit 1""", "guard_failed", timeout=90)
        assert inspect(mon, f"cd {ARCHIVES} && ls *.dump.age", "original") == previous
        inspect(db, f"""test -z "$(find {OUTBOX} -name '*.dump.age')"
echo retry | /usr/local/sbin/imageboard-dump >/dev/null && exit 1 || test "$?" = 75""", "no_replay")
        print("OK потеря psql не открыла доступ Migrate Up и не вытеснила последнюю точку", flush=True)


def exercise():
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    with receiver() as states:
        setup()
        maintenance(states)
        rules()
        guard()
        interrupt()
        replay()
        watch(states)
        lost_guard()


if __name__ == "__main__":
    acceptance.main(OWNER, first_build=True)
    exercise()
