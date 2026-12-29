"""Строгая проверка исходного YAML до запуска Ansible и доступа к сети."""
import ipaddress
import re
import sys
from pathlib import Path

import yaml

GROUPS = ("application", "database", "monitoring")
PROFILES = {"demo": "staging", "load-test": "load-test"}
PORTS = ("api_port", "web_port", "db_port", "exporter_port")


def require(condition, field):
    if not condition:
        raise ValueError(f"Недопустимое значение или коллизия: {field}")


def validate(source, environment):
    require(source.keys() == {"all"}, "inventory")
    root = source["all"]
    require(root.keys() == {"vars", "children"}, "all")
    variables = root["vars"]
    profiles = variables["profiles"]
    require(environment in PROFILES and profiles.keys() == PROFILES.keys(), "environment")
    used = {2222, 9100, 8081}
    keep = variables.get("backup_keep", 7)
    require(type(keep) is int and 3 <= keep <= 7, "backup_keep")
    for name, profile in profiles.items():
        require(profile.get("release") == PROFILES[name], "release")
        require(profile.get("root") == "/srv/imageboard/" + PROFILES[name], "root")
        for key, pattern in {
            "database": r"[a-z][a-z0-9_]{1,48}", "domain": r"[a-z0-9.-]+\.[a-z]+",
            "secrets": r"/run/secrets/[a-z0-9-]+", "project": r"[a-z][a-z0-9-]+",
            "db_volume": r"[a-z][a-z0-9-]+", "keys": r"[a-z][a-z0-9-]+",
        }.items():
            value = profile.get(key)
            require(isinstance(value, str) and re.fullmatch(pattern, value) and value not in used, key)
            used.add(value)
        for key in PORTS:
            port = profile.get(key)
            require(type(port) is int and 1024 <= port <= 65535 and port not in used, key)
            used.add(port)
    groups = root["children"]
    require(groups.keys() == set(GROUPS), "groups")
    network = ipaddress.ip_network(variables["private_subnet"])
    require(network.version == 4 and network.is_private and network.prefixlen == 24
            and not network.overlaps(ipaddress.ip_network("10.20.0.0/24")), "private_subnet")
    require(re.fullmatch(r"[a-z][a-z0-9-]{0,14}", variables["vpn_interface"]), "vpn_interface")
    addresses = {}
    for group in GROUPS:
        require(groups[group].keys() == {"hosts"}, group)
        hosts = groups[group]["hosts"]
        require(len(hosts) == 1, group)
        host, config = next(iter(hosts.items()))
        require(config.keys() == {"ansible_host", "private_interface"}, "host_vars")
        require(re.fullmatch(r"[A-Za-z0-9-]+", host) and host not in used, group)
        used.add(host)
        address = config["ansible_host"]
        ip = ipaddress.ip_address(address)
        require(ip in network.hosts() and address not in addresses.values(), "ansible_host")
        interface = config["private_interface"]
        require(re.fullmatch(r"[a-z][a-z0-9-]{0,14}", interface)
                and interface != variables["vpn_interface"], "private_interface")
        addresses[group] = address
    return addresses


if __name__ == "__main__":
    inventory, environment = sys.argv[1:]
    validate(yaml.safe_load(Path(inventory).read_text()), environment)
    print("Инвентарь проверен", environment)
