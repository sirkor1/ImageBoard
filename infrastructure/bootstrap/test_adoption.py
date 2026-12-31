"""Принятие существующей установки не восстанавливает журнал Install."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import run
import adoption as adopt
from manifest import APP, DB
from operations import Blocked


class AdoptionTests(unittest.TestCase):
    def setUp(self):
        self.pins = {"server": "server", "operator": "owner"}
        self.peers = {"ib_plan": dict(address="10.20.0.5", wireguard="plan"),
                      "ib_apply": dict(address="10.20.0.6", wireguard="apply")}
        self.known = {"10.20.0.2/32": "owner", "10.20.0.5/32": "plan", "10.20.0.6/32": "apply"}
        self.trust = dict(server="server", active=self.known.copy(), persistent=self.known.copy(),
                          keys={"ib_plan": "registered", "ib_apply": "registered"}, registered=True)
        self.facts = {name: dict(volume=dict(name=name, created="today", owner="a"*32,
                                             resource="resource", number=1)) for name in (APP, DB)}

    def test_unknown_server_peer_operator_or_grant_blocks_write(self):
        for k, v in (("server", "other"), ("active", {**self.known, "10.20.0.3/32": "other"}),
                     ("persistent", dict(self.known, **{"10.20.0.2/32": "other"})),
                     ("keys", {"ib_plan": "unknown", "ib_apply": "registered"})):
            with self.subTest(k=k), self.assertRaisesRegex(Blocked, "adoption_trust"):
                adopt.registration_needed(dict(self.trust, **{k: v}), self.pins, self.peers)
        self.assertFalse(adopt.registration_needed(self.trust, self.pins, self.peers))

    def test_isolated_node_without_default_route_needs_explicit_return_path(self):
        import subprocess
        from unittest.mock import patch
        import adoption_probe
        config = "[Interface]\nPrivateKey = synthetic\n[Peer]\nPublicKey = owner\nAllowedIPs = 10.20.0.2/32\n"
        replies = ["server", "owner 10.20.0.2/32", "server", "[]",
                   subprocess.CalledProcessError(2, "ip"), '[{"dev":"wg0"}]', "10.20.0.6 dev wg0"]
        with patch("adoption_probe.trusted", return_value=config), patch("adoption_probe.output", side_effect=replies):
            self.assertEqual(["10.20.0.5"], adoption_probe.tunnel("wg0")["missing_routes"])

    def test_registration_resumes_after_partial_write(self):
        for dest in ("active", "persistent"):
            row = deepcopy(self.trust)
            del row[dest]["10.20.0.5/32"]
            self.assertTrue(adopt.registration_needed(row, self.pins, self.peers))
        self.assertTrue(adopt.registration_needed(dict(self.trust, registered=False), self.pins, self.peers))

    def test_bound_volume_and_unlabelled_pair(self):
        before = adopt.volumes(self.facts)
        self.facts[APP]["volume"]["resource"] = "rotated-data-protection-key"
        self.assertEqual(adopt.volumes(self.facts), before)
        self.facts[DB]["volume"]["created"] = "tomorrow"
        self.assertNotEqual(adopt.volumes(self.facts), before)
        self.facts[APP]["volume"]["owner"] = ""
        with self.assertRaisesRegex(Blocked, "volume_ownership"):
            adopt.volumes(self.facts)
        self.facts[DB]["volume"]["owner"] = ""
        self.assertEqual(set(adopt.volumes(self.facts)), {APP, DB})

    def test_foreign_compose_project_with_same_service_is_not_the_consumer(self):
        from unittest.mock import patch
        import observe
        row = dict(Config={"Labels": {"com.docker.compose.project": "other-app",
                                      "com.docker.compose.service": "api"}},
                   Mounts=[dict(Name="keys", Destination="/keys", Type="volume", Source="/keys")])
        with patch.multiple(observe, app=True, retry=None, project="demo", create=True), \
                patch.object(observe, "docker", side_effect=AssertionError("foreign_volume")):
            with self.assertRaisesRegex(ValueError, "volume_consumer"):
                observe.volume([row], "keys", "/keys")

    def test_legacy_firewall_only_allows_direct_ssh_after_migration(self):
        import adoption_probe
        drop = 'ip saddr 10.20.0.3-10.20.0.6 drop'
        allow = 'iifname "wg0" ip saddr 10.20.0.5-10.20.0.6 ip daddr 10.20.0.10 tcp dport 22 accept'
        self.assertTrue(adoption_probe.firewall_needed(drop, "wg0", "10.20.0.10"))
        self.assertFalse(adoption_probe.firewall_needed(allow + "\n" + drop, "wg0", "10.20.0.10"))
        with self.assertRaises(ValueError):
            adoption_probe.firewall_needed(drop + "\n" + allow, "wg0", "10.20.0.10")

    def test_registration_rejects_residual_job_and_requires_effective_rights(self):
        import adoption_probe
        from unittest.mock import patch
        with patch("adoption_probe.Path.exists", return_value=True), self.assertRaises(ValueError):
            adoption_probe.job_ready()
        with patch("adoption_probe.Path.exists", return_value=False), \
                patch("adoption_probe.pwd.getpwnam", side_effect=KeyError):
            self.assertFalse(adoption_probe.job_ready())

    def test_pinned_input_change_invalidates_approval(self):
        from reconcile import profile_revision
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            before = profile_revision(state, {})
            for file in (root / "adoption.yml", state / "adoption.json", state / "actions.json"):
                file.write_text("changed")
                actual = profile_revision(state, {})
                self.assertNotEqual(actual, before)
                before = actual

    def test_receipt_conflict_and_symlink_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "adoption.json"
            self.assertIsNone(adopt.read(path))
            path.symlink_to(root / "absent")
            with self.assertRaises(Blocked):
                adopt.read(path)
            path.unlink()
            path.write_text("{}")
            with self.assertRaises(Blocked):
                adopt.check_binding(adopt.read(path), {"volumes": {}, "trust": "id"})
