"""Владелец восстановления. Закрытые ключи читаются только локально, в Docker передаётся поток pg_restore."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from images import REVISION, validate
from schema import ARCHIVE, DAY, TTL, compare, digest, ensure, read, signed_bytes, validate_report

PHASES = ("bootstrap", "identity", "users", "communities", "posts", "comments", "voting",
          "moderation", "reading_history")


def docker(*args, stream=None):
    return subprocess.run(["docker", "--host", "unix:///var/run/docker.sock", *args], stdin=stream,
                          capture_output=True, timeout=3600, check=True).stdout


def restore(container, archive, identity):
    # Один и тот же открытый файл для проверки и чтения. При ошибке age отчёт не выдаётся.
    with archive.open("rb") as source:
        ensure(hashlib.file_digest(source, "sha256").hexdigest() == archive.name[20:84])
        source.seek(0)
        with subprocess.Popen(["age", "-d", "-i", identity], stdin=source, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as reader:
            try:
                docker("exec", "-i", container, "pg_restore", "-U", "postgres", "--exit-on-error",
                       "--single-transaction", "-d", "trial", stream=reader.stdout)
                ensure(reader.wait(timeout=60) == 0)
            finally:
                if reader.poll() is None:
                    reader.kill()


def rehearse(data, source, archive, identity):
    validate(data, "ghcr.io/sirkor1/imageboard")
    image = data["images"]["migrator"]
    meta, = json.loads(docker("image", "inspect", image))
    ensure(image in meta["RepoDigests"] and meta["Config"]["Labels"][REVISION] == data["sha"])
    args = ["run", "--pull", "never", "--rm"]
    # Пустой анонимный том. Не принимаем DSN, имя существующей БД, путь к тому или команду извне.
    container = docker(*args, "--network", "none", "-d", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                       "-e", "POSTGRES_DB=trial", "postgres:18").decode().strip()
    try:
        for _ in range(90):
            try:
                docker("exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "trial")
                break
            except subprocess.CalledProcessError:
                time.sleep(1)
        else:
            raise TimeoutError()
        roles = ["ib_" + phase for phase in PHASES] + ["imageboard_api", "ib_exporter", "ib_backup"]
        sql = "CREATE ROLE ib_clients NOLOGIN;" + "".join(
            f"CREATE ROLE {role} LOGIN IN ROLE ib_clients;" for role in roles)
        docker("exec", container, "psql", "-U", "postgres", "-Xq", "-v", "ON_ERROR_STOP=1", "-d", "trial",
               "-c", sql + "ALTER DATABASE trial OWNER TO ib_bootstrap")
        restore(container, archive, identity)
        flags = [*args, "--network", "container:" + container]
        for phase in PHASES:
            flags.extend(["-e", f"IMAGEBOARD_DSN_{phase.upper()}=postgres://ib_{phase}@127.0.0.1/trial?sslmode=disable"])

        def check(expected):
            compare(expected, expected, json.loads(docker(*flags, image, "-phase", "history")))
            return json.loads(docker(*flags, image, "-phase", "inspect"))

        before = check(source)
        docker(*flags, image, "-phase", "release")
        return before, check(data["schema"])
    finally:
        docker("rm", "-f", "-v", container)


def issue(plan, base, archive, identity, signer):
    from cryptography.hazmat.primitives.serialization import load_ssh_private_key
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    data = plan["manifest"]
    ensure(set(plan) == {"manifest", "notes"} and data["previousRelease"] == base["version"])
    source = base["schema"]
    ensure(compare(data["schema"], source, list(source)))
    match = ARCHIVE.fullmatch(archive.name)
    ensure(match and not archive.is_symlink() and archive.is_file()
           and 0 <= time.time() - int(match[1]) / 10**9 < DAY)
    key = load_ssh_private_key(signer.read_bytes(), password=None)
    ensure(isinstance(key, Ed25519PrivateKey))
    before, after = rehearse(data, source, archive, identity)
    now = int(time.time())
    proof = dict(plan=digest(plan), environment="staging", version=data["version"],
                 source=digest(source), target=digest(data["schema"]), archive=archive.name,
                 issued=now, expires=min(now + TTL, int(match[1]) // 10**9 + DAY), before=before, after=after)
    validate_report(dict(manifest=data, plan=digest(plan), source=source), proof, now)
    return base64.b64encode(key.sign(signed_bytes(proof)) + json.dumps(proof).encode()).decode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "base", "archive", "identity", "signer"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        print(issue(read(args.plan), read(args.base), args.archive, args.identity, args.signer))
    except Exception as exc:
        sys.exit("Отчёт не выдан · " + type(exc).__name__)
