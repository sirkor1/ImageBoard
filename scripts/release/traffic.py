"""Временная пара принимает трафик только на время замены основной. Под environment.lock."""
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import urlsplit

import deploy
import preview
from preview import check
from schema import compatible, current, digest, read, save


def command(action):
    out = subprocess.check_output(["sudo", "-n", "/usr/bin/python3", "-IB",
                                   "/usr/local/sbin/imageboard-route.py", action],
                                  text=True, timeout=300)
    return json.loads(out)


def move(route):
    check(command(route) == route, "switch_route")


def accept_sample(result):
    check(result["count"] > 0 and result["failed"] == 0 and 0 <= result["p95"] <= 5, "switch_metrics")


def public(root, data, route):
    domain = urlsplit(deploy.checked_config(root)["login"]).netloc
    probe(data, lambda: http.client.HTTPSConnection(domain, timeout=12), route)


def probe(data, connect, route=None):
    for path, code in (("/api/feed/fresh?limit=1", 200), ("/api/identity/session", 401), ("/login", 200)):
        conn = connect()
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            body = response.read(4 * 1024**2)
            check(response.status == code, "switch_http")
            if route:
                check(response.getheader("X-ImageBoard-Slot") == route, "switch_route")
            if path.startswith("/api/feed"):
                check(response.getheader("X-ImageBoard-Revision") == data["sha"]
                      and isinstance(json.loads(body)["items"], list), "switch_revision")
            elif path == "/login":
                check(b"<html" in body, "switch_login")
        finally:
            conn.close()


def observe(root, data, route):
    deadline = time.monotonic() + 10
    while True:
        public(root, data, route)
        if time.monotonic() >= deadline:
            break
        time.sleep(2)
    sample = command("sample")
    accept_sample(sample)
    print("Nginx", route, json.dumps(sample), flush=True)


def extract_assets(stage, container):
    total = count = 0
    with tempfile.TemporaryFile(dir=stage.parent) as archive:
        subprocess.run(["docker", "cp", container + ":/app/.next/static/.", "-"],
                       stdout=archive, check=True, timeout=60)
        check(archive.tell() <= 128 * 1024**2, "switch_assets")
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r:") as files:
            for member in files:
                name = Path(member.name)
                check(not name.is_absolute() and ".." not in name.parts, "switch_path")
                if member.isdir():
                    continue
                check(member.isfile(), "switch_asset_type")
                if name.suffix not in {".js", ".css", ".woff", ".woff2", ".ttf", ".png", ".webp", ".svg"}:
                    continue
                total += member.size
                count += 1
                check(total <= 128 * 1024**2 and count <= 10000, "switch_assets")
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.is_file():
                    continue
                with files.extractfile(member) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                path.chmod(0o644)
    check(count > 0, "switch_assets")


def preserve():
    # Только публичные файлы Next.js. Не распаковываем ссылки, устройства и пути вне static.
    base = Path("/var/cache/imageboard/_next")
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        stage = Path(tmp) / "static"
        stage.mkdir(mode=0o755)
        for container in ("ib-demo-app-web-1", preview.PROJECT + "-web-1"):
            extract_assets(stage, container)
        for directory, _, _ in os.walk(stage):
            os.chmod(directory, 0o755)
        live = base / "static"
        if live.exists():
            live.rename(Path(tmp) / "previous")
        stage.rename(live)


def begin(root, data, run):
    state = root / "state"
    check(not any((state / f).exists() for f in ("uncertain.json", "schema-request.json")), "switch_schema")
    path = root / "switch.json"
    old = read(state / "current.json")
    key = dict(previous=old, target=digest(data), run=run)
    check(not path.is_symlink(), "switch_conflict")
    if not path.exists():
        save(path, dict(key, phase="prepare"))
    job = read(path)
    # Обрыв после сохранения current, до удаления журнала. Только тот же запрос.
    if job["phase"] == "cleanup" and old == data:
        key["previous"] = job["previous"]
    check(job == dict(key, phase=job["phase"]), "switch_conflict")
    return job


def validated_old(root, old):
    image = read(root / "state/attempt.json")["images"]["migrator"]
    check(compatible(old["schema"], current(root, image)), "switch_schema")
    return {k: preview.inspect("image", old["images"][k])["Id"] for k in ("api", "web")}


def check_pair(root, data, ids):
    deploy.wait_http("http://127.0.0.1:13000/login", timeout=120)
    for route in ("live", "ready"):
        deploy.wait_http("http://127.0.0.1:18080/health/" + route, healthy=True, timeout=120)
    # После reboot или пересоздания /ready ещё не прогревает обработчики запросов через Web.
    probe(data, lambda: http.client.HTTPConnection("127.0.0.1", 13000, timeout=60))
    actual = deploy.actual(root, data)
    for name in ("api", "web"):
        check(actual.get(name) == dict(ref=data["images"][name], id=ids[name], status="running"),
              "switch_pair")


def check_temporary(root, data, ids):
    preview.match(root, data)
    check((root / "preview.json").is_file(), "switch_marker")
    rows = preview.owned(data)
    for name in ("api", "web"):
        check(rows[name]["Image"] == ids[name] and rows[name]["State"]["Running"], "switch_pair")
    check("Release__Serving=true" in rows["api"]["Config"]["Env"], "switch_runtime")
    preview.verify(root, data)


def prepare(root, old, data, ids):
    check(command("status") == "primary", "switch_route")
    check(preview.inspect("image", ids["api"])["Config"]["Labels"].get("io.imageboard.switch") == "1",
          "switch_runtime")
    check_pair(root, old, validated_old(root, old))
    public(root, old, "primary")
    preview.start(root, data, ids, serving=True)
    check_temporary(root, data, ids)
    preserve()


def finish(root, data, success):
    check(command("status") == "primary", "switch_route")
    preview.stop(root, data)
    preview.consumers(root, data, paired=False)
    if success:
        preview.remember(root, data)
    else:
        (root / "switch.json").unlink()


def switch(root, data, ids, run):
    job = begin(root, data, run)
    old = job["previous"]

    def phase(value):
        job["phase"] = value
        save(root / "switch.json", job)
        print("Nginx", value, flush=True)

    def restore():
        old_ids = validated_old(root, old)
        if job["phase"] == "restore":
            # Обрыв мог произойти и после смены маршрута. Защитить замену работающей парой.
            check_temporary(root, data, ids)
            move("temporary")
            public(root, data, "temporary")
            deploy.replace(root, old)
            phase("return")
        check_pair(root, old, old_ids)
        move("primary")
        observe(root, old, "primary")
        finish(root, data, False)

    if job["phase"] in ("restore", "return"):
        restore()
        raise ValueError("switch_restored")
    fresh = job["phase"] == "prepare"
    if fresh:
        try:
            prepare(root, old, data, ids)
        except Exception:
            finish(root, data, False)
            raise
        phase("temporary")
    try:
        if job["phase"] in ("temporary", "replace"):
            if not fresh:
                check_temporary(root, data, ids)
            move("temporary")
            observe(root, data, "temporary")
            phase("replace")
            deploy.replace(root, data)
            phase("primary")
        if job["phase"] == "primary":
            check_pair(root, data, ids)
            preview.consumers(root, data, paired=True)
            move("primary")
            observe(root, data, "primary")
            phase("cleanup")
    except Exception:
        phase("return" if job["phase"] == "temporary" else "restore")
        restore()
        raise
    check(job["phase"] == "cleanup", "switch_phase")
    check_pair(root, data, ids)
    public(root, data, "primary")
    finish(root, data, True)
