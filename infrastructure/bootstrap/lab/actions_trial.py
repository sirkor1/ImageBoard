"""DVP-157. Реальные OpenSSH, Ansible и WireGuard, синтетический издатель GitHub OIDC."""
import base64
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import run
import actions
from install import inspect
from lab import acceptance, maintenance, signing, trial
from lab.boot import LAB, PROFILE, KEYS
from lab.replacement import connected, profile
from manifest import APP, DB, MON, ROOT
import reconcile

CONTEXT = dict(target="demo", workflow="create-release", run="157", attempt="1",
               sha="1" * 40, candidate="b" * 64)
STATE = PROFILE / "state"


def operator(trust, plan=False):
    with patch.object(run, "INPUT", PROFILE), patch.object(run, "STATE", STATE), \
            patch.object(run, "confirm_reconcile", return_value=True):
        return run.run(profile(), "Reconcile", None, plan, trust=trust)


def issuer():
    certificate = base64.b64encode((LAB / "ghcr.io.crt").read_bytes()).decode()
    with connected() as machines:
        for name in (MON, DB):
            inspect(machines[name], f"""
grep -q token.actions.githubusercontent.com /etc/hosts || echo '192.0.2.1 token.actions.githubusercontent.com' >>/etc/hosts
echo {certificate} | base64 -d >/usr/local/share/ca-certificates/issuer.crt
update-ca-certificates""", "issuer")


def prepare():
    issuer()
    pristine(context=dict(CONTEXT, workflow="infrastructure", candidate=""))
    print("OK прямой доступ для Infrastructure подготовлен самим Install", flush=True)
    before = acceptance.snapshot(profile())
    assert operator("register", True)["result"] == "planned"
    assert operator("register")["result"] == "verified"
    assert before == acceptance.snapshot(profile())
    print("OK регистрация на трёх узлах без рестартов", flush=True)


def invoke(plan="", *, context=CONTEXT, issue=None, approved=True, **options):
    scope, user = ("infra-apply", "ib_apply") if plan else ("infra-plan", "ib_plan")
    cfg = json.loads((STATE / "actions.json").read_text())
    original_permit = os.getenv("IB_PERMIT")

    def signer(env, message):
        assert env.get("IB_PERMIT") == original_permit
        return signing.token(message, scope=issue or scope, workflow=context["workflow"])

    with ExitStack() as stack:
        stack.enter_context(patch.object(actions, "proof", side_effect=signer))
        if plan and not original_permit:
            from lab import status_trial
            entries = {}
            if context["workflow"] == "infrastructure":
                status_trial.decision(entries, dict(context, operation="lock", plan=plan),
                                      "infrastructure", valid=approved)
            else:
                # Старые испытания отката проверяют исходный план без квитанции review.
                # Подтверждение добавляем только к подписываемой на стенде команде.
                permit = status_trial.permit(entries, context, plan, valid=approved)
                original = actions.Remote.message

                def message(remote, *args, **kwargs):
                    # Снимки трёх узлов запрашиваются параллельно. Окружение процесса общее.
                    return original(remote, *args, permit=permit, **kwargs)

                stack.enter_context(patch.object(actions.Remote, "message", message))
            stack.enter_context(status_trial.github(entries))
        return actions.execute(cfg, context, scope, plan, (KEYS / (user + ".wg")).read_text(),
                               (KEYS / user).read_text(), **options)


def snapshot():
    # Долгий прогон может пересечь плановое копирование в 02:00 UTC.
    with connected() as nodes:
        return {name: inspect(node, r"""
docker ps -aq --no-trunc | sort | xargs docker inspect -f '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}'
docker volume ls -q | sort | xargs -r docker volume inspect -f '{{.Name}} {{.CreatedAt}}'
for file in /var/lib/imageboard-last-dump /srv/imageboard/staging/state/events.jsonl; do
    if test -f "$file"; then sha256sum "$file"; fi
done
if test -d /var/lib/imageboard-backup; then
    find /var/lib/imageboard-backup -type f -printf '%p %T@ %s\n' | sort
fi
""", "action_snapshot") for name, node in nodes.items()}


