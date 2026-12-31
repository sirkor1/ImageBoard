"""Клиент для одноразовой Ubuntu GitHub. Все секреты ограничены одним шагом."""
import base64
import ipaddress
import json
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from access import PEERS, render

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/release"))
from identity import audience

SERVER = "10.20.0.1"
DEVICE = "ib-release"


def connection(env):
    scope = env["SCOPE"]
    if (env["GITHUB_EVENT_NAME"] != "workflow_dispatch" or env["GITHUB_REF"] != "refs/heads/main"
            or env["GITHUB_REPOSITORY"] != "sirkor1/ImageBoard" or scope not in PEERS):
        raise ValueError("Ожидается ручной запуск из main")
    endpoint = ipaddress.IPv4Address(env["WG_ENDPOINT"])
    render({scope: {"wireguard": env["WG_SERVER_PUBLIC_KEY"], "ssh": env["SSH_HOST_PUBLIC_KEY"]}})
    if not env["DEPLOY_SSH_PRIVATE_KEY"].strip() or not env["WIREGUARD_PRIVATE_KEY"].strip():
        raise ValueError("Отсутствуют ключи")
    return *PEERS[scope], f"{endpoint}:51820"


def message(env):
    op = env["OPERATION"]
    data = dict(operation=op, run=env["GITHUB_RUN_ID"], sha=env["GITHUB_SHA"],
                attempt=env["GITHUB_RUN_ATTEMPT"], target=env["SCOPE"])
    if env.get("IB_PERMIT"):
        data["permit"] = env["IB_PERMIT"]
    if op == "install" and env["SCOPE"] == "staging":
        data["request"] = env["INSTALL_ID"]
    elif op == "status" and env["SCOPE"] == "staging" and re.fullmatch(r"[1-9][0-9]{0,19}", env["QUERY"]):
        data["query"] = env["QUERY"]
    elif op == "infrastructure":
        data.update(role=env["ROLE"], action=env["ACTION"], plan=env["PLAN"], target=env["TARGET"])
    elif op == "schema" and env["SCOPE"] == "staging":
        data.update(action=env["ACTION"], version=env["VERSION"], checksum=env["EXPECTED"], report=env["REPORT"])
    elif op == "promote" and env["SCOPE"] == "staging":
        raw = json.dumps(json.loads(Path("plan.json").read_bytes())).encode()
        data.update(checksum=env["EXPECTED"], plan=base64.b64encode(raw).decode())
    elif op in ("proof", "finalize") and env["SCOPE"] == "staging":
        data.update(version=env["VERSION"], caller=env["CALLER"], checksum=env["EXPECTED"])
    elif op == "rollback":
        data["version"] = env["VERSION"]
        if env.get("FAILED_RUN"):
            if env["SCOPE"] != "staging" or not re.fullmatch(r"[1-9][0-9]{0,19}", env["FAILED_RUN"]):
                raise ValueError("Неверный ID неудачного выпуска")
            data["failed_run"] = env["FAILED_RUN"]
    else:
        raise ValueError("Неизвестная операция")
    return data


