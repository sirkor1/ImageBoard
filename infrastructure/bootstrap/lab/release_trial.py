"""Выпуск двух сборок и возврат через реальную команду APP. Сеть только лабораторная."""
import base64
from contextlib import contextmanager
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import shutil
import subprocess
import tarfile
import threading
import time
from unittest.mock import patch

import yaml
from lab import actions_trial, registry, signing, status_trial
from lab.boot import LAB, PROFILE, KEYS, command
from lab.replacement import connected, seed
from lab.status_trial import PREFIX, run_record
import first_access as access
import bundle
from install import inspect
from manifest import APP, DB, MON, ROOT
import promote
import reconcile
import recovery
from schema import digest
from test_publish import Registry

GIT = "192.0.2.252"
OCI = "192.0.2.253"


def source(app, root=ROOT, *, third=False):
    # Отдельный одноразовый Git с одними SQL. В каталог команды APP файлы не попадают.
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as archive:
        for pattern in ("database/bootstrap/*.sql", "src/Modules/*/Persistence/Migrations/*.sql",
                        "infrastructure/release/migrations.json"):
            for path in root.glob(pattern):
                archive.add(path, path.relative_to(root))
    cert = base64.b64encode(registry.issue("github.com")[0].read_bytes()).decode()
    inspect(app, f"""
grep -q ' github.com$' /etc/hosts || echo '{GIT} github.com' >>/etc/hosts
sed -i 's/^192.0.2.1 ghcr.io token/192.0.2.1 token/' /etc/hosts
grep -q ' ghcr.io$' /etc/hosts || echo '{OCI} ghcr.io' >>/etc/hosts
echo {cert} | base64 -d >/usr/local/share/ca-certificates/git.crt
update-ca-certificates
mkdir -p /run/lab-git
""", "source")
    with app.connection(True) as root:
        access.cmd("ssh", "-T", "-F", root / "ssh", APP, "sudo -k -S -p '' tar xzf - -C /run/lab-git",
                   data=(app.keys["password"] + "\n").encode() + raw.getvalue(), reason="sql")
    return inspect(app, """cd /run/lab-git
git init -q -b main
git add .
export GIT_AUTHOR_DATE='2026-01-01T10:00:00Z' GIT_COMMITTER_DATE='2026-01-01T10:00:00Z'
for version in A B; do
  if ! git rev-parse --verify "refs/heads/$version" 2>/dev/null; then
    git -c user.email=lab@lab.invalid -c user.name=Lab commit -q --allow-empty -m "$version"
    git branch "$version"
    git rev-parse HEAD
  fi
done""".replace("in A B;", "in A B C;" if third else "in A B;"), "commits").splitlines()


@contextmanager
def mirrors(app, commits, *, sql=None):
    class Git(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def serve(self, mode, payload, kind):
            raw = base64.b64encode(payload).decode()
            result = inspect(app, f"echo {raw} | base64 -d | git upload-pack --stateless-rpc {mode} /run/lab-git | base64 -w0",
                             "git_http")
            body = (b"001e# service=git-upload-pack\n0000" if mode else b"") + base64.b64decode(result)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-git-upload-pack-" + kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.serve("--advertise-refs", b"", "advertisement")

        def do_POST(self):
            self.serve("", self.rfile.read(int(self.headers["Content-Length"])), "result")

    for address in (GIT, OCI):
        command("ip", "addr", "add", address + "/32", "dev", "wan")
    try:
        refs, images = registry.serve({}, OCI, commits, sql=sql)
        with images, ThreadingHTTPServer((GIT, 443), Git) as git:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*registry.issue("github.com"))
            git.socket = ctx.wrap_socket(git.socket, server_side=True)
            threading.Thread(target=git.serve_forever, daemon=True).start()
            try:
                yield refs
            finally:
                git.shutdown()
                images.shutdown()
    finally:
        for address in (GIT, OCI):
            command("ip", "addr", "del", address + "/32", "dev", "wan")


