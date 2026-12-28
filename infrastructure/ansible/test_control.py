import unittest
from control import require_plan, fingerprint, scope


class ControlTests(unittest.TestCase):
    def test_drift(self):
        data = {"sha": "abc", "target": "demo", "host": "APP-01", "changes": ["files"]}
        approved = fingerprint(data)
        require_plan(approved, data)
        for key in data:
            with self.assertRaises(ValueError):
                require_plan(approved, {**data, key: "different"})

    def test_backup_demo_only(self):
        for role in ("database", "monitoring"):
            scope(role, "backup")
            with self.assertRaises(ValueError):
                scope(role, "backup", "load-test")
        for role, action in (("application", "backup"), ("storage", "storage")):
            with self.assertRaises(ValueError):
                scope(role, action)

    def test_scope(self):
        for role, action in [("all", "maintain"), ("application", "database"), ("database", "shell")]:
            with self.assertRaises(ValueError):
                scope(role, action)
        scope("application", "bootstrap")

    def test_compose_drift(self):
        from control import services
        state = {"container": "app-db-1", "state": "running", "id": "abc", "image": "postgres:18"}
        snapshot = services([state])
        with self.assertRaises(ValueError):
            require_plan(fingerprint(snapshot), services([dict(state, state="exited")]))
        self.assertNotIn("secret", str(services([dict(state, command="secret")])))

    def test_load_cannot_target_central_monitoring(self):
        with self.assertRaises(ValueError):
            scope("monitoring", "monitoring", "load-test")
        scope("application", "monitoring", "load-test")
