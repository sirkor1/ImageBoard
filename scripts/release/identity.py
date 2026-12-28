"""Короткоживущее подтверждение конкретной операции защищённым заданием Actions."""
import hashlib
import json

ISSUER = "https://token.actions.githubusercontent.com"


def audience(command):
    fields = {k: v for k, v in command.items() if k not in ("token", "oidc")}
    return "urn:imageboard:" + hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def verify(token, key, scope, command, workflow):
    import jwt

    expected = dict(repository="sirkor1/ImageBoard", repository_id="1511668061",
                    workflow_ref=f"sirkor1/ImageBoard/.github/workflows/{workflow}.yml@refs/heads/main",
                    environment=scope, runner_environment="github-hosted", event_name="workflow_dispatch",
                    run_id=command["run"], run_attempt=command["attempt"], ref="refs/heads/main",
                    sha=command["sha"])
    claims = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER, audience=audience(command),
                        options={"require": ["exp", "iat", "nbf", "aud", "iss"]})
    if any(claims.get(k) != v for k, v in expected.items()):
        raise ValueError("Неверное задание GitHub Actions")


def authenticate(scope, command, workflow):
    import jwt

    token = command["oidc"]
    provider = jwt.PyJWKClient(ISSUER + "/.well-known/jwks")
    key = provider.get_signing_key_from_jwt(token)
    verify(token, key.key, scope, command, workflow)
