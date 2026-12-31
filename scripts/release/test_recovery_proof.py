import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import remote
import schema
from test_images import sample


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "staging"
        self.state = self.root / "state"
        self.state.mkdir(parents=True)
        self.old = {"users/1": {"risk": "initial"}}
        self.target = {**self.old, "users/2": {"risk": "breaking", "file": "change.sql"}}
        self.plan = dict(applied=list(self.old), pending=["users/2"])
        self.data = dict(sample(), version="v1.0.1", run="run/1", schema=self.target)
        schema.save(self.state / "schema.json", self.old)
        self.job = dict(manifest=self.data, plan="a"*64, source=self.old, held=1699999900)
        self.fp = dict(objects="2"*64, history="3"*64, data="4"*64)
        self.proof = dict(plan="a"*64, version="v1.0.1", source=schema.digest(self.old),
                          target=schema.digest(self.target), environment="staging",
                          archive="1700000000000000000-" + "1"*64 + ".dump.age",
                          issued=1700000100, expires=1700001900, before=self.fp, after=self.fp)

    def test_only_staging_accepts_bounded_signed_review(self):
        msg = dict(oidc="test", run="11", attempt="1", sha="a"*40, operation="schema", target="staging",
                   version="v1.0.1", action="approve", checksum="a"*64, report="AAAA")

        def parse(scope, value):
            return remote.parse(scope, "imageboard", io.BytesIO(json.dumps(value).encode()))

        self.assertEqual(remote.workflow(parse("staging", msg)), "schema-approval")
        for scope in ("production", "infra-plan", "infra-apply"):
            with self.assertRaises(ValueError):
                parse(scope, msg)
        for fields in (dict(report=""), dict(report="A"*4097), dict(action="force"), dict(action="hold"),
                       dict(target="production"), dict(version="main"), dict(token="test")):
            with self.assertRaises(ValueError):
                parse("staging", dict(msg, **fields))

    def test_request_defers_maintenance_without_creating_a_hold_or_pending_release(self):
        with self.assertRaises(schema.WaitingForReview) as why:
            schema.request(self.root, self.data, "a"*64)
        self.assertEqual(remote.failure_code(why.exception), 18)
        self.assertEqual([p.name for p in self.state.iterdir()], ["schema.json"])
        schema.save(self.state / "schema-request.json", self.job)
        for data, plan in ((self.data, "b"*64), (dict(self.data, version="v1.1.0"), "a"*64)):
            with self.assertRaises(schema.InvalidEvidence):
                schema.request(self.root, data, plan)
        self.assertFalse((self.state / "pending-release.json").exists())
        self.assertFalse((self.state / "uncertain.json").exists())

    def test_backup_busy_before_ddl_is_retryable_but_ambiguous_failure_is_not(self):
        (self.state / "schema.json").unlink()
        old = dict(self.data, schema=self.old)
        self.old["users/1"]["file"] = "initial.sql"
        for code, output, deferred in ((75, b"IB_BACKUP_DEFERRED_V1\n", True), (75, b"", False),
                                       (1, b"IB_BACKUP_DEFERRED_V1\n", False)):
            error = subprocess.CalledProcessError(code, ["compose"], output=output)
            marker = self.state / "uncertain.json"
            with patch("schema.migrator", side_effect=[[], error, []]), self.assertRaises(
                    BlockingIOError if deferred else subprocess.CalledProcessError):
                schema.migrate(self.root, old, reviewed_schema=self.old, first_install=True)
            self.assertEqual(marker.exists(), not deferred)
            marker.unlink(missing_ok=True)

    def test_initial_path_refuses_existing_history(self):
        with patch("schema.migrator", return_value=self.plan) as run, self.assertRaisesRegex(ValueError, "пустая"):
            schema.migrate(self.root, dict(self.data, build={"migratorPlan": 1}),
                           reviewed_schema=self.target, first_install=True)
        self.assertEqual([x.args[2] for x in run.call_args_list], ["plan"])

    def test_old_tag_can_only_initialize_a_confirmed_empty_database(self):
        (self.state / "schema.json").unlink()
        old = dict(self.data, schema=self.old)
        self.old["users/1"]["file"] = "initial.sql"
        with patch("schema.migrator", side_effect=[[], None, list(self.old)]) as run:
            schema.migrate(self.root, old, reviewed_schema=self.old, first_install=True)
        self.assertEqual([x.args[2] for x in run.call_args_list], ["history", "release", "history"])
        with patch("schema.migrator", return_value=list(self.old)) as run, self.assertRaisesRegex(ValueError, "пустая"):
            schema.migrate(self.root, old, reviewed_schema=self.old, first_install=True)
        self.assertEqual([x.args[2] for x in run.call_args_list], ["history"])

    def test_missing_plan_contract_stops_before_pending_or_pull(self):
        import base64
        data = dict(self.data, control="1"*40, delivery="2"*64, build=dict(id=1, attempt=1, artifact=1),
                    run=f"https://github.com/{remote.REPO}/actions/runs/1")
        data["images"] = {k: v.replace("example/", "sirkor1/") for k, v in data["images"].items()}
        plan = dict(manifest=data, notes="")
        msg = dict(plan=base64.b64encode(json.dumps(plan).encode()), checksum=schema.digest(plan),
                   sha=data["control"], run="1")
        with patch("remote.INSTALLED", Path(data["delivery"])), patch("remote.public") as public:
            with self.assertRaises(ValueError):
                remote.promote(self.root, msg)
            public.assert_not_called()
        self.assertFalse((self.state / "pending-release.json").exists())

    def test_cancel_recovers_if_connection_dies_during_stop(self):
        path = self.state / "schema-request.json"
        live = dict(self.data, schema=self.old)
        schema.save(self.state / "current.json", live)
        schema.save(path, dict(manifest=self.data, source=self.old, plan=self.job["plan"]))
        msg = dict(action="hold", run="11", version=self.data["version"], checksum=self.job["plan"])
        with patch("schema.REVIEWER", path), patch("images.verify"), patch("images.inspect", return_value={"Id": "id"}), \
                patch("schema.current", return_value=self.old), patch("deploy.confirm") as confirm, \
                patch("deploy.compose", side_effect=[OSError(), None]) as compose:
            with self.assertRaises(OSError):
                schema.review(self.root, msg)
            schema.review(self.root, dict(msg, action="cancel", run="12"))
            compose.assert_called_with(self.root, live, "start", "api")
            confirm.assert_called_once()
            self.assertFalse(path.exists())

    def test_crash_after_ddl_needs_separate_confirmation_and_exact_archive(self):
        path = self.state / "schema-request.json"
        marker = self.state / "uncertain.json"
        job = dict(self.job, report="approved", approval="2", archive=self.proof["archive"], after=self.fp)
        schema.save(path, job)
        schema.save(self.state / "pending-release.json", dict(plan=job["plan"]))
        schema.save(self.state / "attempt.json", self.data)
        msg = dict(action="reconcile", report="signed", version=self.data["version"], checksum=job["plan"], run="3")
        with patch("schema.stopped"), patch("schema.time.time", return_value=1700000150), \
                patch("schema.verified_report", return_value=self.proof) as verify, \
                patch("schema.migrator", side_effect=[self.plan, list(self.old), self.fp, OSError()]) as run:
            with self.assertRaises(OSError):
                schema.migrate(self.root, self.data, reviewed_schema=self.target)
            self.assertTrue(schema.read(path)["consumed"])
            with self.assertRaises(ValueError):
                schema.review(self.root, dict(msg, run="2"))
            verify.return_value = dict(self.proof, archive="1700000000000000000-" + "7"*64 + ".dump.age")
            with self.assertRaises(ValueError):
                schema.review(self.root, msg)
            self.assertTrue(marker.exists())
            verify.return_value = self.proof
            run.side_effect = [list(self.target), self.fp]
            schema.review(self.root, msg)
            with self.assertRaises(ValueError):
                schema.review(self.root, msg)
            self.assertEqual([x.args[2] for x in run.call_args_list].count("release"), 1)
        self.assertFalse(marker.exists())
        self.assertEqual(schema.read(self.state / "schema.json"), self.target)
        self.assertEqual(len(list((self.state / "reconciled").iterdir())), 1)

    def test_rolled_back_online_ddl_requires_confirmed_before_and_separate_retry(self):
        target = {**self.old, "users/2": dict(risk="expand", online=schema.ONLINE, file="add.sql")}
        data = dict(self.data, schema=target)
        job = dict(manifest=data, source=self.old, plan=self.job["plan"], incident="c"*32, pending=["users/2"])
        proof = dict(self.proof, target=schema.digest(target), after=dict(self.fp, objects="d"*64))
        marker = self.state / "uncertain.json"
        schema.save(marker, job)
        schema.save(self.state / "pending-release.json", dict(plan=job["plan"]))
        schema.save(self.state / "attempt.json", data)
        msg = dict(action="reconcile", report="signed", version=data["version"], checksum=job["plan"], run="3")
        with patch("schema.time.time", return_value=1700000150), \
                patch("schema.verified_report", return_value=proof), patch("schema.migrator") as run:
            for field in ("objects", "history", "data"):
                run.side_effect = [list(self.old), dict(self.fp, **{field: "f"*64})]
                with self.assertRaises(ValueError):
                    schema.review(self.root, msg)
                self.assertTrue(marker.exists())
            run.side_effect = [list(self.old), self.fp]
            schema.review(self.root, msg)
            self.assertFalse(marker.exists())
            self.assertEqual(schema.read(self.state / "schema.json"), self.old)
            self.assertEqual(schema.read(self.state / "reconciled" / ("c"*32 + ".json"))["observed"], "before")
            self.assertNotIn("release", [x.args[2] for x in run.call_args_list])
            run.side_effect = [self.plan, None, list(target)]
            schema.migrate(self.root, data, reviewed_schema=target)
            self.assertEqual(schema.read(self.state / "schema.json"), target)
            self.assertEqual([x.args[2] for x in run.call_args_list].count("release"), 1)

    def test_old_delivery_is_rejected_before_public_or_database_operations(self):
        import base64
        data = dict(self.data, control="1"*40, delivery="2"*64, build=dict(id=1, attempt=1, artifact=1, migratorPlan=1),
                    run=f"https://github.com/{remote.REPO}/actions/runs/1")
        plan = dict(manifest=data, notes="")
        msg = dict(plan=base64.b64encode(json.dumps(plan).encode()), checksum=schema.digest(plan),
                   sha=data["control"], run="1")
        with patch("remote.INSTALLED", Path("3"*64)), patch("remote.validate"), patch("remote.public") as public:
            with self.assertRaisesRegex(ValueError, "Другой план"):
                remote.promote(self.root, msg)
            public.assert_not_called()

    def test_non_transactional_blocked_as_expand(self):
        self.assertTrue(schema.dangerous("-- +goose NO  TRANSACTION\nCREATE INDEX CONCURRENTLY i ON t(id)"))

    def test_legacy_file_cannot_authorize_staging(self):
        schema.save(self.root / "approval.json", dict(approved=True, verified=True, point="trial",
            expires="2099-01-01T00:00:00Z", plan=schema.digest(["staging", self.data["sha"], self.target, ["users/2"]])))
        with patch("schema.migrator", return_value=self.plan) as run, self.assertRaises(ValueError):
            schema.migrate(self.root, self.data, reviewed_schema=self.target)
        self.assertNotIn("release", [call.args[2] for call in run.call_args_list])

    def test_only_complete_fresh_evidence_after_hold(self):
        schema.validate_report(self.job, self.proof, 1700000150)
        for key in self.proof:
            with self.subTest(key=key), self.assertRaises(ValueError):
                schema.validate_report(self.job, {k: v for k, v in self.proof.items() if k != key}, 1700000150)
        for delta in [dict(plan="f"*64), dict(environment="production"), dict(version="v1.0.2"),
                      dict(source="0"*64), dict(target="1"*64), dict(before={}), dict(after=dict(self.fp, data="")),
                      dict(archive="1699990000000000000-" + "1"*64 + ".dump.age"),
                      dict(issued=1700000160), dict(expires=1700000150), dict(expires=1700100000)]:
            with self.assertRaises(ValueError):
                schema.validate_report(self.job, dict(self.proof, **delta), 1700000150)
        with self.assertRaises(ValueError):
            schema.validate_report(dict(self.job, held=0), dict(self.proof, issued=1700086400,
                                   expires=1700088200), 1700086401)

    def test_reconciliation_compares_all_three_and_history_without_up(self):
        schema.save(self.state / "uncertain.json", self.job)
        for field in self.fp:
            with patch("schema.migrator", side_effect=[list(self.target), dict(self.fp, **{field: "7"*64})]), \
                    self.assertRaises(ValueError):
                schema.match_state(self.root, self.job, self.proof, "after")
        with patch("schema.migrator", return_value=list(self.old)), self.assertRaises(ValueError):
            schema.match_state(self.root, self.job, self.proof, "after")
        self.assertTrue((self.state / "uncertain.json").exists())
        self.assertEqual(self.old, schema.read(self.state / "schema.json"))
