import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bundle
import deploy
import remote
from rollback import rollback
from schema import read, save
from test_images import sample


PREFIX = "https://github.com/sirkor1/ImageBoard/actions/runs/"
REPO = "ghcr.io/example/imageboard"


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "staging"
        self.state = self.root / "state"
        self.input = self.root / "input"
        self.input.mkdir(parents=True)
        (self.state / "published").mkdir(parents=True)
        self.pending = self.state / "pending-release.json"
        self.journal = self.state / "events.jsonl"
        self.live = dict(sample(), version="v1.0.0", run=PREFIX+"10",
                         schema={"users/1": {"risk": "initial"}}, delivery="f"*64)
        images = {k: v.replace("b"*64, "c"*64) for k, v in self.live["images"].items()}
        self.new = dict(self.live, version="v1.0.1", run=PREFIX+"11", images=images)
        for name in ("current", "attempt", "published/v1.0.0"):
            save(self.state / (name+".json"), self.live)
        save(self.state / "schema.json", self.live["schema"])
        self.ids = {"api": "1", "web": "2"}
        self.original = {k: dict(ref=self.live["images"][k], id=v, status="running")
                         for k, v in self.ids.items()}
        for name, value in (("preflight", self.ids), ("actual", self.original),
                            ("current", self.live["schema"]), ("confirm", self.original),
                            ("verify", "migrator"), ("migrate", None), ("replace", None)):
            hook = patch.object(deploy, name, return_value=value)
            setattr(self, name, hook.start())
            self.addCleanup(hook.stop)

    def prepare(self, data):
        save(self.input / "manifest.json", data)
        (self.input / "notes.md").write_text("notes")
        return deploy.prepare(self.root, self.input, data, REPO)

    def fail_release(self, after=False):
        step = self.confirm if after else self.preflight
        step.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.prepare(self.new)
        step.side_effect = None
        if after:
            self.actual.return_value = {k: dict(ref=self.new["images"][k], id="3", status="running")
                                        for k in self.ids}
        self.replace.reset_mock()
        self.migrate.reset_mock()

    def recover(self, failed="11", run="12"):
        return rollback(self.root, self.live["version"], REPO, PREFIX+run, failed_run=failed,
                        delivery=self.live["delivery"])

    def test_pull_failure_confirm_old_pair_then_release_fix(self):
        self.fail_release()
        with self.assertRaises(ValueError):
            self.recover(None)
        with self.assertRaises(ValueError):
            self.recover("13")
        self.assertTrue(self.pending.exists())
        self.recover()
        self.verify.assert_called_once_with(self.live["images"]["migrator"], self.live["sha"])
        self.assertFalse(self.pending.exists())
        self.replace.assert_not_called()
        self.migrate.assert_not_called()
        self.assertEqual(remote.status(self.root, "11")["stage"], "aborted")
        self.assertEqual(remote.status(self.root, "12")["result"], "verified")
        with self.assertRaises(ValueError):
            self.prepare(self.new)
        fix = dict(self.new, version="v1.0.2", run=PREFIX+"13")
        self.assertEqual(self.prepare(fix)["result"], "verified")

    def test_retry_rechecks_live_version_before_migration(self):
        self.confirm.side_effect = TimeoutError
        with patch.object(deploy.preview, "ROOT", self.root), patch.object(
                deploy.preview, "inspect", return_value={"Id": "1"}), self.assertRaises(TimeoutError):
            self.prepare(self.new)
        self.assertEqual(self.confirm.call_args.args[1], self.live)
        self.migrate.assert_not_called()
        self.replace.assert_not_called()
        self.assertEqual(read(self.state / "current.json"), self.live)

    def test_after_replace_failure_and_interrupted_recovery(self):
        self.fail_release(after=True)
        self.confirm.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.recover()
        self.assertTrue(self.pending.exists())
        self.assertEqual(remote.status(self.root, "11")["next"], "retry_rollback")
        for query in ("11", "12"):
            result = remote.status(self.root, query)
            self.assertEqual(result["next"], "retry_rollback")
            self.assertEqual(result["rollback_run"], "12")
        with self.assertRaises(ValueError):
            self.recover(run="14")
        with self.assertRaises(ValueError):
            self.prepare(self.new)
        self.actual.return_value = self.original
        self.confirm.side_effect = None
        self.recover()
        self.replace.assert_called_once()
        self.verify.assert_called_with(self.new["images"]["migrator"], self.new["sha"])
        self.migrate.assert_not_called()
        self.assertEqual(read(self.state / "current.json"), self.live)
        self.assertFalse(self.pending.exists())
        self.assertEqual(json.loads(self.journal.read_text().splitlines()[-1])["actualVersion"], "v1.0.0")

    def test_lost_reply_does_not_repeat_recovery(self):
        self.fail_release()
        with patch.object(Path, "unlink", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.recover()
        self.assertTrue(self.pending.exists())
        history = self.journal.read_bytes()
        self.assertEqual(remote.status(self.root, "12")["next"], "retry_rollback")
        self.recover()
        self.recover()
        self.assertFalse(self.pending.exists())
        self.assertEqual(history, self.journal.read_bytes())
        self.replace.assert_not_called()
        self.migrate.assert_not_called()

    def test_pull_failure_after_recovery_uses_the_confirmed_version(self):
        self.fail_release(after=True)
        self.recover()
        self.actual.return_value = self.original
        self.new = dict(self.new, version="v1.0.2", run=PREFIX+"13")
        self.fail_release()
        self.recover("13", "14")
        self.assertEqual(remote.status(self.root, "13")["next"], "new_release")
        self.replace.assert_not_called()
        self.migrate.assert_not_called()

    def test_failed_attempt_can_be_distinguished_from_a_lost_reply(self):
        self.fail_release()
        self.assertEqual(remote.status(self.root, "11")["stage"], "attempt_failed")

    def test_recover_after_handler_upgrade_requires_verified_compatible_compose(self):
        new = "e"*64
        self.new["delivery"] = new
        self.fail_release(after=True)

        def execute():
            rollback(self.root, self.live["version"], REPO, PREFIX+"12", failed_run="11", delivery=new)

        original = bundle.payload(Path(__file__).resolve().parents[2])
        changed = dict(original)
        changed["scripts/release/remote.py"] += "\n# approved change\n"
        with patch.object(bundle, "current", return_value=new), patch.object(
                bundle, "installed_contract", side_effect=lambda _, rev: bundle.contract(
                    original if rev == self.live["delivery"] else changed)):
            changed["infrastructure/release/app.yml"] += "\n# different contract\n"
            with self.assertRaises(ValueError):
                execute()
            self.assertTrue(self.pending.exists())
            self.replace.assert_not_called()
            changed["infrastructure/release/app.yml"] = original["infrastructure/release/app.yml"]
            execute()
            self.assertFalse(self.pending.exists())
            self.replace.assert_called_once()

    def test_legacy_manifest_cannot_prove_compose_compatibility(self):
        self.fail_release(after=True)
        previous = dict(self.live)
        del previous["delivery"]
        save(self.state / "published/v1.0.0.json", previous)
        with self.assertRaises(ValueError):
            self.recover()
        self.assertTrue(self.pending.exists())
        self.replace.assert_not_called()

    def test_different_attempt_or_delivery_cannot_replace_the_pair(self):
        self.fail_release(after=True)
        with self.assertRaises(ValueError):
            rollback(self.root, "v1.0.0", REPO, PREFIX+"12", failed_run="11", delivery="e"*64)
        save(self.state / "attempt.json", dict(self.new, sha="9"*40))
        with self.assertRaises(ValueError):
            self.recover()
        self.assertTrue(self.pending.exists())
        self.replace.assert_not_called()

    def test_markers_unknown_images_and_breaking_schema_keep_lock(self):
        self.fail_release(after=True)
        for name in ("uncertain.json", "schema-request.json", "verified/v1.0.1", "published/v1.0.1.json"):
            path = self.state / name
            path.parent.mkdir(exist_ok=True)
            save(path, {})
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.recover()
            path.unlink()
        with patch.object(deploy, "actual", return_value={"api": {"ref": "foreign"}}):
            with self.assertRaises(ValueError):
                self.recover()
        self.current.return_value = dict(self.live["schema"], extra={"risk": "breaking"})
        with self.assertRaises(ValueError):
            self.recover()
        self.assertTrue(self.pending.exists())
        self.replace.assert_not_called()

    def test_unfinished_publication_cannot_be_cancelled(self):
        self.prepare(self.new)
        with self.assertRaises(ValueError):
            self.recover()
        self.assertTrue(self.pending.exists())
        self.assertEqual(remote.status(self.root, "11")["next"], "publish")

    def test_interrupted_confirmation_allows_only_the_original_manual_return(self):
        self.new.update(build={"id": 7}, control="e"*40, previousRelease=self.live["version"])
        self.prepare(self.new)
        plan = read(self.pending)["plan"]
        source = dict(id=11, run_attempt=1, status="completed", conclusion="cancelled", head_branch="main", head_sha="e"*40,
                      path=".github/workflows/create-release.yml", event="workflow_dispatch")
        job = dict(id=1, run_id=11, run_attempt=1, name="configuration-confirmed-" + plan, conclusion="skipped")
        api = {"releases/latest": dict(tag_name="v1.0.0"), "actions/runs/11": source,
               "actions/runs/11/jobs?filter=all&per_page=100":
               dict(total_count=1, jobs=[job])}
        self.replace.reset_mock()
        self.migrate.reset_mock()
        self.actual.return_value = {k: dict(ref=self.new["images"][k], id="3", status="running")
                                    for k in self.ids}

        def abort(run="12"):
            return rollback(self.root, self.live["version"], REPO, PREFIX+run, failed_run="11",
                            delivery=self.live["delivery"], github=api.__getitem__)

        for row, changes in ((source, dict(status="in_progress")), (source, dict(id=15)),
                             (job, dict(conclusion="success")), (source, dict(conclusion="success")),
                             (source, dict(head_sha="d"*40)), (api["releases/latest"], dict(tag_name="v1.0.1"))):
            with patch.dict(row, changes), self.assertRaises(ValueError):
                abort()
        with patch.object(deploy, "current", return_value={"unknown": {"risk": "breaking"}}), self.assertRaises(ValueError):
            abort()
        self.replace.assert_not_called()
        self.assertTrue(self.pending.exists())
        with patch.object(Path, "unlink", side_effect=OSError("lost response")), self.assertRaises(OSError):
            abort()
        self.actual.return_value = self.original
        history = self.journal.read_bytes()
        with self.assertRaises(ValueError):
            abort("14")
        abort()
        abort()
        self.assertEqual(self.journal.read_bytes(), history)
        self.assertEqual(read(self.state / "current.json"), self.live)
        self.assertEqual(remote.status(self.root, "11")["stage"], "aborted")
        self.assertFalse(self.pending.exists())
        self.replace.assert_called_once()
        self.migrate.assert_not_called()
