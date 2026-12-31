"""Гипервизор, синтетические входы и независимое наблюдение трёх ВМ."""
import base64
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time

import yaml
import run
import health
import recovery
import replace
import restore_db
from install import inspect
from lab import acceptance, replacement, restore, trial
from lab.boot import LAB, PROFILE, KEYS, DISKS, ROLES, boot
from lab.matrix import compare
from lab.build_source import Source
from lab.replacement import connected
from manifest import APP, DB, MON

EXCHANGE = Path("/exchange")
FIXTURES = EXCHANGE / "fixtures"
LAST = LAB / "last.json"
ORIGINAL = LAB / "session.json"


def original_probe():
    probe = replace.read_state(ORIGINAL)
    assert replace.read_state(PROFILE / "state/recovery.json")["probe"] == probe, "Подмена сессии или курсора"
    recovery.check_probe("lab.invalid", probe)
    return probe


def serve():
    profile = boot(app_cpus=4)
    trial.credentials(profile)
    acceptance.setup(restore.OWNER)
    if "LAB_CANDIDATE" in os.environ:
        source = Source.candidate(Path(os.environ["LAB_CANDIDATE"]))
        data, _ = source.api().bundle(source.selection)
        (LAB / "candidate.json").write_text(json.dumps(data))
        assert acceptance.registry() == data["images"]
    else:
        source = Source(acceptance.registry(), acceptance.SHA)
        data, _ = source.api().bundle(source.selection)
    profile["release"] = source.selection
    (PROFILE / "profile.yml").write_text(yaml.safe_dump(profile))
    (LAB / "published.json").write_text(json.dumps(data))
    label = "ZIP GitHub" if "LAB_CANDIDATE" in os.environ else "локальная сборка"
    print("OK Build Candidate", label, source.selection, data["sha"], data["build"]["digest"], flush=True)
    external = FIXTURES / "external"
    (external / "demo/keys").mkdir(parents=True)
    for name in ("lab.invalid.crt", "lab.invalid.key", "ghcr.io.crt", "issuer",
                 "demo/keys/release", "demo/keys/release.wg"):
        shutil.copyfile(LAB / name, external / name)
    source.save(FIXTURES / "github.json")
    (FIXTURES / "gate").write_text(replace.OPEN)
    shutil.copyfile(restore.OWNER, EXCHANGE / "owner.age")
    first = EXCHANGE / "a"
    (first / "keys").mkdir(parents=True)
    (first / "state").mkdir()
    for item in PROFILE.glob("*.yml"):
        shutil.copyfile(item, first / item.name)
    for host in profile["nodes"].values():
        key = host["key"]
        shutil.copyfile(KEYS / key, first / "keys" / key)
    print("OK подготовлены синтетические входы", flush=True)
    (EXCHANGE / "ready").touch()
    threading.Event().wait()


def snapshot():
    observed = {}
    with connected() as nodes:
        for name, node in nodes.items():
            raw = inspect(node, r"""
docker ps -aq --no-trunc | xargs -r docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}} {{.Id}} {{.State.StartedAt}} {{.RestartCount}}'
echo volumes
docker volume ls -q | sort | xargs -r docker volume inspect -f '{{.Name}} {{.CreatedAt}}'
""", "evidence")
            rows, volumes = raw.split("volumes")
            services = {}
            for row in rows.strip().splitlines():
                service, identity, started, count = row.split()
                assert service not in services
                services[service] = [identity, started, int(count)]
            assert services
            observed[name] = dict(services=services, volumes=volumes.strip().splitlines())
        inspect(nodes[MON], """systemctl is-active --quiet imageboard-backup.timer
systemctl is-enabled --quiet imageboard-backup.timer""", "timer")
        point = LAB / "point.json"
        if point.exists():
            expected = json.loads(point.read_text())
            assert restore_db.stamp(nodes[DB]) == expected["last_attempt_at"]
            name = inspect(nodes[MON], f"ls -1 {restore.ARCHIVES}", "archive")
            assert name == expected["archive"]
            digest = inspect(nodes[MON], f"cd {restore.ARCHIVES} && sha256sum -- *.dump.age", "archive_hash")
            assert digest == f"{name[20:84]}  {name}", "Повреждён архив MON"
        else:
            inspect(nodes[DB], "test ! -e /var/lib/imageboard-last-dump", "no_dump")
            inspect(nodes[MON], f'test -z "$(ls -A {restore.ARCHIVES})"', "no_archive")
    assert set(observed) == set(ROLES)
    return observed