def pristine(*, context=CONTEXT):
    before = snapshot()
    result = invoke(context=context)
    assert result["result"] == "planned" and not result["changes"]
    assert before == snapshot()
    print("OK 3/3, пустой план без изменений, выдачи прав и перезапусков", flush=True)


def wrong_job(*, context=CONTEXT):
    token = signing.token
    for change in (dict(workflow="rollback"), dict(job="publish-release")):
        def foreign(message, **kwargs):
            return token(message, **(kwargs | change))

        with patch.object(signing, "token", foreign):
            trial.denied(lambda: invoke(context=context), "observe")
    print("OK отказ чужому вызывающему и вызываемому workflow", flush=True)


def denied():
    wrong_job()
    trial.denied(lambda: invoke(context=dict(CONTEXT, target="load-test")), "release_context")
    trial.denied(lambda: invoke(issue="infra-apply"), "observe")
    trial.denied(lambda: invoke("0" * 64), "stale_plan")
    print("OK подмена цели, профиля OIDC и плана отклонена", flush=True)


def isolation():
    trial.check_peers(profile(), registered=True)
    assert_revoked()
    print("OK раздельные профили и запрет пересылки на трёх узлах", flush=True)


def assert_revoked():
    with connected() as nodes:
        for m in nodes.values():
            inspect(m, """test ! -e /run/imageboard-ansible/ib_job
test ! -e /run/imageboard-ansible/grant.json
test ! -e /etc/sudoers.d/imageboard-job
test "$(id -nG ib_job)" = ib_job
if runuser -u ib_job -- test -w /var/run/docker.sock; then exit 1; fi
for account in ib_job ib_plan ib_apply; do
    if runuser -u "$account" -- sudo -n true 2>/dev/null; then exit 1; fi
done""", "revoked")
    print("OK на всех узлах нет ключа задания и права sudo", flush=True)


def drift():
    with connected() as nodes:
        inspect(nodes[APP], "echo '# drift' >>/srv/imageboard/staging/monitoring/agent.yml", "drift")
        inspect(nodes[MON], "echo '# drift' >>/srv/imageboard/staging/monitoring/collector.yml", "drift")
        inspect(nodes[DB], """docker run -d --network none --read-only --tmpfs /var/lib/postgresql --name obsolete-telemetry \
--label com.docker.compose.project=ib-demo-host --label com.docker.compose.service=ib-telemetry \
--entrypoint sleep postgres:18 infinity""", "forward")
    print("OK внесены три отклонения только на ВМ", flush=True)


def planned():
    before = acceptance.snapshot(profile())
    report = invoke()
    expected = [(DB, "ib-telemetry", "stop"), (MON, "collector", "recreate"), (APP, "ib-telemetry", "recreate")]
    assert maintenance.targets(report) == expected
    assert maintenance.targets(maintenance.execute(profile(), plan=True)) == expected
    assert before == acceptance.snapshot(profile())
    print("OK одинаковый порядок ПК и Actions", expected, flush=True)
    return report


def stale():
    reviewed = planned()
    trial.denied(lambda: invoke(reviewed["fingerprint"], context=dict(CONTEXT, candidate="a" * 64)), "stale_plan")
    with connected() as nodes:
        inspect(nodes[MON], "echo '# changed again' >>/srv/imageboard/staging/monitoring/collector.yml", "stale")
    trial.denied(lambda: invoke(reviewed["fingerprint"]), "stale_plan")
    print("OK другой кандидат и устаревший снимок не получили доступ", flush=True)


