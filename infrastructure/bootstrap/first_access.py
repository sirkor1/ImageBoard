"""Первичное подключение и запуск операторских ролей site.yml."""
import base64
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from control import fingerprint, telemetry_labels
from disk import check_space
from inputs import ANSIBLE, identity, read_yaml, require
from operations import Blocked, save
from preflight import probe

VPN = {"APP-01": "10.20.0.1", "DB-01": "10.20.0.10", "MON-01": "10.20.0.11"}
CI = {"ib_plan": "10.20.0.5", "ib_apply": "10.20.0.6"}


def cmd(*args, data=None, reason="controller", timeout=45):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        raise Blocked(reason)
    return result.stdout.strip()


def pin(host):
    digest = hashlib.sha256(base64.b64decode(host["host_key"].split()[1])).digest()
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def permissions(access, targets, old):
    require(access.keys() == ({"console", "peers", "isolated"} if old else {"console", "peers"}),
            "access_profile")
    require(access["console"] == {name: pin(host) for name, host in targets.items()}, "console")
    if old:
        require(access["isolated"] == pin(old), "isolation")
    peers = access["peers"]
    require(peers.keys() == CI.keys(), "ci_roles")
    for item in peers.values():
        require(item.keys() == {"ssh", "wireguard"}
                and re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{68}", item["ssh"])
                and len(base64.b64decode(item["wireguard"], validate=True)) == 32, "ci_identity")
        serialization.load_ssh_public_key(item["ssh"].encode())
    for key in ("ssh", "wireguard"):
        require(len({p[key] for p in peers.values()}) == len(CI), "shared_ci_identity")
    return {user: {**peers[user], "address": address} for user, address in CI.items()}


def generate():
    private = Ed25519PrivateKey.generate()
    return {"ssh": private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                         serialization.NoEncryption()).decode(),
            "password": secrets.token_hex(32),
            "server": cmd("wg", "genkey").decode(), "client": cmd("wg", "genkey").decode()}


def public(key):
    return cmd("wg", "pubkey", data=(key + "\n").encode()).decode()


def tunnel(name, host, keys):
    """Интерфейс существует только в сетевом пространстве одноразового контейнера."""
    return network(name, host["address"], public(keys["server"]), keys["client"], "10.20.0.2")


@contextmanager
def network(name, endpoint, server, private, source, *, destination=None):
    address = destination or VPN[name]
    link = "ib" + name.split("-")[0].lower()
    cmd("ip", "link", "add", link, "type", "wireguard", reason="wireguard_missing")
    try:
        cmd("wg", "set", link, "private-key", "/dev/stdin", "peer", server,
            "endpoint", endpoint + ":51820", "allowed-ips", address + "/32",
            data=(private.strip() + "\n").encode(), reason="wireguard_peer")
        cmd("ip", "address", "add", source + "/32", "dev", link)
        cmd("ip", "link", "set", link, "up")
        cmd("ip", "route", "add", address + "/32", "dev", link, "src", source)
        yield
    finally:
        cmd("ip", "link", "del", link)


@contextmanager
def ssh_config(host, raw):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        key = root / "identity"
        key.touch(mode=0o600)
        key.write_bytes(raw)
        (root / "known").write_text(f"{host['address']} {host['host_key']}\n")
        (root / "ssh").write_text(f"""Host *
    HostName {host['address']}
    HostKeyAlias {host['address']}
    User {host['user']}
    UserKnownHostsFile {root}/known
    GlobalKnownHostsFile /dev/null
    IdentityFile {key}
    IdentitiesOnly yes
    StrictHostKeyChecking yes
    HostKeyAlgorithms ssh-ed25519
    BatchMode yes
    ConnectTimeout 8
    UpdateHostKeys no
""")
        yield root


def playbook(name, inventory, root, variables, phase, options):
    if phase == "install":
        variables["telemetry_labels"] = telemetry_labels(options["secret_revision"])
    if name == "MON-01" and phase == "install":
        from limited import PANELS, validate_panel
        for unit, (path, _) in PANELS.items():
            validate_panel(unit, (ANSIBLE.parent / "monitoring/grafana" / Path(path).name).read_bytes())
    if phase == "reconcile" and options.get("change_unit") != "delivery":
        variables["change_options"] = options
    if name == "APP-01" and ((phase == "install" and options.get("install_id")) or
                             (phase == "reconcile" and options.get("change_unit") == "delivery")):
        import bundle
        import manifest
        files = bundle.payload(manifest.ROOT)
        variables["delivery_revision"] = bundle.revision(files)
        if phase == "reconcile":
            require(options["proposal"] == bundle.descriptor(files), "delivery_changed")
        if options.get("change_phase", "install") in ("install", "apply"):
            variables["delivery_payload"] = base64.b64encode(json.dumps(files).encode()).decode()
    (root / "inventory.yml").write_text(json.dumps(inventory))
    (root / "vars.json").write_text(json.dumps(variables))
    # При замене MON включаем таймер только после проверки архивов и нового ключа.
    defer_timer = phase == "install" and name == "MON-01" and options.get("replacing")
    transport = f"-F {root}/ssh -o ControlMaster=auto -o ControlPersist=5s -o ControlPath={root}/socket"
    result = subprocess.run(
        ["ansible-playbook", "-i", str(root / "inventory.yml"), "site.yml",
         *(["--skip-tags", "systemd"] if defer_timer else []),
         "--limit", name, "-e", "@" + str(root / "vars.json")], cwd=ANSIBLE,
        env={**{k: v for k, v in os.environ.items() if not k.startswith(("ACTIONS_", "IB_"))},
             "ANSIBLE_HOST_KEY_CHECKING": "True", "ANSIBLE_PIPELINING": "True",
             "ANSIBLE_SSH_ARGS": transport},
        capture_output=True, timeout=1800)
    if result.returncode:
        raise Blocked(f"{name}:{phase}:" + failure(result))


