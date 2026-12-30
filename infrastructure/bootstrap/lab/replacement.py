"""Поочерёдная потеря APP и MON. Одновременно работает не более трёх одноразовых ВМ."""
import base64
from contextlib import contextmanager, ExitStack
import hashlib
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import shlex
import time
from unittest.mock import patch

import yaml

from lab.acceptance import main as install
from lab.boot import DISKS, LAB, PROFILE, ROLES, command, ssh_key, start, wait_ssh
from lab.maintenance import execute
from lab.services import prepare_images
from lab.trial import access, denied, run
from install import inspect
from manifest import APP, DB, MON
import recovery
import replace


def profile():
    return run.read_yaml(PROFILE / "profile.yml")


@contextmanager
def connected():
    effective, policy = replace.resolve(profile(), PROFILE, PROFILE / "state", None)
    inventory = run.read_yaml(PROFILE / "inventory.yml")
    hosts, configs = run.inputs(effective, inventory, "Reconcile", None)
    configs[DB]["project"] = inventory["all"]["vars"]["profiles"]["demo"]["project"]
    peers = access.permissions(policy, hosts, None)
    with ExitStack() as stack:
        nodes = {}
        for name, host in hosts.items():
            node = access.Machine(name, host, configs[name], PROFILE, PROFILE / "state", peers, inventory)
            stack.enter_context(access.tunnel(name, host, node.keys))
            nodes[name] = node
        yield nodes


def seed():
    credentials = dict(username="lab_" + secrets.token_hex(5), password=secrets.token_hex(18))
    domain = "lab.invalid"
    recovery.request(domain, "identity/accounts", body=credentials)
    _, header = recovery.request(domain, "identity/session", body=credentials)
    cookie = SimpleCookie(header)["ImageBoard.Session"].value
    for i in range(3):
        recovery.request(domain, "posts", cookie, dict(communityId=None, text=f"Проверка {i}"))
    (PROFILE / "continuity.yml").write_text(yaml.safe_dump(credentials))


def continuity():
    seed()
    result = execute(profile())
    assert result["result"] == "verified" and result["changes"] == [], result.get("reason")
    data = replace.read_state(PROFILE / "state/recovery.json")
    recovery.check_probe("lab.invalid", data["probe"])
    print("OK вне APP сохранены ключи, история, активная сессия и проверенный курсор", flush=True)


def status():
    with connected() as nodes:
        return {name: inspect(m, r"""
docker ps -aq --no-trunc | sort | xargs docker inspect -f '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}'
docker volume ls -q | sort | xargs -r docker volume inspect -f '{{.Name}} {{.CreatedAt}}'
test ! -e /var/lib/imageboard-last-dump
if test -e /srv/imageboard/staging/state/events.jsonl; then
    test "$(wc -l </srv/imageboard/staging/state/events.jsonl)" -eq 1
fi
""", "replace_snapshot") for name, m in nodes.items()}


def archive():
    # Зашифрованный синтетический поток без обращения к PostgreSQL.
    with connected() as nodes:
        data = base64.b64decode(inspect(nodes[DB],
            "printf fixture | age -R /etc/imageboard-backup/recipient | base64", "fixture"))
    assert data.startswith(b"age-encryption.org/v1\n")
    folder = PROFILE / "archives"
    folder.mkdir()
    name = "1700000000000000000-" + hashlib.sha256(data).hexdigest() + ".dump.age"
    (folder / name).write_bytes(data)


def old_receiver_denied(old):
    """Проверка прежнего ключа через SSH -N. Никакого канала для команды выгрузки."""
    with connected() as nodes:
        mon = nodes[MON]
        script = """
dir=$(mktemp -d)
trap 'rm -f "$dir/key" "$dir/log"; rmdir "$dir"' EXIT
umask 077
cat > "$dir/key"
rc=0
timeout 15 ssh -N -F /dev/null -p 2222 -o BatchMode=yes -o IdentitiesOnly=yes \\
    -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/etc/imageboard-backup/known_hosts \\
    -i "$dir/key" ib_dump@""" + nodes[DB].config["ansible_host"] + """ 2>"$dir/log" || rc=$?
test "$rc" = 255 && grep -q 'Permission denied' "$dir/log"
"""
        with mon.connection(True) as root:
            access.cmd("ssh", "-T", "-F", root / "ssh", MON, "sudo -k -S -p '' sh -ec " + shlex.quote(script),
                       data=(mon.keys["password"] + "\n" + old).encode(), reason="old_receiver")
    print("MON-01 OK DB отклонила старый ключ архива без запуска выгрузки", flush=True)


