"""Одна установка с настоящими SSH, OIDC, Docker и TLS. Внешние службы заменены в лаборатории."""
import json
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

import yaml

from lab.trial import access, boot, credentials, connected, keys, report, denied, run
from lab.boot import LAB, PROFILE, KEYS, command, ssh_key
from lab.registry import issue, registry
from lab.services import prepare_images
from lab.signing import token
from promotion import Promotion
from install import inspect

SHA = "1" * 40


def setup(owner_key=None):
    private = command("wg", "genkey")
    (KEYS / "release.wg").write_bytes(private)
    settings = dict(release_peer=command("wg", "pubkey", data=private).decode().strip(),
                    release_ssh=ssh_key("release"), recipient="age17jq0jlycn28vlqmmyx8r399lzkvpmav5ycvhvpyh7r90vmdkfvks2vecru",
                    acme_email="test@lab.invalid", telegram_token="123456789:" + "A" * 35,
                    telegram_chat=-123456, github_token="synthetic" * 4)
    if owner_key is not None:
        command("age-keygen", "-o", owner_key)
        settings["recipient"] = command("age-keygen", "-y", owner_key).decode().strip()
    (PROFILE / "install.yml").write_text(yaml.safe_dump(settings))
    with Path("/etc/hosts").open("a") as out:
        print("192.0.2.10 lab.invalid", file=out)
    os.environ["SSL_CERT_FILE"] = str(issue("lab.invalid")[0])
    return settings


def deliver(app, journal, persist):
    # Отдельный клиент staging, без закрытого ключа оператора.
    address = access.VPN[app.name]
    command("ip", "link", "add", "staging", "type", "wireguard")
    try:
        command("wg", "set", "staging", "private-key", KEYS / "release.wg", "peer",
                access.public(app.keys["server"]), "endpoint", app.host["address"] + ":51820",
                "allowed-ips", address + "/32")
        command("ip", "address", "add", "10.20.0.3/32", "dev", "staging")
        command("ip", "link", "set", "staging", "up")
        command("ip", "rule", "add", "from", "10.20.0.3", "table", "166")
        command("ip", "route", "add", address + "/32", "dev", "staging", "table", "166")
        hosts = LAB / "known"
        hosts.write_text(f"{address} {app.host['host_key']}\n")
        ssh = ["ssh", "-T", "-F", "/dev/null", "-b", "10.20.0.3", "-i", KEYS / "release",
               "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={hosts}",
               "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "ib_release@" + address, "imageboard"]
        message = dict(operation="install", target="staging", run="166", sha=SHA, attempt="1",
                       request=journal["request"])
        message["oidc"] = token(message)
        bad = {**message, "oidc": "invalid"}
        rejected = subprocess.run(ssh, input=json.dumps(bad).encode(), capture_output=True, timeout=60)
        assert rejected.returncode not in (0, 255), "Не проверен запрет выпуска без OIDC"
        subprocess.run(ssh, input=json.dumps(message).encode(), check=True, timeout=1500)
        journal["dispatch"] = 166
        persist()
        return True
    finally:
        command("ip", "rule", "del", "from", "10.20.0.3", "table", "166")
        command("ip", "link", "del", "staging")


def snapshot(profile):
    with connected(profile) as nodes:
        result = {}
        for node in nodes:
            result[node.name] = inspect(node, r"""
docker ps -aq --no-trunc | sort | xargs docker inspect -f '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}'
docker volume ls -q | sort | xargs -r docker volume inspect -f '{{.Name}} {{.CreatedAt}}'
test ! -e /var/lib/imageboard-last-dump
if test -d /var/lib/imageboard-backup; then test -z "$(ls -A /var/lib/imageboard-backup)"; fi
if test -e /srv/imageboard/staging/state/events.jsonl; then
    test "$(wc -l </srv/imageboard/staging/state/events.jsonl)" -eq 1
fi
""", "repeat")
            denied(lambda: node.ssh(False, "true"), "session")
        return result


def main(owner_key=None, *, app_cpus=2):
    profile = boot(app_cpus=app_cpus)
    credentials(profile)
    setup(owner_key)
    data = dict(version="v1.2.3", sha=SHA, images=registry(), run="local",
                schema=json.loads(Path("../release/migrations.json").read_text()))
    apply = access.Machine.apply_role

    def offline(node, phase, **kwargs):
        apply(node, phase, **kwargs)
        print(node.name, phase, "OK", flush=True)
        if phase == "bootstrap":
            prepare_images(node)

    with patch.object(Promotion, "preflight", return_value=SHA), \
            patch.object(Promotion, "bundle", return_value=(data, None)) as bundle, \
            patch.object(Promotion, "dispatch", side_effect=deliver) as dispatch, \
            patch.object(access.Machine, "apply_role", offline):
        assert report(profile, True)["result"] == "partial"
        assert not keys()
        first = report(profile)
        assert first["result"] == "verified" and first["backup"] == "awaiting_first_night"
        print("OK Install", first["version"], first["backup"], flush=True)
        before = snapshot(profile), keys()
        second = report(profile)
        assert second["result"] == "verified" and not second["changes"]
        assert before == (snapshot(profile), keys())
        assert bundle.call_count == 2 and dispatch.call_count == 1  # План и запуск, затем локальный журнал.
        print("OK повтор без перевыпуска, перезапуска, смены томов, ключей и выгрузки")


if __name__ == "__main__":
    main()
