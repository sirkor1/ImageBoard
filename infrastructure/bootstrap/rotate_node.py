"""Один шаг ротации. Запуск из роли владельца, значения принимает только через stdin."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time


RELEASE = Path("/etc/imageboard-release")
CURRENT = Path("/opt/imageboard/current")


def check(ok):
    if not ok:
        raise ValueError("rotation_failed")


def call(*args, raw="", cwd=None):
    return subprocess.run(args, input=raw, cwd=cwd, text=True, capture_output=True,
                          timeout=200, check=True).stdout.strip()


def expect(path, before, desired):
    check(not path.is_symlink() and path.is_file())
    current = path.read_bytes()
    check(hashlib.sha256(current).hexdigest() == before or current == desired.encode())


def put(path, content, user="root", mode=0o600, group=None):
    check(not path.is_symlink() and (not path.exists() or path.is_file()))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        try:
            out.write(content)
            out.flush()
            os.fchown(out.fileno(), pwd.getpwnam(user).pw_uid, pwd.getpwnam(group or user).pw_gid)
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
            os.replace(out.name, path)
            directory = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(out.name).unlink(missing_ok=True)


def fence(step, data):
    path = RELEASE / "rotation"
    check(re.fullmatch("[0-9a-f]{32}", data["id"]) and not path.is_symlink())
    if path.exists():
        check(path.read_text() == data["id"])
    if step == "begin":
        put(path, data["id"])
    else:
        check(step == "end")
        path.unlink()


def sql(config, statement):
    container = config["project"] + "-db-database-1"
    return call("docker", "exec", "-i", "-u", "postgres", container, "psql", "-XAtq",
                "-v", "ON_ERROR_STOP=1", "-d", config["db"], raw=statement + ";\n")


def install(config, data, *names):
    for name in names:
        put(Path(config["root"]) / "secrets" / name, data[name])
    container = config["project"] + "-db-database-1"
    if config["kind"] == "postgres-tls":
        for attempt in range(24):
            status = json.loads(call("docker", "inspect", container))[0]["State"]["Status"]
            if status == "exited" and attempt == 0:
                call("docker", "start", container)
            if status == "running" and subprocess.run(
                    ["docker", "exec", container, "pg_isready", "-h", "127.0.0.1"],
                    capture_output=True, timeout=8).returncode == 0:
                break
            time.sleep(2)
        else:
            raise ValueError("db_restart")
    for name in names:
        call("docker", "exec", config["project"] + "-db-database-1", "install", "-o", "postgres",
             "-g", "postgres", "-m", "0600", "/input/" + name, "/run/ib/" + name)


def postgres(config, step, data):
    old, new = data["old"], data["new"]
    check({old, new} == {"imageboard_api", "imageboard_api_b"})
    if step == "prepare":
        matches = re.findall("^" + new + "=([a-f0-9]{64})$", data["roles.env"], re.MULTILINE)
        check(len(matches) == 1)
        sql(config, f"""
