"""Приёмка Reconcile только на изолированном стенде, поднятом lab.acceptance."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from lab.trial import PROFILE, access, connected, denied, keys, machines, run, ssh_key
from lab.acceptance import main as install, snapshot
from lab.boot import LAB
from install import inspect
from manifest import APP, DB, MON, ROOT
import reconcile


def execute(profile, directory=PROFILE, *, plan=False, consent=lambda report: True):
    with patch.object(run, "INPUT", directory), patch.object(run, "STATE", directory / "state"), \
            patch.object(run, "confirm_reconcile", side_effect=consent):
        return run.run(profile, "Reconcile", None, plan)


def targets(report):
    return [(c["node"], c["service"], c["action"]) for c in report["changes"]]


def state(profile):
    with connected(profile) as machines:
        nodes = {m.name: m for m in machines}
        demo = nodes[APP].inventory["all"]["vars"]["profiles"]["demo"]
        journal = json.loads((PROFILE / "state/install.json").read_text())
        return reconcile.snapshot(nodes, demo, run.manifest.build(), journal)


def unchanged(profile):
    before = snapshot(profile), keys()
    result = execute(profile, consent=lambda _: False)
    assert result["result"] == "verified" and not result["changes"], result["changes"]
    assert before == (snapshot(profile), keys())
    print("OK пустой повтор, сохранены ID, время старта, ключи, тома, история и число дампов", flush=True)


def old_stand(profile):
    """Существующий VPN вне процесса, ключи ib_infra и версии источника DVP-151."""
    with connected(profile) as machines, tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "keys").mkdir()
        (folder / "state").mkdir()
        shutil.copyfile(PROFILE / "inventory.yml", folder / "inventory.yml")
        old = deepcopy(profile)
        for m in machines:
            host = old["nodes"][m.name]
            host.update(user="ib_infra", address=access.VPN[m.name])
            private = folder / "keys" / host["key"]
            private.write_text(m.keys["ssh"])
            private.with_suffix(".sudo").write_text(m.keys["password"])
        app = next(m for m in machines if m.name == APP)
        revision = json.loads((PROFILE / "state/install.json").read_text())["id"]
        for role in ("monitoring", "application"):
            path = "/srv/ib-control/secrets/demo/" + role
            inspect(app, f"mkdir -p {path}; echo {revision} > {path}/revision", "old_revision")
        mon = next(m for m in machines if m.name == MON)
        # Синтетическая запись в хранилище. Не запускать дамп и не менять суточную отметку.
        checksum = hashlib.sha256(b"archive-fixture").hexdigest()
        file = f"/var/lib/imageboard-backup/1700000000000000000-{checksum}.dump.age"
        inspect(mon, f"test ! -e {file}; printf archive-fixture > {file}; chown ib_archive {file}", "fixture")
        try:
            result = execute(old, folder)
            assert not result["changes"] and result["result"] == "verified"
            assert result["resources"]["archives"] == 1
            assert not list((folder / "state").iterdir())
            inspect(mon, f"echo '{checksum}  {file}' | sha256sum -c -", "archive_changed")
        finally:
            inspect(mon, f"rm {file}", "fixture_cleanup")
        print("OK путь DVP-151 без access.yml и журнала Install, сохранена запись архива", flush=True)


def refusals(profile):
    with patch.dict(profile["nodes"][APP], host_key=ssh_key(f"untrusted-{os.getpid()}")):
        denied(lambda: execute(profile), "console")
    with connected(profile) as nodes:
        with reconcile.environment_lock(nodes[0]):
            with patch.object(run, "INPUT", PROFILE):
                denied(lambda: reconcile.reconcile(nodes, PROFILE / "state", run.manifest.build(),
                                                   False, lambda _: True, None), "environment_busy")
    print("OK отказ при смене ключа и занятой блокировке", flush=True)


@contextmanager
def extra_consumer(profile):
    """Второе подключение тома только для чтения. Контейнер не запускается."""
    with connected(profile) as nodes:
        app = next(m for m in nodes if m.name == APP)
        inspect(app, """docker volume inspect ib-demo-keys >/dev/null
