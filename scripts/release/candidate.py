"""Имена версий, ссылки на изменения и общие проверки кандидата."""
import re
import subprocess

VERSION = r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
PREFIX = "release-candidates/"


def require_main(ref):
    if ref != "refs/heads/main":
        raise ValueError("Разрешена только main")


def next_version(previous, level, occupied):
    match = re.fullmatch(VERSION, previous or "v0.0.0")
    if not match:
        raise ValueError("Некорректная версия релиза")
    parts = list(map(int, match.groups()))
    index = ["major", "minor", "patch"].index(level)
    parts[index] += 1
    parts[index+1:] = [0] * (2-index)
    while (version := "v%d.%d.%d" % tuple(parts)) in occupied:
        parts[2] += 1
    return version


def changes(subjects, repo):
    text = re.sub(r"\bDVP-\d+\b", lambda m: f"[{m[0]}](https://sirkor.atlassian.net/browse/{m[0]})", subjects)
    return re.sub(r"#(\d+)", lambda m: f"[{m[0]}](https://github.com/{repo}/pull/{m[1]})", text)


def git(*args):
    return subprocess.check_output(["git", *args], text=True, encoding="utf-8").strip()
