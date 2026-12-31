"""Фиксированная команда SSH. На узле нет инвентаря соседей, ключей оператора или Ansible."""
import base64
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
PERMISSION = Path("/etc/sudoers.d/imageboard-job")
RUNTIME = Path("/run/imageboard-ansible")
SCOPES = {"ib_plan": "infra-plan", "ib_apply": "infra-apply"}


def check(condition):
    if not condition:
        raise ValueError("rejected")


def validate_context(data):
    check(data["target"] == "demo" and data["workflow"] in ("infrastructure", "create-release"))
    check(re.fullmatch("[a-f0-9]{40}", data["sha"]) and
          all(re.fullmatch("[1-9][0-9]{0,19}", data[name]) for name in ("run", "attempt")))
    check(re.fullmatch("[a-f0-9]{64}", data["candidate"]) if data["workflow"] == "create-release"
          else data["candidate"] == "")


def validate(user, node, request):
    from limited import UNITS

    validate_context(request)
    check(node == request["node"] and node in UNITS and user in SCOPES)
    op = request["operation"]
    fields = {"workflow", "run", "attempt", "sha", "target", "candidate", "node", "operation", "plan", "oidc"}
    if "permit" in request:
        check(request["workflow"] == "create-release")
        fields.add("permit")
    if user == "ib_plan":
        check(op == "observe" and request["plan"] == "")
    else:
        check(re.fullmatch("[a-f0-9]{64}", request["plan"]))
        check(op in ("observe", "grant") or
              (node == "APP-01" and op in ("lock", "nginx", "agent")) or
              (node == "MON-01" and op in ("targets", "loki")))
        if op in ("agent", "loki"):
            fields.add("marker")
            check(re.fullmatch("[a-f0-9]{32}", request["marker"]))
        if op == "grant":
            fields.update({"units", "key"})
            check(type(request["units"]) is dict and request["units"] and set(request["units"]) <= UNITS[node]
                  and all(re.fullmatch("[a-f0-9]{64}", digest) for digest in request["units"].values()))
            check(re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{68}", request["key"]))
            raw = base64.b64decode(request["key"].split()[1], validate=True)
            check(raw.startswith(b"\0\0\0\x0bssh-ed25519\0\0\0\x20") and len(raw) == 51)
    check(fields == request.keys())


def wait():
    print("ready", flush=True)
    # Привязка к SSH-сеансу. Не оставлять процесс при исчезновении контроллера.
    sys.stdin.buffer.read(1)


def grant_deadline(request, approved_until=None):
    start = time.monotonic()
    now = datetime.now(timezone.utc)
    end = now + timedelta(minutes=15)
    if approved_until is not None:
        end = min(end, datetime.fromtimestamp(approved_until, timezone.utc))
    if "permit" in request:
        end = min(end, datetime.fromtimestamp(int(request["permit"].split(":")[0]), timezone.utc))
    check(end > now)
    return end.strftime("%Y%m%d%H%M%SZ"), start + (end - now).total_seconds()


def grant(request, approved_until):
    """Единственный короткоживущий ключ исполнителя, отдельный от статических ключей профилей."""
    RUNTIME.mkdir(mode=0o755, exist_ok=True)
    with (RUNTIME / "lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        expires, until = grant_deadline(request, approved_until)
        authorized = RUNTIME / "ib_job"
        permission = PERMISSION
        info = RUNTIME / "grant.json"
        executable = "/usr/bin/python3 -IB /usr/local/lib/imageboard-actions/limited.py"
        try:
            authorized.unlink(missing_ok=True)
            ctx = dict(node=request["node"], plan=request["plan"], units=request["units"],
                       pid=os.getpid(), deadline=until)
            info.write_text(json.dumps(ctx))
            info.chmod(0o600)
            permission.write_text(f"ib_job ALL=(root) NOTAFTER={expires} NOPASSWD: {executable}\n")
            permission.chmod(0o440)
            authorized.write_text(f'from="10.20.0.6",restrict,expiry-time="{expires}",'
                                  f'command="sudo -n {executable}" {request["key"]}\n')
            authorized.chmod(0o644)
            wait()
        finally:
            authorized.unlink(missing_ok=True)
            permission.unlink(missing_ok=True)
            info.unlink(missing_ok=True)
            # Следующий допуск дождётся завершения текущей команды. После отзыва
            # повторные сверки в limited.py запрещают следующие изменения.
            with (RUNTIME / "execute.lock").open("a") as active:
                fcntl.flock(active, fcntl.LOCK_EX)


def probe(profile, request):
    import signals
    op = request["operation"]
    if op == "nginx":
        from http.client import HTTPConnection
        subprocess.run(["nginx", "-t"], check=True, capture_output=True)
        subprocess.run(["systemctl", "is-active", "--quiet", "nginx"], check=True)
        # /login подтверждает Web. После Apply действующий API также должен отвечать до выкладки.
        for route in ("live", "ready"):
            client = HTTPConnection("127.0.0.1", profile["api_port"], timeout=10)
            try:
                client.request("GET", "/health/" + route)
                response = client.getresponse()
                check(response.status == 200 and response.read(64).strip() == b"Healthy")
            finally:
                client.close()
        return
    service, code = {"targets": ("mon-prometheus", signals.TARGETS),
                     "agent": ("host-ib-telemetry", signals.AGENT),
                     "loki": ("mon-loki", signals.LOKI)}[op]
    container = profile["project"] + "-" + service + "-1"
    pid = int(subprocess.check_output(["docker", "inspect", "-f", "{{.State.Pid}}", container]))
    check(pid > 1)
    script = code if op == "targets" else code % request["marker"]
    subprocess.run(["nsenter", "-t", str(pid), "-n", "python3", "-I", "-c", script],
                   check=True, capture_output=True, timeout=90)


def lock_environment(fd):
    # vault.send ненадолго читает историю под LOCK_SH. За другим выпуском в очередь не встаём.
    deadline = time.monotonic() + 2
    while True:
        try:
            return fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            time.sleep(0.1)


def main():
    # -I исключает текущий каталог и PYTHONPATH. Все импорты из каталога root.
    sys.path.insert(0, str(HERE))
    from identity import authenticate
    user = os.environ["SUDO_USER"]
    cfg = json.loads((HERE / "node.json").read_text())
    request = json.loads(sys.stdin.buffer.readline(32768))
    validate(user, cfg["node"], request)
    approved_until = authenticate(SCOPES[user], request, request["workflow"])
    op = request["operation"]
    profile = cfg["profile"]
    check(cfg["node"] != "APP-01" or not Path("/etc/imageboard-release/rotation").exists())
    if op == "observe":
        from limited import PANELS
        raw = subprocess.check_output(["/usr/bin/python3", "-IB", HERE / "observe.py", cfg["node"],
                                       cfg["address"], json.dumps(profile), cfg["device"], "consumers",
                                       json.dumps(PANELS)], timeout=130)
        facts = json.loads(raw)
        facts["baseline_paths"] = cfg.get("paths", {})
        configuration = hashlib.sha256(("infra:" + request["sha"]).encode()).hexdigest()
        if (cfg["node"] == "APP-01" and request["workflow"] == "create-release"
                and request["candidate"] != configuration and "blocked" not in facts):
            facts["capacity"] = subprocess.check_output([
                "runuser", "-u", "ib_release", "--", "/usr/bin/python3", "-IB",
                "/opt/imageboard/current/scripts/release/preview.py"], timeout=90, text=True).strip()
        print(json.dumps(dict(node=cfg["node"], facts=facts, version=cfg["version"],
                              baseline=cfg["baseline"], inventory=cfg["inventory"])))
    elif op == "lock":
        fd = os.open(Path(profile["root"]) / "environment.lock", os.O_RDWR | os.O_NOFOLLOW)
        lock_environment(fd)
        check(time.time() < approved_until and not Path("/etc/imageboard-release/rotation").exists())
        wait()
    elif op == "grant":
        grant(request, approved_until)
    else:
        probe(profile, request)
        print("ok")


if __name__ == "__main__":
    def stop(*_):
        raise SystemExit(1)

    for signum in (signal.SIGHUP, signal.SIGTERM, signal.SIGALRM):
        signal.signal(signum, stop)
    signal.alarm(900)
    try:
        main()
    except Exception:
        sys.exit("infra_request_rejected")
