"""Испытание границы сборки и стенда только после lab.acceptance."""
import json
from pathlib import Path
from unittest.mock import patch

from lab import acceptance, maintenance
from lab.boot import PROFILE
from lab.replacement import connected, profile
from install import inspect
import build_record
import manifest


def exercise():
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    state = PROFILE / "state"
    before = acceptance.snapshot(profile())
    facts = maintenance.state(profile())
    data = json.loads((state / "install.json").read_text())["manifest"]
    build_record.validate(data, "ghcr.io/" + build_record.REPO.lower())
    with connected() as nodes:
        output = inspect(nodes[manifest.APP], "docker image inspect " + " ".join(data["images"].values()), "images")
        actual = json.loads(output)
        for ref, image in zip(data["images"].values(), actual, strict=True):
            assert ref in image["RepoDigests"]
            assert image["Config"]["Labels"]["org.opencontainers.image.revision"] == data["sha"]
    # Исходных каталогов SQL в сети нет. Сравниваем с каталогом прошедшей установки.
    run = dict(repository=dict(full_name=build_record.REPO, id=build_record.REPO_ID),
               event="push", path=build_record.WORKFLOW, head_branch="main", head_sha=data["sha"],
               status="completed", conclusion="success", id=154, run_attempt=1)
    with patch.object(build_record, "catalog", return_value=data["schema"]):
        receipts = [f"{g}:{data['sha']}:154:1" for g in build_record.GROUPS]
        record = build_record.make_record(run, {k: data[k] for k in ("sha", "images")}, receipts)
        build_record.validate_build(record, run)
    installed = manifest.read_installed(state / "installed.json")
    changes = manifest.compare(installed, record["infrastructure"]["files"])
    assert not any(row["review"] for row in changes)
    assert record["schema"] == data["schema"] and "version" not in record
    assert facts == maintenance.state(profile()) and before == acceptance.snapshot(profile())
    print("OK APP DB MON · три digest и метки ревизии, каталог SQL, перечень входов, "
          "состояние узлов, контейнеры, тома и журнал сохранены", flush=True)


if __name__ == "__main__":
    exercise()
