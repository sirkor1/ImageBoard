"""Безопасность повторного запуска, восстановления и остановки выпуска."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import run
from control import fingerprint
from manifest import APP, DB, MON
from operations import Blocked
from recovery import validate, archives, capture, check_probe, export
from replace import active, admission, guard, set_gate, validate_target, GATE


class DatabaseRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.point = dict(console="new", isolated="old", version="v1.2.3",
                          archive="1700000000000000000-" + "a" * 64 + ".dump.age",
                          incident_at=1700000200, last_write_at=1700000100, last_attempt_at=None,
                          checkpoint="01900000-eeee-4444-aaaa-555555555555", accept_loss_seconds=300)

    def test_owner_selects_one_archive_and_bounds_loss(self):
        admission(self.point, "old", "new", DB)
        for change in (dict(archive="../a"), dict(isolated=""), dict(accept_loss_seconds=True),
                       dict(incident_at=1699999999), dict(last_write_at=1700000201),
                       dict(last_attempt_at=1700000201), dict(accept_loss_seconds=86401),
                       dict(checkpoint="invalid"), dict(accept_loss_seconds=50)):
            with self.subTest(change=change), self.assertRaises(Blocked):
                admission(self.point | change, "old", "new", DB)

    def test_actual_rpo_and_rto_gate(self):
        from restore_db import metrics
        self.assertEqual(metrics(self.point, 1699999900, 1700000230),
                         dict(rpo_seconds=200, rto_seconds=30))
        for point, now in ((1699999000, 1700000230), (1700000101, 1700000230),
                           (1700000000, 1700086601), (1700000000, 1700000199)):
            with self.assertRaises(Blocked):
                metrics(self.point, point, now)

    def test_latest_is_pinned_before_confirmation_and_never_switches_on_resume(self):
        from restore_db import select_archive
        latest = self.point | dict(archive="latest")
        admission(latest, "old", "new", DB)
        name = self.point["archive"]
        self.assertEqual(select_archive(latest, {}, name), name)
        self.assertEqual(select_archive(latest, {"archive": name}, "changed"), name)
        with self.assertRaisesRegex(Blocked, "archive_missing"):
            select_archive(latest, {}, "")
        with self.assertRaisesRegex(Blocked, "loss_not_approved"):
            select_archive(latest, {}, "1600000000000000000" + name[19:])

    def test_unknown_attempt_holds_full_day_and_known_attempt_survives(self):
        from restore_db import throttle
        self.assertEqual(throttle(self.point, 1700000300), 1700000300)
        self.assertEqual(throttle(self.point | dict(last_attempt_at=1700000150), 1700000300), 1700000150)
        with self.assertRaisesRegex(Blocked, "attempt_regression"):
            throttle(self.point | dict(last_attempt_at=1700000120), 1700000300, 1700000150)

    def test_external_dump_history_never_moves_backwards(self):
        from recovery import dump_attempt
        with patch("recovery.inspect", return_value="1700000150"):
            self.assertEqual(dump_attempt(Mock(), None), 1700000150)
            with self.assertRaisesRegex(Blocked, "attempt_regression"):
                dump_attempt(Mock(), 1700000200)
        with patch("recovery.inspect", return_value=""):
            self.assertIsNone(dump_attempt(Mock(), None))
            with self.assertRaisesRegex(Blocked, "attempt_regression"):
                dump_attempt(Mock(), 1700000150)

    def test_indeterminate_restore_never_replays(self):
        from restore_db import load_once
        send, persist = Mock(side_effect=KeyboardInterrupt), Mock()
        job = {}
        with self.assertRaises(KeyboardInterrupt):
            load_once(job, persist, lambda: True, send)
        self.assertTrue(job["restore_started"])
        with self.assertRaisesRegex(Blocked, "restore_uncertain"):
            load_once(job, persist, lambda: True, send)
        load_once(job, persist, lambda: False, send)
        send.assert_called_once()
        with self.assertRaisesRegex(Blocked, "occupied_database"):
            load_once({}, persist, lambda: False, send)

    def test_wrong_role_or_control_record_prevents_cutover(self):
        import restore_db
        for replies, reason in (([""], "checkpoint_missing"), (["1700000000", "f"], "restore_permissions")):
            with patch.object(restore_db, "sql", side_effect=replies), self.assertRaisesRegex(Blocked, reason):
                restore_db.verify_rows(Mock(), "container", {}, self.point)

    def test_changed_migration_history_blocks_writes(self):
        import restore_db
        schema = {"bootstrap/42": {"hash": "expected"}}
        with patch.object(restore_db, "inspect", side_effect=['["bootstrap/41"]', json.dumps(schema)]) as inspect:
            with self.assertRaisesRegex(Blocked, "goose_history"):
                restore_db.history(Mock(), dict(images={"migrator": "image"}, schema=schema),
                                   dict(root="/staging", project="demo"))

        script = inspect.call_args_list[0].args[1]
        self.assertIn("docker compose", script)
        self.assertIn("migrator-ca.yml", script)
        self.assertIn("migrator -phase history", script)
        self.assertNotIn("docker run", script)

    def test_old_cursor_does_not_prove_new_feed_visibility(self):
        import restore_db
        probe = {"cookie": "synthetic"}
        with patch("recovery.request", return_value=({"items": []}, "")):
            with self.assertRaisesRegex(Blocked, "checkpoint_not_visible"):
                restore_db.check_fresh("lab.invalid", probe, self.point)
        with patch("recovery.request", return_value=({"items": [{"id": self.point["checkpoint"]}]}, "")):
            restore_db.check_fresh("lab.invalid", probe, self.point)

    def test_hold_only_stops_expected_api(self):
        from restore_db import hold
        app = Mock()
        job = dict(api_id="known")
        with self.assertRaisesRegex(Blocked, "api_changed"):
            hold({APP: app}, dict(api=["foreign", "running"]), job)
        hold({APP: app}, dict(api=["known", "exited"]), job)
        app.apply_role.assert_not_called()
        hold({APP: app}, dict(api=["known", "running"]), job)
        app.apply_role.assert_called_once_with("db_hold", api_id="known")

    def test_api_readiness_retries_only_the_probe_and_is_bounded(self):
        import health
        cold = Blocked("APP-01:ready")
        with patch("health.time.sleep"), patch("health.inspect", side_effect=[cold, ""]) as probe:
            health.api_probe(Mock(), 18080, "ready")
            self.assertEqual(probe.call_count, 2)
        with patch("health.time.sleep"), patch("health.inspect", side_effect=cold) as probe:
            with self.assertRaisesRegex(Blocked, "APP-01:ready"):
                health.api_probe(Mock(), 18080, "ready")
            self.assertEqual(probe.call_count, 6)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.version = {"version": "v1.2.3", "schema": {"bootstrap/1": {}}}
        self.snapshot = dict(history={"current.json": json.dumps(self.version),
                                      "schema.json": json.dumps(self.version["schema"]),
                                      "attempt.json": json.dumps(self.version),
                                      "events.jsonl": json.dumps({"result": "verified", "actualVersion": "v1.2.3"}) + "\n"},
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
            capture(Path(tmp), 1, Mock(revision="current"), {"domain": "lab.invalid"}, installation="test")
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
                capture(path, 1, Mock(revision="origin"), {"domain": "lab.invalid"}, self.version,
                        installation="test")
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
