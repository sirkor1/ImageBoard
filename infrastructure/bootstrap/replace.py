"""Замена одного узла с доверенного ПК. Все изменения на машинах выполняет site.yml."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import tempfile
import time

from control import fingerprint
from disk import check_space
from first_access import Machine, cmd, permissions, pin, public, tunnel
from inputs import read_yaml, require
from install import CLEAN_HOST, check_clean, inspect, pack, storage
import manifest
from manifest import APP, MON, DB
import material
import backup_tasks
from operations import Blocked, save
from promotion import Promotion, docker_config, settings_valid
import reconcile
import recovery
import restore_db

GATE = "actions/variables/IMAGEBOARD_APPROVED_CHANGE"
OPEN = "DVP-138"
GROUP = {APP: "application", DB: "database", MON: "monitoring"}


def guard(api, expected):
    require(api.request(GATE)["value"] == expected, "foreign_gate")
    for status in ("waiting", "requested", "pending", "queued", "in_progress"):
        result = api.request("actions/runs?event=workflow_dispatch&per_page=1&status=" + status)
        require(result["total_count"] == 0, "active_run")


def set_gate(api, old, new):
    guard(api, old)
    try:
        api.request(GATE, "PATCH", {"name": GATE.split("/")[-1], "value": new})
    except json.JSONDecodeError:  # Ответ 204 проверяется независимым чтением.
        pass
    guard(api, new)


def admission(proof, old, new, node):
    fields = {"isolated", "console", "version"}
    if node == DB:
        fields.update(restore_db.FIELDS)
    if node == MON:
        fields.add("archive_loss")
        require(type(proof.get("archive_loss")) is bool, "archive_declaration")
    require(node in manifest.ALL and proof.keys() == fields and old != new and
            proof["isolated"] == old and proof["console"] == new, "isolation")
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", proof["version"]), "replacement_version")
    if node == DB:
        restore_db.validate(proof)


def active(profile, journal, target):
    """После переключения исходные файлы профиля остаются доступными только для чтения."""
    result = deepcopy(profile)
    for name, item in journal.get("active", {}).items():
        require(result["nodes"][name] in (item["old"], item["host"]), "profile_origin")
        if target == name and result["replacement"] == dict(node=name, **item["host"]):
            # Повтор той же команды после фиксации результата.
            result["nodes"][name] = item.get("previous", item["old"])
        else:
            result["nodes"][name] = item["host"]
    return result


def read_state(path):
    require(path.is_file() and not path.is_symlink(), "missing_" + path.stem)
    return json.loads(path.read_text())


def resolve(profile, directory, state, target):
    policy = read_yaml(directory / "access.yml")
    journal = state / "install.json"
    if journal.exists():
        active_hosts = read_state(journal).get("active", {})
        if active_hosts:
            permissions(policy, profile["nodes"], None)
            profile = active(profile, {"active": active_hosts}, target)
            policy["console"] = {k: pin(h) for k, h in profile["nodes"].items()}
    return profile, policy


def receiver_keys():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pull"
        cmd("ssh-keygen", "-q", "-t", "ed25519", "-C", "ib_archive", "-N", "", "-f", path)
        return dict(pull=path.read_text(), authorized_keys="restrict " + path.with_suffix(".pub").read_text())


def sender_keys():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "send"
        cmd("ssh-keygen", "-q", "-t", "ed25519", "-C", "ib_recovery", "-N", "", "-f", path)
        return dict(send=path.read_text(), recovery_authorized="restrict " + path.with_suffix(".pub").read_text(),
                    mac=os.urandom(32).hex() + "\n")


def rotate_leaf(source, name, address):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "telemetry.key").write_text(source["issuers"]["telemetry"])
        (folder / "telemetry.crt").write_text(source["files"][name]["ca.pem"])
        key, cert = material.certificate(folder, name, address, "telemetry")
        return {"key.pem": key, "cert.pem": cert}


def inspect_peers(nodes, target, demo):
    if target == DB:
        return restore_db.peers(nodes, demo)
    peers = [n for n in nodes if n != target]
    with ThreadPoolExecutor(max_workers=2) as pool:
        facts = dict(zip(peers, pool.map(lambda n: reconcile.observe(nodes[n], demo), peers), strict=True))
    require(not facts[DB]["forwarding"], "db_forwarding")
    return facts


def dump_stamp(db):
    # Отметка находится на пережившей замену DB. Не создавать и не сбрасывать её.
    return inspect(db, """stamp=/var/lib/imageboard-last-dump
