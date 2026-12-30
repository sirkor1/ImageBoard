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


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def docker(*args, timeout=30):
    return subprocess.run(["docker", *args], check=True, capture_output=True,
                          text=True, timeout=timeout).stdout.strip()


def inspect(kind, name):
    item, = json.loads(docker(kind, "inspect", name))
    return item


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


def start(root, data, ids):
    from deploy import compose, read, save
    ensure()
    match(root, data)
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
            candidate=True)
    rows = owned(data)
    for name in ("api", "web"):
        row = rows[name]
        check(row["Image"] == ids[name] and row["State"]["Running"]
              and set(row["NetworkSettings"]["Networks"]) == {PROJECT}, "preview_image")
    net = network(data)
    check(set(net["Containers"]) == {collector["Id"], rows["api"]["Id"], rows["web"]["Id"]}, "preview_members")
    check("ib-telemetry" in inspect("container", COLLECTOR)["NetworkSettings"]["Networks"][PROJECT]["Aliases"],
          "preview_telemetry")


def stop(root, data):
    marker = root / "preview.json"
    match(root, data)
    if not marker.exists():
        return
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


def verify(root, data):
    config = json.loads((root / "config.json").read_text())
    domain = urlsplit(config["login"]).hostname
    deadline = time.monotonic() + 150
    while True:
        try:
            revision, body = request(domain, "/api/feed/fresh?limit=1")
            check(revision == data["sha"] and isinstance(json.loads(body)["items"], list), "preview_revision")
            _, html = request(domain, "/login")
            assets = re.findall(rb'(?:src|href)="(/_next/static/[^"]+)"', html)
            check(assets, "preview_assets")
            request(domain, assets[0].decode("ascii"))
            return
        except (ValueError, KeyError, OSError, http.client.HTTPException):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)


def rehearse(root, data, ids):
    try:
        start(root, data, ids)
        verify(root, data)
    finally:
        stop(root, data)


if __name__ == "__main__":
    print(capacity())
