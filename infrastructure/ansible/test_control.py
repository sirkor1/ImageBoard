import unittest
from control import require_plan, check_actions, fingerprint, scope


class ControlTests(unittest.TestCase):
    def test_drift(self):
        data = {"sha": "abc", "target": "demo", "host": "APP-01", "changes": ["files"]}
        approved = fingerprint(data)
        require_plan(approved, data)
        for key in data:
            with self.assertRaises(ValueError):
                require_plan(approved, {**data, key: "different"})

    def test_no_replace(self):
        for actions in (["delete"], ["delete", "create"], ["create", "delete"]):
            with self.assertRaises(ValueError):
                check_actions({"resource_changes": [{"address": "bucket", "change": {"actions": actions}}]})

    def test_scope(self):
        for role, action in [("all", "maintain"), ("application", "database"), ("database", "shell")]:
            with self.assertRaises(ValueError):
                scope(role, action)
        scope("application", "bootstrap")
