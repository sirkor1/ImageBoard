"""Отдельный маршрут оператора без доступа из краткоживущей роли GitHub."""
import hashlib
import json
import re
from urllib.parse import urlsplit

from jinja2 import Environment, StrictUndefined

from control import fingerprint
from inputs import require
from install import inspect
from manifest import ALL, APP, DB, MON, ROOT, build
from operations import save
import reconcile


ROLE = "infrastructure/ansible/roles/backup/"
SCOPE = {ROLE + name for name in (
    "tasks/receiver.yml", "tasks/source.yml", "tasks/export.yml", "tasks/jobs.yml",
    "templates/source.sh.j2", "templates/imageboard-backup.service.j2",
    "templates/imageboard-backup-watch.service.j2",
    "files/imageboard-backup.timer", "files/imageboard-backup-watch.timer",
)} | {"infrastructure/backup/backup.py", "infrastructure/backup/watch.py",
     "infrastructure/ansible/roles/application/tasks/certificate.yml"}


def endpoint(path):
    require(not path.is_symlink(), "invalid_heartbeat")
    if not path.exists():
        return ""
    value = path.read_text().rstrip("\n")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        require(False, "invalid_heartbeat")
    require(port != 0 and url.scheme == "https" and url.hostname and url.username is None and not url.fragment
            and value.isascii() and all(32 < ord(c) < 127 for c in value) and len(value) <= 2048
            and not any(token in value for token in ("{{", "{%", "{#")), "invalid_heartbeat")
    return value


def protected(path):
    require(not path.is_symlink(), "invalid_protection")
    if not path.exists():
        return ""
    name = path.read_text().strip()
    require(re.fullmatch(r"[0-9]{19}-[0-9a-f]{64}\.dump\.age", name), "invalid_protection")
    return name


def source_protocol(nodes, demo):
    # Старый ForceCommand игнорировал stdin. До сверки нельзя даже попросить повтор.
    template = (ROOT / ROLE / "templates/source.sh.j2").read_text()
    script = Environment(undefined=StrictUndefined, keep_trailing_newline=True).from_string(template)
    expected = hashlib.sha256(script.render(profile=demo).encode()).hexdigest()
    inspect(nodes[DB], f"""test "$(sha256sum /usr/local/sbin/imageboard-dump | cut -d' ' -f1)" = {expected}
systemctl is-active --quiet imageboard-dump.service
grep -Fxq 'ForceCommand /usr/bin/sudo -n /usr/local/sbin/imageboard-dump' /etc/imageboard-backup/sshd.conf
""", "backup_source")


def receiver_protocol(nodes, files):
    expected = files["infrastructure/backup/backup.py"]["sha256"]
    inspect(nodes[MON], f"""test "$(sha256sum /usr/local/lib/imageboard-backup.py | cut -d' ' -f1)" = {expected}
test -f /etc/systemd/system/imageboard-backup-watch.timer
unit=imageboard-backup-retry.service
test "$(systemctl show "$unit" -p FragmentPath --value)" = "/etc/systemd/system/$unit"
test -z "$(systemctl show "$unit" -p DropInPaths --value)"
test "$(systemctl show "$unit" -p NeedDaemonReload --value)" = no
grep -Eq '^ExecStart=/usr/bin/python3 -I /usr/local/lib/imageboard-backup.py --keep [3-7] --retry$' /etc/systemd/system/$unit
""", "backup_receiver")


def protocol(nodes, demo, files):
    source_protocol(nodes, demo)
    receiver_protocol(nodes, files)


def check_survivor(nodes, target, demo, files):
    if target == MON:
        source_protocol(nodes, demo)
    if target == DB:
        receiver_protocol(nodes, files)


def maintain(machines, state, files, installed, plan_only, approve, action, lock=None):
    nodes = {m.name: m for m in machines}
    require(set(nodes) == set(ALL) and action in ("retry", "backup"), "backup_mode")
    if lock is not None:
        journal = json.loads((state / "install.json").read_text())
        require(installed and journal["prepared"] and journal["released"], "incomplete_install")
    demo = nodes[DB].inventory["all"]["vars"]["profiles"]["demo"]
    retry = action == "retry"
    url = "" if retry else endpoint(state.parent / "heartbeat.url")
    keep = "" if retry else protected(state.parent / "keep.archive")
    if retry:
        protocol(nodes, demo, files)
    profile = reconcile.profile_revision(state, nodes)
    stage = "retry_backup" if retry else "backup_maintenance"
    report = dict(mode="Reconcile", stage=stage, target="demo", checked=ALL,
                  changes=[MON] if retry else [DB, MON, APP], heartbeat="configure" if url else "unchanged",
                  retention="protect" if keep else "unchanged",
                  fingerprint=fingerprint([profile, stage, files, url, keep]))
    if plan_only:
        return dict(report, result="planned")
    require(approve(report), "plan_not_approved")
    with reconcile.environment_lock(nodes[APP]) as guard:
        require(build() == files and reconcile.profile_revision(state, nodes) == profile, "stale_inputs")
        if retry:
            protocol(nodes, demo, files)
            inspect(nodes[MON], "systemctl start imageboard-backup-retry.service", "backup_retry", timeout=2760)
        else:
            for node in (DB, MON, APP):
                require(guard.poll() is None, "lock_lost")
                nodes[node].apply_role("backup_maintenance", heartbeat_url=url if node == MON else "",
                                       preserve_archive=keep if node == MON else "")
            protocol(nodes, demo, files)
            inspect(nodes[MON], "systemctl is-active --quiet imageboard-backup.timer\n"
                    "systemctl is-active --quiet imageboard-backup-watch.timer\n"
                    "systemctl start imageboard-backup-watch.service", "backup_monitor")
            if lock is not None:
                save(state / "installed.json", lock, {**installed, **{p: files[p] for p in SCOPE}})
    return dict(report, result="verified")
