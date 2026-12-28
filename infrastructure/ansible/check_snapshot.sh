#!/bin/sh
set -eu
# Локальная подмена только CLI. Доступ к демону Docker отсутствует.
tmp=$(mktemp -d)
cat > "$tmp/docker" <<'EOF'
#!/bin/sh
set -eu
test "$1" = ps
case "$5" in *'{{.State}}'*) ;; *) exit 1 ;; esac
echo '{"container":"ib-demo-db","state":"running","id":"abc","image":"postgres:18"}'
EOF
chmod 700 "$tmp/docker"
export PATH="$tmp:$PATH"
ansible-playbook -i inventory.yml snapshot.yml --limit DB-01 -e ansible_connection=local -e "snapshot_path=$tmp/snapshot.json"
grep -q ib-demo-db "$tmp/snapshot.json"
