"""Один запрос Create Release для зафиксированного комплекта. Никаких записей в настройки GitHub."""
import base64
import hashlib
from io import BytesIO
import json
import re
import socket
import sys
import time
from urllib.request import Request, urlopen
from zipfile import ZipFile

from first_access import public
from inputs import require
from manifest import ROOT
from operations import Blocked

sys.path.insert(0, str(ROOT / "scripts/release"))
from candidate import PREFIX, VERSION
from images import validate
from publish import GitHub
from remote import REPO, REGISTRY, check_policy

WORKFLOW = "actions/workflows/create-release.yml"
RUN = "actions/runs/"


def settings_valid(settings, peers):
    fields = {"github_token", "telegram_token", "telegram_chat", "acme_email", "recipient",
              "release_ssh", "release_peer"}
    require(type(settings.get("enable_releases", False)) is bool and
            settings.keys() - {"enable_releases", "schema_reviewer"} in (fields, fields | {"ghcr_user", "ghcr_token"}), "install_settings")
    patterns = dict(github_token=r"[a-zA-Z0-9_]{20,255}", telegram_token=r"\d+:[a-zA-Z0-9_-]{30,64}",
                    acme_email=r"[a-zA-Z0-9.+_-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]+",
                    recipient=r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}",
                    release_ssh=r"ssh-ed25519 [A-Za-z0-9+/]{68}", release_peer=r"[A-Za-z0-9+/]{43}=",
                    schema_reviewer=r"ssh-ed25519 [A-Za-z0-9+/]{68}",
                    ghcr_user=r"[a-zA-Z0-9-]{1,39}", ghcr_token=r"[a-zA-Z0-9_]{20,255}")
    for key, pattern in patterns.items():
        if key in settings:
            require(isinstance(settings[key], str) and re.fullmatch(pattern, settings[key]), key)
    require(type(settings["telegram_chat"]) is int and settings["telegram_chat"], "telegram_chat")
    require(settings.get("schema_reviewer") != settings["release_ssh"], "shared_reviewer")
    for item in peers.values():
        require(item["ssh"] != settings.get("schema_reviewer"), "shared_reviewer")
        require(item["ssh"] != settings["release_ssh"] and item["wireguard"] != settings["release_peer"],
                "shared_identity")


def docker_config(settings):
    if "ghcr_token" not in settings:
        return {}
    raw = settings["ghcr_user"] + ":" + settings["ghcr_token"]
    return {"auths": {"ghcr.io": {"auth": base64.b64encode(raw.encode()).decode()}}}


def staging(app, settings):
    """Доступ меняет только доверенный ПК владельца. Старые профили его не открывают."""
    if "enable_releases" not in settings:
        return
    require(settings["release_peer"] not in (public(app.keys["client"]), public(app.keys["server"])),
            "shared_operator_peer")
    app.apply_role("staging_access", release_enabled=settings["enable_releases"],
                   schema_reviewer=settings.get("schema_reviewer", ""),
                   release_peer=settings["release_peer"], release_ssh=settings["release_ssh"],
                   registry_config=docker_config(settings) if settings["enable_releases"] else {})


