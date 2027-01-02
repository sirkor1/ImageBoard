#!/bin/bash
# Два одноразовых Linux-контейнера, сеть Docker internal, без опубликованных портов.
set -euo pipefail
test -e /.dockerenv
cd /work
umask 077
if [[ "$1" == server ]]; then
  /usr/bin/python3 -B infrastructure/access/verify_identity.py
  mkdir -p /run/sshd /opt/imageboard/current /etc/imageboard
  useradd -m -s /bin/sh ib_release
  usermod -p '*' ib_release
  cp -r scripts infrastructure /opt/imageboard/current/
  chmod -R a+rX /opt/imageboard
  chmod +x /opt/imageboard/current/infrastructure/access/entry.sh
  ssh-keygen -q -t ed25519 -N '' -f /run/host
  ssh-keygen -q -t ed25519 -N '' -f /keys/client
  cut -d' ' -f1-2 /run/host.pub > /keys/host.pub
  wg genkey > /run/server
  wg pubkey < /run/server > /keys/server.pub
  wg genkey > /keys/wg
  printf '{"staging":{"ssh":"%s","wireguard":"%s"}}' "$(cut -d' ' -f1-2 /keys/client.pub)" \
    "$(wg pubkey < /keys/wg)" > /run/public.json
  python -B infrastructure/access/access.py /run/public.json /etc/imageboard/access
  chmod 755 /etc/imageboard /etc/imageboard/access
  chmod 644 /etc/imageboard/access/staging
  ip link add wg0 type wireguard
  ip addr add 10.20.0.1/24 dev wg0
  wg set wg0 listen-port 51820 private-key /run/server
  wg addconf wg0 /etc/imageboard/access/peers.conf
  ip link set wg0 up
  python - <<'PY'
from pathlib import Path
import subprocess
from jinja2 import Template, StrictUndefined
import yaml
base = Path("infrastructure/ansible")
template = Template((base / "roles/network/templates/access.nft.j2").read_text(), undefined=StrictUndefined)
profiles = yaml.safe_load((base / "inventory.yml").read_text())["all"]["vars"]["profiles"]
for role in ["database", "monitoring", "application"]:
    text = template.render(group_names=[role], vpn_interface="wg0", private_interface="eth0",
                           app_ip="10.10.0.10", db_ip="10.10.0.20", mon_ip="10.10.0.30", profiles=profiles)
    subprocess.run(["nft", "-c", "-f", "-"], text=True, input=text+"\n", check=True)
    if role == "application":
        subprocess.run(["nft", "-f", "-"], text=True, input=text+"\n", check=True)
PY
  printf 'HostKey /run/host\nPasswordAuthentication no\nAuthorizedKeysFile none\nInclude /etc/imageboard/access/sshd.conf\n' >/run/config
  /usr/sbin/sshd -t -f /run/config
  # На соседнем порту есть слушатель, но пакет от runner обязан попасть под запрет.
  mkdir /run/empty
  python -m http.server 80 --bind 10.20.0.1 --directory /run/empty &
  touch /run/ready
  exec /usr/sbin/sshd -D -e -f /run/config
fi
test "$1" = client
export GITHUB_EVENT_NAME=workflow_dispatch GITHUB_REF=refs/heads/main GITHUB_REPOSITORY=sirkor1/ImageBoard
export SCOPE=staging OPERATION=check RUNNER_TEMP=/tmp
WG_ENDPOINT=$(getent ahostsv4 app | awk 'NR==1 {print $1}')
export WG_ENDPOINT
export WIREGUARD_PRIVATE_KEY="$(cat /keys/wg)" DEPLOY_SSH_PRIVATE_KEY="$(cat /keys/client)"
export SSH_HOST_PUBLIC_KEY="$(cat /keys/host.pub)" WG_SERVER_PUBLIC_KEY="$(cat /keys/server.pub)"
# Прямой вход по адресу Docker должен быть закрыт. Разрешён только порт SSH внутри VPN.
python - "$WG_ENDPOINT" <<'PY'
import socket, sys
with socket.socket() as sock:
    sock.settimeout(1)
    if not sock.connect_ex((sys.argv[1], 22)):
        raise SystemExit("SSH доступен в обход VPN")
PY
python -B infrastructure/access/runner.py
# Для отрицательной пробы сохраняем тот же туннель до завершения проверок.
python -B - <<'PY'
import os, socket, subprocess, sys
from pathlib import Path
sys.path.insert(0, "infrastructure/access")
from runner import ConnectionFailure, transmit


def check_ports(argv, **kwargs):
    if argv[0] == "ssh":
        with socket.socket() as sock:
            sock.settimeout(1)
            try:
                sock.connect(("10.20.0.1", 80))
            except TimeoutError:
                pass
            else:
                raise RuntimeError("Ожидалось отбрасывание пакета к HTTP")
    return subprocess.run(argv, **kwargs)


transmit(os.environ, check_ports)

# Временные ключи действуют только в этой сети. Не печатаем сообщения SSH или адреса.
other_host = " ".join(Path("/keys/client.pub").read_text().split()[:2])
own_peer = subprocess.check_output(["wg", "pubkey"], input=os.environ["WIREGUARD_PRIVATE_KEY"], text=True).strip()
other_peer = subprocess.check_output(["wg", "pubkey"], input=subprocess.check_output(["wg", "genkey"])).decode().strip()
for changes, expected in ((dict(SSH_HOST_PUBLIC_KEY=other_host), "ssh_host_key"),
                          (dict(WG_SERVER_PUBLIC_KEY=own_peer), "vpn_unavailable"),
                          (dict(WG_SERVER_PUBLIC_KEY=other_peer), "vpn_unavailable")):
    try:
        transmit(dict(os.environ, **changes))
    except ConnectionFailure as error:
        assert str(error) == expected, str(error)
    else:
        raise AssertionError("Принят неверный ключ")
    print("OK", expected)
PY
test -z "$(wg show interfaces)"
echo "WireGuard и SSH: staging подтверждён, интерфейс клиента удалён."
