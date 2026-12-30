"""Временный проект Compose. Все команды ограничены одним уникальным проектом."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from images import validate


def wait_http(url, healthy=False, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=3) as response:
                if response.status == 200 and response.url == url and (
                    response.read(64).strip() == b"Healthy" if healthy else b"<html" in response.read(4096)
                ):
                    return
        except OSError:
            pass
        time.sleep(min(1, timeout))
    raise TimeoutError("Не подтверждена готовность API" if healthy else "Недоступна страница входа")


def browser_count(total):
    if total < 2:
        raise ValueError("Нужны два успешных сценария Chromium")


def browser(env, container):
    from reports import count
    tests = Path("tests/EndToEnd").resolve()
    cmd = ["mvn", "-B", "-ntp", "-Dgroups=browser", "-DexcludedGroups=", "clean", "test"]
    if container:
        cmd = ["docker", "run", "--rm", "--network", "container:" + container,
               "-v", f"{tests}:/tests", "-w", "/tests", "-v", "dvp65-maven:/root/.m2",
               "-e", "IMAGEBOARD_WEB_URL=http://127.0.0.1:3000",
               "mcr.microsoft.com/playwright/java:v1.58.0-noble", *cmd]
    else:
        cmd[1:1] = ["-f", str(tests / "pom.xml")]
    subprocess.run(cmd, check=True, env=env, timeout=600)
    report = tests / "target/surefire-reports/TEST-imageboard.tests.e2e.AccountBrowserTest.xml"
    browser_count(count(ET.parse(report).getroot()))


def check(data, repo, in_container=False):
    validate(data, repo)
    project = "candidate-" + secrets.token_hex(8)
    env = dict(os.environ, DB_PASSWORD=secrets.token_hex(24), API_PASSWORD=secrets.token_hex(24))
    for name, image in data["images"].items():
        env[name.upper() + "_IMAGE"] = image
    logs = Path("artifacts/stand") / data["sha"]
    logs.mkdir(parents=True, exist_ok=True)

    def compose(*args, **kwargs):
        return subprocess.run(["docker", "compose", "-p", project, "-f", "infrastructure/release/stand.yml",
                               *args], env=env, check=True, text=True, timeout=360, **kwargs)

    def address(service, port):
        return "http://" + compose("port", service, port, capture_output=True).stdout.strip()

    try:
        compose("up", "-d", "--wait", "--wait-timeout", "60", "db")
        with (logs / "migrator.log").open("w") as log:
            compose("run", "--rm", "-T", "migrator", stdout=log, stderr=subprocess.STDOUT)
        compose("up", "-d", "--no-build", "api", "web")
        wait_http(address("api", "8080") + "/health/ready", healthy=True)
        env["IMAGEBOARD_WEB_URL"] = address("web", "3000")
        wait_http(env["IMAGEBOARD_WEB_URL"] + "/login")
        web = compose("ps", "-q", "web", capture_output=True).stdout.strip()
        browser(env, web if in_container else None)
    finally:
        try:
            with (logs / "services.log").open("w") as log:
                compose("logs", "--no-color", "--tail", "100", stdout=log, stderr=subprocess.STDOUT)
        finally:
            compose("down", "-v", "--remove-orphans", "--timeout", "5")


if __name__ == "__main__":
    check(json.loads(Path(sys.argv[1]).read_text()), sys.argv[2], "--container" in sys.argv[3:])
