"""Один запрос Create Release для зафиксированного комплекта. Никаких записей в настройки GitHub."""
import base64
import hashlib
import json
import re
import socket
import sys
import time
from urllib.request import Request, urlopen
from zipfile import BadZipFile

from first_access import public
from inputs import require
from manifest import ROOT
from operations import Blocked

sys.path.insert(0, str(ROOT / "scripts/release"))
from candidate import PREFIX, VERSION, next_version
from identity import ApprovalExpired, job_deadline
from images import validate
from publish import GitHub
from remote import REPO, REGISTRY, RELEASE_SCOPES, check_policy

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


def verify_published(data, proof):
    from schema import digest
    version = data["version"]
    require(proof.get("result") == "verified" and proof.get("actualVersion") == version
            and proof.get("environment") == "staging" and data.get("run") and proof.get("run") == data["run"],
            "published_proof")
    if any(field in proof for field in ("sha", "images", "schema", "plan")):
        require(proof.get("sha") == data["sha"] and proof.get("images") == data["images"]
                and proof.get("schema") == digest(data["schema"]) and re.fullmatch("[0-9a-f]{64}", proof.get("plan", ""))
                and "actual" not in proof, "published_proof")
    else:
        # Install и ранние выпуски сохраняют фактические образы запущенных контейнеров.
        actual = proof.get("actual", {})
        require(proof.get("operation") == "release" and proof.get("target") == version
                and all(actual.get(k, {}).get("ref") == data["images"][k]
                        and actual[k].get("status") == "running" for k in ("api", "web")), "published_proof")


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
            require(release["tag_name"] == selection and not release["draft"] and not release["prerelease"],
                    "published_release")
            assets = {item["name"]: item for item in release["assets"]}
            require(len(release["assets"]) == 2 and set(assets) == {"manifest.json", "verification.json"},
                    "published_assets")
            files = {}
            for name in ("manifest.json", "verification.json"):
                asset = assets[name]
                data = self.download("releases/assets/" + str(int(asset["id"])))
                require(asset["digest"] == "sha256:" + hashlib.sha256(data).hexdigest(), "asset_digest")
                files[name] = json.loads(data)
            data = files["manifest.json"]
            proof = files["verification.json"]
            require(data["version"] == selection and self.ref("tags/" + selection) == data["sha"],
                    "published_manifest")
            verify_published(data, proof)
            notes = None
        else:
            data, notes = self.selected_build(selection)
        validate(data, REGISTRY)
        reviewed = json.loads((ROOT / "infrastructure/release/migrations.json").read_text())
        if restored_schema is None:
            require(data["schema"] == reviewed, "schema_review")
        else:
            from schema import compatible
            require(selection.startswith("v") and restored_schema == reviewed
                    and compatible(data["schema"], reviewed), "schema_review")
        return data, notes

    def selected_build(self, selection):
        import bundle
        import promote
        require(re.fullmatch(r"[1-9][0-9]{0,19}(?:/[1-9][0-9]{0,19})?", selection), "candidate_run")
        run, _, attempt = selection.partition("/")
        try:
            record, artifact, _ = promote.select(self, run, attempt,
                fetch=lambda key: self.download(f"actions/artifacts/{key}/zip"))
            previous = promote.latest(self, initial=True)
        except (ValueError, KeyError, TypeError, BadZipFile) as exc:
            raise Blocked("candidate_artifact") from exc
        sha = record["sha"]
        control = self.request("commits/main")["sha"]
        require(re.fullmatch("[0-9a-f]{40}", control), "main_sha")
        if sha != control:
            require(self.request(f"compare/{sha}...{control}")["status"] == "ahead", "build_history")
        if previous:
            base = self.ref("tags/" + previous)
            require(base and re.fullmatch("[0-9a-f]{40}", base) and
                    self.request(f"compare/{base}...{sha}")["status"] == "ahead", "build_history")
        names = [entry["ref"].removeprefix("refs/" + prefix)
                 for prefix in ("heads/" + PREFIX, "heads/release-reservations/", "tags/")
                 for entry in self.request("git/matching-refs/" + prefix)]
        version = next_version(previous, "patch", names)
        build = promote.build_identity(record, artifact)
        data = dict(version=version, previousRelease=previous, sha=sha, images=record["images"],
                    run=f"https://github.com/{REPO}/actions/runs/{run}", reports=record["url"],
                    control=control, delivery=bundle.revision(bundle.payload(ROOT)), schema=record["schema"],
                    build=build)
        return data, f"Первоначальная установка {version}. [Проверки]({record['url']})\n"

    def reserve_install(self, data, *, retry=False):
        import promote
        branch = "heads/" + PREFIX + data["version"]
        owner = "heads/release-reservations/" + data["version"]
        current, receipt = self.ref(branch), self.ref(owner)
        require(not self.ref("tags/" + data["version"]) and
                promote.latest(self, initial=True) == data["previousRelease"], "reserved_version")
        if retry:
            require(current == data["sha"] and receipt in (None, data["sha"]), "reserved_version")
        else:
            require(current is None and receipt is None, "reserved_version")
            # Общая точка атомарного захвата номера с Create Release.
            self.request("git/refs", "POST", {"ref": "refs/" + owner, "sha": data["sha"]})
            require(self.ref(owner) == data["sha"], "reserved_version")
            self.request("git/refs", "POST", {"ref": "refs/" + branch, "sha": data["sha"]})
        require(self.ref(branch) == data["sha"], "reserved_version")

    def check_publish(self, data):
        import promote
        latest = promote.latest(self, initial=True)
        require(latest == data["previousRelease"] or
                (latest == data["version"] and self.ref("tags/" + latest) == data["sha"]),
                "release_base_changed")

    def preflight(self, domain, address):
        require({r[4][0] for r in socket.getaddrinfo(domain, 443)} == {address}, "dns_target")
        for scope in RELEASE_SCOPES:
            path = "environments/" + scope
            check_policy(self.request(path), self.request(path + "/deployment-branch-policies"),
                         worker=scope != "approval")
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

    def dispatch(self, app, journal, persist, timeout=1800, *, retry=None):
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
                if run["conclusion"] == "failure":
                    attempt = run["run_attempt"]
                    require(type(attempt) is int and attempt > 0, "release_run")
                    if journal.get("rerun_requested") == attempt:
                        time.sleep(5)
                        continue
                    if retry != attempt or journal.get("failed_attempt") != attempt:
                        journal["failed_attempt"] = attempt
                        persist()
                        raise Blocked("release_failed")
                    jobs = self.request(path + f"/attempts/{attempt}/jobs")["jobs"]
                    require([j["name"] for j in jobs if j["conclusion"] not in ("skipped", "success")]
                            == ["install"] and any(j["name"] == "install" and j["conclusion"] == "failure"
                                                  for j in jobs), "release_skipped")
                    history = self.request(path + "/jobs?filter=all&per_page=100")
                    try:
                        job_deadline(history, journal["dispatch"], journal["main"],
                                     "install-approved-" + request, time.time())
                        repeat = "/rerun-failed-jobs"
                    except ApprovalExpired:
                        # Тот же dispatch и резерв. После истечения решения снова требуется approval.
                        repeat = "/rerun"
                    except (KeyError, TypeError, ValueError, AttributeError) as exc:
                        raise Blocked("release_skipped") from exc
                    try:
                        self.request(path + repeat, "POST")
                    except json.JSONDecodeError:  # Created с пустым телом.
                        pass
                    journal["rerun_requested"] = attempt
                    persist()
                    continue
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