def interrupted(*, context=CONTEXT):
    """Отозвать действующий допуск при разрыве управляющего SSH до изменения первой цели."""
    plan = invoke(context=context)
    assert maintenance.targets(plan)[0] == (DB, "ib-telemetry", "stop")

    def disconnect(remote, phase, **options):
        assert remote.name == DB and phase == "reconcile" and options["change_unit"] == "forward"
        with remote.authorized() as (folder, guard):
            def attempt(data):
                return subprocess.run(["ssh", "-T", "-F", folder / "ssh", DB, "sudo -n docker ps"],
                                      input=data + b"\n", capture_output=True, timeout=15)

            forged = dict(node=DB, plan=plan["fingerprint"], options=dict(options, forward_id="e"*64))
            for data in (b"", base64.b64encode(json.dumps(forged).encode())):
                result = attempt(data)
                assert result.returncode == 1 and b"change_rejected" in result.stderr and not result.stdout
            guard.kill()
            guard.wait(timeout=10)
            for _ in range(10):
                if attempt(b"").returncode == 255:
                    break
                time.sleep(1)
            else:
                raise AssertionError("grant_not_revoked")

    with patch.object(actions.Remote, "apply_role", disconnect):
        trial.denied(lambda: invoke(plan["fingerprint"], context=context), "grant_lost")
    assert_revoked()
    assert invoke(context=context)["fingerprint"] == plan["fingerprint"]
    print("OK отказ произвольной команде и чужому контейнеру, отзыв при обрыве, план сохранён", flush=True)


def busy():
    with connected() as nodes:
        inspect(nodes[APP], "systemd-run -u test-lock /usr/bin/flock /srv/imageboard/staging/environment.lock sleep 90",
                "busy")
    try:
        plan = invoke()
        trial.denied(lambda: invoke(plan["fingerprint"]), "lock_denied")
    finally:
        with connected() as nodes:
            inspect(nodes[APP], "systemctl stop test-lock", "unlock")
    assert_revoked()
    print("OK изменение при занятой блокировке выпуска отклонено", flush=True)


def apply():
    before = maintenance.state(profile())
    plan = invoke()
    assert plan["changes"]
    result = invoke(plan["fingerprint"])
    assert result["result"] == "verified" and result["changes"] == plan["changes"]
    reconcile.preserved(before, maintenance.state(profile()), result["changes"])
    print("OK применены и проверены", maintenance.targets(result), flush=True)
    assert_revoked()
    pristine()


def rollback():
    assert ROOT.is_relative_to(Path("/tmp"))
    path = ROOT / "infrastructure/monitoring/agent.yml"
    good = path.read_text()
    before = maintenance.state(profile())
    try:
        path.write_text(good.replace("}:4318", "}:4319"))
        plan = invoke()
        assert maintenance.targets(plan) == [(APP, "ib-telemetry", "recreate")]
        trial.denied(lambda: invoke(plan["fingerprint"]), "previous_verified")
    finally:
        path.write_text(good)
    after = maintenance.state(profile())
    assert before[APP]["units"] == after[APP]["units"]
    reconcile.preserved(before, after, [dict(node=APP, service="ib-telemetry")])
    print("OK возврат после ошибки доставки в Loki", flush=True)
    assert_revoked()
    pristine()


