"""Гипервизор, синтетические входы и независимое наблюдение трёх ВМ."""
import base64
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time

import run
import health
import recovery
import replace
import restore_db
from install import inspect
from lab import acceptance, replacement, restore, trial
from lab.boot import LAB, PROFILE, KEYS, DISKS, ROLES, boot
from lab.matrix import compare
from lab.replacement import connected
from manifest import APP, DB, MON

EXCHANGE = Path("/exchange")
FIXTURES = EXCHANGE / "fixtures"
LAST = LAB / "last.json"


def serve():
    profile = boot()
    trial.credentials(profile)
    acceptance.setup(restore.OWNER)
    data = dict(version="v1.2.3", sha=acceptance.SHA, images=acceptance.registry(), run="local",
                schema=json.loads(Path("../release/migrations.json").read_text()))
    external = FIXTURES / "external"
    (external / "demo/keys").mkdir(parents=True)
    for name in ("lab.invalid.crt", "lab.invalid.key", "ghcr.io.crt", "issuer",
                 "demo/keys/release", "demo/keys/release.wg"):
        shutil.copyfile(LAB / name, external / name)
    (external / "manifest.json").write_text(json.dumps(data))
    (FIXTURES / "gate").write_text(replace.OPEN)
    shutil.copyfile(restore.OWNER, EXCHANGE / "owner.age")
    first = EXCHANGE / "a"
    (first / "keys").mkdir(parents=True)
    (first / "state").mkdir()
    for item in PROFILE.glob("*.yml"):
        shutil.copyfile(item, first / item.name)
    for host in profile["nodes"].values():
        key = host["key"]
        shutil.copyfile(KEYS / key, first / "keys" / key)
    print("OK подготовлены синтетические входы", flush=True)
    (EXCHANGE / "ready").touch()
    threading.Event().wait()


def snapshot():
    observed = {}
    with connected() as nodes:
        for name, node in nodes.items():
            raw = inspect(node, r"""
docker ps -aq --no-trunc | xargs -r docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}} {{.Id}} {{.State.StartedAt}} {{.RestartCount}}'
echo volumes
docker volume ls -q | sort | xargs -r docker volume inspect -f '{{.Name}} {{.CreatedAt}}'
""", "evidence")
            rows, volumes = raw.split("volumes")
            services = {}
            for row in rows.strip().splitlines():
                service, identity, started, count = row.split()
                assert service not in services
                services[service] = [identity, started, int(count)]
            assert services
            observed[name] = dict(services=services, volumes=volumes.strip().splitlines())
        inspect(nodes[MON], """systemctl is-active --quiet imageboard-backup.timer
systemctl is-enabled --quiet imageboard-backup.timer""", "timer")
        point = LAB / "point.json"
        if point.exists():
            expected = json.loads(point.read_text())
            assert restore_db.stamp(nodes[DB]) == expected["last_attempt_at"]
            assert inspect(nodes[MON], f"ls -1 {restore.ARCHIVES}", "archive") == expected["archive"]
        else:
            inspect(nodes[DB], "test ! -e /var/lib/imageboard-last-dump", "no_dump")
            inspect(nodes[MON], f'test -z "$(ls -A {restore.ARCHIVES})"', "no_archive")
    assert set(observed) == set(ROLES)
    return observed


def measure(case):
    assert (FIXTURES / "gate").read_text() == replace.OPEN
    current = snapshot()
    changed = []
    new = {}
    if case in ("installed", "reboot"):
        new = {n: len(item["services"]) for n, item in current.items()}
    else:
        target = case if case in ROLES else None
        changed = compare(json.loads(LAST.read_text()), current, target)
        if target:
            new[target] = len(current[target]["services"])
        expected = {"drift": [APP + "/ib-telemetry"], DB: [APP + "/api"]}.get(case, [])
        print("Наблюдение", case, "изменены", changed, "созданы", new, flush=True)
        assert changed == expected, case
    LAST.write_text(json.dumps(current))
    print("OK", case, "запуски на существующих узлах", len(changed), "новые", new, flush=True)


