"""Подключение контейнеров выпуска к PostgreSQL с проверкой имени сервера."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import os
import re
import ssl
import tempfile
from pathlib import Path

CA_PATH = "/run/pg-ca.pem"
_REHEARSAL = ContextVar("rehearsal", default=None)


@contextmanager
def rehearsal_directory():
    """Выдать исключение только для нового каталога на время локальной репетиции."""
    with tempfile.TemporaryDirectory(prefix="imageboard-rehearsal-") as folder:
        root = Path(folder)
        token = _REHEARSAL.set(root)
        try:
            yield root
        finally:
            _REHEARSAL.reset(token)


def postgres_ca(root):
    # При отсутствии локального УЦ остаётся системное хранилище доверия образов.
    source = root / "secrets/pg-ca.pem"
    if not os.path.lexists(source):
        return None
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 65536:
        raise ValueError("Недопустимый файл УЦ PostgreSQL")
    pem = source.read_text(encoding="ascii").strip() + "\n"
    if not re.fullmatch(r"-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+-----END CERTIFICATE-----\n", pem):
        raise ValueError("Нужен один открытый сертификат УЦ PostgreSQL")
    ssl.create_default_context(cadata=pem)
    # Файл 0600 владельца выпуска недоступен UID образов. Монтируем только
    # проверенный открытый PEM. Новый путь при ротации приводит к пересозданию API.
    public = pem.encode("ascii")
    path = root / "state" / ("pg-ca-" + hashlib.sha256(public).hexdigest() + ".pem")
    if not os.path.lexists(path):
        with path.open("xb") as out:
            out.write(public)
        path.chmod(0o444)
    if path.is_symlink() or not path.is_file() or path.read_bytes() != public:
        raise ValueError("Проверьте копию сертификата УЦ PostgreSQL")
    return path.resolve()


def is_rehearsal(root):
    """Исключения TLS разрешены только временному каталогу из rehearse.sandbox."""
    if root.name == "staging":
        return False
    if root == _REHEARSAL.get() and not root.is_symlink():
        return True
    raise ValueError("Неизвестное окружение выпуска")


def check_migration_tls(root):
    if is_rehearsal(root):
        return
    for line in (root / "roles.env").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not re.fullmatch(r"IMAGEBOARD_DSN_[A-Z_]+=postgres://ib_[a-z_]+:[^@/?#\s]+@"
                            r"[a-zA-Z0-9.-]+(?::[0-9]+)?/[a-zA-Z0-9_]+\?sslmode=verify-full", line):
            raise ValueError("Проверьте формат DSN и TLS всех ролей мигратора")
