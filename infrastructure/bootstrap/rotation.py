"""Смена одного входа с доверенного ПК. Секреты не входят в отчёт и описание плана."""
import hashlib
from pathlib import Path
import re
import secrets
import ssl
import tempfile

from control import fingerprint
import first_access as access
from inputs import read_yaml, require
import manifest
from manifest import APP, DB
import material
from operations import save
from install import inspect
from promotion import docker_config, settings_valid
import bundle
import reconcile
import recovery
from replace import read_state


TARGETS = {"postgres-api": [DB, APP], "postgres-tls": [DB, APP], "registry": [APP], "staging": [APP]}


def validate(request):
    require(isinstance(request, dict) and request.keys() in ({"id", "target"}, {"id", "target", "compromised"})
            and isinstance(request["id"], str) and re.fullmatch("[a-f0-9]{32}", request["id"])
            and isinstance(request["target"], str) and request["target"] in TARGETS and type(request.get("compromised", False)) is bool
            and (not request.get("compromised") or request["target"] == "staging"), "rotation_input")


def intent(request, settings):
    validate(request)
    names = {"registry": ("ghcr_user", "ghcr_token"), "staging": ("release_peer", "release_ssh")}
    return fingerprint([request, [settings[k] for k in names.get(request["target"], ())]])


def steps(kind, compromised=False):
    if kind == "postgres-api":
        return ["prepare", "activate", "verify", "retire", "confirm"]
    if kind == "staging":
        return (["revoke"] if compromised else []) + ["prepare", "probe", "activate", "confirm"]
    return ["activate", "confirm"]


def advance(job, perform, persist):
    sequence = steps(job["kind"], job.get("compromised", False))
    require(job["done"] == sequence[:len(job["done"])], "rotation_journal")
    for step in sequence[len(job["done"]):]:
        perform(step)
        job["done"].append(step)
        persist()


def check_job(job, key, identity, kind, compromised):
    require(job.get("id") == key and job.get("identity") == identity and job.get("kind") == kind
            and job.get("compromised") is compromised, "different_rotation")


def credentials(files):
    previous = files["application"]["api.env"].splitlines()
    require(len(previous) in (1, 2) and re.fullmatch("PGPASSWORD=[a-f0-9]{64}", previous[0])
            and previous[1:] in ([], ["PGUSER=imageboard_api_b"]), "api_credentials")
    old = "imageboard_api_b" if len(previous) == 2 else "imageboard_api"
    new = "imageboard_api" if len(previous) == 2 else "imageboard_api_b"
    password = secrets.token_hex(32)
    rows = files["database"]["roles.env"].splitlines()
    line = old + "=" + previous[0].split("=")[1]
    require(rows.count(line) == 1 and not any(r.startswith(new + "=") for r in rows), "api_drift")
    rows[rows.index(line)] = new + "=" + password
    return {"api.env": "PGPASSWORD=" + password + "\n" + ("PGUSER=" + new + "\n" if new.endswith("_b") else ""),
            "roles.env": "\n".join(rows) + "\n", "old": old, "new": new}


def prepare(kind, journal, db, settings):
    source = journal["material"]

    def previous(group, *names):
        return {name: hashlib.sha256(source["files"][group][name].encode()).hexdigest() for name in names}
    if kind == "postgres-api":
        return dict(credentials(source["files"]), api_before=previous("application", "api.env"),
                    db_before=previous("database", "roles.env"))
    if kind == "postgres-tls":
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "postgres.key").write_text(source["issuers"]["postgres"])
            (directory / "postgres.crt").write_text(source["files"]["application"]["pg-ca.pem"])
            key, cert = material.certificate(directory, "server", db.config["ansible_host"], "postgres")
        return {"server.key": key, "server.crt": cert, "before": previous("database", "server.key", "server.crt")}
    if kind == "registry":
        return {"auth": docker_config(settings)}
    return {"peer": settings["release_peer"], "ssh": settings["release_ssh"]}


