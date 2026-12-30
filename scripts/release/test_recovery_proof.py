import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
        self.data = dict(sample(), version="v1.0.1", run="run/1", schema=self.target)
        schema.save(self.state / "schema.json", self.old)
        self.job = dict(manifest=self.data, plan="a"*64, source=self.old, held=1999900)
        self.fp = dict(objects="2"*64, history="3"*64, data="4"*64)
        self.proof = dict(plan="a"*64, version="v1.0.1", source=schema.digest(self.old),
                          target=schema.digest(self.target), environment="staging",
                          archive="1700000000000000000-" + "1"*64 + ".dump.age",
                          issued=1700000100, expires=1700001900, before=self.fp, after=self.fp)
        self.job["held"] = 1699999900

    def test_non_transactional_blocked_as_expand(self):
        self.assertTrue(schema.dangerous("-- +goose NO  TRANSACTION\nCREATE INDEX CONCURRENTLY i ON t(id)"))

    def test_legacy_file_cannot_authorize_staging(self):
        schema.save(self.root / "approval.json", dict(approved=True, verified=True, point="trial",
            expires="2099-01-01T00:00:00Z", plan=schema.digest(["staging", self.data["sha"], self.target, ["users/2"]])))
        with patch("schema.migrator", return_value=list(self.old)) as run, self.assertRaises(ValueError):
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
