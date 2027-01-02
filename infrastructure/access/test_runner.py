from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from runner import connection, message, transmit
from access import PEERS
from test_access import keys


def env(**fields):
    src = dict(GITHUB_REPOSITORY="sirkor1/ImageBoard", GITHUB_REF="refs/heads/main",
               GITHUB_SHA="a"*40, GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="1",
               GITHUB_EVENT_NAME="workflow_dispatch", WG_ENDPOINT="203.0.113.1",
               WG_SERVER_PUBLIC_KEY=keys(1)["wireguard"], WIREGUARD_PRIVATE_KEY=keys(2)["wireguard"],
               DEPLOY_SSH_PRIVATE_KEY="example", SSH_HOST_PUBLIC_KEY=keys(1)["ssh"],
               SCOPE="staging", OPERATION="rollback", VERSION="v1.0.0")
    src.update(fields)
    return src


class Runner(unittest.TestCase):
    def test_rollback_pins_failed_run_when_explicit(self):
        self.assertNotIn("failed_run", message(env(FAILED_RUN="")))
        self.assertEqual(message(env(FAILED_RUN="11"))["failed_run"], "11")
        for override in (dict(FAILED_RUN="0"), dict(FAILED_RUN="11", SCOPE="production")):
            with self.assertRaises(ValueError):
                message(env(**override))

    def test_promotion_and_proof_do_not_forward_write_token(self):
        for op in ("promote", "proof", "finalize"):
            with patch.object(Path, "read_bytes", return_value=b"{}"):
                msg = message(env(OPERATION=op, EXPECTED="f"*64, CALLER="create-release", GH_TOKEN="undesired"))
                self.assertNotIn("token", msg)
                self.assertNotIn("undesired", str(msg))
        for legacy in ("deploy", "publish"):
            with self.assertRaises(ValueError):
                message(env(OPERATION=legacy))

    def test_status_only_queries_an_id_without_staging_credentials(self):
        data = message(env(OPERATION="status", QUERY="45", GH_TOKEN="not-sent"))
        self.assertEqual(set(data), {"operation", "target", "query", "run", "sha", "attempt"})
        with self.assertRaises(ValueError):
            message(env(OPERATION="status", QUERY="../45"))
        with self.assertRaises(ValueError):
            message(env(OPERATION="status", QUERY="45", SCOPE="infra-plan"))

    @patch("runner.proof", return_value="offline")
    def test_status_distinguishes_vpn_and_ssh_without_printing_diagnostics(self, _proof):
        for handshake, stderr, reason in ((0, b"timeout", "vpn_unavailable"),
                                           (None, b"no peer", "vpn_unavailable"),
                                           (1, b"Host key verification failed.", "ssh_host_key"),
                                           (1, b"Permission denied (publickey).", "ssh_key_rejected"),
                                           (1, b"Connection refused", "ssh_unavailable")):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as folder:
                calls = []
                def execute(argv, **kwargs):
                    calls.append(argv)
                    if argv[0] == "ssh":
                        self.assertEqual(kwargs["stderr"], subprocess.PIPE)
                        raise subprocess.CalledProcessError(255, argv, stderr=stderr + b" private-marker")
                    if "latest-handshakes" in argv:
                        row = b"" if handshake is None else f"peer\t{handshake}\n".encode()
                        return subprocess.CompletedProcess(argv, 0, row)

                with self.assertRaisesRegex(RuntimeError, "^" + reason + "$"):
                    transmit(env(RUNNER_TEMP=folder, OPERATION="status", QUERY=""), execute)
                self.assertIn("delete", calls[-1])
                self.assertEqual(list(Path(folder).iterdir()), [])

    @patch("runner.proof", return_value="offline")
    def test_empty_status_emits_only_valid_current_state(self, _proof):
        import json
        with tempfile.TemporaryDirectory() as folder:
            summary = Path(folder) / "summary"
            report = dict(run="", operation="status", version="", stage="not_installed", result="connected", next="none")
            def execute(argv, **kwargs):
                if argv[0] == "ssh":
                    data = json.loads(kwargs["input"])
                    self.assertEqual((data["operation"], data["query"], data["target"]), ("status", "", "staging"))
                    return subprocess.CompletedProcess(argv, 0, json.dumps(report).encode())

            cfg = env(RUNNER_TEMP=folder, OPERATION="status", QUERY="", GITHUB_STEP_SUMMARY=summary)
            transmit(cfg, execute)
            original = summary.read_text()
            self.assertIn("not_installed", original)
            for stage in ("private_marker", "published"):
                report["stage"] = stage
                with self.assertRaises(ValueError):
                    transmit(cfg, execute)
                self.assertEqual(summary.read_text(), original)

    @patch("runner.proof")
    def test_invalid_key_fails_before_oidc_without_echoing_input(self, proof):
        for name, value, reason in (("SSH_HOST_PUBLIC_KEY", "ssh-ed25519 invalid\n* private-marker", "ssh_host_key"),
                                    ("DEPLOY_SSH_PRIVATE_KEY", "", "ssh_key_rejected"),
                                    ("WG_SERVER_PUBLIC_KEY", "private-marker", "vpn_key_invalid"),
                                    ("WIREGUARD_PRIVATE_KEY", "", "vpn_key_invalid")):
            with self.subTest(field=name), self.assertRaisesRegex(RuntimeError, "^" + reason + "$"):
                transmit(env(OPERATION="status", QUERY="", **{name: value}))
        proof.assert_not_called()

    def test_denies_fork_pr_branch_and_unknown_profile_before_vpn(self):
        for change in (dict(GITHUB_REPOSITORY="fork/ImageBoard"), dict(GITHUB_REF="refs/heads/dev"),
                       dict(GITHUB_EVENT_NAME="pull_request"), dict(SCOPE="other"),
                       dict(WG_ENDPOINT="example:80")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                connection(env(**change))

    def test_install_only_staging_and_no_github_write_token(self):
        values = env(OPERATION="install", INSTALL_ID="a" * 64, GH_TOKEN="not-forwarded")
        msg = message(values)
        self.assertEqual(msg["request"], values["INSTALL_ID"])
        self.assertEqual(set(msg), {"operation", "target", "run", "sha", "attempt", "request"})
        for scope in ("production", "infra-plan", "infra-apply"):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                message({**values, "SCOPE": scope})

    def test_no_forwarding_of_credentials_or_unrelated_inputs(self):
        msg = message(env(GH_TOKEN="unwanted", PLAN="bad"))
        self.assertEqual(set(msg), {"operation", "target", "run", "sha", "attempt", "version"})
        self.assertEqual(msg["target"], "staging")
        for scope in ("production", "unknown", "infra-plan", "infra-apply"):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                message(env(SCOPE=scope))
        with self.assertRaises(ValueError):
            message(env(OPERATION="infrastructure", TARGET="demo", ACTION="backup",
                        ROLE="database", PLAN="", SCOPE="infra-plan"))

    @patch("runner.proof", return_value="offline")
    def test_ssh_failure_always_cleans_up_only_owned_interface_and_keys(self, _proof):
        for fail in ("ssh", "wg", "add", "none"):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as folder:
                calls = []
                def execute(argv, **kwargs):
                    calls.append(argv)
                    self.assertNotIn("example", " ".join(argv))
                    if argv[0] == "ssh":
                        self.assertIn("StrictHostKeyChecking=yes", argv)
                        self.assertEqual(Path(argv[argv.index("-i")+1]).read_text(), "example\n")
                        self.assertIn("ib_release@10.20.0.1", argv)
                        if fail == "ssh":
                            raise OSError()
                    elif fail in argv:
                        raise OSError()

                if fail == "none":
                    transmit(env(RUNNER_TEMP=folder), execute)
                else:
                    with self.assertRaises(OSError):
                        transmit(env(RUNNER_TEMP=folder), execute)
                self.assertEqual(list(Path(folder).iterdir()), [])
                self.assertEqual("delete" in calls[-1], fail != "add")

    def test_release_only_connects_to_staging(self):
        self.assertEqual(set(PEERS), {"staging"})
        self.assertEqual(connection(env())[:2], ("10.20.0.3", "ib_release"))