class Machine:
    def __init__(self, name, host, config, directory, state, peers, inventory):
        self.name, self.host, self.config = name, host, config
        self.peers, self.inventory = peers, inventory
        self.initial = directory / "keys" / host["key"]
        self.path = state / ("access-" + fingerprint([name, host["host_key"]]) + ".json")
        require(not self.path.is_symlink(), "access_state")
        self.keys = json.loads(self.path.read_text()) if self.path.exists() else None
        self.vpn = {**host, "address": VPN[name], "user": "ib_infra"}
        # Общий план включает весь инвентарь. Доверие к машине связываем только со входами доступа.
        self.revision = fingerprint([name, host, config["ansible_host"], config["private_interface"],
                                     VPN[name], inventory["all"]["vars"]["vpn_interface"], peers])
        if self.keys is not None:
            require(self.keys.get("approval") == self.revision, "access_drift")
        self.facts = None
        self.source = None

    @contextmanager
    def connection(self, secure):
        host = self.vpn if secure else self.host
        raw = self.keys["ssh"].encode() if secure else identity(self.initial)[0]
        with ssh_config(host, raw) as root:
            yield root

    def ssh(self, secure, command):
        with self.connection(secure) as root:
            return cmd("ssh", "-T", "-F", root / "ssh", self.name, command,
                       reason=self.name + ":session").decode()

    def status(self):
        if self.keys:
            try:
                status = self.ssh(True, 'if test -f /etc/ssh/imageboard/confirmed; then '
                                  'cat /etc/ssh/imageboard/confirmed; else echo pending; fi')
            except Blocked:
                status = None
            if status is not None:
                require(status in ("pending", self.revision), "access_drift")
                if status == self.revision:
                    self.verify(confirmed=True)
                    return "ready"
                return "pending"
        return "initial"

    def inspect(self):
        status = self.status()
        if status != "initial":
            return status
        raw = identity(self.initial)[0]
        facts = probe(self.name, self.host, self.config, raw)
        if not self.keys:
            require(not facts["address"], "occupied_interface")
            interface = self.inventory["all"]["vars"]["vpn_interface"]
            require(self.ssh(False, f"if ip link show {interface} >/dev/null 2>&1 || "
                             "getent passwd ib_plan ib_apply ib_infra | grep -q . || "
                             "test -e /etc/imageboard.nft; then echo occupied; else echo clean; fi")
                    == "clean", "existing_access")
        self.source = str(ipaddress.IPv4Address(self.ssh(False, 'echo "${SSH_CONNECTION%% *}"')))
        self.facts = facts
        return "initial"

    def verify(self, confirmed=False):
        facts = probe(self.name, self.vpn, self.config, self.keys["ssh"].encode(),
                      password=self.keys["password"], confirmed=confirmed)
        require(facts["address"], "private_address")
        require(self.ssh(True, 'echo "${SSH_CONNECTION%% *}"') == "10.20.0.2", "vpn_session")
        self.facts = facts
        return facts

    def apply_role(self, phase, **options):
        secure = phase != "prepare"
        with self.connection(secure) as root:
            user = "ib_infra" if secure else self.host["user"]
            variables = dict(operation="access_" + phase, target="demo", change_approved=True,
                             ansible_user=user, ansible_python_interpreter="/usr/bin/python3",
                             access_initial_user=self.host["user"], access_node=self.name,
                             access_mac=self.host["private_mac"], private_nic_verified=True,
                             console_verified=True, second_vpn_session=secure,
                             access_address=VPN[self.name], access_revision=self.revision,
                             access_source=self.keys["source"])
            if secure:
                variables["ansible_become_password"] = self.keys["password"]
            else:
                key = serialization.load_ssh_private_key(self.keys["ssh"].encode(), password=None)
                operator = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                        serialization.PublicFormat.OpenSSH).decode()
                variables.update(
                    access_private_key=self.keys["server"],
                    access_password_hash=cmd("openssl", "passwd", "-6", "-stdin",
                                             data=self.keys["password"].encode()).decode(),
                    access_users={**self.peers, "ib_infra": {"address": "10.20.0.2", "ssh": operator,
                                                            "wireguard": public(self.keys["client"])}})
            if options:
                variables.update(operation=phase, **options)
            if phase in ("bootstrap", "register_actions") and options.get("install_id"):
                from actions import registration
                variables.update(registration(self, options["install_id"]))
            playbook(self.name, self.inventory, root, variables, phase, options)

    def change(self, status, lock, stack):
        if status == "initial":
            if not self.keys:
                self.keys = {**generate(), "source": self.source, "approval": self.revision}
                save(self.path, lock, self.keys)
                stack.enter_context(tunnel(self.name, self.host, self.keys))
            require(self.keys["source"] == self.source, "source_changed")
            self.apply_role("prepare")
        self.verify()
        self.apply_role("trial")
        self.verify()
        self.apply_role("confirm")
        require(self.status() == "ready", "access_not_confirmed")


