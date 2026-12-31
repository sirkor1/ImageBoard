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


def firewall_needed(text, device, destination):
    lines = [line.strip() for line in text.splitlines()]
    rule = f'iifname "{device}" ip saddr 10.20.0.5-10.20.0.6 ip daddr {destination} tcp dport 22 accept'
    drop = "ip saddr 10.20.0.3-10.20.0.6 drop"
    require(drop in lines)
    if rule not in lines:
        return True
    require(lines.index(rule) < lines.index(drop))
    return False


def ssh_options(name, address):
    cfg = output("/usr/sbin/sshd", "-T", "-C", f"user={name},host=localhost,addr={address}")
    return dict(line.split(" ", 1) for line in cfg.splitlines() if " " in line)


def legacy_ssh(users):
    changes = []
    for user, data in users.items():
        name = "infra-plan" if user == "ib_plan" else "infra-apply"
        address = data["address"]
        cfg = ssh_options(user, address)
        force = cfg.get("forcecommand")
        if force == "none":
            require("allowusers" not in cfg or user in cfg["allowusers"].split())
            continue
        file = Path("/etc/imageboard/access") / name
        require(force == "/opt/imageboard/current/infrastructure/access/entry.sh " + name
                and cfg.get("allowusers") == "ib_control" and cfg["authorizedkeysfile"] == str(file)
                and f"Match Address {address}\n" in trusted(file.parent / "sshd.conf")
                and trusted(file).strip() in ("", f'from="{address}",restrict ' + data["ssh"]))
        changes.append(user)
    return changes


def job_ready():
    for path in (Path("/etc/sudoers.d/imageboard-job"), Path("/run/imageboard-ansible/ib_job"),
                 Path("/run/imageboard-ansible/grant.json")):
        require(not path.exists() and not path.is_symlink())
    try:
        pwd.getpwnam("ib_job")
    except KeyError:
        return False
    require(output("id", "-nG", "ib_job") == "ib_job")
    result = subprocess.run(["sudo", "-n", "-l", "-U", "ib_job"], capture_output=True,
                            timeout=10, text=True, env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin"})
    require(result.returncode in (0, 1) and re.fullmatch(
        r"User ib_job is not allowed to run sudo on [A-Za-z0-9._-]+\.", result.stdout.strip()))
    cfg = ssh_options("ib_job", "10.20.0.6")
    return (cfg.get("authorizedkeysfile") == "/run/imageboard-ansible/ib_job"
            and cfg.get("trustedusercakeys") == cfg.get("authorizedkeyscommand") == "none"
            and cfg.get("authenticationmethods") == "publickey" and cfg.get("forcecommand") == "none"
            and cfg.get("disableforwarding") == "yes" and cfg.get("permittty") == "no")


def sudo_ready(users):
    path = Path("/etc/sudoers.d/imageboard-actions")
    require(not path.is_symlink())
    command = "/usr/bin/python3 -IB /usr/local/lib/imageboard-actions/node_access.py"
    if not path.exists() or trusted(path).strip() != "ib_plan,ib_apply ALL=(root) NOPASSWD: " + command:
        return False
    for name in users:
        rights = output("sudo", "-n", "-l", "-U", name).splitlines()
        require([line.strip() for line in rights if line.strip().startswith("(")]
                == ["(root) NOPASSWD: " + command])
    return True


def account(name, address, key, legacy=False):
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
    options = ssh_options(name, address)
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
        require(legacy or paths == ["/etc/ssh/imageboard/%u"] and options.get("authenticationmethods") == "publickey"
                and options.get("disableforwarding") == "yes" and options.get("permittty") == "no")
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
    device, vpn = node["device"], config["vpn"]
    require(vpn in {entry["local"] for row in json.loads(output("ip", "-j", "-4", "addr", "show", "dev", device))
                    for entry in row["addr_info"]})
    info["ssh"] = legacy_ssh(config["users"])
    info["firewall"] = [firewall_needed(value, device, vpn) for value in (
        trusted(Path("/etc/imageboard.nft")), output("nft", "list", "chain", "inet", "imageboard", "inbound"))]
    ready = job_ready()
    info["keys"] = {name: account(name, data["address"], data["ssh"], name in info["ssh"])
                    for name, data in config["users"].items()}
    account("ib_infra", "10.20.0.2", config["operator"])
    root = Path("/usr/local/lib/imageboard-actions")
    cfg = root / "node.json"
    require(not cfg.is_symlink() and root.resolve() == root)
    info["registered"] = (cfg.exists() and json.loads(trusted(cfg)) == node and
                          all((root / key).exists() and hashlib.sha256(
                              trusted(root / key).encode()).hexdigest() == sha
                              for key, sha in config["helpers"].items())
                          and ready and sudo_ready(config["users"]))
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