def handover():
    trial.reboot(replacement.profile())
    for i in range(60):
        try:
            health.https("lab.invalid")
            break
        except run.Blocked:
            if i == 59:
                raise
            time.sleep(5)
    with connected() as nodes:
        demo = nodes[APP].inventory["all"]["vars"]["profiles"]["demo"]
        health.api_probe(nodes[APP], demo["api_port"], "ready")
        inspect(nodes[APP], "systemctl is-active --quiet certbot.timer", "certificate_timer")
    measure("reboot")
    replacement.seed()
    with connected() as nodes:
        inspect(nodes[APP], "echo '# VM drift' >>/srv/imageboard/staging/monitoring/agent.yml", "fixture")
    shutil.copyfile(PROFILE / "continuity.yml", EXCHANGE / "b/continuity.yml")


def lose(target, directory):
    if target == DB:
        restore.lose_database(json.loads((LAB / "checkpoint.json").read_text()))
    else:
        if target == MON:
            state = replace.read_state(PROFILE / "state/install.json")
            (LAB / "old_receiver").write_text(state["material"]["files"]["monitoring"]["pull"])
            name = json.loads((LAB / "point.json").read_text())["archive"]
            with connected() as nodes:
                encrypted = inspect(nodes[MON], f"base64 {restore.ARCHIVES}/{name}", "copy")
            folder = directory / "archives"
            folder.mkdir()
            (folder / name).write_bytes(base64.b64decode(encrypted))
            assert recovery.archives(folder) == [name]
        replacement.isolate(target)
    key = replacement.profile()["replacement"]["key"]
    shutil.copyfile(KEYS / key, directory / "keys" / key)
    for item in ("profile.yml", "replace.yml"):
        shutil.copyfile(PROFILE / item, directory / item)


def verify(case):
    if case == MON:
        replacement.old_receiver_denied((LAB / "old_receiver").read_text())
    if case in ROLES:
        assert (DISKS / (case + ".raw")).is_file()
        probe = replace.read_state(PROFILE / "state/recovery.json")["probe"]
        recovery.check_probe("lab.invalid", probe)
        if case == DB:
            point = json.loads((LAB / "point.json").read_text())
            with connected() as nodes:
                assert inspect(nodes[DB], restore.LATEST, "restored").split("|")[0] == point["checkpoint"]
                inspect(nodes[DB], """read -r prior </var/lib/imageboard-last-dump
out=$(echo "scheduled $(date +%s)" | /usr/local/sbin/imageboard-dump) && exit 1 || test "$?" = 75
test "$out" = WAIT
test "$prior" = "$(cat /var/lib/imageboard-last-dump)" """,
                        "throttle")
            login = recovery.login_probe("lab.invalid", run.read_yaml(PROFILE / "continuity.yml"))
            assert login["user"] == probe["user"]
            recovery.request("lab.invalid", "posts", probe["cookie"], dict(communityId=None, text="После возврата"))
    measure(case)


def exercise(pc, case):
    assert pc in ("a", "b") and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    directory = EXCHANGE / pc
    shutil.copytree(directory, PROFILE, dirs_exist_ok=True, copy_function=shutil.copyfile)
    if case == "handover":
        handover()
    elif case == "checkpoint":
        (LAB / "checkpoint.json").write_text(json.dumps(restore.checkpoint()))
    elif case == "paused":
        assert (FIXTURES / "gate").read_text().startswith("replace-")
        with connected() as nodes:
            demo = nodes[APP].inventory["all"]["vars"]["profiles"]["demo"]
            assert restore_db.api_status(nodes[APP], demo)[1] == "exited"
        print("OK после COMMIT запись и выпуски закрыты")
    elif case.startswith("lose-"):
        lose(case[5:], directory)
    else:
        verify(case)


if __name__ == "__main__":
    assert __debug__ and Path("/.dockerenv").exists()
    if sys.argv[1:] == ["serve"]:
        serve()
    else:
        exercise(*sys.argv[1:])
