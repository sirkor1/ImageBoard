"""Статус обязательных проверок PR. Не печатает произвольные выходы заданий."""
import json
import sys


def main():
    required = {"verify", "sql", "docs", "web", "infrastructure", "images"}
    results = json.load(sys.stdin)
    failed = sorted(name for name in required if results.get(name, {}).get("result") != "success")
    if failed or set(results) != required:
        print("::error::Не подтверждены обязательные проверки", ", ".join(failed))
        return 1
    print("Подтверждены все обязательные проверки PR")
    return 0


if __name__ == "__main__":
    sys.exit(main())
