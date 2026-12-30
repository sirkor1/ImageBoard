"""Зашифрованные поколения ключей и истории APP. На MON разрешена только приёмка."""
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


CONFIG = Path("/etc/imageboard-recovery")
CACHE = Path("/var/lib/imageboard-recovery")
LIMIT = 72 * 1024**2
HEADER = b"age-encryption.org/v1\n"


def check(ok):
    if not ok:
        raise ValueError("recovery_store")


def encoded(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, content, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        try:
            file.write(content)
            file.flush()
            os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())
            tmp.replace(path)
            fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            tmp.unlink(missing_ok=True)


def receive(folder, operation, stream):
    match = re.fullmatch(r"(check|put) (keys|history) ([0-9a-f]{64})", operation)
    check(match)
    command, kind, expected = match.groups()
    path = folder / (kind + ".age")
    check(not path.is_symlink())
    if command == "put":
        data = stream.read(LIMIT + 1)
        check(len(data) <= LIMIT and data.startswith(HEADER) and sha(data) == expected)
        atomic(path, data)
    if path.is_file() and path.stat().st_size <= LIMIT and sha(path.read_bytes()) == expected:
        return expected
    return "missing"


def payload(config, kind, data):
    return dict(format=1, installation=config["installation"], host=config["host"],
                recipient=config["recipient"], kind=kind, data=data)


def mac(config, raw):
    return hmac.digest(bytes.fromhex(config["mac"]), raw, "sha256").hex()


def sync(folder, config, kind, data, transfer):
    """Повтор после обрыва использует тот же шифротекст. Квитанция подтверждает запись на MON."""
    check(kind in ("keys", "history"))
    packet = payload(config, kind, data)
    tag = mac(config, encoded(packet))
    cache = folder / (kind + ".packet")
    if cache.exists():
        saved, digest, body = cache.read_bytes().split(b"\n", 2)
        check(body.startswith(HEADER) and sha(body).encode() == digest)
    else:
        saved = None
    if saved != tag.encode():
        body = subprocess.run(["age", "-r", config["recipient"]], input=encoded(dict(packet, mac=tag)),
                              capture_output=True, check=True, timeout=60).stdout
        check(body.startswith(HEADER) and len(body) <= LIMIT)
        atomic(cache, tag.encode() + b"\n" + sha(body).encode() + b"\n" + body)
    digest = sha(body)
    request = kind + " " + digest
    if transfer("check " + request, b"") != digest:
        check(transfer("put " + request, body) == digest)
    return digest


def open_packet(config, identity, kind, content):
    check(len(content) <= LIMIT and content.startswith(HEADER))
    decrypted = subprocess.run(["age", "-d", "-i", identity], input=content, capture_output=True, timeout=90)
    check(decrypted.returncode == 0)
    packet = json.loads(decrypted.stdout)
    signature = packet.pop("mac")
    check(hmac.compare_digest(mac(config, encoded(packet)), signature)
          and packet == payload(config, kind, packet["data"]))
    return packet["data"]


def open_bundle(config, identity, encrypted_keys, encrypted_history):
    history = open_packet(config, identity, "history", encrypted_history)
    check(history["keys"] == sha(encrypted_keys))
    return dict(history=history["files"], keys=open_packet(config, identity, "keys", encrypted_keys))


def transfer(operation, data):
    return subprocess.run(["ssh", "-T", "-F", CONFIG / "ssh", "recovery", operation], input=data,
                          capture_output=True, check=True, timeout=45).stdout.decode("ascii").strip()


def send():
    # Корневой каталог программы установлен Ansible, Python запущен с -I.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from snapshot_files import EXPORT
    config = json.loads((CONFIG / "app.json").read_text())
    config.update(mac=(CONFIG / "mac").read_text().strip(), recipient=(CONFIG / "recipient").read_text().strip())

    def collect(kind):
        result = subprocess.run([sys.executable, "-I", "-c", EXPORT, config["volume"], kind],
                                capture_output=True, check=True, timeout=45)
        return json.loads(result.stdout)[kind]

    with (CACHE / "send.lock").open("a") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX)
        keys = collect("keys")
        check(keys and any(name.startswith("key-") for name in keys))
        key_hash = sync(CACHE, config, "keys", keys, transfer)
        # Ротация не ждёт завершения выкладки. Историю экспортируем под общей блокировкой.
        root = Path("/srv/imageboard/staging")
        fd = os.open(root / "environment.lock", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as lock:
            check(stat.S_ISREG(os.fstat(fd).st_mode))
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            if any((root / "state" / name).exists() for name in
                   ("pending-release.json", "uncertain.json", "schema-request.json")):
                return
            challenge = root / "state/recovery-sync"
            token = None
            if challenge.exists():
                fd = os.open(challenge, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as stream:
                    check(stat.S_ISREG(os.fstat(fd).st_mode))
                    token = json.loads(stream.read(128))
                    check(re.fullmatch(r"[a-f0-9]{64}", token))
            history = collect("history")
            check("current.json" in history and "events.jsonl" in history)
        # Сеть и шифрование не удерживают блокировку выпуска.
        snapshot = dict(files=history, keys=key_hash)
        receipt = sync(CACHE, config, "history", snapshot, transfer)
        check(keys == collect("keys"))
        atomic(CACHE / "receipt.json", encoded(dict(keys=key_hash, history=receipt)))
        if token:
            atomic(Path("/var/lib/imageboard-ack/confirmed.json"), encoded(token), 0o644)


def main():
    os.umask(0o077)
    if sys.argv[1:] == ["receive"]:
        with (CACHE / "receive.lock").open("a") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            print(receive(CACHE, os.getenv("SSH_ORIGINAL_COMMAND", ""), sys.stdin.buffer))
    elif sys.argv[1:] == ["send"]:
        send()
    else:
        raise ValueError("recovery_mode")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("recovery_store_failed")