image=$(docker inspect -f '{{.Image}}' ib-demo-app-web-1)
docker create --network none --name duplicate-keys --mount type=volume,src=ib-demo-keys,dst=/keys,readonly "$image"
""", "extra_consumer")
    try:
        yield
    finally:
        with connected(profile) as nodes:
            app = next(m for m in nodes if m.name == APP)
            inspect(app, "docker rm duplicate-keys", "fixture_cleanup")


def agent(profile):
    path = ROOT / "infrastructure/monitoring/agent.yml"
    before = state(profile)
    path.write_text(path.read_text() + "\n# approved APP configuration\n")
    plan = execute(profile, plan=True)
    assert targets(plan) == [(APP, "ib-telemetry", "recreate")]
    with extra_consumer(profile):
        denied(lambda: execute(profile), "volume_consumers")
    denied(lambda: execute(profile, consent=lambda _: False), "plan_not_approved")

    def change_after_approval(report):
        assert plan["fingerprint"] == report["fingerprint"]
        path.write_text(path.read_text() + "# newer input\n")
        return True

    denied(lambda: execute(profile, consent=change_after_approval), "stale_inputs")

    def remote_drift(_):
        app = next(m for m in machines(profile) if m.name == APP)
        inspect(app, "echo '# concurrent change' >>/etc/nginx/conf.d/ib-demo.conf", "concurrent_change")
        return True

    try:
        denied(lambda: execute(profile, consent=remote_drift), "stale_plan")
    finally:
        with connected(profile) as nodes:
            app = next(m for m in nodes if m.name == APP)
            inspect(app, "sed -i '$d' /etc/nginx/conf.d/ib-demo.conf", "fixture_cleanup")
    assert before == state(profile)
    result = execute(profile)
    assert targets(result) == targets(plan)
    after = state(profile)
    reconcile.preserved(before, after, result["changes"])
    assert before[APP]["services"]["ib-telemetry"] != after[APP]["services"]["ib-telemetry"]
    print("OK отказ и подмена плана без записи, применён только агент APP, сигнал получен Loki", flush=True)


def remote_agent_drift(profile):
    path = ROOT / "infrastructure/monitoring/agent.yml"
    good = path.read_text()
    before = state(profile)
    path.write_text(good + "\ninvalid: [\n")
    try:
        denied(lambda: execute(profile), "previous_verified")
    finally:
        path.write_text(good)
    assert before == state(profile), "Невалидный файл затронул работу стенда"
    with connected(profile) as nodes:
        app = next(m for m in nodes if m.name == APP)
        inspect(app, "echo '# VM drift' >>/srv/imageboard/staging/monitoring/agent.yml", "fixture")
    result = execute(profile)
    assert targets(result) == [(APP, "ib-telemetry", "recreate")]
    after = state(profile)
    assert before[APP]["units"] == after[APP]["units"]
    assert before[APP]["services"]["ib-telemetry"] != after[APP]["services"]["ib-telemetry"]
    reconcile.preserved(before, after, result["changes"])
    print("OK неверный YAML отклонён до замены, исправлен файл только на APP при неизменном Git", flush=True)


def rollback_agent(profile):
    path = ROOT / "infrastructure/monitoring/agent.yml"
    good = path.read_text()
    before = state(profile)
    path.write_text(good.replace("}:4318", "}:4319"))
    try:
        denied(lambda: execute(profile), "collector_signal:previous_verified")
    finally:
        path.write_text(good)
    after = state(profile)
    assert before[APP]["units"] == after[APP]["units"]
    reconcile.preserved(before, after, [dict(node=APP, service="ib-telemetry")])
    print("OK потеря доставки на неверном порту, автоматический возврат и новый сигнал в Loki", flush=True)


def collector(profile):
    path = ROOT / "infrastructure/monitoring/collector.yml"
    path.write_text(path.read_text() + "\n# approved MON configuration\n")
    before = state(profile)
    apply = access.Machine.apply_role

    def interrupt(node, phase, **kwargs):
        apply(node, phase, **kwargs)
        if kwargs["change_phase"] == "apply":
            raise KeyboardInterrupt()

    try:
        with patch.object(access.Machine, "apply_role", interrupt):
            execute(profile)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("Обрыв не достигнут")
    switched = state(profile)
    assert switched[MON]["units"]["collector"]["pending"]
    assert before[MON]["services"]["collector"] != switched[MON]["services"]["collector"]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "another-pc"
        shutil.copytree(PROFILE, folder)
        result = execute(profile, folder)
    assert targets(result) == [(MON, "collector", "verify")]
    after = state(profile)
    reconcile.preserved(before, after, result["changes"])
    reconcile.preserved(switched, after, [])
    print("OK обрыв после переключения MON, завершение с другого ПК без второго перезапуска", flush=True)


def nginx(profile):
    path = ROOT / "infrastructure/ansible/roles/application/templates/site.conf.j2"
    good = path.read_text()
    before = state(profile)
    path.write_text(good + "\nunknown_directive;\n")
    denied(lambda: execute(profile), "previous_verified")
    assert before == state(profile)
    path.write_text(good.replace("location / {", "location / { return 503;", 1))
    denied(lambda: execute(profile), "previous_verified")
    assert before == state(profile)
    path.write_text(good + "\n# approved proxy configuration\n")
    result = execute(profile)
    assert targets(result) == [(APP, "nginx", "reload")]
    reconcile.preserved(before, state(profile), [])
    print("OK отказ nginx -t, откат после HTTP 503 и reload только Nginx", flush=True)


def stop_forward(profile):
    with connected(profile) as nodes:
        database = next(m for m in nodes if m.name == DB)
        inspect(database, "docker run -d --network none --read-only --name obsolete-telemetry "
                "--label com.docker.compose.project=ib-demo-host "
                "--label com.docker.compose.service=ib-telemetry --entrypoint sleep postgres:18 infinity", "fixture")
    before = state(profile)
    result = execute(profile)
    assert targets(result) == [(DB, "ib-telemetry", "stop")]
    after = state(profile)
    reconcile.preserved(before, after, result["changes"])
    assert not after[DB]["forwarding"]
    print("OK остановлена только прежняя пересылка DB, экспортёры не перезапущены", flush=True)


def exercise():
    assert Path("/.dockerenv").exists() and ROOT.is_relative_to(Path("/tmp"))
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    profile = run.read_yaml(PROFILE / "profile.yml")
    initial = keys()
    for phase in (unchanged, old_stand, refusals, agent, remote_agent_drift, rollback_agent,
                  collector, nginx, stop_forward, unchanged):
        print("Проверка", phase.__name__, flush=True)
        phase(profile)
    assert keys() == initial


def main():
    install()
    # Изменять только копию исходников внутри сети ВМ. Рабочее дерево смонтировано read-only.
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for path in ("infrastructure", "scripts/release", ".github/workflows", ".github/actions"):
            shutil.copytree(ROOT / path, folder / path)
        subprocess.run([sys.executable, "-u", "-c", "from lab.maintenance import exercise; exercise()"],
                       cwd=folder / "infrastructure/bootstrap", check=True)


if __name__ == "__main__":
    main()
