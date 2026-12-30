"""Три одноразовые ВМ Ubuntu. Доступна только внутренняя сеть лаборатории."""
from pathlib import Path
import socket
import subprocess
import time

import yaml

LAB = Path("/tmp/ib-lab")
DISKS = Path("/vm-disks")
PROFILE = LAB / "demo"
KEYS = PROFILE / "keys"
ROLES = ("APP-01", "DB-01", "MON-01")


def command(*args, data=None):
    return subprocess.run(args, input=data, capture_output=True, check=True).stdout


def ssh_key(name):
    key = KEYS / name
    command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    return " ".join(key.with_suffix(".pub").read_text().split()[:2])


def prepare():
    if {n for _, n in socket.if_nameindex()} != {"lo"} or not Path("/.dockerenv").exists():
        raise RuntimeError("Для ВМ требуется контейнер с --network none")
    KEYS.mkdir(mode=0o700, parents=True)
    (PROFILE / "state").mkdir()
    for bridge in ("wan", "lan"):
        command("ip", "link", "add", bridge, "type", "bridge")
        command("ip", "link", "set", bridge, "up")
    command("ip", "addr", "add", "192.0.2.1/24", "dev", "wan")
    inventory = yaml.safe_load(Path("../ansible/inventory.yml").read_text())
    inventory["all"]["vars"]["profiles"]["demo"]["domain"] = "lab.invalid"
    for group in inventory["all"]["children"].values():
        next(iter(group["hosts"].values()))["private_interface"] = "eth1"
    (PROFILE / "inventory.yml").write_text(yaml.safe_dump(inventory))
    profile = yaml.safe_load(Path("profile.example.yml").read_text())
    profile.pop("replacement")
    for role, host in profile["nodes"].items():
        host["user"] = "root"
        host["host_key"] = ssh_key(role)
        ssh_key(host["key"])
    (PROFILE / "profile.yml").write_text(yaml.safe_dump(profile))
    return profile


def start(role, host, *, replacement=False, cpus=2):
    name = role + ("-new" if replacement else "")
    disk = DISKS / (name + ".raw")
    if disk.is_symlink() or not disk.is_file() or disk.stat().st_size:
        raise RuntimeError("Для запуска требуется новый пустой диск ВМ")
    with subprocess.Popen(["gzip", "-dc", "/vm/ubuntu.ext4.gz"], stdout=subprocess.PIPE) as unzip:
        subprocess.run(["dd", "bs=1M", "conv=sparse,nocreat", "status=none", f"of={disk}"],
                       stdin=unzip.stdout, check=True)
        if unzip.wait():
            raise RuntimeError("Ошибка чтения диска")
    command("truncate", "-s", "24G", disk)
    command("resize2fs", "-f", disk)
    network = LAB / (role + ".network")
    network.write_text(f"[Match]\nName=eth0\n[Network]\nAddress={host['address']}/24\nLinkLocalAddressing=no\n")
    hostname = LAB / (role + ".hostname")
    hostname.write_text(role.lower() + "\n")
    files = {f"{KEYS}/{name}": "/etc/ssh/ssh_host_ed25519_key",
             f"{KEYS}/{name}.pub": "/etc/ssh/ssh_host_ed25519_key.pub",
             f"{KEYS}/{host['key']}.pub": "/root/.ssh/authorized_keys",
             network: "/etc/systemd/network/10-wan.network", hostname: "/etc/hostname"}
    hostfile = LAB / (role + ".hosts")
    hostfile.write_text("127.0.0.1 localhost\n127.0.1.1 " + role.lower() + "\n")
    files[hostfile] = "/etc/hosts"
    batch = "rm /etc/hostname\nrm /etc/hosts\n" + "".join(f"write {src} {dst}\n" for src, dst in files.items())
    command("debugfs", "-w", "-f", "-", disk, data=batch.encode())
    ports = []
    for adapter, bridge in enumerate(("wan", "lan")):
        tap = f"{bridge}{ROLES.index(role)}"
        command("ip", "tuntap", "add", tap, "mode", "tap")
        command("ip", "link", "set", tap, "master", bridge)
        command("ip", "link", "set", tap, "up")
        mac = host["private_mac"] if adapter else host["private_mac"].replace("02:", "06:", 1)
        ports.extend(["-netdev", f"tap,id={tap},ifname={tap},script=no,downscript=no",
                      "-device", f"virtio-net-pci,netdev={tap},mac={mac}"])
    with (LAB / f"{name}.log").open("wb") as out:
        return subprocess.Popen([
            "qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "max", "-smp", str(cpus),
            "-m", "3072", "-display", "none", "-serial", "stdio", "-monitor", "none",
            "-kernel", "/vm/kernel", "-initrd", "/vm/initrd",
            "-append", "root=/dev/vda rw console=ttyS0 net.ifnames=0 panic=-1 quiet noresume",
            "-drive", f"file={disk},format=raw,if=virtio", "-device", "virtio-rng-pci",
            *(["-drive", f"file=/images/{role}.tar,format=raw,if=virtio,readonly=on"]
              if Path(f"/images/{role}.tar").is_file() else []),
            *ports], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)


def wait_ssh(role, host, deadline=220):
    until = time.monotonic() + deadline
    while time.monotonic() < until:
        try:
            with socket.create_connection((host["address"], 22), 2) as client:
                if client.recv(32).startswith(b"SSH-"):
                    return
        except OSError:
            pass
        time.sleep(2)
    raise RuntimeError(f"{role}: SSH не запустился")


def boot(*, app_cpus=2):
    profile = prepare()
    for role, host in profile["nodes"].items():
        start(role, host, cpus=app_cpus if role == "APP-01" else 2)
    for role, host in profile["nodes"].items():
        wait_ssh(role, host)
        print(f"{role} Ubuntu boot OK", flush=True)
    return profile
