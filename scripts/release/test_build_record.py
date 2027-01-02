"""Проверки записи main без публикации или резервирования версии."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build_record
from build_record import GROUPS, REPO, REPO_ID, WORKFLOW, make_record, validate_build
from images import COMPONENTS
from schema import catalog, digest


def fixture(number=11, letter="a", attempt=1):
    sha = letter * 40
    run = dict(repository=dict(full_name=REPO, id=REPO_ID), head_branch="main", event="push",
               path=WORKFLOW, status="completed", conclusion="success", id=number, run_attempt=attempt,
               head_sha=sha)
    images = dict(sha=sha, images={name: f"ghcr.io/{REPO.lower()}/{name}@sha256:{i:064x}"
                                  for i, name in enumerate(COMPONENTS, 1)})
    receipts = [f"{name}:{sha}:{number}:{attempt}" for name in GROUPS]
    return run, images, receipts


def evidence():
    return dict(number=76, head="b"*40, base="c"*40, merge="d"*40, tree="e"*40, push="a"*40,
                repository_id=REPO_ID, event="pull_request", workflow=".github/workflows/imageboard-ci.yml",
                workflow_id=468317346, run=102, attempt=2, verify=208)


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.push, self.head, self.base, self.merge, self.tree = [c*40 for c in "abcde"]
        repo = dict(id=REPO_ID, full_name=REPO)
        done = dict(status="completed", conclusion="success")
        self.pr = dict(number=76, state="closed", merged_at="2027-01-02T10:00:00Z", merge_commit_sha=self.push,
                       head=dict(sha=self.head, repo=repo), base=dict(ref="main", sha=self.base, repo=repo))
        self.ci = dict(**done, id=102, event="pull_request", head_sha=self.head, run_attempt=2,
                       workflow_id=468317346, path=".github/workflows/imageboard-ci.yml", pull_requests=[],
                       repository=repo, head_repository=repo, updated_at="2027-01-02T09:59:00Z")
        self.jobs = [dict(**done, id=i, name=name, run_attempt=2, run_id=102, head_sha=self.head)
                     for i, name in enumerate(("Backend", "sql", "docs", "Web", "java / Java HTTP checks",
                                               "infrastructure", "images", "verify"), 201)]
        self.step = dict(**done, name=f"PR 76 {self.base} {self.merge} {self.tree}")
        self.jobs[-1]["steps"] = [self.step]
        self.routes = {
            f"commits/{self.push}/pulls": [self.pr],
            f"actions/workflows/468317346/runs?event=pull_request&head_sha={self.head}&per_page=100":
                dict(total_count=1, workflow_runs=[self.ci]),
            "actions/runs/102/attempts/2/jobs?per_page=100": dict(total_count=8, jobs=self.jobs),
        }

    def proof(self):
        from pr_evidence import confirm
        return confirm(self.routes.__getitem__, self.push, self.base, self.tree)

    def test_closed_pr_without_backlink_has_one_matching_attempt(self):
        self.assertEqual(self.proof(), evidence())

    def test_push_requires_protected_checkout_and_current_build_before_recording(self):
        run, images, receipts = fixture()
        refs = {"HEAD": self.push, "HEAD^1": self.base, "HEAD^{tree}": self.tree}
        with TemporaryDirectory() as folder, patch("build_record.revision", side_effect=refs.__getitem__), \
                patch("publish.GitHub") as github:
            github.return_value.request.side_effect = self.routes.__getitem__
            root = Path(folder)
            env = dict(GITHUB_REPOSITORY=REPO, GITHUB_REPOSITORY_ID=str(REPO_ID),
                       GITHUB_SHA=self.push, GITHUB_RUN_ID="11", GITHUB_RUN_ATTEMPT="1",
                       GITHUB_REF="refs/heads/main", GITHUB_REF_PROTECTED="true", GITHUB_EVENT_NAME="push",
                       GITHUB_WORKFLOW_REF=f"{REPO}/{WORKFLOW}@refs/heads/main", BEFORE=self.base,
                       GITHUB_OUTPUT=root / "output", GITHUB_STEP_SUMMARY=root / "summary")
            for bad in (dict(BEFORE=self.head), dict(GITHUB_REF_PROTECTED="false"),
                        dict(GITHUB_EVENT_NAME="workflow_dispatch"), dict(GITHUB_SHA=self.head)):
                with self.assertRaises(ValueError):
                    build_record.main(dict(env, **bad), "origin")
            github.assert_not_called()
            build_record.main(env, "origin")
            env.update(PR_PROOF=(root / "output").read_text().strip().removeprefix("proof="), CHECKS=" ",
                       BUILD_RECEIPT=f"build:{self.push}:11:1", RECEIPTS=" ".join(receipts[-2:]))
            build_record.main(env, "authorize")
            (root / "images.json").write_text(json.dumps(images))
            with patch("build_record.Path", side_effect=lambda name: root / name):
                for bad in (dict(BUILD_RECEIPT=f"build:{self.push}:11:2"), dict(RECEIPTS=receipts[-1])):
                    with self.assertRaises(ValueError):
                        build_record.main(dict(env, **bad), "record")
                    self.assertFalse((root / "build.json").exists())
                build_record.main(env, "record")
            record = json.loads((root / "build.json").read_text())
            validate_build(record, run)
            self.assertEqual(record["pr"], evidence())

    def test_reject_foreign_unmerged_late_or_incomplete_ci(self):
        for obj, key, wrong in (
            (self.pr, "merged_at", None), (self.pr, "merge_commit_sha", self.head),
            (self.pr["base"], "ref", "other"), (self.pr["base"], "sha", self.head),
            (self.pr["head"], "repo", dict(id=1, full_name=REPO)),
            (self.ci, "updated_at", "2027-01-03T00:00:00Z"), (self.ci, "head_sha", self.push),
            (self.ci, "path", ".github/workflows/run-tests.yml"), (self.ci, "workflow_id", 9),
            (self.ci, "event", "workflow_dispatch"), (self.ci, "conclusion", "failure"),
            (self.ci, "head_repository", dict(id=2, full_name=REPO)), (self.ci, "repository", dict(id=1)),
            (self.jobs[0], "run_attempt", 1), (self.jobs[0], "run_id", 999),
            (self.jobs[0], "head_sha", self.push), (self.jobs[0], "conclusion", "skipped"),
            (self.jobs[-1], "name", "verify-other"), (self.jobs[-1], "conclusion", "failure"),
            (self.jobs[-1], "steps", []), (self.step, "conclusion", "skipped"),
            (self.step, "name", f"PR 75 {self.base} {self.merge} {self.tree}"),
            (self.step, "name", f"PR 76 {self.head} {self.merge} {self.tree}"),
            (self.step, "name", f"PR 76 {self.base} {self.merge} {self.head}"),
        ):
            with self.subTest(key=key, wrong=wrong), patch.dict(obj, {key: wrong}), self.assertRaises(ValueError):
                self.proof()
        for key in self.routes:
            bad = [] if key.startswith("commits") else dict(self.routes[key], total_count=99)
            with self.subTest(path=key), patch.dict(self.routes, {key: bad}), self.assertRaises(ValueError):
                self.proof()


class CheckedBuildTests(unittest.TestCase):
    def test_pr_record_only_accepts_current_stand_and_migrations(self):
        run, images, full = fixture()
        main = [f"{name}:{'a'*40}:11:1" for name in ("stand", "migrations")]
        record = make_record(run, images, main, pr=evidence())
        self.assertEqual(record["format"], 2)
        self.assertEqual(record["pr"], evidence())
        self.assertEqual(set(record["reports"]), {"stand", "migrations"})
        validate_build(record, run)
        for wrong in (full, main[:-1], main + main, [s[:-1] + "2" for s in main]):
            with self.assertRaises(ValueError):
                make_record(run, images, wrong, pr=evidence())
        for bad in (dict(format=1), dict(pr=None), dict(pr=dict(evidence(), workflow_id=1)),
                    dict(pr=dict(evidence(), attempt=0)), dict(pr=dict(evidence(), push="b"*40)),
                    dict(pr=dict(evidence(), tree="")), dict(reports={})):
            changed = dict(record, **bad)
            changed.pop("checksum")
            with self.assertRaises(ValueError):
                validate_build(dict(changed, checksum=digest(changed)), run)

    def test_first_attempt_requires_pr_and_retry_requires_all_fresh_checks(self):
        run, _, receipts = fixture()
        proof = json.dumps(evidence())
        args = (run, proof, [], "c"*40, "e"*40)
        self.assertEqual(build_record.authorize(*args), evidence())
        again, _, fresh = fixture(attempt=2)
        self.assertIsNone(build_record.authorize(again, "", fresh[:-2], "c"*40, "e"*40))
        for values in ((run, "", receipts[:-2], "c"*40, "e"*40), (run, proof, [], "d"*40, "e"*40),
                       (run, proof, [], "c"*40, "d"*40), (again, proof, fresh[:-2], "c"*40, "e"*40),
                       (again, "", receipts[:-2], "c"*40, "e"*40), (again, "", [], "c"*40, "e"*40)):
            with self.assertRaises(ValueError):
                build_record.authorize(*values)

    def test_two_pushes_and_new_attempt_are_independent(self):
        for run, images, receipts in (fixture(), fixture(12, "b"), fixture(attempt=2)):
            record = make_record(run, images, receipts)
            self.assertEqual(record["schema"], catalog())
            self.assertNotIn("version", record)
            self.assertEqual(record["infrastructure"]["files"]["infrastructure/monitoring/agent.yml"]["nodes"],
                             ["APP-01"])
            validate_build(record, run)
            for key, value in dict(event="pull_request", head_sha="d" * 40, head_branch="preview",
                                   id=13, run_attempt=3, conclusion="failure", status="in_progress",
                                   path="run-tests.yml", repository=dict(full_name=REPO, id=1)).items():
                with self.subTest(key=key), self.assertRaises(ValueError):
                    validate_build(record, {**run, key: value})

    def test_missing_empty_or_stale_receipt_is_not_success(self):
        run, images, receipts = fixture()
        for bad in ([], receipts[:-1], receipts + receipts[:1], [""] + receipts[1:], fixture(attempt=2)[2]):
            with self.assertRaises(ValueError):
                make_record(run, images, bad)
        with self.assertRaises(ValueError):
            make_record(run, fixture(12, "b")[1], receipts)

    def test_previous_build_without_plan_receipt_is_not_a_release_candidate(self):
        run, images, receipts = fixture()
        record = make_record(run, images, receipts)
        record.pop("migratorPlan", None)
        record["checksum"] = digest({k: v for k, v in record.items() if k != "checksum"})
        with self.assertRaises(ValueError):
            validate_build(record, run)

    def test_partial_or_tampered_build_rejected(self):
        run, images, receipts = fixture()
        original = make_record(run, images, receipts)
        for key in original:
            record = copy.deepcopy(original)
            del record[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_build(record, run)
        for path in (("reports", "web"), ("images", "api"), ("infrastructure", "files"),
                     ("schema", next(iter(original["schema"])))):
            record = copy.deepcopy(original)
            del record[path[0]][path[1]]
            if path[0] != "schema":
                record["checksum"] = digest({k: v for k, v in record.items() if k != "checksum"})
            with self.subTest(key=path), self.assertRaises(ValueError):
                validate_build(record, run)
        original["infrastructure"]["files"]["infrastructure/monitoring/agent.yml"]["sha256"] = "0"*64
        with self.assertRaises(ValueError):
            validate_build(original, run)
