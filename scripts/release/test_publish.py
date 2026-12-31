import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy import confirm
from stand import wait_http
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from publish import complete, publish
from schema import save
from test_images import sample


class Registry:
    def __init__(self):
        self.tag = None
        self.draft = None
        self.fail = True
        self.created = 0

    def ref(self, name):
        return "a"*40 if name.startswith("heads/") else self.tag

    def tag_version(self, version, sha):
        self.tag = sha

    def release(self, version):
        return self.draft

    def create(self, data, notes):
        self.created += 1
        self.draft = {"id": 1, "tag_name": data["version"], "prerelease": False, "draft": True, "assets": [], "body": notes}
        return self.draft

    def upload(self, release, path):
        if self.fail and release["assets"]:
            self.fail = False
            raise OSError("interrupted")
        asset = {"name": path.name, "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()}
        release["assets"].append(asset)
        return asset

    def finish(self, release):
        release["draft"] = False


class Publish(unittest.TestCase):
    def test_conflict_retry_and_repeat(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = dict(sample(), version="v0.1.0", run="run")
            save(root / "manifest.json", data)
            save(root / "verification.json", {"result": "verified"})
            (root / "notes.md").write_text("notes")
            api = Registry()
            api.tag = "b" * 40
            with self.assertRaises(ValueError):
                publish(api, root)
            self.assertEqual(api.created, 0)
            api.tag = None
            with self.assertRaises(OSError):
                publish(api, root)
            self.assertTrue(api.draft["draft"])
            publish(api, root)
            publish(api, root)
            self.assertFalse(api.draft["draft"])
            self.assertEqual(len(api.draft["assets"]), 2)
            self.assertEqual(api.created, 1)
            (root / "notes.md").write_text("other")
            with self.assertRaises(ValueError):
                publish(api, root)

    def test_changed_draft_and_published_assets_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            save(root / "manifest.json", dict(sample(), version="v0.1.0", run="run"))
            save(root / "verification.json", {"result": "verified"})
            (root / "notes.md").write_text("notes")
            api = Registry()
            with self.assertRaises(OSError):
                publish(api, root)
            for name in ("extra.json", "manifest.json"):
                with self.subTest(name=name):
                    api.draft["assets"].append(dict(api.draft["assets"][0], name=name))
                    with self.assertRaises(ValueError):
                        publish(api, root)
                    api.draft["assets"].pop()
                    self.assertTrue(api.draft["draft"])

            def tamper(release):
                release["draft"] = False
                release["assets"][0]["digest"] = "sha256:" + "0" * 64

            with patch.object(api, "finish", side_effect=tamper), self.assertRaises(ValueError):
                publish(api, root)

    def test_old_image_or_unavailable_endpoint(self):
        with patch("deploy.read", return_value={"apiPort": 8080, "login": "https://example.org/login"}), \
                patch("deploy.actual", return_value={}), patch("deploy.wait_http") as wait:
            with self.assertRaises(ValueError):
                confirm(Path("."), sample(), {"api": "x"})
            for failure in ([None, TimeoutError("503")], [None, None, TimeoutError("login")]):
                wait.side_effect = failure
                with self.assertRaises(TimeoutError):
                    confirm(Path("."), sample(), {})

    def test_partial_deploy_blocks_stale_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            version = "v0.1.0"
            verified = root / "state/verified" / version
            verified.mkdir(parents=True)
            data = dict(sample(), version=version)
            save(verified / "manifest.json", data)
            save(root / "state/current.json", data)
            save(verified / "verification.json", {"result": "verified", "actual": {
                "api": {"id": "a"}, "web": {"id": "w"}}})
            with patch("deploy.confirm", side_effect=ValueError("drift")), patch("publish.publish") as post:
                with self.assertRaisesRegex(ValueError, "drift"):
                    complete(root, version)
                post.assert_not_called()
            save(root / "state/uncertain.json", {})
            with self.assertRaisesRegex(ValueError, "сверка схемы"):
                complete(root, version)

    def test_changed_schema_blocks_retry_even_if_old_containers_still_healthy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            version = "v0.1.0"
            verified = root / "state/verified" / version
            verified.mkdir(parents=True)
            data = dict(sample(), version=version, schema={"users/1": {"risk": "initial"}})
            save(verified / "manifest.json", data)
            save(root / "state/current.json", data)
            save(verified / "verification.json", {"result": "verified", "actual": {
                "api": {"id": "a"}, "web": {"id": "w"}}})
            newer = dict(data["schema"], **{"users/2": {"risk": "breaking"}})
            save(root / "state/schema.json", newer)
            with patch("deploy.confirm"), patch("schema.migrator", return_value=list(newer)), \
                    patch("publish.GitHub"), patch("publish.publish", return_value=data) as post:
                with self.assertRaisesRegex(ValueError, "схем"):
                    complete(root, version)
                post.assert_not_called()
                save(root / "state/schema.json", data["schema"])
                with patch("schema.migrator", return_value=list(data["schema"])):
                    complete(root, version)
                post.assert_called_once()

    def test_real_503_never_confirms_health(self):
        class Unavailable(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"Healthy")

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Unavailable) as server:
            thread = Thread(target=server.serve_forever, args=(0.01,))
            thread.start()
            try:
                with self.assertRaises(TimeoutError):
                    wait_http(f"http://127.0.0.1:{server.server_port}/health/ready", True, 0.05)
            finally:
                server.shutdown()
                thread.join()
