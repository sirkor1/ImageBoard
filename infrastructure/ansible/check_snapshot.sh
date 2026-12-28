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
# Проверяем фактический вывод закреплённой версии Ansible. Меняется только второй файл.
printf 'ok' > "$tmp/first"
cat > "$tmp/plan.yml" <<'EOF'
- hosts: database
  gather_facts: false
  tasks:
    - name: files
      ansible.builtin.copy:
        dest: "{{ playbook_dir }}/{{ item }}"
        content: ok
      loop: [first, second]
      no_log: true
EOF
ansible-playbook -i inventory.yml "$tmp/plan.yml" --check -e ansible_connection=local > "$tmp/plan.log"
python - "$tmp/plan.log" <<'PY'
import sys
from pathlib import Path
from control import planned_changes
assert planned_changes(Path(sys.argv[1]).read_text(), "DB-01") == [{"task": "files", "positions": [2]}]
PY
test ! -e "$tmp/second"
