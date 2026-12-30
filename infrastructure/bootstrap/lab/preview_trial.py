"""DVP-182 и DVP-183. Вторая пара из другого digest на тех же трёх ВМ. Без реального GitHub."""
import json
import os
from pathlib import Path
import shlex

import yaml
from lab import acceptance, actions_trial, status_trial, release_trial as trial
import first_access as access
from install import inspect
from lab.boot import LAB, PROFILE
from lab.replacement import connected, seed
from lab.restore import OWNER
from lab.trial import denied
from manifest import APP, DB
import reconcile
import recovery


def execute(app, script, data=None):
    before = """import sys, json, os
sys.path.insert(0,"scripts/release")
import deploy, preview
root = preview.ROOT
data = json.load(sys.stdin)
"""
    command = "cd /opt/imageboard/current && sudo -k -S -p '' runuser -u ib_release -- " + shlex.join(
        ["env", "DOCKER_CONFIG=/etc/imageboard-release", "python3", "-IB", "-c", before + script])
    with app.connection(True) as directory:
        raw = (app.keys["password"] + "\n" + json.dumps(data)).encode()
        return access.cmd("ssh", "-T", "-F", directory / "ssh", APP, command,
                          data=raw, reason="preview_check", timeout=540).decode()


def validate(nodes, candidate, probe):
    app = nodes[APP]
    demo = app.inventory["all"]["vars"]["profiles"]["demo"]
    before = reconcile.observe(app, demo)
    assert before["volume"]["number"] == 1
    assert execute(app, "print(preview.capacity())") == "ok"
    print("OK ресурсы APP и лимит соединений DB", flush=True)
    with reconcile.environment_lock(app):
        execute(app, """
from unittest.mock import patch
for reason in ("memory","cpu","disk","connections"):
    with patch.object(preview, "capacity", return_value=reason):
        try:
            preview.start(root, data, {})
        except ValueError as exc:
            assert str(exc) == "capacity_" + reason
        else:
            raise AssertionError
assert not (root/"preview.json").exists()
""", candidate)
        assert before == reconcile.observe(app, demo)
        print("OK отказ до записи, текущая пара без изменений", flush=True)
        execute(app, """
ids = deploy.preflight(root, data, "ghcr.io/sirkor1/imageboard")
preview.start(root, data, ids)
preview.verify(root, data)
""", candidate)
        print("OK закрытый TLS, Web → API → PostgreSQL и версия", flush=True)
        during = reconcile.observe(app, demo)
        assert during["services"] == before["services"] and during["volume"]["number"] == 2
        assert during["preview"]["sha"] == candidate["sha"]
        assert during["history"] == before["history"]
        restored = trial.external(nodes)
        assert json.loads(restored["history"]["current.json"])["version"] == before["version"]
        denied(lambda: execute(app, 'preview.match(root, dict(data, sha="0"*40))', candidate), "preview_check")
        # Доверенный доступ к одному тому проверяется и по типу клиента, и по владельцу.
        inspect(app, "docker create --name stranger -v ib-demo-keys:/unknown "
                     "$(docker inspect -f '{{.Image}}' ib-demo-app-web-1) true >/dev/null", "unknown")
        try:
            denied(lambda: execute(app, 'preview.consumers(root, data, paired=True)', candidate), "preview_check")
            denied(lambda: reconcile.observe(app, demo), "volume_consumers")
        finally:
            inspect(app, "docker rm stranger", "remove_stranger")
        # Ключи меняются при работающих парах. Восстановление остаётся привязано к активному выпуску.
    trial.rotate_keys(nodes)
    with reconcile.environment_lock(app):
        recovery.check_probe(demo["domain"], probe)
        execute(app, """
from urllib.parse import urlencode
from urllib.request import urlopen
import re
probe = data["probe"]
domain = probe["domain"]
for path in ("identity/session", "feed/fresh?" + urlencode(dict(limit=1,cursor=probe["cursor"]))):
    revision, result = preview.request(domain, "/api/" + path, probe["cookie"])
    body = json.loads(result)
    assert revision == data["sha"]
    assert body["userId"] == probe["user"] if path.endswith("session") else "items" in body
with urlopen("https://" + domain + "/login",timeout=12) as res:
    old = re.findall(rb'(?:src|href)="(/_next/static/[^"]+)"',res.read())
assert old
for path in set(old):
    _, content = preview.request(domain, path.decode("ascii"))
    with urlopen("https://" + domain + path.decode("ascii"), timeout=15) as res:
        assert res.read() == content
""", dict(probe=probe, sha=candidate["sha"]))
        # На пробной ВМ имитируем чанк, оставшийся только в версии A.
        execute(app, """
from urllib.request import urlopen
import re
with urlopen("https://lab.invalid/login", timeout=12) as res:
    path = re.search(rb'src="(/_next/static/[^"?]+[.]js)', res.read())[1].decode("ascii")
with urlopen("https://lab.invalid" + path, timeout=15) as res:
    original = res.read()
file = "/app/.next/" + path.removeprefix("/_next/")
container = preview.PROJECT + "-web-1"
# Next.js читает список файлов при старте. Удаление на ходу давало 500.
def restart_preview_web():
    preview.docker("restart", container)
    deploy.wait_http("http://127.0.0.1:14000/login")
from urllib.error import HTTPError
preview.docker("exec", container, "mv", file, file + ".old")
try:
    restart_preview_web()
    try:
        with urlopen("http://127.0.0.1:14000" + path, timeout=15):
            raise AssertionError
    except HTTPError as exc:
        assert exc.code == 404
    assert preview.request("lab.invalid", path)[1] == original
finally:
    preview.docker("exec", container, "mv", file + ".old", file)
    restart_preview_web()
    assert preview.direct_asset(path) == original
""")
        print("OK общие ключи, прежняя сессия, курсор и ресурсы старой вкладки", flush=True)
        execute(app, """
ids = {k:preview.inspect("image", v)["Id"] for k,v in data["images"].items()}
preview.start(root, data, ids)
preview.verify(root, data)
""", candidate)
        assert reconcile.observe(app, demo)["preview"] == during["preview"]
        execute(app, "preview.stop(root,data); preview.stop(root,data)", candidate)
        after = reconcile.observe(app, demo)
        assert after["services"] == before["services"] and after["volume"]["number"] == 1
        assert after["history"] == before["history"] and "preview" not in after
        print("OK повтор и снятие второй пары без замены первой", flush=True)


