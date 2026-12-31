"""Независимый от GitHub контроль расписания, приёмника и публичного TLS на MON."""
import hashlib
import http.client
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import time
from urllib.parse import urlsplit


CONFIG = Path("/etc/imageboard-backup")
METRICS = Path("/var/lib/imageboard-text")
FILES = [Path("/usr/local/lib/imageboard-backup.py"), CONFIG / "client.conf",
         *(Path("/etc/systemd/system/imageboard-backup" + suffix)
           for suffix in (".timer", ".service", "-retry.service", "-watch.timer", "-watch.service"))]


def revision(files):
    return hashlib.sha256(b"".join(hashlib.sha256(p.read_bytes()).digest() for p in files)).hexdigest()


def status(stamp, now, success):
    if not success:
        return "failed"
    if stamp is None:
        return "missing"
    age = now - stamp
    if age < -30:
        return "clock"
    if age > 86400:
        return "expired"
    return "risk" if age >= 82800 else "ok"


def send(url, state):
    target = urlsplit(url)
    if (target.scheme != "https" or not target.hostname or target.username is not None
            or target.fragment or not url.isascii() or any(ord(c) <= 32 for c in url)):
        raise ValueError("invalid_endpoint")
    client = http.client.HTTPSConnection(target.hostname, target.port, timeout=10)
    try:
        path = (target.path or "/") + ("?" + target.query if target.query else "")
        client.request("POST", path, state.encode("ascii"))
        if client.getresponse().status not in (200, 202, 204):
            raise ValueError("unconfirmed")
    finally:
        client.close()


def certificate(domain, now):
    client = http.client.HTTPSConnection(domain, timeout=8)
    try:
        client.connect()
        remaining = ssl.cert_time_to_seconds(client.sock.getpeercert()["notAfter"]) - now
        return remaining
    except (OSError, KeyError, ValueError):
        return 0
    finally:
        client.close()


def archive_stamp(store, reported):
    files = sorted(p for p in store.glob("*.dump.age")
                   if not p.is_symlink() and p.is_file() and p.stat().st_size
                   and re.fullmatch(r"[0-9]{19}-[a-f0-9]{64}\.dump\.age", p.name))
    if files and int(files[-1].name[:19]) // 10**9 == reported:
        return reported
    return None


def observe(domain):
    now = int(time.time())
    fields = {}
    report = METRICS / "backup.prom"
    if report.is_file():
        for line in report.read_text().splitlines():
            match = re.fullmatch(r"imageboard_backup_(last_success_seconds|last_run_success) ([0-9]+)", line)
            if match:
                fields[match[1]] = int(match[2])
    stamp = archive_stamp(Path("/var/lib/imageboard-backup"), fields.get("last_success_seconds"))
    state = status(stamp, now, fields.get("last_run_success", 1) == 1)
    timer = all(subprocess.run(["systemctl", action, "--quiet", "imageboard-backup.timer"],
                               timeout=5).returncode == 0 for action in ("is-active", "is-enabled"))
    intact = revision(FILES) == (CONFIG / "revision").read_text().strip()
    tls = int(certificate(domain, now))
    disk = shutil.disk_usage("/var/lib/imageboard-backup").free >= 10_000_000_000
    if state in ("ok", "risk"):
        if not timer or not intact:
            state = "drift"
        elif not disk:
            state = "disk"
        elif tls < 14 * 86400:
            state = "tls"
    endpoint = CONFIG / "heartbeat.url"
    delivered = False
    if endpoint.is_file():
        try:
            send(endpoint.read_text().rstrip("\n"), state)
            delivered = True
        except (OSError, ValueError, http.client.HTTPException):
            pass
    signals = dict(watch_seconds=now, timer=int(timer), configuration=int(intact), present=int(stamp is not None),
                   tls_seconds=tls, external=int(delivered))
    temp = METRICS / "watch.tmp"
    temp.write_text("".join(f"imageboard_backup_{name} {value}\n" for name, value in signals.items()))
    temp.chmod(0o644)
    temp.replace(METRICS / "watch.prom")
    print(f"backup status={state} external={int(delivered)}")
    if endpoint.is_file() and not delivered:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--revision"]:
            print(revision(FILES))
        else:
            observe(sys.argv[1])
    except Exception:
        sys.exit("backup status=watch_failed")
