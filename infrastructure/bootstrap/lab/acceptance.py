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
from lab.build_source import Source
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


def deliver(app, journal, persist, *, attempt="1"):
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
        message = dict(operation="install", target="staging", run="166", sha=SHA, attempt=attempt,
                       request=journal["request"])
        message["oidc"] = token(message)
        bad = {**message, "oidc": "invalid"}
        rejected = subprocess.run(ssh, input=json.dumps(bad).encode(), capture_output=True, timeout=60)
        assert rejected.returncode not in (0, 255), "Не проверен запрет выпуска без OIDC"
        from lab import status_trial
        entries = {}
        with status_trial.github(entries, app=app):
            status_trial.decision(entries, message, "create-release", valid=False)
            refused = subprocess.run(ssh, input=json.dumps(message).encode(), capture_output=True, timeout=90)
            assert refused.returncode not in (0, 255), "Install не потребовал одобрения"
            status_trial.decision(entries, message, "create-release")
            record = entries[status_trial.PREFIX + "actions/runs/" + message["run"]]
            with patch.dict(record, status="completed"):
                stopped = subprocess.run(ssh, input=json.dumps(message).encode(), capture_output=True, timeout=90)
                assert stopped.returncode not in (0, 255), "Install принял завершённый запуск"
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


def retry_failed(profile, *, expired=False):
    """Ответ потерян после успешной проверки APP. Повторяем только упавший install."""
    from install import release
    from operations import Blocked
    journal = json.loads((PROFILE / "state/install.json").read_text())
    settings = yaml.safe_load((PROFILE / "install.yml").read_text())
    api = Promotion("synthetic")
    path = "actions/runs/166"
    failed = dict(id=166, run_attempt=1, head_sha=journal["main"], head_branch="main", event="workflow_dispatch",
                  path=".github/workflows/create-release.yml", status="completed", conclusion="failure",
                  display_title=f"Install {journal['manifest']['version']} {journal['request']}")
    posts = []
    from datetime import datetime, timezone, timedelta
    issued = datetime.now(timezone.utc) - timedelta(hours=3 if expired else 0)
    decision = dict(id=1, name="install-approved-" + journal["request"], run_id=166, head_sha=journal["main"],
                    conclusion="success", run_attempt=1, completed_at=issued.isoformat())

    def respond(url, method="GET"):
        if method == "POST":
            assert not posts and url == path + ("/rerun" if expired else "/rerun-failed-jobs")
            posts.append(url)
            assert deliver(app, journal, lambda: None, attempt="2")
            return {}
        if url == path:
            return dict(failed, run_attempt=2, conclusion="success") if posts else failed
        if url == path + "/jobs?filter=all&per_page=100":
            return dict(total_count=1, jobs=[decision])
        assert url == path + ("/jobs" if posts else "/attempts/1/jobs")
        return {"jobs": [dict(name="install", conclusion="success" if posts else "failure")]}

    before = snapshot(profile), keys()
    with connected(profile) as machines:
        app = next(m for m in machines if m.name == "APP-01")
        api.request = respond
        try:
            api.dispatch(app, journal, lambda: None)
        except Blocked as exc:
            assert str(exc) == "release_failed" and not posts
        else:
            raise AssertionError("Не обнаружен отказ задания")
        assert release(app, settings, journal, api, lambda: None, retry=1)
    assert len(posts) == 1 and before == (snapshot(profile), keys())
    print("OK повтор того же запроса без второй записи в истории, обновление допуска", expired)


def main(owner_key=None, *, app_cpus=2, first_build=False):
    profile = boot(app_cpus=app_cpus)
    credentials(profile)
    setup(owner_key)
    images = registry()
    source = Source(images, SHA)
    if first_build:
        profile["release"] = "19/2"
        (PROFILE / "profile.yml").write_text(yaml.safe_dump(profile))
    else:
        import bundle
        import hashlib
        from manifest import ROOT
        version = profile["release"]
        source.refs["tags/" + version] = SHA
        data = dict(version=version, sha=SHA, images=images, run="local",
                    delivery=bundle.revision(bundle.payload(ROOT)),
                    schema=json.loads(Path("../release/migrations.json").read_text()))
        proof = dict(result="verified", actualVersion=version, target=version, run=data["run"],
                     operation="release", environment="staging",
                     actual={k: dict(ref=images[k], status="running") for k in ("api", "web")})
        files = {"manifest.json": data, "verification.json": proof}
        assets = []
        for key, (name, value) in enumerate(files.items(), 1):
            raw = json.dumps(value).encode()
            source.files[f"releases/assets/{key}"] = raw
            assets.append(dict(id=key, name=name, digest="sha256:" + hashlib.sha256(raw).hexdigest()))
        source.releases.append(dict(tag_name=version, draft=False, prerelease=False, assets=assets))
    apply = access.Machine.apply_role

    def offline(node, phase, **kwargs):
        apply(node, phase, **kwargs)
        print(node.name, phase, "OK", flush=True)
        if phase == "bootstrap":
            prepare_images(node)

    with patch.object(Promotion, "preflight", return_value=SHA), \
            patch.object(Promotion, "request", side_effect=source.request), \
            patch.object(Promotion, "download", side_effect=source.files.__getitem__) as download, \
            patch.object(Promotion, "dispatch", side_effect=deliver) as dispatch, \
            patch.object(access.Machine, "apply_role", offline):
        plan = report(profile, True)
        assert plan["result"] == "partial" and not source.writes
        if first_build:
            assert plan["release"] == "v0.0.1" and plan["build"]["attempt"] == 2
        assert not keys()
        first = report(profile)
        assert first["result"] == "verified" and first["backup"] == "awaiting_first_night"
        print("OK Install", first["version"], first["backup"], flush=True)
        if first_build:
            assert source.api().bundle("v0.0.1")[0]["build"] == plan["build"]
            assert not source.releases[-1]["draft"] and len(source.releases) == 1
            print("OK Build Candidate, резерв, первый тег и два проверенных вложения", flush=True)
        calls = download.call_count, source.writes.copy()
        before = snapshot(profile), keys()
        second = report(profile)
        assert second["result"] == "verified" and not second["changes"]
        assert before == (snapshot(profile), keys())
        assert calls == (download.call_count, source.writes) and dispatch.call_count == 1
        print("OK повтор без перевыпуска, перезапуска, смены томов, ключей и выгрузки")

    if first_build:
        retry_failed(profile)


if __name__ == "__main__":
    main(first_build=True)
