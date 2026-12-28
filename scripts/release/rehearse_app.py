"""Установка, обновление и фактический отказ на временном стенде Docker."""
from contextlib import contextmanager
from pathlib import Path
import socket
import subprocess
import sys

from deploy import actual, compose, deploy, locked
from rehearse import approve_fixture, docker, sandbox
from rollback import rollback
from schema import catalog, read, save


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def app(data):
    with sandbox() as (root, sql):
        config = read(root / "config.json")
        project = config["network"]
        keys = project + "-keys"
        api, web = port(), port()
        config.update(project=project, keys=keys, apiPort=api, webPort=web,
                      login=f"http://127.0.0.1:{web}/login")
        save(root / "config.json", config)
        docker("volume", "create", keys)
        try:
            docker("run", "--rm", "-v", keys + ":/keys", "alpine:3.20", "chown", "1654:1654", "/keys")
            with locked(root):
                yield root, sql
        finally:
            compose(root, data, "down", "--timeout", "3")
            docker("volume", "rm", keys)


def exercise(first, second, repository):
    with app(first) as (root, sql):
        approve_fixture(root, first)
        deploy(root, first, repository)
        sql("""SET ROLE imageboard_api;
            INSERT INTO identity.accounts(id,username,normalized_username,password_hash)
                VALUES (gen_random_uuid(),'fixture','FIXTURE','synthetic');""")
        archive = root / "state/published"
        archive.mkdir()
        save(archive / (first["version"] + ".json"), first)
        approve_fixture(root, second)
        deploy(root, second, repository)
        save(archive / (second["version"] + ".json"), second)
        assert sql("SET ROLE imageboard_api; SELECT count(*) FROM identity.accounts") == "1"
        assert read(root / "state/previous.json") == first
        config = read(root / "config.json")
        blocker = config["project"] + "-blocker"
        busy = port()
        docker("run", "-d", "--rm", "--name", blocker, "-p", f"127.0.0.1:{busy}:3000", "alpine:3.20", "sleep", "180")
        try:
            save(root / "config.json", dict(config, webPort=busy))
            try:
                deploy(root, first, repository)
            except subprocess.CalledProcessError:
                assert read(root / "state/current.json") == second
                assert actual(root, first).get("web", {}).get("status") != "running"
            else:
                raise AssertionError("Ожидался конфликт порта")
        finally:
            save(root / "config.json", config)
            docker("stop", "-t", "1", blocker)
        proof = rollback(root, second["version"], repository, "local-rollback")
        assert proof["result"] == "verified"
        assert proof["actualVersion"] == second["version"]
        assert sql("SET ROLE imageboard_api; SELECT count(*) FROM identity.accounts") == "1"
        assert len(list(archive.glob("*.json"))) == 2
        # Отдельный снимок до появления одной из обязательных схем.
        prior = dict(first, version="v0.0.1", schema=dict(first["schema"]))
        prior["schema"].pop(next(iter(prior["schema"])))
        save(archive / "v0.0.1.json", prior)
        try:
            rollback(root, "v0.0.1", repository, "local-incompatible")
        except ValueError as error:
            assert "несовместима" in str(error)
        else:
            raise AssertionError("Ожидался отказ отката на несовместимую версию")
        assert actual(root, second) == proof["actual"]
        print("OK: install, update, conflict, rollback, incompatible schema, preserved data and history")


if __name__ == "__main__":
    def release(path, version):
        return dict(read(Path(path)), version=version, run="local", schema=catalog())

    exercise(release(sys.argv[1], "v0.1.0"), release(sys.argv[2], "v0.2.0"), sys.argv[3])
