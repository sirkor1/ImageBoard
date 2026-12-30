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

KEY = r"(?:key-[0-9a-f-]{36}|revocation-[0-9a-z-]+)\.xml"
VERSION = r"v[0-9]+\.[0-9]+\.[0-9]+"
HISTORY = (r"(?:(?:initial|attempt|installation|current|previous|schema)\.json|events\.jsonl"
           rf"|verified/{VERSION}/(?:manifest\.json|notes\.md|verification\.json)"
           rf"|published/{VERSION}\.json"
           r"|(?:requests|approvals)/[0-9a-f]{64}\.json|reconciled/[0-9a-f]{32}\.json)")
DIAGNOSTICS = r"(?:remote\.log|pg-ca-[0-9a-f]{64}\.pem)"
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
print(json.dumps(dict(history=files(history, pwd.getpwnam('ib_release').pw_uid, HISTORY), keys=files(keys,1654,KEY))))
"""


def checksum(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def validate_records(history, events):
    """Связать журнал, запросы и опубликованные версии, включая ранее отменённые запуски."""
    requests = {}
    returned = {}
    releases = {}
    installation = json.loads(history["installation.json"]) if "installation.json" in history else None
    if installation is not None:
        require(installation in events and installation["operation"] == "release"
                and installation["result"] == "verified" and installation["source"] is None,
                "installation_history")
    for entry in events:
        if entry.get("operation") == "release" and entry["result"] == "verified" and entry != installation:
            require(entry["run"] not in releases, "duplicate_release")
            releases[entry["run"]] = entry
        if "failedRun" in entry:
            require(entry["operation"] == "rollback" and entry["result"] == "verified"
                    and entry["failedRun"] not in returned, "rollback_history")
            returned[entry["failedRun"]] = entry
    for name, content in history.items():
        group, _, filename = name.partition("/")
        if group not in ("requests", "approvals", "reconciled"):
            continue
        record = json.loads(content)
        if group == "approvals":
            require(re.fullmatch(r"[0-9]{19}-[0-9a-f]{64}\.dump\.age", record["archive"])
                    and filename == record["archive"][20:84] + ".json" and record["approval"]
                    and record["report"], "approval_history")
        elif group == "reconciled":
            require(filename == record["incident"] + ".json" and record["confirmed"]
                    and record["reconciliation"], "reconciliation_history")
            if "archive" in record:
                require("approvals/" + record["archive"][20:84] + ".json" in history, "approval_history")
        else:
            run = record["run"]
            require(filename == checksum(run) + ".json" and re.fullmatch(VERSION, record["version"])
                    and set(record["inputs"]) == {"manifest.json", "notes.md"}
                    and all(re.fullmatch("[0-9a-f]{64}", v) for v in [record["plan"], *record["inputs"].values()]),
                    "release_request")
            if "recovery" in record:
                proof = returned.pop(run)
                require(record["recovery"] == dict(run=proof["run"], version=proof["target"],
                                                   finished=proof["finished"])
                        and proof["source"] == record["version"], "rollback_history")
            requests[run] = record
    require(not returned, "rollback_history")
    require(set(releases) == {run for run, request in requests.items() if "recovery" not in request},
            "release_request")
    published = {}
    for name, content in history.items():
        if not name.startswith("published/"):
            continue
        manifest = json.loads(content)
        version = manifest["version"]
        folder = "verified/" + version + "/"
        request = requests[manifest["run"]]
        verified = json.loads(history[folder + "verification.json"])
        require(verified == releases.pop(manifest["run"])
                and name == "published/" + version + ".json" and request["version"] == version
                and "recovery" not in request and verified["result"] == "verified"
                and verified["run"] == manifest["run"] and verified["actualVersion"] == version
                and json.loads(history[folder + "manifest.json"]) == manifest
                and request["plan"] == fingerprint(dict(manifest=manifest, notes=history[folder + "notes.md"]))
                and all(checksum(history[folder + k]) == v for k, v in request["inputs"].items()),
                "published_history")
        published[version] = manifest
    require(not releases, "published_history")
    for name in history:
        if name.startswith("verified/"):
            require("published/" + name.split("/")[1] + ".json" in history, "publication_pending")
    return published, requests, installation


def bind(bundle, installation, host):
    """Контрольная сумма связывает локальную копию с журналом конкретного стенда."""
    data = dict(bundle, format=2, installation=installation, host=host, generation=fingerprint(bundle["keys"]))
    data["binding"] = fingerprint([2, installation, host, data["generation"], data["sum"]])
    return data


def validate(bundle, release, *, installation=None):
    from schema import compatible
    try:
        history, keys = bundle["history"], bundle["keys"]
        require(keys and any(k.startswith("key-") for k in keys) and
                all(re.fullmatch(KEY, k) and v.strip() for k, v in keys.items()), "protection_keys")
        require({"events.jsonl", "current.json", "schema.json"} <= history.keys() and
                all(re.fullmatch(HISTORY, k) for k in history), "release_history")
        require(bundle["sum"] == fingerprint([keys, history]), "recovery_checksum")
        if "format" in bundle:
            require(bundle["format"] == 2 and bundle["generation"] == fingerprint(keys), "recovery_format")
            if installation is not None or "binding" in bundle:
                require(bundle["installation"] and bundle["host"] and
                        (installation is None or installation == bundle["installation"]) and
                        bundle == bind(bundle, bundle["installation"], bundle["host"]), "foreign_recovery")
        else:
            require(not ({"installation", "binding", "generation"} & bundle.keys()) and
                    not any(k.startswith(("requests/", "approvals/", "reconciled/")) for k in history),
                    "recovery_format")
        require(history["events.jsonl"].endswith("\n"), "truncated_history")
        events = [json.loads(line) for line in history["events.jsonl"].splitlines()]
        event = events[-1]
        require(json.loads(history["current.json"]) == release and
                event["result"] == "verified" and event["actualVersion"] == release["version"],
                "release_history")
        published, requests, first = validate_records(history, events)
        if first is not None and not published:
            require(first["run"] == release["run"] and first["actualVersion"] == release["version"]
                    and first["target"] == release["version"], "installation_history")
        elif published or release.get("build"):
            require(published[release["version"]] == release, "published_history")
        if bundle.get("format") == 2:
            attempt = json.loads(history["attempt.json"])
            if attempt != release and attempt != published.get(attempt["version"]):
                request = requests[attempt["run"]]
                require("recovery" in request and request["version"] == attempt["version"] and
                        request["inputs"]["manifest.json"] == checksum(history["attempt.json"]), "release_attempt")
        schema = json.loads(history["schema.json"])
        if schema != release["schema"]:
            require(bundle.get("format") == 2 and event["operation"] == "rollback"
                    and compatible(release["schema"], schema)
                    and any(item["schema"] == schema for item in published.values()), "different_schema")
    except (ValueError, IndexError, KeyError, TypeError, AttributeError):
        raise Blocked("release_history") from None


def export(app, demo):
    raw = inspect(app, shlex.join(["python3", "-I", "-c", EXPORT, demo["keys"]]), "recovery_export")
    data = json.loads(raw)
    # postgres_ca создаёт общедоступную копию сертификата с mode 0444 из проверенного источника.
    # Перенос в составе закрытой истории с mode 0600 лишил бы контейнеры доступа к УЦ.
    data["history"] = {name: content for name, content in data["history"].items()
                       if not re.fullmatch(r"pg-ca-[0-9a-f]{64}\.pem", name)}
    data.update(format=2, generation=fingerprint(data["keys"]), sum=fingerprint([data["keys"], data["history"]]))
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


def capture(state, lock, app, demo, release=None, *, db=None, installation):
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
    data = bind(export(app, demo), installation, app.revision)
    if release is None:
        release = json.loads(data["history"]["current.json"])
    validate(data, release, installation=installation)
    data.update(probe=probe)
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
