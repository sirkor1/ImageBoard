#!/bin/bash
# Только внутри одноразового образа с отключённой сетью. stdout — расшифрованный дамп.
set -euo pipefail
test -f /.dockerenv
test ! -S /var/run/docker.sock
exec 3>&1 1>&2
umask 077
cat > /run/fixture
test "$(head -c 5 /run/fixture)" = PGDMP
cfg=/etc/imageboard-backup
store=/var/lib/imageboard-backup
metrics=/var/lib/imageboard-text
install -d -m 0755 /run/sshd
mkdir -p /run/demo/{database,monitoring}
ssh-keygen -q -N '' -t ed25519 -f /etc/ssh/ssh_host_ed25519_key
ssh-keygen -q -N '' -t ed25519 -f /run/demo/monitoring/pull
cp /run/demo/monitoring/pull.pub /run/demo/database/authorized_keys
age-keygen -o /run/recovery.agekey 2>/dev/null
age-keygen -y /run/recovery.agekey > /run/demo/database/recipient
printf '[127.0.0.1]:2222 %s\n' "$(cat /etc/ssh/ssh_host_ed25519_key.pub)" > /run/demo/monitoring/known_hosts
# Выполнить обе половины роли локально. Пакеты уже в образе, systemd не PID 1.
cp -r ../ansible /run/ansible
ln -s /work/infrastructure/backup /run/backup
cat > /run/ansible/local.yml <<'PLAYBOOK'
- hosts: database:monitoring
  connection: local
  gather_facts: false
  serial: 1
  vars:
    target: demo
    operation: backup
    profile: "{{ profiles.demo }}"
    secret_source: /run
    db_ip: 127.0.0.1
    mon_ip: 127.0.0.1
  roles: [backup]
PLAYBOOK
(
    cd /run/ansible
    for pass in 1 2; do
        ansible-playbook -i inventory.yml local.yml --skip-tags packages,systemd \
            -e '{"backup_keep":3}' > /run/role.log || { tail -20 /run/role.log; exit 1; }
    done
    grep -E '^(DB|MON)-01 +: .*changed=0 ' /run/role.log | grep -c 'failed=0' | grep -qx 2
)
test "$(stat -c '%a:%U' "$store")" = 700:ib_archive
test "$(stat -c '%a:%U' "$cfg/pull")" = 400:ib_archive
visudo -c -q
systemd-analyze verify imageboard-backup.timer imageboard-backup.service imageboard-dump.service
schedule=$(sed -n 's/^OnCalendar=//p' /etc/systemd/system/imageboard-backup.timer)
TZ=UTC systemd-analyze calendar --base-time='2026-01-01 02:01:00 UTC' "$schedule" | grep '2026-01-02 02:00:00 UTC'
grep -qx 'Persistent=false' /etc/systemd/system/imageboard-backup.timer

# На границе docker exec подставляем подлинный результат dump.sh из PostgreSQL 18.
# Docker socket не подключается. Остальной конвейер работает без подмен.
cat >/usr/bin/docker <<'SH'
#!/bin/bash
set -eu
if [[ "$*" == "ps -q --filter label=com.docker.compose.project=ib-demo-db --filter label=com.docker.compose.service=database" ]]; then
    echo 012345abcdef
else
    test "$*" = "exec -u postgres 012345abcdef bash /opt/ib/dump.sh imageboard_demo"
    cat /run/fixture
    test ! -f /run/fail-after-output
fi
SH
chmod 0755 /usr/bin/docker
pin() {
    printf '[127.0.0.1]:2222 %s\n' "$(cat "$1")" > "$cfg/known_hosts"
    chmod 0644 "$cfg/known_hosts"
}
/usr/sbin/sshd -t -f "$cfg/sshd.conf"
/usr/sbin/sshd -f "$cfg/sshd.conf" -E /run/export.log
# Одинаковая команда у ручного запуска и таймера.
read -ra command < <(sed -n 's/^ExecStart=//p' /etc/systemd/system/imageboard-backup.service)
copy() {
    runuser -u ib_archive -- "${command[@]}"
}
copy
stamp=/var/lib/imageboard-last-dump
first=$(cat "$stamp")
if copy; then exit 1; fi
test "$first" = "$(cat "$stamp")"
# Моделируем следующие сутки без смены системного времени.
next_day() {
    echo "$(( $(date +%s) - 86400 ))" > "$stamp"
}
for i in 1 2 3; do next_day; copy; done
test "$(find "$store" -name '*.dump.age' | wc -l)" = 3
before=$(ls "$store")
next_day
touch /run/fail-after-output
if copy; then exit 1; fi
grep -qx 'imageboard_backup_last_run_success 0' "$metrics/backup.prom"
unlink /run/fail-after-output
if copy; then exit 1; fi
next_day
pin /run/demo/monitoring/pull.pub
if copy; then exit 1; fi
test "$before" = "$(ls "$store")"
pin /etc/ssh/ssh_host_ed25519_key.pub
# Попытка передать собственную команду всё равно запускает только экспорт.
runuser -u ib_archive -- ssh -F "$cfg/client.conf" -nT source 'echo unexpected' > /run/forced.age
grep -aq '^age-encryption.org/v1' /run/forced.age
next_day
copy
grep -qx 'imageboard_backup_last_run_success 1' "$metrics/backup.prom"
test "$(ls -A "$store" | wc -l)" = 3
latest=$(ls "$store" | tail -1)
python3 -I /usr/local/lib/imageboard-backup.py --verify "$store/$latest"
age -d -i /run/recovery.agekey "$store/$latest" >&3
