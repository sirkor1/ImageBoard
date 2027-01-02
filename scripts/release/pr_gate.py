"""Статус обязательных проверок PR. Не печатает произвольные выходы заданий."""
import json
import os
import sys

REQUIRED = {"verify", "sql", "docs", "web", "infrastructure", "images", "java"}


def confirmed(name, job, revision, attempt):
    if not isinstance(job, dict) or job.get("result") != "success":
        return False
    outputs = job.get("outputs")
    # У вызываемого workflow выход общий для Run Tests и PR.
    key = "receipts" if name == "java" else "receipt"
    receipt = outputs.get(key) if isinstance(outputs, dict) else None
    if not isinstance(receipt, str):
        return False
    origin, _, number = receipt.rpartition(":")
    # При повторе только упавших заданий GitHub сохраняет прежние успешные результаты.
    return (origin == f"{name}:{revision}" and number.isdecimal()
            and 1 <= int(number) <= attempt)


def main():
    results = json.load(sys.stdin)
    revision = f"{os.environ['GITHUB_SHA']}:{os.environ['GITHUB_RUN_ID']}"
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    failed = sorted(name for name in REQUIRED if not confirmed(name, results.get(name), revision, attempt))
    if failed or set(results) != REQUIRED:
        print("::error::Не подтверждены обязательные проверки", ", ".join(failed))
        return 1
    print("Подтверждены все обязательные проверки PR")
    return 0


if __name__ == "__main__":
    sys.exit(main())
