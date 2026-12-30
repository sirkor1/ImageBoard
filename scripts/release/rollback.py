"""Возвращает только API и Web из архива успешных публикаций данного окружения."""
import os
from pathlib import Path
import re

from candidate import VERSION, require_main
from deploy import assert_idle, deploy, locked
from schema import read


def rollback(root, version, repository, run):
    assert_idle(root)
    if not re.fullmatch(VERSION, version):
        raise ValueError("Недопустимая версия")
    data = read(root / "state/published" / (version + ".json"))
    if data["version"] != version:
        raise ValueError("Версия не совпадает с манифестом")
    return deploy(root, data, repository, rollback_run=run)


if __name__ == "__main__":
    require_main(os.environ["GITHUB_REF"])
    target = os.environ["TARGET"]
    if target not in ("staging", "production"):
        raise ValueError("Неизвестное окружение")
    root = Path("/srv/imageboard") / target
    repo = os.environ["GITHUB_REPOSITORY"]
    run = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    with locked(root):
        rollback(root, os.environ["VERSION"], "ghcr.io/" + repo.lower(), run)