def release_permit():
    """Три последовательных запуска с отдельными разрешениями, повтор без повторного Apply."""
    from lab import status_trial
    import approval
    import remote
    from identity import combined
    assert ROOT.is_relative_to(Path("/tmp"))
    location = ROOT / "infrastructure/monitoring/agent.yml"
    original = location.read_text()
    entries = {}
    before = maintenance.state(profile())
    with status_trial.github(entries):
        for index in range(3):
            run_id = str(1801 + index)
            context = dict(CONTEXT, run=run_id, candidate=str(index+1)*64)
            release = "v99.1.2" if index == 0 else ""
            try:
                if index == 0:
                    location.write_text(original + "\n# approved change 180\n")
                with patch.dict(os.environ, IB_PERMIT="read"):
                    report = invoke(context=context, release=release)
                plan = report["fingerprint"]
                assert bool(report["changes"]) == (index == 0)
                url = "actions/runs/" + run_id
                jobs = url + "/jobs?filter=all&per_page=100"
                permit = status_trial.permit(entries, context, plan)
                job, = entries[status_trial.PREFIX+jobs]["jobs"]
                assert job["name"] == "release-approved-" + combined(context["candidate"], plan)
                env = dict(GITHUB_REPOSITORY="sirkor1/ImageBoard", GITHUB_RUN_ID=run_id,
                           GITHUB_REF="refs/heads/main", GITHUB_REF_PROTECTED="true",
                           GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_SHA=context["sha"],
                           GITHUB_RUN_ATTEMPT="1", IB_CANDIDATE=context["candidate"],
                           IB_APPROVED=plan, IB_ENVIRONMENT="staging")
                entries[status_trial.PREFIX+url] = dict(status_trial.run_record(context, "create-release"),
                                                       id=int(run_id))
                entries[status_trial.PREFIX+url+"/approvals"] = [
                    dict(state="approved", user=dict(id=192714948), environments=[dict(name="approval")])]

                def read(path):
                    return entries[status_trial.PREFIX+path]

                with patch.object(remote, "public", side_effect=read):
                    for scope in remote.RELEASE_SCOPES:
                        remote.check_environment(scope)
                    approval.approval(read, env)
                until = approval.authorize(read, env, int(time.time()))
                assert permit == str(until)+":"+plan
                with patch.dict(os.environ, IB_PERMIT=str(until)+":"+plan):
                    args = dict(review=report["review"], release=release)
                    if index == 0:
                        with patch.dict(job, conclusion="failure"):
                            trial.denied(lambda: invoke(plan, context=context, **args), "lock_denied")
                        assert before == maintenance.state(profile())
                    change = invoke(plan, context=context, **args)
                    assert not change["resumed"] and change["result"] == "verified"
                    if index == 0:
                        retry = dict(context, attempt="2")
                        frozen = snapshot()
                        entries[status_trial.PREFIX+url]["run_attempt"] = 2
                        trial.denied(lambda: invoke(plan, context=context, **args), "lock_denied")
                        repeat = invoke(plan, context=retry, **args)
                        assert repeat["resumed"] and repeat["settlement"] == change["settlement"]
                        assert frozen == snapshot()
                        closed = invoke(plan, context=retry, release=release, ticket=repeat["settlement"],
                                        decision="resolve")
                        assert closed["resolution"] == "restore" and closed["result"] == "verified"
                        frozen = snapshot()
                        repeated = invoke(plan, context=retry, release=release, ticket=repeat["settlement"],
                                          decision="resolve")
                        assert not repeated["changes"] and repeated["resolution"] == "restore"
                        assert frozen == snapshot()
                        print("OK отказ без допуска, повтор после Apply без рестарта и возврат", flush=True)
                assert_revoked()
                print("OK запуск", run_id, "проверен на трёх узлах", flush=True)
            finally:
                location.write_text(original)
    after = maintenance.state(profile())
    reconcile.preserved(before, after, [dict(node=APP, service="ib-telemetry")])
    assert before[APP]["units"] == after[APP]["units"]
    pristine()