def probe(app, directory, request, settings, trial):
    # Отдельный адрес источника и таблица маршрутов внутри одноразового контейнера.
    private = directory / "keys" / ("release-" + request["id"])
    wireguard = private.with_suffix(".wg")
    require(all(p.is_file() and not p.is_symlink() for p in (private, wireguard)), "rotation_private")
    require(access.public(wireguard.read_text().strip()) == settings["release_peer"], "rotation_peer")
    address = access.VPN[APP]
    host = dict(address=address, host_key=app.host["host_key"], user="ib_release")
    source = "10.20.0.4" if trial else "10.20.0.3"
    access.cmd("ip", "link", "add", "newrelease", "type", "wireguard")
    try:
        access.cmd("wg", "set", "newrelease", "private-key", wireguard, "peer", access.public(app.keys["server"]),
                   "endpoint", app.host["address"] + ":51820", "allowed-ips", address + "/32")
        access.cmd("ip", "address", "add", source + "/32", "dev", "newrelease")
        access.cmd("ip", "link", "set", "newrelease", "up")
        access.cmd("ip", "rule", "add", "from", source, "table", "160")
        try:
            access.cmd("ip", "route", "add", address + "/32", "dev", "newrelease", "table", "160")
            with access.ssh_config(host, private.read_bytes()) as root:
                require(access.cmd("ssh", "-T", "-F", root / "ssh", "-b", source, APP, "imageboard-check",
                                   reason="rotation_probe") == b"imageboard staging", "rotation_probe")
        finally:
            access.cmd("ip", "rule", "del", "from", source, "table", "160")
    finally:
        access.cmd("ip", "link", "del", "newrelease")


def delivery(nodes, demo, settings, directory, request, job, step):
    kind, values = job["kind"], job["data"]
    app, db = nodes[APP], nodes[DB]

    def apply(node, action, payload):
        node.apply_role("rotate_input", rotation_kind=kind, rotation_step=action, rotation_data=payload)

    if kind == "postgres-api":
        api = {"api.env": values["api.env"], "before": values["api_before"]}
        roles = {k: values[k] for k in ("old", "new", "roles.env")}
        roles["before"] = values["db_before"]
        if step in ("preflight", "prepare"):
            apply(app, "preflight", api)
        if step == "activate":
            apply(app, step, api)
            return
        if step in ("verify", "retire", "confirm"):
            from health import api_probe
            apply(app, "verify", api)
            api_probe(app, demo["api_port"], "ready")
        apply(db, step, roles)
    elif kind == "postgres-tls":
        if step in ("activate", "preflight"):
            apply(db, step, values)
        else:
            expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert(values["server.crt"])).hexdigest()
            apply(app, step, {"digest": expected})
    elif kind == "registry":
        apply(app, step, values)
    elif step in ("probe", "confirm"):
        if step == "probe" and job.get("done", [])[-1:] == ["prepare"]:
            apply(app, "prepare", values)
        probe(app, directory, request, settings, step == "probe")
    else:
        apply(app, step, values)


def retry_target(job):
    if job and job["kind"] == "postgres-api" and job["done"] == ["prepare"]:
        return APP
    if job and job["kind"] == "postgres-tls" and not job["done"]:
        return DB
    return None


