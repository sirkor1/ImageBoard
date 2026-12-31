"""Install. Запись настроек только через роли Ansible. Установка ограничена demo."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import secrets
import shlex
import tempfile

from control import fingerprint
from first_access import cmd, public
from inputs import require
import manifest
import material
from operations import Blocked, save


def check_storage(expected, found):
    require(expected == found, "volume_identity")
    return found is None


def inspect(node, script, reason, timeout=90):
    with node.connection(True) as root:
        return cmd("ssh", "-T", "-F", root / "ssh", node.name,
                   "sudo -k -S -p '' sh -ec " + shlex.quote(script),
                   data=(node.keys["password"] + "\n").encode(),
                   reason=node.name + ":" + reason, timeout=timeout).decode()


def storage(node, volume):
    return inspect(node, f"""
if command -v docker >/dev/null; then
    names=$(docker volume ls -q)
    if printf '%s\\n' "$names" | grep -Fxq {volume}; then
        docker volume inspect -f '{{{{index .Labels "ib.install"}}}}@{{{{.CreatedAt}}}}' {volume}
        exit
    fi
fi
test ! -e /var/lib/docker/volumes/{volume}
""", "volume_probe") or None


CLEAN_HOST = """
test ! -e /srv/imageboard/staging
test ! -L /srv/imageboard/staging
test ! -e /var/lib/postgresql
test ! -e /var/lib/imageboard-backup
if command -v docker >/dev/null; then
    volumes=$(docker volume ls -q)
    containers=$(docker ps -aq)
    test -z "$volumes$containers"
else
    test ! -e /var/lib/docker
