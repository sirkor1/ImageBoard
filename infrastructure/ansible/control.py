"""Контроллер DVP-139. План и применение исполняются под блокировкой DVP-65."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import yaml
from inventory import GROUPS, validate

ROOT = Path(__file__).resolve().parent
CONTROL = Path("/srv/ib-control")


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def revision(content, secret=None):
    if secret is not None:
        content = content.rstrip() + secret
    return hashlib.sha256(content.encode()).hexdigest()


def telemetry_labels(secret):
    return {unit: revision((ROOT.parent / "monitoring" / (unit + ".yml")).read_text(), secret)
            for unit in ("agent", "collector")}


def require_plan(approval, data):
    if approval != fingerprint(data):
        raise ValueError("План изменился, требуется повтор проверки")


def scope(role, action, target="demo"):
    if action == "monitoring" and target == "load-test" and role != "application":
        raise ValueError("У load-test отдельная очередь только на APP")
    common = {"address", "restrict", "bootstrap", "maintain", "monitoring"}
    if action == "backup" and target == "demo" and role in ("database", "monitoring"):
        return
    if role not in GROUPS or not (action in common or action == role):
        raise ValueError("Некорректная пара роли и операции")


def services(rows):
    return sorted(({k: row[k] for k in ("container", "state", "id", "image")}
                   for row in rows), key=lambda row: row["container"])


def snapshot(inventory, host):
    with tempfile.TemporaryDirectory(dir=CONTROL) as tmp:
        path = Path(tmp) / "services.json"
        run(["ansible-playbook", "-i", str(inventory), "snapshot.yml", "--limit", host,
             "-e", json.dumps({"snapshot_path": str(path)})])
        return services(json.loads(path.read_text()))


def run(args, cwd=ROOT):
    result = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1200)
    if result.returncode:
        raise RuntimeError(f"Ошибка {args[0]}, код {result.returncode}. Сверьте состояние на контроллере.")
    return result.stdout


def confirm(data, approved):
    print(json.dumps(data, ensure_ascii=False), flush=True)
    print("План", fingerprint(data), flush=True)
    if approved:
        require_plan(approved, data)
    return bool(approved)


def planned_changes(report, host):
    """Сверяем все результаты цикла с итогом Ansible, не выводя значения item."""
    recap = re.search(r"(?m)^" + re.escape(host) + r"\s+: ok=[1-9]\d*\s+changed=(\d+)\b", report)
    if not recap:
        raise ValueError("Выбранный узел не проверен")
    changes = []
    task = None
    status = re.compile(r"^(ok|changed|skipping): \[" + re.escape(host) + r"\]")
    for line in report.splitlines():
        header = re.match(r"^(?:TASK|RUNNING HANDLER) \[(.+)\] \*+", line)
        if header:
            task = {"task": header[1], "positions": []}
            position = 0
        result = status.match(line)
        if result and task:
            position += 1
            if result[1] == "changed":
                if not task["positions"]:
                    changes.append(task)
                task["positions"].append(position)
    if len(changes) != int(recap[1]):
        raise ValueError("План не совпадает с итогом Ansible")
    return changes


def main():
    target, role, operation = (os.environ[key] for key in ("TARGET", "ROLE", "OPERATION"))
    scope(role, operation, target)
    sha = run(["git", "rev-parse", "HEAD"]).decode().strip()
    if (sha != os.environ["GITHUB_SHA"] or os.environ["GITHUB_REF"] != "refs/heads/main"
            or os.environ.get("APPROVED_CHANGE") != "DVP-138" or target not in ("demo", "load-test")):
        raise ValueError("Нет разрешения или ревизия изменилась")
    approval = os.environ.get("PLAN", "")
    data = dict(sha=sha, target=target, role=role, operation=operation)
    inventory = CONTROL / "inventory.yml"
    source = yaml.safe_load(inventory.read_text())
    validate(source, target)
    host = next(iter(source["all"]["children"][role]["hosts"]))
    data["host"] = host
    settings = CONTROL / "settings.json"
    options = json.loads(settings.read_text())
    if set(options) - {"private_nic_verified", "second_vpn_session", "console_verified",
                       "maintenance_window", "initial_volume", "telegram_chat", "peak_bytes"}:
        raise ValueError("Лишние настройки")
    vault = CONTROL / "secrets" / target / role
    # Привязка плана к версии источника без включения значений в отчёт.
    revision_path = vault / "revision"
    revision = revision_path.read_text().strip()
    if not revision:
        raise ValueError("Отсутствует версия хранилища секретов")
    data["inputs"] = fingerprint([source, options, revision])
    # Не даём внешним group_vars и host_vars подменить проверенные профили.
    options.update(profiles=source["all"]["vars"]["profiles"],
                   backup_keep=source["all"]["vars"].get("backup_keep", 7),
                   target=target, operation=operation, change_approved=True, secret_revision=revision,
                   secret_source=str(CONTROL / "secrets"))
    if operation == "monitoring":
        options["telemetry_labels"] = telemetry_labels(revision)
    cmd = ["ansible-playbook", "-i", str(inventory), "site.yml", "--limit", "localhost," + host,
           "-e", json.dumps(options)]
    if operation == "backup":
        data["intent"] = "restricted export" if role == "database" else "enable encrypted backup timer"
    if operation in ("application", "database", "monitoring", "maintain"):
        data["services"] = snapshot(inventory, host)
        data["intent"] = {"database": "compose up database exporter",
                          "monitoring": "compose up monitoring and exporters" if target == "demo" else "compose up ib-telemetry",
                          "application": "configure proxy, network and key volume",
                          "maintain": "maintain packages and secrets"}[operation]
    report = run(cmd + ["--check"]).decode()
    data["changes"] = planned_changes(report, host)
    if confirm(data, approval):
        if "services" in data and snapshot(inventory, host) != data["services"]:
            raise ValueError("Состояние контейнеров изменилось")
        current = [yaml.safe_load(inventory.read_text()), json.loads(settings.read_text()),
                   revision_path.read_text().strip()]
        if fingerprint(current) != data["inputs"]:
            raise ValueError("Настройки изменились после проверки, нужен новый план")
        run(cmd)
        print("Применение завершено", operation, host)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
