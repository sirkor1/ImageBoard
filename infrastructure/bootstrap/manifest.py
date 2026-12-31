"""Перечень входов плана. Выбор потребителя никогда не даёт разрешения на запись."""
import hashlib
import json
from pathlib import Path
import re

from operations import Blocked

ROOT = Path(__file__).resolve().parents[2]
APP, DB, MON = "APP-01", "DB-01", "MON-01"
ALL = [APP, DB, MON]
TELEMETRY = {APP: "agent.yml", MON: "collector.yml"}
PANELS = json.loads((ROOT / "infrastructure/ansible/dashboards.json").read_text())
HELPERS = "node_access.py limited.py dashboards.json observe.py signals.py".split()

# Пустой список узлов означает вход сборки, проверки или расчёта плана.
# Точный список нужен, чтобы новая конфигурация не прошла без определения потребителя.
FILES = {}


def register(unit, nodes, directory, filenames):
    for name in filenames.split():
        path = f"{directory}/{name}"
        if path in FILES:
            raise ValueError(path)
        FILES[path] = (unit, nodes)


roles = "infrastructure/ansible/roles"
mon = "infrastructure/monitoring"
register("ib-telemetry", [APP], mon, "agent.yml")
register("collector", [MON], mon, "collector.yml")
register("host", ALL, mon, "host.yml")
register("monitoring", [MON], mon, "compose.yml")
register("prometheus", [MON], mon, "prometheus.yml.j2 rules.yml")
register("blackbox", [MON], mon, "blackbox.yml")
register("loki", [MON], mon, "loki.yml")
register("grafana", [MON], mon + "/grafana",
         "alerts.yml.j2 provisioning/dashboards/provider.yml provisioning/datasources/sources.yml")
for path, uid in PANELS.values():
    register("grafana", [MON], mon + "/grafana", Path(path).name)
register("grafana", [MON], roles + "/monitoring", "tasks/dashboards.yml")
register("external", [], mon, "external.sh")
register("monitoring", ALL, roles + "/monitoring", "tasks/main.yml")
register("network", ALL, roles + "/network", "handlers/main.yml tasks/main.yml tasks/access.yml templates/access.nft.j2")
register("base", ALL, roles + "/base", "tasks/main.yml tasks/access.yml tasks/reconcile.yml")
register("nginx", [APP], roles + "/application", "handlers/main.yml templates/site.conf.j2")
register("application", [APP], roles + "/application", "tasks/main.yml tasks/first_release.yml templates/config.json.j2 files/route.py")
register("database", [DB], roles + "/database", "tasks/main.yml")
register("database", [DB], "infrastructure/database",
         "access.sh compose.yml dump.sh init.sql measure.sql start.sh")
register("backup", [DB, MON], roles + "/backup", "tasks/main.yml")
register("replace", [DB, MON], roles + "/backup", "tasks/replace.yml")
register("replace", [APP], roles + "/application", "tasks/restore.yml")
register("replace", ALL, roles + "/database", "tasks/recovery.yml")
register("dump", [DB], roles + "/backup",
         "tasks/export.yml tasks/source.yml files/ib_dump files/imageboard-dump.service templates/source.sh.j2 templates/sshd.conf.j2")
register("receiver", [MON], roles + "/backup",
         "tasks/receiver.yml tasks/jobs.yml files/imageboard-backup-watch.timer templates/imageboard-backup-watch.service.j2 "
         "files/imageboard-backup.timer templates/client.conf.j2 templates/imageboard-backup.service.j2")
