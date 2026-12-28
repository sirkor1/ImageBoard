import unittest

from images import validate, COMPONENTS


def sample():
    return dict(sha="a" * 40, images={
        c: f"ghcr.io/example/imageboard/{c}@sha256:" + "b" * 64 for c in COMPONENTS
    })


class Images(unittest.TestCase):
    def test_complete(self):
        validate(sample(), "ghcr.io/example/imageboard")

    def test_mutable_missing_or_wrong_repository(self):
        for ref in (None, "api:latest", sample()["images"]["web"], "ghcr.io/other/api@sha256:" + "f"*64):
            data = sample()
            data["images"]["api"] = ref
            with self.assertRaises(ValueError):
                validate(data, "ghcr.io/example/imageboard")
