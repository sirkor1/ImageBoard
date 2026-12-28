#!/bin/sh
set -eu
python -m unittest discover -v
ansible-inventory -i inventory.yml --list >/dev/null
for target in demo load-test; do
  python inventory.py inventory.yml "$target"
  ansible-playbook -i inventory.yml site.yml -e "target=$target" --syntax-check
done
sh check_snapshot.sh
ansible-playbook -i inventory.yml render.yml -e output=/tmp/ib-render
