import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy import confirm
from publish import publish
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
        self.draft = {"id": 1, "draft": True, "assets": [], "body": notes}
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

    def test_old_image_or_unavailable_endpoint(self):
        with patch("deploy.read", return_value={"apiPort": 8080, "login": "https://example.org/login"}), \
                patch("deploy.actual", return_value={}), patch("deploy.wait_http") as wait:
            with self.assertRaises(ValueError):
                confirm(Path("."), sample(), {"api": "x"})
            for failure in ([None, TimeoutError("503")], [None, None, TimeoutError("login")]):
                wait.side_effect = failure
                with self.assertRaises(TimeoutError):
                    confirm(Path("."), sample(), {})