@contextmanager
def staging(app):
    # Доступ к испытательному серверу Git идёт через другой интерфейс.
    address = access.VPN[APP]
    host = dict(address=address, host_key=app.host["host_key"], user="ib_release")
    command("ip", "link", "add", "staging", "type", "wireguard")
    try:
        command("wg", "set", "staging", "private-key", KEYS / "release.wg", "peer",
                access.public(app.keys["server"]), "endpoint", app.host["address"] + ":51820",
                "allowed-ips", address + "/32")
        command("ip", "addr", "add", "10.20.0.3/32", "dev", "staging")
        command("ip", "link", "set", "staging", "up")
        command("ip", "rule", "add", "from", "10.20.0.3", "table", "166")
        command("ip", "route", "add", address + "/32", "dev", "staging", "table", "166")
        with access.ssh_config(host, (KEYS / "release").read_bytes()) as root:
            yield ["ssh", "-T", "-F", root / "ssh", "-b", "10.20.0.3", APP]
    finally:
        command("ip", "rule", "del", "from", "10.20.0.3", "table", "166")
        command("ip", "link", "del", "staging")


def invoke(ssh, entries, op, run, sha, *, workflow="create-release", fail=False, expected=0, approved=True, **fields):
    path = PREFIX + "actions/runs/" + str(run)
    attempt = str(entries.get(path, {}).get("run_attempt", 1))
    msg = dict(sha=sha, operation=op, run=str(run), target="staging", attempt=attempt, **fields)
    entries[path] = run_record(msg, workflow)
    if workflow in ("publish-release", "schema-approval", "rollback"):
        status_trial.decision(entries, msg, workflow, valid=approved)
    msg["oidc"] = signing.token(msg, workflow=workflow)
    result = subprocess.run(ssh + ["imageboard"], input=json.dumps(msg).encode(), timeout=1200, capture_output=True)
    assert result.returncode == (10 if fail else expected), (op, result.returncode)
    if result.stdout:
        return json.loads(result.stdout)


def reject_manifest(ssh, entries, run, sha, plan):
    # Отдельное решение на точное тело. Отказ должен произойти при проверке манифеста.
    with patch.dict(entries):
        context = dict(sha=sha, run=str(run), attempt="1", candidate=digest(plan))
        permit = status_trial.permit(entries, context, "7"*64)
        invoke(ssh, entries, "promote", run, sha, expected=10, checksum=digest(plan), permit=permit,
               plan=base64.b64encode(json.dumps(plan).encode()).decode())


def snapshot(nodes):
    return {k: inspect(node, """docker ps -q --no-trunc | sort | xargs docker inspect -f '{{.Name}} {{.Id}} {{.State.StartedAt}}'
docker volume ls -q | sort | xargs -r docker volume inspect -f '{{.Name}} {{.CreatedAt}}'
if test -e /srv/imageboard/staging/state/events.jsonl; then wc -l </srv/imageboard/staging/state/events.jsonl; fi
""", "stable") for k, node in nodes.items()}


def check_history(app, data):
    profile = app.inventory["all"]["vars"]["profiles"]["demo"]
    installation = json.loads((PROFILE / "state/install.json").read_text())["id"]
    with reconcile.environment_lock(app):
        state = recovery.bind(recovery.export(app, profile), installation, app.revision)
    recovery.validate(state, data, installation=installation)
    assert "remote.log" not in state["history"]
    assert any(path.startswith("requests/") for path in state["history"])
    print("OK проверена история", data["version"], "и поколение ключей APP", flush=True)
    return state


def candidate(entries, version, previous, run, sha, control, images, catalog=None):
    print("Выпуск", version, sha, flush=True)
    build = dict(id=run+100, migratorPlan=1, attempt=1, artifact=run+200, digest="sha256:" + "d"*64, infrastructure="e"*64)
    data = dict(version=version, previousRelease=previous, control=control, sha=sha, images=images,
                delivery=bundle.revision(bundle.payload(ROOT)),
                schema=catalog or json.loads((ROOT / "infrastructure/release/migrations.json").read_text()),
                build=build, reports=f"https://github.com/sirkor1/ImageBoard/actions/runs/{run+100}/attempts/1",
                run=f"https://github.com/sirkor1/ImageBoard/actions/runs/{run}")
    plan = dict(manifest=data, notes="Лабораторный выпуск\n")
    entries[PREFIX + "releases/latest"] = dict(tag_name=previous)
    entries[PREFIX + "git/ref/heads/release-candidates/" + version] = dict(object=dict(sha=sha))
    entries[PREFIX + f"actions/runs/{run+100}/attempts/1"] = dict(
        id=run+100, head_repository=dict(id=1511668061), head_sha=sha, head_branch="main", event="push",
        path=".github/workflows/build-candidate.yml", run_attempt=1, status="completed", conclusion="success")
    return plan


