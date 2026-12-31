"""Только чтение. Передаётся по SSH без установки на диск и без вывода переменных Docker."""
import hashlib
import hmac
import json
from pathlib import Path
import pwd
import re
import subprocess
import sys
import time


def digest(value):
    return hashlib.sha256(value).hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def regular(path):
    check(path.is_file() and not path.is_symlink() and path.stat().st_size <= 4 * 1024**2, "file")
    return path.read_bytes()


def owner(path):
    check(not path.is_symlink(), "link")
    return pwd.getpwuid(path.stat().st_uid).pw_name


def docker(*args):
    return subprocess.check_output(["docker", *args], timeout=35, stderr=subprocess.DEVNULL)


def service(container):
    labels = container["Config"]["Labels"] or {}
    return labels.get("com.docker.compose.project"), labels.get("com.docker.compose.service")


def pair(rows):
    marker = root / "preview.json"
    members = [r for r in rows if service(r)[0] == project + "-app-preview"]
    if not members and not marker.exists():
        return None
    check(owner(marker) == "ib_release" and len(members) == 2, "preview_owner")
    planned = json.loads(regular(marker))
    check(set(planned) == {"version", "sha", "images"}
          and re.fullmatch(r"[a-f0-9]{40}", planned["sha"])
          and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", planned["version"]), "preview_identity")
    check({service(r)[1] for r in members} == {"api", "web"}, "preview_pair")
    ids = {}
    for row in members:
        name, unit = service(row)
        labels = row["Config"]["Labels"]
        ref = planned["images"][unit]
        image, = json.loads(docker("image", "inspect", ref))
        check(re.fullmatch("ghcr.io/sirkor1/imageboard/" + unit + "@sha256:[a-f0-9]{64}", ref)
              and row["Config"]["Image"] == ref and image["Id"] == row["Image"]
              and row["State"]["Running"] and labels.get("io.imageboard.preview.sha") == planned["sha"]
              and labels.get("org.opencontainers.image.revision") == planned["sha"]
              and set(row["NetworkSettings"]["Networks"]) == {name}, "preview_image")
        if unit == "api":
            check("Release__Preview=true" in row["Config"]["Env"], "preview_workers")
        ids[unit] = row["Id"]
    return dict(version=planned["version"], sha=planned["sha"], ids=ids)


def volume(containers, expected, destination, preview=None):
    mounts = [(row, m) for row in containers for m in row["Mounts"]
              if m.get("Name") == expected or (m["Destination"] == destination
                                              and service(row)[0] == project + ("-app" if app else "-db"))]
    if preview:
        check(len(mounts) == 2, "volume_consumers")
        candidates = [m for row, m in mounts if row["Id"] == preview["ids"]["api"]]
        check(len(candidates) == 1 and candidates[0]["Name"] == expected
              and candidates[0]["Type"] == "volume" and candidates[0]["RW"]
              and candidates[0]["Destination"] == destination, "preview_mount")
        mounts = [(row, m) for row, m in mounts if row["Id"] != preview["ids"]["api"]]
        check(len(mounts) == 1 and service(mounts[0][0]) == (project + "-app", "api")
              and mounts[0][1]["Source"] == candidates[0]["Source"], "preview_mount")
    detached = app and retry == "api" and not mounts
    check(detached or len(mounts) == 1, "volume_consumers")
    row, mount = (None, None) if detached else mounts[0]
    if mount:
        check(service(row) == (project + ("-app" if app else "-db"), "api" if app else "database"),
              "volume_consumer_project")
    info, = json.loads(docker("volume", "inspect", expected))
    folder = Path(info["Mountpoint"])
    check(info["Driver"] == "local" and not info["Options"] and folder.resolve() == folder, "volume_source")
    if mount:
        check(mount["Source"] == str(folder) and mount["Type"] == "volume", "volume_source")
    if app:
        files = sorted(folder.glob("key-*.xml"))
        populated = bool(files) and all(p.is_file() and not p.is_symlink() and p.stat().st_size > 0 for p in files)
        resource = digest(b"".join(regular(p) for p in files))
    else:
        markers = list(folder.glob("*/docker/PG_VERSION"))
        populated = len(markers) == 1 and regular(markers[0]).strip() == b"18"
        resource = str(folder.stat().st_ino)
    return dict(name=info["Name"], destination=mount["Destination"] if mount else "",
                consumer=service(row)[1] if row else "", number=2 if preview else len(mounts),
                owner=(info["Labels"] or {}).get("ib.install", ""), writable=bool(mount and mount["RW"]),
                populated=populated, resource=resource, created=info["CreatedAt"])


def settings(unit, path, row=None):
    check(owner(path) == "root" and path.resolve() == path, "config_owner")
    raw = regular(path)
    content = raw.replace(b"\r\n", b"\n")
    pending = Path("/var/lib/imageboard-reconcile") / (unit + ".json")
    state = digest(regular(pending)) if pending.exists() else ""
    live, label = True, ""
    if row:
        mount, = [m for m in row["Mounts"] if m["Destination"] == "/etc/" + unit + ".yml"]
        check(mount["Source"] == str(path) and not mount["RW"], "config_mount")
        label = row["Config"]["Labels"].get("ib.config", "")
        live = row["State"]["Status"] == "running"
        if live:
            active = Path("/proc") / str(row["State"]["Pid"]) / "root" / mount["Destination"][1:]
            live = regular(active).replace(b"\r\n", b"\n") == content and active.samefile(path)
    closed = pending.with_suffix(".closed")
    completion = {}
    if retry == "consumers" and closed.exists():
        record = json.loads(regular(closed))
        check(owner(closed) == "root" and set(record) == {"plan", "checkpoint", "decision", "raw"}, "receipt")
        completion["closed"] = digest(json.dumps(record, sort_keys=True).encode())
    return dict(digest=digest(content), raw=digest(raw), live=live, label=label, pending=bool(state), checkpoint=state,
                **completion,
                held=json.loads(regular(pending)).get("held", "") if state else "")


def generations(folder):
    # Отдельные привязки потребителей. Ключ HMAC остаётся на узле.
    groups = {"telemetry": ["cert.pem", "ca.pem", "key.pem"]}
    if app:
        groups.update(api=["api.env"], migrations=["roles.env"], postgres_tls=["pg-ca.pem"],
                      registry=["/etc/imageboard-release/config.json"],
                      staging=["/etc/ssh/imageboard/ib_release", f"/etc/wireguard/{device}.conf"],
                      reviewer=["/etc/imageboard-release/review.pub"],
                      recovery=["/etc/imageboard-recovery/send", "/etc/imageboard-recovery/recipient"])
    elif db:
        groups.update(roles=["roles.env"], postgres_tls=["server.key", "server.crt"],
                      admin=["postgres"], exporter=["exporter"], backup=["backup"])
    else:
        groups.update(dashboard=["grafana"], notifications=["telegram"])
    key = hashlib.sha256(b"imageboard/input-version/v1" + regular(folder / "key.pem")).digest()
    result = {}
    for consumer, names in groups.items():
        mac = hmac.new(key, consumer.encode(), "sha256")
        for name in names:
            path = folder / name
            check(not path.is_symlink(), "linked_input")
            mac.update(name.encode())
            mac.update(hashlib.sha256(regular(path)).digest() if path.exists() else b"absent")
        result[consumer] = mac.hexdigest()
    return result


def running_consumer(services, unit, program):
    row = services[unit]
    pid = row["State"]["Pid"]
    check(pid > 1, "operator_monitoring")
    import time
    until = time.monotonic() + 38
    while True:
        try:
            subprocess.run(["nsenter", "-t", str(pid), "-n", "python3", "-I", "-c", program],
                           stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=15)
            return
        except (subprocess.SubprocessError, OSError):
            if time.monotonic() >= until:
                raise ValueError("operator_" + unit) from None
            time.sleep(3)


def consumer_files(services):
    """Фиксированные пути и локальные HTTP-проверки. За пределы узла выходят только отпечатки."""
    def source(name, unit=None, target=None):
        path = mon / name
        uid = 472 if name == "provisioning/alerting/alerts.yml" else 0
        check(path.resolve() == path and path.stat().st_uid == uid, "operator_monitoring")
        raw = regular(path)
        if unit:
            active = Path("/proc") / str(services[unit]["State"]["Pid"]) / "root" / target.lstrip("/")
            check(active.samefile(path), "operator_mount")
        return raw.replace(b"\r\n", b"\n")

    result = {"host.yml": digest(source("host.yml"))}
    for unit in (["node", "containers"] + ([] if app or db else
                 ["loki", "collector", "blackbox", "prometheus", "grafana"])):
        row = services[unit]
        image = row["Config"]["Image"]
        check(json.loads(docker("image", "inspect", image))[0]["Id"] == row["Image"], "operator_image")
        result[unit] = digest(image.encode())
    if app or db:
        return result

    timer = Path("/etc/systemd/system/imageboard-backup.timer")
    fields = subprocess.check_output(["systemctl", "show", timer.name, "-p", "NextElapseUSecRealtime",
        "-p", "UnitFileState", "-p", "ActiveState", "-p", "NeedDaemonReload", "-p", "DropInPaths", "-p", "FragmentPath"],
        env=dict(PATH="/usr/bin:/bin", TZ="UTC", LC_ALL="C"), text=True, timeout=10)
    props = dict(line.split("=", 1) for line in fields.splitlines())
    check(props["ActiveState"] == "active" and props["UnitFileState"] == "enabled"
          and not props["DropInPaths"] and props["FragmentPath"] == str(timer) and props["NeedDaemonReload"] == "no"
          and props["NextElapseUSecRealtime"].endswith(" 02:00:00 UTC"), "operator_backup_timer")
    result["timer"] = digest(regular(timer).replace(b"\r\n", b"\n"))
    result["compose.yml"] = digest(source("compose.yml"))
    for unit, name, target in (("loki", "loki.yml", "/etc/loki/config.yml"),
                               ("blackbox", "blackbox.yml", "/etc/blackbox.yml"),
                               ("prometheus", "prometheus.yml", "/etc/prometheus/prometheus.yml"),
                               ("prometheus", "rules.yml", "/etc/prometheus/rules.yml")):
        result[name] = digest(source(name, unit, target))
    for file in ("dashboards/overview.json", "dashboards/ImageBoard/api.json",
                 "dashboards/ImageBoard/dotnet-runtime.json", "provisioning/dashboards/provider.yml",
                 "provisioning/datasources/sources.yml"):
        folder, name = file.split("/", 1)
        destination = "/etc/imageboard/" if folder == "dashboards" else "/etc/grafana/provisioning/"
        result[Path(file).name] = digest(source(file, "grafana", destination + name))

    alerts = source("provisioning/alerting/alerts.yml", "grafana", "/etc/grafana/provisioning/alerting/alerts.yml")
    token = json.dumps(regular(root / "secrets/telegram").decode().strip()).encode()
    check(token in alerts and regular(root / "secrets/grafana") == regular(mon / "grafana-password"),
          "operator_credentials")
    masked, count = re.subn(rb'(?m)^          chatid: "-?[0-9]+"$', b'          chatid: "__chat__"',
                            alerts.replace(token, b'"__bot__"'))
    check(count == 1, "operator_alerts")
    result["alerts.yml"] = digest(masked)
    running_consumer(services, "grafana", """
import base64, json, sys, urllib.request
from pathlib import Path
folder = Path(%r)
auth = base64.b64encode(b"admin:" + (folder / "grafana-password").read_bytes().strip()).decode()
def read(path):
    req = urllib.request.Request("http://127.0.0.1:3000/api/" + path, headers={"Authorization":"Basic " + auth})
    with urllib.request.urlopen(req, timeout=4) as r:
        return json.load(r)
def signature(board):
    return [(p.get("id"), p["title"], p.get("datasource"),
             [(t.get("refId"), t.get("expr"), t.get("datasource")) for t in p.get("targets", [])])
            for p in board["panels"]]
for file in ("overview.json", "ImageBoard/api.json", "ImageBoard/dotnet-runtime.json"):
    expected = json.loads((folder/"dashboards"/file).read_bytes())
    key = expected["uid"]
    assert key in ("ib-api","ib-overview","ib-dotnet-runtime")
    current = read("dashboards/uid/" + key)
    assert current["meta"]["provisioned"] and current["dashboard"]["title"] == expected["title"]
    assert signature(current["dashboard"]) == signature(expected)
assert any(r["uid"]=="ib-chat" and r["type"]=="telegram" for r in read("v1/provisioning/contact-points"))
assert any(r["uid"]=="ib-incident" for r in read("v1/provisioning/alert-rules"))
""" % str(mon))
    running_consumer(services, "prometheus", """
from urllib.request import urlopen
import json
with urlopen("http://127.0.0.1:9090/api/v1/rules", timeout=5) as r:
    rules = [i for g in json.load(r)["data"]["groups"] for i in g["rules"]]
    assert all(not i.get("lastError") and i["health"] in ("ok", "unknown") for i in rules)
    actual = sorted(i["name"] for i in rules)
assert actual and actual == %r
""" % sorted(re.findall(r"(?m)^\s*- (?:alert|record): (\w+)\s*$", source("rules.yml").decode())))
    return result


def failed_request(history, previous, request):
    run, target = request["run"], request["version"]
    record = history / "requests" / (digest(run.encode()) + ".json")
    if (json.loads(regular(record)) != request or (history / "verified" / target).exists()
            or (history / "published" / (target + ".json")).exists()):
        return None
    with (history / "events.jsonl").open(encoding="utf-8") as log:
        last = None
        for line in log:
            last = line
    if last and last.endswith("\n"):
        event = json.loads(last)
        expected = dict(environment=history.parent.name, operation="release", result="failed",
                        run=run, target=target, source=previous)
        if all(event.get(k) == v for k, v in expected.items()):
            return dict(run=run, version=target, plan=request["plan"])
    return None


def backup_status(files):
    def metrics(name):
        path = Path("/var/lib/imageboard-text") / name
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 2048:
            return {}
        return {key: int(value) for key, value in re.findall(
            r"^imageboard_backup_(\w+) ([0-9]{1,12})$", path.read_text(), re.M)}

    run = metrics("backup.prom")
    watch = metrics("watch.prom")
    now = int(time.time())
    if not 0 <= now - watch.get("watch_seconds", 0) <= 180:
        return "watch_missing"
    if not watch.get("configuration") or not watch.get("timer"):
        return "drift"
    if run.get("last_run_success") == 0:
        return "failed"
    if not files or not re.fullmatch(r"[0-9]{19}-[a-f0-9]{64}\.dump\.age", files[-1].name):
        return "missing"
    age = now - int(files[-1].name[:19]) // 10**9
    if age < -30:
        return "clock"
    if age > 86400:
        return "expired"
    if age >= 82800:
        return "risk"
    if not watch.get("external"):
        return "external_missing"
    if watch.get("tls_seconds", 0) < 1209600:
        return "tls"
    return "ok"


def collect():
    expected_owner = "ib_release" if app else "root"
    check(owner(root) == expected_owner and root.resolve() == root and owner(root / "state") == expected_owner,
          "owner")
    ids = docker("ps", "-aq", "--no-trunc").decode().split()
    check(ids, "no_containers")
    rows = json.loads(docker("inspect", *ids))
    expected = {"-host": ["node", "containers"]}
    if app:
        expected["-host"].append("ib-telemetry")
        expected["-app"] = ["api", "web"]
    elif db:
        expected["-db"] = ["database", "exporter"]
    else:
        expected["-mon"] = ["collector", "prometheus", "blackbox", "loki", "grafana"]
    services = {}
    for row in rows:
        name, unit = service(row)
        if name in [project + suffix for suffix in expected]:
            check(unit in expected[name[len(project):]] or
                  (db and unit == "ib-telemetry" and name == project + "-host"), "unknown_service")
            check(unit not in services, "duplicate_service")
            services[unit] = row
    for names in expected.values():
        for unit in names:
            if unit == retry and (unit in services or unit == "api"):
                continue
            check(unit in services, "missing_service")
            if unit not in ("collector", "ib-telemetry"):
                check(services[unit]["State"]["Status"] == "running", "service_down")
    result = dict(owner=expected_owner, units={}, forwarding=False,
                  services={k: [r["Id"], r["Image"], r["State"]["StartedAt"], r["State"]["Status"]]
                            for k, r in services.items()})
    if retry == "consumers":
        result["consumers"] = consumer_files(services)
        if app:
            subprocess.run(["nginx", "-t"], check=True, capture_output=True, timeout=10)
        if not app and not db:
            result["rules_image"] = services["prometheus"]["Config"]["Image"]
            for unit, name in (("rules", "rules.yml"), ("overview", "dashboards/overview.json"),
                               ("api_panel", "dashboards/ImageBoard/api.json"),
                               ("runtime_panel", "dashboards/ImageBoard/dotnet-runtime.json")):
                item = settings(unit, mon / name)
                if unit == "rules":
                    item["label"] = services["prometheus"]["Config"]["Labels"]["ib.config"]
                result["units"][unit] = item
    secret_dir = root / "secrets"
    check(owner(secret_dir) == expected_owner and secret_dir.is_dir(), "secrets_owner")
    files = sorted(secret_dir.iterdir())
    required = ({"roles.env", "api.env"} if app else
                {"roles.env", "postgres", "exporter", "backup", "server.crt", "server.key"} if db else
                {"grafana", "telegram"})
    certs = {"cert.pem", "key.pem", "ca.pem"}
    check(required | certs <= {p.name for p in files}
          and all(p.is_file() and not p.is_symlink() and p.stat().st_size for p in files), "secrets")
    if not db:
        check(all(regular(mon / "tls" / name) == regular(secret_dir / name) for name in certs), "tls_source")
    result["generations"] = generations(secret_dir)
    result["keys"] = digest(b"".join(p.name.encode() + regular(p) for p in files))
    preview = pair(rows) if app else None
    if preview:
        result["preview"] = preview
    if app or db:
        result["volume"] = volume(rows, profile["keys"] if app else profile["db_volume"],
                                  "/home/app/.aspnet/DataProtection-Keys" if app else "/var/lib/postgresql", preview)
    if app:
        lock = root / "environment.lock"
        check(lock.is_file() and owner(lock) == "ib_release" and lock.stat().st_nlink == 1, "release_lock")
        result["lock"] = lock.stat().st_ino
        history = root / "state"
        pending = history / "pending-release.json"
        if retry == "consumers" and pending.exists():
            result["publishing"] = json.loads(regular(pending))["version"]
        check(not (history / "schema-request.json").exists() and (not pending.exists() or retry == "consumers"
              or (preview and json.loads(regular(pending))["version"] == preview["version"])), "unfinished_release")
        current = json.loads(regular(history / "current.json"))
        check(not (history / "uncertain.json").exists() and (history / "events.jsonl").stat().st_size > 0
              and owner(history / "events.jsonl") == expected_owner, "history")
        for name in ["api", "web"]:
            if name == retry and name not in services:
                continue
            check(current["images"][name] == services[name]["Config"]["Image"], "release_image")
        result["version"] = current["version"]
        if retry == "consumers":
            result["application"] = digest(regular(history / "current.json"))
            result["release_run"] = current.get("run", "")
            check(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", current["version"]), "release_version")
            folder = history / "verified" / current["version"]
            if (folder / "verification.json").exists():
                proof = json.loads(regular(folder / "verification.json"))
                if (proof.get("result") == "verified" and proof.get("run") == result["release_run"]
                        and proof.get("actualVersion") == current["version"]
                        and json.loads(regular(folder / "manifest.json")) == current):
                    data = dict(manifest=current, notes=regular(folder / "notes.md").decode())
                    result["verified_plan"] = digest(json.dumps(data, sort_keys=True).encode())
            if pending.exists() and not preview and current["version"] != result["publishing"]:
                result["failed_request"] = failed_request(history, current["version"], json.loads(regular(pending)))
            check(not (root / "switch.json").exists(), "unfinished_switch")
        result["history"] = digest(regular(history / "current.json") + regular(history / "schema.json"))
        result["events"] = (history / "events.jsonl").stat().st_size
        result["units"]["nginx"] = settings("nginx", Path("/etc/nginx/conf.d") / (project + ".conf"))
        helper = Path("/usr/local/lib/imageboard-actions/bundle.py")
        link = Path("/opt/imageboard/current")
        if retry == "adopt" and link.is_symlink() and re.fullmatch("[a-f0-9]{40}", link.resolve().name):
            folder = link.resolve(strict=True)
            check(folder.parent == link.parent and owner(folder) == "root", "controller_location")
            result["units"]["delivery"] = dict(digest=folder.name, raw=folder.name, live=True,
                                                label="", pending=False, checkpoint="")
        elif helper.exists():
            check(owner(helper) == "root" and not helper.stat().st_mode & 0o022, "delivery_owner")
            if retry == "consumers":
                sys.path.insert(0, str(helper.parent))
                import bundle
                try:
                    result["contract"] = bundle.installed_contract(link.parent, current.get("delivery", ""))
                except (KeyError, OSError, TypeError, ValueError):
                    result["contract"] = ""
            result["units"]["delivery"] = json.loads(subprocess.check_output(
                ["/usr/bin/python3", "-IB", helper, "observe"], timeout=10, stderr=subprocess.DEVNULL))
        else:
            # До регистрации разрешено только принять узел без действующего комплекта.
            check(not Path("/opt/imageboard/current").is_symlink(), "delivery_registration")
            result["units"]["delivery"] = dict(digest=digest(b""), raw=digest(b""), live=False,
                                                label="", pending=False, checkpoint="")
    if db:
        status = services.get("ib-telemetry", {}).get("State", {}).get("Status", "absent")
        check(status in ("absent", "running", "exited", "created"), "forward_state")
        result["forwarding"] = status == "running"
        for port in (profile["exporter_port"], 9100, 8081):
            import socket
            with socket.create_connection((address, port), 5):
                pass
    else:
        unit = "agent" if app else "collector"
        row = services["ib-telemetry" if app else "collector"]
        result["units"][unit] = settings(unit, mon / (unit + ".yml"), row)
        result["image"] = row["Config"]["Image"]
        file = mon / ("host.yml" if app else "compose.yml")
        check(owner(file) == "root" and file.resolve() == file, "compose_owner")
        result["raw_compose"] = digest(regular(file))
        result["compose"] = digest(regular(file).replace(b"\r\n", b"\n"))
        check(json.loads(docker("image", "inspect", result["image"]))[0]["Id"] == row["Image"], "image_tag")
    if not app and not db:
        archive = Path("/var/lib/imageboard-backup")
        check(owner(archive) == "ib_archive" and archive.resolve() == archive, "archive_owner")
        files = sorted(archive.glob("*.dump.age"))
        check(all(owner(f) == "ib_archive" and f.is_file() for f in files), "archive_file")
        if retry == "consumers":
            result["backup_status"] = backup_status(files)
        result["archives"] = len(files)
        result["store"] = digest(str([(p.name, p.stat().st_size, p.stat().st_ino) for p in files]).encode())
    return result


if __name__ == "__main__":
    node, address, raw, device, *options = sys.argv[1:]
    retry = options[0] if options else None
    profile = json.loads(raw)
    app, db = node == "APP-01", node == "DB-01"
    project = profile["project"]
    root = Path(profile["root"])
    mon = root / "monitoring"
    try:
        print(json.dumps(collect()))
    except Exception as exc:
        # Не раскрывать секреты, пути и Docker inspect.
        print(json.dumps({"blocked": str(exc) if type(exc) is ValueError and str(exc).isidentifier()
                           else "incomplete_observation"}))
