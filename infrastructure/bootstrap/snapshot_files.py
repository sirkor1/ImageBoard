"""Один список разрешённых файлов для локальной копии и отправки с APP."""
KEY = r"(?:key-[0-9a-f-]{36}|revocation-[0-9a-z-]+)\.xml"
VERSION = r"v[0-9]+\.[0-9]+\.[0-9]+"
HISTORY = (r"(?:(?:initial|attempt|installation|current|previous|schema)\.json|events\.jsonl"
           rf"|verified/{VERSION}/(?:manifest\.json|notes\.md|verification\.json)"
           rf"|published/{VERSION}\.json"
           r"|(?:requests|approvals)/[0-9a-f]{64}\.json|reconciled/[0-9a-f]{32}\.json)")
DIAGNOSTICS = r"(?:remote\.log|recovery-sync|pg-ca-[0-9a-f]{64}\.pem)"
DIRECTORY = rf"(?:verified(?:/{VERSION})?|published|requests|approvals|reconciled)"

# Проверяем имена до чтения файлов. Временный файл записи или неизвестное
# состояние требуют сверки. Команда выполняется только на APP.
EXPORT = f"{KEY=!r}\n{HISTORY=!r}\n{DIAGNOSTICS=!r}\n{DIRECTORY=!r}\n" + r"""
from pathlib import Path
import json, os, pwd, re, stat, sys
history = Path('/srv/imageboard/staging/state')
keys = Path('/var/lib/docker/volumes') / sys.argv[1] / '_data'

def check(ok):
    if not ok:
        raise ValueError("recovery_export")

def invalid(exc):
    raise exc

def files(root, uid, allowed):
    check(root.is_dir() and root.resolve() == root)
    result = {}
    remaining = 32*1024**2
    for folder, dirs, names, fd in os.fwalk(root, onerror=invalid):
        check(os.fstat(fd).st_uid == uid)
        base = Path(folder).relative_to(root)
        for directory in dirs:
            info = os.stat(directory, dir_fd=fd, follow_symlinks=False)
            check(root == history and re.fullmatch(DIRECTORY, str(base / directory))
                  and stat.S_ISDIR(info.st_mode) and info.st_uid == uid)
        for name in names:
            path = str(base / name)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            check(stat.S_ISREG(info.st_mode) and info.st_uid == uid and info.st_nlink == 1)
            if root == history and re.fullmatch(DIAGNOSTICS, path):
                continue
            check(re.fullmatch(allowed, path) and info.st_size <= remaining)
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as source:
                opened = os.fstat(source.fileno())
                check(os.path.samestat(info, opened) and opened.st_nlink == 1 and opened.st_uid == uid)
                raw = source.read(remaining + 1)
                check(len(raw) == info.st_size)
            remaining -= len(raw)
            result[path] = raw.decode("utf-8")
    return result

check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", sys.argv[1]))
mode = sys.argv[2] if len(sys.argv) > 2 else "both"
data = {}
if mode in ("keys", "both"):
    data["keys"] = files(keys,1654,KEY)
if mode in ("history", "both"):
    data["history"] = files(history, pwd.getpwnam('ib_release').pw_uid, HISTORY)
print(json.dumps(data))
"""