def external_https(app, enabled):
    # Прерываем только внешний маршрут. Проверка кандидата на loopback должна успешно завершиться.
    before, after = ("19444", "443") if enabled else ("443", "19444")
    inspect(app, f"""site=/etc/nginx/conf.d/ib-demo.conf
grep -q "listen {before} ssl;" "$site"
sed -i "s/listen {before} ssl;/listen {after} ssl;/" "$site"
nginx -t && systemctl reload nginx
sleep 1""", "external_https")


def release(ssh, nodes, entries, version, previous, run, sha, control, images, *, interrupt=False, selected=None):
    if selected is None:
        plan = candidate(entries, version, previous, run, sha, control, images)
    else:
        plan, attempt = selected
        assert plan["manifest"]["version"] == version and plan["manifest"]["images"] == images
        entries[PREFIX + "releases/latest"] = dict(tag_name=previous)
        entries[PREFIX + "git/ref/heads/release-candidates/" + version] = dict(object=dict(sha=sha))
        entries[PREFIX + f"actions/runs/{attempt['id']}/attempts/{attempt['run_attempt']}"] = attempt
    data = plan["manifest"]
    encoded = base64.b64encode(json.dumps(plan).encode()).decode()
    permit = status_trial.permit(entries, dict(sha=control, run=str(run), attempt="1",
                                               candidate=digest(plan)), "7"*64)
    before = snapshot(nodes)
    invoke(ssh, entries, "promote", run, control, plan=encoded, checksum=digest(plan), expected=11)
    invoke(ssh, entries, "promote", run, control, plan=encoded, checksum="0"*64, permit=permit, expected=11)
    other = dict(plan, manifest=dict(data, delivery="0"*64))
    invoke(ssh, entries, "promote", run, control, plan=base64.b64encode(json.dumps(other).encode()).decode(),
           checksum=digest(plan), permit=permit, fail=True)
    reject_manifest(ssh, entries, run, control, other)
    old = json.loads(json.dumps(plan))
    del old["manifest"]["build"]["migratorPlan"]
    reject_manifest(ssh, entries, run, control, old)
    assert before == snapshot(nodes)
    if interrupt:
        app = nodes[APP]
        # Сломанный внешний маршрут должен остановить выпуск ещё до смены пары.
        external_https(app, False)
        try:
            invoke(ssh, entries, "promote", run, control, plan=encoded, permit=permit, checksum=digest(plan), expected=14)
        finally:
            external_https(app, True)
        interrupted = snapshot(nodes)
        assert invoke(ssh, entries, "status", run+10, control, workflow="release-status",
                      query=str(run))["next"] == "retry_same"
    invoke(ssh, entries, "promote", run, control, plan=encoded, permit=permit, checksum=digest(plan))
    after = snapshot(nodes)
    assert all(before[n] == after[n] for n in (DB, MON))
    if interrupt:
        # Последняя строка снимка APP — число записей истории.
        assert interrupted[APP].splitlines()[:-1] == before[APP].splitlines()[:-1]
        state = "/srv/imageboard/staging/state"
        lines = inspect(app, f"tail -n 2 {state}/events.jsonl", "recovered_events").splitlines()
        failed, verified = map(json.loads, lines)
        assert failed["run"] == verified["run"] == data["run"]
        assert failed["result"] == "failed" and verified["result"] == "verified"
        assert verified["actualVersion"] == version
        assert verified == json.loads(inspect(app, f"cat {state}/verified/{version}/verification.json", "proof"))
        print("OK до исправления HTTPS основная пара сохранена, после повтора журнал и квитанция совпадают", flush=True)
    print("OK контейнеры, БД, внешний вход", flush=True)
    entries[PREFIX + "actions/runs/" + str(run)]["run_attempt"] = 2
    invoke(ssh, entries, "promote", run, control, plan=encoded, permit=permit, checksum=digest(plan))

    def status():
        return invoke(ssh, entries, "status", run+10, control, workflow="release-status", query=str(run))

    assert status()["stage"] == "configuration_pending"
    batch = entries[PREFIX + f"actions/runs/{run}/jobs?filter=all&per_page=100"]
    batch["jobs"].append(dict(id=2, run_id=run, run_attempt=2, name="configuration-confirmed-" + digest(plan),
                              conclusion="success"))
    batch["total_count"] = len(batch["jobs"])
    assert status()["next"] == "publish"
    proof = invoke(ssh, entries, "proof", run, control, version=version, caller="create-release", permit=permit, checksum=digest(plan))
    assert proof["manifest"] == data
    invoke(ssh, entries, "proof", run+499, control, version=version, caller="publish-release",
           workflow="publish-release", checksum="", approved=False, expected=11)
    assert proof == invoke(ssh, entries, "proof", run+500, control, version=version, caller="publish-release",
                           workflow="publish-release", checksum="")
    api = Registry()
    uploads = {}
    original_upload = api.upload

    def capture(draft, path):
        original_upload(draft, path)
        uploads[path.name] = path.read_bytes()

    with patch.object(api, "upload", side_effect=capture), \
            patch.object(api, "ref", side_effect=lambda name: sha if name.startswith("heads/") else api.tag), \
            patch.object(promote, "latest", return_value=previous):
        try:
            promote.publish_verified(api, proof, digest(plan))
            raise AssertionError("Нет обрыва")
        except OSError:
            assert len(api.draft["assets"]) == 1
        finish = api.finish

        def lost_reply(release):
            finish(release)
            raise TimeoutError

        with patch.object(api, "finish", side_effect=lost_reply):
            try:
                promote.publish_verified(api, proof, digest(plan))
                raise AssertionError("Ожидалась потеря ответа после публикации")
            except TimeoutError:
                assert not api.draft["draft"]
        with patch.object(promote, "select", side_effect=AssertionError("Устаревший архив")):
            promote.publish_verified(api, proof, digest(plan))
    assert api.created == 1 and not api.draft["draft"]
    entries[PREFIX + "git/ref/tags/" + version] = dict(object=dict(sha=sha))
    entries[PREFIX + "releases/tags/" + version] = dict(api.draft, tag_name=version, prerelease=False)
    invoke(ssh, entries, "finalize", run, control, version=version, caller="create-release", permit=permit, checksum=digest(plan))
    assert status()["stage"] == "published"
    check_history(nodes[APP], data)
    assert after == snapshot(nodes)
    print("OK повтор, обрыв публикации, две квитанции, статус, без рестартов", flush=True)
    return api.draft, uploads