test ! -L "$stamp"
if test -e "$stamp"; then
    grep -Eq '^[0-9]{1,12}$' "$stamp"
    sha256sum "$stamp"
fi""", "dump_stamp")


def source_key(db):
    return inspect(db, "test ! -L /etc/imageboard-backup/authorized_keys\n"
                   "sha256sum /etc/imageboard-backup/authorized_keys", "receiver_identity").split()[0]


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def validate_target(node, proof, state, archives, restored=None):
    if node in (APP, DB):
        bundle = read_state(state / "recovery.json") if restored is None else restored
        current = json.loads(bundle["history"]["current.json"])
        recovery.validate(bundle, current)
        require(current["version"] == proof["version"], "different_release")
        require(bundle.get("probe") and all(bundle["probe"].get(k) for k in ("cookie", "cursor", "user")),
                "missing_continuity")
        return bundle
    require(archives or proof["archive_loss"], "archive_loss_not_confirmed")
    return None


def restore_app(app, settings, journal, bundle, tmp):
    recovery.unpack(bundle, tmp)
    current = json.loads(bundle["history"]["current.json"])
    app.apply_role("restore_app", bundle=pack(tmp, dict(manifest=current, main=journal["main"])), restore_dir=str(tmp),
                   expected_install=journal["id"], registry_config=docker_config(settings))


def install_node(machine, journal, settings, job, persist, demo, peak, bundle, archive_dir, names):
    role = GROUP[machine.name]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        source = deepcopy(journal["material"])
        source["files"][role].update(job["certificate"])
        if machine.name == APP and "sender" in job:
            source["files"][role].update({k: job["sender"][k] for k in ("send", "mac")})
        if machine.name == MON:
            source["files"][role]["pull"] = job["receiver"]["pull"]
        material.unpack(source, folder)
        options = dict(install_id=journal["id"], secret_source=tmp, peak_bytes=peak,
                       secret_revision=journal["id"], telegram_chat=settings["telegram_chat"],
                       acme_email=settings["acme_email"], replacing=True,
                       recovery_enabled="send" in source["files"]["application"])
        if machine.name == MON:
            options["heartbeat_url"] = backup_tasks.endpoint(archive_dir.parent / "heartbeat.url")
        if not job.get("started"):
            check_clean([machine])
            job["started"] = True
            persist()
        if not job.get("bootstrap"):
            machine.apply_role("bootstrap", **options)
            job["bootstrap"] = True
            persist()
        if machine.name == DB:
            restore_db.set_stamp(machine, job)
        if not job.get("installed"):
            volume = None
            if machine.name == APP:
                volume = storage(machine, demo["keys"])
            if machine.name == DB:
                volume = storage(machine, demo["db_volume"])
            require(not volume or volume.startswith(journal["id"] + "@"), "foreign_volume")
            machine.apply_role("install", initial_volume=machine.name in (APP, DB) and not volume, **options)
            job["installed"] = True
            persist()
        if machine.name == DB:
            return
        if machine.name == APP:
            if not job.get("restored"):
                restore_app(machine, settings, journal, bundle, folder)
        elif not job.get("restored"):
            machine.apply_role("restore_archives", archive_names=names, archive_dir=str(archive_dir),
                               preserve_archive=backup_tasks.protected(archive_dir.parent / "keep.archive"))
        job["restored"] = True
        persist()


def switch_receiver(nodes, job, journal):
    db = nodes[DB]
    original = sha(journal["material"]["files"]["database"]["authorized_keys"])
    key = job["receiver"]["authorized_keys"]
    found = source_key(db)
    if found != sha(key):
        require(found == original, "receiver_changed")
        db.apply_role("authorize_receiver", previous_digest=original, receiver_key=key)
    require(source_key(db) == sha(key), "receiver_not_switched")
    nodes[MON].apply_role("enable_receiver", check_receiver=True)


def switch_recovery(nodes, job, journal, target):
    pair = journal["material"]["files"]
    if target == MON and "recovery_known" in job:
        nodes[APP].apply_role("pin_recovery", previous_digest=sha(pair["application"]["recovery_known"]),
                              recovery_key=job["recovery_known"])
    if target == APP and "sender" in job:
        nodes[MON].apply_role("pin_recovery", previous_digest=sha(pair["monitoring"]["recovery_authorized"]),
                              recovery_key=job["sender"]["recovery_authorized"])


def verify(nodes, demo, settings, journal, bundle, node, before, names, data):
    from health import check
    ordered = [nodes[k] for k in manifest.ALL]
    backup = check(ordered, demo, data, settings["release_peer"], settings.get("enable_releases", False))
    facts = reconcile.snapshot(nodes, demo, manifest.build(), journal)
    reconcile.preserved(before, facts, [])
    reconcile.delivery(nodes, facts)
    if node == APP:
        require(recovery.export(nodes[APP], demo)["sum"] == bundle["sum"], "restored_files")
        recovery.check_probe(demo["domain"], bundle["probe"])
    else:
        require(facts[MON]["archives"] >= len(names), "restored_archives")
    return backup


def check_old_access(new, old):
    """Новый WireGuard и проверенный host key, но прежний ключ пользователя."""
    import subprocess
    require(public(new.keys["server"]) != public(old.keys["server"]), "old_vpn_identity")
    with new.connection(True) as tmp:
        (tmp / "identity").write_text(old.keys["ssh"])
        result = subprocess.run(["ssh", "-T", "-F", tmp / "ssh", new.name, "true"],
                                capture_output=True, timeout=20)
        require(result.returncode == 255 and b"Permission denied" in result.stderr, "old_access")
    require(new.status() == "ready", "new_access")


def unchanged_inputs(directory, state, files, digest, names, new):
    require(manifest.build() == files and local_digest(directory, state, new) == digest, "stale_inputs")
    if new.name == MON:
        require(recovery.archives(directory / "archives") == names, "stale_archives")


def local_digest(directory, state, new):
    paths = [directory / name for name in ("inventory.yml", "profile.yml", "access.yml", "install.yml", "replace.yml")]
    paths.extend([state / "install.json", state / "installed.json", *sorted(state.glob("access-*.json"))])
    if new.name in (DB, MON) and (directory / "heartbeat.url").exists():
        paths.append(directory / "heartbeat.url")
    if new.name == MON and (directory / "keep.archive").exists():
        paths.append(directory / "keep.archive")
    if not new.keys:
        paths.append(new.initial)
    if new.name in (APP, DB):
        paths.append(state / "recovery.json")
    require(not any(p.is_symlink() for p in paths), "replacement_link")
    return fingerprint([hashlib.sha256(p.read_bytes()).hexdigest() for p in paths])


def replace(directory, state, profile, target, hosts, configs, inventory, policy, files, plan_only, approve):
    with ExitStack() as stack:
        lock = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
        stack.callback(os.close, lock)
        try:
            fcntl.flock(lock, (fcntl.LOCK_SH if plan_only else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("operation_busy") from None
        journal = read_state(state / "install.json")
        require(journal.get("prepared") and journal.get("released"), "incomplete_install")
        proof = read_yaml(directory / "replace.yml")
        old_host, new_host = profile["nodes"][target], hosts[target]
        admission(proof, pin(old_host), pin(new_host), target)
        peers = permissions(policy, profile["nodes"], None)
        settings = read_yaml(directory / "install.yml")
        settings_valid(settings, policy["peers"])
        demo = inventory["all"]["vars"]["profiles"]["demo"]
        require(not demo["domain"].endswith("example.org"), "example_domain")
        old = Machine(target, old_host, configs[target], directory, state, peers, inventory)
        require(old.keys, "missing_old_identity")
        nodes = {k: Machine(k, h, configs[k], directory, state, peers, inventory) for k, h in hosts.items()}
        new = nodes[target]
        require(new_host["user"] not in ("ib_infra", "ib_plan", "ib_apply", "ib_release"), "initial_user")
        archive_dir = directory / "archives"
        names = recovery.archives(archive_dir) if target == MON else []
        if target == MON:
            keep = backup_tasks.protected(directory / "keep.archive")
            require(not keep or keep in names, "protected_point_missing")
        activated = journal.get("active", {}).get(target, {}).get("host") == new_host
        path = state / ("replace-" + fingerprint([target, new_host["host_key"]]) + ".json")
        require(not path.is_symlink(), "replacement_link")
        job = read_state(path) if path.exists() else {}
        restored = None
        if target == APP and restore_db.KEY.is_file() and not activated and not job:
            local = read_state(state / "recovery.json")
            mon = nodes[MON]
            require(mon.keys and local["host"] == old.revision, "foreign_recovery")
            recovery.validate(local, json.loads(local["history"]["current.json"]), installation=journal["id"])
            with tunnel(MON, mon.host, mon.keys):
                require(mon.status() == "ready", "MON-01:peer_access")
                restored = recovery.download(mon, restore_db.KEY, journal, old.revision, local)
        bundle = validate_target(target, proof, state, names, restored)
        source = nodes[APP] if target == DB else old
        require(not bundle or bundle["host"] == source.revision or
                (target == APP and activated and bundle["host"] == new.revision), "foreign_recovery")
        revision = fingerprint([journal["id"], target, old.revision, new.revision, proof, names,
                                journal["manifest"], inventory, bundle and bundle["sum"]])
        require(not job or job.get("revision") == revision, "different_replacement")
        done = job.get("done", False)
        require(job or not new.keys, "used_identity")
        digest = local_digest(directory, state, new)
        api = Promotion(settings["github_token"])
        nonce = "replace-" + revision[:32]
        gate = api.request(GATE)["value"]
        require(gate == OPEN or (job and gate == nonce and not done), "foreign_gate")
        require(not job or not job.get("closed") or job.get("committed") or gate == nonce, "gate_lost")
        guard(api, gate)
        restored_schema = json.loads(bundle["history"]["schema.json"]) if bundle else None
        data, _ = api.bundle(proof["version"], restored_schema=restored_schema)
        if target == DB:
            recovery.validate(bundle, data, installation=journal["id"])
            demo["db_volume"] = demo["project"] + "-restore-" + revision[:16]
        if target == APP:
            recovery.validate(bundle, data, installation=journal["id"])
            require({v[4][0] for v in socket.getaddrinfo(demo["domain"], 443)} == {new_host["address"]},
                    "dns_target")
        for name, machine in nodes.items():
            if machine.keys:
                stack.enter_context(tunnel(name, machine.host, machine.keys))
            if name != target:
                require(machine.keys and machine.status() == "ready", name + ":peer_access")
        status = new.inspect()
        if status == "initial" and not job.get("started"):
            sudo = "" if new_host["user"] == "root" else "sudo -n "
            new.ssh(False, sudo + "sh -ec " + shlex.quote(CLEAN_HOST))
        if status == "pending":
            new.verify()
        check_space(new.facts["free"], profile["peak_bytes"])
        require(status == "ready" or not job.get("started"), "access_lost")
        before = inspect_peers(nodes, target, demo)
        stamp = None
        encrypted = None
        if target == DB:
            require(before["release"] == data and before["schema"] == restored_schema, "different_release")
            proof = dict(proof, archive=restore_db.select_archive(proof, job, before["latest"]))
            if not job.get("restore_started"):
                restore_db.preflight(nodes, proof, job)
                restore_db.throttle(proof, int(time.time()), bundle.get("last_attempt_at"))
                encrypted = stack.enter_context(restore_db.archive(nodes[MON], proof["archive"],
                                                                 settings["recipient"]))
        else:
            stamp = dump_stamp(nodes[DB])
            require(before[DB]["volume"]["owner"] + "@" + before[DB]["volume"]["created"] ==
                    journal["volumes"][DB], "db_identity")
        if target == MON:
            current = inspect(nodes[APP], "cat /srv/imageboard/staging/state/current.json", "release_state")
            require(json.loads(current) == data, "different_release")
            expected = [sha(journal["material"]["files"]["database"]["authorized_keys"])]
            if job:
                expected.append(sha(job["receiver"]["authorized_keys"]))
            require(source_key(nodes[DB]) in expected, "receiver_changed")
        actions = [] if done else ([target, "DB-01:receiver_key"] if target == MON else [target])
        upgrade = None
        if target in (MON, DB):
            heartbeat = backup_tasks.endpoint(directory / "heartbeat.url")
            try:
                backup_tasks.check_survivor(nodes, target, demo, files)
            except Blocked as error:
                if done or str(error) not in ("DB-01:backup_source", "MON-01:backup_receiver"):
                    raise
                upgrade = DB if target == MON else MON
                actions.insert(0, upgrade + ":backup_protocol")
        vault_enabled = "send" in journal["material"]["files"]["application"]
        if not done and vault_enabled and target in (MON, APP):
            actions.append((APP if target == MON else MON) + ":pin_recovery")
        report = dict(mode="Replace", target=target, stage="replace", checked=list(nodes), changes=actions,
                      previous=pin(old_host), replacement=pin(new_host), version=data["version"],
                      endpoint=new_host["address"], archives=len(names), archive_loss=proof.get("archive_loss"),
                      resume=bool(job) and not done, revision=fingerprint(files),
                      fingerprint=fingerprint([revision, files, before, stamp, digest, status, gate, actions, upgrade]))
        if target == DB:
            report.update(archive=proof["archive"], incident_at=proof["incident_at"],
                          last_write_at=proof["last_write_at"], accept_loss_seconds=proof["accept_loss_seconds"],
                          last_attempt_at=proof["last_attempt_at"], volume=demo["db_volume"],
                          archives=1, **job.get("result", {}))
            if not done:
                report["changes"] = (["MON-01:backup_protocol"] if upgrade else []) + [
                    "APP-01:hold_api", "DB-01:restore", "MON-01:source_key", "APP-01:resume_api"]
        if plan_only:
            return dict(report, result="planned")

        def persist():
            save(path, lock, job)

        if not done:
            require(approve(report), "plan_not_approved")
        db_lock = stack.enter_context(reconcile.environment_lock(nodes[APP]) if target == DB else
                                      reconcile.environment_lock(nodes[DB], directory=True))
        if target == MON:
            stack.enter_context(reconcile.environment_lock(nodes[APP]))
        unchanged_inputs(directory, state, files, digest, names, new)
        require(inspect_peers(nodes, target, demo) == before, "stale_plan")
        if target != DB:
            require(dump_stamp(nodes[DB]) == stamp, "dump_changed")
        if not done and not job.get("committed"):
            if not job:
                if restored is not None:
                    # После согласия сохраняем ровно проверенную пару. Новая APP уже может заменить копию на MON.
                    save(state / "recovery.json", lock, restored)
                role = GROUP[target]
                job.update(revision=revision, certificate=rotate_leaf(journal["material"], role,
                                                                     new.config["ansible_host"]))
                if target == MON:
                    job["receiver"] = receiver_keys()
                    if vault_enabled:
                        job["recovery_known"] = f"[{new.config['ansible_host']}]:2223 {new.host['host_key']}\n"
                if target == APP and vault_enabled:
                    job["sender"] = sender_keys()
                if target == DB:
                    restore_db.prepare(job, journal, new, proof, before)
                persist()
            if gate == OPEN:
                set_gate(api, OPEN, nonce)
            else:
                guard(api, nonce)
            job["closed"] = True
            persist()
            if upgrade:
                nodes[upgrade].apply_role("backup_maintenance", heartbeat_url=heartbeat if upgrade == MON else "",
                                          defer_receiver=True)
            backup_tasks.check_survivor(nodes, target, demo, files)
            if target == DB:
                restore_db.hold(nodes, before, job)
            if status != "ready":
                new.change(status, lock, stack)
            check_old_access(new, old)
            install_node(new, journal, settings, job, persist, demo, profile["peak_bytes"], bundle,
                         archive_dir, names)
            require(db_lock.poll() is None, "DB-01:lock_lost")
            guard(api, nonce)
            switch_recovery(nodes, job, journal, target)
            if target == MON:
                switch_receiver(nodes, job, journal)
            elif target == DB:
                restore_db.recover(nodes, demo, data, proof, job, journal, settings, persist, encrypted, bundle["probe"],
                                   report, approve, db_lock, lambda: guard(api, nonce))
            else:
                volume = storage(new, demo["keys"])
                require(volume and volume.startswith(journal["id"] + "@"), "replaced_volume")
                journal["volumes"][APP] = volume
        else:
            check_old_access(new, old)

        if target == DB:
            backup = restore_db.finish(nodes, demo, data, settings, job, journal, proof, bundle["probe"], report)
        else:
            if target == APP and not done:
                from promotion import staging
                staging(new, settings)
            backup = verify(nodes, demo, settings, journal, bundle, target, before, names, data)
            require(dump_stamp(nodes[DB]) == stamp, "dump_changed")
        if not done:
            require(db_lock.poll() is None, "DB-01:lock_lost")
            if not job.get("committed"):
                guard(api, nonce)
                active_hosts = journal.setdefault("active", {})
                original = active_hosts.get(target, {}).get("old", old_host)
                active_hosts[target] = dict(old=original, host=new_host, previous=old_host)
                secret_files = journal["material"]["files"]
                secret_files[GROUP[target]].update(job["certificate"])
                if target == DB:
                    secret_files["monitoring"]["known_hosts"] = job["pin"]
                    journal["db_volume"] = demo["db_volume"]
                if target == APP and "sender" in job:
                    secret_files["application"].update({k: job["sender"][k] for k in ("send", "mac")})
                    secret_files["monitoring"]["recovery_authorized"] = job["sender"]["recovery_authorized"]
                if target == MON:
                    if "recovery_known" in job:
                        secret_files["application"]["recovery_known"] = job["recovery_known"]
                    secret_files["database"]["authorized_keys"] = job["receiver"]["authorized_keys"]
                    secret_files["monitoring"]["pull"] = job["receiver"]["pull"]
                save(state / "install.json", lock, journal)
                from actions import public_inputs
                save(state / "actions.json", lock, public_inputs(nodes))
                if target == APP:
                    save(state / "recovery.json", lock, recovery.bind(bundle, journal["id"], new.revision))
                job["committed"] = True
                persist()
            if api.request(GATE)["value"] == nonce:
                set_gate(api, nonce, OPEN)
            guard(api, OPEN)
            job["done"] = True
            persist()
        return dict(report, backup=backup, result="verified")
