"""Снимок доверия. Закрытые ключи, содержимое Docker inspect и секреты остаются на узле."""
import hashlib
import json
from pathlib import Path
import pwd
import re
import subprocess
import sys


def require(condition):
    if not condition:
        raise ValueError("adoption_trust")


def output(*args, data=None):
    return subprocess.check_output(args, input=data, text=True, timeout=30, stderr=subprocess.DEVNULL).strip()


def trusted(path):
    require(path.resolve() == path and path.is_file() and path.stat().st_uid == 0
            and not path.stat().st_mode & 0o022)
    return path.read_text()


def peers(lines):
    result = {}
    for key, allowed in lines:
        require(allowed not in result and key not in result.values())
        result[allowed] = key
    return result


def tunnel(device):
    server = output("wg", "show", device, "public-key")
    active = peers(row.split() for row in output("wg", "show", device, "allowed-ips").splitlines())
    sections = re.split(r"(?m)^\s*\[Peer]\s*$", trusted(Path("/etc/wireguard") / (device + ".conf")))

    def field(section, key):
        value, = re.findall(r"(?mi)^\s*" + key + r"\s*=\s*(\S+)\s*$", section)
        return value

    require(output("wg", "pubkey", data=field(sections[0], "PrivateKey") + "\n") == server)
    persistent = peers((field(s, "PublicKey"), field(s, "AllowedIPs")) for s in sections[1:])
    routes = []
    for address in ("10.20.0.5", "10.20.0.6"):
        existing = json.loads(output("ip", "-j", "-4", "route", "show", "exact", address + "/32"))
        require(not existing or (len(existing) == 1 and existing[0].get("dev") == device
                                 and "gateway" not in existing[0]))
        try:
            path = output("ip", "-4", "route", "get", address).split()
        except subprocess.CalledProcessError as error:
            require(error.returncode == 2 and not existing)
            path = []
        if device not in path:
            routes.append(address)
    return dict(server=server, active=active, persistent=persistent, missing_routes=routes)


def account(name, address, key):
    operator = name == "ib_infra"
    managed = Path("/etc/ssh/imageboard") / name
    require(not managed.is_symlink())
    try:
        user = pwd.getpwnam(name)
    except KeyError:
        require(not operator and not managed.exists())
        return "missing"
    if not operator:
        require(set(output("id", "-nG", name).split()) == {name})
    cfg = output("/usr/sbin/sshd", "-T", "-C", f"user={name},host=localhost,addr={address}")
    options = dict(line.split(" ", 1) for line in cfg.splitlines() if " " in line)
    require(options.get("authorizedkeyscommand") == "none" and options.get("trustedusercakeys") == "none")
    paths = options["authorizedkeysfile"].split()
    if managed.exists():
        content = trusted(managed).strip()
    else:
        content = ""
    if not operator:
        local = Path(user.pw_dir) / ".ssh/authorized_keys"
        require(not local.is_symlink() and (not local.exists() or not local.read_text().strip()))
        if not content:
            return "missing"
        require(paths == ["/etc/ssh/imageboard/%u"] and options.get("authenticationmethods") == "publickey")
        prefix = f'from="{address}",restrict,command="'
        if content == prefix + '/usr/bin/id -un" ' + key:
            return "reserved"
        require(content == prefix + 'sudo -n /usr/bin/python3 -IB /usr/local/lib/imageboard-actions/node_access.py" ' + key)
        return "registered"
    found = []
    for location in paths:
        path = Path(user.pw_dir) / location.replace("%u", name).replace("%h", user.pw_dir)
        require(path.resolve() == path)
        if path.exists():
            require(path.stat().st_uid in (0, user.pw_uid) and not path.stat().st_mode & 0o022)
            found.extend(line.strip() for line in path.read_text().splitlines()
                         if line.strip() and not line.lstrip().startswith("#"))
    require(len(found) == 1 and re.search(r"(?:^| )" + re.escape(key) + r"(?: |$)", found[0]))
    return "verified"


def collect(config):
    node = config["node"]
    info = tunnel(node["device"])
    info["keys"] = {name: account(name, data["address"], data["ssh"])
                    for name, data in config["users"].items()}
    account("ib_infra", "10.20.0.2", config["operator"])
    root = Path("/usr/local/lib/imageboard-actions")
    cfg = root / "node.json"
    require(not cfg.is_symlink() and root.resolve() == root)
    info["registered"] = (cfg.exists() and json.loads(trusted(cfg)) == node and
                          all((root / key).exists() and hashlib.sha256(
                              trusted(root / key).encode()).hexdigest() == sha
                              for key, sha in config["helpers"].items())
                          and Path("/etc/sudoers.d/imageboard-actions").is_file())
    if node["node"] == "APP-01":
        current = Path(node["profile"]["root"]) / "state/current.json"
        require(current.resolve() == current and current.owner() == "ib_release")
        data = json.loads(current.read_text())
        require(re.fullmatch("[0-9a-f]{40}", data["sha"]))
        info["sha"] = data["sha"]
        info["images"] = {}
        for unit in ("api", "web"):
            ref = data["images"][unit]
            require(re.fullmatch("ghcr.io/sirkor1/imageboard/" + unit + "@sha256:[0-9a-f]{64}", ref))
            info["images"][unit] = output("docker", "image", "inspect", "-f", "{{.Id}}", ref)
    return info


if __name__ == "__main__":
    try:
        print(json.dumps(collect(json.loads(sys.argv[1]))))
    except Exception:
        sys.exit(1)