def rotate(machines, directory, state, lock, files, plan_only, approve):
    nodes = {m.name: m for m in machines}
    app = nodes[APP]
    demo = app.inventory["all"]["vars"]["profiles"]["demo"]
    request = read_yaml(directory / "rotation.yml")
    validate(request)
    settings = read_yaml(directory / "install.yml")
    settings_valid(settings, read_yaml(directory / "access.yml")["peers"])
    kind, key = request["target"], request["id"]
    require(settings.get("enable_releases") and (kind != "registry" or "ghcr_token" in settings), "rotation_profile")
    require(settings["release_peer"] not in (access.public(app.keys["server"]), access.public(app.keys["client"])),
            "shared_operator_peer")
    journal = read_state(state / "install.json")
    require(journal.get("released") and journal.get("prepared"), "incomplete_install")
    identity = fingerprint([journal["id"], intent(request, settings), [m.revision for m in machines]])
    pending = state / "rotation.json"
    require(not pending.is_symlink(), "rotation_journal")
    job = read_state(pending) if pending.exists() else None
    if job:
        check_job(job, key, identity, kind, request.get("compromised", False))
    completed = journal.setdefault("rotations", {})
    if key in completed:
        require(completed[key] == identity, "rotation_replay")
        if not job:
            return dict(mode="Reconcile", stage="rotation", result="verified", changes=[], target=kind)
    retry = retry_target(job)

    def snapshot():
        def reader(machine, profile):
            target = ("api" if retry == APP else "database") if machine.name == retry else None
            return reconcile.observe(machine, profile, target)
        return reconcile.snapshot(nodes, demo, files, journal, reader, retry_api=retry == APP)

    if retry and job["done"]:
        require(inspect(app, "cat /etc/imageboard-release/rotation", "rotation_guard") == job["session"],
                "rotation_session")
    facts = snapshot()
    require("preview" not in facts[APP], "preview_in_progress")
    command = facts[APP]["units"]["delivery"]
    require(command["live"] and not command["pending"] and
            command["digest"] == bundle.revision(bundle.payload(manifest.ROOT)),
            "update_release_files")
    profile = reconcile.profile_revision(state, nodes)
    digest = fingerprint([identity, files, facts, profile, job and job["done"]])
    report = dict(mode="Reconcile", stage="rotation", target=kind, fingerprint=digest,
                  changes=TARGETS[kind], steps=steps(kind, request.get("compromised", False)), resume=bool(job))
    if plan_only:
        return dict(report, result="planned")
    require(approve(report), "rotation_denied")
    with reconcile.environment_lock(app, rotation=job and job["session"]) as guard:
        require(manifest.build() == files and profile == reconcile.profile_revision(state, nodes)
                and read_yaml(directory / "rotation.yml") == request
                and read_yaml(directory / "install.yml") == settings
                and snapshot() == facts, "stale_plan")
        if not job:
            job = dict(id=key, identity=identity, kind=kind, compromised=request.get("compromised", False),
                       data=prepare(kind, journal, nodes[DB], settings), done=[], session=secrets.token_hex(16),
                       history=facts[APP]["history"], volume=facts[APP]["volume"]["resource"])
            if kind != "staging":
                delivery(nodes, demo, settings, directory, request, job, "probe" if kind == "registry" else "preflight")
            save(pending, lock, job)
        require(facts[APP]["history"] == job["history"] and facts[APP]["volume"]["resource"] == job["volume"],
                "rotation_release")

        def fence(step):
            app.apply_role("rotate_input", rotation_kind="fence", rotation_step=step, rotation_data={"id": job["session"]})

        def perform(step):
            require(guard.poll() is None, "APP-01:lock_lost")
            delivery(nodes, demo, settings, directory, request, job, step)

        fence("begin")
        if job["done"][-1:] == ["confirm"]:
            perform("confirm")
        else:
            advance(job, perform, lambda: save(pending, lock, job))
        require(guard.poll() is None, "APP-01:lock_lost")
        after = reconcile.snapshot(nodes, demo, files, journal)
        for node in nodes:
            require(facts[node]["owner"] == after[node]["owner"], "rotation_owner")
            for service, value in facts[node]["services"].items():
                if node == DB and retry == DB and service == "database":
                    require(value[0] == after[node]["services"][service][0], "db_changed")
                elif not (node == APP and kind == "postgres-api" and service == "api"):
                    require(value == after[node]["services"][service], "unplanned_restart")
        require(all(facts[APP][k] == after[APP][k] for k in ("events", "history"))
                and job["volume"] == after[APP]["volume"]["resource"], "rotation_release")
        recovery.capture(state, lock, app, demo, db=nodes[DB], installation=journal["id"])
        for group, names in {"application": ("api.env",), "database": ("roles.env", "server.crt", "server.key")}.items():
            for name in names:
                if name in job["data"]:
                    journal["material"]["files"][group][name] = job["data"][name]
        completed[key] = identity
        save(state / "install.json", lock, journal)
        fence("end")
        pending.unlink()
    return dict(report, result="verified")
