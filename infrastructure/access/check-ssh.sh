#!/bin/bash
# Только внутри одноразового ib-backup:139 с --network none. Контрольный SSH по loopback.
set -euo pipefail
test -e /.dockerenv
cd /work
python -B -m unittest discover -s infrastructure/access -v
umask 077
tmp=$(mktemp -d)
mkdir -p /run/sshd /opt/imageboard /etc/imageboard
for host in 20 30; do
  ssh -G -F infrastructure/access/controller.ssh.example "10.10.0.$host" 2>/dev/null | grep -Fx "hostname 10.20.0.$host"
done
useradd -m -s /bin/sh ib_release
usermod -p '*' ib_release
for name in host peer wrong; do
  ssh-keygen -q -t ed25519 -N '' -f "$tmp/$name"
done
cp -r scripts infrastructure /opt/imageboard/
mkdir /opt/imageboard/current
mv /opt/imageboard/{scripts,infrastructure} /opt/imageboard/current/
chmod -R a+rX /opt/imageboard/current
chmod a+x /opt/imageboard/current/infrastructure/access/entry.sh /opt/imageboard
printf '{"staging":{"ssh":"%s","wireguard":"%s"}}' "$(cut -d' ' -f1-2 "$tmp/peer.pub")" \
  "$(head -c32 /dev/urandom | base64)" > "$tmp/peers.json"
python -B infrastructure/access/access.py "$tmp/peers.json" /etc/imageboard/access
chmod 755 /etc/imageboard /etc/imageboard/access
chmod 644 /etc/imageboard/access/staging
sed -i 's/10\.20\.0\./127.0.0./g' /etc/imageboard/access/{staging,sshd.conf}
cat > "$tmp/config" <<EOF
HostKey $tmp/host
PidFile $tmp/pid
ListenAddress 127.0.0.1
Port 2022
PasswordAuthentication no
AuthorizedKeysFile none
Include /etc/imageboard/access/sshd.conf
EOF
/usr/sbin/sshd -t -f "$tmp/config"
/usr/sbin/sshd -f "$tmp/config" -E "$tmp/sshd.log"
trap 'kill "$(cat "$tmp/pid")"' EXIT
printf '[127.0.0.1]:2022 %s\n' "$(cat "$tmp/host.pub")" > "$tmp/known"
connect() {
  ssh -F /dev/null -p 2022 -b "$1" -o BatchMode=yes -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$tmp/$2" -i "$tmp/$3" \
    ib_release@127.0.0.1 "$4" </dev/null
}
actual=$(connect 127.0.0.3 known peer imageboard-check) || { cat "$tmp/sshd.log"; exit 1; }
test "$actual" = "imageboard staging"
reject() {
  if connect "$@" 2>/dev/null; then echo "Нарушена изоляция SSH"; exit 1; fi
}
reject 127.0.0.3 known peer id
reject 127.0.0.3 known peer imageboard
reject 127.0.0.4 known peer imageboard-check
reject 127.0.0.3 known wrong imageboard-check
reject 127.0.0.3 missing peer imageboard-check
echo 'SSH: профиль, ограничение команды, адрес, ключ клиента и ключ хоста проверены.'
