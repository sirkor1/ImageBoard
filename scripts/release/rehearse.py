"""Испытание на одноразовой PostgreSQL. Не читает конфигурацию рабочих окружений."""
from contextlib import contextmanager
from pathlib import Path
import secrets
from datetime import datetime, timedelta, timezone
import subprocess
import sys
import tempfile
import time

from schema import catalog, current, digest, migrate, migrator, read, release_plan, save


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, **kwargs)


@contextmanager
def sandbox():
    network = "trial-" + secrets.token_hex(6)
    db = network + "-db"

    def sql(statement):
        return docker("exec", "-i", db, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                      "-U", "postgres", "-d", "imageboard", input=statement,
                      text=True, stdout=subprocess.PIPE).stdout.strip()

    with tempfile.TemporaryDirectory(prefix="imageboard-rehearsal-") as folder:
        root = Path(folder)
        (root / "state").mkdir()
        docker("network", "create", network)
        try:
            docker("run", "-d", "--rm", "--network", network, "--name", db,
                   "-e", "POSTGRES_DB=imageboard", "-e", "POSTGRES_PASSWORD=" + secrets.token_hex(),
                   "postgres:18")
            for _ in range(60):
                try:
                    docker("exec", db, "pg_isready", "-h", "127.0.0.1", "-U", "postgres",
                           stdout=subprocess.DEVNULL)
                    break
                except subprocess.CalledProcessError:
                    time.sleep(1)
            else:
                raise TimeoutError("PostgreSQL 18")
            save(root / "config.json", {"network": network})
            password = secrets.token_hex()
            sql(f"CREATE ROLE imageboard_api LOGIN PASSWORD '{password}'")
            (root / "api.env").write_text(f"PGPASSWORD={password}\n")
            with (root / "roles.env").open("w") as env:
                for phase in sorted({k.split("/")[0] for k in catalog()}):
                    password = secrets.token_hex()
                    sql(f"CREATE ROLE ib_{phase} LOGIN PASSWORD '{password}'")
                    print(f"IMAGEBOARD_DSN_{phase.upper()}=postgres://ib_{phase}:{password}@{db}/imageboard?sslmode=disable", file=env)
            sql("ALTER DATABASE imageboard OWNER TO ib_bootstrap")
            yield root, sql
        finally:
            subprocess.run(["docker", "stop", "-t", "2", db])
            docker("network", "rm", network)


def approve_fixture(root, data):
    # Только одноразовая БД, созданная sandbox(). Не является подтверждением для APP-01.
    if not any(item["risk"] == "breaking" for item in data["schema"].values()):
        return
    _, pending = release_plan(root, data["images"]["migrator"], data["schema"])
    if any(data["schema"][k]["risk"] == "breaking" for k in pending):
        save(root / "approval.json", dict(
            plan=digest([root.name, data["sha"], data["schema"], pending]), point="fixture",
            verified=True, approved=True, expires=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()))


def failure_and_retry(data):
    with sandbox() as (root, sql):
        sql("""CREATE FUNCTION block_users() RETURNS event_trigger LANGUAGE plpgsql AS $$
              BEGIN IF current_user='ib_users' THEN RAISE EXCEPTION 'fixture'; END IF; END $$;
              CREATE EVENT TRIGGER block_users ON ddl_command_start EXECUTE FUNCTION block_users();""")
        approve_fixture(root, data)
        try:
            migrate(root, data)
        except subprocess.CalledProcessError:
            pass
        else:
            raise AssertionError("Ожидался отказ Users")
        image = data["images"]["migrator"]
        actual = migrator(root, image, "history")
        assert {k.split("/")[0] for k in actual} == {"bootstrap", "identity"}
        assert not (root / "state/schema.json").exists()
        assert sql("SELECT count(*) FROM pg_tables WHERE schemaname='users' AND tablename='profiles'") == "0"
        # Имитация подтверждения только для созданной выше одноразовой БД с известной точкой отказа.
        state = root / "state"
        assert read(state / "uncertain.json")["source"] == {}
        save(state / "schema.json", {k: data["schema"][k] for k in actual})
        (state / "uncertain.json").replace(state / "fixture-failure.json")
        approve_fixture(root, data)
        sql("""DROP EVENT TRIGGER block_users;
            SET ROLE imageboard_api;
            INSERT INTO identity.accounts(id,username,normalized_username,password_hash)
                VALUES (gen_random_uuid(),'fixture','FIXTURE','synthetic');""")
        migrate(root, data)
        migrate(root, data)
        assert current(root, image) == data["schema"]
        assert sql("SET ROLE imageboard_api; SELECT count(*) FROM identity.accounts") == "1"
        assert sql("SELECT has_schema_privilege('imageboard_api','identity','CREATE')") == "f"
        print("OK: partial failure, upgrade with data, repeat, privileges")


if __name__ == "__main__":
    failure_and_retry(dict(read(Path(sys.argv[1])), schema=catalog()))