register("receiver", [MON], "infrastructure/backup", "backup.py watch.py")
register("controller", [], roles + "/backup", "tasks/maintenance.yml tasks/protect.yml")
register("application", [APP], roles + "/application", "tasks/certificate.yml")
register("recovery", [APP, MON], "infrastructure/bootstrap", "vault.py snapshot_files.py")
register("recovery", [APP, MON], roles + "/backup", "tasks/vault.yml")
register("recovery", [APP], roles + "/backup", "tasks/send.yml")
register("recovery", [MON], roles + "/backup", "tasks/receive.yml")
register("release", [APP], "infrastructure/access", "access.py entry.sh verify_identity.py")
register("transport", [], "infrastructure/access", "runner.py controller.ssh.example")
register("application", [APP], "infrastructure/release", "app.yml postgres-ca.yml preview.yml migrator.yml migrator-ca.yml")
register("sql", [APP, DB], "infrastructure/release", "migrations.json")
register("build", [], "infrastructure/release", "api.Dockerfile migrator.Dockerfile web.Dockerfile")
register("release", [APP], "scripts/release",
         "candidate.py deploy.py identity.py images.py postgres.py preview.py publish.py remote.py revision.py rollback.py schema.py stand.py traffic.py")
register("pipeline", [], "scripts/release", "approval.py pr_gate.py check_environments.py reports.py build_record.py promote.py recovery_proof.py")
register("pipeline", [], ".github/actions", "build-images/action.yml check-infrastructure/action.yml wireguard/action.yml")
register("pipeline", [], ".github/workflows", "direct-ansible.yml build-candidate.yml release-status.yml schema-approval.yml")
register("controller", [], "infrastructure/ansible", "actions.sh")
register("pipeline", [], ".github/workflows",
         "check-access.yml create-release.yml imageboard-ci.yml imageboard-java-http-label.yml "
         "imageboard-java-http.yml imageboard-load.yml infrastructure.yml java-http-checks.yml "
         "publish-release.yml rollback.yml run-tests.yml")
register("controller", [], "infrastructure/bootstrap",
         "backup_tasks.py inputs.py adoption.py adoption_probe.py manifest.py operations.py preflight.py run.py first_access.py material.py install.py promotion.py health.py reconcile.py replace.py recovery.py restore_db.py Start.ps1")
register("controller", [], "infrastructure/ansible",
         "control.py Dockerfile inventory.py inventory.yml load_guard.py render.yml requirements.txt site.yml snapshot.yml")
register("database", [DB], "infrastructure/ansible", "disk.py")
register("controller", [], "infrastructure/bootstrap", "actions.py")
register("controller", [], "infrastructure/ansible", "roles/base/tasks/retire.yml")
register("release", [APP], "scripts/release", "bundle.py")
register("controller", [], "infrastructure/ansible", "roles/application/tasks/delivery.yml")
register("controller", [], "infrastructure/ansible", "roles/application/tasks/staging.yml")
register("controller", [], "infrastructure/ansible", " ".join(HELPERS + ["roles/base/tasks/actions.yml"]))

register("controller", [], "infrastructure/bootstrap", "rotation.py rotate_node.py")
register("rotation", [APP, DB], roles + "/base", "tasks/rotation.yml")

EXCLUDED = {
    "infrastructure/bootstrap/lab/backup_trial.py", "infrastructure/bootstrap/lab/preview_trial.py", "infrastructure/bootstrap/lab/continuity.py",
    "infrastructure/bootstrap/lab/rotation_trial.py",
    "infrastructure/bootstrap/lab/schema_trial.py",
    "infrastructure/bootstrap/lab/release_trial.py",
    "infrastructure/bootstrap/lab/status_trial.py",
    "infrastructure/bootstrap/lab/delivery_trial.py",
    "infrastructure/bootstrap/lab/build_trial.py", "infrastructure/bootstrap/lab/build_source.py",
    "infrastructure/bootstrap/lab/actions_trial.py",
    "infrastructure/bootstrap/lab/matrix.py", "infrastructure/bootstrap/lab/matrix_host.py",
    "infrastructure/bootstrap/lab/matrix_client.py", "infrastructure/bootstrap/lab/Matrix.ps1",
    "infrastructure/bootstrap/lab/boot.py", "infrastructure/bootstrap/lab/Dockerfile",
    "infrastructure/bootstrap/lab/maintenance.py",
    "infrastructure/bootstrap/lab/replacement.py",
    "infrastructure/bootstrap/lab/restore.py",
    "infrastructure/bootstrap/lab/acceptance.py", "infrastructure/bootstrap/lab/signing.py",
    "infrastructure/bootstrap/lab/services.py", "infrastructure/bootstrap/lab/registry.py", "infrastructure/bootstrap/lab/trial.py",
    "infrastructure/bootstrap/Test-VM.ps1",
    "infrastructure/bootstrap/access.example.yml",
    "infrastructure/access/test.Dockerfile", "infrastructure/access/trial.yml",
    "infrastructure/ansible/proxy.Dockerfile", "infrastructure/ansible/proxy_trial.py",
    "infrastructure/backup/Dockerfile", "infrastructure/backup/trial.sh",
    "infrastructure/bootstrap/profile.example.yml", "infrastructure/bootstrap/Test.ps1",
    "infrastructure/database/trial.py", "infrastructure/monitoring/rules.test.yml",
    "infrastructure/load/compose.yml", "infrastructure/load/report.example.json",
    "infrastructure/release/config.example.json", "infrastructure/release/stand.yml",
    "scripts/release/rehearse.py", "scripts/release/rehearse_app.py",
    "infrastructure/access/check-ssh.sh", "infrastructure/access/check-vpn.sh",
    "infrastructure/ansible/check.sh", "infrastructure/ansible/check_snapshot.sh",
    "infrastructure/monitoring/check.sh",
}


