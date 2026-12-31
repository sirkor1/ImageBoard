"""Одна настоящая выгрузка и замена выключенной DB. Только одноразовая лаборатория."""
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

import yaml

from lab.acceptance import main as install
from lab.boot import LAB, PROFILE, DISKS
from lab.replacement import connected, continuity, denied, execute, github, invoke, isolate, profile
from install import inspect
from manifest import APP, DB, MON
import recovery
import replace
import restore_db

OWNER = LAB / "owner.age"
PROOF = PROFILE / "replace.yml"
ARCHIVES = "/var/lib/imageboard-backup"
LATEST = """docker exec -u postgres ib-demo-db-database-1 psql -XAtq -d imageboard_demo -c "
SELECT id, floor(extract(epoch from published_at))::bigint
FROM posts.posts ORDER BY published_at DESC LIMIT 1" """


def checkpoint():
    with connected() as nodes:
        db, mon = nodes[DB], nodes[MON]
        denied(lambda: restore_db.preflight(nodes, {"incident_at": int(time.time())}, {}),
               "old_database_reachable")
        print("OK отказ при доступной прежней DB", flush=True)
        marker, when = inspect(db, LATEST, "checkpoint").split("|")
        inspect(mon, f"""test -z "$(ls -A {ARCHIVES})"
systemctl start imageboard-backup.service""", "first_archive", timeout=300)
        name = inspect(mon, f"ls -1 {ARCHIVES}", "archive")
        assert name.endswith(".dump.age") and "\n" not in name
        attempt = restore_db.stamp(db)
        probe = replace.read_state(PROFILE / "state/recovery.json")["probe"]
        time.sleep(2)
        recovery.request("lab.invalid", "posts", probe["cookie"], dict(communityId=None, text="После копии"))
        last, latest = inspect(db, LATEST, "last_write").split("|")
        assert last != marker and int(latest) > int(when)
        point = dict(archive=name, checkpoint=marker, last_write_at=int(latest),
                     last_attempt_at=attempt, accept_loss_seconds=3600)
    print("OK единственный архив с MON и подтверждённая запись после него", flush=True)
    return point


def lose_database(point):
    assert replace.read_state(PROFILE / "state/recovery.json")["last_attempt_at"] == point["last_attempt_at"]
    point["incident_at"] = int(time.time())
    (LAB / "point.json").write_text(json.dumps(point))
    isolate(DB)
    point["archive"] = "latest"
    PROOF.write_text(yaml.safe_dump(dict(yaml.safe_load(PROOF.read_text()), **point)))


def prepare():
    continuity()
    point = checkpoint()
    assert execute(profile())["result"] == "verified"
    lose_database(point)


def negative():
    with patch.object(restore_db, "KEY", LAB / "missing-key"):
        denied(lambda: invoke(DB), "owner_key")
    point = yaml.safe_load(PROOF.read_text())
    original = json.loads((LAB / "point.json").read_text())["archive"]
    bad = original[:20] + "0" * 64 + ".dump.age"
    # Повреждаем только отдельный экземпляр на лабораторном MON.
    with connected() as nodes:
        inspect(nodes[MON], f"printf damaged >{ARCHIVES}/{bad}", "corrupt_copy")
    try:
        PROOF.write_text(yaml.safe_dump(dict(point, archive=bad)))
        denied(lambda: invoke(DB), "archive_checksum")
    finally:
        PROOF.write_text(yaml.safe_dump(point))
        with connected() as nodes:
            inspect(nodes[MON], f"unlink {ARCHIVES}/{bad}", "remove_fixture")
    assert github(replace.GATE)["value"] == replace.OPEN
    plan = invoke(DB, plan=True)
    assert plan["result"] == "planned" and plan["archive"] == original
    assert github(replace.GATE)["value"] == replace.OPEN
    print("OK отказ без ключа, повреждение, план без изменений", flush=True)


