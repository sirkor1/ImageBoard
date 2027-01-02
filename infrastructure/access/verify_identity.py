"""Автономная проверка контракта GitHub OIDC с одноразовой парой ключей."""
import sys
import time
import unittest

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, "scripts/release")
from identity import audience, verify


class Identity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.command = dict(run="42", sha="a"*40, attempt="2", node="DB-01",
                            plan="b"*64, operation="grant", target="demo")
        self.claims = dict(workflow_sha="a"*40, environment="infra-apply", run_id="42", run_attempt="2", sha="a"*40,
                           repository="sirkor1/ImageBoard", repository_id="1511668061",
                           runner_environment="github-hosted", event_name="workflow_dispatch",
                           ref="refs/heads/main", workflow_ref="sirkor1/ImageBoard/.github/workflows/"
                           "infrastructure.yml@refs/heads/main", iss="https://token.actions.githubusercontent.com",
                           exp=int(time.time())+120, iat=int(time.time())-1, nbf=int(time.time())-1,
                           job_workflow_ref="sirkor1/ImageBoard/.github/workflows/direct-ansible.yml@refs/heads/main",
                           job_workflow_sha=self.command["sha"], aud=audience(self.command))

    def submit(self, override=None, cmd=None, key=None):
        token = jwt.encode(dict(self.claims, **(override or {})), self.key, algorithm="RS256")
        verify(token, key or self.key.public_key(), "infra-apply", cmd or self.command, "infrastructure")

    def test_require_the_called_workflow_on_the_same_revision(self):
        for op, called, scope in (("observe", "direct-ansible", "infra-plan"),
                                  ("grant", "direct-ansible", "infra-apply"),
                                  ("proof", "publish-release", "staging"),
                                  ("finalize", "publish-release", "staging")):
            msg = dict(self.command, operation=op, node="APP-01")
            ref = "sirkor1/ImageBoard/.github/workflows/"
            valid = dict(self.claims, environment=scope, aud=audience(msg), workflow_sha=msg["sha"],
                         workflow_ref=ref + "create-release.yml@refs/heads/main",
                         job_workflow_ref=ref + called + ".yml@refs/heads/main", job_workflow_sha=msg["sha"])

            def submit(claims):
                token = jwt.encode(claims, self.key, algorithm="RS256")
                verify(token, self.key.public_key(), scope, msg, "create-release")

            submit(valid)
            for name in ("job_workflow_ref", "job_workflow_sha", "workflow_ref", "workflow_sha"):
                with self.subTest(op=op, name=name), self.assertRaises(ValueError):
                    submit(dict(valid, **{name: "other"}))
                with self.assertRaises(ValueError):
                    submit({k: v for k, v in valid.items() if k != name})

    def test_foreign_reusable_workflow_is_not_a_direct_job(self):
        with self.assertRaises(ValueError):
            self.submit(dict(job_workflow_ref="other", job_workflow_sha=self.command["sha"]))

    def test_retired_operation_is_rejected_even_with_matching_claims(self):
        old = dict(self.command, operation="infrastructure")
        with self.assertRaises(ValueError):
            self.submit(dict(aud=audience(old)), old)

    def test_correct_job(self):
        self.submit()

    def test_reject_plan_other_attempt_and_other_workflow(self):
        for change in (dict(environment="infra-plan"), dict(run_attempt="1"), dict(sha="0"*40),
                       dict(event_name="pull_request"), dict(workflow_ref="other"), dict(run_id="1"),
                       dict(ref="refs/heads/dev"), dict(runner_environment="self-hosted"),
                       dict(iss="https://example.org"), dict(exp=1), dict(repository_id="0")):
            with self.subTest(change=change), self.assertRaises((ValueError, jwt.InvalidTokenError)):
                self.submit(change)

    def test_reject_changed_plan_and_foreign_key(self):
        with self.assertRaises(jwt.InvalidTokenError):
            self.submit(cmd=dict(self.command, plan="c"*64))
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with self.assertRaises(jwt.InvalidTokenError):
            self.submit(key=other.public_key())


if __name__ == "__main__":
    unittest.main()
