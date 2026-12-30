"""Входные данные миграций из коммита кандидата."""
import json
import os
from pathlib import PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory

from schema import migration, validate_catalog

ORIGIN = "https://github.com/sirkor1/ImageBoard.git"
PROTOCOL = "https"
INDEX = "infrastructure/release/migrations.json"
SQL = re.compile(r"(?:database/bootstrap|src/Modules/[^/]+/Persistence/Migrations)/[^/]+\.sql")


def git(folder, *args):
    # Не наследуем токены, пользовательские настройки, перенаправления URL или чужой GIT_DIR.
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL=PROTOCOL)
    return subprocess.check_output(["git", "-C", folder, *args], env=env, timeout=90)


def read_catalog(folder, sha, *, policies=None):
    listing = git(folder, "ls-tree", "-rlz", sha, "--", INDEX, "database/bootstrap", "src/Modules")
    reviews = None
    entries = []
    for row in listing.split(b"\0"):
        if not row:
            continue
        meta, name = row.split(b"\t", 1)
        path = name.decode("utf-8")
        if path != INDEX and not SQL.fullmatch(path):
            continue
        mode, kind, oid, size = meta.split()
        if mode not in (b"100644", b"100755") or kind != b"blob" or int(size) > 2**20:
            raise ValueError("Для проверки SQL нужен обычный файл до 1 МиБ")
        raw = git(folder, "cat-file", "blob", oid.decode("ascii")).decode("utf-8")
        if path == INDEX:
            reviews = json.loads(raw)
        else:
            # Те же переводы строк, что у Path.read_text при сборке кандидата.
            sql = raw.replace("\r\n", "\n").replace("\r", "\n")
            entries.append(migration(PurePosixPath(path), sql))
    return validate_catalog(reviews, entries, policies)


def checked_catalog(sha):
    """Читаем только данные из коммита OIDC, без checkout, подмодулей и исполнения его файлов."""
    if not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("Нужен полный SHA коммита")
    with TemporaryDirectory() as folder:
        git(folder, "init", "-q", "--bare", "--template=")
        git(folder, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--depth=1", ORIGIN, sha)
        if git(folder, "rev-parse", "--verify", "FETCH_HEAD^{commit}").decode().strip() != sha:
            raise ValueError("Получен другой коммит")
        return read_catalog(folder, sha)
