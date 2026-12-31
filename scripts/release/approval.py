"""Проверка разрешения на конкретный выпуск. Секреты есть только у целевых заданий."""
import json
import os
import re
import sys
import time
from urllib.error import HTTPError

from identity import deadline, job_deadline
from publish import GitHub
from remote import check_environment

def require(ok, message="План выпуска изменён. Сверьте Create Release"):
    if not ok:
        raise ValueError(message)


def operation_workflow(decision):
    # Значения приходят через env. В имени задания только тип операции и проверенные идентификаторы.
    version = r"v[0-9]+\.[0-9]+\.[0-9]+"
    digest = r"[0-9a-f]{64}"
    for pattern, workflow in (
            ("install-approved-" + digest, "create-release"),
            ("publish-approved-" + version, "publish-release"),
            ("rollback-approved-" + version + "-(0|[1-9][0-9]{0,19})", "rollback"),
            ("schema-approved-(approve|hold|cancel|reconcile)-" + version + "-" + digest, "schema-approval"),
            ("infra-approved-" + digest, "infrastructure"),
            ("control-approved-(demo|load-test)-(application|database|monitoring)-"
             "(address|bootstrap|restrict|maintain|database|application|monitoring|backup)-" + digest, "infrastructure")):
        if re.fullmatch(pattern, decision):
            return workflow
    raise ValueError("Неизвестный план операции")


def context(env, standalone=False):
    require(env["GITHUB_REPOSITORY"] == "sirkor1/ImageBoard" and env["IB_ENVIRONMENT"] == "staging"
            and env["GITHUB_REF"] == "refs/heads/main" and env["GITHUB_REF_PROTECTED"] == "true"
            and env["GITHUB_EVENT_NAME"] == "workflow_dispatch"
            and re.fullmatch("[0-9a-f]{40}", env["GITHUB_SHA"])
            and all(re.fullmatch("[1-9][0-9]{0,19}", env[k]) for k in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")))
    if standalone:
        operation_workflow(env["IB_DECISION"])
    else:
        require(all(re.fullmatch("[0-9a-f]{64}", env[key]) for key in ("IB_CANDIDATE", "IB_APPROVED")))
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


def approval(read, env, *, standalone=False):
    path = context(env, standalone)
    check_environment("approval")
    history = fetch(read, path + "/approvals")
    decisions = [row for row in history if any(item["name"] == "approval" for item in row["environments"])]
    require(decisions and all(d["state"] == "approved" for d in decisions),
            "Нет подтверждения approval. Проверьте защиту окружения")


def authorize(read, env, now, *, standalone=False):
    path = context(env, standalone)
    run = fetch(read, path)
    workflow = operation_workflow(env["IB_DECISION"]) if standalone else "create-release"
    required = dict(id=int(env["GITHUB_RUN_ID"]), path=f".github/workflows/{workflow}.yml",
                    event="workflow_dispatch", head_branch="main", head_sha=env["GITHUB_SHA"],
                    run_attempt=int(env["GITHUB_RUN_ATTEMPT"]), status="in_progress")
    require(all(run.get(k) == v for k, v in required.items()))
    batch = fetch(read, path + "/jobs?filter=all&per_page=100")
    if standalone:
        return job_deadline(batch, run["id"], run["head_sha"], env["IB_DECISION"], now)
    if env.get("IB_PHASE") == "deploy" and int(env["GITHUB_RUN_ATTEMPT"]) > 1:
        restore = "restore-configuration-" + env["IB_CANDIDATE"]
        require(batch["total_count"] == len(batch["jobs"]) and not any(
            row["name"].startswith(restore) and row["conclusion"] != "skipped" for row in batch["jobs"]),
            "Обнаружен возврат настроек. Сверьте Release Status и согласуйте новый план")
    return deadline(batch, run["id"], run["head_sha"], env["IB_CANDIDATE"], env["IB_APPROVED"], now)


def main(mode, env):
    api = GitHub()
    if mode in ("approve", "operation"):
        approval(api.request, env, standalone=mode == "operation")
        print("План подтверждён. Допуск действует два часа.")
    elif mode == "check-operation":
        authorize(api.request, env, int(time.time()), standalone=True)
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