def measure(case):
    assert (FIXTURES / "gate").read_text() == replace.OPEN
    current = snapshot()
    changed = []
    new = {}
    if case in ("installed", "reboot"):
        new = {n: len(item["services"]) for n, item in current.items()}
    else:
        target = case if case in ROLES else None
        changed = compare(json.loads(LAST.read_text()), current, target)
        if target:
            new[target] = len(current[target]["services"])
        expected = {"drift": [APP + "/ib-telemetry"], DB: [APP + "/api"],
                    "rotation": [APP + "/api"], "release": [APP + "/api", APP + "/web"]}.get(case, [])
        print("Наблюдение", case, "изменены", changed, "созданы", new, flush=True)
        assert changed == expected, case
    LAST.write_text(json.dumps(current))
    print("OK", case, "запуски на существующих узлах", len(changed), "новые", new, flush=True)


def handover():
    trial.reboot(replacement.profile())
    for i in range(60):
        try:
            health.https("lab.invalid")
            break
        except run.Blocked:
            if i == 59:
                raise
            time.sleep(5)
    with connected() as nodes:
        demo = nodes[APP].inventory["all"]["vars"]["profiles"]["demo"]
        health.api_probe(nodes[APP], demo["api_port"], "ready")
        inspect(nodes[APP], "systemctl is-active --quiet certbot.timer", "certificate_timer")
    measure("reboot")
    replacement.seed()
    with connected() as nodes:
        inspect(nodes[APP], "echo '# VM drift' >>/srv/imageboard/staging/monitoring/agent.yml", "fixture")
    shutil.copyfile(PROFILE / "continuity.yml", EXCHANGE / "b/continuity.yml")


def publish(ssh, nodes, entries, version, run_id, commit, refs):
    from lab import release_trial as trial
    destination = FIXTURES / "github.json"
    previous = Source.load(destination)
    build = Source(refs, commit, run=run_id + 100)
    build.refs, build.releases = previous.refs.copy(), previous.releases.copy()
    data, notes = build.api().bundle(build.selection)
    assert data["version"] == version
    data["run"] = f"https://github.com/sirkor1/ImageBoard/actions/runs/{run_id}"
    draft, files = trial.release(ssh, nodes, entries, version, data["previousRelease"], run_id,
                                 commit, commit, refs, selected=(dict(manifest=data, notes=notes), build.run))
    previous.publish(commit, draft, files)
    previous.save(destination)
    assert Source.load(destination).api().bundle(version)[0] == data
    trial.external(nodes, timeout=160)
    print("OK опубликованы два проверенных вложения", version, flush=True)
    return data


def releases(*, after_loss=False):
    from lab import actions_trial, release_trial as trial, status_trial
    actions_trial.issuer()
    entries = {}
    probe = original_probe()
    with status_trial.github(entries), connected() as nodes:
        app = nodes[APP]
        commits = trial.source(app, third=after_loss)
        with trial.mirrors(app, commits) as refs, trial.staging(app) as ssh:
            if after_loss:
                last = commits[-1]
                current = publish(ssh, nodes, entries, "v0.0.4", 1704, last, refs[last])
            else:
                first, second = commits
                current = publish(ssh, nodes, entries, "v0.0.2", 1702, first, refs[first])
                publish(ssh, nodes, entries, "v0.0.3", 1703, second, refs[second])
                trial.invoke(ssh, entries, "rollback", 1710, second, workflow="rollback", version=current["version"])
                history = trial.check_history(app, current)
                assert trial.external(nodes, timeout=160)["sum"] == history["sum"]
                assert all(f"published/{version}.json" in history["history"] for version in ("v0.0.2", "v0.0.3"))
            recovery.check_probe("lab.invalid", probe)
            (LAB / "published.json").write_text(json.dumps(current))
    measure("release")
    print("OK сохранены данные, прежняя сессия и курсор", current["version"], flush=True)


def rotate_input(directory):
    import secrets
    journal = replace.read_state(PROFILE / "state/install.json")
    old = journal["material"]["files"]["application"]["api.env"]
    (LAB / "previous-api").write_text(old)
    (directory / "rotation.yml").write_text(yaml.safe_dump(dict(
        id=secrets.token_hex(16), target="postgres-api", compromised=False)))


