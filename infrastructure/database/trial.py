"""Одноразовая локальная БД. Тест использует только свой проект и синтетические данные."""
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1] / "scripts/release"))
from schema import migrator


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def trial(image):
    name = "trial-" + secrets.token_hex(6)
    volume = name + "-data"
    env = dict(os.environ, DB_IP="127.0.0.1", DB_NAME="imageboard_test", DB_PORT=port(),
               EXPORTER_PORT=port(), DB_VOLUME=volume)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "staging"
        root.mkdir()
        source = root / "secrets"
        source.mkdir()
        for file in ("compose.yml", "start.sh", "access.sh", "init.sql", "dump.sh"):
            shutil.copyfile(ROOT / file, root / file)
        for key in ("postgres", "exporter", "backup"):
            (source / key).write_text(secrets.token_hex(24))
        shutil.copyfile(source / "exporter", root / "exporter")
        subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048",
                        "-keyout", "server.key", "-out", "server.crt", "-days", "1",
                        "-subj", "/CN=database", "-addext", "subjectAltName=DNS:database"],
                       check=True, cwd=source, stderr=subprocess.DEVNULL)
        phases = {k.split("/")[0] for k in json.loads((ROOT.parent / "release/migrations.json").read_text())}
        roles = {"ib_" + phase: secrets.token_hex(24) for phase in phases}
        roles["imageboard_api"] = secrets.token_hex(24)
        (source / "roles.env").write_text("".join(f"{k}={v}\n" for k,v in roles.items()), newline="\n")

        def docker(*args, data=None):
            return subprocess.run(["docker", *args], cwd=root, env=env, check=True,
                                  stdout=subprocess.PIPE, input=data, timeout=150).stdout

        def compose(*args, data=None):
            return docker("compose", "-p", name, "-f", "compose.yml", *args, data=data)

        def sql(query):
            return compose("exec", "-T", "-u", "postgres", "database", "psql", "-qXAt",
                           "-v", "ON_ERROR_STOP=1", "-d", env["DB_NAME"], data=query.encode()).decode().strip()

        (root / "state").mkdir()
        (root / "config.json").write_text(json.dumps({"network": name + "_default"}))
        with (root / "roles.env").open("w", newline="\n") as connections:
            for phase in phases:
                user = "ib_" + phase
                key = "IMAGEBOARD_DSN_" + phase.upper()
                print(f"{key}=postgres://{user}:{roles[user]}@database/imageboard_test?sslmode=verify-full",
                      file=connections)

        def migrate(mode):
            return migrator(root, image, mode)

        recovered = name + "-recovered"
        docker("volume", "create", volume)
        try:
            compose("up", "-d", "--wait", "--wait-timeout", "90")
            try:
                migrate("history")
            except subprocess.CalledProcessError:
                pass
            else:
                raise AssertionError("Мигратор принял недоверенный сертификат")
            shutil.copyfile(source / "server.crt", source / "pg-ca.pem")
            (source / "pg-ca.pem").chmod(0o600)
            plan = migrate("plan")
            assert plan["applied"] == [] and len(plan["pending"]) == 30
            assert sql("select count(*) from pg_tables where tablename='goose_db_version'") == "0"
            migrate("release")
            assert migrate("history") == plan["pending"]
            assert migrate("plan") == dict(applied=plan["pending"], pending=[])
            empty = migrate("inspect")
            assert set(empty) == {"objects", "history", "data"}
            assert sql("select pg_has_role('ib_backup','pg_read_all_data','member') and "
                       "pg_has_role('ib_exporter','pg_monitor','member')") == "t"
            assert sql("select has_schema_privilege('imageboard_api','identity','CREATE')") == "f"
            sql("set role imageboard_api; insert into identity.accounts(id,username,normalized_username,password_hash)"
                " values (gen_random_uuid(),'fixture','FIXTURE','synthetic');")
            compose("up", "-d", "--no-deps", "--force-recreate", "--wait", "database")
            assert sql("set role imageboard_api; select count(*) from identity.accounts") == "1"
            print("OK: roles, SQL, persistence. Size, index, WAL, temp:", sql((ROOT/"measure.sql").read_text()))
            original = migrate("history")
            before = migrate("inspect")
            assert before["data"] != empty["data"] and before["objects"] == empty["objects"]
            dump = compose("exec", "-T", "-u", "postgres", "database", "bash",
                           "/opt/ib/dump.sh", env["DB_NAME"])
            assert dump.startswith(b"PGDMP")
            restored = docker("run", "-i", "--rm", "--network", "none", "--tmpfs", "/run",
                              "-v", str(ROOT.parents[1]) + ":/work:ro", "ib-backup:139", data=dump)
            assert restored == dump, "Расшифрованный архив отличается от оригинала"
            print("OK: SSH, age, retention and byte-for-byte comparison")
            env["PGPASSWORD"] = (source / "backup").read_text()
            # Та же роль с соседнего контейнера должна быть отвергнута pg_hba.
            denied = subprocess.run(["docker", "run", "--rm", "--network", name + "_default",
                                     "-e", "PGPASSWORD", "-e", "PGSSLMODE=require", "postgres:18",
                                     "psql", "-h", "database", "-U", "ib_backup", "-d", env["DB_NAME"],
                                     "-c", "select 1"], env=env, capture_output=True, timeout=20)
            assert denied.returncode != 0 and b"pg_hba.conf rejects" in denied.stderr, "Удалённый вход backup не отклонён"
            started = time.monotonic()
            compose("down", "--timeout", "4")
            docker("volume", "create", recovered)
            env["DB_VOLUME"] = recovered
            compose("up", "-d", "--wait", "--wait-timeout", "90")
            assert sql("select to_regclass('identity.accounts') is null") == "t"
            compose("exec", "-T", "-u", "postgres", "database", "pg_restore", "--exit-on-error",
                    "--single-transaction", "-d", env["DB_NAME"], data=restored)
            assert migrate("history") == original
            assert migrate("inspect") == before
            assert sql("set role imageboard_api; select username from identity.accounts") == "fixture"
            assert sql("select has_schema_privilege('imageboard_api','identity','CREATE')") == "f"
            with urlopen(f"http://127.0.0.1:{env['EXPORTER_PORT']}/metrics", timeout=10) as metrics:
                assert b"pg_up 1" in metrics.read(), "Нет соединения экспортёра"
            print("OK: empty volume, restore, permissions, history, exporter. Seconds:",
                  round(time.monotonic() - started, 2))
            # Одноразовая восстановленная база. Чужая версия должна остановить даже прямой Up.
            sql("insert into users.goose_db_version(version_id,is_applied) values (20990101000000,true)")
            damaged = migrate("inspect")
            for mode in ("plan", "release"):
                try:
                    migrate(mode)
                except subprocess.CalledProcessError:
                    pass
                else:
                    raise AssertionError("Принята неизвестная версия")
                assert migrate("inspect") == damaged
            print("OK отказ до DDL при расхождении истории")
        finally:
            compose("down", "--timeout", "4")
            if env["DB_VOLUME"] == recovered:
                docker("volume", "rm", recovered)
            docker("volume", "rm", volume)


if __name__ == "__main__":
    trial(sys.argv[1])