fi
"""


def check_clean(nodes):
    for node in nodes:
        inspect(node, CLEAN_HOST, "occupied")


def parallel(nodes, task):
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(task, nodes))


def provision(nodes, journal, persist, demo, settings, peak, heartbeat=""):
    volumes = {manifest.APP: demo["keys"], manifest.DB: demo["db_volume"]}
    initial = {}
    for node in nodes:
        if node.name in volumes:
            seen = storage(node, volumes[node.name])
            expected = journal["volumes"].get(node.name)
            if seen and not expected and seen.startswith(journal["id"] + "@"):
                # Обрыв между созданием помеченного тома и записью результата.
                expected = seen
            initial[node.name] = check_storage(expected, seen)
    if journal.get("prepared"):
        return
    with tempfile.TemporaryDirectory() as tmp:
        material.unpack(journal["material"], Path(tmp))
        options = dict(install_id=journal["id"], secret_source=tmp, peak_bytes=peak,
                       secret_revision=journal["id"], telegram_chat=settings["telegram_chat"],
                       acme_email=settings["acme_email"])
        parallel(nodes, lambda m: m.apply_role("bootstrap", **options))
        parallel(nodes, lambda m: m.apply_role("install", initial_volume=initial.get(m.name, False),
                                               heartbeat_url=heartbeat if m.name == manifest.MON else "", **options))
    for node in nodes:
        if node.name in volumes:
            value = storage(node, volumes[node.name])
            require(value and value.startswith(journal["id"] + "@"), node.name + ":volume_identity")
            journal["volumes"][node.name] = value
    journal["prepared"] = True
    persist()


def pack(directory, journal):
    import tarfile
    def readonly(info):
        info.mode = 0o644
        return info

    dest = directory / "install.tar"
    (directory / "manifest.json").write_text(json.dumps(journal["manifest"]))
    (directory / "main.json").write_text(json.dumps(journal["main"]))
    with tarfile.open(dest, "w") as archive:
        for folder, files in (
            ("scripts/release", "deploy.py preview.py traffic.py schema.py images.py candidate.py postgres.py stand.py "
                                "reports.py identity.py publish.py"),
            ("infrastructure/release", "app.yml postgres-ca.yml preview.yml migrator.yml migrator-ca.yml migrations.json"),
        ):
            for name in files.split():
                path = Path(folder) / name
                archive.add(manifest.ROOT / path, str(path), filter=readonly)
        archive.add(directory / "manifest.json", "candidate/manifest.json", filter=readonly)
        archive.add(directory / "main.json", "main.json", filter=readonly)
    return str(dest)


def reserve(api, journal, persist):
    # Совпадение SHA без квитанции успешного создания ветки не доказывает владение.
    confirmed = journal.get("reserved") is True
    api.reserve_install(journal["manifest"], retry=confirmed)
    if not confirmed:
        journal["reserved"] = True
        persist()


def release(app, settings, journal, promotion, persist, **options_retry):
    from datetime import datetime, timedelta, timezone
    from promotion import docker_config
    options = dict(install_id=journal["request"], release_peer=settings["release_peer"])
    with tempfile.TemporaryDirectory() as tmp:
        try:
            expiry = datetime.now(timezone.utc) + timedelta(minutes=45)
            app.apply_role("stage_release", **options, bundle=pack(Path(tmp), journal),
                           expires=expiry.strftime("%Y%m%d%H%M%SZ"), release_ssh=settings["release_ssh"],
                           registry_config=docker_config(settings))
            return promotion.dispatch(app, journal, persist, **options_retry)
        finally:
            app.apply_role("close_release", **options)


def install(state, lock, nodes, profile, report, settings, api, main, files, package, *, heartbeat=""):
    nodes = sorted(nodes, key=lambda n: manifest.ALL.index(n.name))
    app, db, mon = nodes
    demo = app.inventory["all"]["vars"]["profiles"]["demo"]
    require(settings["release_peer"] not in (public(app.keys["client"]), public(app.keys["server"])),
            "shared_operator_peer")
    identity = fingerprint([profile, app.inventory, [n.revision for n in nodes], report["revision"],
                            {k: v for k, v in settings.items() if not k.endswith("_token")}])
    if heartbeat:
        identity = fingerprint([identity, heartbeat])
    path = state / "install.json"
    require(not path.is_symlink(), "install_state")

    def persist():
        save(path, lock, journal)

    if not path.exists():
        check_clean(nodes)
        require(package is not None, "lost_install_state")
        data, notes = package
        journal = {"identity": identity, "id": secrets.token_hex(16), "manifest": data,
                   "notes": notes, "main": main, "volumes": {},
                   "material": material.generate(nodes, demo, settings)}
        journal["request"] = fingerprint([identity, journal["id"], data, main])
        persist()
    else:
        journal = json.loads(path.read_text())
        require(journal["identity"] == identity, "different_install_use_reconcile")
        require(journal["request"] == fingerprint([identity, journal["id"], journal["manifest"], journal["main"]]),
                "install_manifest_changed")
    if journal["notes"] is not None and not journal.get("released"):
        require(journal["main"] == main, "approved_main_changed")
        reserve(api, journal, persist)
    provision(nodes, journal, persist, demo, settings, profile["peak_bytes"], heartbeat)
    result = {**report, "access": "verified", "stage": "release",
              "version": journal["manifest"]["version"]}
    if not journal.get("released"):
        require(journal["main"] == main, "approved_main_changed")
        retry = report.get("retry")
        if retry:
            require(retry == {"run": journal["dispatch"], "attempt": journal["failed_attempt"]}, "stale_retry")
        if not release(app, settings, journal, api, persist, **({"retry": retry["attempt"]} if retry else {})):
            return {**result, "result": "partial", "github": "pending", "run": journal["dispatch"]}
        journal["released"] = True
        persist()
    from health import check
    if "enable_releases" in settings and not journal.get("staging_configured"):
        from promotion import staging
        from reconcile import environment_lock
        with environment_lock(app):
            staging(app, settings)
        journal["staging_configured"] = True
        persist()
    backup = check(nodes, demo, journal["manifest"], settings["release_peer"], settings.get("enable_releases", False))
    if journal["notes"] is not None and not journal.get("published"):
        from publish import publish
        proof = inspect(app, "cat /srv/imageboard/staging/state/installation.json", "release_proof")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "manifest.json").write_text(json.dumps(journal["manifest"], indent=2))
            (folder / "verification.json").write_text(proof)
            (folder / "notes.md").write_text(journal["notes"])
            api.check_publish(journal["manifest"])
            publish(api, folder)
        journal["published"] = True
        persist()
    if not (state / "installed.json").exists():
        from actions import public_inputs
        save(state / "actions.json", lock, public_inputs({m.name: m for m in nodes}))
        save(state / "installed.json", lock, files)
    from recovery import capture
    from reconcile import environment_lock
    with environment_lock(app):
        capture(state, lock, app, demo, journal["manifest"], db=db, installation=journal["id"])
    return {**result, "stage": "health", "result": "verified", "unknown": [],
            "run": journal["dispatch"], "backup": backup, "recovery": "not_rehearsed"}
