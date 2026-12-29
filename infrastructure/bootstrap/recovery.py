"""Внешняя копия состояния APP и проверка непрерывности пользовательского сеанса."""
import hashlib
from http.cookies import SimpleCookie
import json
import re
import shlex
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from control import fingerprint
from inputs import require, read_yaml
from install import inspect
from operations import Blocked, save

# Только данные, необходимые для возврата последнего проверенного состояния.
# stdout команды читается через SSH в память доверенного ПК, не в журнал.
EXPORT = r"""
from pathlib import Path
import json, pwd, sys
history = Path('/srv/imageboard/staging/state')
keys = Path('/var/lib/docker/volumes') / sys.argv[1] / '_data'
def files(root, uid):
    assert root.is_dir() and root.resolve() == root and root.stat().st_uid == uid
    result = {}
    size = 0
    for entry in root.rglob('*'):
        assert not entry.is_symlink() and entry.stat().st_uid == uid
        if entry.is_dir():
            continue
        size += entry.stat().st_size
        assert entry.is_file() and entry.stat().st_nlink == 1 and size <= 32*1024**2
        result[str(entry.relative_to(root))] = entry.read_text()
    return result
print(json.dumps(dict(history=files(history, pwd.getpwnam('ib_release').pw_uid), keys=files(keys,1654))))
"""

KEY = r"(?:key-[0-9a-f-]{36}|revocation-[0-9a-z-]+)\.xml"
HISTORY = (r"(?:(?:initial|attempt|installation|current|previous|schema)\.json|events\.jsonl"
           r"|verified/v\d+\.\d+\.\d+/(?:manifest\.json|notes\.md|verification\.json)"
           r"|published/v\d+\.\d+\.\d+\.json)")


def validate(bundle, release):
    history, keys = bundle["history"], bundle["keys"]
    require(keys and any(k.startswith("key-") for k in keys) and
            all(re.fullmatch(KEY, k) and v.strip() for k, v in keys.items()), "protection_keys")
    require({"events.jsonl", "current.json", "schema.json"} <= history.keys() and
            all(re.fullmatch(HISTORY, k) for k in history), "release_history")
    require(bundle["sum"] == fingerprint([keys, history]), "recovery_checksum")
    try:
        event = json.loads(history["events.jsonl"].splitlines()[-1])
        require(json.loads(history["current.json"]) == release and
                json.loads(history["schema.json"]) == release["schema"] and
                event["result"] == "verified" and event["actualVersion"] == release["version"],
                "release_history")
    except (ValueError, IndexError, KeyError):
        raise Blocked("release_history") from None


def export(app, demo):
    raw = inspect(app, shlex.join(["python3", "-I", "-c", EXPORT, demo["keys"]]), "recovery_export")
    data = json.loads(raw)
    # postgres_ca создаёт общедоступную копию сертификата с mode 0444 из проверенного источника.
    # Перенос в составе закрытой истории с mode 0600 лишил бы контейнеры доступа к УЦ.
    data["history"] = {name: content for name, content in data["history"].items()
                       if not re.fullmatch(r"pg-ca-[0-9a-f]{64}\.pem", name)}
    data["sum"] = fingerprint([data["keys"], data["history"]])
    return data


def request(domain, path, cookie="", body=None):
    req = Request("https://" + domain + "/api/" + path,
                  data=json.dumps(body).encode() if body is not None else None,
                  headers={"Content-Type": "application/json", "Origin": "https://" + domain})
    if cookie:
        req.add_unredirected_header("Cookie", "ImageBoard.Session=" + cookie)
    try:
        with urlopen(req, timeout=20) as reply:
            require(reply.url == req.full_url, "probe_redirect")
            return json.load(reply), reply.headers.get("Set-Cookie", "")
    except (OSError, ValueError):
        raise Blocked("continuity:" + path.split("?")[0].replace("/", "_")) from None


def login_probe(domain, credentials):
    require(credentials.keys() == {"username", "password"}, "probe_credentials")
    user, header = request(domain, "identity/session", body=credentials)
    cookies = SimpleCookie(header)
    require("ImageBoard.Session" in cookies, "session_cookie")
    cookie = cookies["ImageBoard.Session"].value
    page, _ = request(domain, "feed/fresh?limit=1", cookie)
    require(page.get("nextCursor"), "probe_needs_two_visible_posts")
    return dict(user=user["userId"], cookie=cookie, cursor=page["nextCursor"], domain=domain)


def check_probe(domain, probe):
    require(probe["domain"] == domain, "probe_domain")
    user, _ = request(domain, "identity/session", probe["cookie"])
    require(user["userId"] == probe["user"], "session_changed")
    page, _ = request(domain, "feed/fresh?" + urlencode(dict(limit=1, cursor=probe["cursor"])), probe["cookie"])
    require("items" in page and "nextCursor" in page, "cursor_rejected")


def dump_attempt(db, previous):
    value = inspect(db, """stamp=/var/lib/imageboard-last-dump
test ! -L "$stamp"
if test -e "$stamp"; then cat "$stamp"; fi""", "last_dump")
    require(not value or re.fullmatch("[0-9]{10}", value), "dump_stamp")
    current = int(value) if value else None
    require(previous is None or (current is not None and current >= previous), "attempt_regression")
    return current


def capture(state, lock, app, demo, release=None, *, db=None):
    path = state / "recovery.json"
    require(not path.is_symlink(), "recovery_link")
    previous = json.loads(path.read_text()) if path.exists() else {}
    credentials = state.parent / "continuity.yml"
    probe = previous.get("probe")
    if credentials.exists():
        try:
            if probe:
                check_probe(demo["domain"], probe)
        except Blocked:
            probe = None
        if not probe:
            probe = login_probe(demo["domain"], read_yaml(credentials))
    data = export(app, demo)
    if release is None:
        release = json.loads(data["history"]["current.json"])
    validate(data, release)
    data.update(probe=probe, host=app.revision)
    if db is not None:
        data["last_attempt_at"] = dump_attempt(db, previous.get("last_attempt_at"))
    if previous != data:
        save(path, lock, data)


def archives(folder):
    require(not folder.is_symlink(), "archive_link")
    result = []
    if folder.exists():
        for path in sorted(folder.iterdir()):
            name = re.fullmatch(r"(\d{19})-([0-9a-f]{64})\.dump\.age", path.name)
            require(name and path.is_file() and not path.is_symlink(), "archive_filename")
            with path.open("rb") as stream:
                require(stream.readline(64) == b"age-encryption.org/v1\n", "archive_header")
                stream.seek(0)
                require(hashlib.file_digest(stream, "sha256").hexdigest() == name[2], "archive_checksum")
            result.append(path.name)
    return result


def unpack(bundle, folder):
    for group in ("history", "keys"):
        for name, content in bundle[group].items():
            path = folder / group / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(mode=0o600)
            path.write_text(content)
