"""Только синтетические данные в контейнере с --network none."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

import manifest
import run
from operations import Blocked, Step, execute


class Inputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "keys").mkdir()
        (self.root / "state").mkdir()
        self.profile = yaml.safe_load(Path("profile.example.yml").read_text())
        self.inventory = yaml.safe_load(Path("../ansible/inventory.yml").read_text())
        self.inventory["all"]["vars"]["profiles"]["demo"]["domain"] = "demo.invalid"
        self.save()
        for key in ("app", "db", "mon", "db-next"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                            "-f", self.root / "keys" / key], check=True)
        self.enterContext(patch.object(run, "INPUT", self.root))
        self.enterContext(patch.object(run, "STATE", self.root / "state"))
        self.external = self.enterContext(patch.object(run, "external_checks"))
        self.ssh = self.enterContext(patch.object(run, "probe", return_value={
            "docker": False, "address": True, "free": 20_000_000_000, "telemetry": "missing"}))

    def save(self):
        (self.root / "inventory.yml").write_text(yaml.safe_dump(self.inventory))

    def test_bad_target_or_duplicate_host_rejected_before_connection(self):
        for mode, node in (("Install", "DB-01"), ("Reconcile", "*"), ("Replace", None),
                           ("Replace", "APP-01"), ("Replace", "DB-*"), ("Unknown", None)):
            with self.subTest(mode=mode, node=node), self.assertRaises(Blocked):
                run.run(self.profile, mode, node, True)
        for field in ("host_key", "private_mac", "address"):
            value = self.profile["nodes"]["APP-01"][field]
            with patch.dict(self.profile["replacement"], {field: value}), self.assertRaises(Blocked):
                run.run(self.profile, "Replace", "DB-01", False)
        self.external.assert_not_called()
        self.ssh.assert_not_called()

    def test_bad_profile_cannot_run_inventory_commands_or_select_files(self):
        for bad in ({"key": "../secret"}, {"host_key": ""}, {"user": "root;exit"},
                    {"address": "127.0.0.1"}, {"password": "do-not-log"}):
            with patch.dict(self.profile["nodes"]["MON-01"], bad), self.assertRaises(Blocked):
                run.run(self.profile, "Install", None, False)
        self.inventory["all"]["vars"]["ansible_connection"] = "local"
        self.save()
        with self.assertRaises(Blocked):
            run.run(self.profile, "Install", None, False)
        self.ssh.assert_not_called()

    def test_duplicate_yaml_keys_rejected(self):
        path = self.root / "profile.yml"
        path.write_text("environment: demo\nenvironment: another\n")
        with self.assertRaises(Blocked):
            run.read_yaml(path)

    def test_bad_profile_never_leaks_input_to_cli(self):
        (self.root / "profile.yml").write_text("password: [DO-NOT-LOG")
        output = io.StringIO()
        with patch.object(sys, "argv", ["run.py", "demo", "install"]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertEqual(2, run.main())
        self.assertNotIn("DO-NOT-LOG", output.getvalue())
        self.assertEqual("invalid_yaml", json.loads(output.getvalue())["reason"])

    def test_replacement_must_not_use_another_roles_address(self):
        self.profile["replacement"]["address"] = "10.10.0.10"
        with self.assertRaises(Blocked):
            run.run(self.profile, "Replace", "DB-01", False)
        self.ssh.assert_not_called()

    def test_operator_key_rotation_invalidates_plan_without_exposing_key(self):
        before = run.run(self.profile, "Install", None, True)
        shutil.copyfile(self.root / "keys/db-next", self.root / "keys/db")
        after = run.run(self.profile, "Install", None, True)
        self.assertNotEqual(before["fingerprint"], after["fingerprint"])
        self.assertNotIn("PRIVATE KEY", json.dumps(after))

    def test_absent_credentials_and_bad_role_block_every_host(self):
        hosts = self.inventory["all"]["children"]["database"]["hosts"]
        hosts["other"] = hosts.pop("DB-01")
        self.save()
        with self.assertRaises(Blocked):
            run.run(self.profile, "Install", None, False)
        hosts["DB-01"] = hosts.pop("other")
        self.save()
        (self.root / "keys/mon").unlink()
        with self.assertRaisesRegex(Blocked, "identity"):
            run.run(self.profile, "Install", None, False)
        self.ssh.assert_not_called()
        self.external.assert_not_called()

    def test_replacement_db_can_only_inherit_its_own_address(self):
        from inputs import check_profile
        old = self.profile["nodes"]["DB-01"]
        new = self.profile["replacement"]
        new["address"] = old["address"]
        check_profile(self.profile, "Replace", "DB-01")
        for field in ("host_key", "private_mac", "address"):
            saved = new[field]
            new[field] = self.profile["nodes"]["APP-01"][field] if field == "address" else old[field]
            with self.assertRaisesRegex(Blocked, "duplicate_" + field):
                check_profile(self.profile, "Replace", "DB-01")
            new[field] = saved

    def test_replace_contacts_new_node_and_surviving_peers_only(self):
        (self.root / "keys/db").unlink()
        plan = run.run(self.profile, "Replace", "DB-01", True)
        self.assertEqual("DB-01", plan["target"])
        self.assertEqual("partial", plan["result"])
        self.assertEqual({"192.0.2.10", "192.0.2.40", "192.0.2.30"},
                         {c.args[1]["address"] for c in self.ssh.call_args_list})
        self.assertNotIn("ssh-ed25519", json.dumps(plan))
        self.assertEqual([], list((self.root / "state").iterdir()))

    def test_fingerprint_binds_inputs_and_observed_state(self):
        def plan():
            return run.run(self.profile, "Install", None, True)["fingerprint"]
        before = plan()
        self.assertEqual(before, plan())
        self.profile["release"] = "v2.0.0"
        after = plan()
        self.assertNotEqual(before, after)
        self.ssh.return_value = {"docker": True, "address": True, "free": 20_000_000_000,
                                 "telemetry": "missing"}
        self.assertNotEqual(after, plan())

    def test_disk_reserve_precedes_apply(self):
        self.ssh.return_value = {"docker": True, "address": True, "free": 11_999_999_999}
        with self.assertRaisesRegex(Blocked, "disk"):
            run.run(self.profile, "Install", None, False)
        self.assertEqual([], list((self.root / "state").iterdir()))

    def test_reconcile_distinguishes_app_agent_and_central_collector_and_disables_db(self):
        desired = {"APP-01": "agent.yml", "MON-01": "collector.yml"}
        monitoring = Path("../monitoring")
        observed = {name: manifest.digest(monitoring / file)
                    for name, file in desired.items()}
        observed["DB-01"] = "stopped"

        def observe(name, host, config, key):
            return {"docker": True, "address": True, "free": 20_000_000_000,
                    "telemetry": observed[name]}

        self.ssh.side_effect = observe
        clean = run.run(self.profile, "Reconcile", None, True)
        self.assertEqual([], clean["changes"])
        with patch.dict(observed, {"APP-01": "0" * 64}):
            plan = run.run(self.profile, "Reconcile", None, True)
            self.assertEqual(["APP-01/agent.yml"], plan["changes"])
            self.assertNotEqual(clean["fingerprint"], plan["fingerprint"])
        with patch.dict(observed, {"DB-01": "running"}):
            plan = run.run(self.profile, "Reconcile", None, True)
            self.assertEqual(["DB-01/stop_ib-telemetry"], plan["changes"])
        with patch.dict(observed, {"DB-01": "unknown"}):
            plan = run.run(self.profile, "Reconcile", None, True)
            self.assertIn("DB-01/stop_ib-telemetry", plan["unknown"])
            self.assertEqual([], plan["changes"])
        with patch.dict(observed, {"MON-01": "0" * 64}):
            plan = run.run(self.profile, "Reconcile", None, True)
            self.assertEqual(["MON-01/collector.yml"], plan["changes"])

    def test_new_agent_file_changes_code_revision(self):
        for name in manifest.FILES:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        before = run.fingerprint(manifest.build(self.root))
        (self.root / "infrastructure/monitoring/agent.yml").write_text("receivers: {}")
        self.assertNotEqual(before, run.fingerprint(manifest.build(self.root)))

    def test_compare_to_saved_inventory_without_trusting_it_as_live_state(self):
        baseline = manifest.build()
        name = "infrastructure/monitoring/rules.yml"
        baseline[name]["sha256"] = "0" * 64
        path = self.root / "state/installed.json"
        path.write_text(json.dumps(baseline))
        report = run.run(self.profile, "Reconcile", None, True)
        self.assertEqual([{"action": "modified", "file": name, "unit": "prometheus",
                           "nodes": ["MON-01"]}], report["inputs"])
        self.assertIn("configuration", report["unknown"])
        self.assertEqual(baseline, json.loads(path.read_text()))
        path.write_text(json.dumps({name: {"unit": "do-not-log"}}))
        with self.assertRaisesRegex(Blocked, "invalid_manifest"):
            run.run(self.profile, "Reconcile", None, True)
        self.assertEqual(1, self.external.call_count)

    def test_unavailable_dependencies_or_privileges_cannot_start_apply(self):
        self.external.side_effect = Blocked("github")
        with self.assertRaisesRegex(Blocked, "github"):
            run.run(self.profile, "Reconcile", None, False)
        self.external.side_effect = None
        self.ssh.side_effect = Blocked("privilege")
        with self.assertRaisesRegex(Blocked, "privilege"):
            run.run(self.profile, "Reconcile", None, False)
        self.assertEqual([], list((self.root / "state").iterdir()))

    def test_unimplemented_work_never_reports_success(self):
        for mode, node in (("Reconcile", None), ("Install", None), ("Replace", "DB-01")):
            result = run.run(self.profile, mode, node, False)
            self.assertEqual("blocked", result["result"])
            self.assertTrue(result["unknown"])

    def test_local_dependencies_are_installed(self):
        for binary in ("ssh", "ssh-keygen", "ansible-playbook"):
            self.assertIsNotNone(shutil.which(binary))


class Resumption(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.events = []
        self.ready = set()

    def step(self, name, once=False, crash=False):
        def apply():
            self.events.append(name)
            if crash:
                raise InterruptedError()
            self.ready.add(name)
        return Step(name, lambda: "ready" if name in self.ready else "missing", apply, once)

    def run_steps(self, *steps, plan=False, version="a"):
        return execute(self.state, version * 64, steps, plan)

    def test_plan_never_writes_or_applies(self):
        report = self.run_steps(self.step("access"), plan=True)
        self.assertEqual(["access"], report["changes"])
        self.assertEqual([], self.events)
        self.assertEqual([], list(self.state.iterdir()))

    def test_unavailable_step_blocks_all_writes(self):
        result = self.run_steps(self.step("access"), Step("restore", lambda: "unknown"))
        self.assertEqual("blocked", result["result"])
        self.assertEqual([], self.events)
        self.assertEqual([], list(self.state.iterdir()))

    def test_parallel_runs_cannot_both_start(self):
        def action():
            with self.assertRaisesRegex(Blocked, "operation_busy"):
                self.run_steps(self.step("other"))
            self.ready.add("access")
        access = self.step("access")
        self.run_steps(Step("access", access.observe, action))
        self.assertEqual([], self.events)

    def test_pending_restore_cannot_be_hidden_by_new_profile(self):
        with self.assertRaises(InterruptedError):
            self.run_steps(self.step("restore", once=True, crash=True))
        self.ready.add("restore")
        with self.assertRaises(Blocked):
            self.run_steps(self.step("restore", once=True), version="b")
        self.run_steps(self.step("restore", once=True))
        self.ready.clear()
        with self.assertRaises(Blocked):
            self.run_steps(self.step("restore", once=True), version="b")
        self.assertEqual(["restore"], self.events)

    def test_corrupt_journal_never_allows_apply(self):
        (self.state / "operation.json").write_text('{"pending":')
        with self.assertRaisesRegex(Blocked, "invalid_journal"):
            self.run_steps(self.step("restore", once=True))
        self.assertEqual([], self.events)

    def test_recheck_skips_finished_work_but_detects_drift(self):
        with self.assertRaises(InterruptedError):
            self.run_steps(self.step("access"), self.step("base", crash=True))
        self.run_steps(self.step("access"), self.step("base"))
        self.assertEqual(["access", "base", "base"], self.events)
        self.assertEqual([], self.run_steps(self.step("access"), self.step("base"))["changes"])
        self.ready.remove("access")
        self.run_steps(self.step("access"), self.step("base"))
        self.assertEqual(["access", "base", "base", "access"], self.events)

    def test_unknown_restore_blocks_even_changed_inputs_until_proven(self):
        with self.assertRaises(InterruptedError):
            self.run_steps(self.step("restore", once=True, crash=True))
        for version in ("a", "b"):
            with self.assertRaises(Blocked):
                self.run_steps(self.step("other"), self.step("restore", once=True), version=version)
        self.assertEqual(["restore"], self.events)
        self.ready.add("restore")
        self.run_steps(self.step("restore", once=True), self.step("switch"))
        self.assertEqual(["restore", "switch"], self.events)

    def test_lost_evidence_does_not_repeat_a_completed_restore(self):
        self.run_steps(self.step("restore", once=True))
        self.ready.clear()
        with self.assertRaises(Blocked):
            self.run_steps(self.step("restore", once=True))
        self.assertEqual(["restore"], self.events)
