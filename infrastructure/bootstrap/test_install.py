"""Контракт Install для трёх узлов."""
import unittest

import run
from install import check_storage
from operations import Blocked


class InstallTests(unittest.TestCase):
    def test_only_empty_initial_disk_or_same_volume(self):
        self.assertTrue(check_storage(None, None))
        self.assertFalse(check_storage("old", "old"))
        for expected, found in [(None, "foreign"), ("old", None), ("old", "changed")]:
            with self.subTest(expected=expected, found=found), self.assertRaises(Blocked):
                check_storage(expected, found)


    def test_wait_resume_find_dispatch_and_duplicate(self):
        from unittest.mock import Mock, patch
        from promotion import Promotion
        api = Promotion("test")
        app = Mock(host={"address": "192.0.2.10", "host_key": "pub"}, keys={"server": "public"})
        state = dict(manifest={"version": "v1.0.0"}, main="a" * 40, request="id")
        saved = []
        record = lambda: saved.append(state.copy())
        run_data = dict(id=19, display_title="Install v1.0.0 id", head_sha=state["main"],
                        head_branch="main", event="workflow_dispatch", status="waiting",
                        path=".github/workflows/install.yml")
        with patch("promotion.public", return_value="wg"), patch("promotion.time.sleep"), \
                patch("promotion.time.monotonic", side_effect=[0, 0, 15]), \
                patch.object(api, "request", side_effect=[{}, {"workflow_runs": [run_data]}, run_data]) as request:
            self.assertFalse(api.dispatch(app, state, record, timeout=10))
            self.assertEqual(sum("POST" in call.args for call in request.call_args_list), 1)
            route, _, body = request.call_args_list[0].args
            self.assertEqual(route, "actions/workflows/install.yml/dispatches")
            self.assertEqual(set(body["inputs"]), {"install_id", "install_version", "destination"})
            self.assertIsNone(saved[0]["dispatch"])
            self.assertEqual(saved[-1]["dispatch"], 19)
        success = dict(run_data, status="completed", conclusion="success")
        with patch.object(api, "request", side_effect=[
                success, {"jobs": [{"name": "install", "conclusion": "success"}]}]) as request:
            self.assertTrue(api.dispatch(app, state, record))
            self.assertFalse(any("POST" in call.args for call in request.call_args_list))
        with patch.object(api, "request", return_value=dict(success, head_sha="b" * 40)):
            with self.assertRaisesRegex(Blocked, "release_run"):
                api.dispatch(app, state, record)
        with patch.object(api, "request", side_effect=[success, {"jobs": []}]):
            with self.assertRaisesRegex(Blocked, "release_skipped"):
                api.dispatch(app, state, record)
        state["dispatch"] = None
        with patch.object(api, "request", return_value={"workflow_runs": [run_data, run_data]}):
            with self.assertRaisesRegex(Blocked, "duplicate_dispatch"):
                api.dispatch(app, state, record)

    def test_stage_failure_revokes_peer_and_login(self):
        from install import release
        from unittest.mock import Mock, patch
        app = Mock()
        app.apply_role.side_effect = [Blocked("registry"), None]
        with patch("install.pack", return_value="/tmp/test"), self.assertRaisesRegex(Blocked, "registry"):
            release(app, {"release_peer": "wg", "release_ssh": "pub"}, {"request": "id"}, Mock(), Mock())
        self.assertEqual([c.args[0] for c in app.apply_role.call_args_list], ["stage_release", "close_release"])

    def test_published_tag_requires_verified_manifest_and_exact_registry(self):
        from promotion import Promotion
        import hashlib
        import json
        from pathlib import Path
        from unittest.mock import patch
        api = Promotion("test")
        manifest = dict(version="v1.0.0", run="run", sha="a"*40, images={
            name: f"ghcr.io/sirkor1/imageboard/{name}@sha256:" + "b"*64
            for name in ("api", "web", "migrator")},
            schema=json.loads(Path("../release/migrations.json").read_text()))
        proof = dict(result="verified", actualVersion=manifest["version"], run="run", operation="release",
                     target=manifest["version"], environment="staging",
                     actual={k: dict(ref=manifest["images"][k], status="running") for k in ("api", "web")})
        raw = [json.dumps(d).encode() for d in (manifest, proof)]
        assets = [dict(name=name, id=i+1, digest="sha256:" + hashlib.sha256(raw[i]).hexdigest())
                  for i, name in enumerate(("manifest.json", "verification.json"))]
        with patch.object(api, "ref", return_value=manifest["sha"]), \
                patch.object(api, "request", return_value=dict(tag_name="v1.0.0", draft=False, prerelease=False, assets=assets)), \
                patch.object(api, "download", side_effect=raw + [b"corrupt"]):
            assets.append(assets[0])
            with self.assertRaisesRegex(Blocked, "published_assets"):
                api.bundle("v1.0.0")
            assets.pop()
            self.assertEqual(api.bundle("v1.0.0"), (manifest, None))
            with self.assertRaisesRegex(Blocked, "asset_digest"):
                api.bundle("v1.0.0")


        for change in (dict(run="other"), dict(sha="0"*40), dict(actual={}), dict(images={}),
                       dict(actual={"api": proof["actual"]["api"],
                                    "web": dict(ref="different", status="running")})):
            bad = json.dumps(dict(proof, **change)).encode()
            assets[1]["digest"] = "sha256:" + hashlib.sha256(bad).hexdigest()
            release = dict(tag_name="v1.0.0", draft=False, prerelease=False, assets=assets)
            with self.subTest(field=next(iter(change))), patch.object(api, "ref", return_value=manifest["sha"]), \
                    patch.object(api, "request", return_value=release), \
                    patch.object(api, "download", side_effect=[raw[0], bad]), \
                    self.assertRaisesRegex(Blocked, "published_proof"):
                api.bundle("v1.0.0")

    def test_only_restore_can_accept_an_older_release_on_a_reviewed_expansion(self):
        import hashlib
        import json
        from pathlib import Path
        from unittest.mock import patch
        from promotion import Promotion
        api = Promotion("test")
        base = {"bootstrap/1": {"risk": "initial"}}
        expanded = base | {"users/2": {"risk": "expand"}}
        manifest = dict(version="v1.0.0", run="run", sha="a"*40, images={
            name: f"ghcr.io/sirkor1/imageboard/{name}@sha256:" + "b"*64
            for name in ("api", "web", "migrator")}, schema=base)
        from schema import digest
        proof = dict(result="verified", actualVersion=manifest["version"], run="run", environment="staging",
                     sha=manifest["sha"], schema=digest(base), images=manifest["images"], plan="a"*64)
        raw = [json.dumps(d).encode() for d in (manifest, proof)]
        assets = [dict(name=name, id=i+1, digest="sha256:" + hashlib.sha256(raw[i]).hexdigest())
                  for i, name in enumerate(("manifest.json", "verification.json"))]
        with patch.object(api, "ref", return_value=manifest["sha"]), \
                patch.object(api, "request", return_value=dict(tag_name="v1.0.0", draft=False, prerelease=False, assets=assets)), \
                patch.object(api, "download", side_effect=raw * 4), \
                patch.object(Path, "read_text", return_value=json.dumps(expanded)):
            with self.assertRaisesRegex(Blocked, "schema_review"):
                api.bundle("v1.0.0")
            self.assertEqual(api.bundle("v1.0.0", restored_schema=expanded), (manifest, None))
            with self.assertRaisesRegex(Blocked, "schema_review"):
                api.bundle("v1.0.0", restored_schema=base)
            incompatible = base | {"users/2": {"risk": "breaking"}}
            with patch.object(Path, "read_text", return_value=json.dumps(incompatible)):
                with self.assertRaisesRegex(Blocked, "schema_review"):
                    api.bundle("v1.0.0", restored_schema=incompatible)

    def source(self, previous=None):
        from lab.build_source import Source
        images = {name: f"ghcr.io/sirkor1/imageboard/{name}@sha256:" + "b"*64
                  for name in ("api", "web", "migrator")}
        return Source(images, "a"*40, previous=previous)

    def test_release_receipt_without_candidate_blocks_install(self):
        source = self.source()
        api = source.api()
        data, _ = api.bundle("19/2")
        source.refs["heads/release-reservations/" + data["version"]] = "d"*40
        self.assertEqual(api.bundle("19/2")[0]["version"], "v0.0.2")
        with self.assertRaisesRegex(Blocked, "reserved_version"):
            api.reserve_install(data)
        self.assertFalse(source.writes)

    def test_conflict_cannot_become_own_reservation_on_retry(self):
        from install import reserve
        source = self.source()
        api = source.api()
        data, _ = api.bundle("19/2")
        branch = "heads/release-candidates/" + data["version"]
        state = dict(manifest=data)
        source.refs[branch] = data["sha"]
        for _ in range(2):
            with self.assertRaisesRegex(Blocked, "reserved_version"):
                reserve(api, state, lambda: None)
        self.assertFalse(source.writes)
        del source.refs[branch]
        reserve(api, state, lambda: None)
        reserve(api, state, lambda: None)
        self.assertEqual(len(source.writes), 2)
        del source.refs[branch]
        with self.assertRaisesRegex(Blocked, "reserved_version"):
            reserve(api, state, lambda: None)

    def test_install_publish_requires_unchanged_base_or_own_tag(self):
        source = self.source("v1.2.2")
        api = source.api()
        data, _ = api.bundle("19")
        api.reserve_install(data)
        api.check_publish(data)
        source.releases.append(dict(tag_name="v1.2.4", draft=False, prerelease=False, published_at="2026"))
        with self.assertRaisesRegex(Blocked, "release_base_changed"):
            api.check_publish(data)
        source.releases[-1]["tag_name"] = data["version"]
        with self.assertRaisesRegex(Blocked, "release_base_changed"):
            api.check_publish(data)
        source.refs["tags/" + data["version"]] = data["sha"]
        api.check_publish(data)

    def test_failed_install_requires_approved_retry_of_same_run(self):
        from unittest.mock import patch, Mock
        api = self.source().api()
        state = dict(manifest={"version": "v1.0.0"}, main="a" * 40, request="id", dispatch=19)
        failed = dict(id=19, display_title="Install v1.0.0 id", head_sha=state["main"],
                      head_branch="main", event="workflow_dispatch", status="completed", conclusion="failure",
                      run_attempt=1, path=".github/workflows/install.yml")
        with patch.object(api, "request", return_value=failed) as request:
            with self.assertRaisesRegex(Blocked, "release_failed"):
                api.dispatch(None, state, Mock())
            self.assertEqual(state["failed_attempt"], 1)
            self.assertEqual(request.call_count, 1)
        from datetime import datetime, timezone
        from time import time
        for age, endpoint in ((60, "rerun-failed-jobs"), (7200, "rerun")):
            job = dict(id=1, name="install-approved-id", run_id=19, head_sha=state["main"], conclusion="success",
                       run_attempt=1, completed_at=datetime.fromtimestamp(time()-age, timezone.utc).isoformat())
            with self.subTest(age=age), patch.object(api, "request", side_effect=[
                    failed, {"jobs": [{"name": "install", "conclusion": "failure"}]},
                    {"total_count": 1, "jobs": [job]}, {}, failed,
                    dict(failed, run_attempt=2, conclusion="success"),
                    {"jobs": [{"name": "install", "conclusion": "success"}]}]) as request, patch("promotion.time.sleep"):
                self.assertTrue(api.dispatch(None, state.copy(), Mock(), retry=1))
                self.assertEqual([c.args for c in request.call_args_list if "POST" in c.args],
                                 [("actions/runs/19/" + endpoint, "POST")])
        with patch.object(api, "request", return_value=dict(failed, run_attempt=3)) as request:
            with self.assertRaisesRegex(Blocked, "release_failed"):
                api.dispatch(None, state, Mock(), retry=1)
            self.assertEqual(request.call_count, 1)

    def test_first_build_without_release_and_explicit_attempt(self):
        source = self.source()
        api = source.api()
        data, notes = api.bundle("19/2")
        self.assertEqual(api.bundle("19"), (data, notes))
        self.assertEqual(data["version"], "v0.0.1")
        self.assertEqual(data["build"]["attempt"], 2)
        self.assertEqual(data["build"]["digest"], source.artifacts[0]["digest"])
        self.assertFalse(source.writes)
        api.reserve_install(data)
        self.assertEqual(len(source.writes), 2)
        with self.assertRaises(Blocked):
            api.reserve_install(data)
        api.reserve_install(data, retry=True)
        self.assertEqual(len(source.writes), 2)
        source.refs["heads/release-candidates/v0.0.1"] = "b" * 40
        with self.assertRaises(Blocked):
            api.reserve_install(data, retry=True)

    def test_check_archive_attempt_and_all_reports_before_any_write(self):
        for fault in ("wrong", "attempt", "foreign", "expired", "missing", "corrupt", "old", "report"):
            source = self.source("v1.2.2")
            if fault == "wrong":
                source.run["id"] = 20
            if fault == "attempt":
                source.run["run_attempt"] = 3
            if fault == "foreign":
                source.run["head_repository"]["id"] = 42
            if fault == "expired":
                source.artifacts[-1]["expired"] = True
            if fault == "missing":
                source.artifacts.pop()
            if fault == "corrupt":
                source.files["actions/artifacts/71/zip"] += b"x"
            if fault == "old":
                source.run["path"] = ".github/workflows/create-release.yml"
            if fault == "report":
                source.artifacts[-1]["workflow_run"]["id"] = 1
            with self.subTest(fault=fault), self.assertRaises(Blocked):
                source.api().bundle("19/2")
            self.assertFalse(source.writes)

    def test_install_pr_candidate_needs_stand_but_no_duplicate_reports(self):
        from lab.build_source import Source
        from test_build_record import evidence, fixture

        _, images, _ = fixture()
        source = Source(images["images"], images["sha"], pr=evidence())
        self.assertEqual([a["name"] for a in source.artifacts],
                         [f"{kind}-{'a'*40}-1" for kind in ("build", "stand")])
        self.assertEqual(source.api().bundle("19/1")[0]["images"], images["images"])
        source.artifacts.pop()
        with self.assertRaises(Blocked):
            source.api().bundle("19/1")
        self.assertFalse(source.writes)

    def test_occupied_number_or_changed_base(self):
        source = self.source("v1.2.2")
        source.refs["heads/release-candidates/v1.2.3"] = "3"*40
        api = source.api()
        data, _ = api.bundle("19")
        self.assertEqual(data["version"], "v1.2.4")
        source.releases.clear()
        with self.assertRaises(Blocked):
            api.reserve_install(data)
        self.assertFalse(source.writes)

    def test_wrong_dns_stops_before_api_call(self):
        from promotion import Promotion
        from unittest.mock import patch
        api = Promotion("test")
        with patch("promotion.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("192.0.2.9", 443))]), \
                patch.object(api, "request") as fetch, self.assertRaisesRegex(Blocked, "dns_target"):
            api.preflight("lab.invalid", "192.0.2.1")
        fetch.assert_not_called()

    def test_github_preflight_blocks_disabled_deployment_without_reading_environments(self):
        from promotion import Promotion
        from unittest.mock import patch
        api = Promotion("test")
        settings = {"actions/variables/IMAGEBOARD_DEPLOY_ENABLED": {"value": "false"}}
        with patch("promotion.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("192.0.2.1", 443))]), \
                patch.object(api, "request", side_effect=settings.__getitem__), \
                self.assertRaisesRegex(Blocked, "deployment_gate"):
            api.preflight("lab.invalid", "192.0.2.1")

    def test_release_archive_contains_only_readable_code_and_manifest(self):
        from install import pack
        from pathlib import Path
        import tarfile
        import tempfile
        import json
        with tempfile.TemporaryDirectory() as tmp:
            journal = {"main": "a" * 40, "manifest": {"sha": "b" * 40}, "material": {"password": "no"}}
            with tarfile.open(pack(Path(tmp), journal)) as archive:
                self.assertEqual(json.load(archive.extractfile("candidate/manifest.json")), journal["manifest"])
                self.assertEqual(json.load(archive.extractfile("main.json")), journal["main"])
                self.assertIn("scripts/release/deploy.py", archive.getnames())
                self.assertTrue(all(not item.mode & 0o022 for item in archive))
                self.assertFalse(any("material" in name or "secret" in name for name in archive.getnames()))


    def test_completed_install_rechecks_health_and_refuses_changed_journal(self):
        import json
        import os
        from pathlib import Path
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from install import install
        import manifest
        inventory = run.read_yaml(run.ANSIBLE / "inventory.yml")
        nodes = [SimpleNamespace(name=name, inventory=inventory, revision=name,
                                 host=dict(address=name, host_key="public", key="private_filename"),
                                 keys=dict(client="key", server="key")) for name in manifest.ALL]
        api = Mock()

        def dispatch(app, settings, journal, promotion, persist):
            journal["dispatch"] = 42
            return True

        with tempfile.TemporaryDirectory() as tmp, patch("install.public", return_value="operator"), \
                patch("first_access.public", return_value="public_wg"), \
                patch("install.material.generate", return_value={"files": {}}) as generate, \
                patch("install.check_clean"), patch("install.provision"), \
                patch("install.release", side_effect=dispatch) as release, \
                patch("reconcile.environment_lock"), patch("recovery.capture"), \
                patch("health.check", return_value="awaiting_first_night") as check:
            root = Path(tmp)
            fd = os.open(root, os.O_DIRECTORY)
            args = (root, fd, nodes, {"release": "v1.0.0", "peak_bytes": 1}, {"revision": "current"},
                    {"release_peer": "staging"}, api, "a" * 40, {"inputs": "test"})
            try:
                first = install(*args, ({"version": "v1.0.0"}, None))
                exported = json.loads((root / "actions.json").read_text())
                self.assertEqual(exported["nodes"]["APP-01"],
                                 dict(address="APP-01", host_key="public", server="public_wg"))
                second = install(*args, None)
                self.assertEqual(first, second)
                self.assertEqual(first["result"], "verified")
                self.assertEqual(check.call_count, 2)
                self.assertEqual(release.call_count, 1)
                self.assertEqual(generate.call_count, 1)
                path = root / "install.json"
                state = json.loads(path.read_text())
                state["manifest"]["version"] = "v2.0.0"
                path.write_text(json.dumps(state))
                with self.assertRaisesRegex(Blocked, "install_manifest_changed"):
                    install(*args, None)
            finally:
                os.close(fd)
