"""Неизменяемый каталог команды APP. Изменять может только согласованная роль Ansible."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

BASE = Path("/opt/imageboard")
EMPTY = hashlib.sha256(b"").hexdigest()
ENTRY = "infrastructure/access/entry.sh"
FILES = (ENTRY, "infrastructure/release/app.yml", "infrastructure/release/postgres-ca.yml",
         "infrastructure/release/preview.yml", "infrastructure/release/migrator.yml",
         "infrastructure/release/migrator-ca.yml",
         *("scripts/release/" + name + ".py" for name in
           "bundle candidate deploy identity images postgres preview publish remote revision rollback schema stand traffic".split()))


def check(ok):
    if not ok:
        raise ValueError("Неверная ревизия файлов выпуска")


def payload(root):
    return {name: (root / name).read_text(encoding="utf-8") for name in FILES}


def descriptor(data):
    check(set(data) == set(FILES))
    hashes = {name: hashlib.sha256(content.encode()).hexdigest() for name, content in data.items()}
    return json.dumps(dict(format=1, files=hashes), sort_keys=True)


def revision(data):
    return hashlib.sha256(descriptor(data).encode()).hexdigest()


def contract(data):
    # Возврат выполняется уже новым обработчиком. Для прежней пары и мигратора
    # необходимы те же неизменённые спецификации Compose.
    compose = {name: data[name] for name in FILES if name.endswith(".yml")}
    return hashlib.sha256(json.dumps(compose, sort_keys=True).encode()).hexdigest()


def installed_contract(base, revision):
    check(re.fullmatch("[a-f0-9]{64}", revision))
    folder = base / revision
    verify(folder)
    return contract(payload(folder))


def trusted(path, uid, directory):
    s = path.lstat()
    check((stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink == 1)
          and s.st_uid == uid and s.st_mode & 0o7777 == (0o755 if directory or path.name == "entry.sh" else 0o644))


def verify(folder, uid=0):
    trusted(folder, uid, True)
    paths = {p.relative_to(folder).as_posix() for p in folder.rglob("*")}
    names = set(FILES)
    if "scripts/release/traffic.py" not in paths:
        names.discard("scripts/release/traffic.py")
    elif "infrastructure/release/migrator.yml" not in paths:
        raise ValueError("Неполный комплект переключения")
    if "infrastructure/release/migrator.yml" not in paths:
        names -= {"infrastructure/release/migrator.yml", "infrastructure/release/migrator-ca.yml"}
    if "scripts/release/preview.py" not in paths and "infrastructure/release/migrator.yml" not in paths:
        # Разрешаем прежний точный состав при чтении и возврате уже проверенного каталога.
        # Для записи нового descriptor и revision требуют полный FILES.
        names -= {"scripts/release/preview.py", "infrastructure/release/preview.yml"}
    dirs = {str(parent) for name in names for parent in Path(name).parents if str(parent) != "."}
    check(paths == names | dirs | {"bundle.json"})
    for name in paths:
        trusted(folder / name, uid, name in dirs)
    raw = (folder / "bundle.json").read_bytes()
    check(hashlib.sha256(raw).hexdigest() == folder.name)
    recorded = json.loads(raw)
    check(recorded.keys() == {"format", "files"} and recorded["format"] == 1
          and recorded["files"].keys() == names)
    for name in names:
        check(hashlib.sha256((folder / name).read_bytes()).hexdigest() == recorded["files"][name])


def smoke(folder):
    # Под uid выпуска, без доступа к выводу Compose или загрузки образов.
    code = """import sys
