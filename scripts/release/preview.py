"""Закрытая проверка пары до публичного переключения. Вызывающий держит environment.lock."""
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import time
from urllib.parse import urlsplit


POOL = 24
ROOT = Path("/srv/imageboard/staging")
PROJECT = "ib-demo-app-preview"
COLLECTOR = "ib-demo-host-ib-telemetry-1"
LABEL = "io.imageboard.preview.sha"
PORT = 19443
FIRST_RUN = "https://github.com/sirkor1/ImageBoard/actions/runs/52500291562"
FIRST_SHA = "b36c7fdcc9531d2598a163c6c7f54c5d0205b62b"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def docker(*args, timeout=30):
    return subprocess.run(["docker", *args], check=True, capture_output=True,
                          text=True, timeout=timeout).stdout.strip()


def inspect(kind, name):
    item, = json.loads(docker(kind, "inspect", name))
    return item


def api_cpus(serving, cpus):
    return "2.0" if serving and cpus >= 4 else "0.75"


def budget(memory, cpu, disk, pool, slots):
    # Две квоты по 512 МиБ и резерв ОС. Соединения учитывают и старый пул.
    if memory < 1280:
        return "memory"
    if cpu < 2:
        return "cpu"
    if disk < 3072:
        return "disk"
    if not 0 < pool <= POOL or slots < pool + POOL + 8:
        return "connections"
    return "ok"


def capacity():
    try:
        live = inspect("container", "ib-demo-app-api-1")
        if live["Config"]["Labels"].get("io.imageboard.preview") != "1":
            return "runtime"
        # Пробу исполняет уже проверенный активный образ. Пароли не передаются через CLI.
        stats = json.loads(docker("exec", live["Id"], "dotnet", "ImageBoard.Api.dll", "--release-capacity",
                                  timeout=45))
        available = re.search(r"^MemAvailable:\s+([0-9]+)", Path("/proc/meminfo").read_text(), re.M)
        folder = docker("info", "--format", "{{.DockerRootDir}}")
        return budget(int(available[1]) // 1024, len(os.sched_getaffinity(0)),
                      shutil.disk_usage(folder).free // 2**20, stats["pool"], stats["slots"])
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError):
        return "unavailable"


def ensure():
    reason = capacity()
    check(reason == "ok", "capacity_" + reason)


def consumers(root, data, *, paired, allow_missing=False):
    config = json.loads((root / "config.json").read_text())
    name = config["keys"]
    info = inspect("volume", name)
    check(info["Driver"] == "local" and not info["Options"], "preview_volume")
    raw = docker("ps", "-aq", "--no-trunc", "--filter", "volume=" + name)
    rows = json.loads(docker("inspect", *raw.split())) if raw else []
    expected = {"ib-demo-app-api-1"}
    if paired:
        expected.add(PROJECT + "-api-1")
    if allow_missing and not rows and not paired:
        return
    check({r["Name"].removeprefix("/") for r in rows} == expected, "volume_consumers")
    for row in rows:
        mount, = [m for m in row["Mounts"] if m.get("Name") == name]
        labels = row["Config"]["Labels"]
        check(mount["Destination"] == "/home/app/.aspnet/DataProtection-Keys"
              and mount["RW"] and mount["Type"] == "volume" and mount["Source"] == info["Mountpoint"]
              and labels.get("com.docker.compose.service") == "api", "preview_volume")
        if row["Name"] == "/" + PROJECT + "-api-1":
            check(labels.get(LABEL) == data["sha"] and row["Config"]["Image"] == data["images"]["api"]
                  and labels.get("com.docker.compose.project") == PROJECT, "preview_volume")
        else:
            check(labels.get("com.docker.compose.project") == config["project"], "preview_volume")


def accepted(root, data):
    from schema import digest
    proof = root / "preview-accepted.json"
    return proof.is_file() and not proof.is_symlink() and json.loads(proof.read_text()) == digest(data)


def remember(root, data):
    from schema import digest, save
    save(root / "preview-accepted.json", digest(data))


def first_update(source, run, target):
    return (source, run, target) == ("v0.1.1", FIRST_RUN, "v0.1.2")


def cold_update(root, data):
    state = root / "state"
    if root != ROOT or not (state / "current.json").is_file():
        return False
    old = json.loads((state / "current.json").read_text())
    if not first_update(old.get("version"), old.get("run"), data["version"]):
        return False
    published = state / "published/v0.1.1.json"
    check(data.get("previousRelease") == old["version"] and old.get("sha") == FIRST_SHA
          and published.is_file() and json.loads(published.read_text()) == old
          and old["schema"] == data["schema"] == json.loads((state / "schema.json").read_text())
          and not (state / "schema-request.json").exists() and not (root / "switch.json").exists(),
          "first_update_mismatch")
    return True


def admit(root, data, checksum):
    state = root / "state"
    pending = state / "pending-release.json"
    if pending.exists():
        request = json.loads(pending.read_text())
        check((request["plan"], request["version"], request["run"]) ==
              (checksum, data["version"], data["run"]), "preview_conflict")
        # Прерванную репетицию можно снять только по тому же запросу и меткам её объектов.
        if (root / "preview.json").exists():
            stop(root, data)
        if accepted(root, data):
            return
    elif (root / "preview.json").exists():
        raise ValueError("preview_conflict")
    if not cold_update(root, data):
        ensure()