def proof(env, cmd):
    url = env["ACTIONS_ID_TOKEN_REQUEST_URL"]
    if not url.startswith("https://"):
        raise ValueError("Не задан HTTPS GitHub OIDC")
    url += ("&" if "?" in url else "?") + urlencode({"audience": audience(cmd)})
    auth = "Bearer " + env["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]
    with urlopen(Request(url, headers={"Authorization": auth}), timeout=20) as response:
        return json.load(response)["value"]


def transmit(env, run=subprocess.run):
    address, user, endpoint = connection(env)
    check = env["OPERATION"] == "check"
    payload = b""
    if not check:
        cmd = message(env)
        cmd["oidc"] = proof(env, cmd)
        payload = json.dumps(cmd).encode()
    options = dict(check=True, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
    with tempfile.TemporaryDirectory(dir=env["RUNNER_TEMP"]) as folder:
        wg, key, hosts = [Path(folder) / f for f in ("wg", "ssh", "known_hosts")]
        for path, value in ((wg, env["WIREGUARD_PRIVATE_KEY"]), (key, env["DEPLOY_SSH_PRIVATE_KEY"]),
                            (hosts, SERVER + " " + env["SSH_HOST_PUBLIC_KEY"])):
            path.write_bytes(value.strip().replace("\r", "").encode() + b"\n")
            path.chmod(0o600)
        run(["sudo", "-n", "ip", "link", "add", DEVICE, "type", "wireguard"], **options)
        try:
            run(["sudo", "-n", "wg", "set", DEVICE, "private-key", str(wg), "peer",
                 env["WG_SERVER_PUBLIC_KEY"], "allowed-ips", SERVER + "/32", "endpoint", endpoint], **options)
            wg.unlink()
            run(["sudo", "-n", "ip", "addr", "add", address + "/32", "dev", DEVICE], **options)
            run(["sudo", "-n", "ip", "link", "set", DEVICE, "mtu", "1380", "up"], **options)
            run(["sudo", "-n", "ip", "route", "add", SERVER + "/32", "dev", DEVICE], **options)
            ssh = ["ssh", "-T", "-F", "/dev/null", "-i", str(key), "-o", "BatchMode=yes",
                   "-o", "IdentitiesOnly=yes", "-o", "ClearAllForwardings=yes",
                   "-o", "StrictHostKeyChecking=yes", "-o", "GlobalKnownHostsFile=/dev/null",
                   "-o", f"UserKnownHostsFile={hosts}", "-o", "HostKeyAlgorithms=ssh-ed25519",
                   "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=20",
                   "-o", "ServerAliveCountMax=3", f"{user}@{SERVER}"]
            reporting = env["OPERATION"] == "status"
            exporting = env["OPERATION"] == "proof"
            result = run(ssh + ["imageboard-check" if check else "imageboard"],
                         input=payload, stdout=subprocess.PIPE if check or reporting or exporting else None,
                         timeout=90 if reporting else 2700, **options)
            if exporting:
                Path("proof.json").write_bytes(result.stdout)
            if check and result.stdout != f"imageboard {env['SCOPE']}\n".encode():
                raise ValueError("Другой профиль SSH")
            if reporting:
                report = json.loads(result.stdout)
                rollback_run = report.pop("rollback_run", "")
                if (set(report) != {"run", "version", "operation", "stage", "result", "next"}
                        or not re.fullmatch(r"(?:[1-9][0-9]{0,19})?", rollback_run)
                        or report["run"] != env["QUERY"]
                        or not all(re.fullmatch(r"[a-z0-9_.]{0,48}", item) for item in report.values())):
                    raise ValueError("Недопустимый отчёт")
                with open(env["GITHUB_STEP_SUMMARY"], "a") as out:
                    print("### staging · " + report["run"], file=out)
                    for key in ("operation", "version", "stage", "result", "next"):
                        print(f"- {key} · {report[key]}", file=out)
                    if report["next"] == "retry_confirmation":
                        print("Повторите подтверждение конфигурации в исходном Create Release. "
                              "При истёкшем допуске повторите задание release-approved для того же плана. "
                              "Для возврата после прерывания укажите в Rollback прежнюю публикацию "
                              f"и failed_run = {report['run']}.", file=out)
                    elif report["next"] == "check_copy":
                        print("Проверьте доставку копии на MON и повторите Release Status. "
                              "Повторное переключение не требуется.", file=out)
                    elif report["next"] == "retry_rollback" and rollback_run:
                        print(f"Повторите Rollback № {rollback_run} через Re-run jobs.", file=out)
                    elif report["stage"] == "attempt_failed":
                        print("Если повтор не поможет, укажите в Rollback подтверждённую версию "
                              f"и failed_run = {report['run']}. APP заново проверит возможность возврата.", file=out)
        finally:
            run(["sudo", "-n", "ip", "link", "delete", DEVICE], **options)


def terminate(*_):
    raise SystemExit(143)


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, terminate)
    try:
        transmit(os.environ)
    except subprocess.CalledProcessError as exc:
        reason = {10: "command_rejected", 11: "oidc_rejected", 12: "github_forbidden",
                  13: "github_rate_limit", 14: "remote_timeout", 15: "environment_busy",
                  16: "schema_approval_required", 17: "schema_evidence_rejected",
                  18: "schema_maintenance_required",
                  19: "recovery_copy_pending",
                  255: "ssh_unavailable"}.get(exc.returncode, "transport_failed")
        sys.exit(reason)
    except Exception as exc:
        print("Ошибка защищённого подключения или операции:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
