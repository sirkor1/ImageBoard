import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from schema import current, migrate
from rehearse import approve_fixture
from test_images import sample

from schema import catalog, compare, compatible, require_approval, dangerous


class Schema(unittest.TestCase):
    def test_extra_goose_annotation_after_down_is_not_an_addition(self):
        from schema import sql_policy
        for line in ("--   +goose Up", "--\t+goose Up", "  -- +goose Up"):
            text = "-- +goose Up\nCREATE TABLE users.t(id int);\n-- +goose Down\n" + line + "\nDROP TABLE users.t;"
            self.assertEqual(sql_policy(text, "users"), "unknown")

    def test_maintenance_phases_have_distinct_reasons(self):
        import schema
        for ddl, kind in (("CREATE INDEX i ON users.t(id);", "blocking_index"),
                          ("-- +goose NO TRANSACTION\nCREATE INDEX CONCURRENTLY i ON users.t(id);", "concurrent_index"),
                          ("-- +goose NO TRANSACTION\nVACUUM;", "non_transactional"),
                          ("UPDATE users.t SET n=0;", "backfill"),
                          ("ALTER TABLE users.t RENAME COLUMN id TO x;", "contract")):
            self.assertEqual(schema.sql_policy("-- +goose Up\n" + ddl, "users"), kind)

    def test_only_simple_reviewed_additions_belong_to_an_online_release(self):
        from schema import validate_catalog
        key = "users/20310101010101"
        def verify(body, review=None):
            sql = "-- +goose Up\n" + body + "\n-- +goose Down\nDROP TABLE users.t;\n"
            sha = hashlib.sha256(sql.encode()).hexdigest()
            record = dict(hash=sha, file="new.sql", risk="expand")
            if review:
                record["online"] = review
            return validate_catalog({key: record}, [(key, sql, sha, "new.sql")])
        review = dict(read="both", write="both", retry="reconcile")
        for ddl in ("CREATE TABLE users.t(id int, label text);",
                    "ALTER TABLE users.profiles ADD COLUMN alias_name text;"):
            self.assertIn(key, verify(ddl, review))
        for decision in (None, dict(review, write="candidate"), dict(review, read="current"),
                         dict(review, retry="blind")):
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                verify("ALTER TABLE users.t ADD COLUMN label text;", decision)
        for ddl in ("ALTER TABLE users.t RENAME COLUMN id TO x;",
                    "ALTER TABLE users.t ADD COLUMN n int NOT NULL;",
                    "ALTER TABLE users.t ADD COLUMN n int DEFAULT 1;",
                    "ALTER TABLE posts.t ADD COLUMN n int;",
                    "CREATE INDEX idx ON users.t(id);",
                    "CREATE INDEX CONCURRENTLY idx ON users.t(id);",
                    "-- +goose NO TRANSACTION\nCREATE TABLE users.t(id int);",
                    "CREATE TABLE users.t(id int);\n-- +goose DownFake\nDROP TABLE users.t;",
                    "CREATE TABLE users.t(id int);\nTRUNCATE users.profiles;",
                    "UPDATE users.t SET n=0;", "LOCK users.t;", "SELECT pg_sleep(60);"):
            with self.subTest(ddl=ddl), self.assertRaises(ValueError):
                verify(ddl, review)

    def test_migrator_sets_database_limits_for_each_connection(self):
        import schema
        with tempfile.TemporaryDirectory(prefix="imageboard-rehearsal-") as tmp, patch("schema.subprocess.run") as run:
            root = Path(tmp)
            schema.save(root / "config.json", {"network": "test"})
            schema.migrator(root, "image", "release")
            command = run.call_args.args[0]
            self.assertEqual(command[:2], ["docker", "compose"])
            self.assertEqual(command[-9:], ["run", "--rm", "--no-deps", "-T", "--pull", "never",
                                            "migrator", "-phase", "release"])
            env = run.call_args.kwargs["env"]
            self.assertEqual(env["MIGRATOR_IMAGE"], "image")
            self.assertEqual(env["MIGRATOR_ENV"], str(root / "roles.env"))
            self.assertEqual(env["APP_NETWORK"], "test")
            self.assertNotIn(str(root / "roles.env"), command)
            service = Path("infrastructure/release/migrator.yml").read_text()
            self.assertIn("PGOPTIONS: -c lock_timeout=1s -c statement_timeout=240s", service)
            self.assertIn("format: raw", service)

    def test_incomplete_or_divergent_plan_cannot_start_ddl(self):
        import schema
        with tempfile.TemporaryDirectory(prefix="imageboard-rehearsal-") as tmp:
            root = Path(tmp)
            (root / "state").mkdir()
            item = dict(risk="expand", file="x.sql")
            data = dict(sample(), schema={"users/1": item, "users/2": item})
            schema.save(root / "state/schema.json", {"users/1": item})
            for bad in ([], ["users/1"], ["users/3"], ["users/2", "users/2"]):
                with patch("schema.migrator", return_value=dict(applied=["users/1"], pending=bad)) as run:
                    with self.assertRaises(ValueError):
                        migrate(root, data, reviewed_schema=data["schema"])
                    self.assertEqual([x.args[2] for x in run.call_args_list], ["plan"])
                    self.assertFalse((root / "state/uncertain.json").exists())

    def test_catalog_matches_checkout(self):
        self.assertGreaterEqual(len(catalog()), 30)

    def test_unknown_changed_or_partial_history(self):
        item = {"hash": "a", "risk": "expand"}
        with self.assertRaises(ValueError):
            compare({"users/1": item}, {}, ["users/1"])
        with self.assertRaises(ValueError):
            compare({"users/1": item}, {"users/1": dict(item, hash="b")}, ["users/1"])
        with self.assertRaises(ValueError):
            compare({"users/1": item}, {"users/1": item}, [])

    def test_approval_and_rollback(self):
        for sql in ("DROP TABLE t", "UPDATE t SET x = 1", "ALTER TABLE t ALTER COLUMN c TYPE int"):
            self.assertTrue(dangerous(sql))
        self.assertFalse(dangerous("CREATE TABLE t(id int);\n-- +goose Down\nDROP TABLE t;"))
        item = {"hash": "a", "risk": "expand"}
        old = {"users/1": item}
        new = dict(old, **{"users/2": dict(item, risk="breaking")})
        self.assertFalse(compatible(old, new))
        self.assertTrue(compatible(old, dict(old, **{"users/2": item})))
        require_approval(dict(plan="x", point="trial", verified=True, approved=True,
                              expires="2099-01-01T00:00:00Z"), "x")
        for proof in (None, {}, {"verified": True, "plan": "x"}):
            with self.assertRaises(ValueError):
                require_approval(proof, "x")

    def test_unknown_profile_cannot_use_fixture_approval(self):
        with tempfile.TemporaryDirectory() as tmp, patch("schema.migrator") as run:
            for name in ("production", "other", "trial"):
                root = Path(tmp) / name
                root.mkdir()
                (root / "approval.json").write_text("{}")
                with self.assertRaisesRegex(ValueError, "окружение"):
                    migrate(root, dict(sample(), schema={}), reviewed_schema={})
            run.assert_not_called()

    def test_partial_ddl_interlocks_rollback_until_reconciled(self):
        with tempfile.TemporaryDirectory(prefix="imageboard-rehearsal-") as folder:
            root = Path(folder)
            (root / "state").mkdir()
            data = dict(sample(), schema={"users/1": {"risk": "breaking", "file": "change.sql"}})
            plan = dict(applied=[], pending=["users/1"])
            with patch("schema.catalog", return_value=data["schema"]), \
                    patch("schema.migrator", side_effect=[plan, plan, OSError("phase failed")]):
                approve_fixture(root, data)
                with self.assertRaises(OSError):
                    migrate(root, data)
            with patch("schema.migrator", return_value=[]), self.assertRaisesRegex(ValueError, "сверка"):
                current(root, data["images"]["migrator"])