def isolate(target):
    # Диск остаётся на месте. Ждём выхода старого QEMU перед созданием нового.
    assert target in ROLES and Path("/.dockerenv").exists()
    original = profile()
    old = original["nodes"][target]
    new = dict(old, key=old["key"] + "-new", private_mac=old["private_mac"][:-2] + str(41 + ROLES.index(target)),
               host_key=ssh_key(target + "-new"))
    ssh_key(new["key"])
    with connected() as nodes:
        inspect(nodes[target], "systemd-run --on-active=2 /usr/bin/systemctl poweroff", "isolate")
    disk = DISKS / (target + ".raw")
    for _ in range(120):
        if not any(str(disk).encode() in file.read_bytes() for file in Path("/proc").glob("[0-9]*/cmdline")
                   if file.exists() and file.with_name("comm").read_text().startswith("qemu")):
            break
        time.sleep(1)
    else:
        raise AssertionError("Старый узел работает")
    assert disk.is_file()
    for bridge in ("wan", "lan"):
        command("ip", "tuntap", "del", bridge + str(ROLES.index(target)), "mode", "tap")
    start(target, new, replacement=True)
    wait_ssh(target, new)
    original["replacement"] = dict(node=target, **new)
    (PROFILE / "profile.yml").write_text(yaml.safe_dump(original))
    version = json.loads((LAB / "published.json").read_text())["version"] if (LAB / "published.json").exists() else "v1.2.3"
    proof = dict(console=access.pin(new), isolated=access.pin(old), version=version)
    if target == MON:
        proof["archive_loss"] = False
    (PROFILE / "replace.yml").write_text(yaml.safe_dump(proof))
    print(target, "OK прежняя ВМ выключена, отдельный чистый диск, сохранён публичный IP", flush=True)


def github(path, method="GET", body=None):
    gate = LAB / "gate"
    if path == replace.GATE:
        if method == "PATCH":
            gate.write_text(body["value"])
        return {"value": gate.read_text() if gate.exists() else replace.OPEN}
    assert path.startswith("actions/runs?") and method == "GET"
    return {"total_count": 0}


def invoke(target, *, plan=False, consent=True, interrupt=False):
    apply = access.Machine.apply_role
    manifest = replace.read_state(PROFILE / "state/install.json")["manifest"]
    if (LAB / "published.json").exists():
        manifest = json.loads((LAB / "published.json").read_text())

    def offline(machine, phase, **kwargs):
        assert machine.name == target or (
            {target, machine.name} == {APP, MON} and phase == "pin_recovery") or (
            target == MON and machine.name == DB and phase == "authorize_receiver") or (
            target == DB and ((machine.name == APP and phase in ("db_hold", "db_start", "db_restart")) or
                              (machine.name == MON and phase in ("db_pin", "enable_receiver"))))
        apply(machine, phase, **kwargs)
        print(machine.name, phase, "OK", flush=True)
        if phase == "bootstrap":
            prepare_images(machine)
        if interrupt and phase in ("restore_app", "authorize_receiver"):
            raise KeyboardInterrupt()

    with patch.object(run, "INPUT", PROFILE), patch.object(run, "STATE", PROFILE / "state"), \
            patch.object(run, "confirm_reconcile", side_effect=consent if callable(consent) else lambda _: consent), \
            patch.object(replace.Promotion, "request", side_effect=github), \
            patch.object(replace.Promotion, "bundle", return_value=(manifest, None)), \
            patch.object(access.Machine, "apply_role", offline):
        return run.run(profile(), "Replace", target, plan)


