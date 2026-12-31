"""Единая точка входа для проверенного Linux-образа Ansible."""
import argparse
import json
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ansible"))
sys.path.append(str(HERE.parents[1] / "scripts/release"))

from control import fingerprint
from disk import check_space
from first_access import configure
from inputs import ANSIBLE, identity, inputs, read_yaml, require
import manifest
from operations import Blocked, Step, execute
from preflight import external_checks, probe

INPUT = Path("/input")
STATE = INPUT / "state"


def inspect_hosts(profile, hosts, configs, domain, mode):
    if domain == "example.org" or domain.endswith(".example.org"):
        raise Blocked("example_domain")
    keys = {name: identity(INPUT / "keys" / host["key"]) for name, host in hosts.items()}
    external_checks(domain, mode)
    observations = {}
    for name, host in hosts.items():
        key, public = keys[name]
        facts = probe(name, host, configs[name], key)
        try:
            check_space(facts["free"], profile["peak_bytes"])
        except ValueError:
            raise Blocked(f"{name}:disk_reserve") from None
        observations[name] = {"address": facts["address"], "docker": facts["docker"],
                              "identity": public, "telemetry": facts["telemetry"]}
    return observations


def plan_steps(mode, node, observations, files):
    # До подключения соответствующих ролей отсутствие проверки явно видно в плане.
    steps = []
    for name, facts in observations.items():
        if mode == "Replace" and name != node:
            continue
        for field in ("address", "docker"):
            status = "ready" if facts[field] else "missing"
            steps.append(Step(f"{name}/{field}", lambda status=status: status))
        if name == manifest.DB:
            config = "stop_ib-telemetry"
            status = {"running": "missing", "stopped": "ready"}.get(facts["telemetry"], "unknown")
        else:
            config = manifest.TELEMETRY[name]
            expected = files[f"infrastructure/monitoring/{config}"]["sha256"]
            status = "ready" if facts["telemetry"] == expected else "missing"
        steps.append(Step(f"{name}/{config}", lambda status=status: status))
    pending = {
        "Install": ["access", "secrets", "github_permissions", "dns", "release", "health"],
        "Reconcile": ["ownership", "configuration", "health"],
        "Replace": ["isolation", "recovery", "switch", "health"],
    }
    for name in pending[mode]:
        steps.append(Step(name, lambda: "unknown"))
    return steps


def confirm_reconcile(report):
    print(json.dumps(report, sort_keys=True), flush=True)
    prompt = "Для применения указанных изменений введите первые 12 символов отпечатка: "
    return input(prompt).strip() == report["fingerprint"][:12]


def confirm_access(report):
    print(json.dumps(report, sort_keys=True), flush=True)
    print("Сверьте план, консоль и версию перед изменением узлов и закрытием первичного SSH.")
    return input("Введите первые 12 символов отпечатка плана: ").strip() == report["fingerprint"][:12]


