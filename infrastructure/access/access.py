"""Готовит файлы для проверки оператором. На входе только публичные ключи."""
import base64
import json
from pathlib import Path
import re
import sys

PEERS = {
    "staging": ("10.20.0.3", "ib_release"),
}


def validate_wireguard(value):
    if not re.fullmatch(r"[a-zA-Z0-9+/]{43}=", value):
        raise ValueError("Неверный формат ключа WireGuard")
    raw = base64.b64decode(value, validate=True)
    if base64.b64encode(raw).decode() != value or not any(raw):
        raise ValueError("Неверный ключ WireGuard")


def validate_ssh(value):
    if not re.fullmatch(r"ssh-ed25519 [a-zA-Z0-9+/]{68}", value) or not base64.b64decode(
            value.split()[1], validate=True).startswith(b"\0\0\0\x0bssh-ed25519\0\0\0\x20"):
        raise ValueError("Неверный ключ SSH")


def render(keys):
    if not isinstance(keys, dict) or keys.keys() != PEERS.keys():
        raise ValueError("Неизвестный профиль")
    scope = "staging"
    address, user = PEERS[scope]
    entry = keys[scope]
    if not isinstance(entry, dict) or set(entry) != {"wireguard", "ssh"}:
        raise ValueError("Нужны только открытые ключи")
    wg, ssh = entry["wireguard"], entry["ssh"]
    validate_wireguard(wg)
    validate_ssh(ssh)
    config = f"""
Match Address {address}
    AllowUsers {user}
    AuthenticationMethods publickey
    AuthorizedKeysFile /etc/imageboard/access/{scope}
    AuthorizedKeysCommand none
    TrustedUserCAKeys none
    DisableForwarding yes
    PermitTTY no
    PermitUserRC no
    ForceCommand /opt/imageboard/current/infrastructure/access/entry.sh {scope}
"""
    return {"sshd.conf": config,
            "peers.conf": f"\n[Peer]\nPublicKey = {wg}\nAllowedIPs = {address}/32\n",
            scope: f'from="{address}",restrict {ssh}\n'}


if __name__ == "__main__":
    result = render(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    dest = Path(sys.argv[2])
    dest.mkdir(mode=0o700, exist_ok=False)
    for name, body in result.items():
        (dest / name).write_text(body, encoding="utf-8", newline="\n")