def failure(result):
    """Показываем только статическое имя из проверенной роли. Значения из stderr запрещены."""
    data = result.stdout + result.stderr
    names = re.findall(r"^TASK \[(?:base|network|database|application|monitoring|backup) : ([^\]]+)\]", data.decode(errors="replace"), re.M)
    tasks = {task["name"] for role in ("base", "network", "database", "application", "monitoring", "backup")
             for path in (ANSIBLE / "roles" / role / "tasks").glob("*.yml")
             for outer in read_yaml(path) for task in [outer, *outer.get("block", [])] if "name" in task}
    task = names[-1] if names and names[-1] in tasks else "site.yml"
    reason = "unreachable" if result.returncode == 4 else "task_failed"
    for token, code in ((b"Host key verification failed", "host_key"),
                        (b"Permission denied", "ssh_identity"), (b"sudo password", "privilege"),
                        (b"timed out", "timeout"), (b"validation failed", "validation")):
        if token in data:
            reason = code
            break
    return f"{task} ({reason})"


def configure(directory, state, hosts, configs, inventory, mode, node, profile, revision,
              plan_only, approve, observed, complete=None, selection=None, policy=None):
    """Весь первый доступ под одной блокировкой. Ключи появляются только после допуска."""
    targets = {node: hosts[node]} if node else hosts
    peers = permissions(policy or read_yaml(directory / "access.yml"), targets,
                        profile["nodes"][node] if node else None)
    with ExitStack() as stack:
        lock = os.open(state, os.O_DIRECTORY | os.O_RDONLY)
        stack.callback(os.close, lock)
        try:
            fcntl.flock(lock, (fcntl.LOCK_SH if plan_only else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("operation_busy") from None
        machines = []
        statuses = {}
        for name, host in targets.items():
            require(host["user"] not in ("ib_infra", "ib_plan", "ib_apply", "ib_release"), "initial_user")
            machine = Machine(name, host, configs[name], directory, state, peers, inventory)
            machines.append(machine)
            if machine.keys:
                stack.enter_context(tunnel(name, host, machine.keys))
            status = machine.inspect()
            if status == "pending":
                machine.verify()
            check_space(machine.facts["free"], profile["peak_bytes"])
            observed[name] = {k: v for k, v in machine.facts.items() if k != "free"}
            observed[name]["identity"] = fingerprint([pin(host), machine.revision])
            statuses[name] = status
        changes = [name for name, status in statuses.items() if status != "ready"]
        digest = fingerprint([mode, node, profile, inventory, revision, peers, statuses, observed,
                              [m.source for m in machines], selection])
        report = {"mode": mode, "stage": "access", "target": node or "demo",
                  "fingerprint": digest, "revision": revision, "checked": list(targets),
                  "changes": changes, "unknown": ["application", "release", "health"]}
        if mode == "Reconcile" and complete:
            require(not changes, "access_not_installed")
            return complete(lock, machines, report)
        if complete:
            report["release"] = selection["version"]
            report["commit"] = selection["sha"]
            if "build" in selection:
                report["build"] = selection["build"]
            if "retry" in selection:
                report["retry"] = selection["retry"]
            report["stage"] = "install"
        if plan_only:
            return {**report, "result": "partial"}
        if changes or (complete and ("retry" in report or not (state / "install.json").exists())):
            require(mode in ("Install", "Replace"), "access_not_installed")
            require(approve(report), "access_not_approved")
            for machine in machines:
                status = statuses[machine.name]
                if status != "ready":
                    machine.change(status, lock, stack)
        if complete:
            return complete(lock, machines, report)
        return {**report, "access": "verified", "result": "partial"}