def recover_failed(ssh, nodes, entries, version, previous, run, sha, images, *, unavailable=False, verified=False):
    app = nodes[APP]
    if unavailable:
        images = dict(images, api=images["api"].split("@")[0] + "@sha256:" + "0"*64)
    plan = candidate(entries, version, previous, run, sha, sha, images)
    fields = dict(plan=base64.b64encode(json.dumps(plan).encode()).decode(), checksum=digest(plan))
    fields["permit"] = status_trial.permit(entries, dict(sha=sha, run=str(run), attempt="1",
                                                        candidate=digest(plan)), "7"*64)
    recovery = dict(workflow="rollback", version=previous, failed_run=str(run))
    before = snapshot(nodes)
    if verified:
        invoke(ssh, entries, "promote", run, sha, **fields)
        entries[PREFIX + f"actions/runs/{run}"].update(status="completed", conclusion="cancelled")
        status = invoke(ssh, entries, "status", run+2, sha, workflow="release-status", query=str(run))
        assert status["stage"] == "configuration_pending" and status["next"] == "retry_confirmation"
    elif unavailable:
        invoke(ssh, entries, "promote", run, sha, **fields, fail=True)
    else:
        # Отказ HTTPS сохраняется и при первой проверке возвращённой пары.
        external_https(app, False)
        try:
            invoke(ssh, entries, "promote", run, sha, **fields, expected=14)
            invoke(ssh, entries, "rollback", run+1, sha, **recovery, expected=14)
        finally:
            external_https(app, True)
        status = invoke(ssh, entries, "status", run+2, sha, workflow="release-status", query=str(run))
        assert status["next"] == "retry_rollback" and status["rollback_run"] == str(run+1)
        status = invoke(ssh, entries, "status", run+2, sha, workflow="release-status", query=str(run+1))
        assert status["next"] == "retry_rollback" and status["operation"] == "rollback"
    invoke(ssh, entries, "rollback", run+3, sha, workflow="rollback", version=previous, fail=True)
    invoke(ssh, entries, "rollback", run+1, sha, **recovery)
    after = snapshot(nodes)
    assert all(before[n] == after[n] for n in (DB, MON))
    if unavailable:
        assert before[APP].splitlines()[:-1] == after[APP].splitlines()[:-1]
    status = invoke(ssh, entries, "status", run+2, sha, workflow="release-status", query=str(run))
    assert status["stage"] == "aborted" and status["next"] == "new_release"
    current = json.loads(inspect(app, "cat /srv/imageboard/staging/state/current.json", "aborted"))
    assert current["version"] == previous
    check_history(app, current)
    invoke(ssh, entries, "rollback", run+1, sha, **recovery)
    invoke(ssh, entries, "promote", run, sha, **fields, fail=True)
    assert after == snapshot(nodes)
    print("OK прекращение выпуска", version, "возврат", previous, "повтор не меняет узлы", flush=True)


