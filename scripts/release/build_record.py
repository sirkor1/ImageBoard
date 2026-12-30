"""Неизменяемый результат push. Номер версии принадлежит отдельной операции выпуска."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from images import validate, verify
from schema import catalog, digest

sys.path.append(str(Path(__file__).resolve().parents[2] / "infrastructure/bootstrap"))
import manifest

REPO = "sirkor1/ImageBoard"
REPO_ID = 1511668061
WORKFLOW = ".github/workflows/build-candidate.yml"
GROUPS = ("verify", "sql", "docs", "web", "java", "infrastructure", "stand", "migrations")


def require(ok):
    if not ok:
        raise ValueError("Неполная или неподтверждённая сборка main")


def source(run):
    repo = run["repository"]
    require(repo["full_name"] == REPO and repo["id"] == REPO_ID
            and run.get("head_repository", repo)["id"] == REPO_ID
            and run["event"] == "push" and run["path"] == WORKFLOW and run["head_branch"] == "main"
            and re.fullmatch("[0-9a-f]{40}", run["head_sha"])
            and all(type(run[k]) is int and run[k] > 0 for k in ("id", "run_attempt")))
    return dict(repository=REPO, repository_id=REPO_ID, event="push", workflow=WORKFLOW, branch="main",
                run=run["id"], attempt=run["run_attempt"], sha=run["head_sha"])


def reports(meta, receipts):
    expected = {group: f"{group}:{meta['sha']}:{meta['run']}:{meta['attempt']}" for group in GROUPS}
    require(len(receipts) == len(GROUPS) and set(receipts) == set(expected.values()))
    return expected


def make_record(run, images, receipts):
    meta = source(run)
    require(set(images) == {"images", "sha"} and images["sha"] == meta["sha"])
    validate(images, "ghcr.io/" + REPO.lower())
    files = manifest.build()
    record = dict(format=1, migratorPlan=1, **meta, images=images["images"], schema=catalog(),
                  reports=reports(meta, receipts),
                  url=f"https://github.com/{REPO}/actions/runs/{meta['run']}/attempts/{meta['attempt']}",
                  infrastructure=dict(format=1, sha256=digest(files), files=files))
    return dict(record, checksum=digest(record))


def validate_build(record: dict, run: dict) -> None:
    """Сверить с независимым ответом API об указанной попытке после проверки digest архива."""
    try:
        require(run["status"] == "completed" and run["conclusion"] == "success")
        meta = source(run)
        require(record.keys() == meta.keys() | {"format", "migratorPlan", "images", "reports", "url", "schema",
                                                "infrastructure", "checksum"})
        require(record["migratorPlan"] == 1)
        require(record["format"] == 1 and all(record[k] == v for k, v in meta.items()))
        require(record["checksum"] == digest({k: v for k, v in record.items() if k != "checksum"}))
        require(record["reports"] == reports(meta, record["reports"].values()))
        require(record["url"] == f"https://github.com/{REPO}/actions/runs/{meta['run']}/attempts/{meta['attempt']}")
        validate(record, "ghcr.io/" + REPO.lower())
        require(isinstance(record["schema"], dict) and record["schema"])
        infra = record["infrastructure"]
        require(infra.keys() == {"format", "sha256", "files"} and infra["format"] == 1
                and infra["files"] and digest(infra["files"]) == infra["sha256"])
        for path, row in infra["files"].items():
            require(re.fullmatch(r"(infrastructure|scripts/release|\.github/(workflows|actions))/[\w./-]+", path)
                    and ".." not in Path(path).parts and row.keys() == {"nodes", "unit", "sha256"}
                    and re.fullmatch("[0-9a-f]{64}", row["sha256"]) and set(row["nodes"]) <= set(manifest.ALL))
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("Недопустимый формат записи сборки") from exc


def main(env, mode):
    sha = env["GITHUB_SHA"]
    require(env["GITHUB_EVENT_NAME"] == "push" and env["GITHUB_REF"] == "refs/heads/main"
            and env["GITHUB_REF_PROTECTED"] == "true"
            and env["GITHUB_WORKFLOW_REF"] == f"{REPO}/{WORKFLOW}@refs/heads/main"
            and subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() == sha)
    run = dict(repository=dict(id=int(env["GITHUB_REPOSITORY_ID"]), full_name=env["GITHUB_REPOSITORY"]),
               event="push", head_branch="main", path=WORKFLOW, head_sha=sha,
               id=int(env["GITHUB_RUN_ID"]), run_attempt=int(env["GITHUB_RUN_ATTEMPT"]))
    data = json.loads(Path("images.json").read_text())
    if mode == "check":
        source(run)
        validate(data, "ghcr.io/" + REPO.lower())
        require(data["sha"] == sha)
        for ref in data["images"].values():
            verify(ref, sha)
        return
    require(mode == "record")
    record = make_record(run, data, env["RECEIPTS"].split())
    Path("build.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main(os.environ, sys.argv[1])
