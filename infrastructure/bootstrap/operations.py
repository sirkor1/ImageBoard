"""Проверка фактического состояния и безопасный повтор этапов одной операции."""
from collections.abc import Callable
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile


class Blocked(Exception):
    """Только фиксированный код ошибки, без содержимого входных данных."""


@dataclass(frozen=True)
class Step:
    name: str
    observe: Callable[[], str]
    apply: Callable[[], None] | None = None
    irreversible: bool = False


def save(path, directory, journal):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(json.dumps(journal, sort_keys=True).encode())
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, path)
            os.fsync(directory)
        finally:
            tmp.unlink(missing_ok=True)


def execute(state, identity, steps, plan_only):
    """Доступ к единственному журналу окружения. В плане нет даже файла блокировки."""
    directory = os.open(state, os.O_DIRECTORY | os.O_RDONLY)
    try:
        try:
            lock = fcntl.LOCK_SH if plan_only else fcntl.LOCK_EX
            fcntl.flock(directory, lock | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("operation_busy") from None
        return _locked(Path(state) / "operation.json", directory, identity, steps, plan_only)
    finally:
        os.close(directory)


def _locked(path, directory, identity, steps, plan_only):
    if path.is_symlink():
        raise Blocked("invalid_journal")
    journal = {"identity": identity, "done": [], "pending": None, "once": []}
    if path.exists():
        try:
            saved = json.loads(path.read_text())
        except (ValueError, OSError):
            raise Blocked("invalid_journal") from None
        if (not isinstance(saved, dict) or saved.keys() != journal.keys()
                or not isinstance(saved["identity"], str)
                or not re.fullmatch("[a-f0-9]{64}", saved["identity"])
                or not all(isinstance(saved[k], list) and all(isinstance(s, str) and s
                           for s in saved[k]) for k in ("done", "once"))
                or (saved["pending"] is not None and not isinstance(saved["pending"], str))):
            raise Blocked("invalid_journal")
        if saved["identity"] == identity:
            journal = saved
        elif saved["pending"] is not None:
            raise Blocked("pending_other_inputs")
        else:
            # Идентификатор необратимого шага относится к ресурсу, не к ревизии кода.
            journal["once"] = saved["once"]

    facts = {step.name: step.observe() for step in steps}
    if len(facts) != len(steps) or not set(facts.values()) <= {"ready", "missing", "unknown"}:
        raise Blocked("invalid_step")
    pending = journal["pending"]
    if pending is not None and facts.get(pending) != "ready":
        raise Blocked("pending_verification")
    if any(facts[name] != "ready" for name in journal["once"] if name in facts):
        raise Blocked("lost_evidence")

    changes = [name for name, result in facts.items() if result == "missing"]
    unknown = [s.name for s in steps if facts[s.name] == "unknown"
               or (facts[s.name] == "missing" and s.apply is None)]
    report = {"changes": changes, "unknown": unknown, "result": "plan"}
    if unknown:
        return {**report, "result": "partial" if plan_only else "blocked"}
    if plan_only:
        return report

    if pending is not None:
        journal["pending"] = None
        if pending not in journal["once"]:
            journal["once"].append(pending)
        if pending not in journal["done"]:
            journal["done"].append(pending)
        save(path, directory, journal)

    for step in steps:
        # Зависимости могли измениться после предыдущего шага. Не расширять план молча.
        status = step.observe()
        if status != "ready":
            if status != "missing" or step.name not in changes or step.apply is None:
                raise Blocked("plan_changed")
            if step.irreversible:
                journal["pending"] = step.name
                save(path, directory, journal)
            step.apply()
            if step.observe() != "ready":
                raise Blocked("postcondition")
        if step.irreversible and step.name in changes:
            if step.name not in journal["once"]:
                journal["once"].append(step.name)
            journal["pending"] = None
        if step.name not in journal["done"]:
            journal["done"].append(step.name)
        if step.name in changes:
            save(path, directory, journal)
    return {**report, "result": "verified"}
