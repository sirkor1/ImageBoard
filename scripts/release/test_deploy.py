from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import patch

from deploy import compose, confirm, locked, install, preflight
from schema import migrator, read, save
from test_images import sample


class Deploy(unittest.TestCase):
    def test_api_and_migrator_trust_only_the_public_postgres_ca(self):
        with tempfile.TemporaryDirectory() as folder, patch("deploy.subprocess.run") as run:
            root = Path(folder) / "staging"
            (root / "secrets").mkdir(parents=True)
            (root / "state").mkdir()
            save(root / "config.json", dict(network="app", keys="keys", project="demo",
                                             apiPort=18080, webPort=13000))
            line = "IMAGEBOARD_DSN_BOOTSTRAP=postgres://ib_bootstrap:example@db.internal/imageboard"
            (root / "roles.env").write_text(line+"?sslmode=verify-full\n")
            (root / "api.env").write_text("PGPASSWORD=example\n")
            compose(root, sample(), "config", "-q")
            self.assertNotIn("Root Certificate=", run.call_args.kwargs["env"]["API_CONNECTION"])
            ca = root / "secrets/pg-ca.pem"
            pem = ssl.DER_cert_to_PEM_cert(ssl.create_default_context().get_ca_certs(binary_form=True)[0])
            ca.write_text(pem)
            ca.chmod(0o600)
            compose(root, sample(), "config", "-q")
            env = run.call_args.kwargs["env"]
            self.assertIn("SSL Mode=VerifyFull", env["API_CONNECTION"])
            self.assertIn("Root Certificate=/run/pg-ca.pem", env["API_CONNECTION"])
            self.assertIn("infrastructure/release/postgres-ca.yml", run.call_args.args[0])
            public = Path(env["PG_CA_FILE"])
            self.assertEqual(public.read_text(), pem)
            self.assertNotEqual(ca, public)
            self.assertTrue(public.stat().st_mode & 4)
            migrator(root, "image", "release")
            args = run.call_args.args[0]
            self.assertIn("infrastructure/release/migrator-ca.yml", args)
            self.assertEqual(run.call_args.kwargs["env"]["PG_CA_FILE"], str(public))
            self.assertNotIn("example@", " ".join(args))
            self.assertNotIn("infrastructure/release/app.yml", args)
            ca.write_text(pem+"-----BEGIN PRIVATE KEY-----\n")
            with self.assertRaises(ValueError):
                compose(root, sample(), "config", "-q")

    def test_migrator_rejects_weaker_tls_for_an_individual_module(self):
        with tempfile.TemporaryDirectory() as folder, patch("schema.subprocess.run") as run:
            root = Path(folder) / "staging"
            root.mkdir()
            save(root / "config.json", {"network": "example"})
            (root / "roles.env").write_text(
                "IMAGEBOARD_DSN_BOOTSTRAP=postgres://ib_bootstrap:example@db.internal/imageboard?sslmode=verify-full\n"
                "IMAGEBOARD_DSN_USERS=postgres://ib_users:example@db.internal/imageboard?sslmode=disable\n")
            with self.assertRaisesRegex(ValueError, "TLS"):
                migrator(root, "image", "release")
            run.assert_not_called()

    def test_real_environment_must_check_external_https_even_on_retry(self):
        data = dict(sample(), version="v0.1.0")
        with tempfile.TemporaryDirectory() as folder, patch("deploy.wait_http") as wait, \
                patch("deploy.actual", return_value={}), patch("deploy.subprocess.run") as run, \
                patch("deploy.compose"), patch("deploy.verify"):
            root = Path(folder) / "staging"
            root.mkdir()
            for login in ("http://127.0.0.1:3000/login", "https://localhost/login",
                          "https://127.0.0.1/login", "https://example.org/other#/login"):
                with self.subTest(login=login):
                    save(root / "config.json", {"login": login, "apiPort": 8080,
                                                "network": "test", "keys": "test-keys"})
                    with self.assertRaisesRegex(ValueError, "адрес входа"):
                        preflight(root, data, "ghcr.io/example/imageboard")
                    with self.assertRaisesRegex(ValueError, "адрес входа"):
                        confirm(root, data, {})
            wait.assert_not_called()
            run.assert_not_called()

    def test_similar_temporary_path_cannot_enable_rehearsal(self):
        from postgres import is_rehearsal, rehearsal_directory
        with rehearsal_directory() as root, tempfile.TemporaryDirectory(prefix="imageboard-rehearsal-") as folder:
            self.assertTrue(is_rehearsal(root))
            with self.assertRaises(ValueError):
                is_rehearsal(Path(folder))
        with self.assertRaises(ValueError):
            is_rehearsal(root)

    def test_unknown_profile_cannot_use_local_http_tls_or_run_migrator(self):
        from deploy import api_connection, checked_config
        with tempfile.TemporaryDirectory() as folder, patch("schema.subprocess.run") as run:
            for name in ("production", "other", "load-test"):
                root = Path(folder) / name
                root.mkdir()
                save(root / "config.json", dict(login="http://127.0.0.1:3000/login", network="demo"))
                (root / "api.env").write_text("PGPASSWORD=example")
                (root / "roles.env").write_text(
                    "IMAGEBOARD_DSN_BOOTSTRAP=postgres://ib_bootstrap:pw@db/data?sslmode=disable")
                for check in (api_connection, checked_config, lambda path: migrator(path, "image", "release")):
                    with self.subTest(name=name, check=check), self.assertRaisesRegex(ValueError, "окружение"):
                        check(root)
            run.assert_not_called()

    def test_lock_excludes_other_operation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with locked(root), self.assertRaises(OSError), locked(root):
                self.fail("Две операции получили блокировку")

    def test_migration_failure_preserves_working_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "state").mkdir()
            live = {"version": "v0.1.0"}
            save(root / "state/current.json", live)
            data = dict(sample(), version="v0.2.0")
            with patch("deploy.migrate", side_effect=ValueError), patch("deploy.replace") as replace:
                with self.assertRaises(ValueError):
                    install(root, data)
                replace.assert_not_called()
            self.assertEqual(live, read(root / "state/previous.json"))
            self.assertEqual(live, read(root / "state/current.json"))

    def test_database_settings_have_one_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            from deploy import api_connection
            root = Path(folder) / "staging"
            root.mkdir()
            (root / "roles.env").write_text(
                "IMAGEBOARD_DSN_BOOTSTRAP=postgres://ib_bootstrap:example@db.internal/imageboard?sslmode=verify-full")
            (root / "api.env").write_text("PGPASSWORD=example")
            connection = api_connection(root)
            self.assertIn("Host=db.internal;", connection)
            self.assertIn("Username=imageboard_api;", connection)
            self.assertNotIn("example", connection)
            (root / "api.env").write_text("ConnectionStrings__imageboard=Host=other")
            with self.assertRaises(ValueError):
                api_connection(root)
