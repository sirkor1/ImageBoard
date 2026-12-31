import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import run  # Подключает модули контроллера и выпуска.
from lab.build_source import Source
from lab.registry import candidate_records
from operations import Blocked

from lab.matrix import compare, clean


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.before = {"APP-01": {"services": {"api": ["1", "t", 0], "web": ["2", "t", 1]},
                                  "volumes": ["v"]}}

    def test_actual_restarts_and_replacements(self):
        after = {"APP-01": {"services": {"api": ["1", "u", 0], "web": ["3", "u", 0]},
                            "volumes": ["v"]}}
        self.assertEqual(compare(self.before, after), ["APP-01/api", "APP-01/web"])
        self.assertEqual(compare(self.before, self.before), [])
        after["APP-01"]["services"]["api"][0] = "4"
        self.assertEqual(compare(self.before, after, "APP-01"), [])

    def test_incomplete_measurement_is_not_a_pass(self):
        for bad in ({}, {"APP-01": {"services": {}, "volumes": ["v"]}},
                    {"APP-01": {**self.before["APP-01"], "volumes": []}}):
            with self.assertRaises(AssertionError):
                compare(self.before, bad)

    def test_offline_candidate_rechecked_across_clients(self):
        sha = "1" * 40
        images = {name: "ghcr.io/sirkor1/imageboard/" + name + "@sha256:" + str(i)*64
                  for i, name in enumerate(("api", "web", "migrator"), 1)}
        original = Source(images, sha)
        with tempfile.TemporaryDirectory() as folder:
            stem = Path(folder) / sha
            stem.with_suffix(".run.json").write_text(json.dumps(original.run))
            stem.with_suffix(".artifacts.json").write_text(json.dumps(
                dict(total_count=len(original.artifacts), artifacts=original.artifacts)))
            archive = stem.with_suffix(".zip")
            archive.write_bytes(original.files["actions/artifacts/71/zip"])
            source = Source.candidate(archive)
            self.assertEqual(source.selection, "19/2")
            self.assertEqual(source.api().bundle(source.selection)[0]["images"], images)
            self.assertFalse(source.writes)
            source.refs["tags/v0.0.1"] = sha
            store = stem.with_suffix(".json")
            source.save(store)
            restored = Source.load(store)
            self.assertEqual(restored.api().ref("tags/v0.0.1"), sha)
            self.assertEqual(restored.files, source.files)
            with self.assertRaises((Blocked, KeyError)):
                restored.api().bundle("19/3")
            archive.write_bytes(archive.read_bytes() + b"bad")
            with self.assertRaises(Blocked):
                Source.candidate(archive).api().bundle("19/2")

    def test_oci_manifest_cannot_come_from_another_image(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            digest = "a" * 64
            images = {name: "ghcr.io/sirkor1/imageboard/" + name + "@sha256:" + digest
                      for name in ("api", "web", "migrator")}
            (root / digest).write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "OCI manifest"):
                list(candidate_records(root, images))
            images["api"] = images["web"]
            with self.assertRaisesRegex(ValueError, "OCI digest"):
                list(candidate_records(root, images))

    def test_multiple_publications_keep_the_original_bytes_for_replace(self):
        images = {name: "ghcr.io/sirkor1/imageboard/" + name + "@sha256:" + "1"*64
                  for name in ("api", "web", "migrator")}
        previous = Source(images, "1"*40, previous="v0.0.1")
        for index in (2, 3):
            sha = str(index)*40
            build = Source(images, sha, run=1800+index)
            build.refs, build.releases = previous.refs.copy(), previous.releases.copy()
            data, _ = build.api().bundle(build.selection)
            version = "v0.0." + str(index)
            self.assertEqual(data["version"], version)
            proof = dict(result="verified", operation="release", environment="staging",
                         actualVersion=version, target=version, run=data["run"],
                         actual={k: dict(ref=images[k], status="running") for k in ("api", "web")})
            files = {"manifest.json": json.dumps(data).encode(), "verification.json": json.dumps(proof).encode()}
            draft = dict(tag_name=version, draft=False, prerelease=False, assets=[
                dict(name=name, digest="sha256:" + hashlib.sha256(raw).hexdigest()) for name, raw in files.items()])
            previous.publish(sha, draft, files)
        self.assertEqual(previous.api().bundle("v0.0.2")[0]["sha"], "2"*40)
        self.assertEqual(previous.api().bundle("v0.0.3")[0]["sha"], "3"*40)
        previous.files["releases/assets/" + str(previous.releases[-1]["assets"][0]["id"])] += b" "
        with self.assertRaisesRegex(Blocked, "asset_digest"):
            previous.api().bundle("v0.0.3")

    def test_evidence_has_no_private_fields(self):
        sample = dict(result="planned", endpoint="secret", changes=[
            dict(node="APP-01", service="ib-telemetry", action="recreate", diff="secret")])
        self.assertEqual(clean(sample), dict(result="planned", changes=["APP-01/ib-telemetry/recreate"]))
