"""Приёмник MON-01. Запуск через systemd, проверка архива также доступна отдельно."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

STORE = Path("/var/lib/imageboard-backup")
METRICS = Path("/var/lib/imageboard-text/backup.prom")
LIMIT = 10_000_000_000
RESERVE = 10_000_000_000
TIMEOUT = 40 * 60  # У systemd остаётся пять минут на завершение и метрики.
ARCHIVE = re.compile(r"(\d{19})-([0-9a-f]{64})\.dump\.age")
HEADER = b"age-encryption.org/v1\n"


class Rejected(Exception):
    """Фиксированный код для журнала без сообщения SSH и содержимого потока."""


def available(root):
    return shutil.disk_usage(root).free


def archives(root):
    return sorted(p for p in root.iterdir()
                  if ARCHIVE.fullmatch(p.name) and not p.is_symlink() and p.is_file())


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path):
    match = ARCHIVE.fullmatch(path.name)
    if not match or path.is_symlink() or checksum(path) != match[2]:
        raise Rejected("checksum")


@contextmanager
def exclusive(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def expired(signum, frame):
    raise Rejected("timeout")


def receive(root, cmd, incoming):
    used = sum(p.stat().st_size for p in root.iterdir() if p.is_file())
    digest = hashlib.sha256()
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as source:
        previous = signal.signal(signal.SIGALRM, expired)
        try:
            signal.alarm(TIMEOUT)
            with incoming.open("xb", buffering=0) as out:
                os.fchmod(out.fileno(), 0o600)
                first = True
                while chunk := source.stdout.read(1024 * 1024):
                    if first and not chunk.startswith(HEADER):
                        raise Rejected("invalid_stream")
                    first = False
                    used += len(chunk)
                    if used > LIMIT or available(root) < RESERVE + len(chunk):
                        raise Rejected("disk_budget")
                    if out.write(chunk) != len(chunk):
                        raise Rejected("short_write")
                    digest.update(chunk)
                if source.wait() != 0 or first:
                    raise Rejected("source_failed")
                os.fsync(out.fileno())
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            if source.poll() is None:
                source.kill()
    if available(root) < RESERVE:
        raise Rejected("disk_budget")
    if checksum(incoming) != digest.hexdigest():
        raise Rejected("checksum")
    return digest.hexdigest()


def report(metrics, files, ok, started):
    lines = []
    if files:
        lines.append(f"imageboard_backup_last_success_seconds {int(files[-1].name[:19]) // 10**9}")
    lines.extend([f"imageboard_backup_last_run_success {int(ok)}",
                  f"imageboard_backup_duration_seconds {time.monotonic() - started:.3f}",
                  f"imageboard_backup_archives {len(files)}"])
    temporary = metrics.with_suffix(".tmp")
    temporary.write_text("\n".join(lines) + "\n")
    temporary.chmod(0o644)
    temporary.replace(metrics)


def run(root, metrics, keep, cmd):
    if not 3 <= keep <= 7:
        raise ValueError("retention")
    started = time.monotonic()
    with exclusive(root) as directory:
        incoming = root / ".incoming"
        try:
            incoming.unlink(missing_ok=True)
            prior = archives(root)
            stamp = time.time_ns()
            if prior and int(prior[-1].name[:19]) >= stamp:
                raise Rejected("clock")
            digest = receive(root, cmd, incoming)
            result = root / f"{stamp}-{digest}.dump.age"
            incoming.rename(result)
            os.fsync(directory)
            for old in prior[:max(0, len(prior) + 1 - keep)]:
                old.unlink()
            os.fsync(directory)
        except (Rejected, OSError):
            incoming.unlink(missing_ok=True)
            report(metrics, archives(root), False, started)
            raise
        report(metrics, archives(root), True, started)
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", type=int, choices=range(3, 8), default=7)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.verify:
        verify(args.verify)
        return
    path = run(STORE, METRICS, args.keep,
               ["/usr/bin/ssh", "-F", "/etc/imageboard-backup/client.conf", "-nT", "source"])
    print("backup outcome=success id=" + path.name[:19])


if __name__ == "__main__":
    try:
        main()
    except (Rejected, OSError) as exc:
        reason = str(exc) if isinstance(exc, Rejected) else type(exc).__name__
        print("backup outcome=failed reason=" + reason, file=sys.stderr)
        sys.exit(1)
