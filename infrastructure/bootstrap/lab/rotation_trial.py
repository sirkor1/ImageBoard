"""Проверка смены входов только на изолированной тройке."""
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
from unittest.mock import patch

import yaml

from lab import acceptance, actions_trial, status_trial, release_trial as trial
from lab.boot import LAB, PROFILE, KEYS, command, ssh_key
from lab.registry import ACCESS
from lab.replacement import connected, seed
from lab.restore import OWNER
from lab.trial import denied
from manifest import APP, DB
from install import inspect
import recovery
import reconcile
import rotation


def rotate(target, *, interrupt=None, incident=False):
    request = dict(id=secrets.token_hex(16), target=target, compromised=incident)
    if target == "staging":
        path = PROFILE / "install.yml"
        settings = yaml.safe_load(path.read_text())
        name = "release-" + request["id"]
        private = command("wg", "genkey")
        (KEYS / (name + ".wg")).write_bytes(private)
        settings.update(release_ssh=ssh_key(name), release_peer=command("wg", "pubkey", data=private).decode().strip())
        path.write_text(yaml.safe_dump(settings))
    (PROFILE / "rotation.yml").write_text(yaml.safe_dump(request))
    operator = actions_trial.operator
    if target == "postgres-api":
        files = json.loads((PROFILE / "state/install.json").read_text())["material"]["files"]
        old = files["application"]["api.env"].splitlines()
    pending = PROFILE / "state/rotation.json"
    plan = operator("rotate", plan=True)
    assert plan["result"] == "planned" and not pending.exists()
    print("План", target, plan["steps"], flush=True)
    if interrupt:
        delivery = rotation.delivery

        def disconnect(*args):
            delivery(*args)
            if args[-1] == interrupt:
                raise InterruptedError

        with patch.object(rotation, "delivery", side_effect=disconnect):
            try:
                operator("rotate")
            except InterruptedError:
                pass
            else:
                raise AssertionError("Не проверен обрыв")
        assert pending.exists()
        denied(lambda: operator("register"), "rotation_pending")
        if target == "staging":
            old_access(False)
        with connected() as nodes:
            def independent():
                with reconcile.environment_lock(nodes[APP]):
                    raise AssertionError("Второй профиль обошёл запрет")
            denied(independent, "rotation_pending")
        if target == "postgres-api":
            login_states(2)
            # Во время обрыва закрыт и прямой удалённый вход Infrastructure.
            denied(lambda: actions_trial.invoke(), "APP-01:observe")
            with connected() as nodes:
                inspect(nodes[APP], "docker stop ib-demo-app-api-1", "interrupt_api")
        assert operator("rotate", plan=True)["resume"]
        print("Проверен обрыв", target, interrupt, flush=True)
    result = operator("rotate")
    assert result["result"] == "verified" and not pending.exists()
    assert not operator("rotate")["changes"]
    if target == "staging":
        old_access(False)
        for suffix in ("", ".wg"):
            (KEYS / ("release" + suffix)).write_bytes((KEYS / (name + suffix)).read_bytes())
        old_access(True)
    if target == "postgres-api":
        login_states(1)
        refused_login(old)
    print("OK", target, "инцидент" if incident else "плановая ротация", flush=True)


def refused_login(old):
    user = "imageboard_api_b" if len(old) == 2 else "imageboard_api"
    with connected() as nodes:
        db = nodes[DB]
        with db.connection(True) as root:
            data = (db.keys["password"] + "\n" + old[0].split("=")[1] + "\n").encode()
            cmd = ("sudo -k -S -p '' docker exec -i -u postgres ib-demo-db-database-1 "
                   "sh -ec 'read -r PGPASSWORD; export PGPASSWORD PGSSLMODE=require; "
                   f"exec psql -XAtq -h 127.0.0.1 -U {user} -d imageboard_demo -c \"select 1\"'")
            result = subprocess.run(["ssh", "-T", "-F", root / "ssh", DB, cmd],
                                    input=data, capture_output=True, timeout=30)
            assert result.returncode == 2 and b"authentication failed" in result.stderr


def login_states(count):
    with connected() as nodes:
        query = ("select count(*) from pg_authid where rolname in ('imageboard_api','imageboard_api_b') "
                 "and rolcanlogin and rolpassword is not null")
        result = inspect(nodes[DB], "docker exec -u postgres ib-demo-db-database-1 "
                         'psql -XAtq -d imageboard_demo -c "' + query + '"', "logins")
        assert int(result) == count


def old_access(allowed):
    with connected() as nodes, trial.staging(nodes[APP]) as ssh:
        result = subprocess.run([*ssh, "imageboard-check"], capture_output=True, timeout=55)
        assert (result.returncode == 0 and result.stdout.strip() == b"imageboard staging") if allowed else (
            result.returncode == 255 and not result.stdout)


def exercise():
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    actions_trial.issuer()
    path = PROFILE / "install.yml"
    settings = dict(yaml.safe_load(path.read_text()), enable_releases=True)
    path.write_text(yaml.safe_dump(settings))
    assert actions_trial.operator("register")["result"] == "verified"
    status_trial.update()
    seed()
    probe = recovery.login_probe("lab.invalid", yaml.safe_load((PROFILE / "continuity.yml").read_text()))
    old_access(True)
    first = actions_trial.invoke()
    rotate("postgres-api", interrupt="activate")
    recovery.check_probe("lab.invalid", probe)
    before = actions_trial.invoke()
    assert first["fingerprint"] != before["fingerprint"] and not before["changes"]
    rotate("postgres-tls")
    after = actions_trial.invoke()
    assert before["fingerprint"] != after["fingerprint"] and not after["changes"]
    denied(lambda: actions_trial.invoke(before["fingerprint"]), "stale_plan")
    rotate("postgres-api")
    settings.update(ghcr_user="owner", ghcr_token=secrets.token_hex(24))
    path.write_text(yaml.safe_dump(settings))
    raw = ("owner:" + settings["ghcr_token"]).encode()
    ACCESS.update(credential="Basic " + base64.b64encode(raw).decode())
    try:
        key = ACCESS["credential"]
        ACCESS["credential"] = "Basic invalid"
        denied(lambda: rotate("registry"), "APP-01:rotate_input")
        assert not (PROFILE / "state/rotation.json").exists()
        assert not actions_trial.invoke()["changes"]
        ACCESS["credential"] = key
        rotate("registry")
        assert ACCESS["verified"]
    finally:
        ACCESS.clear()
    rotate("staging")
    rotate("staging", incident=True, interrupt="revoke")
    recovery.check_probe("lab.invalid", probe)
    with connected() as nodes:
        trial.external(nodes)
    assert not actions_trial.invoke()["changes"]
    print("OK DVP-160. Проверены сессия, курсор, TLS, отзыв, поколения и комплект на MON.", flush=True)


if __name__ == "__main__":
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    acceptance.main(OWNER)
    exercise()
