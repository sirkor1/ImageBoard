"""Проверка разрешения на конкретный выпуск. Секреты есть только у целевых заданий."""
import json
import os
import re
import sys
import time
from urllib.error import HTTPError

from identity import deadline
from publish import GitHub
from remote import check_environment

def require(ok, message="План выпуска изменён. Сверьте Create Release"):
    if not ok:
        raise ValueError(message)


def context(env):
    require(env["GITHUB_REPOSITORY"] == "sirkor1/ImageBoard" and env["IB_ENVIRONMENT"] == "staging"
            and env["GITHUB_REF"] == "refs/heads/main" and env["GITHUB_REF_PROTECTED"] == "true"
            and env["GITHUB_EVENT_NAME"] == "workflow_dispatch"
            and re.fullmatch("[0-9a-f]{40}", env["GITHUB_SHA"])
            and all(re.fullmatch("[0-9a-f]{64}", env[key]) for key in ("IB_CANDIDATE", "IB_APPROVED"))
            and all(re.fullmatch("[1-9][0-9]{0,19}", env[k]) for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")))
    return "actions/runs/" + env["GITHUB_RUN_ID"]


def fetch(read, path):
    try:
        return read(path)
    except HTTPError as exc:
        headers = exc.headers or {}
        if exc.code == 429 or (exc.code == 403 and (
                headers.get("Retry-After") or headers.get("X-RateLimit-Remaining") == "0")):
            raise ValueError("Лимит GitHub API. Дождитесь доступности и повторите задание") from None
        if exc.code in (401, 403):
            raise ValueError("GitHub API запретил запрос. Проверьте права задания") from None
        raise ValueError("GitHub API недоступен. Сверьте Release Status перед повтором") from None
    except (OSError, ValueError):
        raise ValueError("Нет ответа GitHub API. Сверьте Release Status перед повтором") from None


def approval(read, env):
    path = context(env)
    check_environment("release-approval")
    history = fetch(read, path + "/approvals")
    decisions = [row for row in history if any(item["name"] == "release-approval" for item in row["environments"])]
    require(decisions and all(d["state"] == "approved" for d in decisions),
            "Нет подтверждения release-approval. Проверьте защиту окружения")


def authorize(read, env, now):
    path = context(env)
    run = fetch(read, path)
    required = dict(id=int(env["GITHUB_RUN_ID"]), path=".github/workflows/create-release.yml",
                    event="workflow_dispatch", head_branch="main", head_sha=env["GITHUB_SHA"],
                    run_attempt=int(env["GITHUB_RUN_ATTEMPT"]), status="in_progress")
    require(all(run.get(k) == v for k, v in required.items()))
    batch = fetch(read, path + "/jobs?filter=all&per_page=100")
    if env.get("IB_PHASE") == "deploy" and int(env["GITHUB_RUN_ATTEMPT"]) > 1:
        restore = "restore-configuration-" + env["IB_CANDIDATE"]
        require(batch["total_count"] == len(batch["jobs"]) and not any(
            row["name"].startswith(restore) and row["conclusion"] != "skipped" for row in batch["jobs"]),
            "Обнаружен возврат настроек. Сверьте Release Status и согласуйте новый план")
    return deadline(batch, run["id"], run["head_sha"], env["IB_CANDIDATE"], env["IB_APPROVED"], now)


def main(mode, env):
    api = GitHub()
    if mode == "approve":
        approval(api.request, env)
        print("Подтверждён план приложения и узлов. Допуск действует два часа.")
    elif mode == "check":
        deadline = authorize(api.request, env, int(time.time()))
        with open(env["GITHUB_ENV"], "a") as out:
            print("IB_PERMIT=" + str(deadline) + ":" + env["IB_APPROVED"], file=out)
    else:
        raise ValueError("Неизвестный этап")


if __name__ == "__main__":
    try:
        main(sys.argv[1], os.environ)
    except Exception as exc:
        reason = str(exc) if type(exc) is ValueError and not isinstance(exc, json.JSONDecodeError) else ""
        if not reason.startswith(("Обнаружен возврат", "Лимит", "GitHub API", "Нет ответа", "Истёк срок", "Нет подтверждения")):
            reason = "Проверьте защиту окружения, SHA и исходный запуск"
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            print("Допуск отклонён. " + reason, file=out)
        sys.exit(reason)
