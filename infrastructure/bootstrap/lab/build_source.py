"""Ответы GitHub для испытаний Install. Настоящие build.json, ZIP, теги и digest вложений."""
import base64
import hashlib
from io import BytesIO
import json
from unittest.mock import patch
from zipfile import ZipFile

import promotion
import build_record
from manifest import ROOT


class Source:
    def __init__(self, images, sha, *, previous=None, run=19, pr=None):
        attempt = 1 if pr else 2
        self.run = dict(id=run, run_attempt=attempt, head_sha=sha, head_branch="main", event="push",
                        path=build_record.WORKFLOW, status="completed", conclusion="success",
                        repository=dict(full_name=build_record.REPO, id=build_record.REPO_ID),
                        head_repository=dict(id=build_record.REPO_ID))
        catalog = json.loads((ROOT / "infrastructure/release/migrations.json").read_text())
        groups = build_record.MAIN if pr else build_record.GROUPS
        receipts = [f"{group}:{sha}:{run}:{attempt}" for group in groups]
        with patch.object(build_record, "catalog", return_value=catalog):
            record = build_record.make_record(self.run, dict(images=images, sha=sha), receipts, pr=pr)
        self.files = {}
        self.artifacts = []
        names = ["build-" + sha, "stand-" + sha]
        if not pr:
            names.extend(["dotnet-results", "web-results", "java-http-results"])
        for name in names:
            key = len(self.artifacts) + 71
            buffer = BytesIO()
            with ZipFile(buffer, "w") as archive:
                if name.startswith("build-"):
                    archive.writestr("build.json", json.dumps(record))
                else:
                    archive.writestr("report", "ok")
            raw = buffer.getvalue()
            self.files[f"actions/artifacts/{key}/zip"] = raw
            self.artifacts.append(dict(name=f"{name}-{attempt}", id=key, expired=False, size_in_bytes=len(raw),
                                       digest="sha256:" + hashlib.sha256(raw).hexdigest(),
                                       workflow_run=dict(id=run, head_sha=sha), expires_at="2099-01-01T00:00:00Z"))
        self.refs = {}
        self.writes = []
        self.releases = []
        if previous:
            self.refs["tags/" + previous] = "2" * 40
            self.releases.append(dict(tag_name=previous, draft=False, prerelease=False, published_at="2025"))

    @property
    def selection(self):
        return f"{self.run['id']}/{self.run['run_attempt']}"

    @classmethod
    def candidate(cls, archive):
        """Снимок ответов GitHub. Все проверки выбора и ZIP остаются в Promotion."""
        source = cls.__new__(cls)
        source.run = json.loads(archive.with_suffix(".run.json").read_bytes())
        listing = json.loads(archive.with_suffix(".artifacts.json").read_bytes())
        source.artifacts = listing["artifacts"]
        assert listing["total_count"] == len(source.artifacts)
        assert archive.stem == source.run["head_sha"]
        name = f"build-{archive.stem}-{source.run['run_attempt']}"
        artifact, = [item for item in source.artifacts if item["name"] == name]
        source.files = {f"actions/artifacts/{artifact['id']}/zip": archive.read_bytes()}
        source.refs, source.writes, source.releases = {}, [], []
        return source

    def publish(self, sha, draft, uploads):
        version = draft["tag_name"]
        assert not draft["draft"] and "tags/" + version not in self.refs
        assert set(uploads) == {"manifest.json", "verification.json"} and len(draft["assets"]) == 2
        release = dict(draft, id=len(self.releases)+1, published_at="2026", assets=[])
        for asset in draft["assets"]:
            raw = uploads[asset["name"]]
            assert asset["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest()
            key = len(self.files) + 100
            release["assets"].append(dict(asset, id=key))
            self.files[f"releases/assets/{key}"] = raw
        self.refs["tags/" + version] = sha
        self.releases.append(release)

    def save(self, path):
        # Между вызовами Start.ps1 переживают только внешние ответы, включая байты вложений.
        files = {name: base64.b64encode(raw).decode() for name, raw in self.files.items()}
        state = dict(run=self.run, artifacts=self.artifacts, refs=self.refs, releases=self.releases, files=files)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(path)

    @classmethod
    def load(cls, path):
        state = json.loads(path.read_bytes())
        source = cls.__new__(cls)
        source.run, source.artifacts = state["run"], state["artifacts"]
        source.refs, source.releases = state["refs"], state["releases"]
        source.files = {name: base64.b64decode(raw, validate=True) for name, raw in state["files"].items()}
        source.writes = []
        return source

    def request(self, path, method="GET", body=None, upload=False):
        if method != "GET":
            self.writes.append((method, path))
            if path == "git/refs":
                name = body["ref"].removeprefix("refs/")
                assert name not in self.refs
                self.refs[name] = body["sha"]
                return {}
            if path == "releases":
                self.releases.append(dict(body, id=1, assets=[], prerelease=False, published_at="2026"))
                return self.releases[-1]
            if path == "releases/1":
                self.releases[-1].update(body)
                return self.releases[-1]
            if upload and path.startswith("releases/1/assets?name="):
                assets = self.releases[-1]["assets"]
                item = dict(name=path.split("=")[1], id=len(assets)+1, digest="sha256:" + hashlib.sha256(body).hexdigest())
                assets.append(item)
                self.files["releases/assets/" + str(item["id"])] = body
                return item
        if path.startswith("git/matching-refs/"):
            return [dict(ref="refs/"+name, object=dict(sha=sha)) for name, sha in self.refs.items()
                    if name.startswith(path.removeprefix("git/matching-refs/"))]
        if path.startswith("compare/"):
            return dict(status="ahead")
        if path == "releases/latest":
            return next(row for row in reversed(self.releases) if not row["draft"] and not row["prerelease"])
        if path.startswith("releases/tags/"):
            return next(item for item in self.releases if item["tag_name"] == path.split("/")[-1])
        base = f"actions/runs/{self.run['id']}"
        return {base: self.run, f"{base}/attempts/{self.run['run_attempt']}": self.run,
                base + "/artifacts?per_page=100": dict(total_count=len(self.artifacts), artifacts=self.artifacts),
                "commits/main": dict(sha=self.run["head_sha"]),
                "releases?per_page=100&page=1": self.releases}[path]

    def api(self):
        client = promotion.Promotion("synthetic")
        client.request = self.request
        client.download = self.files.__getitem__
        return client
