"""Единственная привилегированная команда временного пользователя. Вход привязан к плану OIDC."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
RUNTIME = Path("/run/imageboard-ansible")
STASH = Path("/var/lib/imageboard-reconcile")
PANELS = {"overview": ("overview.json", "ib-overview"), "api_panel": ("ImageBoard/api.json", "ib-api"),
          "runtime_panel": ("ImageBoard/dotnet-runtime.json", "ib-dotnet-runtime")}
UNITS = {"APP-01": {"agent", "nginx", "delivery"}, "MON-01": {"collector", "rules", *PANELS}, "DB-01": {"forward"}}


def check(condition):
    if not condition:
        raise ValueError("outside_plan")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprint(options):
    data = {k: v for k, v in options.items() if k != "change_phase"}
    return digest(json.dumps(data, sort_keys=True).encode())


def authorize(request, grant, now):
    check(set(request) == {"node", "plan", "options"} and request["plan"] == grant["plan"]
          and request["node"] == grant["node"] and now < grant["deadline"])
    opts = request["options"]
    unit = opts["change_unit"]
    check(unit in UNITS[grant["node"]] and opts["change_phase"] in ("apply", "rollback", "finish")
          and grant["units"].get(unit) == fingerprint(opts))
    return opts


def live_grant():
    with (RUNTIME / "lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            grant = json.loads((RUNTIME / "grant.json").read_text())
            os.kill(grant["pid"], 0)
            check((RUNTIME / "ib_job").is_file() and time.monotonic() < grant["deadline"])
            return grant
    raise ValueError("revoked")


def command(*args, env=None, cwd=None):
    return subprocess.check_output(args, timeout=110, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL).decode().strip()


def stop(project, container, ensure):
    check(re.fullmatch("[0-9a-f]{64}", container))
    labels = command("docker", "inspect", "-f",
                     '{{index .Config.Labels "com.docker.compose.project"}}/{{index .Config.Labels "com.docker.compose.service"}}',
                     container)
    check(labels == project + "-host/ib-telemetry")
    ensure()
    command("docker", "stop", container)


def regular(file):
    check(file.resolve() == file and file.is_file() and file.stat().st_uid == 0
          and file.stat().st_nlink == 1 and not file.stat().st_mode & 0o022)
    return file.read_bytes()


def write(file, raw, mode=0o600):
    check(file.resolve() == file)
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(raw)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
            os.replace(tmp, file)
        finally:
            tmp.unlink(missing_ok=True)


def configuration(cfg, opts, ensure):
    profile = cfg["profile"]
    unit, phase = opts["change_unit"], opts["change_phase"]
    project = profile["project"]
    mon = Path(profile["root"]) / "monitoring"
    nginx = unit == "nginx"
    agent, rules, panel = unit == "agent", unit == "rules", unit in PANELS
    path = Path("/etc/nginx/conf.d") / (project + ".conf") if nginx else mon / (unit + ".yml")
    if panel:
        path = mon / "dashboards" / PANELS[unit][0]
    STASH.mkdir(mode=0o700, exist_ok=True)
    check(STASH.resolve() == STASH and STASH.stat().st_uid == 0 and not STASH.stat().st_mode & 0o077)
    marker, backup = STASH / (unit + ".json"), STASH / (unit + ".previous")
    prior = regular(marker) if marker.exists() else b""
    if prior:
        check(json.loads(prior).get("held", "") == opts.get("hold_plan", ""))
    if phase == "finish":
        ensure()
        if opts.get("resolution"):
            check(prior and digest(prior) == opts["expected_marker"] and opts.get("hold_plan") and
                  opts["resolution"] in ("commit", "restore"))
            closed = dict(plan=opts["hold_plan"], checkpoint=digest(prior), decision=opts["resolution"],
                          raw=digest(regular(path)))
            write(STASH / (unit + ".closed"), json.dumps(closed).encode())
            ensure()
        marker.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)
        return
    env = dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", MON_IP=cfg["mon_ip"], EVENT_FILE=project + ".log",
               DEPLOYMENT_ENVIRONMENT="demo", HOST_IP=cfg["address"], EVENT_DIR="/var/log/nginx",
               SCRAPE_NETWORK=project + "-scrape", SOURCE_NETWORK=project + "-app",
               PROMETHEUS_REVISION="unchanged", BLACKBOX_REVISION="unchanged", LOKI_REVISION="unchanged",
               GRAFANA_REVISION="unchanged")
    if phase == "apply":
        check((digest(prior) if prior else "") == opts["expected_marker"])
        data = opts["proposal"].encode()
        revision = opts["next_label"]
        with tempfile.TemporaryDirectory(dir=STASH) as tmp:
            candidate = Path(tmp) / "check"
            write(candidate, b"events {}\nhttp {\n" + data + b"\n}\n" if nginx else data, 0o644)
            if nginx:
                command("nginx", "-t", "-c", candidate)
            elif panel:
                board = json.loads(data)
                check(board["uid"] == PANELS[unit][1] and board["panels"] and board["title"])
            else:
                image = opts["telemetry_image"]
                check(re.fullmatch(r"[a-z0-9][a-zA-Z0-9._:/@-]+", image))
                validate = (["--entrypoint", "/bin/promtool", image, "check", "rules", "/check.yml"] if rules
                            else [image, "validate", "--config=/check.yml"])
                command("docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                        "--cap-drop", "ALL", "-e", "MON_IP", "-e", "EVENT_FILE", "-e", "DEPLOYMENT_ENVIRONMENT",
                        "-v", str(candidate) + ":/check.yml:ro", *validate, env=env)
        ensure()
        old = regular(path)
        check(digest(old) == opts["expected_digest"])
        if not prior:
            write(backup, old)
            write(marker, json.dumps(dict(label=opts["previous_label"], digest=digest(old),
                                          held=opts.get("hold_plan", ""))).encode())
    elif prior:
        old = json.loads(prior)
        data, revision = regular(backup), old["label"]
        check(old["digest"] == digest(data))
    else:
        return
    if not nginx and not panel:
        compose = mon / ("host.yml" if agent else "compose.yml")
        check(digest(regular(compose)) == opts["expected_compose"] and re.fullmatch("[a-f0-9]{64}", revision))
    ensure()
    write(path, data, 0o644)
    if panel:
        return  # provisioned dashboard, проверяется через Grafana HTTP API
    if nginx:
        command("nginx", "-t")
        ensure()
        command("systemctl", "reload", "nginx")
    else:
        env.update(AGENT_REVISION=revision, COLLECTOR_REVISION=revision, PROMETHEUS_REVISION=revision)
        ensure()
        command("docker", "compose", "--env-file", "/dev/null", "-p", project + ("-host" if agent else "-mon"),
                "-f", compose.name, "up", "-d", "--no-build", "--pull", "never", "--no-deps", "--force-recreate",
                "ib-telemetry" if agent else "prometheus" if rules else "collector", env=env, cwd=mon)


def execute(request):
    check(os.environ.get("SUDO_USER") == "ib_job")
    cfg = json.loads(regular(HERE / "node.json"))
    check(request["node"] == cfg["node"])
    with (RUNTIME / "execute.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        grant = live_grant()
        opts = authorize(request, grant, time.monotonic())
        check(opts.get("hold_plan", "") in ("", grant["plan"]))

        def ensure():
            check(live_grant() == grant)

        signal.alarm(max(1, min(180, int(grant["deadline"] - time.monotonic()))))
        phase, unit = opts["change_phase"], opts["change_unit"]
        if unit == "forward":
            check(phase == "apply")
            stop(cfg["profile"]["project"], opts["forward_id"], ensure)
        elif unit == "delivery":
            sys.path.insert(0, str(HERE))
            import bundle
            data = opts["files"]
            check(bundle.descriptor(data) == opts["proposal"])
            bundle.change(bundle.BASE, phase, data, digest(opts["proposal"].encode()), opts["expected_digest"],
                          ensure=ensure)
        else:
            configuration(cfg, opts, ensure)


if __name__ == "__main__":
    def expire(*_):
        raise TimeoutError("expired")

    signal.signal(signal.SIGALRM, expire)
    signal.alarm(30)
    try:
        raw = sys.stdin.buffer.readline(4 * 1024**2)
        execute(json.loads(base64.b64decode(raw.strip(), validate=True)))
        print("verified")
    except Exception:
        sys.exit("change_rejected")
