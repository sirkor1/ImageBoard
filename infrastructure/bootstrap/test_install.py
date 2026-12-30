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
                        path=".github/workflows/create-release.yml")
        with patch("promotion.public", return_value="wg"), patch("promotion.time.sleep"), \
                patch("promotion.time.monotonic", side_effect=[0, 0, 15]), \
                patch.object(api, "request", side_effect=[{}, {"workflow_runs": [run_data]}, run_data]) as request:
            self.assertFalse(api.dispatch(app, state, record, timeout=10))
            self.assertEqual(sum("POST" in call.args for call in request.call_args_list), 1)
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
        manifest = dict(version="v1.0.0", sha="a"*40, images={
            name: f"ghcr.io/sirkor1/imageboard/{name}@sha256:" + "b"*64
            for name in ("api", "web", "migrator")},
            schema=json.loads(Path("../release/migrations.json").read_text()))
        proof = dict(result="verified", actualVersion=manifest["version"])
        raw = [json.dumps(d).encode() for d in (manifest, proof)]
        assets = [dict(name=name, id=i+1, digest="sha256:" + hashlib.sha256(raw[i]).hexdigest())
                  for i, name in enumerate(("manifest.json", "verification.json"))]
        with patch.object(api, "ref", return_value=manifest["sha"]), \
                patch.object(api, "request", return_value=dict(tag_name="v1.0.0", draft=False, assets=assets)), \
                patch.object(api, "download", side_effect=raw + [b"corrupt"]):
            self.assertEqual(api.bundle("v1.0.0"), (manifest, None))
            with self.assertRaisesRegex(Blocked, "asset_digest"):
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
        manifest = dict(version="v1.0.0", sha="a"*40, images={
            name: f"ghcr.io/sirkor1/imageboard/{name}@sha256:" + "b"*64
            for name in ("api", "web", "migrator")}, schema=base)
        proof = dict(result="verified", actualVersion=manifest["version"])
        raw = [json.dumps(d).encode() for d in (manifest, proof)]
        assets = [dict(name=name, id=i+1, digest="sha256:" + hashlib.sha256(raw[i]).hexdigest())
                  for i, name in enumerate(("manifest.json", "verification.json"))]
        with patch.object(api, "ref", return_value=manifest["sha"]), \
                patch.object(api, "request", return_value=dict(tag_name="v1.0.0", draft=False, assets=assets)), \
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

    def test_candidate_exact_run_artifact_and_reservation(self):
        from promotion import Promotion
        from io import BytesIO
        import json
        from pathlib import Path
        from unittest.mock import patch
        from zipfile import ZipFile
        api = Promotion("test")
        data = dict(version="v1.0.0", sha="a"*40, images={
            name: f"ghcr.io/sirkor1/imageboard/{name}@sha256:" + "b"*64
            for name in ("api", "web", "migrator")},
            run="https://github.com/sirkor1/ImageBoard/actions/runs/19",
            schema=json.loads(Path("../release/migrations.json").read_text()))
        raw = BytesIO()
        with ZipFile(raw, "w") as archive:
            archive.writestr("manifest.json", json.dumps(data))
            archive.writestr("notes.md", "Описание")
        run_data = dict(id=19, head_sha=data["sha"], head_branch="main", event="workflow_dispatch",
                        path=".github/workflows/create-release.yml", conclusion="success", run_attempt=2)
        artifact = dict(name="candidate-" + data["sha"] + "-2", id=77, expired=False)
        with patch.object(api, "download", return_value=raw.getvalue()), \
                patch.object(api, "request", side_effect=[run_data, {"artifacts": [artifact]}] * 2), \
                patch.object(api, "ref", side_effect=[data["sha"], None, data["sha"], data["sha"]]):
            self.assertEqual(api.bundle("19"), (data, "Описание"))
            with self.assertRaisesRegex(Blocked, "reserved_version"):
                api.bundle("19")
        for field in (dict(head_branch="x"), dict(conclusion="cancelled"), dict(id=18)):
            with self.subTest(field=field), patch.object(api, "request", return_value=run_data | field), \
                    self.assertRaisesRegex(Blocked, "candidate_run"):
                api.bundle("19")

    def test_wrong_dns_stops_before_api_call(self):
        from promotion import Promotion
        from unittest.mock import patch
        api = Promotion("test")
        with patch("promotion.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("192.0.2.9", 443))]), \
                patch.object(api, "request") as fetch, self.assertRaisesRegex(Blocked, "dns_target"):
            api.preflight("lab.invalid", "192.0.2.1")
        fetch.assert_not_called()

    def test_github_preflight_blocks_disabled_gate_and_bypass(self):
        from promotion import Promotion
        from unittest.mock import patch
        api = Promotion("test")
        env = dict(can_admins_bypass=False, protection_rules=[dict(type="required_reviewers", reviewers=[{}])],
                   deployment_branch_policy={"custom_branch_policies": True})
        branches = dict(total_count=1, branch_policies=[dict(type="branch", name="main")])
        with patch("promotion.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("192.0.2.1", 443))]):
            with patch.object(api, "request", side_effect=[dict(env, can_admins_bypass=True), branches]), \
                    self.assertRaises(ValueError):
                api.preflight("lab.invalid", "192.0.2.1")
            with patch.object(api, "request", side_effect=[env, branches] * 3 + [{"value": "false"}]), \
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
