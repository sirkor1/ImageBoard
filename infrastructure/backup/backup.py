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
PROTECTED = Path("/etc/imageboard-backup/keep.archive")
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


def receive(root, cmd, incoming, prior, retry):
    used = sum(p.stat().st_size for p in root.iterdir() if p.is_file())
    digest = hashlib.sha256()
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as source:
        previous = signal.signal(signal.SIGALRM, expired)
        try:
            signal.alarm(TIMEOUT)
            source.stdin.write(b"retry\n" if retry else f"scheduled {int(time.time())}\n".encode())
            source.stdin.close()
            line = source.stdout.readline(100)
            if line in (b"WAIT\n", b"BUSY\n"):
                raise Rejected("interval" if line == b"WAIT\n" else "ddl_busy")
            match = re.fullmatch(rb"(IB1|DONE) ([1-9][0-9]{18})-([a-f0-9]{64})\n", line)
            if not match:
                raise Rejected("source_failed")
            stamp = int(match[2])
            expected = match[3].decode()
            result = root / f"{stamp}-{expected}.dump.age"
            if stamp > time.time_ns() + 30 * 10**9 or (prior and result != prior[-1]
                    and stamp <= int(prior[-1].name[:19])):
                raise Rejected("clock")
            if match[1] == b"DONE":
                if not retry or not prior or result != prior[-1] or source.wait():
                    raise Rejected("unknown_receipt")
                verify(result)
                return result
            if result in prior:
                verify(result)
                # При обрыве обратного ответа повторно принимаем поток без выделения места.
                while chunk := source.stdout.read(1024 * 1024):
                    digest.update(chunk)
                if source.wait() or digest.hexdigest() != expected:
                    raise Rejected("checksum")
                return result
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
    if digest.hexdigest() != expected or checksum(incoming) != expected:
        raise Rejected("checksum")
    return result


def acknowledge(cmd, path):
    try:
        response = subprocess.run(cmd, input=f"ack {path.name[:-9]}\n".encode(),
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    except subprocess.TimeoutExpired:
        raise Rejected("ack_failed") from None
    if response.returncode != 0 or response.stdout != b"OK\n":
        raise Rejected("ack_failed")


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


def run(root, metrics, keep, cmd, retry=False):
    if not 3 <= keep <= 7:
        raise ValueError("retention")
    started = time.monotonic()
    with exclusive(root) as directory:
        incoming = root / ".incoming"
        try:
            incoming.unlink(missing_ok=True)
            prior = archives(root)
            result = receive(root, cmd, incoming, prior, retry)
            if result not in prior:
                if result.is_symlink() or result.exists():
                    raise Rejected("invalid_target")
                incoming.rename(result)
            os.fsync(directory)
            acknowledge(cmd, result)
            files = archives(root)
            if len(files) > keep:
                for path in files:
                    verify(path)
                pinned = PROTECTED.read_text().strip() if PROTECTED.exists() else ""
                if pinned and (not ARCHIVE.fullmatch(pinned) or root / pinned not in files):
                    raise Rejected("protected_point_missing")
                candidates = [p for p in files if p.name != pinned]
                for old in candidates[:len(files) - keep]:
                    old.unlink()
                os.fsync(directory)
            # Успешная доставка вчерашней точки не расходует сегодняшнее окно,
            # даже если после позднего старта ещё не прошло 24 часа.
            now = time.time_ns() // 10**9
            window = now - (now - 7200) % 86400
            if not retry and int(result.name[:19]) // 10**9 < window:
                raise Rejected("overdue")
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
    parser.add_argument("--retry", action="store_true")
    parser.add_argument("--finalize", action="store_true")
    parser.add_argument("--restored", action="store_true")
    args = parser.parse_args()
    if args.restored:
        with exclusive(STORE):
            files = archives(STORE)
            for path in files:
                verify(path)
            report(METRICS, files, bool(files), time.monotonic())
        return
    if args.finalize:
        # При SIGKILL или аварии systemd вызывает ExecStopPost после остановки процесса.
        if os.environ.get("SERVICE_RESULT") in ("signal", "timeout", "core-dump", "oom-kill", "watchdog"):
            with exclusive(STORE):
                report(METRICS, archives(STORE), False, time.monotonic())
        return
    if args.verify:
        verify(args.verify)
        return
    path = run(STORE, METRICS, args.keep,
               ["/usr/bin/ssh", "-F", "/etc/imageboard-backup/client.conf", "-T", "source"], retry=args.retry)
    print("backup outcome=success id=" + path.name[:19])


if __name__ == "__main__":
    try:
        main()
    except (Rejected, OSError) as exc:
        reason = str(exc) if isinstance(exc, Rejected) else type(exc).__name__
        print("backup outcome=failed reason=" + reason, file=sys.stderr)
        sys.exit(75 if isinstance(exc, BlockingIOError) or reason in ("interval", "ddl_busy", "overdue") else 1)
