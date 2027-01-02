import hashlib
import io
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from build_record import make_record
from test_build_record import evidence, fixture
import promote


class PromotionTests(unittest.TestCase):
    def test_select_requires_reports_of_the_recorded_mode_and_attempt(self):
        for attempt, pr in ((1, evidence()), (1, None), (2, None)):
            run, images, receipts = fixture(attempt=attempt)
            record = make_record(run, images, receipts[-2:] if pr else receipts, pr=pr)
            stream = io.BytesIO()
            with ZipFile(stream, "w") as archive:
                archive.writestr("build.json", json.dumps(record))
            raw = stream.getvalue()
            names = ["build-" + run["head_sha"], "stand-" + run["head_sha"]]
            if not pr:
                names.extend(["java-http-results", "web-results", "dotnet-results"])
            items = [dict(name=f"{name}-{attempt}", id=i, expired=False, expires_at=f"2027-01-0{i}",
                          workflow_run=dict(id=11, head_sha=run["head_sha"]), size_in_bytes=len(raw),
                          digest="sha256:" + hashlib.sha256(raw).hexdigest()) for i, name in enumerate(names, 1)]
            api = Mock()
            api.request.side_effect = {f"actions/runs/11/attempts/{attempt}": run,
                                       "actions/runs/11/artifacts?per_page=100":
                                           dict(total_count=len(items), artifacts=items)}.__getitem__

            def choose():
                return promote.select(api, 11, attempt, fetch={1: raw}.__getitem__)

            self.assertEqual(choose(), (record, items[0], "2027-01-01"))
            for item in items[1:]:
                for bad in (dict(expired=True), dict(size_in_bytes=0), dict(name=item["name"] + "2"),
                            dict(workflow_run=dict(id=20, head_sha=run["head_sha"]))):
                    with patch.dict(item, bad), self.assertRaises(ValueError):
                        choose()

    def test_configuration_only_binds_the_main_sha_without_a_build(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder, patch("promote.GitHub", side_effect=AssertionError):
            output = Path(folder) / "output"
            env = dict(GITHUB_REPOSITORY=promote.REPO, GITHUB_EVENT_NAME="workflow_dispatch",
                       GITHUB_REF="refs/heads/main", GITHUB_REF_PROTECTED="true", GITHUB_SHA="a"*40,
                       CONFIG_ONLY="true", TARGET="staging", NOTE="", BUILD_RUN="", BUILD_ATTEMPT="",
                       GITHUB_OUTPUT=output, GITHUB_STEP_SUMMARY=Path(folder) / "summary")
            promote.main("plan", env)
            self.assertEqual(output.read_text().strip(), "checksum=" + hashlib.sha256(b"infra:" + b"a"*40).hexdigest())
            for override in (dict(TARGET="candidate"), dict(BUILD_RUN="1"), dict(NOTE="application")):
                with self.assertRaises(ValueError):
                    promote.main("plan", dict(env, **override))

    def test_manual_publish_needs_an_explicit_success_for_the_original_plan(self):
        run = "https://github.com/sirkor1/ImageBoard/actions/runs/50"
        key = "a"*64
        job = dict(id=1, run_attempt=1, run_id=50, name="configuration-confirmed-" + key, conclusion="success")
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

    def test_never_take_an_existing_number_without_a_receipt_or_on_stale_base(self):
        data = dict(version="v0.1.2", sha="a"*40, previousRelease="v0.1.1")
        api = Mock()
        api.ref.side_effect = lambda name: data["sha"] if name.startswith("heads/release-candidates/") else None
        for base in ("v0.1.1", "v0.1.2"):
            with patch.object(promote, "latest", return_value=base), self.assertRaises(ValueError):
                promote.reserve(api, data, "1"*64)
        api.request.assert_not_called()

    def test_breaking_or_deleted_migration_cannot_be_promoted(self):
        base = {"a": {"risk": "initial"}}
        promote.compatibility(base, {**base, "b": {"risk": "expand", "online": promote.ONLINE}})
        for new in ({}, {"a": {"risk": "expand"}}, {**base, "b": {"risk": "breaking"}}):
            with self.assertRaises(ValueError):
                promote.compatibility(base, new)
