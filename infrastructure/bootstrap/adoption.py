"""Явный приём в управление. Журнал и секреты первоначальной установки здесь не создаются."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex

from cryptography.hazmat.primitives import serialization

import actions
from control import fingerprint
import first_access
from inputs import read_yaml, require
from install import inspect
import manifest
from manifest import ALL, APP, DB, MON
from operations import Blocked, save
import reconcile


def read(path):
    require(not path.is_symlink(), "adoption_state")
    return json.loads(path.read_text()) if path.exists() else None


def volumes(facts):
    require(facts[APP]["volume"]["owner"] == facts[DB]["volume"]["owner"], "volume_ownership")
    return {name: {k: facts[name]["volume"][k] for k in ("name", "owner", "created")}
            for name in (APP, DB)}


def registration_needed(observed, pins, peers):
    required = {"10.20.0.2/32": pins["operator"], **pins.get("extra", {})}
    expected = {**required, **{p["address"] + "/32": p["wireguard"] for p in peers.values()}}
    require(observed["server"] == pins["server"] and set(observed["keys"]) == set(peers)
            and all(value in ("registered", "reserved", "missing") for value in observed["keys"].values())
            and len(expected) == len(required) + len(peers)
            and len(set(expected.values())) == len(expected) and pins["server"] not in expected.values(),
            "adoption_trust")
    for mode in ("active", "persistent"):
        require(required.items() <= observed[mode].items() <= expected.items(), "adoption_trust")
    return (any(observed[key] != expected for key in ("active", "persistent"))
            or bool(observed.get("missing_routes")) or bool(observed.get("ssh"))
            or any(observed.get("firewall", [])) or not observed["registered"]
            or set(observed["keys"].values()) != {"registered"})


def check_binding(receipt, binding):
    require(receipt is None or receipt.get("binding") == binding, "adoption_identity")


def policy(directory, nodes):
    data = read_yaml(directory / "adoption.yml")
    require(set(data) == {"peers", "nodes"} and set(data["nodes"]) == set(ALL), "adoption_profile")
    endpoints = data["nodes"]
    peers = first_access.permissions(dict(peers=data["peers"], console={}), {}, None)
    addresses = {}
    for name in ALL:
        node, row = nodes[name], endpoints[name]
        node.destination = row.get("vpn", first_access.VPN[name])
        require({"address", "server", "operator"} <= set(row) <= {"address", "server", "operator", "extra", "vpn"}
                and node.destination in (first_access.VPN[name], {APP: "10.20.0.1", DB: "10.20.0.20", MON: "10.20.0.30"}[name])
                and str(ipaddress.IPv4Address(row["address"])) == row["address"]
                and not (set(row.get("extra", {})) & {"10.20.0.2/32", "10.20.0.5/32", "10.20.0.6/32"})
                and all(str(ipaddress.IPv4Network(c)) == c and c.endswith("/32") for c in row.get("extra", {}))
                and all(re.fullmatch("[a-zA-Z0-9+/]{43}=", k) for k in
                        [row["server"], row["operator"], *row.get("extra", {}).values()]), "adoption_profile")
        node.peers = peers
        addresses[name] = dict(address=row["address"], server=row["server"], host_key=node.host["host_key"])
        if "vpn" in row:
            addresses[name]["vpn"] = row["vpn"]
    for field in ("address", "server", "host_key"):
        require(len({h[field] for h in addresses.values()}) == len(ALL), "duplicate_node")
    return endpoints, dict(inventory=nodes[APP].inventory, nodes=addresses)


def trust(node, version, files):
    command = Path(__file__).with_name("adoption_probe.py").read_text()
    raw = serialization.load_ssh_private_key(node.keys["ssh"].encode(), password=None)
    operator = raw.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                             serialization.PublicFormat.OpenSSH).decode()
    require(operator not in {p["ssh"] for p in node.peers.values()}, "shared_identity")
    paths = ["infrastructure/ansible/" + p for p in ("node_access.py", "limited.py", "observe.py", "signals.py")]
    paths.append("scripts/release/identity.py")
    if node.name == APP:
        paths.append("scripts/release/bundle.py")
    options = dict(node=actions.registration(node, version)["actions_node"], users=node.peers, operator=operator,
                   vpn=node.destination,
                   helpers={Path(p).name: files[p]["sha256"] for p in paths})
    return json.loads(inspect(node, shlex.join(["python3", "-I", "-c", command, json.dumps(options)]),
                              "adoption_trust"))


def execute(state, machines, files, plan_only, approve, *, backup=None):
    fd = os.open(state, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, (fcntl.LOCK_SH if plan_only else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("operation_busy") from None
        return locked(state, fd, {m.name: m for m in machines}, files, plan_only, approve, backup)
    finally:
        os.close(fd)


def locked(state, fd, nodes, files, plan_only, approve, backup=None):
    require(set(nodes) == set(ALL) and all(read(state / path) is None for path in
            ("install.json", "installed.json")), "use_install_profile")
    profile = reconcile.profile_revision(state, nodes)
    pins, public = policy(state.parent, nodes)
    demo = public["inventory"]["all"]["vars"]["profiles"]["demo"]
    desired = reconcile.desired_files(demo, nodes, files)
    versions = reconcile.versions(nodes, None)
    versions[DB] = versions[APP]
    receipt = read(state / "adoption.json")
    connections = read(state / "actions.json")
    require(connections is None or connections == public, "adoption_connections")
    inputs = dict(revision=fingerprint(files), profile=profile, inventory=public["inventory"])

    def observations():
        with ThreadPoolExecutor(max_workers=3) as pool:
            return dict(zip(ALL, pool.map(lambda n: trust(nodes[n], versions[n], files), ALL), strict=True))

    def snapshot():
        result = reconcile.snapshot(nodes, demo, files, None, lambda m, d: reconcile.observe(m, d, "adopt"))
        digest = result[APP]["units"]["delivery"]["digest"]
        if len(digest) == 40:
            source = (manifest.ROOT / "scripts/release/bundle.py").read_text()
            observed = json.loads(inspect(nodes[APP], shlex.join(["python3", "-I", "-c", source, "observe"]),
                                          "controller_git"))
            require(observed == result[APP]["units"]["delivery"], "controller_git")
        return result

    def verify_access(info, facts):
        pending = [n for n in ALL if registration_needed(info[n], pins[n], nodes[n].peers)]
        require(all(info[APP]["images"][unit] == facts[APP]["services"][unit][1] for unit in ("api", "web")),
                "adoption_images")
        return pending

    info = observations()
    facts = snapshot()
    pending = verify_access(info, facts)
    binding = dict(volumes=volumes(facts), trust=fingerprint([public, pins, nodes[APP].peers,
                   {n: nodes[n].revision for n in nodes}]))
    check_binding(receipt, binding)
    if backup:
        from backup_tasks import maintain
        require(receipt and connections, "adoption_required")
        return maintain(nodes.values(), state, files, None, plan_only, approve, backup)
    plan = reconcile.build_plan(desired, facts, inputs, versions)
    changes = [dict(node=n, service="actions", action="register") for n in pending] + plan["changes"]
    if receipt is None or connections is None:
        changes.append(dict(node="operator", service="state", action="import"))
    for item in changes:
        if item["service"] == "actions":
            node = item["node"]
            item.update(ssh=info[node]["ssh"], firewall=any(info[node]["firewall"]),
                        routes=info[node]["missing_routes"], vpn=nodes[node].destination)
    report = dict(mode="Reconcile", stage="adoption", target="demo", checked=ALL, changes=changes,
                  resources=reconcile.resources(facts), sha=info[APP]["sha"], volumes=binding["volumes"],
                  hosts={n: first_access.pin(nodes[n].host) for n in ALL},
                  images={n: {s: data[1] for s, data in facts[n]["services"].items()} for n in ALL},
                  fingerprint=fingerprint([plan, info, binding, changes]))
    if plan_only:
        return dict(report, result="planned")
    if changes:
        require(approve(report), "plan_not_approved")
    with reconcile.environment_lock(nodes[APP]) as guard:
        require(manifest.build() == files and reconcile.profile_revision(state, nodes) == profile
                and reconcile.versions(nodes, None) == {n: versions[n] for n in (APP, MON)}
                and observations() == info and snapshot() == facts, "stale_plan")
        for name in pending:
            require(guard.poll() is None and trust(nodes[name], versions[name], files) == info[name], "stale_plan")
            missing = {key: [user for user, data in nodes[name].peers.items()
                             if data["address"] + "/32" not in info[name][key]] for key in ("active", "persistent")}
            missing["routes"] = [user for user, data in nodes[name].peers.items()
                                 if data["address"] in info[name]["missing_routes"]]
            missing.update(ssh=info[name]["ssh"], firewall=any(info[name]["firewall"]), vpn=nodes[name].destination)
            nodes[name].apply_role("register_actions", install_id=versions[name], adoption_missing=missing)
        if pending:
            after = snapshot()
            allowed = deepcopy(facts)
            final_info = observations()
            if APP in pending and info[APP]["persistent"] != final_info[APP]["persistent"]:
                allowed[APP]["generations"]["staging"] = after[APP]["generations"]["staging"]
            reconcile.preserved(allowed, after, [])
            require(not verify_access(final_info, after), "registration_incomplete")
            fresh = reconcile.build_plan(desired, after, inputs, versions)
            require(fresh["changes"] == plan["changes"], "stale_plan")
            plan = fresh
        reconcile.apply_verified(nodes, demo, desired, inputs, versions, plan, snapshot, guard)
        require(guard.poll() is None and reconcile.profile_revision(state, nodes) == profile
                and manifest.build() == files, "stale_inputs")
        if connections is None:
            save(state / "actions.json", fd, public)
        if receipt is None:
            save(state / "adoption.json", fd, dict(binding=binding, version=facts[APP]["version"],
                 sha=info[APP]["sha"], images=report["images"], owners=report["resources"]["owners"],
                 observed=fingerprint(facts), approved=report["fingerprint"]))
    return dict(report, result="verified")
