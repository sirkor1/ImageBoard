from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rollback import rollback
from schema import save
from test_images import sample


class Rollback(unittest.TestCase):
    def test_missing_manifest_or_incompatible_schema(self):
        with tempfile.TemporaryDirectory() as folder, patch("deploy.replace") as replace, \
                patch("deploy.migrate") as migrate:
            root = Path(folder)
            published = root / "state/published"
            published.mkdir(parents=True)
            version = "v0.1.0"
            with self.assertRaises(FileNotFoundError):
                rollback(root, version, "ghcr.io/example/imageboard", "run")
            data = dict(sample(), version=version, schema={"users/1": {"risk": "expand"}})
            save(published / (version + ".json"), data)
            save(root / "state/current.json", data)
            attempt = dict(data, sha="c" * 40, images=dict(data["images"]))
            attempt["images"]["migrator"] = attempt["images"]["migrator"].replace("b"*64, "c"*64)
            save(root / "state/attempt.json", attempt)
            with patch("deploy.verify") as verify, patch("deploy.preflight"), patch("deploy.actual", return_value={}), \
                    patch("deploy.current", return_value={**data["schema"], "users/2": {"risk": "breaking"}}):
                with self.assertRaisesRegex(ValueError, "несовместима"):
                    rollback(root, version, "ghcr.io/example/imageboard", "run")
            verify.assert_called_once_with(attempt["images"]["migrator"], attempt["sha"])
            replace.assert_not_called()
            migrate.assert_not_called()
