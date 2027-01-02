"""Общий расчёт Reconcile. Изменение SHA само по себе не даёт права на запись."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import select
import shlex
import subprocess

from jinja2 import Environment, StrictUndefined

from control import fingerprint, revision
from inputs import ANSIBLE, read_yaml, require
from install import inspect
from manifest import APP, DB, MON, PANELS, ROOT, TELEMETRY, build
from operations import Blocked
import signals
import bundle

# Порядок зависимостей. На DB автоматический возврат пересылки запрещён.
MON_FILES = {"rules": "rules.yml", **{unit: "grafana/" + Path(path).name for unit, (path, _) in PANELS.items()}}
MON_PATHS = {"infrastructure/monitoring/" + path: unit for unit, path in MON_FILES.items()}
TARGETS = ((DB, "forward", "ib-telemetry"), (MON, "collector", "collector"),
           (MON, "rules", "prometheus"), *((MON, unit, "grafana") for unit in PANELS),
           (APP, "agent", "ib-telemetry"), (APP, "nginx", "nginx"))


def verify_volume(volume, name, service, path, expected, *, paired=False):
    require(volume["name"] == name and volume["consumer"] == service and volume["number"] == (2 if paired else 1)
            and volume["destination"] == path and volume["writable"] and volume["populated"]
            and volume["created"] and (not volume["owner"] if expected is None else
            volume["owner"] + "@" + volume["created"] == expected), "volume_ownership")


def build_plan(desired, facts, inputs, secrets):
    require("preview" not in facts[APP], "preview_in_progress")
    require(not any(row.get("held") for host in facts.values() for row in host["units"].values())
            or inputs.get("release"), "pending_release_configuration")
    changes = []
    if "delivery" in desired[APP]:
        current = facts[APP]["units"]["delivery"]
        target = revision(desired[APP]["delivery"])
        if current["digest"] != target or current["pending"] or not current["live"]:
            changes.append(dict(node=APP, unit="delivery", service="release-files", label="",
                                action="verify" if current["pending"] and current["digest"] == target else "install",
                                before=current["digest"], after=target, resume=current["pending"]))
    for node, unit, service in TARGETS:
        if node == DB:
            if facts[node]["forwarding"]:
                changes.append(dict(node=node, unit=unit, action="stop", service=service))
            continue
        if unit in MON_FILES and unit not in desired[node]:
            continue
        item = facts[node]["units"][unit]
        content = desired[node][unit]
        digest = revision(content)
        label = revision(content, secrets[node]) if unit != "nginx" else ""
        labels = {label}
        if unit != "nginx":
            labels.add(revision(content.replace("\n", "\r\n"), secrets[node]))
        if unit in MON_FILES:
            # При первом переходе сохраняем метку от роли Install, пока файл и загруженные правила совпадают.
            label = (item["label"] if item["digest"] == digest else digest) if unit == "rules" else ""
            labels = {label}
        if item["digest"] != digest or item["label"] not in labels or item["pending"] or not item["live"]:
            action = "reload" if unit == "nginx" or service == "grafana" else "recreate"
            if unit != "nginx" and item["pending"] and item["live"] and item["digest"] == digest and item["label"] == label:
                action = "verify"
            changes.append(dict(node=node, unit=unit, action=action, service=service, before=item["digest"],
                                after=digest, label=label, resume=item["pending"]))
    return {"changes": changes, "fingerprint": fingerprint([inputs, facts, desired, changes, secrets])}


def operator_route(path):
    if any(key in path for key in ("backup", "dump", "receiver", "timer", "recovery")):
        return "backup"
    if any(key in path for key in ("network", "access", "wireguard")):
        return "network"
    if "database" in path:
        return "database"
    if "application" in path:
        return "application"
    return "monitoring"


def consumers(demo, nodes, files):
    """Ревизии после рендеринга. Приватные подстановки сверяются только на MON."""
    folder = ROOT / "infrastructure/monitoring"
    host = read_yaml(folder / "host.yml")["services"]
    common = {"host.yml": files["infrastructure/monitoring/host.yml"]["sha256"]}
    for unit in ("node", "containers"):
        common[unit] = revision(host[unit]["image"])
    result = {name: dict(common) for name in nodes}
    receiver = result[MON]
    for name in ("compose.yml", "loki.yml", "blackbox.yml", *MON_FILES.values(), "grafana/provisioning/dashboards/provider.yml",
                 "grafana/provisioning/datasources/sources.yml"):
        receiver[Path(name).name] = files["infrastructure/monitoring/" + name]["sha256"]
    for service, cfg in read_yaml(folder / "compose.yml")["services"].items():
        receiver[service] = revision(cfg["image"])
    env = Environment(undefined=StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    env.filters["to_json"] = json.dumps
    template = env.from_string((folder / "prometheus.yml.j2").read_text())
    receiver["prometheus.yml"] = revision(template.render(profile=demo, app_ip=nodes[APP].config["ansible_host"],
                                                          db_ip=nodes[DB].config["ansible_host"]))
    template = env.from_string((folder / "grafana/alerts.yml.j2").read_text())
    receiver["alerts.yml"] = revision(template.render(telegram_token="__bot__", telegram_chat="__chat__"))
    timer = "infrastructure/ansible/roles/backup/files/imageboard-backup.timer"
    receiver["timer"] = files[timer]["sha256"]
    return result


def check_consumers(name, expected, actual):
    for key in sorted(expected.keys() | actual.keys()):
        require(actual.get(key) == expected.get(key), name + ":operator_" + operator_route(key) + ":" +
                (key if key in expected else "unknown"))
    return actual


def desired_files(demo, nodes, files):
    desired = {APP: {}, DB: {}, MON: {}}
    contents = bundle.payload(ROOT)
    require(all(files[path]["nodes"] == [APP] and files[path]["sha256"] == revision(content)
                for path, content in contents.items()), "delivery_sources")
    desired[APP]["delivery"] = bundle.descriptor(contents)
    for node, filename in TELEMETRY.items():
        relative = "infrastructure/monitoring/" + filename
        entry = files[relative]
        require(entry["nodes"] == [node] and entry["unit"] ==
                ("ib-telemetry" if node == APP else "collector"), "unmapped_monitor")
        desired[node][Path(filename).stem] = (ROOT / relative).read_text()
    path = "infrastructure/ansible/roles/application/templates/site.conf.j2"
    require(files[path]["unit"] == "nginx" and files[path]["nodes"] == [APP], "unmapped_proxy")
    env = Environment(undefined=StrictUndefined, keep_trailing_newline=True, trim_blocks=True)
    desired[APP]["nginx"] = env.from_string((ROOT / path).read_text()).render(
        target="demo", profile=demo, app_ip=nodes[APP].config["ansible_host"], mon_ip=nodes[MON].config["ansible_host"])
    return desired


def observe(machine, demo, retry=None):
    script = (ANSIBLE / "observe.py").read_text()
    args = ["python3", "-I", "-c", script, machine.name, machine.config["ansible_host"], json.dumps(demo),
            machine.inventory["all"]["vars"]["vpn_interface"]]
    if retry:
        args.append(retry)
    if retry == "consumers":
        args.append(json.dumps(PANELS))
    raw = inspect(machine, shlex.join(args), "inventory", timeout=130)
    result = json.loads(raw)
    if "blocked" in result:
        reason = result["blocked"]
        raise Blocked(machine.name + ":" + (reason if re.fullmatch("[a-z_]{1,32}", reason) else "inventory"))
    return result


def require_snapshot(facts, detached=False):
    expected = {APP: {"api", "web", "ib-telemetry"}, DB: {"database", "exporter"},
                MON: {"collector", "loki", "prometheus", "grafana", "blackbox"}}
    if detached:
        expected[APP].remove("api")
    require(set(facts) == set(expected), "incomplete_snapshot")
    extra = set(MON_FILES) if "consumers" in facts[MON] else set()
    for node, required in expected.items():
        row = facts[node]
        fields = {"services", "units", "keys", "owner", "forwarding"}
        fields.update({APP: {"volume", "lock", "version", "history", "events"}, DB: {"volume"},
                       MON: {"archives", "store"}}[node])
        if node != DB:
            fields.update({"image", "raw_compose", "compose"})
        require(isinstance(row, dict) and fields <= row.keys()
                and row["owner"] == ("ib_release" if node == APP else "root")
                and re.fullmatch("[0-9a-f]{64}", row["keys"])
                and required | {"node", "containers"} <= row["services"].keys()
                and all(len(item) == 4 and all(item) for item in row["services"].values())
                and set(row["units"]) == {APP: {"agent", "nginx", "delivery"}, DB: set(), MON: {"collector"} | extra}[node]
                and type(row["forwarding"]) is bool, node + ":incomplete_snapshot")
        for unit, item in row["units"].items():
            require({"digest", "raw", "label", "live", "pending", "checkpoint"} <= item.keys()
                    and type(item["live"]) is bool and type(item["pending"]) is bool
                    and (all(re.fullmatch("[0-9a-f]{64}", item[k]) for k in ("digest", "raw"))
                         or (unit == "delivery" and item["digest"] == item["raw"]
                             and re.fullmatch("[0-9a-f]{40}", item["digest"]))),
                    node + ":incomplete_unit")
        if node != MON:
            require(row["volume"].get("resource"), node + ":incomplete_volume")


def snapshot(nodes, demo, files, journal, reader=observe, *, retry_api=False):
    with ThreadPoolExecutor(max_workers=3) as pool:
        facts = dict(zip(nodes, pool.map(lambda m: reader(m, demo), nodes.values()), strict=True))
    detached = retry_api and "api" not in facts[APP]["services"]
    require_snapshot(facts, detached)
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", facts[APP]["version"]), "release_version")
    for node, name, service, dest in ((APP, "keys", "api", "/home/app/.aspnet/DataProtection-Keys"),
                                      (DB, "db_volume", "database", "/var/lib/postgresql")):
        expected = journal["volumes"][node] if journal else None
        if not journal and facts[node]["volume"]["owner"]:
            # Принятие с другого ПК без install.json. Оба тома должны принадлежать одной установке.
            token = facts[APP]["volume"]["owner"]
            require(re.fullmatch("[0-9a-f]{32}", token) and token == facts[DB]["volume"]["owner"],
                    "volume_ownership")
            expected = token + "@" + facts[node]["volume"]["created"]
        if detached and node == APP:
            volume = facts[node]["volume"]
            require(volume["number"] == 0 and volume["name"] == demo[name] and volume["populated"]
                    and volume["owner"] + "@" + volume["created"] == expected, "volume_ownership")
        else:
            verify_volume(facts[node]["volume"], demo[name], service, dest, expected,
                          paired=node == APP and "preview" in facts[APP])
    for node, file in ((APP, "host.yml"), (MON, "compose.yml")):
        entry = files["infrastructure/monitoring/" + file]
        require(node in entry["nodes"] and facts[node]["compose"] == entry["sha256"],
                node + ":compose_review")
        service = "ib-telemetry" if node == APP else "collector"
        compose = read_yaml(ROOT / "infrastructure/monitoring" / file)
        require(facts[node]["image"] == compose["services"][service]["image"],
                node + ":collector_image_review")
    return facts


@contextmanager
def environment_lock(app, *, directory=False, rotation=None):
    """Тот же flock, что у deploy.locked и DVP-151. Завершение SSH снимает захват."""
    with app.connection(True) as root:
        resource = ("'/etc/imageboard-backup',os.O_RDONLY|os.O_DIRECTORY" if directory else
                    "'/srv/imageboard/staging/environment.lock',os.O_RDWR")
        remote = ("sudo -k -S -p '' python3 -I -c " + shlex.quote(
            "import os,fcntl,sys; "
            f"fd=os.open({resource}|os.O_NOFOLLOW); "
            "fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB); print('locked',flush=True); sys.stdin.read()"))
        with subprocess.Popen(["ssh", "-T", "-F", root / "ssh", app.name, remote],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                proc.stdin.write((app.keys["password"] + "\n").encode())
                proc.stdin.flush()
                require(select.select([proc.stdout], [], [], 30)[0] and proc.stdout.readline() == b"locked\n",
                        app.name + ":environment_busy")
                if not directory:
                    marker = inspect(app, "file=/etc/imageboard-release/rotation; test ! -L $file; "
                                     "if test -e $file; then cat $file; fi", "rotation_guard")
                    require(not marker or marker == rotation, "rotation_pending")
                yield proc
                require(proc.poll() is None, app.name + ":lock_lost")
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()


def versions(nodes, journal):
    if journal:
        return {node: journal["id"] for node in (APP, MON)}
    result = {}
    for node, role in ((APP, "application"), (MON, "monitoring")):
        file = "/srv/ib-control/secrets/demo/" + role + "/revision"
        value = inspect(nodes[APP], f"test -f {file} && test ! -L {file} && head -c 256 {file}",
                        "legacy_secret_revision").strip()
        require(re.fullmatch(r"[\w.-]{1,128}", value), "legacy_secret_revision")
        result[node] = value
    return result


def resources(facts):
    return {"version": facts[APP]["version"], "archives": facts[MON]["archives"],
            "owners": {node: row["owner"] for node, row in facts.items()},
            "volumes": {node: facts[node]["volume"]["name"] for node in (APP, DB)}}


def profile_revision(state, nodes):
    paths = [state.parent / name for name in ("inventory.yml", "access.yml", "profile.yml", "install.yml", "adoption.yml")]
    paths.extend(state / name for name in ("install.json", "installed.json", "adoption.json", "actions.json"))
    for node in nodes.values():
        paths.extend([node.path, node.initial, node.initial.with_name(node.initial.name + ".sudo")])
    require(not any(p.is_symlink() for p in paths), "profile_link")
    return fingerprint([hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in paths])


def preserved(before, after, changes):
    allowed = {(item["node"], item["service"]) for item in changes}
    for node, row in before.items():
        for name, value in row.items():
            if name not in ("services", "units", "forwarding"):
                require(value == after[node][name], node + ":resource_changed")
        for service, state in row["services"].items():
            if (node, service) not in allowed:
                require(after[node]["services"].get(service) == state, node + ":unplanned_restart")


def in_network(node, container, script, reason):
    require(re.fullmatch("[0-9a-f]{64}", container), "container_id")
    inspect(node, f"pid=$(docker inspect -f '{{{{.State.Pid}}}}' {container})\n"
            'test "$pid" -gt 0\nnsenter -t "$pid" -n python3 -I -c ' + shlex.quote(script), reason)


def delivery(nodes, facts):
    """Свежий синтетический сигнал через агент APP, mTLS и приёмник MON до Loki."""
    from secrets import token_hex
    token = token_hex(16)
    agent = facts[APP]["services"]["ib-telemetry"][0]
    loki = facts[MON]["services"]["loki"][0]
    in_network(nodes[APP], agent, signals.AGENT % token, "agent_signal")
    in_network(nodes[MON], loki, signals.LOKI % token, "collector_signal")


def check_running(nodes, demo, facts, signal):
    from health import check_targets, https
    https(demo["domain"])
    inspect(nodes[APP], "nginx -t && systemctl is-active --quiet nginx", "nginx")
    if signal:
        delivery(nodes, facts)
    check_targets(nodes[MON], facts[MON]["services"]["prometheus"][0])


def change_options(item, before, desired, phase):
    name, unit = item["node"], item["unit"]
    facts = before[name]
    old = facts["units"].get(unit, {})
    return dict(change_unit=unit, change_phase=phase,
                           expected_marker=old.get("checkpoint", ""), expected_digest=old.get("raw", ""),
                           expected_compose=facts.get("raw_compose", ""), previous_label=old.get("label", ""),
                           next_label=item.get("label", ""),
                           telemetry_image=(facts["rules_image"] if unit == "rules" else facts.get("image", "")),
                           proposal=desired[name].get(unit, ""),
                           forward_id=facts["services"].get("ib-telemetry", [""])[0])


def apply_change(nodes, item, before, desired, phase):
    nodes[item["node"]].apply_role("reconcile", **change_options(item, before, desired, phase))


def converge(nodes, demo, desired, plan, before, refresh, lock, verify=check_running, *, defer=False):
    touched = []
    changed = plan["changes"]
    signal = any(item["unit"] in ("collector", "agent") for item in changed)
    try:
        for item in changed:
            require(lock.poll() is None, "APP-01:lock_lost")
            if item["unit"] != "forward":
                touched.append(item)
            if item["action"] != "verify":
                apply_change(nodes, item, before, desired, "apply")
        after = refresh()
        preserved(before, after, changed)
        for item in changed:
            node, unit = item["node"], item["unit"]
            if unit == "forward":
                require(not after[node]["forwarding"], "DB-01:forwarding")
            else:
                current = after[node]["units"][unit]
                require(current["digest"] == item["after"] and current["label"] == item["label"]
                        and current["live"], node + ":activation")
        verify(nodes, demo, after, signal)
    except Exception as error:
        if lock.poll() is not None:
            raise Blocked("APP-01:lock_lost_resume") from None
        try:
            for item in reversed(touched):
                apply_change(nodes, item, before, desired, "rollback")
            if touched:
                restored = refresh()
                preserved(before, restored, changed)
                verify(nodes, demo, restored, signal)
                for item in touched:
                    apply_change(nodes, item, before, desired, "finish")
        except Exception:
            raise Blocked("rollback_unverified:" + (str(error) if isinstance(error, Blocked) else "activation")) from None
        if isinstance(error, Blocked):
            raise Blocked(str(error) + (":previous_verified" if touched else "")) from None
        raise
    for item in touched:
        require(lock.poll() is None, "APP-01:lock_lost")
        if not defer or item["unit"] == "delivery":
            apply_change(nodes, item, before, desired, "finish")


def managed(path, entry):
    return (not entry["nodes"] or entry["unit"] == "replace" or path in bundle.FILES or
            # В installed.json эти локальные входы числятся за APP, но в комплект выпуска не входят.
            path in ("infrastructure/access/access.py", "infrastructure/access/verify_identity.py",
                     "infrastructure/release/migrations.json",
                     "infrastructure/monitoring/agent.yml", "infrastructure/monitoring/collector.yml",
                     "infrastructure/ansible/roles/application/templates/site.conf.j2") or
            path == "infrastructure/ansible/roles/base/tasks/reconcile.yml")


def review_files(installed, files):
    from manifest import compare, roles
    if not installed:
        return []
    # Эти файлы выполнялись на ПК или в Actions. В старом installed.json они есть, на узлах удалять нечего.
    retired = {roles + "/" + name for name in ("base/tasks/configuration.yml",
               "application/tasks/reconcile.yml", "monitoring/tasks/reconcile.yml")}
    retired.add("scripts/release/check_environments.py")
    retired.update({".github/workflows/imageboard-java-http.yml", ".github/workflows/imageboard-java-http-label.yml"})
    for name, unit in ((".github/workflows/check-access.yml", "pipeline"),
                       ("infrastructure/access/controller.ssh.example", "transport")):
        old = installed.get(name)
        if old and old["unit"] == unit and old["nodes"] == []:
            retired.add(name)
    diff = [item for item in compare(installed, files)
            if item["action"] != "removed" or item["file"] not in retired]
    require(not any(item["review"] for item in diff), "review_removed_or_reassigned")
    # Роли установки на ПК не исполняются при Reconcile. Изменение требует регистрации в baseline Actions.
    install = {roles + "/monitoring/tasks/" + name for name in ("main.yml", "dashboards.yml")}
    return [item["file"] for item in diff if item["file"] not in install and not managed(item["file"], item["after"])]


def apply_verified(nodes, demo, desired, inputs, secrets, plan, refresh, lock, verify=check_running, *, defer=False):
    """Повторная сверка под общей блокировкой до выдачи права на изменение."""
    actual = refresh()
    require(build_plan(desired, actual, inputs, secrets) == plan, "stale_plan")
    if plan["changes"]:
        converge(nodes, demo, desired, plan, actual, refresh, lock, verify, defer=defer)
        final = refresh()
        preserved(actual, final, plan["changes"])
        pending = build_plan(desired, final, inputs, secrets)["changes"]
        allowed = {(i["node"], i["unit"]) for i in plan["changes"] if defer and i["unit"] not in ("forward", "delivery")}
        require({(i["node"], i["unit"]) for i in pending} == allowed, "not_converged")
        return final
    verify(nodes, demo, actual, False)
    return actual


def reconcile(machines, state, files, plan_only, approve, installed, directory_lock=None):
    nodes = {m.name: m for m in machines}
    inventory = nodes[APP].inventory
    demo = inventory["all"]["vars"]["profiles"]["demo"]
    path = state / "install.json"
    require(not path.is_symlink(), "install_state")
    journal = json.loads(path.read_text()) if path.exists() else None
    require(not journal or journal.get("prepared") and journal.get("released"), "incomplete_install")
    separate = review_files(installed, files)
    monitoring = MON_PATHS.keys() & separate
    if monitoring and directory_lock is not None:
        # После согласованного Apply в Actions сверяем также фактическое монтирование.
        mon = observe(nodes[MON], demo, "consumers")
        for path in monitoring:
            unit = mon["units"][MON_PATHS[path]]
            if (unit["live"] and not unit["pending"]
                    and mon["consumers"][Path(path).name] == unit["digest"] == files[path]["sha256"]):
                separate.remove(path)
    desired = desired_files(demo, nodes, files)
    inputs = dict(inventory=inventory, access={name: m.revision for name, m in nodes.items()},
                  revision=fingerprint(files), installed=fingerprint(installed),
                  profile=profile_revision(state, nodes))
    secrets = versions(nodes, journal)

    def refresh():
        return snapshot(nodes, demo, files, journal)

    facts = refresh()
    plan = build_plan(desired, facts, inputs, secrets)
    report = dict(mode="Reconcile", stage="reconcile", target="demo", checked=list(nodes),
                  resources=resources(facts), revision=inputs["revision"], separate_review=separate, **plan)
    if separate:
        return dict(report, result="blocked", reason="separate_review")
    if plan_only:
        return dict(report, result="planned")
    if plan["changes"]:
        require(approve(report), "plan_not_approved")
    with environment_lock(nodes[APP]) as lock:
        require(build() == files and profile_revision(state, nodes) == inputs["profile"]
                and versions(nodes, journal) == secrets, "stale_inputs")
        apply_verified(nodes, demo, desired, inputs, secrets, plan, refresh, lock)
        if journal and directory_lock is not None:
            from recovery import capture
            capture(state, directory_lock, nodes[APP], demo, db=nodes[DB], installation=journal["id"])
    return dict(report, result="verified")


def legacy(directory, state, hosts, configs, inventory, profile, files, plan_only, approve, installed, *, backup=None):
    """Действующий операторский VPN и проверенные ключи ib_infra DVP-151."""
    import ipaddress
    from disk import check_space
    from first_access import Machine, VPN
    from inputs import identity
    from preflight import probe
    machines = []
    for name, host in hosts.items():
        require(host["address"] in (configs[name]["ansible_host"], VPN[name],
                {APP: "10.20.0.1", DB: "10.20.0.20", MON: "10.20.0.30"}[name])
                and ipaddress.ip_address(host["address"]).is_private, name + ":operator_address")
        machine = Machine(name, host, configs[name], directory, state, {}, inventory)
        require(machine.keys is None, "use_access_profile")
        raw, public = identity(machine.initial)
        password_file = directory / "keys" / (host["key"] + ".sudo")
        require(not password_file.is_symlink(), "operator_credentials")
        password = password_file.read_text().rstrip("\r\n") if password_file.exists() else ""
        require("\n" not in password and "\r" not in password, "operator_credentials")
        facts = probe(name, host, configs[name], raw, password=password)
        require(facts["address"] and facts["docker"], name + ":incomplete_host")
        check_space(facts["free"], profile["peak_bytes"])
        machine.vpn = host
        machine.keys = {"ssh": raw.decode(), "password": password, "source": ""}
        machine.revision = fingerprint([machine.revision, public])
        machines.append(machine)
    if (directory / "adoption.yml").exists():
        import adoption
        return adoption.execute(state, machines, files, plan_only, approve, backup=backup)
    require(not backup, "adoption_required")
    require(not (state / "adoption.json").exists(), "adoption_profile")
    return reconcile(machines, state, files, plan_only, approve, installed)
