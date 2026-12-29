"""Безопасность повторного запуска, восстановления и остановки выпуска."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import run
from control import fingerprint
from manifest import APP, MON
from operations import Blocked
from recovery import validate, archives, capture, check_probe, export
from replace import active, admission, guard, set_gate, validate_target, GATE


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.version = {"version": "v1.2.3", "schema": {"bootstrap/1": {}}}
        self.snapshot = dict(history={"current.json": json.dumps(self.version),
                                      "schema.json": json.dumps(self.version["schema"]),
                                      "events.jsonl": json.dumps({"result": "verified", "actualVersion": "v1.2.3"})},
                             keys={"key-11111111-1111-1111-1111-111111111111.xml": "<key/>"})
        self.snapshot["sum"] = fingerprint([self.snapshot["keys"], self.snapshot["history"]])

    def test_missing_or_changed_protection_and_history_block_restore(self):
        validate(self.snapshot, self.version)
        for path in ("keys", "history"):
            with self.assertRaises(Blocked):
                validate(self.snapshot | {path: {}}, self.version)
        with self.assertRaises(Blocked):
            validate(self.snapshot, self.version | {"version": "v1.2.4"})
        for path in ("../keys", "/tmp", "uncertain.json", "events.jsonl/other"):
            doc = self.snapshot.copy()
            doc["history"] = doc["history"] | {path: "unsafe"}
            doc["sum"] = fingerprint([doc["keys"], doc["history"]])
            with self.assertRaises(Blocked):
                validate(doc, self.version)

    def test_archives_retain_names_and_hashes_or_report_loss(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            raw = b"age-encryption.org/v1\nsynthetic"
            name = "1700000000000000000-" + hashlib.sha256(raw).hexdigest() + ".dump.age"
            self.assertEqual([], archives(folder))
            (folder / name).write_bytes(raw)
            self.assertEqual([name], archives(folder))
            (folder / name).write_bytes(b"corrupt")
            with self.assertRaisesRegex(Blocked, "archive"):
                archives(folder)

    def test_capture_uses_the_actual_current_release_after_an_upgrade(self):
        with TemporaryDirectory() as tmp, patch("recovery.export", return_value=self.snapshot), \
                patch("recovery.save") as save:
            capture(Path(tmp), 1, Mock(revision="current"), {"domain": "lab.invalid"})
            self.assertEqual(self.snapshot["sum"], save.call_args.args[2]["sum"])

    def test_postgres_public_ca_cache_is_recreated_with_its_own_permissions(self):
        state = self.snapshot["history"]
        pem = "pg-ca-" + "a" * 64 + ".pem"
        raw = dict(history=state | {pem: "public"}, keys=self.snapshot["keys"])
        with patch("recovery.inspect", return_value=json.dumps(raw)):
            self.assertEqual(export(Mock(), {"keys": "keys"})["history"], state)

    def test_continuity_requires_the_same_user_and_cursor(self):
        proof = dict(domain="lab.invalid", user="before", cookie="private", cursor="opaque")
        with patch("recovery.request", return_value=({"userId": "other"}, "")) as request:
            with self.assertRaisesRegex(Blocked, "session_changed"):
                check_probe("lab.invalid", proof)
            request.assert_called_once_with("lab.invalid", "identity/session", "private")
        with patch("recovery.request", side_effect=[({"userId": "before"}, ""), ({}, "")]) as request:
            with self.assertRaisesRegex(Blocked, "cursor_rejected"):
                check_probe("lab.invalid", proof)
            self.assertIn("cursor=opaque", request.call_args.args[1])

    def test_gate_update_with_empty_response_requires_readback(self):
        api = Mock()
        api.request.side_effect = ([{"value": "ours"}] + [{"total_count": 0}] * 5
                                   + [json.JSONDecodeError("204", "", 0), {"value": "foreign"}])
        with self.assertRaisesRegex(Blocked, "foreign_gate"):
            set_gate(api, "ours", "open")
        self.assertEqual(api.request.call_args.args, (GATE,))

    def test_mismatched_host_or_isolation_rejected(self):
        old, new = "old", "new"
        proof = dict(isolated=old, console=new, version="v1.2.3")
        admission(proof, old, new, APP)
        for patch in ({"isolated": "other"}, {"console": old}, {"version": "main"}):
            with self.assertRaises(Blocked):
                admission(proof | patch, old, new, APP)
        with self.assertRaises(Blocked):
            admission(proof, old, old, MON)

    def test_loss_of_archive_requires_explicit_declaration(self):
        proof = dict(isolated="old", console="new", version="v1.2.3", archive_loss=False)
        with self.assertRaisesRegex(Blocked, "archive_loss_not_confirmed"):
            validate_target(MON, proof, None, [])
        with self.assertRaisesRegex(Blocked, "archive_declaration"):
            admission(proof | {"archive_loss": "yes"}, "old", "new", MON)
        confirmed = proof | {"archive_loss": True}
        admission(confirmed, "old", "new", MON)
        self.assertIsNone(validate_target(MON, confirmed, None, []))

    def test_initial_capture_and_repeat_only_write_one_external_snapshot(self):
        with TemporaryDirectory() as tmp, patch("recovery.export", return_value=self.snapshot), \
                patch("recovery.save") as save:
            path = Path(tmp)
            for attempt in range(2):
                capture(path, 1, Mock(revision="origin"), {"domain": "lab.invalid"}, self.version)
                if attempt == 0:
                    (path / "recovery.json").write_text(json.dumps(save.call_args.args[2]))
            save.assert_called_once()
            with self.assertRaisesRegex(Blocked, "missing_continuity"):
                validate_target(APP, {"version": "v1.2.3"}, path, [])

    def test_finished_switch_uses_new_host_and_keeps_repeat_bound_to_old(self):
        old, new = ({"host_key": key} for key in ("old", "new"))
        profile = dict(nodes={APP: old}, replacement=dict(node=APP, **new))
        journal = {"active": {APP: dict(old=old, host=new)}}
        self.assertEqual(new, active(profile, journal, None)["nodes"][APP])
        self.assertEqual(old, active(profile, journal, APP)["nodes"][APP])
        self.assertEqual(old, profile["nodes"][APP])
        with self.assertRaises(Blocked):
            active(dict(nodes={APP: {"host_key": "unrelated"}}), journal, None)

    def test_busy_or_foreign_gate_cannot_be_reopened(self):
        api = Mock()
        api.request.return_value = {"value": "somebody-else"}
        with self.assertRaises(Blocked):
            guard(api, "ours")
        self.assertEqual(GATE, api.request.call_args.args[0])
        api.request.side_effect = [{"value": "ours"}, {"total_count": 1}]
        with self.assertRaisesRegex(Blocked, "active_run"):
            guard(api, "ours")
