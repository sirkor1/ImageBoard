"""Общие отпечатки Reconcile и проверка обезличенного отчёта Ansible."""
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def revision(content, secret=None):
    if secret is not None:
        content = content.rstrip() + secret
    return hashlib.sha256(content.encode()).hexdigest()


def telemetry_labels(secret):
    return {unit: revision((ROOT.parent / "monitoring" / (unit + ".yml")).read_text(), secret)
            for unit in ("agent", "collector")}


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


if __name__ == "__main__":
    raise SystemExit("Прежняя команда отключена. Для demo используйте Reconcile.")