def rotated():
    from lab import rotation_trial
    previous = LAB / "previous-api"
    rotation_trial.login_states(1)
    rotation_trial.refused_login(previous.read_text().splitlines())
    previous.unlink()
    original_probe()
    measure("rotation")
    print("OK прежний пароль PostgreSQL отклонён, сохранена сессия", flush=True)


def adopt():
    """Второй профиль без локального журнала установки и с уже поднятым VPN."""
    from lab import maintenance
    import first_access as access
    old, policy = replace.resolve(replacement.profile(), PROFILE, PROFILE / "state", None)
    old.pop("replacement", None)
    old["release"] = json.loads((LAB / "published.json").read_text())["version"]
    folder = LAB / "existing"
    (folder / "keys").mkdir(parents=True)
    (folder / "state").mkdir()
    journal = replace.read_state(PROFILE / "state/install.json")
    inventory = replace.read_state(PROFILE / "state/actions.json")["inventory"]
    assert inventory["all"]["vars"]["profiles"]["demo"]["db_volume"] == journal["db_volume"]
    (folder / "inventory.yml").write_text(yaml.safe_dump(inventory))
    pins = dict(peers=policy["peers"], nodes={})
    with connected() as nodes:
        for name, machine in nodes.items():
            host = old["nodes"][name]
            pins["nodes"][name] = dict(address=host["address"], server=access.public(machine.keys["server"]),
                                       operator=access.public(machine.keys["client"]))
            host.update(user="ib_infra", address=access.VPN[name])
            key = folder / "keys" / host["key"]
            key.write_text(machine.keys["ssh"])
            key.with_suffix(".sudo").write_text(machine.keys["password"])
        pins["nodes"][APP]["extra"] = {"10.20.0.3/32": run.read_yaml(PROFILE / "install.yml")["release_peer"]}
        # У прежнего контроллера DVP-151 идентификаторы хранились отдельно от профиля ПК.
        import shlex
        for role in ("application", "monitoring"):
            target = "/srv/ib-control/secrets/demo/" + role
            inspect(nodes[APP], f"mkdir -p {target} && echo {shlex.quote(journal['id'])} > {target}/revision",
                    "legacy_revision")
        for name, value in (("adoption", pins), ("profile", old)):
            (folder / (name + ".yml")).write_text(yaml.safe_dump(value))
        assert maintenance.execute(old, folder, plan=True)["result"] == "planned"
        assert maintenance.execute(old, folder)["result"] == "verified"
        result = maintenance.execute(old, folder, consent=lambda _: False)
        assert not result["changes"] and result["result"] == "verified"
        assert {file.name for file in (folder / "state").iterdir()} == {"adoption.json", "actions.json"}
    original_probe()
    measure("repeat")
    print("OK Reconcile без журнала Install, повтор без изменений", flush=True)


def lose(target, directory):
    if target == DB:
        restore.lose_database(json.loads((LAB / "checkpoint.json").read_text()))
    else:
        if target == MON:
            state = replace.read_state(PROFILE / "state/install.json")
            (LAB / "old_receiver").write_text(state["material"]["files"]["monitoring"]["pull"])
            name = json.loads((LAB / "point.json").read_text())["archive"]
            with connected() as nodes:
                encrypted = inspect(nodes[MON], f"base64 {restore.ARCHIVES}/{name}", "copy")
            folder = directory / "archives"
            folder.mkdir()
            (folder / name).write_bytes(base64.b64decode(encrypted))
            assert recovery.archives(folder) == [name]
        replacement.isolate(target)
    key = replacement.profile()["replacement"]["key"]
    shutil.copyfile(KEYS / key, directory / "keys" / key)
    for item in ("profile.yml", "replace.yml"):
        shutil.copyfile(PROFILE / item, directory / item)


def verify(case):
    if case == MON:
        replacement.old_receiver_denied((LAB / "old_receiver").read_text())
    if case in ROLES:
        assert (DISKS / (case + ".raw")).is_file()
        probe = original_probe()
        if case == DB:
            point = json.loads((LAB / "point.json").read_text())
            with connected() as nodes:
                assert inspect(nodes[DB], restore.LATEST, "restored").split("|")[0] == point["checkpoint"]
                inspect(nodes[DB], """read -r prior </var/lib/imageboard-last-dump
out=$(echo "scheduled $(date +%s)" | /usr/local/sbin/imageboard-dump) && exit 1 || test "$?" = 75
test "$out" = WAIT
test "$prior" = "$(cat /var/lib/imageboard-last-dump)" """,
                        "throttle")
            login = recovery.login_probe("lab.invalid", run.read_yaml(PROFILE / "continuity.yml"))
            assert login["user"] == probe["user"]
            recovery.request("lab.invalid", "posts", probe["cookie"], dict(communityId=None, text="После возврата"))
    measure(case)


