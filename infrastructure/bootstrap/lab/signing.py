"""Лабораторный эмитент GitHub OIDC. Ключ живёт только внутри изолированной сети."""
import base64
import json
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from lab.boot import LAB


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(message, *, scope="staging", workflow="create-release", job=None):
    from identity import audience, ISSUER, credential_scope
    key = serialization.load_pem_private_key((LAB / "issuer").read_bytes(), password=None)
    now = int(time.time())
    claims = dict(repository="sirkor1/ImageBoard", repository_id="1511668061",
                  workflow_ref=f"sirkor1/ImageBoard/.github/workflows/{workflow}.yml@refs/heads/main",
                  environment=credential_scope(scope, message, workflow), runner_environment="github-hosted", event_name="workflow_dispatch",
                  run_id=message["run"], run_attempt=message["attempt"], ref="refs/heads/main", sha=message["sha"],
                  iat=now - 60, nbf=now - 60, exp=now + 600, aud=audience(message), iss=ISSUER)
    claims["workflow_sha"] = message["sha"]
    called = None
    if scope in ("infra-plan", "infra-apply") and "node" in message:
        called = "direct-ansible"
    elif workflow == "create-release" and message.get("operation") in ("proof", "finalize"):
        called = "publish-release"
    called = job or called
    if called:
        claims.update(job_workflow_ref=f"sirkor1/ImageBoard/.github/workflows/{called}.yml@refs/heads/main",
                      job_workflow_sha=message["sha"])
    signing = encode(b'{"alg":"RS256","kid":"lab"}') + "." + encode(json.dumps(claims).encode())
    signature = key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
    return signing + "." + encode(signature)
