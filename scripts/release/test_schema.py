import unittest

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
