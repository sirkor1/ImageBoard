from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from schema import current, migrate
from rehearse import approve_fixture
from test_images import sample

from schema import catalog, compare, compatible, require_approval, dangerous


class Schema(unittest.TestCase):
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

    def test_partial_ddl_interlocks_rollback_until_reconciled(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "state").mkdir()
            data = dict(sample(), schema={"users/1": {"risk": "breaking", "file": "change.sql"}})
            with patch("schema.catalog", return_value=data["schema"]), \
                    patch("schema.migrator", side_effect=[[], OSError("phase failed"), []]):
                approve_fixture(root, data)
                with self.assertRaises(OSError):
                    migrate(root, data)
            with patch("schema.migrator", return_value=[]), self.assertRaisesRegex(ValueError, "сверка"):
                current(root, data["images"]["migrator"])