class Promotion(GitHub):
    def __init__(self, token):
        super().__init__(REPO, token)

    def download(self, path):
        request = Request(f"https://api.github.com/repos/{REPO}/{path}",
                          headers={"Accept": "application/octet-stream"})
        # Одноразовый URL хранилища артефактов получает только собственную подпись.
        request.add_unredirected_header("Authorization", "Bearer " + self.token)
        with urlopen(request, timeout=60) as response:
            data = response.read(4 * 1024**2 + 1)
        require(len(data) <= 4 * 1024**2, "artifact_size")
        return data

    def bundle(self, selection, *, restored_schema=None):
        if selection.startswith("v"):
            release = self.request("releases/tags/" + selection)
            require(release["tag_name"] == selection and not release["draft"], "published_release")
            assets = {item["name"]: item for item in release["assets"]}
            files = {}
            for name in ("manifest.json", "verification.json"):
                asset = assets[name]
                data = self.download("releases/assets/" + str(int(asset["id"])))
                require(asset["digest"] == "sha256:" + hashlib.sha256(data).hexdigest(), "asset_digest")
                files[name] = json.loads(data)
            data = files["manifest.json"]
            proof = files["verification.json"]
            require(data["version"] == selection and proof["result"] == "verified"
                    and proof["actualVersion"] == selection and self.ref("tags/" + selection) == data["sha"],
                    "published_manifest")
            notes = None
        else:
            run = self.request(RUN + selection)
            require(run["path"] == ".github/workflows/create-release.yml" and run["head_branch"] == "main"
                    and run["event"] == "workflow_dispatch" and run["conclusion"] == "success"
                    and str(run["id"]) == selection, "candidate_run")
            name = f"candidate-{run['head_sha']}-{run['run_attempt']}"
            matches = self.request(RUN + selection + "/artifacts?name=" + name)["artifacts"]
            require(len(matches) == 1 and not matches[0]["expired"] and matches[0]["name"] == name,
                    "candidate_artifact")
            raw = self.download(f"actions/artifacts/{int(matches[0]['id'])}/zip")
            with ZipFile(BytesIO(raw)) as archive:
                require(sorted(archive.namelist()) == ["manifest.json", "notes.md"]
                        and all(i.file_size <= 1024**2 for i in archive.infolist()), "candidate_files")
                data = json.loads(archive.read("manifest.json"))
                notes = archive.read("notes.md").decode()
            require(data["sha"] == run["head_sha"] and data["run"] == f"https://github.com/{REPO}/actions/runs/{selection}"
                    and re.fullmatch(VERSION, data["version"], re.ASCII)
                    and self.ref("heads/" + PREFIX + data["version"]) == data["sha"]
                    and self.ref("tags/" + data["version"]) is None, "reserved_version")
        validate(data, REGISTRY)
        reviewed = json.loads((ROOT / "infrastructure/release/migrations.json").read_text())
        if restored_schema is None:
            require(data["schema"] == reviewed, "schema_review")
        else:
            from schema import compatible
            require(selection.startswith("v") and restored_schema == reviewed
                    and compatible(data["schema"], reviewed), "schema_review")
        return data, notes

    def preflight(self, domain, address):
        require({r[4][0] for r in socket.getaddrinfo(domain, 443)} == {address}, "dns_target")
        for scope in ("staging", "infra-plan", "infra-apply"):
            path = "environments/" + scope
            check_policy(self.request(path), self.request(path + "/deployment-branch-policies"))
        for key, value in (("DEPLOY_ENABLED", "true"), ("APPROVED_CHANGE", "DVP-138")):
            require(self.request("actions/variables/IMAGEBOARD_" + key)["value"] == value, "deployment_gate")
        require(self.request(WORKFLOW)["state"] == "active", "workflow_disabled")
        main = self.request("commits/main")["sha"]
        require(re.fullmatch("[0-9a-f]{40}", main), "main_sha")
        path = ".github/workflows/create-release.yml"
        content = self.request(f"contents/{path}?ref={main}")["content"]
        require(base64.b64decode(content).decode().splitlines() == (ROOT / path).read_text().splitlines(),
                "workflow_revision")
        return main

    def dispatch(self, app, journal, persist, timeout=1800):
        request = journal["request"]
        version = journal["manifest"]["version"]
        title = f"Install {version} {request}"
        if "dispatch" not in journal:
            journal["dispatch"] = None
            persist()
            dest = dict(endpoint=app.host["address"], server=public(app.keys["server"]), host=app.host["host_key"])
            body = dict(ref="main", inputs=dict(environment="staging", install_id=request,
                                                install_version=version, destination=json.dumps(dest)))
            try:
                reply = self.request(WORKFLOW + "/dispatches", "POST", body)
            except json.JSONDecodeError:  # GitHub API с ответом 204
                reply = {}
            journal["dispatch"] = reply.get("workflow_run_id")
            persist()
        end = time.monotonic() + timeout
        previous = None
        while time.monotonic() < end:
            if journal["dispatch"] is None:
                rows = self.request(WORKFLOW + "/runs?branch=main&event=workflow_dispatch&per_page=100")
                found = [r for r in rows["workflow_runs"] if r["display_title"] == title]
                require(len(found) <= 1, "duplicate_dispatch")
                if not found:
                    time.sleep(5)
                    continue
                journal["dispatch"] = found[0]["id"]
                persist()
            path = RUN + str(int(journal["dispatch"]))
            run = self.request(path)
            require(run["display_title"] == title and run["head_sha"] == journal["main"]
                    and run["event"] == "workflow_dispatch" and run["head_branch"] == "main"
                    and run["path"] == ".github/workflows/create-release.yml", "release_run")
            status = run["status"]
            if status == "completed":
                require(run["conclusion"] == "success", "release_failed")
                jobs = self.request(path + "/jobs")["jobs"]
                require(any(j["name"] == "install" and j["conclusion"] == "success" for j in jobs),
                        "release_skipped")
                return True
            if status != previous:
                print(json.dumps({"stage": "release", "github": "waiting_approval" if status == "waiting"
                                  else "pending", "run": journal["dispatch"]}), flush=True)
                previous = status
            time.sleep(10)
        return False