def monitoring_inputs():
    """Проверяется реальный HTTP API потребителей, профиль Infrastructure ничего не публикует."""
    assert ROOT.is_relative_to(Path("/tmp"))
    location = ROOT / "infrastructure/monitoring"
    context = dict(CONTEXT, workflow="infrastructure", candidate="")
    rules = location / "rules.yml"
    board = location / "grafana/overview.json"
    old_rules, old_board = rules.read_text(), board.read_text()
    before = maintenance.state(profile())

    def apply_changes():
        plan = invoke(context=context)
        assert maintenance.targets(plan) == [(MON, "prometheus", "recreate"), (MON, "grafana", "reload")]
        trial.denied(lambda: invoke(plan["fingerprint"], context=context, approved=False), "lock_denied")
        retry = dict(context, attempt="2")
        assert invoke(context=retry)["fingerprint"] == plan["fingerprint"]
        assert invoke(plan["fingerprint"], context=retry)["result"] == "verified"
        pristine(context=context)
        current = maintenance.state(profile())
        reconcile.preserved(before, current, [dict(node=MON, service="prometheus")])
        operator = maintenance.execute(profile(), plan=True)
        assert operator["result"] == "planned" and not operator["changes"]
        assert before[MON]["services"]["prometheus"] != current[MON]["services"]["prometheus"]
        assert_revoked()

    for file, reason in ((location / "host.yml", "compose_review"),
                         (location / "grafana/alerts.yml.j2", "operator_monitoring"),
                         (ROOT / "infrastructure/database/compose.yml", "DB-01:operator_database"),
                         (ROOT / "infrastructure/ansible/roles/network/tasks/main.yml", "operator_network"),
                         (ROOT / "infrastructure/ansible/roles/backup/templates/source.sh.j2", "DB-01:operator_backup"),
                         (ROOT / "infrastructure/ansible/roles/backup/files/imageboard-backup.timer", "operator_backup")):
        old = file.read_text()
        try:
            file.write_text(old + "\n# administrative change\n")
            trial.denied(lambda: invoke(context=context), reason)
        finally:
            file.write_text(old)
    print("OK host, шаблон оповещения, сеть, БД, источник копии и таймер требуют отдельного плана", flush=True)
    try:
        rules.write_text(old_rules.replace("alert: ApiDown", "alert: ApiDownTrial"))
        panel = json.loads(old_board)
        panel["panels"][0]["targets"][0]["expr"] += " + 0"
        board.write_text(json.dumps(panel))
        apply_changes()
        print("OK новые правила и панель загружены, Grafana не перезапускалась", flush=True)
    finally:
        rules.write_text(old_rules)
        board.write_text(old_board)
    apply_changes()
    print("OK исходные правила и панель возвращены, повтор не меняет службы", flush=True)


@contextmanager
def failed_attempt(previous, version):
    """Имитируем зафиксированный отказ между deploy.prepare и публикацией только в стенде QEMU."""
    assert ROOT.is_relative_to(Path("/tmp"))
    run = "https://github.com/sirkor1/ImageBoard/actions/runs/" + CONTEXT["run"]
    pending = dict(run=run, version=version, plan=CONTEXT["candidate"], inputs={})
    event = dict(environment="staging", operation="release", result="failed", run=run,
                 source=previous, target=version)
    record = "requests/" + hashlib.sha256(run.encode()).hexdigest() + ".json"
    with connected() as nodes:
        inspect(nodes[APP], f"""
set -eu
cd /srv/imageboard/staging/state
test ! -e pending-release.json && test ! -e {record} && test ! -e events.test || exit 1
# После Install ещё не было deploy.prepare, который создаёт каталог запросов.
runuser -u ib_release -- mkdir -p requests
cp -p events.jsonl events.test
echo '{json.dumps(pending)}' > pending-release.json
cp pending-release.json {record}
echo '{json.dumps(event)}' >> events.jsonl
""", "failed_fixture")
    try:
        yield
    finally:
        with connected() as nodes:
            inspect(nodes[APP], f"""
set -eu
cd /srv/imageboard/staging/state
cmp pending-release.json {record}
mv events.test events.jsonl
rm pending-release.json {record}
""", "restore_fixture")


