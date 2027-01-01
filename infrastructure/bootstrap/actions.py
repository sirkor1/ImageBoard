"""Два изолированных задания GitHub. Вычисление плана и применение общие с Reconcile."""
from contextlib import contextmanager, ExitStack
import ipaddress
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import secrets
import select
import subprocess
import sys
import tempfile
import time

import run
import first_access as access
import health
import manifest
import limited
import node_access
import reconcile
from control import fingerprint
from inputs import check_inventory, require
from manifest import ALL, APP, DB, MON, ROOT
from operations import Blocked, save

sys.path.insert(0, str(ROOT / "infrastructure/access"))
from runner import proof
from identity import combined, configuration_digest
from preview import first_update


def baseline_files(files):
    local = {"infrastructure/ansible/" + name for name in (*manifest.HELPERS, "roles/base/tasks/actions.yml")}
    local.update({"scripts/release/bundle.py", "scripts/release/identity.py"})
    return {path: row for path, row in files.items()
            if path in local or not reconcile.managed(path, row)
            and path not in reconcile.MON_PATHS}


def baseline(files):
    return fingerprint(baseline_files(files))


def baseline_paths(files, node):
    return {p: fingerprint(row) for p, row in baseline_files(files).items()
            if not row["nodes"] or node in row["nodes"]}


def separate_route(node, previous, files):
    if not previous:
        return ""
    expected = baseline_paths(files, node)
    for path in sorted(previous.keys() | expected.keys()):
        if previous.get(path) != expected.get(path) and re.fullmatch(r"[a-zA-Z0-9._/-]+", path):
            return node + ":operator_" + reconcile.operator_route(path) + ":" + path
    return ""


def inventory_id(inventory, name):
    # Имя восстановленного тома меняется только на DB. Остальные узлы не читают этот том.
    local = deepcopy(inventory)
    if name != DB:
        del local["all"]["vars"]["profiles"]["demo"]["db_volume"]
    return fingerprint(local)


def registration(machine, version):
    files = manifest.build()
    profile = machine.inventory["all"]["vars"]["profiles"]["demo"]
    return dict(actions_users=machine.peers, actions_helpers=manifest.HELPERS, actions_node=dict(
        node=machine.name, address=machine.config["ansible_host"], profile=profile,
        mon_ip=check_inventory(machine.inventory)[MON]["ansible_host"],
        device=machine.inventory["all"]["vars"]["vpn_interface"], version=version,
        baseline=baseline(files), paths=baseline_paths(files, machine.name),
        inventory=inventory_id(machine.inventory, machine.name)))


def public_inputs(nodes):
    return {"inventory": nodes[APP].inventory, "nodes": {
        name: dict(address=m.host["address"], host_key=m.host["host_key"], server=access.public(m.keys["server"]))
        for name, m in nodes.items()}}


def deferred_monitoring(installed, files):
    pending = reconcile.review_files(installed, files)
    # Правила и панели меняет отдельный подтверждённый план Actions. Регистрация их не применяет.
    require(set(pending) <= reconcile.MON_PATHS.keys(), "baseline")
    return pending