def negative(target):
    if target == APP:
        path = PROFILE / "state/recovery.json"
        saved = path.read_bytes()
        try:
            path.unlink()
            denied(lambda: invoke(APP), "missing_recovery")
            path.write_text(json.dumps({**json.loads(saved), "keys": {}}))
            denied(lambda: invoke(APP), "protection_keys")
        finally:
            path.write_bytes(saved)
    else:
        item, = (PROFILE / "archives").iterdir()
        saved = item.read_bytes()
        try:
            item.write_bytes(saved + b"corrupt")
            denied(lambda: invoke(MON), "archive_checksum")
            item.unlink()
            denied(lambda: invoke(MON), "archive_loss_not_confirmed")
        finally:
            item.write_bytes(saved)
    policy = PROFILE / "replace.yml"
    saved = policy.read_bytes()
    try:
        policy.write_text(yaml.safe_dump({**yaml.safe_load(saved), "isolated": "wrong"}))
        denied(lambda: invoke(target), "isolation")
    finally:
        policy.write_bytes(saved)
    assert github(replace.GATE)["value"] == replace.OPEN
    plan = invoke(target, plan=True)
    assert plan["result"] == "planned" and plan["changes"][0] == target
    assert github(replace.GATE)["value"] == replace.OPEN
    print(target, "OK отказы до записи и план", flush=True)


def cutover(target):
    try:
        invoke(target, interrupt=True)
    except KeyboardInterrupt:
        assert github(replace.GATE)["value"].startswith("replace-")
        print(target, "OK обрыв, выпуски остались закрыты", flush=True)
    else:
        raise AssertionError("Обрыв не достигнут")
    finish(target)


def finish(target):
    report = invoke(target)
    assert report["result"] == "verified" and report["resume"]
    assert github(replace.GATE)["value"] == replace.OPEN
    if target == MON:
        assert report["archives"] == 1 and report["backup"] == "present" and not report["archive_loss"]
    print(target, "OK продолжение, старый ключ отклонён, допуск восстановлен", flush=True)


def repeat(target):
    first = status()
    result = invoke(target, consent=False)
    assert result["result"] == "verified" and not result["changes"]
    assert first == status()
    print(target, "OK ноль изменений, новых версий, перезапусков и выгрузок", flush=True)


def alert_recovery():
    """Временно отключить только приватный TAP лабораторного APP от моста."""
    assert Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    assert Path("/sys/class/net/lan0/master").resolve().name == "lan"
    with connected() as nodes:
        mon = nodes[MON]

        def wait(state):
            check = """pid=$(docker inspect -f '{{.State.Pid}}' ib-demo-mon-prometheus-1)
nsenter -t "$pid" -n python3 - <<'PY'
from urllib.request import urlopen
import json, time
for _ in range(55):
    with urlopen('http://127.0.0.1:9090/api/v1/rules?type=alert', timeout=5) as response:
        groups = json.load(response)['data']['groups']
    rule, = [r for g in groups for r in g['rules'] if r['name'] == 'ApiDown']
    if rule['health'] == 'ok' and rule['state'] == '%s':
        break
    time.sleep(5)
else:
    raise SystemExit(1)
PY""" % state
            inspect(mon, check, "alert_" + state, timeout=320)
            print("ApiDown", state, flush=True)

        wait("inactive")
        command("ip", "link", "set", "lan0", "nomaster")
        try:
            wait("firing")
        finally:
            command("ip", "link", "set", "lan0", "master", "lan")
        wait("inactive")


def exercise():
    assert Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    continuity()
    for target in (APP, MON):
        before = status()
        if target == MON:
            archive()
            old = replace.read_state(PROFILE / "state/install.json")["material"]["files"]["monitoring"]["pull"]
        isolate(target)
        negative(target)
        cutover(target)
        if target == MON:
            old_receiver_denied(old)
        after = status()
        assert all((before[n] == after[n]) == (n != target) for n in ROLES)
        repeat(target)
    alert_recovery()
    result = execute(profile())
    assert result["result"] == "verified" and not result["changes"]
    print("OK Reconcile после двух замен", flush=True)


if __name__ == "__main__":
    install()
    exercise()
