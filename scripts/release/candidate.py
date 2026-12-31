"""Версия фиксируется до проверок. Резерв создаётся только для проверенного комплекта."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from images import validate
from schema import catalog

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


def plan(repo, level):
    pages = json.loads(subprocess.check_output(
        ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100"]))
    published = [r for page in pages for r in page if not r["draft"] and not r["prerelease"]]
    latest = json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/releases/latest"])) if published else None
    previous = latest["tag_name"] if latest else None
    reserved = git("for-each-ref", "--format=%(refname:strip=4)", "refs/remotes/origin/" + PREFIX,
                   "refs/remotes/origin/release-reservations/")
    occupied = set(reserved.splitlines() + git("tag", "--list").splitlines())
    version = next_version(previous, level, occupied)
    if previous:
        subprocess.run(["git", "merge-base", "--is-ancestor", previous, "HEAD"], check=True)
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"version={version}\nbase={previous or ''}", file=out)


def record(repo, sha, version, base):
    data = json.loads(Path("images.json").read_text())
    validate(data, "ghcr.io/" + repo.lower())
    if data["sha"] != sha or not re.fullmatch(VERSION, version):
        raise ValueError("Манифест не соответствует плану")
    subjects = git("log", "--first-parent", "--format=- %s", f"{base}..{sha}" if base else sha)
    url = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    data.update(version=version, schema=catalog(), previousRelease=base, run=url, reports=url + "#artifacts")
    notes = f"{os.environ.get('NOTE', '')}\n\n{changes(subjects, repo)}\n\n[Проверки]({url}) · [Отчёты]({url}#artifacts)"
    Path("candidate").mkdir()
    Path("candidate/manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    Path("candidate/notes.md").write_text(notes.strip() + "\n", encoding="utf-8")
    # Атомарный create-only. Два запуска с одинаковым номером не могут победить.
    subprocess.run(["gh", "api", f"repos/{repo}/git/refs", "-X", "POST",
                    "-f", f"ref=refs/heads/{PREFIX}{version}", "-f", f"sha={sha}"], check=True)


if __name__ == "__main__":
    require_main(os.environ["GITHUB_REF"])
    repository, commit = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    if git("rev-parse", "HEAD") != commit:
        raise ValueError("Неверный checkout")
    if sys.argv[1] == "plan":
        plan(repository, os.environ["LEVEL"])
    elif sys.argv[1] == "record":
        record(repository, commit, os.environ["VERSION"], os.environ["BASE"])
    else:
        raise SystemExit(2)