def register(machines, state, lock, files, installed, plan_only, approve, *, retire=False):
    nodes = {machine.name: machine for machine in machines}
    require(set(nodes) == set(ALL) and installed, "baseline")
    pending = deferred_monitoring(installed, files)
    journal = json.loads((state / "install.json").read_text())
    require(journal["released"] and journal["prepared"], "incomplete_install")
    inputs = public_inputs(nodes)
    demo = inputs["inventory"]["all"]["vars"]["profiles"]["demo"]
    facts = reconcile.snapshot(nodes, demo, files, journal)
    profile = reconcile.profile_revision(state, nodes)
    settings = {}
    if not retire and (state.parent / "install.yml").is_file():
        from inputs import read_yaml
        from promotion import settings_valid, staging
        settings = read_yaml(state.parent / "install.yml")
        settings_valid(settings, read_yaml(state.parent / "access.yml")["peers"])
    if retire:
        require(json.loads((state / "actions.json").read_text()) == inputs, "register_first")
    stage = "retire_controller" if retire else "register_actions"
    report = dict(mode="Reconcile", target="demo", stage=stage, changes=[APP] if retire else ALL,
                  separate_review=pending, staging=settings.get("enable_releases", "unchanged"),
                  fingerprint=fingerprint([stage, files, facts, profile, inputs]))
    if plan_only:
        return dict(report, result="planned")
    require(approve(report), "registration_denied")
    with reconcile.environment_lock(nodes[APP]) as guard:
        require(manifest.build() == files and profile == reconcile.profile_revision(state, nodes)
                and reconcile.snapshot(nodes, demo, files, journal) == facts, "stale_plan")
        for node in ([nodes[APP]] if retire else nodes.values()):
            require(guard.poll() is None, "APP-01:lock_lost")
            node.apply_role(stage, install_id=journal["id"])
        if settings:
            staging(nodes[APP], settings)
        after = reconcile.snapshot(nodes, demo, files, journal)
        if "enable_releases" in settings:
            for name in ("staging", "registry", "reviewer"):
                facts[APP]["generations"][name] = after[APP]["generations"][name]
        reconcile.preserved(facts, after, [])
        save(state / "actions.json", lock, inputs)
    return dict(report, result="verified")


def validate_context(data):
    require(set(data) == {"workflow", "run", "attempt", "sha", "target", "candidate"}, "release_context")
    try:
        node_access.validate_context(data)
    except (ValueError, TypeError):
        raise Blocked("release_context") from None


