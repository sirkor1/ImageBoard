"""Внешняя копия состояния APP и проверка непрерывности пользовательского сеанса."""
import base64
import hashlib
import subprocess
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

from snapshot_files import EXPORT, HISTORY, KEY, VERSION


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
    require(all(run in releases or "recovery" in request for run, request in requests.items()), "release_request")
    published = {}
    checked = {}
    for run, verified in releases.items():
        request = requests[run]
        version = request["version"]
        folder = "verified/" + version + "/"
        manifest = json.loads(history[folder + "manifest.json"])
        require(verified == json.loads(history[folder + "verification.json"])
                and manifest["version"] == verified["actualVersion"] == version and manifest["run"] == run
                and request["plan"] == fingerprint(dict(manifest=manifest, notes=history[folder + "notes.md"]))
                and all(checksum(history[folder + k]) == v for k, v in request["inputs"].items()),
                "published_history")
        checked[version] = manifest
        if "recovery" in request:
            # Проверенная пара могла быть возвращена до публикации. Журнал и схема остаются на MON.
            require(manifest["previousRelease"] == verified["source"] == request["recovery"]["version"]
                    and manifest["previousRelease"] in published,
                    "rollback_history")
        else:
            require(json.loads(history["published/" + version + ".json"]) == manifest, "published_history")
            published[version] = manifest
    for name in history:
        if name.startswith("verified/"):
            require(name.split("/")[1] in checked, "publication_pending")
        if name.startswith("published/"):
            require(name.split("/")[1].removesuffix(".json") in published, "published_history")
    return published, checked, requests, installation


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
        published, checked, requests, first = validate_records(history, events)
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
                    and any(item["schema"] == schema for item in checked.values()), "different_schema")
    except (ValueError, IndexError, KeyError, TypeError, AttributeError):
        raise Blocked("release_history") from None


def download(mon, identity, journal, host, previous):
    """Только у владельца. Старую локальную версию можно заменить проверенным продолжением."""
    import vault
    from first_access import cmd
    app = journal["material"]["files"]["application"]
    recipient = app["recipient"].strip()
    require(identity.is_file() and not identity.is_symlink() and
            cmd("age-keygen", "-y", identity, reason="owner_key").decode() == recipient, "owner_key")
    config = dict(installation=journal["id"], host=host, recipient=recipient, mac=app["mac"].strip())

    def packet(kind):
        path = "/var/lib/imageboard-recovery/" + kind + ".age"
        raw = inspect(mon, f'test -f {path} && test ! -L {path} && '
                           f'test "$(stat -c %s {path})" -le {vault.LIMIT} && '
                           f'head -c {vault.LIMIT + 1} {path} | base64 -w0', "recovery_packet")
        return base64.b64decode(raw, validate=True)

    try:
        data = vault.open_bundle(config, identity, packet("keys"), packet("history"))
        require(data["history"]["events.jsonl"].startswith(previous["history"]["events.jsonl"]),
                "recovery_diverged")
        data.update(sum=fingerprint([data["keys"], data["history"]]), probe=previous.get("probe"))
        if "last_attempt_at" in previous:
            data["last_attempt_at"] = previous["last_attempt_at"]
        return bind(data, journal["id"], host)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError):
        raise Blocked("invalid_recovery_packets") from None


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
