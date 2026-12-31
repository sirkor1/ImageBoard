"""Повтор не может разрушить пару, на которую ещё указывает Nginx."""
import importlib.util
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import traffic
from schema import save


class Switch(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        self.before = dict(sha="1"*40, version="v1.0.0", run="old", schema={}, images=dict(api="a", web="w"))
        self.after = dict(self.before, sha="2"*40, version="v1.0.1", run="next")
        save(self.root / "state/current.json", self.before)

    def test_restore_warms_up_even_with_history_then_checks_public_route_once(self):
        import deploy
        ids = {"api": "image-a", "web": "image-w"}
        live = {k: dict(id=v, ref=self.before["images"][k], status="running") for k, v in ids.items()}
        label = {"Config": {"Labels": {"io.imageboard.switch": "1"}}}
        steps = []
        with patch("preview.ROOT", self.root), patch("preview.inspect", return_value=label), \
                patch("deploy.checked_config", return_value=dict(apiPort=18080, login="https://lab.invalid/login")), \
                patch("deploy.wait_http"), patch("deploy.actual", return_value=live), \
                patch.object(traffic, "command", return_value="primary"), \
                patch.object(traffic, "check_pair", side_effect=lambda *args: steps.append("warm")) as warm, \
                patch.object(traffic, "public", side_effect=lambda *args: steps.append("public")) as public:
            self.assertEqual(deploy.confirm(self.root, self.before, ids, restoring=True), live)
            self.assertEqual(steps, ["warm", "public"])
            warm.assert_called_once_with(self.root, self.before, ids)
            public.assert_called_once_with(self.root, self.before, "primary")
            warm.side_effect = TimeoutError("cold")
            with self.assertRaises(TimeoutError):
                deploy.confirm(self.root, self.before, ids, restoring=True)
            self.assertEqual(public.call_count, 1)
            deploy.confirm(self.root, self.before, ids)
            self.assertEqual(steps, ["warm", "public", "public"])

    def test_journal_belongs_to_single_operation_and_schema_must_be_known(self):
        traffic.begin(self.root, self.after, "next")
        self.assertEqual(traffic.begin(self.root, self.after, "next")["phase"], "prepare")
        for data, run in [(dict(self.after, sha="3"*40), "next"), (self.after, "other")]:
            with self.assertRaisesRegex(ValueError, "switch_conflict"):
                traffic.begin(self.root, data, run)
        save(self.root / "state/uncertain.json", {})
        with self.assertRaisesRegex(ValueError, "switch_schema"):
            traffic.begin(self.root, self.after, "next")

    def test_decline_degraded_or_unobserved_route(self):
        for result in (dict(count=0, failed=0, p95=0), dict(count=3, failed=1, p95=.1),
                       dict(count=3, failed=0, p95=6)):
            with self.assertRaisesRegex(ValueError, "switch_metrics"):
                traffic.accept_sample(result)
        traffic.accept_sample(dict(count=20, failed=0, p95=.1))

    def test_public_failure_restores_old_route_before_removing_candidate(self):
        events = []
        with patch.object(traffic, "move", side_effect=lambda route: events.append(route)), \
                patch.object(traffic, "observe", side_effect=[ValueError("unhealthy"), None]), \
                patch.object(traffic, "validated_old"), patch.object(traffic, "prepare"), \
                patch.object(traffic, "finish", side_effect=lambda *a: events.append("stop")), \
                patch.object(traffic, "check_pair"), patch("deploy.replace") as replace:
            with self.assertRaisesRegex(ValueError, "unhealthy"):
                traffic.switch(self.root, self.after, {}, "next")
            self.assertEqual(events, ["temporary", "primary", "stop"])
            replace.assert_not_called()

    def test_return_requires_a_ready_warm_pair_before_redirecting_users(self):
        job = traffic.begin(self.root, self.after, "next")
        save(self.root / "switch.json", dict(job, phase="return"))
        with patch.object(traffic, "validated_old"), patch.object(traffic, "move") as move, \
                patch.object(traffic, "observe"), patch.object(traffic, "finish") as finish, \
                patch.object(traffic, "check_pair", side_effect=TimeoutError("cold")):
            with self.assertRaisesRegex(TimeoutError, "cold"):
                traffic.switch(self.root, self.after, {}, "next")
            move.assert_not_called()
            finish.assert_not_called()

    def test_preserve_static_from_both_web_images_including_failed_candidate(self):
        import io
        import tarfile

        def copy(args, stdout, **kwargs):
            with tarfile.open(fileobj=stdout, mode="w") as archive:
                for name in ("shared.js", "b.js" if "preview" in args[2] else "a.js"):
                    entry = tarfile.TarInfo(name)
                    entry.size = 1
                    archive.addfile(entry, io.BytesIO(b"x"))

        with patch.object(traffic.subprocess, "run", copy):
            for container in ("old", "preview"):
                traffic.extract_assets(self.root, container)
        self.assertEqual({path.name for path in self.root.glob("*.js")}, {"shared.js", "a.js", "b.js"})

    def test_dead_temporary_pair_after_interruption_returns_to_old_version(self):
        job = traffic.begin(self.root, self.after, "next")
        save(self.root / "switch.json", dict(job, phase="temporary"))
        with patch.object(traffic, "check_temporary", side_effect=ValueError("dead")), \
                patch.object(traffic, "validated_old"), patch.object(traffic, "check_pair"), \
                patch.object(traffic, "move") as move, patch.object(traffic, "observe") as observe, \
                patch.object(traffic, "finish") as finish:
            with self.assertRaisesRegex(ValueError, "dead"):
                traffic.switch(self.root, self.after, {}, "next")
            move.assert_called_once_with("primary")
            observe.assert_called_once_with(self.root, self.before, "primary")
            finish.assert_called_once_with(self.root, self.after, False)

    def test_resuming_primary_checks_warm_pair_first(self):
        job = traffic.begin(self.root, self.after, "next")
        save(self.root / "switch.json", dict(job, phase="primary"))
        with patch.object(traffic, "check_temporary"), patch.object(traffic, "move") as move, \
                patch.object(traffic, "check_pair", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                traffic.switch(self.root, self.after, {}, "next")
            move.assert_not_called()

    def test_switch_survives_interruption_on_either_side_of_current(self):
        job = traffic.begin(self.root, self.after, "rollback")
        save(self.root / "switch.json", dict(job, phase="cleanup"))
        with patch.object(traffic, "command", return_value="primary"), patch("preview.stop"), \
                patch("preview.consumers"), patch.object(traffic, "check_pair"), patch.object(traffic, "public"):
            traffic.switch(self.root, self.after, {}, "rollback")
            self.assertTrue((self.root / "switch.json").exists())
            save(self.root / "state/current.json", self.after)
            with self.assertRaisesRegex(ValueError, "switch_conflict"):
                traffic.begin(self.root, self.after, "other")
            self.assertEqual(traffic.begin(self.root, self.after, "rollback")["previous"], self.before)

    def test_interrupted_cleanup_checks_primary_and_never_switches_again(self):
        job = traffic.begin(self.root, self.after, "next")
        save(self.root / "switch.json", dict(job, phase="cleanup"))
        with patch.object(traffic, "move") as move, patch.object(traffic, "finish") as finish, \
                patch.object(traffic, "check_pair"), patch.object(traffic, "public") as public:
            traffic.switch(self.root, self.after, {}, "next")
            move.assert_not_called()
            public.assert_called_once_with(self.root, self.after, "primary")
            finish.assert_called_once_with(self.root, self.after, True)

    def test_failure_after_replacement_restores_old_behind_temporary(self):
        events = []
        with patch.object(traffic, "move", side_effect=lambda route: events.append(route)), \
                patch.object(traffic, "observe", side_effect=[None, ValueError("unhealthy"), None]), \
                patch.object(traffic, "validated_old"), patch.object(traffic, "prepare"), \
                patch.object(traffic, "check_pair"), patch.object(traffic, "check_temporary"), \
                patch.object(traffic, "public"), patch("preview.consumers"), \
                patch.object(traffic, "finish", side_effect=lambda *a: events.append("stop")), \
                patch("deploy.replace", side_effect=lambda _, data: events.append(data["version"])):
            with self.assertRaisesRegex(ValueError, "unhealthy"):
                traffic.switch(self.root, self.after, {}, "next")
        self.assertEqual(events, ["temporary", "v1.0.1", "primary", "temporary", "v1.0.0", "primary", "stop"])

    def test_uncertain_schema_blocks_automatic_return(self):
        job = traffic.begin(self.root, self.after, "next")
        save(self.root / "switch.json", dict(job, phase="restore"))
        save(self.root / "state/attempt.json", {"images": {"migrator": "fake"}})
        with patch.object(traffic, "move") as move, patch("deploy.replace") as replace, \
                patch.object(traffic, "current", side_effect=ValueError("unknown")):
            with self.assertRaisesRegex(ValueError, "unknown"):
                traffic.switch(self.root, self.after, {}, "next")
            move.assert_not_called()
            replace.assert_not_called()
        self.assertEqual(traffic.begin(self.root, self.after, "next")["phase"], "restore")

    def test_lost_reply_after_routing_does_not_remove_active_candidate(self):
        with patch.object(traffic, "prepare"), patch.object(traffic, "move", side_effect=KeyboardInterrupt), \
                patch.object(traffic, "finish") as stop:
            with self.assertRaises(KeyboardInterrupt):
                traffic.switch(self.root, self.after, {}, "next")
            stop.assert_not_called()
            self.assertEqual(traffic.begin(self.root, self.after, "next")["phase"], "temporary")


@unittest.skipIf(sys.platform == "win32", "Команда sudo использует Linux")
class Route(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "infrastructure/ansible/roles/application/files/route.py"
        spec = importlib.util.spec_from_file_location("route", path)
        self.route = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.route)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.route.LOG = base / "access.log"
        self.route.LOG.write_text("503 1.0\n")
        self.route.CURSOR = base / "offset"
        self.route.ACTIVE = base / "active.inc"
        self.route.write(self.route.ACTIVE, self.route.ROUTES["primary"])

    def test_bad_config_restores_exact_route_and_waits_for_previous_workers(self):
        changes = []

        def run(args, **kwargs):
            changes.append((args[-1], self.route.ACTIVE.read_text()))
            if len(changes) == 2:
                raise ValueError("nginx_test")
        with patch.object(self.route, "current", return_value="primary"), \
                patch.object(self.route, "workers", side_effect=[{1}, {1}, {1, 2}, {2}]) as workers, \
                patch.object(self.route.time, "sleep"), patch.object(self.route.subprocess, "run", run):
            with self.assertRaisesRegex(ValueError, "nginx_test"):
                self.route.execute("temporary")
        routes = self.route.ROUTES
        self.assertEqual(changes, [("-t", routes["primary"]), ("-t", routes["temporary"]),
                                   ("-t", routes["primary"]), ("nginx", routes["primary"])])
        self.assertEqual(workers.call_count, 4)
        self.assertEqual(self.route.ACTIVE.read_text(), routes["primary"])

    def test_only_new_requests_are_counted_and_rotation_invalidates_the_sample(self):
        log = self.route.LOG
        self.route.write(self.route.CURSOR, json.dumps([log.stat().st_ino, log.stat().st_size]))
        with log.open("a") as out:
            out.write("200 0.1\n503 0.9\n401 0.2\n")
        self.assertEqual(self.route.sample(), dict(count=3, failed=1, p95=.9))
        log.rename(log.with_name("old"))
        log.write_text("200 0.0\n")
        with self.assertRaisesRegex(ValueError, "log_changed"):
            self.route.sample()