def check_receipt(name, result):
    require(result.keys() == {"node", "facts", "version", "inventory", "baseline"} and result["node"] == name
            and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", result["version"]), name + ":receipt")
    facts = result["facts"]
    if "blocked" in facts:
        reason = facts["blocked"]
        raise Blocked(name + ":" + (reason if re.fullmatch("[a-z_]{1,32}", reason) else "inventory"))
    return facts


class Remote:
    def __init__(self, name, host, inventory, config, user, key, context, plan, stack):
        self.name, self.config, self.inventory = name, config, inventory
        self.vpn = dict(address=host.get("vpn", access.VPN[name]), host_key=host["host_key"], user=user)
        self.key = (key.strip() + "\n").encode()
        self.request = dict(context, node=name, plan=plan)
        self.hold_plan = ""
        self.stack, self.job, self.units = stack, None, {}

    def message(self, operation, **args):
        command = dict(self.request, operation=operation, **args)
        if os.getenv("IB_PERMIT"):
            command["permit"] = os.environ["IB_PERMIT"]
        try:
            token = proof(os.environ, command)
        except (KeyError, OSError, TypeError, ValueError):
            raise Blocked(self.name + ":oidc_request") from None
        return (json.dumps(dict(command, oidc=token)) + "\n").encode()

    def call(self, operation, **args):
        with access.ssh_config(self.vpn, self.key) as tmp:
            return access.cmd("ssh", "-T", "-F", tmp / "ssh", self.name, "imageboard",
                              data=self.message(operation, **args), timeout=165,
                              reason=self.name + ":" + operation)

    def observe(self, files):
        response = json.loads(self.call("observe"))
        facts = check_receipt(self.name, response)
        require(response["inventory"] == inventory_id(self.inventory, self.name), self.name + ":inventory_changed")
        previous = facts.pop("baseline_paths", {})
        self.current_baseline = response["baseline"] == baseline(files)
        self.separate = "" if self.current_baseline else separate_route(self.name, previous, files)
        self.version = response["version"]
        return facts

    @contextmanager
    def hold(self, operation, **args):
        with access.ssh_config(self.vpn, self.key) as tmp, subprocess.Popen(
                ["ssh", "-T", "-F", tmp / "ssh", self.name, "imageboard"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                proc.stdin.write(self.message(operation, **args))
                proc.stdin.flush()
                require(select.select([proc.stdout], [], [], 40)[0] and proc.stdout.readline() == b"ready\n",
                        self.name + ":" + operation + "_denied")
                yield proc
                require(proc.poll() is None, self.name + ":" + operation + "_lost")
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    raise Blocked(self.name + ":revoke_timeout") from None
            require(proc.returncode == 0, self.name + ":revoke_failed")

    def apply_role(self, phase, **options):
        require(phase == "reconcile" and options["change_unit"] in self.units and
                options["change_phase"] in ("apply", "rollback", "finish"), self.name + ":outside_plan")
        if self.job is None:
            self.job = self.stack.enter_context(self.authorized())
        folder, guard = self.job
        require(guard.poll() is None, self.name + ":permission_expired")
        options = self.bind(options)
        require(limited.fingerprint(options) == self.units[options["change_unit"]], self.name + ":outside_plan")
        message = dict(node=self.name, plan=self.request["plan"], options=options)
        import base64
        reply = access.cmd("ssh", "-T", "-F", folder / "ssh", self.name, "imageboard",
                           data=base64.b64encode(json.dumps(message).encode()) + b"\n",
                           timeout=210, reason=self.name + ":change_rejected")
        require(reply == b"verified", self.name + ":change_unverified")

    def bind(self, options):
        bound = dict(options, hold_plan=self.hold_plan)
        if getattr(self, "resolution", ""):
            bound["resolution"] = self.resolution
        return bound

    @contextmanager
    def authorized(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "session"
            access.cmd("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", path)
            public = path.with_suffix(".pub").read_text().strip()
            connection = access.ssh_config(dict(self.vpn, user="ib_job"), path.read_bytes())
            with self.hold("grant", units=self.units, key=public) as grant, connection as folder:
                yield folder, grant

    @staticmethod
    def verify_services(nodes, demo, facts, signal):
        health.https(demo["domain"])
        require(nodes[APP].call("nginx") == b"ok", "nginx")
        if signal:
            marker = secrets.token_hex(16)
            require(nodes[APP].call("agent", marker=marker) == b"ok", "agent_signal")
            require(nodes[MON].call("loki", marker=marker) == b"ok", "collector_signal")
        for attempt in range(12):
            try:
                require(nodes[MON].call("targets") == b"ok", "prometheus_targets")
                break
            except Blocked:
                if attempt == 11:
                    raise
                time.sleep(5)


def check_delivery(state, expected):
    require(state["live"] and not state["pending"] and state["digest"] == expected,
            "APP-01:operator_application")


def check_release(app, release, contract):
    reason = app.get("capacity")
    if first_update(app.get("version"), app.get("release_run"), release):
        # У первого выпуска нет ревизии Compose. APP проверит оба комплекта до замены.
        require(app.get("contract") == "" and reason == "runtime", "APP-01:operator_application")
        return
    require(not release or app.get("contract") == contract, "APP-01:operator_application")
    require(reason in ("ok", "memory", "cpu", "disk", "connections", "runtime", "unavailable"),
            "capacity_unknown")
    require(reason == "ok", "capacity_" + reason)


def review_plan(plan, facts, inputs, versions):
    # В квитанции нет адресов, исходного инвентаря, конфигураций и ключей.
    other = deepcopy(facts)
    for item in plan["changes"]:
        host = other[item["node"]]
        host["units"].pop(item["unit"], None)
        host["services"].pop(item["service"], None)
        if item["unit"] == "forward":
            host.pop("forwarding")
    return dict(origin=plan["fingerprint"], changes=plan["changes"], anchor=fingerprint([other, inputs, versions]),
                previous=facts[APP].get("version"), inputs=fingerprint([inputs, versions]))


def completed_apply(review, facts, inputs, versions, plan, approved):
    require(fingerprint(review) == approved, "stale_plan")
    if review["origin"] == plan["fingerprint"]:
        require(review == review_plan(plan, facts, inputs, versions), "stale_plan")
        return False
    # При потере ответа после Apply не повторять побочные эффекты. Допускаются только
    # точная цель, сохранённый исходный план и неизменившиеся соседние ресурсы.
    original = dict(fingerprint=review["origin"], changes=review["changes"])
    require(review["changes"] and review == review_plan(original, facts, inputs, versions), "stale_plan")
    held = []
    for item in review["changes"]:
        node, unit = item["node"], item["unit"]
        if unit == "forward":
            require(not facts[node]["forwarding"], "stale_forwarding")
            continue
        row = facts[node]["units"][unit]
        require(row["live"] and row["digest"] == item["after"] and row["label"] == item["label"], "stale_plan")
        if inputs["release"]:
            require(row.get("held") == approved and row["pending"], "stale_checkpoint")
            held.append((node, unit, item["after"]))
        else:
            require(not row["pending"], "stale_checkpoint")
    require([(r["node"], r["unit"], r.get("after")) for r in plan["changes"]] == held, "stale_plan")
    return True


def plan_context(context):
    # При повторе меняется OIDC попытки, решение относится к плану того же запуска.
    return {k: v for k, v in context.items() if k != "attempt"}


def release_binding(context, plan):
    return fingerprint([plan, plan_context(context)])


def receipt(context, plan, target, changes, facts):
    items = []
    for item in changes:
        if item["unit"] == "forward":
            continue
        actual = facts[item["node"]]["units"][item["unit"]]
        require(actual.get("held") == plan and actual["pending"] and actual["live"] and actual["digest"] == item["after"]
                and actual["label"] == item["label"] and actual["checkpoint"], "missing_checkpoint")
        items.append({**item, "checkpoint": actual["checkpoint"]})
    return dict(binding=release_binding(context, plan), previous=facts[APP]["version"], target=target, units=items,
                application=facts[APP]["application"])


def resume_confirmation(context, approved, release, review, facts, changes):
    """Повтор после deploy. Допускается только завершение своих отложенных настроек."""
    app = facts[APP]
    require(context["workflow"] == "create-release" and fingerprint(review) == approved
            and app.get("publishing") == app["version"] == release
            and app.get("release_run") == "https://github.com/sirkor1/ImageBoard/actions/runs/" + context["run"]
            and app.get("verified_plan") == context["candidate"] and review["previous"] != release,
            "settlement_proof")
    remaining = [i for i in review["changes"] if i["unit"] != "forward"
                 and facts[i["node"]]["units"][i["unit"]]["pending"]]

    def targets(items):
        return [(i["node"], i["unit"], i["after"]) for i in items]

    held = {(node, unit) for node, host in facts.items() for unit, row in host["units"].items() if row.get("held")}
    require(targets(changes) == targets(remaining)
            and held == {(item["node"], item["unit"]) for item in remaining}, "settlement_drift")
    ticket = receipt(context, approved, release, remaining, facts)
    ticket["previous"] = review["previous"]
    return ticket if remaining else None


def resolve(context, ticket, app, decision):
    # Потеря ответа SSH не определяет, какая версия работает.
    if decision == "resolve":
        decision = "commit" if app["version"] == ticket["target"] else "restore"
    if decision == "commit" and app["version"] == ticket["target"]:
        require(app.get("verified_plan") == context["candidate"], "settlement_proof")
    return decision


def settlement(context, plan, ticket, facts, decision):
    require(context["workflow"] == "create-release" and ticket["binding"] == release_binding(context, plan)
            and decision in ("restore", "commit") and ticket["target"] != ticket["previous"]
            and "preview" not in facts[APP], "settlement_context")
    require(not facts[DB].get("forwarding"), "DB-01:forwarding")
    commit = decision == "commit"
    run = "https://github.com/sirkor1/ImageBoard/actions/runs/" + context["run"]
    require(facts[APP]["version"] == ticket["target" if commit else "previous"]
            and facts[APP].get("publishing", "") in ("", ticket["target"]),
            "settlement_version")
    if commit:
        require(facts[APP]["release_run"] == run, "settlement_run")
    else:
        require(facts[APP]["application"] == ticket["application"], "settlement_application")
        if facts[APP].get("publishing"):
            require(facts[APP].get("failed_request") == dict(run=run, version=ticket["target"],
                                                            plan=context["candidate"]), "settlement_request")
    targets = [(n, u, s) for n, u, s in reconcile.TARGETS if u != "forward"]
    selected = [(r["node"], r["unit"], r["service"]) for r in ticket["units"]]
    held = [(n, u, s) for n, u, s in targets if facts[n]["units"].get(u, {}).get("held")]
    require(selected and selected == [t for t in targets if t in selected] and set(held) <= set(selected),
            "settlement_targets")
    remaining = []
    for item in ticket["units"]:
        current = facts[item["node"]]["units"][item["unit"]]
        if not current["pending"] and not current.get("held"):
            expected = dict(plan=plan, checkpoint=item["checkpoint"], decision=decision, raw=current["raw"])
            require(current.get("closed") == fingerprint(expected) and current["live"] and
                    current["digest"] == item["after" if commit else "before"] and
                    (not commit or current["label"] == item["label"]), "settlement_targets")
            continue
        require(current.get("held") == plan and current["live"] and current["pending"]
                and current["checkpoint"] == item["checkpoint"]
                and ((current["digest"] == item["after"] and current["label"] == item["label"])
                     or (not commit and current["digest"] == item["before"])), "stale_checkpoint")
        remaining.append(item)
    return remaining


def settle(nodes, demo, before, desired, items, decision, snapshot, guard):
    require(snapshot() == before and guard.poll() is None, "stale_checkpoint")
    signal = any(item["unit"] in ("agent", "collector") for item in items)
    if decision == "restore":
        for item in reversed(items):
            require(guard.poll() is None, "APP-01:lock_lost")
            reconcile.apply_change(nodes, item, before, desired, "rollback")
    after = snapshot()
    reconcile.preserved(before, after, items if decision == "restore" else [])
    for item in items:
        current = after[item["node"]]["units"][item["unit"]]
        require(current["live"] and current["digest"] == item["before" if decision == "restore" else "after"],
                "settlement_unverified")
    Remote.verify_services(nodes, demo, after, signal)
    for item in items:
        require(guard.poll() is None, "APP-01:lock_lost")
        reconcile.apply_change(nodes, item, before, desired, "finish")
    final = snapshot()
    reconcile.preserved(after, final, [])
    require(all(not final[i["node"]]["units"][i["unit"]]["pending"] for i in items), "checkpoint_not_closed")
    return final


def execute(config, context, scope, approved, wg_key, ssh_key, *, release="", decision="", ticket=None, review=None):
    validate_context(context)
    planning = scope == "infra-plan"
    require((planning and approved == "") or (scope == "infra-apply" and
            re.fullmatch("[a-f0-9]{64}", approved)), "approval")
    require(not release or context["workflow"] == "create-release" and
            re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", release), "release_binding")
    require((not decision and not ticket) or
            (not planning and decision and ticket and release == ticket["target"]), "settlement_context")
    user = "ib_plan" if planning else "ib_apply"
    inventory, hosts = config["inventory"], config["nodes"]
    require(set(config) == {"inventory", "nodes"} and set(hosts) == set(ALL), "targets")
    settings = check_inventory(inventory)
    demo = inventory["all"]["vars"]["profiles"]["demo"]
    require(not demo["domain"].endswith(".example.org"), "domain")
    for name in ALL:
        host = hosts[name]
        require(set(host) in ({"address", "host_key", "server"}, {"address", "host_key", "server", "vpn"})
                and host.get("vpn", access.VPN[name]) in (access.VPN[name], {APP: "10.20.0.1",
                      DB: "10.20.0.20", MON: "10.20.0.30"}[name]) and
                str(ipaddress.IPv4Address(host["address"])) == host["address"] and
                re.fullmatch("ssh-ed25519 [a-zA-Z0-9+/]{68}", host["host_key"]) and
                re.fullmatch("[A-Za-z0-9+/]{43}=", host["server"]), name + ":identity")
    for field in ("address", "host_key", "server"):
        require(len({h[field] for h in hosts.values()}) == 3, "duplicate_node")
    files = manifest.build()
    with ExitStack() as stack:
        rights = ExitStack()
        nodes = {}
        for name in ALL:
            host = hosts[name]
            stack.enter_context(access.network(name, host["address"], host["server"], wg_key, access.CI[user],
                                               destination=host.get("vpn")))
            nodes[name] = Remote(name, host, inventory, settings[name], user, ssh_key, context, approved, rights)
        desired = reconcile.desired_files(demo, nodes, files)
        delivery = reconcile.revision(desired[APP].pop("delivery"))

        expected = reconcile.consumers(demo, nodes, files)
        for unit, name in reconcile.MON_FILES.items():
            desired[MON][unit] = (ROOT / "infrastructure/monitoring" / name).read_text()

        backup = "unknown"

        def snapshot():
            nonlocal backup
            current = reconcile.snapshot(nodes, demo, files, None, lambda m, _: m.observe(files))
            check_delivery(current[APP]["units"]["delivery"], delivery)
            backup = current[MON].pop("backup_status", "unknown")
            require(backup in ("unknown", "ok", "missing", "failed", "expired", "risk", "tls", "clock",
                               "watch_missing", "external_missing", "drift"), "backup_status")
            for node in ALL:
                mounted = current[node].pop("consumers", {})
                checked = dict(expected[node])
                if node == MON:
                    # Для управляемых файлов сопоставляем активное монтирование с текущим файлом.
                    # Отличие файла от цели ниже даст отдельный пункт плана, а не отказ до Apply.
                    for unit, name in reconcile.MON_FILES.items():
                        checked[Path(name).name] = current[node]["units"][unit]["digest"]
                reconcile.check_consumers(node, checked, mounted)
            require(all(remote.current_baseline for remote in nodes.values()),
                    next((m.separate for m in nodes.values() if m.separate), "operator_baseline"))
            require(not current[APP].get("publishing") or decision in ("commit", "restore", "resolve")
                    or (not planning and release and review and current[APP]["version"] == release), "unfinished_release")
            return current

        before = snapshot()
        if planning:
            health.https(demo["domain"])
        confirming = bool(release and not decision and before[APP].get("publishing"))
        if (not decision and context["workflow"] == "create-release"
                and context["candidate"] != configuration_digest(context["sha"])):
            contract = reconcile.bundle.contract(reconcile.bundle.payload(ROOT))
            if confirming:
                require(before[APP].get("contract") == contract, "APP-01:operator_application")
            else:
                check_release(before[APP], release, contract)
        versions = {n: m.version for n, m in nodes.items()}
        identity = plan_context(context)
        inputs = dict(context=identity, inventory=inventory, access=hosts, revision=fingerprint(files), release=release)
        admitted = os.getenv("IB_PERMIT") and context["workflow"] == "create-release"
        resumed = False
        proposed = None
        checkpoint = None
        if decision:
            decision = resolve(context, ticket, before[APP], decision)
            items = settlement(context, approved, ticket, before, decision)
            check = reconcile.build_plan(desired, before, inputs, versions)["changes"]
            require([(i["node"], i["unit"], i["after"]) for i in check] ==
                    [(i["node"], i["unit"], i["after"]) for i in
                     (ticket["units"] if decision == "restore" else items)], "settlement_drift")
            plan = dict(fingerprint=approved, changes=items)
        else:
            require(confirming or not release or before[APP]["version"] != release, "release_already_active")
            require(review or not any(row.get("held") for host in before.values() for row in host["units"].values()),
                    "pending_release_configuration")
            plan = reconcile.build_plan(desired, before, inputs, versions)
            if confirming:
                require(admitted and review["inputs"] == fingerprint([inputs, versions]), "stale_inputs")
                checkpoint = resume_confirmation(context, approved, release, review, before, plan["changes"])
                resumed = True
            elif admitted and planning:
                proposed = review_plan(plan, before, inputs, versions)
            elif admitted:
                require(isinstance(review, dict), "missing_review")
                resumed = completed_apply(review, before, inputs, versions, plan, approved)
        if not planning:
            require((admitted and not decision) or (approved == plan["fingerprint"] and (decision or plan["changes"])), "stale_plan")
            for item in ([] if resumed else plan["changes"]):
                remote = nodes[item["node"]]
                remote.hold_plan = approved if release else ""
                remote.resolution = decision
                options = remote.bind(reconcile.change_options(item, before, desired, "apply"))
                nodes[item["node"]].units[item["unit"]] = limited.fingerprint(options)

            def refresh():
                current = snapshot()
                require(manifest.build() == files and versions == {n: m.version for n, m in nodes.items()},
                        "stale_inputs")
                return current

            with nodes[APP].hold("lock") as guard, rights:
                if resumed:
                    require(refresh() == before and guard.poll() is None, "stale_plan")
                    Remote.verify_services(nodes, demo, before, any(i["unit"] in ("agent", "collector")
                                                                  for i in review["changes"]))
                    require(refresh() == before and guard.poll() is None, "stale_plan")
                    if release and not confirming:
                        held = receipt(context, approved, release, review["changes"], before)
                        checkpoint = held if held["units"] else None
                elif decision:
                    final = settle(nodes, demo, before, desired, plan["changes"], decision, refresh, guard)
                    require(not final[DB]["forwarding"], "DB-01:forwarding")
                    if decision == "commit":
                        require(not reconcile.build_plan(desired, final, inputs, versions)["changes"], "settlement_drift")
                else:
                    final = reconcile.apply_verified(nodes, demo, desired, inputs, versions, plan, refresh, guard,
                                                     Remote.verify_services, defer=bool(release))
                    if release:
                        held = receipt(context, approved, release, plan["changes"], final)
                        if held["units"]:
                            checkpoint = held
        routes = {u: ("MON · провайдер Grafana", "вернуть JSON и проверить панель") for u in reconcile.MON_FILES}
        routes.update({"rules": ("MON · Prometheus", "вернуть правила и проверить загрузку"),
                  "forward": ("DB · экспортёры", "пересылка останется выключенной"),
                  "collector": ("MON · Loki", "вернуть конфигурацию приёмника"),
                  "agent": ("APP → MON · mTLS и Collector", "вернуть конфигурацию агента"),
                  "nginx": ("APP · API и Web", "вернуть файл и перечитать Nginx")})
        token = fingerprint(proposed) if proposed else (plan["fingerprint"] if planning else approved)
        return dict(fingerprint=token, review=proposed, resumed=resumed, result="planned" if planning else "verified",
                    settlement=checkpoint, resolution=decision, inputs=fingerprint(expected), backup=backup,
                    checked={node: fingerprint(data) for node, data in expected.items()},
                    changes=[dict({k: item[k] for k in ("node", "service", "action", "before", "after") if k in item},
                                  dependency=routes[item["unit"]][0], recovery=routes[item["unit"]][1])
                             for item in plan["changes"]])


def read_input(name):
    try:
        value = json.loads(os.environ["IB_" + name.upper()])
    except (KeyError, ValueError):
        raise Blocked("invalid_" + name) from None
    require(isinstance(value, dict), "invalid_" + name)
    return value


def main():
    try:
        env = os.environ
        scope = env["IB_SCOPE"]
        require(scope in node_access.SCOPES.values(), "profile")
        inspect = scope == "infra-plan" and env["IB_WORKFLOW"] == "create-release"
        if inspect:
            env["IB_PERMIT"] = "read"
        if env.get("IB_PERMIT"):
            require(env["IB_WORKFLOW"] == "create-release", "profile")
        context = dict(workflow=env["IB_WORKFLOW"], run=env["GITHUB_RUN_ID"], attempt=env["GITHUB_RUN_ATTEMPT"],
                       sha=env["GITHUB_SHA"], target=env["IB_TARGET"], candidate=env["IB_CANDIDATE"])
        extra = {}
        if env.get("IB_RELEASE"):
            extra = dict(release=env["IB_RELEASE"], decision=env.get("IB_DECISION", ""),
                         ticket=read_input("settlement") if env.get("IB_SETTLEMENT") else None)
        if env.get("IB_REVIEW"):
            extra["review"] = read_input("review")
        report = execute(read_input("connections"), context, scope, env["IB_APPROVED"],
                         env.pop("WIREGUARD_PRIVATE_KEY"), env.pop("DEPLOY_SSH_PRIVATE_KEY"), **extra)
        if inspect:
            report["combined"] = combined(context["candidate"], report["fingerprint"])
        print(json.dumps(report))
        return 0
    except Blocked as exc:
        reason = str(exc)
    except (TimeoutError, subprocess.TimeoutExpired):
        reason = "controller_timeout"
    except OSError:
        reason = "controller_io"
    except (ValueError, KeyError, TypeError):
        reason = "controller_data"
    except Exception:
        reason = "controller_error"
    print(json.dumps(dict(result="blocked", reason=reason)))
    return 2


if __name__ == "__main__":
    sys.exit(main())