def interrupt(nodes, candidate, probe):
    app = nodes[APP]
    with reconcile.environment_lock(app):
        execute(app, """
import traffic
from unittest.mock import patch
ids = {k:preview.inspect("image", v)["Id"] for k,v in data["images"].items()}
old = deploy.read(root / "state/current.json")
history = (root / "state/events.jsonl").read_bytes()
real = traffic.move
for after in (False, True):
    def crash(route):
        assert route == "temporary"
        if after:
            real(route)
        raise KeyboardInterrupt
    with patch.object(traffic, "move", side_effect=crash):
        try:
            traffic.switch(root, data, ids, data["run"])
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError
    route = "temporary" if after else "primary"
    assert traffic.command("status") == route
    traffic.public(root, data if after else old, route)
    assert traffic.begin(root, data, data["run"])["phase"] == "temporary"
    assert deploy.read(root / "state/current.json") == old
    assert (root / "state/events.jsonl").read_bytes() == history
try:
    preview.stop(root, data)
except ValueError as exc:
    assert str(exc) == "switch_active"
else:
    raise AssertionError
""", candidate)
    recovery.check_probe("lab.invalid", probe)
    recovery.request("lab.invalid", "posts", probe["cookie"], dict(communityId=None, text="Проверка записи B"))
    print("OK обрыв до и после HUP, версия, сессия, запись через временную пару", flush=True)