BEGIN;
DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='imageboard_api_b') THEN
   CREATE ROLE imageboard_api_b NOLOGIN IN ROLE ib_clients;
   GRANT imageboard_api TO imageboard_api_b WITH INHERIT TRUE, SET FALSE;
   COMMENT ON ROLE imageboard_api_b IS 'ImageBoard alternate API login';
 END IF;
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{old}' AND rolcanlogin)
    OR NOT EXISTS (SELECT FROM pg_roles WHERE rolname='imageboard_api_b'
       AND shobj_description(oid,'pg_authid')='ImageBoard alternate API login')
    OR EXISTS (SELECT FROM pg_roles WHERE rolname IN ('{old}','{new}') AND
               (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
    OR NOT pg_has_role('imageboard_api_b','imageboard_api','USAGE')
    OR pg_has_role('{new}','ib_backup','MEMBER')
    OR has_schema_privilege('{new}','identity','CREATE')
    OR NOT has_table_privilege('{new}','posts.posts','SELECT') THEN
    RAISE EXCEPTION 'api_role';
 END IF;
END $$;
COMMIT""")
        # psql вычисляет verifier на клиенте. Пароль не попадает в текст запроса pg_stat_activity.
        call("docker", "exec", "-i", "-u", "postgres", config["project"] + "-db-database-1",
             "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-d", config["db"], "-c",
             "\\password " + new, raw=(matches[0] + "\n") * 2)
        sql(config, f"ALTER ROLE {new} LOGIN")
        check(call("docker", "exec", "-i", "-u", "postgres", config["project"] + "-db-database-1",
                   "sh", "-ec", 'read -r PGPASSWORD; export PGPASSWORD PGSSLMODE=require; '
                   'exec psql -XAtq -h 127.0.0.1 -U "$1" -d "$2" -c "select 1"',
                   "probe", new, config["db"], raw=matches[0] + "\n") == "1")
        return
    check(step in ("verify", "confirm", "retire"))
    check(sql(config, f"select exists(select from pg_stat_activity join pg_stat_ssl using(pid) "
                      f"where ssl and usename='{new}')") == "t")
    if step == "retire":
        sql(config, f"ALTER ROLE {old} NOLOGIN PASSWORD NULL; "
                    f"SELECT pg_terminate_backend(pid,5000) FROM pg_stat_activity WHERE usename='{old}'")
        install(config, data, "roles.env")
    if step == "confirm":
        check((Path(config["root"]) / "secrets/roles.env").read_text() == data["roles.env"])
        check(sql(config, f"select not rolcanlogin and rolpassword is null and not exists "
                          f"(select from pg_stat_activity where usename='{old}') "
                          f"from pg_authid where rolname='{old}'") == "t")


def activate_api(root, data):
    check(re.fullmatch(r"PGPASSWORD=[a-f0-9]{64}\n(PGUSER=imageboard_api_b\n)?", data["api.env"]))
    # Compose сверяет фактическую конфигурацию и при повторе не пересоздаёт работающий API.
    put(root / "secrets/api.env", data["api.env"], "ib_release")
    call("runuser", "-u", "ib_release", "--", "/usr/bin/python3", "-IB", "-c", """
import sys
sys.path.insert(0, "scripts/release")
import deploy
root = deploy.Path(sys.argv[1])
data = deploy.read(root / "state/current.json")
deploy.compose(root, data, "up", "-d", "--no-deps", "--pull", "never", "api")
port = deploy.read(root / "config.json")["apiPort"]
deploy.wait_http(f"http://127.0.0.1:{port}/health/ready", healthy=True)
""", str(root), cwd=CURRENT)


def tls(config, root, step, data):
    if config["node"] == "DB-01":
        check(step == "activate")
        install(config, data, "server.crt", "server.key")
        check(sql(config, "select pg_reload_conf()") == "t")
    else:
        check(step == "confirm")
        context = ssl.create_default_context(cafile=str(root / "secrets/pg-ca.pem"))
        address = config["db_ip"]
        with socket.create_connection((address, config["port"]), timeout=10) as conn:
            conn.sendall(bytes.fromhex("0000000804d2162f"))
            check(conn.recv(1) == b"S")
            with context.wrap_socket(conn, server_hostname=address) as session:
                check(hashlib.sha256(session.getpeercert(binary_form=True)).hexdigest() == data["digest"])


def registry(root, step, data):
    config = RELEASE / "config.json"
    auth = data["auth"]
    check(set(auth["auths"]) == {"ghcr.io"} and set(auth["auths"]["ghcr.io"]) == {"auth"})
    if step == "probe":
        images = json.loads((root / "state/current.json").read_text())["images"]
        with tempfile.TemporaryDirectory(dir="/run") as tmp:
            os.chown(tmp, pwd.getpwnam("ib_release").pw_uid, -1)
            put(Path(tmp) / "config.json", json.dumps(auth), "ib_release")
            for name in ("api", "web", "migrator"):
                ref = images[name]
                check(re.fullmatch(r"ghcr\.io/sirkor1/imageboard/" + name + "@sha256:[0-9a-f]{64}", ref))
                call("runuser", "-u", "ib_release", "--", "docker", "--config", tmp, "pull", ref)
    elif step == "activate":
        put(config, json.dumps(auth), mode=0o640, group="ib_release")
    else:
        check(step == "confirm" and json.loads(config.read_text()) == auth)


def staging(device, step, data):
    peer, ssh = data["peer"], data["ssh"]
    check(re.fullmatch(r"[a-zA-Z0-9+/]{43}=", peer) and re.fullmatch(r"ssh-ed25519 [a-zA-Z0-9+/]{68}", ssh))
    keys = Path("/etc/ssh/imageboard/ib_release")
    config = Path("/etc/wireguard") / (device + ".conf")
    current, trial = "10.20.0.3/32", "10.20.0.4/32"
    peers = dict(line.split(None, 1) for line in call("wg", "show", device, "allowed-ips").splitlines())
    previous = next((p for p, address in peers.items() if address == current), None)
    check(all(trial not in v or key == peer for key, v in peers.items()))
    check(peer not in peers or peers[peer] in (current, trial))
    authorized = keys.read_text().splitlines() if keys.exists() else []
    line = 'from="10.20.0.4",restrict,command="/usr/bin/echo imageboard staging" ' + ssh
    if step == "prepare":
        check(previous != peer and all(ssh not in k for k in authorized if k != line))
        call("wg", "set", device, "peer", peer, "allowed-ips", trial)
        call("ip", "route", "replace", trial, "dev", device)
        if line not in authorized:
            put(keys, "\n".join(authorized + [line]) + "\n", mode=0o644)
        return
    check(step in ("activate", "revoke"))
    revoke = step == "revoke"
    if revoke:
        check(previous != peer and all(ssh not in k for k in authorized))
        keys.unlink(missing_ok=True)
        subprocess.run(["pkill", "-KILL", "-u", "ib_release", "-x", "sshd"], check=False)
    text = re.sub(r"(?ms)^# BEGIN ImageBoard staging\n.*?^# END ImageBoard staging\n?", "", config.read_text())
    if not revoke:
        text = text.rstrip() + "\n# BEGIN ImageBoard staging\n[Peer]\nPublicKey = " + peer + \
            "\nAllowedIPs = " + current + "\n# END ImageBoard staging\n"
    put(config, text)
    if previous and previous != peer:
        call("wg", "set", device, "peer", previous, "remove")
    if not revoke:
        call("wg", "set", device, "peer", peer, "allowed-ips", current)
        call("ip", "route", "replace", current, "dev", device)
        if call("ip", "route", "show", trial, "dev", device):
            call("ip", "route", "del", trial, "dev", device)
        put(keys, 'from="10.20.0.3",restrict,command="/opt/imageboard/current/infrastructure/access/entry.sh staging" '
            + ssh + "\n", mode=0o644)


def main(config):
    root, kind, step, data = (config[k] for k in ("root", "kind", "step", "data"))
    root = Path(root)
    check(root == Path("/srv/imageboard/staging") and root.resolve() == root)
    check((root / "secrets").resolve() == root / "secrets")
    for name in ({"postgres-api": ("api.env",) if config["node"] == "APP-01" else ("roles.env",),
                  "postgres-tls": ("server.key", "server.crt")}.get(kind, ())):
        if step in ("preflight", "prepare", "activate", "retire"):
            expect(root / "secrets" / name, data["before"][name], data[name])
    if step == "preflight":
        check(kind in ("postgres-api", "postgres-tls"))
        return
    if kind == "postgres-tls":
        tls(config, root, step, data)
    elif config["node"] == "DB-01":
        check(kind == "postgres-api")
        postgres(config, step, data)
    elif kind == "postgres-api":
        if step == "activate":
            activate_api(root, data)
        else:
            check(step == "verify" and (root / "secrets/api.env").read_text() == data["api.env"])
            live = json.loads(call("docker", "inspect", config["project"] + "-app-api-1"))[0]
            check(live["State"]["Running"] and all(row in live["Config"]["Env"]
                                                   for row in data["api.env"].splitlines()))
    elif kind == "registry":
        registry(root, step, data)
    elif kind == "staging":
        staging(config["device"], step, data)
    else:
        check(kind == "fence")
        fence(step, data)


if __name__ == "__main__":
    main(json.load(sys.stdin))
