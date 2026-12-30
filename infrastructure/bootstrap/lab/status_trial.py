"""Испытание установленной команды и OIDC на APP. Все ответы GitHub локальны."""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import threading

from lab import acceptance, actions_trial, registry, signing
from lab.boot import LAB, command
from lab.replacement import connected, profile
from install import inspect
from manifest import APP

PREFIX = "/repos/sirkor1/ImageBoard/"
IP = "192.0.2.254"


@contextmanager
def github(entries):
    class API(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path not in entries:
                self.send_error(404)
                return
            raw = json.dumps(entries[self.path]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    entries[PREFIX + "environments/staging"] = dict(
        can_admins_bypass=False, deployment_branch_policy=dict(custom_branch_policies=True),
        protection_rules=[dict(type="required_reviewers", reviewers=[{}])])
    entries[PREFIX + "environments/staging/deployment-branch-policies"] = dict(
        total_count=1, branch_policies=[dict(type="branch", name="main")])
    cert, key = registry.issue("api.github.com")
    with connected() as nodes:
        encoded = base64.b64encode(cert.read_bytes()).decode()
        inspect(nodes[APP], f"""
grep -q ' api.github.com$' /etc/hosts || echo '{IP} api.github.com' >>/etc/hosts
echo {encoded} | base64 -d >/usr/local/share/ca-certificates/api.crt
update-ca-certificates""", "test_api")
    command("ip", "addr", "add", IP + "/32", "dev", "wan")
    try:
        with ThreadingHTTPServer((IP, 443), API) as server:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            server.socket = ctx.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                yield
            finally:
                server.shutdown()
    finally:
        command("ip", "addr", "del", IP + "/32", "dev", "wan")


def run_record(msg, name):
    return dict(head_sha=msg["sha"], head_branch="main", event="workflow_dispatch",
                path=f".github/workflows/{name}.yml", run_attempt=int(msg["attempt"]), status="in_progress")


def update():
    plan = actions_trial.invoke()
    if plan["changes"]:
        assert [(a["node"], a["service"]) for a in plan["changes"]] == [(APP, "release-files")]
        assert actions_trial.invoke(plan["fingerprint"])["result"] == "verified"
    actions_trial.assert_revoked()


def exercise():
    before = acceptance.snapshot(profile())
    msg = dict(sha="1" * 40, operation="status", run="155", query="166", target="staging", attempt="1")
    with github({PREFIX + "actions/runs/155": run_record(msg, "release-status")}), connected() as nodes:
        for scope in ("infra-plan", "staging"):
            request = dict(msg, oidc=signing.token(msg, workflow="release-status", scope=scope))
            raw = base64.b64encode(json.dumps(request).encode()).decode()
            actual = inspect(nodes[APP], f"""
set +e
echo {raw} | base64 -d | runuser -u ib_release -- env SSH_ORIGINAL_COMMAND=imageboard \
  /opt/imageboard/current/infrastructure/access/entry.sh staging 2>/dev/null
echo "exit=$?" """, "status").strip().splitlines()
            if scope == "infra-plan":
                assert actual == ["exit=11"]
            else:
                assert actual[-1] == "exit=0" and len(actual) == 2, actual[-1]
                result = json.loads(actual[0])
                assert result["run"] == "166" and result["result"] == "unknown"
                assert set(result) == {"operation", "version", "stage", "result", "next", "run"}
    assert before == acceptance.snapshot(profile())
    print("OK статус без изменений на APP DB MON, чужой профиль OIDC отклонён", flush=True)


if __name__ == "__main__":
    assert __debug__ and Path("/.dockerenv").exists() and not Path("/sys/class/net/eth0").exists()
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    update()
    exercise()