def reboot(app, probe):
    from urllib.request import urlopen
    import time
    boot_id = "cat /proc/sys/kernel/random/boot_id"
    original = inspect(app, boot_id, "boot_id")
    inspect(app, "systemd-run --on-active=3s /usr/bin/systemctl reboot", "reboot")
    time.sleep(12)
    until = time.monotonic() + 300
    while True:
        try:
            with urlopen("https://lab.invalid/api/feed/fresh?limit=1", timeout=5) as response:
                assert response.getheader("X-ImageBoard-Slot") == "temporary"
                assert isinstance(json.load(response)["items"], list)
            if inspect(app, boot_id, "boot_id") != original:
                break
        except (OSError, access.Blocked):
            pass
        if time.monotonic() >= until:
            raise TimeoutError("reboot")
        time.sleep(3)
    recovery.check_probe("lab.invalid", probe)
    print("OK после перезагрузки APP активный маршрут сохранился", flush=True)


def restore_route(nodes, candidate, probe):
    app = nodes[APP]
    with reconcile.environment_lock(app):
        execute(app, """
import traffic
from unittest.mock import patch
ids = {k:preview.inspect("image", v)["Id"] for k,v in data["images"].items()}
old = deploy.read(root / "state/current.json")
history = (root / "state/events.jsonl").read_bytes()
real = traffic.accept_sample
def reject(sample):
    if traffic.command("status") == "temporary":
        sample["failed"] += 1
    real(sample)
with patch.object(traffic, "accept_sample", side_effect=reject):
    try:
        traffic.switch(root, data, ids, data["run"])
    except ValueError as exc:
        assert str(exc) == "switch_metrics"
    else:
        raise AssertionError
assert not (root/"switch.json").exists() and not (root/"preview.json").exists()
assert deploy.read(root / "state/current.json") == old
assert (root / "state/events.jsonl").read_bytes() == history
traffic.public(root, old, "primary")
""", candidate)
    recovery.check_probe("lab.invalid", probe)
    print("OK возврат из-за ошибок Nginx и снятие кандидата без фиктивной истории", flush=True)


def fail_temporary(nodes, candidate, probe):
    # Проверка после реальной потери ответа и отказа обслуживающего контейнера.
    app = nodes[APP]
    with reconcile.environment_lock(app):
        execute(app, """
import traffic
ids = {k:preview.inspect("image", v)["Id"] for k,v in data["images"].items()}
old = deploy.read(root / "state/current.json")
assert traffic.command("status") == "temporary"
preview.docker("stop", preview.PROJECT + "-api-1", timeout=45)
try:
    traffic.switch(root, data, ids, data["run"])
except ValueError as exc:
    assert str(exc) == "switch_pair"
else:
    raise AssertionError
assert not (root/"switch.json").exists() and not (root/"preview.json").exists()
assert deploy.read(root / "state/current.json") == old
traffic.public(root, old, "primary")
""", candidate)
    recovery.check_probe("lab.invalid", probe)
    print("OK отказ временной пары после обрыва, возврат на исходную версию", flush=True)


def exercise():
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    actions_trial.issuer()
    path = PROFILE / "install.yml"
    settings = yaml.safe_load(path.read_text())
    path.write_text(yaml.safe_dump(dict(settings, enable_releases=True)))
    assert actions_trial.operator("register")["result"] == "verified"
    status_trial.update()
    seed()
    probe = recovery.login_probe("lab.invalid", yaml.safe_load((PROFILE / "continuity.yml").read_text()))
    entries = {}
    with status_trial.github(entries), connected() as nodes:
        app = nodes[APP]
        a, b = trial.source(app)
        with trial.mirrors(app, [a,b]) as refs:
            candidate = trial.candidate(entries, "v1.2.4", "v1.2.3", 1820, a, b, refs[a])["manifest"]
            validate(nodes, candidate, probe)
            interrupt(nodes, candidate, probe)
            reboot(app, probe)
            assert trial.source(app) == [a, b]
            restore_route(nodes, candidate, probe)
            interrupt(nodes, candidate, probe)
            fail_temporary(nodes, candidate, probe)
            with trial.staging(app) as ssh:
                trial.release(ssh, nodes, entries, "v1.2.4", "v1.2.3", 1820, a, b, refs[a])
            recovery.check_probe("lab.invalid", probe)
            trial.external(nodes)
    print("OK DVP-182 и DVP-183. Проверка кандидата и полная команда выпуска", flush=True)


if __name__ == "__main__":
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    acceptance.main(OWNER)
    exercise()
