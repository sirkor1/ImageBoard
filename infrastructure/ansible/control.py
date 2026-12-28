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


def require_plan(approval, data):
    if approval != fingerprint(data):
        raise ValueError("План изменился, требуется повтор проверки")


def scope(role, action, target="demo"):
    if action == "monitoring" and target == "load-test" and role != "application":
        raise ValueError("У load-test отдельная очередь только на APP")
    common = {"address", "restrict", "bootstrap", "maintain", "monitoring"}
    if (role, action) == ("storage", "storage"):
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


def check_actions(plan):
    changes = {}
    for resource in plan.get("resource_changes", []):
        actions = resource["change"]["actions"]
        if "delete" in actions or "forget" in actions:
            raise ValueError("Удаление и замена запрещены")
        if actions != ["no-op"]:
            changes[resource["address"]] = actions
    return changes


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


def storage(data, approval):
    with tempfile.TemporaryDirectory(dir=CONTROL) as directory:
        source = ROOT.parent / "terraform"
        state = CONTROL / "backup.tfstate"
        if not state.exists() and not (CONTROL / "empty-project.confirmed").is_file():
            raise ValueError("Восстановите состояние Terraform или подтвердите пустой проект")
        args = ["terraform", "-chdir=" + str(source)]
        run(args + ["init", "-input=false", "-lockfile=readonly"])
        plan = str(Path(directory) / "plan")
        run(args + ["plan", "-input=false", "-state=" + str(state), "-out=" + plan,
                    "-var-file=" + str(CONTROL / "backup.tfvars")])
        decoded = json.loads(run(args + ["show", "-json", plan]))
        data["changes"] = check_actions(decoded)
        data["planned"] = fingerprint(decoded["planned_values"])
        if confirm(data, approval):
            run(args + ["apply", "-input=false", "-state=" + str(state), plan])


def main():
    target, role, operation = (os.environ[key] for key in ("TARGET", "ROLE", "OPERATION"))
    scope(role, operation, target)
    sha = run(["git", "rev-parse", "HEAD"]).decode().strip()
    if (sha != os.environ["GITHUB_SHA"] or os.environ["GITHUB_REF"] != "refs/heads/main"
            or os.environ.get("APPROVED_CHANGE") != "DVP-138" or target not in ("demo", "load-test")):
        raise ValueError("Нет разрешения или ревизия изменилась")
    approval = os.environ.get("PLAN", "")
    data = dict(sha=sha, target=target, role=role, operation=operation)
    if operation == "storage":
        if target != "demo":
            raise ValueError("Хранилище не относится к нагрузочному профилю")
        storage(data, approval)
        return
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
    revision = (vault / "revision").read_text().strip()
    if not revision:
        raise ValueError("Отсутствует версия хранилища секретов")
    data["inputs"] = fingerprint([source, options, revision])
    options.update(target=target, operation=operation, change_approved=True, secret_revision=revision,
                   secret_source=str(CONTROL / "secrets"))
    cmd = ["ansible-playbook", "-i", str(inventory), "site.yml", "--limit", "localhost," + host,
           "-e", json.dumps(options)]
    if operation in ("application", "database", "monitoring", "maintain"):
        data["services"] = snapshot(inventory, host)
        data["intent"] = {"database": "compose up database exporter",
                          "monitoring": "compose up monitoring and exporters" if target == "demo" else "compose up ib-telemetry",
                          "application": "configure proxy, network and key volume",
                          "maintain": "maintain packages and secrets"}[operation]
    report = run(cmd + ["--check"]).decode()
    if not re.search(r"(?m)^" + re.escape(host) + r"\s+: ok=[1-9]", report):
        raise ValueError("Выбранный узел не проверен")
    data["changes"] = re.findall(r"(?m)^TASK \[([^\]]+)\][^\n]*\nchanged:", report)
    if confirm(data, approval):
        if "services" in data and snapshot(inventory, host) != data["services"]:
            raise ValueError("Состояние контейнеров изменилось")
        run(cmd)
        print("Применение завершено", operation, host)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
