"""Ответы GitHub для испытаний Install. Настоящие build.json, ZIP, теги и digest вложений."""
import hashlib
from io import BytesIO
import json
from unittest.mock import patch
from zipfile import ZipFile

import promotion
import build_record
from manifest import ROOT


class Source:
    def __init__(self, images, sha, *, previous=None):
        self.run = dict(id=19, run_attempt=2, head_sha=sha, head_branch="main", event="push",
                        path=build_record.WORKFLOW, status="completed", conclusion="success",
                        repository=dict(full_name=build_record.REPO, id=build_record.REPO_ID),
                        head_repository=dict(id=build_record.REPO_ID))
        catalog = json.loads((ROOT / "infrastructure/release/migrations.json").read_text())
        receipts = [f"{group}:{sha}:19:2" for group in build_record.GROUPS]
        with patch.object(build_record, "catalog", return_value=catalog):
            record = build_record.make_record(self.run, dict(images=images, sha=sha), receipts)
        self.files = {}
        self.artifacts = []
        for name in ("build-" + sha, "stand-" + sha, "dotnet-results", "web-results", "java-http-results"):
            key = len(self.artifacts) + 71
            buffer = BytesIO()
            with ZipFile(buffer, "w") as archive:
                if name.startswith("build-"):
                    archive.writestr("build.json", json.dumps(record))
                else:
                    archive.writestr("report", "ok")
            raw = buffer.getvalue()
            self.files[f"actions/artifacts/{key}/zip"] = raw
            self.artifacts.append(dict(name=name + "-2", id=key, expired=False, size_in_bytes=len(raw),
                                       digest="sha256:" + hashlib.sha256(raw).hexdigest(),
                                       workflow_run=dict(id=19, head_sha=sha), expires_at="2099-01-01T00:00:00Z"))
        self.refs = {}
        self.writes = []
        self.releases = []
        if previous:
            self.refs["tags/" + previous] = "2" * 40
            self.releases.append(dict(tag_name=previous, draft=False, prerelease=False, published_at="2025"))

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
        return {"actions/runs/19": self.run, "actions/runs/19/attempts/2": self.run,
                "actions/runs/19/artifacts?per_page=100": dict(total_count=len(self.artifacts), artifacts=self.artifacts),
                "commits/main": dict(sha=self.run["head_sha"]),
                "releases?per_page=100&page=1": self.releases}[path]

    def api(self):
        client = promotion.Promotion("synthetic")
        client.request = self.request
        client.download = self.files.__getitem__
        return client