def digest(path):
    # В перечне только текстовые входы. Git в Windows может выдавать CRLF.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def build(root=ROOT):
    files = {}
    for directory in ("infrastructure", "scripts/release", ".github/actions", ".github/workflows"):
        for path in (root / directory).rglob("*"):
            name = path.relative_to(root).as_posix()
            if (name in EXCLUDED or path.name in (".gitkeep", "README.md")
                    or re.fullmatch(r"test_\w+\.py", path.name) or "__pycache__" in path.parts
                    or name.startswith("infrastructure/backup/.incoming/")):
                continue
            if path.is_symlink():
                raise Blocked("unexpected_link")
            if not path.is_file():
                continue
            if name not in FILES:
                safe = name if re.fullmatch(r"[a-zA-Z0-9._/-]+", name) else "unknown"
                raise Blocked("unclassified:" + safe)
            unit, nodes = FILES[name]
            files[name] = {"unit": unit, "nodes": nodes, "sha256": digest(path)}
    if FILES.keys() - files.keys():
        raise Blocked("missing_input:" + sorted(FILES.keys() - files.keys())[0])
    return files


def compare(installed, desired):
    """Сравниваем со всем установленным набором. Удаление никогда не исполняется по diff."""
    changes = []
    for name in sorted(installed.keys() | desired.keys()):
        if installed.get(name) == desired.get(name):
            continue
        action = "removed" if name not in desired else "added" if name not in installed else "modified"
        old, new = installed.get(name), desired.get(name)
        review = not new or (old is not None and
                             (old["unit"] != new["unit"] or old["nodes"] != new["nodes"]))
        changes.append({"file": name, "action": action, "review": review, "before": old, "after": new})
    return changes


def read_installed(path):
    if path.is_symlink():
        raise Blocked("invalid_manifest")
    if not path.exists():
        return None
    try:
        items = json.loads(path.read_text())
        if not isinstance(items, dict) or not items:
            raise Blocked("invalid_manifest")
        for name, row in items.items():
            if (not re.fullmatch(r"(infrastructure|scripts/release|\.github/(workflows|actions))/[\w./-]+", name)
                    or ".." in Path(name).parts or row.keys() != {"unit", "nodes", "sha256"}
                    or not re.fullmatch("[a-f0-9]{64}", row["sha256"])
                    or not isinstance(row["nodes"], list) or not set(row["nodes"]) <= set(ALL)
                    or row["unit"] not in {unit for unit, _ in FILES.values()}):
                raise Blocked("invalid_manifest")
        return items
    except (OSError, ValueError, TypeError, AttributeError):
        raise Blocked("invalid_manifest") from None


if __name__ == "__main__":
    print(json.dumps(build(), sort_keys=True))
