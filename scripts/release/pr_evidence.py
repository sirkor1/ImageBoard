"""Подтверждение принятого PR по метаданным GitHub. Файлы из PR не загружаются."""
from datetime import datetime
import re

REPO = "sirkor1/ImageBoard"
REPO_ID = 1511668061
CI_ID = 468317346
CI = ".github/workflows/imageboard-ci.yml"
SOURCE = dict(repository_id=REPO_ID, event="pull_request", workflow=CI, workflow_id=CI_ID)
JOBS = {"Backend", "sql", "docs", "Web", "java / Java HTTP checks", "infrastructure", "images", "verify"}


def require(ok, reason):
    if not ok:
        raise ValueError(f"Не подтверждён PR ({reason}). Повторите все задания Build Candidate")


def positive(value):
    return type(value) is int and value > 0


def own(repo):
    return repo.get("id") == REPO_ID and repo.get("full_name") == REPO


def success(item):
    return item.get("status") == "completed" and item.get("conclusion") == "success"


def validate(pr, push):
    ids = {"number", "run", "attempt", "verify"}
    commits = {"head", "base", "merge", "tree", "push"}
    require(isinstance(pr, dict) and pr.keys() == SOURCE.keys() | ids | commits
            and SOURCE.items() <= pr.items() and pr["push"] == push
            and all(positive(pr[k]) for k in ids)
            and all(re.fullmatch("[a-f0-9]{40}", pr[k]) for k in commits), "запись")


def confirm(read, push, base, tree):
    pulls = read(f"commits/{push}/pulls")
    require(len(pulls) == 1, "неоднозначное слияние")
    pr = pulls[0]
    head = pr["head"]["sha"]
    require(pr["state"] == "closed" and pr["merged_at"] and pr["merge_commit_sha"] == push
            and pr["base"]["ref"] == "main" and pr["base"]["sha"] == base
            and own(pr["base"]["repo"]) and own(pr["head"]["repo"])
            and positive(pr["number"]) and re.fullmatch("[a-f0-9]{40}", head), "слияние")

    # После закрытия PR поле pull_requests самого запуска может быть пустым.
    runs = read(f"actions/workflows/{CI_ID}/runs?event=pull_request&head_sha={head}&per_page=100")
    require(runs["total_count"] == len(runs["workflow_runs"]) == 1, "неоднозначный запуск")
    run = runs["workflow_runs"][0]
    number, attempt = run["id"], run["run_attempt"]
    require(positive(number) and positive(attempt) and success(run)
            and own(run["repository"]) and own(run["head_repository"])
            and run["workflow_id"] == CI_ID and run["path"] == CI
            and run["event"] == "pull_request" and run["head_sha"] == head
            and datetime.fromisoformat(run["updated_at"]) <= datetime.fromisoformat(pr["merged_at"]), "источник CI")

    page = read(f"actions/runs/{number}/attempts/{attempt}/jobs?per_page=100")
    jobs = page["jobs"]
    require(page["total_count"] == len(jobs) == len(JOBS) and {j["name"] for j in jobs} == JOBS
            and len({j["id"] for j in jobs}) == len(jobs)
            and all(success(j) and j["run_id"] == number and j["run_attempt"] == attempt
                    and j["head_sha"] == head for j in jobs), "семь групп и verify одной попытки")
    verify, = (j for j in jobs if j["name"] == "verify")
    steps = [s for s in verify["steps"] if s["name"].startswith("PR ")]
    require(len(steps) == 1 and success(steps[0]), "квитанция verify")
    match = re.fullmatch(rf"PR {pr['number']} {base} ([a-f0-9]{{40}}) {tree}", steps[0]["name"])
    require(match, "дерево или база SQL")
    result = dict(**SOURCE, number=pr["number"], head=head, base=base, merge=match[1], tree=tree,
                  push=push, run=number, attempt=attempt, verify=verify["id"])
    validate(result, push)
    return result