def external(nodes, timeout=60):
    from lab.restore import OWNER
    from operations import Blocked
    app = nodes[APP]
    journal = json.loads((PROFILE / "state/install.json").read_text())
    profile = app.inventory["all"]["vars"]["profiles"]["demo"]
    expected = recovery.export(app, profile)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            restored = recovery.download(nodes[MON], OWNER, journal, app.revision,
                                         dict(history={"events.jsonl": ""}))
            if restored["sum"] == expected["sum"]:
                recovery.validate(restored, json.loads(expected["history"]["current.json"]),
                                  installation=journal["id"])
                return restored
        except Blocked:
            pass
        time.sleep(2)
    for name, unit in ((APP, "recovery"), (MON, "receive")):
        print(name, inspect(nodes[name], "systemctl show imageboard-" + unit +
                            ".service -p ActiveState -p Result -p ExecMainStatus", "diagnostic"), flush=True)
    raise AssertionError("Нет подтверждения записи согласованной пары на MON")


def rotate_keys(nodes):
    app = nodes[APP]
    profile = app.inventory["all"]["vars"]["profiles"]["demo"]
    first = external(nodes)
    inspect(app, "systemctl is-active --quiet imageboard-recovery.path && "
                 "systemctl stop imageboard-recovery.timer", "disable_retry")
    try:
        # Добавляем два ключа с независимыми секретами только в одноразовый том.
        for change in (1, 2):
            inspect(app, f"""cd /var/lib/docker/volumes/{profile['keys']}/_data
python3 -IB - <<'PY'
import base64, os, secrets, uuid, xml.etree.ElementTree as ET
from pathlib import Path
doc = ET.parse(next(Path(".").glob("key-*.xml")))
identity = str(uuid.uuid4())
doc.getroot().set("id", identity)
value = doc.find(".//masterKey/value")
value.text = base64.b64encode(secrets.token_bytes(len(base64.b64decode(value.text)))).decode()
os.umask(0o077)
os.setgid(1654)
os.setuid(1654)
doc.write("key-" + identity + ".xml", encoding="utf-8", xml_declaration=True)
PY""", "key_generation")
            after = external(nodes)
            assert len(after["keys"]) == len(first["keys"]) + change
            assert after["history"] == first["history"]
            print("OK ключи на MON без таймера, изменение", change, flush=True)
        inspect(nodes[DB], "test ! -e /var/lib/imageboard-last-dump", "unplanned_dump")
    finally:
        inspect(app, "systemctl start imageboard-recovery.timer", "retry")


def replace_after_release(current, probe):
    from lab import replacement, restore
    from lab.trial import denied
    import restore_db

    # Профиль был вынесен на другой ПК до первого выпуска. Ключ владельца хранился отдельно.
    (LAB / "published.json").write_text(json.dumps(current))
    PROFILE.rename(LAB / "first-controller")
    (LAB / "second-controller").rename(PROFILE)
    state = PROFILE / "state/recovery.json"
    assert json.loads(json.loads(state.read_text())["history"]["current.json"])["version"] == "v1.2.3"
    replacement.isolate(APP)
    with patch.object(restore_db, "KEY", restore.OWNER):
        with connected() as nodes:
            mon = nodes[MON]
            backup = "/var/lib/imageboard-recovery/keys.age"
            inspect(mon, f"mv {backup} {backup}.original && printf bad >{backup}", "damage")
        try:
            denied(lambda: replacement.invoke(APP, plan=True), "invalid_recovery_packets")
        finally:
            with connected() as nodes:
                inspect(nodes[MON], f"mv -f {backup}.original {backup}", "repair")
        assert replacement.invoke(APP, plan=True)["version"] == current["version"]
        replacement.cutover(APP)
        recovery.check_probe("lab.invalid", probe)
        with connected() as nodes:
            data = external(nodes, timeout=220)
            assert json.loads(data["history"]["current.json"]) == current
        print("OK чистая APP восстановлена с другого профиля по копии MON после отката", flush=True)
        point = restore.checkpoint()
        assert replacement.execute(replacement.profile())["result"] == "verified"
        restore.lose_database(point)
        restore.negative()
        restore.interrupt()
        restore.finish()
        recovery.check_probe("lab.invalid", probe)

    actions_trial.issuer()
    entries = {}
    with status_trial.github(entries), connected() as nodes:
        app = nodes[APP]
        a, b = source(app)
        with mirrors(app, [a, b]) as refs, staging(app) as ssh:
            release(ssh, nodes, entries, "v1.2.8", current["version"], 1801, b, b, refs[b])
            external(nodes)
        recovery.check_probe("lab.invalid", probe)
        assert restore_db.stamp(nodes[DB]) == point["last_attempt_at"]
        print("OK новый выпуск после потери APP и DB с прежней сессией, курсором и одним дампом", flush=True)


