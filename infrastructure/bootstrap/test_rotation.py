"""Проверки явного намерения. Только синтетические секреты."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import run
import deploy
import rotation
from operations import Blocked


class Rotate(unittest.TestCase):
    def test_request_has_explicit_action_and_id(self):
        for bad in ({}, dict(id="1", target="registry"),
                    dict(id="a"*32, target="shell"), dict(id="a"*32, target="postgres-api", compromised=True),
                    dict(id="a"*32, target="registry", password="no"),
                    dict(id="a"*32, target="staging", compromised="false")):
            with self.assertRaises(Blocked):
                rotation.validate(bad)
        rotation.validate(dict(id="b"*32, target="staging", compromised=True))

    def test_idempotent_after_interruption_and_rejects_foreign_intent(self):
        before = {"kind": "postgres-api", "done": []}
        log = []
        def execute(stage):
            log.append(stage)
            if len(log) == 2:
                raise TimeoutError
        with self.assertRaises(TimeoutError):
            rotation.advance(before, execute, lambda: None)
        rotation.advance(before, execute, lambda: None)
        self.assertEqual(log, ["prepare", "activate", "activate", "verify", "retire", "confirm"])
        rotation.advance(before, execute, lambda: None)
        self.assertEqual(len(log), 6)
        with self.assertRaises(Blocked):
            rotation.advance(dict(before, done=["retire"]), execute, lambda: None)
        with self.assertRaises(Blocked):
            rotation.check_job({"id":"a"*32,"identity":"a"*64}, "b"*32, "b"*64, "registry", False)

    def test_only_api_login_can_change(self):
        original = "ib_posts=" + "a"*64 + "\nimageboard_api=" + "b"*64 + "\n"
        files = dict(database={"roles.env": original}, application={"api.env": "PGPASSWORD="+"b"*64+"\n"})
        changed = rotation.credentials(files)
        self.assertIn("imageboard_api_b", changed["api.env"])
        self.assertNotIn("b"*64, changed["roles.env"])
        self.assertIn("ib_posts=" + "a"*64, changed["roles.env"])
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "staging"
            root.mkdir()
            (root/"roles.env").write_text("IMAGEBOARD_DSN_BOOTSTRAP=postgres://ib_bootstrap:pw@db/data?sslmode=verify-full")
            (root/"api.env").write_text(changed["api.env"])
            self.assertIn("Username=imageboard_api_b;", deploy.api_connection(root))
            (root/"api.env").write_text(changed["api.env"].replace("imageboard_api_b", "postgres"))
            with self.assertRaises(ValueError):
                deploy.api_connection(root)
        second = rotation.credentials(dict(database={"roles.env":changed["roles.env"]},
                                            application={"api.env":changed["api.env"]}))
        self.assertNotIn("imageboard_api_b", second["api.env"])
        self.assertEqual(files["database"]["roles.env"], original)

    def test_transport_revoke_first_only_for_incident(self):
        self.assertEqual(rotation.steps("staging")[0], "prepare")
        self.assertEqual(rotation.steps("staging", True)[0], "revoke")
        self.assertNotIn("revoke", rotation.steps("registry"))

    def test_validate_accepts_only_scalars_and_job_bound_to_kind(self):
        for target in ([], {}, 1, None):
            with self.assertRaises(Blocked):
                rotation.validate(dict(target=target, id="a"*32))
        job = dict(id="e"*32, kind="registry", identity="d"*64, done=[], data={})
        with self.assertRaises(Blocked):
            rotation.check_job(job, job["id"], job["identity"], "postgres-api", False)

    def test_input_versions_are_bound_to_matching_consumers(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("observation", Path(__file__).parents[1]/"ansible/observe.py")
        observation = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(observation)
        observation.app = False
        observation.db = True
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ("roles.env", "postgres", "exporter", "backup", "key.pem", "ca.pem",
                         "cert.pem", "server.key", "server.crt"):
                (folder/name).write_text("private-input")
            before = observation.generations(folder)
            self.assertNotIn("private-input", json.dumps(before))
            for name, consumer in (("roles.env", "roles"), ("server.key", "postgres_tls"),
                                   ("cert.pem", "telemetry"), ("backup", "backup")):
                (folder/name).write_text("new-value")
                now = observation.generations(folder)
                self.assertEqual([k for k in before if now[k] != before[k]], [consumer])
                (folder/name).write_text("private-input")

    def test_detects_stale_profile_before_writing_either_side(self):
        candidate = "PGPASSWORD=" + "a"*64 + "\n"
        source = {"application":{"api.env":candidate}, "database":{"roles.env":"imageboard_api=" + "a"*64+"\n"}}
        role = rotation.credentials(source)
        import rotate_node
        from hashlib import sha256
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"api.env"
            path.write_text(candidate)
            previous = sha256(candidate.encode()).hexdigest()
            rotate_node.expect(path, previous, role["api.env"])
            path.write_text(role["api.env"])
            rotate_node.expect(path, previous, role["api.env"])
            path.write_text("changed")
            with self.assertRaises(ValueError):
                rotate_node.expect(path, previous, role["api.env"])

    def test_preflight_invalid_registry_does_not_replace_auth(self):
        import rotate_node
        auth = {"auths":{"ghcr.io":{"auth":"private"}}}
        with TemporaryDirectory() as tmp, patch.object(rotate_node, "call", side_effect=ValueError("401")), \
                patch.object(rotate_node, "put") as put:
            folder = Path(tmp)
            (folder/"state").mkdir()
            (folder/"state/current.json").write_text(json.dumps({"images":{
                name:"ghcr.io/sirkor1/imageboard/"+name+"@sha256:"+"a"*64 for name in ("api","web","migrator")}}))
            with patch.object(rotate_node, "RELEASE", folder), patch.object(rotate_node.os, "chown"), \
                    patch.object(rotate_node.pwd, "getpwnam"):
                with self.assertRaisesRegex(ValueError, "401"):
                    rotate_node.registry(folder, "probe", {"auth":auth})
            self.assertFalse((folder/"config.json").exists())

    def test_recover_only_intended_service_between_steps(self):
        self.assertEqual(rotation.retry_target({"kind":"postgres-api", "done":["prepare"]}), "APP-01")
        self.assertEqual(rotation.retry_target({"kind":"postgres-tls", "done":[]}), "DB-01")
        self.assertIsNone(rotation.retry_target({"kind":"postgres-api", "done":["prepare","activate","verify"]}))
        self.assertIsNone(rotation.retry_target(None))

    def test_staging_rebuilds_volatile_route_on_retry(self):
        from unittest.mock import Mock
        app = Mock()
        job = dict(kind="staging", data={"peer":"new"}, done=["prepare"])
        with patch.object(rotation, "probe"):
            rotation.delivery({"APP-01":app, "DB-01":Mock()}, {}, {}, None, {}, job, "probe")
        app.apply_role.assert_called_once_with("rotate_input", rotation_kind="staging",
                                              rotation_step="prepare", rotation_data=job["data"])

    def test_guard_does_not_expose_credentials(self):
        versions = rotation.intent(dict(target="registry", id="c"*32),
                                   dict(ghcr_user="owner", ghcr_token="secret"))
        self.assertNotIn("secret", json.dumps(versions))
        self.assertNotEqual(versions, rotation.intent(dict(target="registry", id="c"*32),
                                                     dict(ghcr_user="owner", ghcr_token="changed")))
