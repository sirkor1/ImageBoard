"""Контракт принятия старого стенда и точечного применения."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import run
from operations import Blocked
from reconcile import build_plan, preserved, profile_revision, revision, verify_volume
from manifest import APP, DB, MON


class PlanTests(unittest.TestCase):
    def test_retired_controller_tasks_do_not_mask_unrelated_removals(self):
        import manifest
        import reconcile
        current = manifest.build()
        old = deepcopy(current)
        old["scripts/release/check_environments.py"] = dict(unit="pipeline", nodes=[], sha256="d"*64)
        ssh = "infrastructure/access/controller.ssh.example"
        self.assertNotIn(ssh, current)
        old[ssh] = dict(unit="transport", nodes=[], sha256="d"*64)
        for name in ("imageboard-java-http.yml", "imageboard-java-http-label.yml", "check-access.yml"):
            path = ".github/workflows/" + name
            self.assertNotIn(path, current)
            old[path] = dict(unit="pipeline", nodes=[], sha256="d"*64)
        old.pop("infrastructure/ansible/dashboards.json")
        for task in ("main", "dashboards"):
            old[f"infrastructure/ansible/roles/monitoring/tasks/{task}.yml"]["sha256"] = "0"*64
        for role, name in (("base", "configuration"), ("monitoring", "reconcile"), ("application", "reconcile")):
            path = f"infrastructure/ansible/roles/{role}/tasks/{name}.yml"
            self.assertNotIn(path, current)
            unit, nodes = ("nginx", [APP]) if role == "application" else (role, manifest.ALL)
            old[path] = dict(unit=unit, nodes=nodes, sha256="d"*64)
        self.assertEqual(reconcile.review_files(old, current), [])
        for name in (ssh, ".github/workflows/check-access.yml"):
            with self.subTest(name=name), self.assertRaisesRegex(Blocked, "review_removed_or_reassigned"):
                reconcile.review_files({**old, name: dict(old[name], nodes=[APP])}, current)
        old["infrastructure/ansible/roles/base/tasks/other.yml"] = dict(unit="base", nodes=[APP], sha256="e"*64)
        with self.assertRaisesRegex(Blocked, "review_removed_or_reassigned"):
            reconcile.review_files(old, current)

    def setUp(self):
        self.inputs = {APP: {"agent": "aaa\n", "nginx": "site\n"}, MON: {"collector": "bbb\n"}, DB: {}}
        self.facts = {}
        for node, files in self.inputs.items():
            units = {}
            for unit, content in files.items():
                units[unit] = dict(digest=revision(content), live=True, pending=False,
                                   label=revision(content, "r1") if unit != "nginx" else "")
            self.facts[node] = dict(units=units, forwarding=False, owner=node)
        self.meta = {"files": "revision", "roles": "demo"}

    def plan(self):
        return build_plan(self.inputs, self.facts, self.meta, {APP: "r1", MON: "r1"})

    def test_single_monitor_consumer_and_stale_runtime(self):
        for unit, name in (("rules", "prometheus"), ("overview", "grafana"),
                           ("api_panel", "grafana"), ("runtime_panel", "grafana")):
            with self.subTest(unit=unit):
                self.inputs[MON][unit] = "one"
                before = dict(digest=revision("before"), label="a"*64, pending=False, live=True)
                self.facts[MON]["units"][unit] = before
                item, = self.plan()["changes"]
                self.assertEqual((MON, name), (item["node"], item["service"]))
                before.update(digest=revision("one"), label=item["label"])
                self.assertEqual([], self.plan()["changes"])
                del self.inputs[MON][unit]
                del self.facts[MON]["units"][unit]

    def test_drift_changes_only_owner_and_never_releases(self):
        self.assertEqual([], self.plan()["changes"])
        for node, unit, name in ((APP, "agent", "ib-telemetry"), (MON, "collector", "collector"),
                                 (APP, "nginx", "nginx")):
            original = self.facts[node]["units"][unit]
            for change in ({"digest": "different"}, {"pending": True}, {"live": False}):
                with self.subTest(unit=unit, change=change):
                    self.facts[node]["units"][unit] = {**original, **change}
                    self.assertEqual([name], [item["service"] for item in self.plan()["changes"]])
            self.facts[node]["units"][unit] = original
        self.facts[DB]["forwarding"] = True
        self.assertEqual("stop", self.plan()["changes"][0]["action"])

    def test_app_change_alone_does_not_replace_handler(self):
        self.inputs[APP]["delivery"] = "files"
        self.facts[APP]["units"]["delivery"] = dict(digest=revision("files"), pending=False, live=True)
        for sha in ("a" * 40, "b" * 40):
            self.meta["app"] = sha
            self.assertFalse(self.plan()["changes"])
        self.inputs[APP]["delivery"] = "changed"
        item, = self.plan()["changes"]
        self.assertEqual((item["node"], item["unit"], item["action"]), (APP, "delivery", "install"))
        self.facts[APP]["units"]["delivery"].update(digest=item["after"], pending=True)
        self.assertEqual(self.plan()["changes"][0]["action"], "verify")

    def test_stale_label_or_owner_invalidates_approval(self):
        before = self.plan()
        self.facts[MON]["units"]["collector"]["label"] = "a" * 64
        after = self.plan()
        self.assertEqual(len(after["changes"]), 1)
        self.assertNotEqual(before["fingerprint"], after["fingerprint"])
        self.facts[APP]["owner"] = "unexpected"
        self.assertNotEqual(after["fingerprint"], self.plan()["fingerprint"])

    def test_same_config_with_windows_line_endings_is_not_a_restart(self):
        self.inputs[APP]["agent"] = "a\nb\n"
        self.facts[APP]["units"]["agent"].update(digest=revision("a\nb\n"),
                                                label=revision("a\r\nb\r\n", "r1"))
        self.assertEqual([], self.plan()["changes"])

    def test_resume_uses_only_verification_if_live_file_and_label_match(self):
        self.facts[MON]["units"]["collector"]["pending"] = True
        self.assertEqual("verify", self.plan()["changes"][0]["action"])
        self.facts[MON]["units"]["collector"]["live"] = False
        self.assertEqual("recreate", self.plan()["changes"][0]["action"])

    def test_replacing_profile_key_or_password_invalidates_confirmation(self):
        with TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            state.mkdir()
            key = state.parent / "key"
            nodes = {APP: SimpleNamespace(initial=key, path=state / "access.json")}
            initial = profile_revision(state, nodes)
            key.write_text("synthetic")
            changed = profile_revision(state, nodes)
            self.assertNotEqual(initial, changed)
            key.with_suffix(".sudo").write_text("synthetic")
            self.assertNotEqual(changed, profile_revision(state, nodes))

    def test_unplanned_restart_and_change_to_data_are_always_blocked(self):
        before = {APP: {"services": {"api": "first", "ib-telemetry": "old"}, "keys": "initial"}}
        after = deepcopy(before)
        allowed = [dict(node=APP, service="ib-telemetry")]
        after[APP]["services"]["ib-telemetry"] = "new"
        preserved(before, after, allowed)
        after[APP]["services"]["api"] = "restarted"
        with self.assertRaisesRegex(Blocked, "unplanned_restart"):
            preserved(before, after, allowed)
        after[APP]["services"]["api"] = "first"
        after[APP]["keys"] = "changed"
        with self.assertRaisesRegex(Blocked, "resource_changed"):
            preserved(before, after, allowed)

    def test_legacy_volume_requires_one_unambiguous_consumer(self):
        identity = dict(name="keys", consumer="api", destination="/keys", number=1, writable=True,
                        owner="", created="2026-12-01", populated=True)
        verify_volume(identity, "keys", "api", "/keys", None)
        for changes in (dict(name="unknown"), dict(number=2), dict(consumer="web"), dict(writable=False),
                        dict(owner="foreign"), dict(populated=False), dict(destination="/tmp")):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                verify_volume(identity | changes, "keys", "api", "/keys", None)
        with self.assertRaises(Blocked):
            verify_volume(identity, "keys", "api", "/keys", "original@2026-12-01")
