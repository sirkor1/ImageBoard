from pathlib import Path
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

    def test_denies_fork_pr_branch_and_unknown_profile_before_vpn(self):
        for change in (dict(GITHUB_REPOSITORY="fork/ImageBoard"), dict(GITHUB_REF="refs/heads/dev"),
                       dict(GITHUB_EVENT_NAME="pull_request"), dict(SCOPE="other"),
                       dict(WG_ENDPOINT="example:80"), dict(SSH_HOST_PUBLIC_KEY="ssh-ed25519 invalid\n* key")):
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
        msg = message(env(OPERATION="infrastructure", TARGET="demo", ACTION="backup",
                          ROLE="database", PLAN="", SCOPE="infra-plan"))
        self.assertEqual(msg["action"], "backup")
        self.assertEqual(msg["operation"], "infrastructure")
        self.assertEqual(msg["target"], "demo")
        self.assertNotIn("token", msg)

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

    def test_distinct_routes(self):
        self.assertEqual(len({connection(env(SCOPE=s))[0] for s in PEERS}), 4)
