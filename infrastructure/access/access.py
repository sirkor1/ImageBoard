"""Готовит файлы для проверки оператором. На входе только публичные ключи."""
import base64
import json
from pathlib import Path
import re
import sys

PEERS = {
    "staging": ("10.20.0.3", "ib_release"),
    "production": ("10.20.0.4", "ib_release"),
    "infra-plan": ("10.20.0.5", "ib_control"),
    "infra-apply": ("10.20.0.6", "ib_control"),
}


def render(keys):
    if not keys or not isinstance(keys, dict) or set(keys) - PEERS.keys():
        raise ValueError("Неизвестный профиль")
    seen = set()
    files = {"peers.conf": "", "sshd.conf": ""}
    for scope, (address, user) in PEERS.items():
        # Закрываем вход и для отключённых профилей.
        files["sshd.conf"] += f"""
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
        files[scope] = ""
        if scope not in keys:
            continue
        entry = keys[scope]
        if set(entry) != {"wireguard", "ssh"}:
            raise ValueError("Нужны только открытые ключи")
        wg, ssh = entry["wireguard"], entry["ssh"]
        if (wg in seen or ssh in seen or not re.fullmatch(r"[a-zA-Z0-9+/]{43}=", wg)
                or not re.fullmatch(r"ssh-ed25519 [a-zA-Z0-9+/]{68}", ssh)):
            raise ValueError("Неверный формат или повтор ключа")
        raw = base64.b64decode(wg, validate=True)
        if base64.b64encode(raw).decode() != wg or not any(raw):
            raise ValueError("Неверный ключ WireGuard")
        if not base64.b64decode(ssh.split()[1], validate=True).startswith(
                b"\0\0\0\x0bssh-ed25519\0\0\0\x20"):
            raise ValueError("Неверный тип SSH-ключа")
        seen.update((wg, ssh))
        files["peers.conf"] += f"\n[Peer]\nPublicKey = {wg}\nAllowedIPs = {address}/32\n"
        files[scope] = f'from="{address}",restrict {ssh}\n'
    return files


if __name__ == "__main__":
    result = render(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    dest = Path(sys.argv[2])
    dest.mkdir(mode=0o700, exist_ok=False)
    for name, body in result.items():
        (dest / name).write_text(body, encoding="utf-8", newline="\n")