def interrupt():
    restore = restore_db.restore

    def disconnect(*args):
        restore(*args)
        raise KeyboardInterrupt

    with patch.object(restore_db, "restore", side_effect=disconnect):
        try:
            invoke(DB)
        except KeyboardInterrupt:
            assert github(replace.GATE)["value"].startswith("replace-")
            assert DISKS.joinpath(DB + ".raw").is_file()
            with connected() as nodes:
                demo = nodes[APP].inventory["all"]["vars"]["profiles"]["demo"]
                assert restore_db.api_status(nodes[APP], demo)[1] == "exited"
            print("OK обрыв после COMMIT при закрытой записи", flush=True)
        else:
            raise AssertionError("Не достигнут обрыв после pg_restore")


def snapshot():
    with connected() as nodes:
        return {k: inspect(node, r"""
docker ps -aq --no-trunc | sort | xargs docker inspect -f '{{.Id}} {{.State.StartedAt}}'
docker volume ls -q | sort | xargs -r docker volume inspect -f '{{.Name}} {{.CreatedAt}}'
if test -e /var/lib/imageboard-last-dump; then cat /var/lib/imageboard-last-dump; fi
if test -d /var/lib/imageboard-backup; then ls -1 /var/lib/imageboard-backup; fi
""", "repeat") for k, node in nodes.items()}


def finish():
    point = json.loads((LAB / "point.json").read_text())
    probe = replace.read_state(PROFILE / "state/recovery.json")["probe"]
    stages = []

    def approve(report):
        stages.append(report["stage"])
        if report["stage"] == "enable_writes":
            recovery.check_probe("lab.invalid", probe)
            restore_db.check_fresh("lab.invalid", probe, point)
            denied(lambda: recovery.request("lab.invalid", "posts", probe["cookie"],
                                            dict(communityId=None, text="Пока запись закрыта")),
                   "continuity:posts")
            print("OK до подтверждения сессия и лента доступны, POST отклонён", flush=True)
        return True

    with patch.object(restore_db, "KEY", LAB / "removed-key"), \
            patch.object(restore_db, "restore", side_effect=AssertionError("Второй pg_restore")):
        result = invoke(DB, consent=approve)
        assert stages == ["replace", "enable_writes"]
        assert result["result"] == "verified" and result["resume"] and result["site"] == "verified"
        assert 0 < result["rpo_seconds"] <= 3600 and 0 < result["rto_seconds"] <= 86400
        assert github(replace.GATE)["value"] == replace.OPEN
        print("OK проверены права, history, pg_up, сессия и лента. RPO и RTO (с)",
              result["rpo_seconds"], result["rto_seconds"], flush=True)
        with connected() as nodes:
            assert inspect(nodes[DB], LATEST, "restored").split("|")[0] == point["checkpoint"]
            assert restore_db.stamp(nodes[DB]) == point["last_attempt_at"]
            inspect(nodes[DB], """read -r previous </var/lib/imageboard-last-dump
out=$(echo "scheduled $(date +%s)" | /usr/local/sbin/imageboard-dump) && exit 1 || test "$?" = 75
test "$out" = WAIT
test "$previous" = "$(cat /var/lib/imageboard-last-dump)" """, "throttle")
            assert inspect(nodes[MON], f"ls -1 {ARCHIVES}", "archives") == point["archive"]
        login = recovery.login_probe("lab.invalid", yaml.safe_load((PROFILE / "continuity.yml").read_text()))
        assert login["user"] == probe["user"]
        recovery.request("lab.invalid", "posts", probe["cookie"], dict(communityId=None, text="После восстановления"))
        before = snapshot()
        again = invoke(DB, consent=False)
        assert again["result"] == "verified" and not again["changes"] and snapshot() == before
        reconciled = execute(profile())
        assert reconciled["result"] == "verified" and not reconciled["changes"]
        print("OK новая запись, запрет второго дампа, повтор и Reconcile без изменений", flush=True)


def exercise():
    assert Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    with patch.object(restore_db, "KEY", OWNER):
        prepare()
        negative()
        interrupt()
        finish()


if __name__ == "__main__":
    install(OWNER)
    exercise()
