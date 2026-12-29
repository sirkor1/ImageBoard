"""Закрытый формат входов. Ни один путь, флаг SSH или команда не берутся из YAML."""
import ipaddress
from pathlib import Path
import re

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import yaml

from inventory import GROUPS, validate
from operations import Blocked

ROLES = dict(zip(GROUPS, ("APP-01", "DB-01", "MON-01"), strict=True))
ANSIBLE = Path(__file__).resolve().parents[1] / "ansible"


class StrictLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value) or any(type(k) is not str for k in result):
            raise Blocked("yaml_keys")
        return result


def read_yaml(path):
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=StrictLoader)
    except (OSError, ValueError, yaml.YAMLError):
        raise Blocked("invalid_yaml") from None


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def check_inventory(source):
    validate(source, "demo")
    # DVP-140 проверяет значения. Дополнительно запрещаем лишние переменные Ansible.
    variables = source["all"]["vars"]
    template = read_yaml(ANSIBLE / "inventory.yml")["all"]["vars"]
    require(variables.keys() == template.keys() and variables["ansible_user"] == "ib_infra",
            "inventory_vars")
    for env, settings in variables["profiles"].items():
        require(settings.keys() == template["profiles"][env].keys(), "inventory_vars")
    hosts = {}
    for group, role in ROLES.items():
        group_hosts = source["all"]["children"][group]["hosts"]
        require(group_hosts.keys() == {role}, "role")
        hosts[role] = group_hosts[role]
    return hosts


def check_profile(profile, mode, node):
    require(mode in ("Install", "Reconcile", "Replace"), "mode")
    require(node in ROLES.values() if mode == "Replace" else node is None, "node")
    require(profile.keys() <= {"environment", "release", "nodes", "replacement", "peak_bytes"}
            and profile["environment"] == "demo", "profile")
    require(type(profile["peak_bytes"]) is int and profile["peak_bytes"] > 0, "peak_bytes")
    if mode == "Install" or "release" in profile:
        require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+|[1-9][0-9]{0,19}",
                             str(profile["release"])), "release")
    hosts = profile["nodes"].copy()
    require(hosts.keys() == set(ROLES.values()), "roles")
    targets = list(hosts.values())
    if mode == "Replace":
        new = profile["replacement"].copy()
        require(new.pop("node") == node, "replacement")
        targets.append(new)
        hosts[node] = new
    for host in targets:
        require(host.keys() == {"address", "user", "private_mac", "key", "host_key"}, "host")
        address = ipaddress.IPv4Address(host["address"])
        require(str(address) == host["address"] and not (address.is_loopback or address.is_multicast
                or address.is_link_local or address.is_unspecified or address.is_reserved), "address")
        require(re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", host["user"]), "user")
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", host["key"]), "identity")
        require(re.fullmatch(r"[a-f0-9][02468ace](:[a-f0-9]{2}){5}", host["private_mac"]),
                "private_mac")
        require(re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{68}", host["host_key"]), "host_key")
        public = serialization.load_ssh_public_key(host["host_key"].encode())
        canonical = public.public_bytes(serialization.Encoding.OpenSSH,
                                        serialization.PublicFormat.OpenSSH)
        require(canonical == host["host_key"].encode(), "host_key")
    for field in ("address", "private_mac", "host_key"):
        # Публичный адрес можно перенести после изоляции прежнего узла. Ключ и MAC всегда новые.
        checked = targets
        if mode == "Replace" and node in ("APP-01", "MON-01") and field == "address":
            checked = list(hosts.values())
        require(len({h[field] for h in checked}) == len(checked), "duplicate_" + field)
    return hosts


def inputs(profile, inventory, mode, node):
    try:
        hosts = check_profile(profile, mode, node)
        configs = check_inventory(inventory)
        for name, host in hosts.items():
            require(all(host["address"] != config["ansible_host"]
                        for role, config in configs.items() if role != name), "wrong_role")
        return hosts, configs
    except (ValueError, KeyError, TypeError, AttributeError, UnsupportedAlgorithm):
        raise Blocked("invalid_inputs") from None


def identity(path):
    try:
        require(not path.is_symlink() and path.is_file(), "identity")
        key = path.read_bytes()
        private = serialization.load_ssh_private_key(key, password=None)
        require(isinstance(private, Ed25519PrivateKey), "identity")
        public = private.public_key().public_bytes_raw().hex()
        return key, public
    except (ValueError, TypeError, OSError, UnsupportedAlgorithm):
        raise Blocked("identity") from None
