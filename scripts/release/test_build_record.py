"""Проверки записи main без публикации или резервирования версии."""
import copy
import unittest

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


class CheckedBuildTests(unittest.TestCase):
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
