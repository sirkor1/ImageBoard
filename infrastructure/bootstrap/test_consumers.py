"""Проверка всех фактических потребителей до выдачи полномочий."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest import mock

import run
import actions
import manifest
import limited
from manifest import APP, DB, MON
from operations import Blocked
import reconcile


class Consumers(unittest.TestCase):
    def test_dashboard_files_and_ids_match_the_installation_role(self):
        import json
        from pathlib import Path
        root = manifest.ROOT / "infrastructure"
        panels = json.loads((root / "ansible/dashboards.json").read_text())
        self.assertEqual(limited.UNITS[MON], {"rules", "collector", *panels})
        self.assertEqual(len(panels), len({uid for path, uid in panels.values()}))
        registered = manifest.build()
        for unit, (path, uid) in panels.items():
            source = root / "monitoring" / reconcile.MON_FILES[unit]
            self.assertEqual(source.name, Path(path).name)
            self.assertRegex(path, r"^(ImageBoard/)?[a-z0-9-]+\.json$")
            self.assertEqual(registered["infrastructure/monitoring/" + reconcile.MON_FILES[unit]]["nodes"], [MON])
            limited.validate_panel(unit, source.read_bytes())
            wrong = dict(uid=uid, title="Test", panels=[{}])
            for change in (dict(uid="other"), dict(panels=[]), dict(panels="empty"), dict(title="")):
                with self.assertRaises(ValueError):
                    limited.validate_panel(unit, json.dumps({**wrong, **change}))

    def test_dashboard_content_and_new_destinations_have_different_permissions(self):
        files = manifest.build()
        for path, privileged in (("monitoring/grafana/api.json", False), ("ansible/dashboards.json", True),
                                 ("ansible/roles/monitoring/tasks/main.yml", True),
                                 ("ansible/roles/monitoring/tasks/dashboards.yml", True)):
            changed = deepcopy(files)
            changed["infrastructure/" + path]["sha256"] = "1"*64
            self.assertEqual(actions.baseline(files) != actions.baseline(changed), privileged)

    def setUp(self):
        nodes = {name: SimpleNamespace(config={"ansible_host": f"10.0.0.{i}"})
                 for i, name in enumerate(manifest.ALL, 1)}
        self.expected = reconcile.consumers({"exporter_port": 9000}, nodes, manifest.build())

    def test_consumers_have_known_revisions_and_separate_review_route(self):
        for name in manifest.ALL:
            self.assertIn("host.yml", self.expected[name])
            for key in self.expected[name]:
                with self.subTest(node=name, key=key):
                    changed = dict(self.expected[name], **{key: "0"*64})
                    with self.assertRaisesRegex(Blocked, name + ":operator_"):
                        reconcile.check_consumers(name, self.expected[name], changed)
        for key in ("rules.yml", "compose.yml", "alerts.yml", "timer", "overview.json", "api.json",
                    "dotnet-runtime.json", "prometheus.yml", "blackbox.yml", "loki.yml"):
            self.assertIn(key, self.expected[MON])
        with self.assertRaises(Blocked):
            reconcile.check_consumers(MON, self.expected[MON], {})
        self.assertNotIn("agent.yml", self.expected[DB])
        self.assertEqual(self.expected[MON], reconcile.check_consumers(MON, self.expected[MON],
                                                                       deepcopy(self.expected[MON])))
        self.assertNotIn("telegram", str(self.expected))

    def test_release_checkpoint_binds_run_version_and_old_state(self):
        context = dict(workflow="create-release", run="11", attempt="1", target="demo",
                       candidate="a"*64, sha="b"*40)
        unit = dict(digest="c"*64, label="d"*64, pending=True, live=True, held="1"*64, checkpoint="e"*64)
        facts = {APP: dict(version="v1.0.1", units=dict(agent=unit), application="c"*64,
                          release_run="https://github.com/sirkor1/ImageBoard/actions/runs/11"), MON: dict(units={}), DB: dict(units={})}
        changes = [dict(node=APP, unit="agent", service="ib-telemetry", before="0"*64,
                        after=unit["digest"], label=unit["label"]), dict(node=DB, unit="forward")]
        ticket = actions.receipt(context, "1"*64, "v1.0.2", changes, facts)
        self.assertEqual(len(ticket["units"]), 1)
        check = actions.settlement
        self.assertEqual(check(context, "1"*64, ticket, facts, "restore"), ticket["units"])
        with self.assertRaises(Blocked):
            check(context, "1"*64, ticket, facts, "commit")
        for changed in (dict(context, run="12"), dict(context, candidate="f"*64), dict(context, sha="a"*40)):
            with self.assertRaises(Blocked):
                check(changed, "1"*64, ticket, facts, "restore")
        facts[APP]["publishing"] = ticket["target"]
        with self.assertRaises(Blocked):
            check(context, "1"*64, ticket, facts, "restore")
        facts[APP]["failed_request"] = dict(run="https://github.com/sirkor1/ImageBoard/actions/runs/11",
                                           version=ticket["target"], plan=context["candidate"])
        self.assertEqual(check(context, "1"*64, ticket, facts, "restore"), ticket["units"])
        facts[APP]["failed_request"]["plan"] = "0"*64
        with self.assertRaises(Blocked):
            check(context, "1"*64, ticket, facts, "restore")
        del facts[APP]["publishing"], facts[APP]["failed_request"]
        facts[DB]["forwarding"] = True
        with self.assertRaisesRegex(Blocked, "forward"):
            check(context, "1"*64, ticket, facts, "restore")
        facts[DB]["forwarding"] = False
        facts[MON]["units"]["collector"] = dict(unit)
        with self.assertRaisesRegex(Blocked, "settlement_targets"):
            check(context, "1"*64, ticket, facts, "restore")
        del facts[MON]["units"]["collector"]
        facts[APP]["application"] = "9"*64
        with self.assertRaisesRegex(Blocked, "settlement_application"):
            check(context, "1"*64, ticket, facts, "restore")
        facts[APP]["version"] = "v1.0.2"
        facts[APP]["release_run"] += "0"
        with self.assertRaisesRegex(Blocked, "settlement_run"):
            check(context, "1"*64, ticket, facts, "commit")
        facts[APP]["release_run"] = facts[APP]["release_run"][:-1]
        self.assertEqual(check(context, "1"*64, ticket, facts, "commit"), ticket["units"])
        with self.assertRaises(Blocked):
            check(context, "1"*64, ticket, facts, "restore")
        with self.assertRaisesRegex(Blocked, "settlement_proof"):
            actions.resolve(context, ticket, facts[APP], "resolve")
        facts[APP]["verified_plan"] = context["candidate"]
        self.assertEqual(actions.resolve(context, ticket, facts[APP], "resolve"), "commit")
        done = dict(plan="1"*64, checkpoint=unit["checkpoint"], decision="commit", raw=unit["digest"])
        with mock.patch.dict(unit, held="", pending=False, checkpoint="", raw=done["raw"],
                                      closed=actions.fingerprint(done)):
            self.assertEqual(check(context, "1"*64, ticket, facts, "commit"), [])
            unit["closed"] = actions.fingerprint(dict(done, decision="restore"))
            with self.assertRaisesRegex(Blocked, "settlement_targets"):
                check(context, "1"*64, ticket, facts, "commit")
        unit["checkpoint"] = "9"*64
        with self.assertRaises(Blocked):
            check(context, "1"*64, ticket, facts, "commit")

    def test_registered_node_locates_separate_review_in_original_inputs(self):
        files = manifest.build()
        for node, path, group in ((DB, "infrastructure/database/compose.yml", "database"),
                                  (DB, "infrastructure/ansible/roles/backup/templates/source.sh.j2", "backup"),
                                  (APP, "infrastructure/ansible/roles/network/tasks/main.yml", "network")):
            before = actions.baseline_paths(files, node)
            changed = deepcopy(files)
            changed[path]["sha256"] = "0"*64
            self.assertEqual(actions.separate_route(node, before, changed), node+":operator_"+group+":"+path)
            self.assertFalse(actions.separate_route(node, before, files))
            self.assertFalse(actions.separate_route(node, {}, changed))

    def test_unmanaged_diff_has_a_specific_route(self):
        for path, group in (("infrastructure/monitoring/host.yml", "monitoring"),
                            ("infrastructure/ansible/roles/backup/files/imageboard-backup.timer", "backup"),
                            ("infrastructure/ansible/roles/network/tasks/main.yml", "network")):
            self.assertEqual(reconcile.operator_route(path), group)