def run(profile: dict, mode: str, node: str | None, plan_only: bool, *, example=False, trust=None) -> dict:
    if trust != "rotate" and not example:
        require(not (STATE / "rotation.json").exists(), "rotation_pending")
    if trust:
        require(mode == "Reconcile" and not example and trust in ("register", "retire", "rotate", "retry", "backup")
                and ((INPUT / "access.yml").is_file() or
                     (trust in ("backup", "retry") and (STATE / "adoption.json").is_file())), "operator_required")
    if example and not plan_only:
        raise Blocked("example_read_only")
    inventory = read_yaml((ANSIBLE if example else INPUT) / "inventory.yml")
    policy = None
    if not example and (INPUT / "access.yml").exists():
        from replace import resolve
        profile, policy = resolve(profile, INPUT, STATE, node)
        if (STATE / "install.json").is_file():
            from replace import read_state
            active_db = read_state(STATE / "install.json").get("db_volume")
            if active_db and node != manifest.DB:
                inventory["all"]["vars"]["profiles"]["demo"]["db_volume"] = active_db
    hosts, configs = inputs(profile, inventory, mode, node)
    for binary in ("ansible-playbook", "ssh", "ssh-keygen"):
        if not shutil.which(binary):
            raise Blocked("local_dependencies")
    files = manifest.build()
    installed = None if example else manifest.read_installed(STATE / "installed.json")
    diff = [] if installed is None else manifest.compare(installed, files)
    summary = [{"file": item["file"], "action": item["action"],
                "unit": (item["after"] or item["before"])["unit"],
                "nodes": (item["after"] or item["before"])["nodes"]} for item in diff]
    demo = inventory["all"]["vars"]["profiles"]["demo"]
    configs[manifest.DB] = {**configs[manifest.DB], "project": demo["project"]}
    domain = demo["domain"]
    facts = {}
    if not example and mode == "Replace" and (node in (manifest.APP, manifest.MON) or
                                             (INPUT / "install.yml").exists()):
        from replace import replace
        require(policy, "replacement_access")
        return replace(INPUT, STATE, profile, node, hosts, configs, inventory, policy, files,
                       plan_only, confirm_reconcile)
    if not example and mode == "Reconcile" and not (INPUT / "access.yml").exists() and all(
            h["user"] == "ib_infra" for h in hosts.values()):
        from reconcile import legacy
        return legacy(INPUT, STATE, hosts, configs, inventory, profile, files, plan_only,
                      confirm_reconcile, installed, backup=trust)
    if not example and (INPUT / "access.yml").exists():
        if domain == "example.org" or domain.endswith(".example.org"):
            raise Blocked("example_domain")
        complete = selection = None
        approve_access = confirm_access
        if mode == "Install" and (INPUT / "install.yml").exists():
            from install import install
            from promotion import Promotion, settings_valid
            settings = read_yaml(INPUT / "install.yml")
            settings_valid(settings, read_yaml(INPUT / "access.yml")["peers"])
            from backup_tasks import endpoint
            heartbeat = endpoint(INPUT / "heartbeat.url")
            api = Promotion(settings["github_token"])
            try:
                main = api.preflight(domain, hosts[manifest.APP]["address"])
            except (OSError, KeyError, ValueError):
                raise Blocked("github_or_dns_preflight") from None

            journal = STATE / "install.json"
            require(not journal.is_symlink(), "install_state")
            try:
                package = None if journal.exists() else api.bundle(str(profile["release"]))
                saved = json.loads(journal.read_text()) if package is None else None
                data = saved["manifest"] if saved is not None else package[0]
                if package is not None and package[1] is not None:
                    require(data["control"] == main, "approved_main_changed")
                selection = dict(version=data["version"], sha=data["sha"], main=main,
                                 digest=fingerprint(data), peer=settings["release_peer"],
                                 ssh=settings["release_ssh"], recipient=settings["recipient"],
                                 staging=settings.get("enable_releases", False))
                if heartbeat:
                    selection["heartbeat"] = fingerprint(heartbeat)
                if not str(profile["release"]).startswith("v") and "build" in data:
                    selection["build"] = data["build"]
                if saved and not saved.get("released") and saved.get("failed_attempt") and (
                        saved["failed_attempt"] != saved.get("rerun_requested")):
                    selection["retry"] = dict(run=saved["dispatch"], attempt=saved["failed_attempt"])
            except (OSError, KeyError, ValueError):
                raise Blocked("release_manifest") from None

            def approve_access(report):
                if not confirm_access(report):
                    return False
                if package is not None and package[1] is not None:
                    require(api.bundle(str(profile["release"])) == package, "stale_install_build")
                return True

            def complete(lock, machines, report):
                return install(STATE, lock, machines, profile, report, settings, api, main, files, package,
                               heartbeat=heartbeat)
        if mode == "Reconcile":
            from reconcile import reconcile

            def complete(lock, machines, report):
                if trust in ("retry", "backup"):
                    from backup_tasks import maintain
                    return maintain(machines, STATE, files, installed, plan_only, confirm_reconcile, trust, lock)
                if trust == "rotate":
                    from rotation import rotate
                    return rotate(machines, INPUT, STATE, lock, files, plan_only, confirm_reconcile)
                if trust:
                    from actions import register
                    return register(machines, STATE, lock, files, installed, plan_only, confirm_reconcile,
                                    retire=trust == "retire")
                return reconcile(machines, STATE, files, plan_only, confirm_reconcile, installed, lock)
        return configure(INPUT, STATE, hosts, configs, inventory, mode, node, profile,
                         fingerprint(files), plan_only, approve_access, facts, complete, selection, policy)
    elif not example:
        facts = inspect_hosts(profile, hosts, configs, domain, mode)
    code = fingerprint(files)
    operation = fingerprint({"mode": mode, "node": node, "revision": code,
                             "profile": profile, "inventory": inventory,
                             "identities": {k: v["identity"] for k, v in facts.items()}})
    steps = plan_steps(mode, node, facts, files)
    if installed is None and mode != "Install":
        steps.append(Step("installed_manifest", lambda: "unknown"))
    if any(item["review"] for item in diff):
        steps.append(Step("review_removed_or_reassigned", lambda: "unknown"))
    if example:
        steps += [Step(name, lambda: "unknown") for name in ("ssh", "disk", "github", "ghcr")]
    report = execute(Path("/tmp") if example else STATE, operation, steps, plan_only)
    digest = fingerprint({"operation": operation, "facts": facts, "installed": installed,
                          "changes": report["changes"],
                          "unknown": report["unknown"]})
    return {"mode": mode, "target": node or "demo", "stage": "preflight",
            "revision": code, "fingerprint": digest, "inputs": summary,
            "input_count": len(files), "checked": list(facts), **report}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("environment", choices=["demo"])
    parser.add_argument("mode", choices=["install", "reconcile", "replace"])
    parser.add_argument("--node", choices=["APP-01", "DB-01", "MON-01"])
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--example", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--retry-backup", dest="trust", action="store_const", const="retry")
    group.add_argument("--backup-maintenance", dest="trust", action="store_const", const="backup")
    group.add_argument("--rotate", dest="trust", action="store_const", const="rotate")
    group.add_argument("--register-actions", dest="trust", action="store_const", const="register")
    group.add_argument("--retire-controller", dest="trust", action="store_const", const="retire")
    args = parser.parse_args()
    mode = args.mode.capitalize()
    try:
        path = HERE / "profile.example.yml" if args.example else INPUT / "profile.yml"
        report = run(read_yaml(path), mode, args.node, args.plan_only, example=args.example, trust=args.trust)
    except Exception as exc:
        # Не отдавать в логи содержимое YAML, команды, stderr или ключи.
        report = {"mode": mode, "target": args.node or args.environment, "stage": "preflight",
                  "result": "blocked", "reason": str(exc) if isinstance(exc, Blocked) else "input_or_io"}
    print(json.dumps(report, sort_keys=True))
    return 2 if report["result"] == "blocked" or (
        not args.plan_only and report["result"] == "partial") else 0


if __name__ == "__main__":
    sys.exit(main())