def direct_after_loss():
    """На сменных узлах прерываем реальный Apply сразу после остановки старой пересылки."""
    from unittest.mock import patch
    from lab import actions_trial as jobs, maintenance
    import reconcile

    context = dict(jobs.CONTEXT, workflow="infrastructure", candidate="", run="1621")
    jobs.pristine(context=context)
    jobs.wrong_job(context=context)
    jobs.drift()
    before = snapshot()
    plan = jobs.invoke(context=context)
    targets = [(DB, "ib-telemetry", "stop"), (MON, "collector", "recreate"), (APP, "ib-telemetry", "recreate")]
    assert maintenance.targets(plan) == targets
    jobs.interrupted(context=context)
    change = reconcile.apply_change

    def stop_after_db(nodes, item, facts, desired, phase):
        assert (item["node"], item["unit"], phase) == (DB, "forward", "apply")
        change(nodes, item, facts, desired, phase)
        raise run.Blocked("lab_after_db")

    with patch.object(reconcile, "apply_change", stop_after_db):
        trial.denied(lambda: jobs.invoke(plan["fingerprint"], context=context), "lab_after_db")
    jobs.assert_revoked()
    assert not compare(before, snapshot())
    with connected() as nodes:
        inspect(nodes[DB], "test $(docker inspect -f '{{.State.Status}}' obsolete-telemetry) = exited", "stopped")
    print("OK после остановки пересылки на DB доступ отозван, перезапусков нет", flush=True)

    trial.denied(lambda: jobs.invoke(plan["fingerprint"], context=context), "stale_plan")
    retry = dict(context, run="1622")
    remaining = jobs.invoke(context=retry)
    assert maintenance.targets(remaining) == targets[1:]
    result = jobs.invoke(remaining["fingerprint"], context=retry)
    assert result["result"] == "verified" and maintenance.targets(result) == targets[1:]
    assert compare(before, snapshot()) == [APP + "/ib-telemetry", MON + "/collector"]
    jobs.assert_revoked()
    jobs.pristine(context=retry)
    original_probe()
    print("OK на сменных узлах применён остаток плана, проверены сигнал, архив и сессия", flush=True)


def exercise(pc, case):
    assert pc in ("a", "b") and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    directory = EXCHANGE / pc
    shutil.copytree(directory, PROFILE, dirs_exist_ok=True, copy_function=shutil.copyfile)
    if case == "handover":
        handover()
    elif case == "enable":
        with ORIGINAL.open("x") as handle:
            json.dump(replace.read_state(PROFILE / "state/recovery.json")["probe"], handle)
        original_probe()
        path = directory / "install.yml"
        path.write_text(yaml.safe_dump(dict(run.read_yaml(path), enable_releases=True)))
    elif case == "publish":
        releases()
        rotate_input(directory)
    elif case == "rotated":
        rotated()
    elif case == "after-loss":
        releases(after_loss=True)
    elif case == "adopt":
        adopt()
    elif case == "direct":
        direct_after_loss()
    elif case == "checkpoint":
        probe = original_probe()
        recovery.request("lab.invalid", "posts", probe["cookie"], dict(communityId=None, text="Перед копией"))
        (LAB / "checkpoint.json").write_text(json.dumps(restore.checkpoint()))
    elif case == "paused":
        assert (FIXTURES / "gate").read_text().startswith("replace-")
        with connected() as nodes:
            demo = nodes[APP].inventory["all"]["vars"]["profiles"]["demo"]
            assert restore_db.api_status(nodes[APP], demo)[1] == "exited"
        print("OK после COMMIT запись и выпуски закрыты")
    elif case.startswith("lose-"):
        lose(case[5:], directory)
    else:
        verify(case)


if __name__ == "__main__":
    assert __debug__ and Path("/.dockerenv").exists()
    if sys.argv[1:] == ["serve"]:
        serve()
    else:
        exercise(*sys.argv[1:])