def release_failure():
    """Выпуск не дошёл до подтверждения приложения, настройки возвращаются по квитанции."""
    assert ROOT.is_relative_to(Path("/tmp"))
    config = ROOT / "infrastructure/monitoring/agent.yml"
    original = config.read_text()
    before = maintenance.state(profile())
    target = "v99.1.1"
    try:
        config.write_text(original + "\n# approved change\n")
        plan = invoke(release=target)
        assert maintenance.targets(plan) == [(APP, "ib-telemetry", "recreate")]
        # После реального HTTPS /login один раз имитируем отказ проверки API на APP.
        original_call = actions.Remote.call
        probes = []

        def fail_first_probe(remote, operation, **args):
            if operation == "nginx":
                probes.append(remote.name)
                if len(probes) == 1:
                    raise actions.Blocked("APP-01:api_not_ready")
            return original_call(remote, operation, **args)

        with patch.object(actions.Remote, "call", fail_first_probe):
            trial.denied(lambda: invoke(plan["fingerprint"], release=target), "api_not_ready:previous_verified")
        restored = maintenance.state(profile())
        assert probes == [APP, APP] and before[APP]["units"] == restored[APP]["units"]
        reconcile.preserved(before, restored, plan["changes"])
        print("OK отказ проверки API после /login, возврат параметров и проверка прежней пары", flush=True)
        plan = invoke(release=target)
        change = invoke(plan["fingerprint"], release=target)
        ticket = change["settlement"]
        assert ticket["previous"] == before[APP]["version"] and ticket["target"] == target
        print("OK исходная конфигурация сохранена до проверки приложения", flush=True)
        args = dict(release=target, ticket=ticket)
        trial.denied(lambda: invoke(plan["fingerprint"], decision="commit", **args), "settlement_version")
        trial.denied(lambda: invoke(plan["fingerprint"], decision="restore",
                                    context=dict(CONTEXT, run="991"), **args), "settlement_context")
        with failed_attempt(ticket["previous"], target):
            result = invoke(plan["fingerprint"], decision="restore", **args)
            assert result["result"] == "verified"
    finally:
        config.write_text(original)
    after = maintenance.state(profile())
    assert before[APP]["units"] == after[APP]["units"]
    reconcile.preserved(before, after, change["changes"])
    assert_revoked()
    pristine()
    print("OK отказ подтверждения новой версии, отказ чужому запуску, возврат настроек и пустой план", flush=True)


def retire():
    with connected() as nodes:
        inspect(nodes[APP], """install -d -o ib_control -g ib_control -m 0700 /home/ib_control/.ssh
runuser -u ib_control -- touch /home/ib_control/.ssh/ib_infra""", "old_key")
    assert operator("retire")["result"] == "verified"
    with connected() as nodes:
        inspect(nodes[APP], """test ! -f /home/ib_control/.ssh/ib_infra
sshd -T | grep -q '^denyusers ib_control$'""", "controller_disabled")
    print("OK прежний контроллер отключён, ключ отозван", flush=True)


def reboot():
    trial.reboot(profile())
    time.sleep(30)
    assert_revoked()
    pristine()


def exercise():
    assert ROOT.is_relative_to(Path("/tmp"))
    from lab import delivery_trial, status_trial
    for phase in (prepare, pristine, denied, drift, stale, busy, interrupted, apply, rollback, release_failure,
                  release_permit, monitoring_inputs, delivery_trial.exercise,
                  status_trial.exercise, retire, reboot, isolation):
        print("Проверка", phase.__name__, flush=True)
        phase()


def copied():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for path in ("infrastructure", "scripts/release", ".github/workflows", ".github/actions"):
            shutil.copytree(ROOT / path, folder / path)
        subprocess.run([sys.executable, "-u", "-m", "lab.actions_trial", "exercise"],
                       cwd=folder / "infrastructure/bootstrap", check=True)


if __name__ == "__main__":
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    if len(sys.argv) == 1:
        from lab import build_trial
        acceptance.main()
        build_trial.exercise()
        copied()
        from lab import release_trial
        release_trial.exercise()
    else:
        for name in sys.argv[1:]:
            {phase.__name__: phase for phase in (prepare, pristine, denied, drift, stale, busy, interrupted, apply, retire,
                                                  reboot, isolation, exercise, copied)}[name]()
