"""Приёмка на настоящих Ubuntu с отдельными ядрами и двумя виртуальными сегментами."""
from contextlib import contextmanager, ExitStack
import hashlib
import socket
import subprocess
import time
from unittest.mock import patch

import yaml

import run
import first_access as access
from operations import Blocked
from lab.boot import PROFILE, KEYS, ROLES, boot, command, ssh_key


def credentials(profile):
    peers = {}
    for user in access.CI:
        key = command("wg", "genkey")
        (KEYS / f"{user}.wg").write_bytes(key)
        peers[user] = {"wireguard": command("wg", "pubkey", data=key).decode().strip(),
                       "ssh": ssh_key(user)}
    (PROFILE / "access.yml").write_text(yaml.safe_dump({
        "console": {name: access.pin(host) for name, host in profile["nodes"].items()},
        "peers": peers}))


def report(profile, plan=False):
    with patch.object(run, "INPUT", PROFILE), patch.object(run, "STATE", PROFILE / "state"), \
            patch.object(run, "confirm_access", return_value=True):
        return run.run(profile, "Install", None, plan)


def machines(profile):
    inventory = run.read_yaml(PROFILE / "inventory.yml")
    hosts, configs = run.inputs(profile, inventory, "Install", None)
    configs["DB-01"] = {**configs["DB-01"],
                        "project": inventory["all"]["vars"]["profiles"]["demo"]["project"]}
    peers = access.permissions(run.read_yaml(PROFILE / "access.yml"), hosts, None)
    return [access.Machine(name, host, configs[name], PROFILE, PROFILE / "state", peers, inventory)
            for name, host in hosts.items()]


def denied(action, reason):
    try:
        action()
    except Blocked as error:
        if reason not in str(error):
            raise
        return
    raise AssertionError(f"Действие неожиданно разрешено: {reason}")


def negative(profile):
    host = profile["nodes"]["APP-01"]
    policy = run.read_yaml(PROFILE / "access.yml")
    with patch.dict(host, {"host_key": profile["nodes"]["MON-01"]["host_key"]}):
        denied(lambda: report(profile), "duplicate_host_key")
    with patch.dict(host, {"private_mac": "02:00:00:00:00:55"}):
        denied(lambda: report(profile), "private_mac")
    with patch.dict(host, {"host_key": ssh_key("false-server")}):
        denied(lambda: report(profile), "console")
        # Даже при ошибке владельца в профиле настоящий SSH должен отвергнуть ключ.
        bad = {**policy, "console": {**policy["console"], "APP-01": access.pin(host)}}
        try:
            (PROFILE / "access.yml").write_text(yaml.safe_dump(bad))
            denied(lambda: report(profile), "host_key")
        finally:
            (PROFILE / "access.yml").write_text(yaml.safe_dump(policy))
    assert report(profile, True)["changes"] == list(ROLES)
    assert not list((PROFILE / "state").iterdir())
    print("OK отказ при подмене ключа, MAC, подтверждения. План без записи")


def disconnect(profile):
    # Обрываем управляющий процесс после применения nftables, до подтверждения.
    apply_role = access.Machine.apply_role

    def interrupt(machine, phase):
        apply_role(machine, phase)
        if phase == "trial":
            raise InterruptedError()

    try:
        with patch.object(access.Machine, "apply_role", interrupt):
            report(profile)
    except InterruptedError:
        pass
    else:
        raise AssertionError("Не достигнут переход на VPN")
    app = machines(profile)[0]
    denied(lambda: app.ssh(False, "true"), "session")
    time.sleep(27)
    assert app.ssh(False, "id -u") == "0"
    print("OK обрыв второго сеанса и возврат только проверенного начального пути")


@contextmanager
def connected(profile):
    nodes = machines(profile)
    with ExitStack() as stack:
        for machine in nodes:
            stack.enter_context(access.tunnel(machine.name, machine.host, machine.keys))
        yield nodes


def reboot(profile):
    with connected(profile) as nodes:
        before = {m.name: m.ssh(True, "cat /proc/sys/kernel/random/boot_id") for m in nodes}
        for m in nodes:
            # Ввод sudo поступает по stdin, вне команды и журнала.
            with m.connection(True) as root:
                command("ssh", "-T", "-F", root / "ssh", m.name,
                        "sudo -k -S -p '' systemd-run --on-active=2s systemctl reboot",
                        data=(m.keys["password"] + "\n").encode())
        time.sleep(15)
        deadline = time.monotonic() + 240
        for m in nodes:
            while time.monotonic() < deadline:
                try:
                    current = m.ssh(True, "cat /proc/sys/kernel/random/boot_id")
                    if current and current != before[m.name] and m.status() == "ready":
                        break
                except Blocked:
                    pass
                time.sleep(2)
            else:
                raise AssertionError(f"{m.name} не восстановил доступ после перезагрузки")
            print(f"OK {m.name} новый boot_id, VPN и SSH после reboot")
            denied(lambda: m.ssh(False, "true"), "session")


