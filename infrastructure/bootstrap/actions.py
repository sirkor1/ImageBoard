"""Два изолированных задания GitHub. Вычисление плана и применение общие с Reconcile."""
from contextlib import contextmanager, ExitStack
import ipaddress
import hashlib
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
from remote import check_environment


def baseline(files):
    local = {"infrastructure/ansible/" + name for name in (
        "node_access.py", "limited.py", "observe.py", "signals.py", "roles/base/tasks/actions.yml")}
    local.update({"scripts/release/bundle.py", "scripts/release/identity.py"})
    return fingerprint({path: row for path, row in files.items()
                        if path in local or not reconcile.managed(path, row)})


def inventory_id(inventory, name):
    # Имя восстановленного тома меняется только на DB. Остальные узлы не читают этот том.
    local = deepcopy(inventory)
    if name != DB:
        del local["all"]["vars"]["profiles"]["demo"]["db_volume"]
    return fingerprint(local)


def registration(machine, version):
    profile = machine.inventory["all"]["vars"]["profiles"]["demo"]
    return dict(actions_users=machine.peers, actions_node=dict(
        node=machine.name, address=machine.config["ansible_host"], profile=profile,
        mon_ip=check_inventory(machine.inventory)[MON]["ansible_host"],
        device=machine.inventory["all"]["vars"]["vpn_interface"], version=version,
        baseline=baseline(manifest.build()), inventory=inventory_id(machine.inventory, machine.name)))


def public_inputs(nodes):
    return {"inventory": nodes[APP].inventory, "nodes": {
        name: dict(address=m.host["address"], host_key=m.host["host_key"], server=access.public(m.keys["server"]))
        for name, m in nodes.items()}}


def register(machines, state, lock, files, installed, plan_only, approve, *, retire=False):
    nodes = {machine.name: machine for machine in machines}
    require(set(nodes) == set(ALL) and installed and not reconcile.review_files(installed, files), "baseline")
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
                  staging=settings.get("enable_releases", "unchanged"),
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
        self.stack, self.job, self.units = stack, None, {}

    def message(self, operation, **args):
        command = dict(self.request, operation=operation, **args)
        return (json.dumps(dict(command, oidc=proof(os.environ, command))) + "\n").encode()

    def call(self, operation, **args):
        with access.ssh_config(self.vpn, self.key) as tmp:
            return access.cmd("ssh", "-T", "-F", tmp / "ssh", self.name, "imageboard",
                              data=self.message(operation, **args), timeout=165,
                              reason=self.name + ":" + operation)

    def observe(self, files):
        response = json.loads(self.call("observe"))
        facts = check_receipt(self.name, response)
        require(response["inventory"] == inventory_id(self.inventory, self.name), self.name + ":inventory_changed")
        require(response["baseline"] == baseline(files), self.name + ":separate_review")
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
        variables = dict(target="demo", operation="limited_reconcile", change_approved=True, ansible_user="ib_job",
                         session_config=str(folder / "ssh"),
                         session_request=base64.b64encode(json.dumps(message).encode()).decode())
        access.playbook(self.name, self.inventory, folder, variables, "limited_reconcile", {})

    @staticmethod
    def bind(options):
        if options["change_unit"] == "delivery":
            import bundle
            return dict(options, files=bundle.payload(ROOT))
        return options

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


def execute(config, context, scope, approved, wg_key, ssh_key):
    validate_context(context)
    planning = scope == "infra-plan"
    require((planning and approved == "") or (scope == "infra-apply" and
            re.fullmatch("[a-f0-9]{64}", approved)), "approval")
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

        def snapshot():
            return reconcile.snapshot(nodes, demo, files, None, lambda m, _: m.observe(files))

        before = snapshot()
        configuration = hashlib.sha256(("infra:" + context["sha"]).encode()).hexdigest()
        if context["workflow"] == "create-release" and context["candidate"] != configuration:
            reason = before[APP].get("capacity")
            require(reason in ("ok", "memory", "cpu", "disk", "connections", "runtime", "unavailable"),
                    "capacity_unknown")
            require(reason == "ok", "capacity_" + reason)
        versions = {n: m.version for n, m in nodes.items()}
        inputs = dict(context=context, inventory=inventory, access=hosts, revision=fingerprint(files))
        plan = reconcile.build_plan(desired, before, inputs, versions)
        if not planning:
            require(approved == plan["fingerprint"] and plan["changes"], "stale_plan")
            for item in plan["changes"]:
                options = Remote.bind(reconcile.change_options(item, before, desired, "apply"))
                nodes[item["node"]].units[item["unit"]] = limited.fingerprint(options)

            def refresh():
                current = snapshot()
                require(manifest.build() == files and versions == {n: m.version for n, m in nodes.items()},
                        "stale_inputs")
                return current

            with nodes[APP].hold("lock") as guard, rights:
                reconcile.apply_verified(nodes, demo, desired, inputs, versions, plan, refresh, guard,
                                         Remote.verify_services)
        return dict(fingerprint=plan["fingerprint"], result="planned" if planning else "verified",
                    changes=[{k: item[k] for k in ("node", "service", "action", "before", "after") if k in item}
                             for item in plan["changes"]])


def main():
    try:
        env = os.environ
        scope = env["IB_SCOPE"]
        require(scope in node_access.SCOPES.values(), "profile")
        check_environment(scope)
        context = dict(workflow=env["IB_WORKFLOW"], run=env["GITHUB_RUN_ID"], attempt=env["GITHUB_RUN_ATTEMPT"],
                       sha=env["GITHUB_SHA"], target=env["IB_TARGET"], candidate=env["IB_CANDIDATE"])
        report = execute(json.loads(env["IB_CONNECTIONS"]), context, scope, env["IB_APPROVED"],
                         env.pop("WIREGUARD_PRIVATE_KEY"), env.pop("DEPLOY_SSH_PRIVATE_KEY"))
        print(json.dumps(report))
    except Exception as exc:
        print(json.dumps(dict(result="blocked", reason=str(exc) if isinstance(exc, Blocked) else "input_or_io")))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