sys.path.insert(0, 'scripts/release')
import remote
from pathlib import Path
from deploy import compose, checked_config
from schema import migrator_command
import subprocess
root = Path('/srv/imageboard/staging')
checked_config(root)
compose(root, dict(images=dict(api='local/api:check', web='local/web:check')), 'config', '-q')
command, env = migrator_command(root, 'local/migrator:check')
subprocess.run([*command, 'config', '-q'], env=env, check=True, timeout=30)
"""
    subprocess.run(["/usr/sbin/runuser", "-u", "ib_release", "--", "/usr/bin/python3", "-IB", "-c", code],
                   cwd=folder, capture_output=True, check=True, timeout=60)


def verify_previous(folder, uid):
    """Однократная замена проверенного каталога Git DVP-151 и возврат при ошибке."""
    if not re.fullmatch("[0-9a-f]{40}", folder.name):
        check(re.fullmatch("[0-9a-f]{64}", folder.name))
        verify(folder, uid)
        return
    for path in (folder, folder / ".git", folder / ENTRY):
        check(path.resolve() == path and path.stat().st_uid == uid and not path.stat().st_mode & 0o022)
    check((folder / ".git").is_dir() and (folder / ENTRY).is_file()
          and (folder / ENTRY).stat().st_mode & 0o777 == 0o755)
    prefix = ["/usr/sbin/runuser", "-u", "ib_release", "--"] if folder.parent == BASE else []

    def git(*args):
        return subprocess.check_output([*prefix, "git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                                        "-c", "safe.directory=" + str(folder), *args],
                                       cwd=folder, stderr=subprocess.DEVNULL, timeout=30).strip()

    check(git("rev-parse", "HEAD").decode() == folder.name
          and git("ls-files", "--error-unmatch", ENTRY).decode() == ENTRY
          and not git("status", "--porcelain", "--untracked-files=all"))


def current(base):
    if base == BASE and base.exists():
        trusted(base, 0, True)
    link = base / "current"
    if not link.is_symlink():
        check(not link.exists())
        return EMPTY
    folder = link.resolve(strict=True)
    check(folder.parent == base)
    verify_previous(folder, base.stat().st_uid)
    return folder.name


def observe(base):
    active = current(base)
    marker = base / ".pending"
    pending = marker.exists()
    return dict(digest=active, raw=active, live=active != EMPTY, label="", pending=pending,
                checkpoint=hashlib.sha256(marker.read_bytes()).hexdigest() if pending else "")


def switch(base, target, ensure=lambda: None):
    link = base / "current"
    if target == EMPTY:
        ensure()
        link.unlink(missing_ok=True)
        return
    verify_previous(base / target, base.stat().st_uid)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        staged = Path(tmp) / "current"
        staged.symlink_to(target)
        ensure()
        staged.replace(link)


def change(base, phase, data, target, expected=EMPTY, *, ensure=lambda: None):
    check(re.fullmatch("[a-f0-9]{64}", target))
    marker = base / ".pending"
    active = current(base)
    if phase in ("finish", "rollback"):
        if not marker.exists():
            return
        before, after = marker.read_text().split()
        check(after == target and active in (before, after) and re.fullmatch("[a-f0-9]{40}(?:[a-f0-9]{24})?", before))
        if phase == "rollback" and active != before:
            switch(base, before, ensure)
        if phase == "finish":
            check(active == target)
        ensure()
        marker.unlink()
        return
    check(phase in ("install", "apply") and revision(data) == target)
    if marker.exists():
        before, after = marker.read_text().split()
        check(after == target and active in (before, after))
        if active == target:
            return
    if active == target:
        return
    check(active == expected and (phase == "apply" or active == EMPTY))
    folder = base / target
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            root = Path(tmp) / "files"
            for name, content in {**data, "bundle.json": descriptor(data)}.items():
                dest = root / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content.encode())
                dest.chmod(0o755 if name == ENTRY else 0o644)
            for path in [root, *root.rglob("*")]:
                if path.is_dir():
                    path.chmod(0o755)
            ensure()
            root.rename(folder)
    verify(folder, base.stat().st_uid)
    smoke(folder)
    if phase == "apply":
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            prepared = Path(tmp) / "marker"
            prepared.write_text(f"{active} {target}")
            ensure()
            prepared.replace(marker)
    switch(base, target, ensure)


if __name__ == "__main__":
    if sys.argv[1:] == ["observe"]:
        print(json.dumps(observe(BASE)))
    else:
        phase, target, old = sys.argv[1:]
        if not BASE.exists():
            BASE.mkdir(mode=0o755)
            BASE.chmod(0o755)
        trusted(BASE, 0, True)
        raw = sys.stdin.buffer.read().strip()
        data = json.loads(base64.b64decode(raw, validate=True)) if raw else None
        change(BASE, phase, data, target, old)