def exercise(base=3, *, standalone=False):
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    if standalone:
        actions_trial.issuer()
    path = PROFILE / "install.yml"
    settings = yaml.safe_load(path.read_text())
    if not settings.get("enable_releases"):
        path.write_text(yaml.safe_dump(dict(settings, enable_releases=True)))
        assert actions_trial.operator("register")["result"] == "verified"
    if standalone:
        status_trial.update()
    seed()
    probe = recovery.login_probe("lab.invalid", yaml.safe_load((PROFILE / "continuity.yml").read_text()))
    entries = {}
    with status_trial.github(entries), connected() as nodes:
        app = nodes[APP]
        if standalone:
            state = PROFILE / "state"
            journal = json.loads((state / "install.json").read_text())
            profile = app.inventory["all"]["vars"]["profiles"]["demo"]
            fd = os.open(state, os.O_DIRECTORY)
            try:
                recovery.capture(state, fd, app, profile, db=nodes[DB], installation=journal["id"])
            finally:
                os.close(fd)
            probe = json.loads((state / "recovery.json").read_text())["probe"]
            shutil.copytree(PROFILE, LAB / "second-controller")
            rotate_keys(nodes)
        a, b = source(app)
        with mirrors(app, [a, b]) as refs, staging(app) as ssh:
            assert command(*ssh, "imageboard-check").strip() == b"imageboard staging"
            print("OK доступ staging", flush=True)
            first, second = f"v1.2.{base+1}", f"v1.2.{base+4}"
            release(ssh, nodes, entries, first, f"v1.2.{base}", 1590+base, a, b, refs[a])
            if standalone:
                external(nodes)
            recover_failed(ssh, nodes, entries, f"v1.2.{base+2}", first, 1740+base, b, refs[b])
            recover_failed(ssh, nodes, entries, f"v1.2.{base+3}", first, 1750+base, b, refs[b], unavailable=True)
            recover_failed(ssh, nodes, entries, f"v1.2.{base+5}", first, 1760+base, b, refs[b], verified=True)
            release(ssh, nodes, entries, second, first, 1591+base, b, b, refs[b], interrupt=True)
            if standalone:
                external(nodes)
            invoke(ssh, entries, "rollback", 1680+base, b, workflow="rollback", version=first,
                   approved=False, expected=11)
            invoke(ssh, entries, "rollback", 1690+base, b, workflow="rollback", version=first)
            current = json.loads(inspect(app, "cat /srv/imageboard/staging/state/current.json", "rollback"))
            assert current["images"] == refs[a]
            restored = check_history(app, current)
            if standalone:
                assert external(nodes)["sum"] == restored["sum"]
                inspect(nodes[DB], "test ! -e /var/lib/imageboard-last-dump", "unplanned_dump")
                print("OK копия на MON после публикаций и возврата без дампа", flush=True)
            for version in (first, second):
                assert f"published/{version}.json" in restored["history"]
            aborted = [json.loads(v)["recovery"] for k, v in restored["history"].items()
                       if k.startswith("requests/") and "recovery" in json.loads(v)]
            assert len(aborted) == 3 and all(r["finished"] for r in aborted)
            recovery.check_probe("lab.invalid", probe)
            print("OK прежняя сессия и курсор после двух публикаций и возврата", flush=True)
            print("OK возврат к опубликованным образам A", flush=True)
    if standalone:
        replace_after_release(current, probe)


if __name__ == "__main__":
    from lab import acceptance
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    if not (LAB / "ready").exists():
        from lab.restore import OWNER
        acceptance.main(OWNER)
    exercise(standalone=True)
