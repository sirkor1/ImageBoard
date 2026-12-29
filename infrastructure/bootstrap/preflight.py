"""Предварительные проверки. Команды SSH только читают состояние Ubuntu."""
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
import re
import shlex
import socket
import subprocess
import tempfile

from manifest import DB, TELEMETRY
from operations import Blocked


def external_checks(domain, mode):
    if mode != "Install":
        try:
            socket.getaddrinfo(domain, 443)
        except OSError:
            raise Blocked("dns_unavailable") from None
    for host, url, expected, code in (
        ("api.github.com", "/", {200}, "github_unavailable"),
        ("ghcr.io", "/v2/", {200, 401}, "ghcr_unavailable"),
    ):
        connection = HTTPSConnection(host, timeout=10)
        try:
            connection.request("GET", url, headers={"User-Agent": "imageboard-bootstrap"})
            if connection.getresponse().status not in expected:
                raise Blocked(code)
        except (OSError, HTTPException):
            raise Blocked(code) from None
        finally:
            connection.close()


# $1, $2 и $5 берутся из проверенного инвентаря, $3 из профиля, $4 из перечня ролей.
READ_HOST = r"""
set -eu
. /etc/os-release
[ "$ID:$VERSION_ID" = ubuntu:24.04 ] || exit 41
[ "$(cat "/sys/class/net/$1/address")" = "$3" ] || exit 42
free=$(df -PB1 / | awk 'NR == 2 {print $4}')
command -v python3 >/dev/null && command -v ip >/dev/null || exit 44
addresses=$(ip -4 -o addr show dev "$1" | awk '{print $4}')
case "$addresses" in
    "$2/24") address=ready ;;
    "") address=missing ;;
    *) exit 45 ;;
esac
docker=missing
if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then docker=ready; fi
file="/srv/imageboard/staging/monitoring/$4"
telemetry=missing
if [ "$4" = disabled ]; then
    # DVP-163. Устаревший agent.yml на диске не означает, что пересылка активна.
    telemetry=unknown
    if ids=$(docker ps -q --filter "label=com.docker.compose.project=$5-host" \
            --filter label=com.docker.compose.service=ib-telemetry 2>/dev/null); then
        if [ -n "$ids" ]; then telemetry=running; else telemetry=stopped; fi
    fi
elif [ -L "$file" ]; then exit 46
elif [ -f "$file" ]; then
    telemetry=$(python3 -c 'import hashlib,sys
with open(sys.argv[1], "rb") as f:
    print(hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest())' "$file")
fi
printf '%s %s %s %s\n' "$address" "$docker" "$free" "$telemetry"
"""


def probe(name, host, config, key, *, password=None, confirmed=False):
    # Приватная копия нужна для bind mount с Windows, где OpenSSH видит права 0777.
    with tempfile.TemporaryDirectory() as temp:
        private = Path(temp) / "id"
        private.touch(mode=0o600)
        private.write_bytes(key)
        known = Path(temp) / "known_hosts"
        known.write_text(f"{host['address']} {host['host_key']}\n")
        args = [
            "ssh", "-F", "/dev/null", "-T", "-i", str(private),
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
            "-o", "GlobalKnownHostsFile=/dev/null", "-o", f"UserKnownHostsFile={known}",
            "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "ConnectTimeout=8",
            "-l", host["user"], host["address"],
        ]
        data = READ_HOST.encode()
        if password is not None:
            checks = READ_HOST
            if confirmed:
                checks += """
systemctl is-active --quiet imageboard-access || exit 47
systemctl is-enabled --quiet imageboard-access || exit 47
nft list chain inet imageboard inbound >/dev/null || exit 47
test -s /etc/ssh/sshd_config.d/00-imageboard-initial.conf || exit 47
"""
            args += ["sudo", "-k", "-S", "-p", "''", "sh", "-c", shlex.quote(checks), "sh"]
            data = (password + "\n").encode()
        elif host["user"] != "root":
            args += ["sudo", "-n"]
        if password is None:
            args += ["sh", "-s", "--"]
        args += [config["private_interface"], config["ansible_host"], host["private_mac"],
                 TELEMETRY.get(name, "disabled"), config.get("project", "unused")]
        try:
            call = subprocess.run(args, input=data, capture_output=True, timeout=45)
        except subprocess.TimeoutExpired:
            raise Blocked(f"{name}:ssh_timeout") from None
        if call.returncode:
            code = {41: "os_version", 42: "private_mac", 43: "disk_full",
                    44: "dependencies", 45: "address_conflict", 46: "unexpected_link",
                    47: "access_drift", 255: "ssh_connection"}.get(call.returncode, "privilege")
            if b"Host key verification failed" in call.stderr:
                code = "host_key"
            elif b"Permission denied" in call.stderr:
                code = "ssh_identity"
            raise Blocked(f"{name}:{code}")
        values = call.stdout.split()
        pattern = rb"stopped|running|unknown" if name == DB else rb"[0-9a-f]{64}|missing"
        if (len(values) != 4 or not set(values[:2]) <= {b"ready", b"missing"}
                or not values[2].isdigit() or not re.fullmatch(pattern, values[3])):
            raise Blocked(f"{name}:unexpected_probe")
        return {"address": values[0] == b"ready", "docker": values[1] == b"ready",
                "free": int(values[2]), "telemetry": values[3].decode()}
