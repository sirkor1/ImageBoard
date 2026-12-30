"""Запуск от root через sudo. Только фиксированные порты демостенда и агрегаты Nginx."""
import fcntl
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

DIRECTORY = Path("/etc/nginx/imageboard")
ACTIVE = DIRECTORY / "active.inc"
LOG = Path("/var/log/nginx/ib-demo.log")
CURSOR = Path("/run/imageboard-route.offset")
ROUTES = {
    "primary": "set $ib_web 13000; set $ib_api 18080; set $ib_slot primary;\n",
    "temporary": "set $ib_web 14000; set $ib_api 19080; set $ib_slot temporary;\n",
}


def current():
    if ACTIVE.is_symlink() or ACTIVE.stat().st_uid != 0:
        raise ValueError("route_owner")
    content = ACTIVE.read_text()
    for name, value in ROUTES.items():
        if content == value:
            return name
    raise ValueError("unknown_route")


def write(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def workers():
    pid = int(Path("/run/nginx.pid").read_text())
    children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
    ids = set()
    for child in children:
        try:
            if Path(f"/proc/{child}/cmdline").read_bytes().startswith(b"nginx: worker process"):
                ids.add(child)
        except FileNotFoundError:
            continue
    return ids


def reload_route(target):
    previous = workers()
    if not previous:
        raise ValueError("workers_missing")
    write(ACTIVE, ROUTES[target])
    subprocess.run(["/usr/sbin/nginx", "-t"], timeout=10, check=True)
    subprocess.run(["/usr/bin/systemctl", "reload", "nginx"], timeout=15, check=True)
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        alive = workers()
        if alive and not previous.intersection(alive):
            return
        time.sleep(0.25)
    raise TimeoutError("nginx_drain")


def sample():
    inode, offset = json.loads(CURSOR.read_text())
    with LOG.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        if inode != stat.st_ino or not 0 <= stat.st_size - offset <= 8 * 1024**2:
            raise ValueError("log_changed")
        stream.seek(offset)
        rows = stream.read(stat.st_size - offset).splitlines()
    durations, failed = [], 0
    for row in rows:
        status, duration = row.split()
        seconds = float(duration)
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("bad_duration")
        durations.append(seconds)
        failed += int(status) >= 500
    durations.sort()
    return dict(count=len(rows), failed=failed, p95=durations[math.ceil(.95 * len(rows))-1] if rows else 0)


def execute(action):
    if action == "init":
        if not ACTIVE.exists() and not ACTIVE.is_symlink():
            write(ACTIVE, ROUTES["primary"])
        return current()
    old = current()
    if action == "status":
        return old
    if action == "sample":
        return sample()
    if action not in ROUTES:
        raise ValueError("unknown_action")
    subprocess.run(["/usr/sbin/nginx", "-t"], timeout=10, check=True)
    stat = LOG.stat()
    write(CURSOR, json.dumps([stat.st_ino, stat.st_size]))
    try:
        # Перезагружаем и при повторе. Предыдущий процесс мог оборваться между rename и HUP.
        reload_route(action)
    except Exception:
        reload_route(old)
        raise
    return current()


if __name__ == "__main__":
    with open("/run/imageboard-route.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps(execute(sys.argv[1])))
