import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import deploy
import remote
from schema import save
from test_images import sample


class ReleaseProgress(unittest.TestCase):
    def test_only_confirmed_configuration_can_be_published(self):
        state = self.state
        folder = state / "verified" / self.data["version"]
        folder.mkdir(parents=True)
        plan = "a"*64
        save(folder / "verification.json", dict(result="verified", run=self.data["run"]))
        save(state / "current.json", dict(self.data, build={"id": 11}))
        save(state / "pending-release.json", dict(run=self.data["run"], version=self.data["version"], plan=plan))
        job = dict(id=1, run_attempt=1, run_id=157, name="configuration-confirmed-" + plan, conclusion="skipped")
        with patch.object(remote, "public", return_value=dict(total_count=1, jobs=[job])):
            result = remote.status(self.root, "157")
            self.assertEqual((result["stage"], result["next"]), ("configuration_pending", "retry_confirmation"))
            job["conclusion"] = "success"
            self.assertEqual(remote.status(self.root, "157")["next"], "publish")
            job["run_id"] = 158
            with self.assertRaises(ValueError):
                remote.status(self.root, "157")

    def test_status_tracks_mon_receipt_for_release_and_rollback(self):
        ack = self.root / "ack"
        ack.mkdir()
        save(self.state / "current.json", self.data)
        (self.state / "published").mkdir()
        save(self.state / "published/v1.0.0.json", self.data)
        event = dict(operation="rollback", run=self.data["run"] + "1", target="v1.0.0", result="verified")
        (self.state / "events.jsonl").write_text(json.dumps(event) + "\n")
        with patch.object(remote, "RECOVERY_ACK", ack):
            for run in ("157", "1571"):
                token = remote.recovery_request(self.root, run)
                self.assertEqual(remote.status(self.root, run)["next"], "check_copy")
                with self.assertRaises(remote.RecoveryPending):
                    remote.wait_recovery(token, timeout=0)
                self.assertEqual(remote.status(self.root, run)["stage"], "recovery_copy_pending")
                save(ack / "confirmed.json", token)
                self.assertEqual(remote.status(self.root, run)["next"], "none")
            self.assertEqual(remote.status(self.root, "157")["stage"], "published")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "staging"
        self.state = self.root / "state"
        self.state.mkdir(parents=True)
        self.folder = self.root / "input"
        self.folder.mkdir()
        self.data = dict(sample(), version="v1.0.0", schema={"sql": {}},
                         run="https://github.com/sirkor1/ImageBoard/actions/runs/157")
        save(self.folder / "manifest.json", self.data)
        (self.folder / "notes.md").write_text("private-input")

    def test_initial_retry_after_cold_https_verifies_same_pair_without_new_ddl(self):
        save(self.state / "attempt.json", self.data)
        save(self.state / "initial.json", deploy.digest(self.data["schema"]))
        save(self.state / "schema.json", self.data["schema"])
        ids = {"api": "first", "web": "second"}
        observed = {k:dict(ref=self.data["images"][k], id=ids[k], status="running") for k in ids}
        with patch.object(deploy, "preflight", return_value=ids), \
                patch.object(deploy, "actual", return_value=observed), \
                patch.object(deploy, "current", return_value=self.data["schema"]), \
                patch.object(deploy, "install") as install, patch.object(deploy, "confirm", return_value=observed):
            for _ in range(2):
                deploy.finish_install(self.root, self.data, "registry", self.data["schema"])
            install.assert_not_called()
            self.assertEqual(deploy.read(self.state / "current.json"), self.data)
            proof = deploy.read(self.state / "installation.json")
            self.assertEqual([json.loads(s) for s in (self.state / "events.jsonl").read_text().splitlines()], [proof])
            save(self.state / "uncertain.json", {})
            with self.assertRaises(ValueError):
                deploy.finish_install(self.root, self.data, "registry", self.data["schema"])
            (self.state / "uncertain.json").unlink()
            save(self.state / "attempt.json", dict(self.data, version="v0.9.9"))
            with self.assertRaises(ValueError):
                deploy.finish_install(self.root, self.data, "registry", self.data["schema"])

    def test_empty_status_checks_installation_without_writing_or_publishing(self):
        msg = dict(oidc="test", operation="status", target="staging", sha="a"*40, run="7",
                   attempt="1", query="")
        self.assertEqual(remote.parse("staging", "imageboard", io.BytesIO(json.dumps(msg).encode())), msg)
        self.assertEqual(remote.status(self.root, "")["stage"], "not_installed")
        self.assertEqual(list(self.state.iterdir()), [])
        save(self.state / "current.json", self.data)
        self.assertEqual(remote.status(self.root, "")["stage"], "not_published")
        (self.state / "published").mkdir()
        save(self.state / "published/v1.0.0.json", self.data)
        self.assertEqual(remote.status(self.root, "")["stage"], "published")
        save(self.state / "published/v1.0.0.json", dict(self.data, sha="5"*40))
        with self.assertRaises(ValueError):
            remote.status(self.root, "")
        save(self.state / "current.json", dict(self.data, version="../other"))
        with self.assertRaises(ValueError):
            remote.status(self.root, "")

    def test_strict_read_only_status(self):
        msg = dict(oidc="test", operation="status", target="staging", sha="a"*40, run="7",
                   attempt="1", query="157")
        def parse(scope, **change):
            return remote.parse(scope, "imageboard", io.BytesIO(json.dumps({**msg, **change}).encode()))
        self.assertEqual(parse("staging"), msg)
        for scope, args in [("infra-plan", {}), ("production", {}), ("staging", {"query": "../7"}),
                            ("staging", {"token": "bad"})]:
            with self.assertRaises(ValueError):
                parse(scope, **args)
        self.assertEqual(remote.status(self.root, "157")["result"], "unknown")
        self.assertEqual(list(self.state.iterdir()), [])

    def test_recover_lost_response_and_do_not_repeat_completed_changes(self):
        def deployed(*args, **kwargs):
            save(self.state / "current.json", self.data)
            return dict(result="verified", target=self.data["version"])
        with patch.object(deploy, "deploy", side_effect=deployed) as apply, \
                patch.object(deploy, "current", return_value=self.data["schema"]), \
                patch.object(deploy, "confirm"), patch.object(deploy, "preflight"):
            deploy.prepare(self.root, self.folder, self.data, "registry")
            result = remote.status(self.root, "157")
            self.assertEqual(result["next"], "publish")
            self.assertNotIn("private-input", json.dumps(result))
            deploy.prepare(self.root, self.folder, self.data, "registry")
            apply.assert_called_once()
            (self.folder / "notes.md").write_text("other")
            with self.assertRaises(ValueError):
                deploy.prepare(self.root, self.folder, self.data, "registry")
            save(self.state / "uncertain.json", {"private": "do-not-export"})
            self.assertEqual(remote.status(self.root, "157")["next"], "review_schema")
            with self.assertRaises(ValueError):
                deploy.assert_idle(self.root)
            self.assertNotIn("do-not-export", json.dumps(remote.status(self.root, "157")))

    def test_quota_differs_from_forbidden_and_network(self):
        for code, headers, expected in ((403, {}, 12), (403, {"X-RateLimit-Remaining": "0"}, 13),
                                        (429, {}, 13), (403, {"Retry-After": "30"}, 13)):
            self.assertEqual(remote.failure_code(HTTPError("hidden", code, "", headers, None)), expected)
        self.assertEqual(remote.failure_code(TimeoutError()), 14)
        self.assertEqual(remote.failure_code(BlockingIOError()), 15)

    def test_failed_health_check_then_retry_records_one_verified_event(self):
        ids = {"api": "first", "web": "second"}
        observed = {k: dict(ref=self.data["images"][k], id=ids[k], status="running") for k in ids}
        save(self.state / "current.json", dict(self.data, version="v0.9.0"))
        journal = self.state / "events.jsonl"
        with patch.object(deploy, "preflight", return_value=ids), \
                patch.object(deploy, "actual", return_value=observed), \
                patch.object(deploy, "current", return_value=self.data["schema"]), \
                patch.object(deploy, "migrate") as migrate, patch.object(deploy, "replace") as replace, \
                patch.object(deploy, "confirm", side_effect=[TimeoutError, TimeoutError, observed, observed]):
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    deploy.prepare(self.root, self.folder, self.data, "registry")
            self.assertEqual(json.loads(journal.read_text())["result"], "failed")
            self.assertEqual(remote.status(self.root, "157")["next"], "retry_same")
            proof = deploy.prepare(self.root, self.folder, self.data, "registry")
            self.assertEqual(deploy.prepare(self.root, self.folder, self.data, "registry"), proof)
            migrate.assert_called_once()
            replace.assert_called_once()
        events = [json.loads(line) for line in journal.read_text().splitlines()]
        self.assertEqual([e["result"] for e in events], ["failed", "verified"])
        self.assertEqual(events[-1], proof)
        self.assertEqual(proof["source"], "v0.9.0")
        self.assertEqual(proof["actualVersion"], "v1.0.0")
        self.assertEqual(proof["actual"], observed)
        self.assertEqual(proof["run"], self.data["run"])
        self.assertEqual(remote.status(self.root, "157")["next"], "publish")

    def test_retry_after_success_before_receipt_reuses_the_event(self):
        ids = {"api": "first", "web": "second"}
        observed = {k: dict(ref=self.data["images"][k], id=ids[k], status="running") for k in ids}
        save(self.state / "current.json", dict(self.data, version="v0.9.0"))
        journal = self.state / "events.jsonl"
        with patch.object(deploy, "preflight", return_value=ids), \
                patch.object(deploy, "actual", return_value=observed), \
                patch.object(deploy, "current", return_value=self.data["schema"]), \
                patch.object(deploy, "install") as install, patch.object(deploy, "confirm", return_value=observed):
            with patch.object(deploy.shutil, "copyfile", side_effect=OSError("interrupted")):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    deploy.prepare(self.root, self.folder, self.data, "registry")
            success = json.loads(journal.read_text())
            exited = dict(observed, web=dict(observed["web"], status="exited"))
            with patch.object(deploy, "actual", return_value=exited):
                with self.assertRaisesRegex(ValueError, "Состояние изменилось"):
                    deploy.prepare(self.root, self.folder, self.data, "registry")
            with patch.object(deploy, "current", return_value={"newer": {}}):
                with self.assertRaisesRegex(ValueError, "Состояние изменилось"):
                    deploy.prepare(self.root, self.folder, self.data, "registry")
            self.assertEqual(json.loads(journal.read_text()), success)
            proof = deploy.prepare(self.root, self.folder, self.data, "registry")
            self.assertEqual(proof, success)
            self.assertEqual(json.loads(journal.read_text()), success)
            install.assert_called_once()

    def test_disconnect_after_container_switch_recovers_from_live_state(self):
        ids = {"api": "first", "web": "second"}
        observed = {k: dict(ref=self.data["images"][k], id=ids[k], status="running") for k in ids}
        with patch.object(deploy, "deploy", side_effect=TimeoutError) as apply, \
                patch.object(deploy, "current", return_value=self.data["schema"]), \
                patch.object(deploy, "actual", return_value=observed), \
                patch.object(deploy, "confirm", return_value=observed) as confirm, \
                patch.object(deploy, "preflight", return_value=ids):
            with self.assertRaises(TimeoutError):
                deploy.prepare(self.root, self.folder, self.data, "registry")
            self.assertEqual(remote.status(self.root, "157")["next"], "retry_same")
            proof = deploy.prepare(self.root, self.folder, self.data, "registry")
            self.assertEqual(proof["actual"], observed)
            self.assertTrue((self.state / "events.jsonl").is_file())
            self.assertEqual(json.loads((self.state / "events.jsonl").read_text()), proof)
            apply.assert_called_once()
            confirm.assert_called_once()
            (self.state / "pending-release.json").unlink()
            other = dict(self.data, version="v1.0.1")
            save(self.folder / "manifest.json", other)
            with self.assertRaises(ValueError):
                deploy.prepare(self.root, self.folder, other, "registry")

    def test_torn_event_stops_recovery_before_publishing(self):
        ids = {"api": "first", "web": "second"}
        observed = {k: dict(ref=self.data["images"][k], id=ids[k], status="running") for k in ids}
        with patch.object(deploy, "deploy", side_effect=TimeoutError) as apply, \
                patch.object(deploy, "current", return_value=self.data["schema"]), \
                patch.object(deploy, "actual", return_value=observed), \
                patch.object(deploy, "confirm", return_value=observed), \
                patch.object(deploy, "preflight", return_value=ids):
            with self.assertRaises(TimeoutError):
                deploy.prepare(self.root, self.folder, self.data, "registry")
            journal = self.state / "events.jsonl"
            journal.write_text('{"operation":')
            with patch.object(deploy, "actual", return_value={}):
                with self.assertRaises(ValueError):
                    deploy.prepare(self.root, self.folder, self.data, "registry")
            apply.assert_called_once()
            with self.assertRaises(ValueError):
                deploy.prepare(self.root, self.folder, self.data, "registry")
            self.assertEqual(journal.read_text(), '{"operation":')
            self.assertFalse((self.state / "verified").exists())
            self.assertTrue((self.state / "pending-release.json").exists())
