import hashlib
import io
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from build_record import make_record
from test_build_record import fixture
import promote


class PromotionTests(unittest.TestCase):
    def test_manual_publish_needs_an_explicit_success_for_the_original_plan(self):
        run = "https://github.com/sirkor1/ImageBoard/actions/runs/50"
        key = "a"*64
        job = dict(run_id=50, name="configuration-confirmed-" + key, conclusion="success")
        api = Mock()
        api.request.return_value = dict(total_count=1, jobs=[job])
        promote.confirmed(api, run, key)
        for jobs in ([], [job, job], [dict(job, run_id=51)], [dict(job, name="wrong")],
                     [dict(job, conclusion="failure")], [dict(job, conclusion="skipped")]):
            api.request.return_value = dict(total_count=len(jobs), jobs=jobs)
            with self.assertRaises(ValueError):
                promote.confirmed(api, run, key)

    def test_only_matching_verified_compose_can_restore_across_handler_updates(self):
        import bundle
        previous = {p: "same" for p in bundle.FILES}
        updated = dict(previous)
        updated["scripts/release/remote.py"] = "new"
        self.assertEqual(bundle.contract(previous), bundle.contract(updated))
        updated["infrastructure/release/app.yml"] = "different"
        self.assertNotEqual(bundle.contract(previous), bundle.contract(updated))

    def test_previous_successful_push_and_base_change(self):
        a, b, base = "a"*40, "b"*40, "c"*40
        promote.history([b, a, base], a, base)
        for old in (a, b, "d"*40):
            with self.assertRaises(ValueError):
                promote.history([b, a, base], a, old)
        with self.assertRaises(ValueError):
            promote.history([b, base], a, base)

    def test_artifact_must_match_attempt_digest_and_expiration(self):
        run, images, receipts = fixture()
        record = make_record(run, images, receipts)
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr("build.json", json.dumps(record))
        raw = buf.getvalue()
        meta = dict(id=14, name="build-" + run["head_sha"] + "-1", expired=False,
                    digest="sha256:" + hashlib.sha256(raw).hexdigest(),
                    workflow_run=dict(id=11, head_sha=run["head_sha"]))
        self.assertEqual(promote.unpack(meta, raw, run), record)
        files = record["infrastructure"]["files"]
        path = "infrastructure/monitoring/agent.yml"
        for changed in (files | {path: dict(files[path], sha256="0"*64)},
                        {k: v for k, v in files.items() if k != path},
                        files | {"infrastructure/unclassified.yml": files[path]}):
            with patch("build_record.manifest.build", return_value=changed), self.assertRaisesRegex(
                    ValueError, "несовместим"):
                promote.unpack(meta, raw, run)
        for change in (dict(expired=True), dict(digest="sha256:" + "a"*64), dict(name=meta["name"]+"2"),
                       dict(workflow_run=dict(id=43, head_sha=run["head_sha"]))):
            with self.assertRaises(ValueError):
                promote.unpack(dict(meta, **change), raw, run)
        with self.assertRaises(ValueError):
            promote.unpack(meta, raw + b"bad", run)

    def test_reserve_once_no_overwrite_no_stale_base(self):
        data = dict(version="v0.1.2", sha="a"*40, previousRelease="v0.1.1")
        api = Mock()
        api.ref.return_value = None
        with patch.object(promote, "latest", return_value="v0.1.1"):
            promote.reserve(api, data)
            api.request.assert_called_once()
            api.ref.return_value = data["sha"]
            with self.assertRaises(ValueError):
                promote.reserve(api, data)
        with patch.object(promote, "latest", return_value="v0.1.2"), self.assertRaises(ValueError):
            promote.reserve(api, data)
        api.request.assert_called_once()

    def test_breaking_or_deleted_migration_cannot_be_promoted(self):
        base = {"a": {"risk": "initial"}}
        promote.compatibility(base, {**base, "b": {"risk": "expand", "online": promote.ONLINE}})
        for new in ({}, {"a": {"risk": "expand"}}, {**base, "b": {"risk": "breaking"}}):
            with self.assertRaises(ValueError):
                promote.compatibility(base, new)
