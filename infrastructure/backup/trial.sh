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
grep -qx 'Persistent=true' /etc/systemd/system/imageboard-backup.timer
grep -qx 'Restart=on-failure' /etc/systemd/system/imageboard-backup.service
grep -q '^RestartPreventExitStatus=1 2 ' /etc/systemd/system/imageboard-backup.service
if grep -q '^Restart' /etc/systemd/system/imageboard-backup-retry.service; then exit 1; fi

# На границе docker exec подставляем подлинный результат dump.sh из PostgreSQL 18.
# Docker socket не подключается. Остальной конвейер работает без подмен.
cat >/usr/bin/docker <<'SH'
#!/bin/bash
set -eu
if [[ "$*" == "ps -q --filter label=com.docker.compose.project=ib-demo-db --filter label=com.docker.compose.service=database" ]]; then
    echo 012345abcdef
elif [[ "$*" == "exec -i -u postgres 012345abcdef bash -ec "* ]]; then
    while read -r line && [[ "$line" == SELECT* ]]; do echo t; done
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
# Только штатное задание может запросить новую выгрузку.
read -ra command < <(sed -n 's/^ExecStart=//p' /etc/systemd/system/imageboard-backup.service)
copy() {
    runuser -u ib_archive -- "${command[@]}"
}
(
    flock -n 8
    copy && exit 1 || test "$?" = 75
) 8<"$store"
test ! -f /var/lib/imageboard-last-dump
copy
stamp=/var/lib/imageboard-last-dump
first=$(cat "$stamp")
if copy; then exit 1; fi
test "$first" = "$(cat "$stamp")"
# Моделируем следующие сутки без смены системного времени.
next_day() {
    echo "$(( $(date +%s) - 86401 ))" > "$stamp"
    unlink /var/lib/imageboard-outbox/attempt
    unlink /run/imageboard-dump.uptime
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
if runuser -u ib_archive -- ssh -F "$cfg/client.conf" -nT source 'echo unexpected'; then exit 1; fi
echo "scheduled $(date +%s)" | runuser -u ib_archive -- ssh -F "$cfg/client.conf" -T source > /run/forced.age
grep -aq '^age-encryption.org/v1' /run/forced.age
first=$(cat "$stamp")
runuser -u ib_archive -- "${command[@]}" --retry
runuser -u ib_archive -- "${command[@]}" --retry
test "$first" = "$(cat "$stamp")"
grep -qx 'imageboard_backup_last_run_success 1' "$metrics/backup.prom"
test "$(ls -A "$store" | wc -l)" = 3
latest=$(ls "$store" | tail -1)
python3 -I /usr/local/lib/imageboard-backup.py --verify "$store/$latest"
age -d -i /run/recovery.agekey "$store/$latest" >&3

# Управляем только часами источника в одноразовом контейнере.
# На следующие сутки 02:00:00 наступает за пять секунд до разрешённой попытки.
base=$(date -u -d '2026-12-30 02:00:05' +%s)
echo "$base" > "$stamp"
echo "$((base * 1000000000))" > /var/lib/imageboard-outbox/attempt
echo "$((base + 86400 - 5))" >/run/clock
cat >/usr/sbin/date <<'SH'
#!/bin/bash
if [[ "$*" == +%s%N ]]; then echo "$(cat /run/clock)000000000"; else exec /bin/date "$@"; fi
SH
cat >/usr/sbin/sleep <<'SH'
#!/bin/bash
if [[ "$1" == 5 ]]; then
    echo "$(($(cat /run/clock) + 5))" >/run/clock
else
    exec /bin/sleep "$@"
fi
SH
chmod 0755 /usr/sbin/date /usr/sbin/sleep
if echo "scheduled $base" | /usr/local/sbin/imageboard-dump >/dev/null; then exit 1; fi
echo "scheduled $(cat /run/clock)" | /usr/local/sbin/imageboard-dump >/dev/null && exit 1 || test "$?" = 75
test "$(cat "$stamp")" = "$base"
unlink /run/imageboard-dump.uptime
echo "scheduled $(cat /run/clock)" | /usr/local/sbin/imageboard-dump > /run/shifted
test "$(cat "$stamp")" = "$((base + 86400))"
# Сбой после фиксации отметки не открывает новое окно.
read -r _ id < /run/shifted
echo "ack $id" | /usr/local/sbin/imageboard-dump | grep -qx OK
echo "$((base + 172800))" >/run/clock
touch /run/fail-after-output
unlink /run/imageboard-dump.uptime
if echo "scheduled $(cat /run/clock)" | /usr/local/sbin/imageboard-dump >/dev/null; then exit 1; fi
if echo retry | /usr/local/sbin/imageboard-dump >/dev/null; then exit 1; fi
test "$(cat "$stamp")" = "$((base + 172800))"
echo "scheduled $(cat /run/clock)" | /usr/local/sbin/imageboard-dump >/dev/null && exit 1 || test "$?" = 75
