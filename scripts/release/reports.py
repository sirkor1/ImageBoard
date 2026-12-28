"""Проверка фактического выполнения TRX и JUnit без учёта пропусков."""
import os
import sys
from pathlib import Path
from xml.etree import ElementTree as ET


def count(root):
    total = 0
    for case in root.iter():
        kind = case.tag.split("}")[-1]
        if kind == "testcase":
            if case.find("failure") is not None or case.find("error") is not None:
                raise ValueError("Ошибка JUnit")
            total += case.find("skipped") is None
        elif kind == "UnitTestResult":
            if case.get("outcome") not in ("Passed", "NotExecuted"):
                raise ValueError("Ошибка TRX")
            total += case.get("outcome") == "Passed"
    if not total:
        raise ValueError("Обязательный набор пуст")
    return total


if __name__ == "__main__":
    group, *files = sys.argv[1:]
    if not files:
        raise SystemExit("Нет отчётов")
    total = sum(count(ET.parse(path).getroot()) for path in files)
    message = f"{group} — выполнено {total}"
    print(message)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            print(message, file=summary)
