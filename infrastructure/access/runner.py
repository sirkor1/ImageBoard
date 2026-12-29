"""Клиент для одноразовой Ubuntu GitHub. Все секреты ограничены одним шагом."""
import ipaddress
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from access import PEERS, render

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/release"))
from identity import audience

SERVER = "10.20.0.1"
DEVICE = "ib-release"


def connection(env):
    scope = env["SCOPE"]
    if (env["GITHUB_EVENT_NAME"] != "workflow_dispatch" or env["GITHUB_REF"] != "refs/heads/main"
            or env["GITHUB_REPOSITORY"] != "sirkor1/ImageBoard" or scope not in PEERS):
        raise ValueError("Ожидается ручной запуск из main")
    endpoint = ipaddress.IPv4Address(env["WG_ENDPOINT"])
    render({scope: {"wireguard": env["WG_SERVER_PUBLIC_KEY"], "ssh": env["SSH_HOST_PUBLIC_KEY"]}})
    if not env["DEPLOY_SSH_PRIVATE_KEY"].strip() or not env["WIREGUARD_PRIVATE_KEY"].strip():
        raise ValueError("Отсутствуют ключи")
    return *PEERS[scope], f"{endpoint}:51820"


def message(env):
    op = env["OPERATION"]
    data = dict(operation=op, run=env["GITHUB_RUN_ID"], sha=env["GITHUB_SHA"],
                attempt=env["GITHUB_RUN_ATTEMPT"], target=env["SCOPE"])
    if op == "install" and env["SCOPE"] == "staging":
        data["request"] = env["INSTALL_ID"]
    elif op == "infrastructure":
        data.update(role=env["ROLE"], action=env["ACTION"], plan=env["PLAN"], target=env["TARGET"])
    elif op in ("deploy", "publish", "rollback"):
        if op != "rollback":
            data["token"] = env["GH_TOKEN"]
        if op == "deploy":
            data.update(checksum=env["EXPECTED"], artifact=env["ARTIFACT"])
        else:
            data["version"] = env["VERSION"]
    else:
        raise ValueError("Неизвестная операция")
    return data


def proof(env, cmd):
    url = env["ACTIONS_ID_TOKEN_REQUEST_URL"]
    if not url.startswith("https://"):
        raise ValueError("Не задан HTTPS GitHub OIDC")
    url += ("&" if "?" in url else "?") + urlencode({"audience": audience(cmd)})
    auth = "Bearer " + env["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]
    with urlopen(Request(url, headers={"Authorization": auth}), timeout=20) as response:
        return json.load(response)["value"]


def transmit(env, run=subprocess.run):
    address, user, endpoint = connection(env)
    check = env["OPERATION"] == "check"
    payload = b""
    if not check:
        cmd = message(env)
        cmd["oidc"] = proof(env, cmd)
        payload = json.dumps(cmd).encode()
    options = dict(check=True, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
    with tempfile.TemporaryDirectory(dir=env["RUNNER_TEMP"]) as folder:
        wg, key, hosts = [Path(folder) / f for f in ("wg", "ssh", "known_hosts")]
        for path, value in ((wg, env["WIREGUARD_PRIVATE_KEY"]), (key, env["DEPLOY_SSH_PRIVATE_KEY"]),
                            (hosts, SERVER + " " + env["SSH_HOST_PUBLIC_KEY"])):
            path.write_bytes(value.strip().replace("\r", "").encode() + b"\n")
            path.chmod(0o600)
        run(["sudo", "-n", "ip", "link", "add", DEVICE, "type", "wireguard"], **options)
        try:
            run(["sudo", "-n", "wg", "set", DEVICE, "private-key", str(wg), "peer",
                 env["WG_SERVER_PUBLIC_KEY"], "allowed-ips", SERVER + "/32", "endpoint", endpoint], **options)
            wg.unlink()
            run(["sudo", "-n", "ip", "addr", "add", address + "/32", "dev", DEVICE], **options)
            run(["sudo", "-n", "ip", "link", "set", DEVICE, "mtu", "1380", "up"], **options)
            run(["sudo", "-n", "ip", "route", "add", SERVER + "/32", "dev", DEVICE], **options)
            ssh = ["ssh", "-T", "-F", "/dev/null", "-i", str(key), "-o", "BatchMode=yes",
                   "-o", "IdentitiesOnly=yes", "-o", "ClearAllForwardings=yes",
                   "-o", "StrictHostKeyChecking=yes", "-o", "GlobalKnownHostsFile=/dev/null",
                   "-o", f"UserKnownHostsFile={hosts}", "-o", "HostKeyAlgorithms=ssh-ed25519",
                   "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=20",
                   "-o", "ServerAliveCountMax=3", f"{user}@{SERVER}"]
            result = run(ssh + ["imageboard-check" if check else "imageboard"],
                         input=payload, stdout=subprocess.PIPE if check else None, timeout=2700, **options)
            if check and result.stdout != f"imageboard {env['SCOPE']}\n".encode():
                raise ValueError("Другой профиль SSH")
        finally:
            run(["sudo", "-n", "ip", "link", "delete", DEVICE], **options)


def terminate(*_):
    raise SystemExit(143)


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, terminate)
    try:
        transmit(os.environ)
    except Exception as exc:
        print("Ошибка защищённого подключения или операции:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
