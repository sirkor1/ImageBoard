"""Контракт между публикацией версии и защищённой копией состояния APP."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run
from control import fingerprint
import deploy
from operations import Blocked
from publish import published
import recovery
from schema import save


class PublishedHistory(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "staging"
        self.state = self.root / "state"
        self.state.mkdir(parents=True)
        keys = self.root / "volumes/keys/_data"
        keys.mkdir(parents=True)
        (keys / "key-11111111-1111-1111-1111-111111111111.xml").write_text("<key/>")
        self.data = dict(version="v1.2.4", sha="1"*40, delivery="f"*64, schema={"bootstrap/1": {"risk": "expand"}},
                         run="https://github.com/sirkor1/ImageBoard/actions/runs/157")
        self.input = self.root / "input"
        self.input.mkdir()
        save(self.input / "manifest.json", self.data)
        (self.input / "notes.md").write_text("Первый выпуск\n")
        save(self.state / "schema.json", self.data["schema"])
        with patch.object(deploy, "preflight"), patch.object(deploy, "actual", return_value={}), \
                patch.object(deploy, "install"), patch.object(deploy, "confirm", return_value={}), \
                redirect_stdout(StringIO()):
            deploy.prepare(self.root, self.input, self.data, "registry")
            published(self.root, self.data)
        self.receipt = str(deploy.request_path(self.state, self.data["run"]).relative_to(self.state))

    def inspect(self, app, script, reason):
        # Исполняется тот же код экспорта. Подменяем только абсолютные пути и владельцев ВМ.
        command = shlex.split(script)
        index = command.index("-c") + 1
        command[index] = (command[index].replace("/srv/imageboard/staging/state", str(self.state))
                          .replace("/var/lib/docker/volumes", str(self.root / "volumes"))
                          .replace("pwd.getpwnam('ib_release').pw_uid", str(os.getuid()))
                          .replace("1654", str(os.getuid())))
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode:
            raise Blocked(reason)
        self.raw = result.stdout
        return result.stdout

    def snapshot(self):
        with patch("recovery.inspect", side_effect=self.inspect):
            return recovery.export(None, {"keys": "keys"})

    def test_published_state_retains_the_original_request(self):
        bundle = self.snapshot()
        recovery.validate(bundle, self.data)
        self.assertIn(self.receipt, bundle["history"])
        with TemporaryDirectory() as tmp:
            recovery.unpack(bundle, Path(tmp))
            self.assertEqual((self.state / self.receipt).read_bytes(),
                             (Path(tmp) / "history" / self.receipt).read_bytes())

    def test_diagnostics_and_ca_do_not_cross_the_wire_or_exhaust_the_limit(self):
        (self.state / ("pg-ca-" + "a"*64 + ".pem")).write_text("private-marker")
        with (self.state / "remote.log").open("wb") as stream:
            stream.truncate(34*1024**2)
        bundle = self.snapshot()
        self.assertNotIn("private-marker", self.raw)
        self.assertNotIn("remote.log", self.raw)
        recovery.validate(bundle, self.data)

    def test_unknown_pending_and_linked_state_never_leaves_app(self):
        for path in ("pending-release.json", "uncertain.json", "schema-request.json", "unknown.json"):
            with self.subTest(path=path):
                (self.state / path).write_text("{}")
                try:
                    with self.assertRaises(Blocked):
                        self.snapshot()
                finally:
                    (self.state / path).unlink()
        (self.state / "remote.log").symlink_to(self.state / "current.json")
        with self.assertRaises(Blocked):
            self.snapshot()

    def test_changed_or_removed_receipt_is_not_a_valid_copy(self):
        for changed in (None, "{}", json.dumps({"run": "other"})):
            bundle = self.snapshot()
            history = bundle["history"]
            if changed is None:
                del history[self.receipt]
            else:
                history[self.receipt] = changed
            bundle["sum"] = fingerprint([bundle["keys"], history])
            with self.assertRaises(Blocked):
                recovery.validate(bundle, self.data)

    def test_binding_follows_the_installation_and_the_key_generation(self):
        data = self.snapshot()
        self.assertEqual(data["format"], 2)
        self.assertEqual(data["generation"], fingerprint(data["keys"]))
        bound = recovery.bind(data, "installation", "app")
        recovery.validate(bound, self.data, installation="installation")
        for field in ("host", "installation", "generation", "format"):
            with self.subTest(field=field), self.assertRaises(Blocked):
                recovery.validate(dict(bound, **{field: "different"}), self.data, installation="installation")
        with self.assertRaises(Blocked):
            recovery.validate(bound, self.data, installation="foreign")

    def test_approval_and_reconciliation_cannot_lose_their_link(self):
        archive = "1"*19 + "-" + "a"*64 + ".dump.age"
        incident = "b"*32
        for folder in ("approvals", "reconciled"):
            (self.state / folder).mkdir()
        approval = self.state / "approvals" / ("a"*64 + ".json")
        save(approval, dict(archive=archive, approval="9", report="signed"))
        save(self.state / "reconciled" / (incident + ".json"),
             dict(incident=incident, archive=archive, confirmed="12", reconciliation="signed"))
        recovery.validate(self.snapshot(), self.data)
        approval.unlink()
        with self.assertRaisesRegex(Blocked, "approval_history"):
            recovery.validate(self.snapshot(), self.data)

    def test_tagged_first_install_uses_its_own_receipt_before_any_local_publication(self):
        release = dict(self.data, build={"id": 175})
        bundle = self.snapshot()
        history = bundle["history"]
        event = json.loads(history["events.jsonl"])
        bundle["history"] = {
            "schema.json": history["schema.json"], "events.jsonl": history["events.jsonl"],
            "installation.json": json.dumps(event), "current.json": json.dumps(release),
            "attempt.json": json.dumps(release)}
        bundle["sum"] = fingerprint([bundle["keys"], bundle["history"]])
        recovery.validate(bundle, release)
        bundle["history"]["installation.json"] = json.dumps(dict(event, run="other"))
        bundle["sum"] = fingerprint([bundle["keys"], bundle["history"]])
        with self.assertRaises(Blocked):
            recovery.validate(bundle, release)

    def test_last_event_without_newline_and_missing_attempt_are_not_restorable(self):
        for path in ("events.jsonl", "attempt.json"):
            with self.subTest(path=path):
                bundle = self.snapshot()
                history = bundle["history"]
                if path == "events.jsonl":
                    history[path] = history[path].rstrip()
                else:
                    del history[path]
                bundle["sum"] = fingerprint([bundle["keys"], history])
                with self.assertRaises(Blocked):
                    recovery.validate(bundle, self.data)

    def test_lost_publication_or_unresolved_request_after_rollback(self):
        newer = dict(self.data, version="v1.2.5", run=self.data["run"] + "1")
        save(self.input / "manifest.json", newer)
        with patch.object(deploy, "preflight"), patch.object(deploy, "actual", return_value={}), \
                patch.object(deploy, "install"), patch.object(deploy, "confirm", return_value={}), \
                redirect_stdout(StringIO()):
            deploy.prepare(self.root, self.input, newer, "registry")
            published(self.root, newer)
            save(self.state / "current.json", self.data)
            deploy.record_event(self.state, dict(operation="rollback", run="rollback", result="verified",
                                                actualVersion=self.data["version"], target=self.data["version"]))
        recovery.validate(self.snapshot(), self.data)
        for lose_receipt in (False, True):
            with self.subTest(lose_receipt=lose_receipt):
                bundle = self.snapshot()
                history = bundle["history"]
                for name in list(history):
                    if "v1.2.5" in name:
                        del history[name]
                if lose_receipt:
                    del history[str(deploy.request_path(self.state, newer["run"]).relative_to(self.state))]
                bundle["sum"] = fingerprint([bundle["keys"], history])
                with self.assertRaises(Blocked):
                    recovery.validate(bundle, self.data)

    def test_verified_then_cancelled_release_is_recoverable_without_publication(self):
        import rollback
        newer = dict(self.data, version="v1.2.5", previousRelease=self.data["version"],
                     run=self.data["run"] + "1", control="d"*40, build={"id": 7},
                     images={"api": "api", "web": "web"}, schema=self.data["schema"] | {"posts/2": {"risk": "expand"}})
        save(self.input / "manifest.json", newer)
        save(self.state / "schema.json", newer["schema"])
        api = {"releases/latest": dict(tag_name=self.data["version"]),
               "actions/runs/1571": dict(id=1571, run_attempt=1, status="completed", conclusion="cancelled",
                                         head_branch="main", head_sha=newer["control"], event="workflow_dispatch",
                                         path=".github/workflows/create-release.yml"),
               "actions/runs/1571/jobs?filter=all&per_page=100": dict(total_count=0, jobs=[])}
        live = {k: dict(ref=v) for k, v in newer["images"].items()}
        with patch.object(deploy, "preflight"), patch.object(deploy, "actual", return_value=live), \
                patch.object(deploy, "migrate"), patch.object(deploy, "replace"), patch.object(deploy, "validate"), \
                patch.object(deploy, "confirm", return_value=live), redirect_stdout(StringIO()), \
                patch.object(deploy, "rollback_schema", return_value=newer["schema"]):
            deploy.prepare(self.root, self.input, newer, "registry")
            rollback.rollback(self.root, self.data["version"], "registry", self.data["run"] + "2",
                              failed_run="1571", delivery=self.data["delivery"], github=api.__getitem__)
        recovery.validate(self.snapshot(), self.data)
        self.assertFalse((self.state / "published/v1.2.5.json").exists())
        for path, value in (("published/v1.2.5.json", json.dumps(newer)),
                            ("verified/v1.2.5/notes.md", "other"), ("verified/v1.2.5/verification.json", "{}")):
            bundle = self.snapshot()
            bundle["history"][path] = value
            bundle["sum"] = fingerprint([bundle["keys"], bundle["history"]])
            with self.subTest(path=path), self.assertRaises(Blocked):
                recovery.validate(bundle, self.data)

    def test_expanded_schema_requires_a_matching_verified_manifest(self):
        expanded = self.data["schema"] | {"posts/2": {"risk": "expand"}}
        save(self.state / "schema.json", expanded)
        with self.assertRaises(Blocked):
            recovery.validate(self.snapshot(), self.data)
        newer = dict(self.data, version="v1.2.5", schema=expanded, run=self.data["run"] + "1")
        save(self.input / "manifest.json", newer)
        with patch.object(deploy, "preflight"), patch.object(deploy, "actual", return_value={}), \
                patch.object(deploy, "install"), patch.object(deploy, "confirm", return_value={}), \
                redirect_stdout(StringIO()):
            deploy.prepare(self.root, self.input, newer, "registry")
            published(self.root, newer)
            save(self.state / "current.json", self.data)
            deploy.record_event(self.state, dict(operation="rollback", run="rollback", result="verified",
                                                actualVersion=self.data["version"], target=self.data["version"]))
        recovery.validate(self.snapshot(), self.data)
        save(self.state / "schema.json", self.data["schema"] | {"posts/2": {"risk": "breaking"}})
        with self.assertRaises(Blocked):
            recovery.validate(self.snapshot(), self.data)