def keys():
    return {p.name: hashlib.sha256(p.read_bytes()).digest() for p in (PROFILE / "state").iterdir()}


def check_peers(profile, *, registered=False):
    """Проверить реальные ключи и принудительную команду каждого профиля на каждой машине."""
    for machine in machines(profile):
        destination = access.VPN[machine.name]
        for user, source in access.CI.items():
            command("ip", "link", "add", "ci", "type", "wireguard")
            try:
                command("wg", "set", "ci", "private-key", KEYS / (user + ".wg"),
                        "peer", access.public(machine.keys["server"]), "endpoint",
                        machine.host["address"] + ":51820", "allowed-ips", destination + "/32")
                command("ip", "address", "add", source + "/32", "dev", "ci")
                command("ip", "link", "set", "ci", "up")
                command("ip", "route", "add", destination + "/32", "dev", "ci")
                with machine.connection(True) as root:
                    cli = ["ssh", "-T", "-F", root / "ssh", "-i", KEYS / user]
                    if registered:
                        result = subprocess.run([*cli, "-l", user, machine.name, "id -u"], input=b"{}\n",
                                                capture_output=True, timeout=20)
                        assert result.returncode == 1 and b"infra_request_rejected" in result.stderr
                    else:
                        actual = command(*cli, "-l", user, machine.name, "id -u").strip()
                        assert actual.decode() == user, "Не сработала принудительная команда"
                    other = "ib_plan" if user == "ib_apply" else "ib_apply"
                    for account in (other, "ib_infra"):
                        result = subprocess.run([*cli, "-l", account, machine.name, "true"],
                                                capture_output=True, timeout=20)
                        assert result.returncode == 255 and b"Permission denied" in result.stderr
                # Тот же документированный peer не должен получать доступ к приватному SSH.
                private = machine.config["ansible_host"]
                command("wg", "set", "ci", "peer", access.public(machine.keys["server"]),
                        "allowed-ips", private + "/32")
                command("ip", "route", "add", private + "/32", "dev", "ci")
                try:
                    with socket.create_connection((private, 22), 2):
                        raise AssertionError("Открыт выход за разрешённый адрес")
                except TimeoutError:
                    pass
            finally:
                command("ip", "link", "del", "ci")
        print(f"OK {machine.name} отдельные ключи, запрет shell, чужой роли и лишнего адреса")


def new_target(profile):
    """Замена DB не должна открывать сеанс на APP или MON."""
    host = profile["nodes"]["DB-01"]
    old = {**host, "address": "192.0.2.222", "private_mac": "02:00:00:00:00:99",
           "host_key": ssh_key("retired-db")}
    replacement = {**profile, "nodes": {**profile["nodes"], "DB-01": old},
                   "replacement": {"node": "DB-01", **host}}
    original = (PROFILE / "access.yml").read_text()
    policy = yaml.safe_load(original)
    policy["console"] = {"DB-01": access.pin(host)}
    with patch.object(run, "INPUT", PROFILE), patch.object(run, "STATE", PROFILE / "state"):
        try:
            (PROFILE / "access.yml").write_text(yaml.safe_dump({**policy, "isolated": "wrong"}))
            denied(lambda: run.run(replacement, "Replace", "DB-01", True), "isolation")
            (PROFILE / "access.yml").write_text(yaml.safe_dump({**policy, "isolated": access.pin(old)}))
            result = run.run(replacement, "Replace", "DB-01", True)
            assert result["checked"] == ["DB-01"] and not result["changes"]
        finally:
            (PROFILE / "access.yml").write_text(original)
    print("OK проверка нового узла только DB и отказ без подтверждения изоляции")


def main():
    if {n for _, n in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("В лаборатории не должно быть внешней сети")
    profile = boot()
    credentials(profile)
    negative(profile)
    disconnect(profile)
    assert report(profile)["access"] == "verified"
    print("OK первичный доступ к трём ВМ через Ansible")
    before = keys()
    reboot(profile)
    check_peers(profile)
    new_target(profile)
    assert report(profile)["changes"] == [] and before == keys()
    print("OK повтор без изменений и ротации ключей")


if __name__ == "__main__":
    main()