def record(data):
    return dict(sha=data["sha"], version=data["version"],
                images={k: data["images"][k] for k in ("api", "web")})


def match(root, data):
    path = root / "preview.json"
    check(not path.is_symlink() and (not path.exists() or json.loads(path.read_text()) == record(data)),
          "preview_conflict")


def owned(data):
    ids = docker("ps", "-aq", "--no-trunc", "--filter", "label=com.docker.compose.project=" + PROJECT)
    rows = json.loads(docker("inspect", *ids.split())) if ids else []
    result = {}
    for item in rows:
        labels = item["Config"]["Labels"]
        unit = labels["com.docker.compose.service"]
        check(unit in ("api", "web") and unit not in result and labels.get(LABEL) == data["sha"]
              and item["Config"]["Image"] == data["images"][unit], "preview_owner")
        result[unit] = item
    return result


def network(data):
    if PROJECT not in docker("network", "ls", "--format", "{{.Name}}").splitlines():
        return None
    net = inspect("network", PROJECT)
    check(net["Labels"].get(LABEL) == data["sha"] and net["Driver"] == "bridge", "preview_network")
    return net


def start(root, data, ids, *, serving=False):
    from deploy import compose, read, save
    match(root, data)
    if not (root / "preview.json").exists():
        ensure()
        consumers(root, data, paired=False)
    config = read(root / "config.json")
    check(config["project"] == "ib-demo-app" and config["network"] != PROJECT and config["telemetry"],
          "preview_profile")
    check(inspect("image", ids["api"])["Config"]["Labels"].get("io.imageboard.preview") == "1",
          "preview_runtime")
    marker = root / "preview.json"
    rows, net = owned(data), network(data)
    if not marker.exists():
        check(not rows and not net, "preview_occupied")
        save(marker, record(data))
    if not net:
        docker("network", "create", "--label", LABEL + "=" + data["sha"], PROJECT)
    collector = inspect("container", COLLECTOR)
    if PROJECT not in collector["NetworkSettings"]["Networks"]:
        docker("network", "connect", "--alias", "ib-telemetry", PROJECT, collector["Id"])
    compose(root, data, "up", "-d", "--no-build", "--pull", "never", "--no-deps", "api", "web",
            candidate=True, serving=serving)
    rows = owned(data)
    for name in ("api", "web"):
        row = rows[name]
        check(row["Image"] == ids[name] and row["State"]["Running"]
              and set(row["NetworkSettings"]["Networks"]) == {PROJECT}, "preview_image")
    consumers(root, data, paired=True)
    net = network(data)
    check(set(net["Containers"]) == {collector["Id"], rows["api"]["Id"], rows["web"]["Id"]}, "preview_members")
    check("ib-telemetry" in inspect("container", COLLECTOR)["NetworkSettings"]["Networks"][PROJECT]["Aliases"],
          "preview_telemetry")


def stop(root, data):
    marker = root / "preview.json"
    match(root, data)
    if not marker.exists():
        return
    if root == ROOT:
        from traffic import command
        check(command("status") == "primary", "switch_active")
    rows, net = owned(data), network(data)
    if net:
        guests = {i["Id"] for i in rows.values()}
        collector = inspect("container", COLLECTOR)["Id"]
        check(set(net["Containers"]) <= guests | {collector}, "preview_members")
    if rows:
        docker("rm", "-f", *(row["Id"] for row in rows.values()), timeout=90)
    if net:
        if collector in net["Containers"]:
            docker("network", "disconnect", net["Id"], collector)
        docker("network", "rm", net["Id"])
    marker.unlink()


def request(domain, path, cookie=None):
    connection = http.client.HTTPConnection(domain, timeout=12)
    with socket.create_connection(("127.0.0.1", PORT), timeout=12) as stream:
        with ssl.create_default_context().wrap_socket(stream, server_hostname=domain) as session:
            connection.sock = session
            headers = {"Host": domain}
            if cookie:
                headers["Cookie"] = "ImageBoard.Session=" + cookie
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            body = response.read(4 * 1024**2)
            check(response.status == 200 and body, "preview_http")
            return response.getheader("X-ImageBoard-Preview"), body


def direct_asset(path):
    connection = http.client.HTTPConnection("127.0.0.1", 14000, timeout=12)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.read(4 * 1024**2) if response.status == 200 else b""
    finally:
        connection.close()


def assets(domain, html):
    paths = re.findall(rb'(?:src|href)="(/_next/static/[^"]+)"', html)
    check(paths and any(b".js" in path for path in paths), "preview_assets")
    for raw in dict.fromkeys(paths):
        path = raw.decode("ascii")
        content = direct_asset(path)
        check(content and content == request(domain, path)[1], "preview_assets")


def verify(root, data):
    config = json.loads((root / "config.json").read_text())
    domain = urlsplit(config["login"]).hostname
    deadline = time.monotonic() + 150
    while True:
        try:
            revision, body = request(domain, "/api/feed/fresh?limit=1")
            check(revision == data["sha"] and isinstance(json.loads(body)["items"], list), "preview_revision")
            _, html = request(domain, "/login")
            assets(domain, html)
            return
        except (ValueError, KeyError, OSError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)


def rehearse(root, data, ids):
    try:
        start(root, data, ids)
        verify(root, data)
        consumers(root, data, paired=True)
        remember(root, data)
    finally:
        stop(root, data)


if __name__ == "__main__":
    print(capacity())
