"""Установка и возврат комплекта через операторский Reconcile. Запись из Actions запрещена."""
import os
from pathlib import Path

from lab import acceptance, actions_trial as trial, maintenance
from lab.trial import denied
from lab.replacement import connected, profile
from install import inspect
from manifest import ROOT, APP, MON, DB
import bundle


def check_nodes():
    with connected() as nodes:
        for name in (DB, MON):
            inspect(nodes[name], "test ! -e /opt/imageboard/current && test ! -e /usr/local/lib/imageboard-actions/bundle.py",
                    "unexpected_release_files")
        inspect(nodes[APP], """cd /opt/imageboard/current
test ! -e .git
test -x infrastructure/access/entry.sh
test "$(runuser -u ib_release -- env SSH_ORIGINAL_COMMAND=imageboard-check infrastructure/access/entry.sh staging)" = 'imageboard staging'
runuser -u ib_release -- /usr/bin/python3 -IB -c 'import sys; sys.path.insert(0,"scripts/release"); import remote; remote.check_revision()'
""", "installed_command")
    print("OK APP · команда без Git, на DB и MON отсутствует", flush=True)


def migrate():
    trial.issuer()
    before = acceptance.snapshot(profile())
    assert trial.operator("register")["result"] == "verified"
    plan = maintenance.execute(profile(), plan=True)
    if plan["changes"]:
        assert maintenance.targets(plan) == [(APP, "release-files", "install")]
        assert maintenance.execute(profile())["result"] == "verified"
    assert before == acceptance.snapshot(profile())
    check_nodes()
    print("OK доставка роли application без рестартов и смены томов", flush=True)


def exercise():
    assert ROOT.is_relative_to(Path("/tmp"))
    before = acceptance.snapshot(profile())
    check_nodes()
    original = maintenance.state(profile())
    key = original[APP]["units"]["delivery"]["digest"]
    assert key == bundle.revision(bundle.payload(ROOT))
    path = ROOT / "infrastructure/release/app.yml"
    previous = path.read_text()
    try:
        # Изменённый Compose требует допуска. Неверный документ не должен стать действующим.
        path.write_text("services: [\n")
        denied(trial.invoke, "operator_application")
        plan = maintenance.execute(profile(), plan=True)
        assert maintenance.targets(plan) == [(APP, "release-files", "install")]
        denied(lambda: maintenance.execute(profile()), "previous_verified")
        assert maintenance.state(profile()) == original
        print("OK отказ неверного Compose до смены ссылки", flush=True)
        path.write_text(previous + "\n# compatible\n")
        for value in (path.read_text(), previous):
            path.write_text(value)
            denied(trial.invoke, "operator_application")
            plan = maintenance.execute(profile(), plan=True)
            assert maintenance.targets(plan) == [(APP, "release-files", "install")]
            assert maintenance.execute(profile())["result"] == "verified"
            assert not trial.invoke()["changes"]
            check_nodes()
    finally:
        path.write_text(previous)
    assert maintenance.state(profile()) == original and before == acceptance.snapshot(profile())
    trial.assert_revoked()
    trial.pristine()
    print("OK смена и возврат Compose · три ВМ, ноль рестартов", flush=True)


if __name__ == "__main__":
    import sys
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(trial.LAB / "lab.invalid.crt")
    for step in sys.argv[1:]:
        {"migrate": migrate, "exercise": exercise, "check": check_nodes}[step]()
