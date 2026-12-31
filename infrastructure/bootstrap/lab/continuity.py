"""Внешний HTTPS-клиент для изолированных ВМ. Без повторов и передачи cookies в отчёт."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
from itertools import groupby
import json
import math
import os
from pathlib import Path
import re
import secrets
import ssl
import threading
import time
from urllib.parse import urlencode

PERIOD = {"feed": 1, "session": 5, "asset": 5, "cursor": 5, "post": 15}
BASELINE = 30
WATCH = 15
LIMIT = 12
P95 = 5
DOMAIN = "lab.invalid"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_cursor(items, expected):
    require([item["id"] for item in items] == [expected], "cursor_changed")


def audit(expected, rows):
    require(bool(expected) and len(set(expected.values())) == len(expected)
            and Counter(expected.items()) == Counter(rows), "posts_mismatch")


def summary(rows, a, b, duration):
    require(duration >= BASELINE + 2 * WATCH and a != b, "short_trial")
    counts = Counter(r[1] for r in rows)
    require(all(counts[k] >= math.floor(duration / step) for k, step in PERIOD.items()), "missed_requests")
    require(all((rev in (a, b) and slot in ("primary", "temporary") or kind == "asset")
                and 0 <= elapsed <= LIMIT for _, kind, rev, slot, elapsed in rows), "invalid_response")
    feed = sorted(r for r in rows if r[1] == "feed")
    versions = [key for key, _ in groupby(r[2] for r in feed)]
    require(versions == [a, b, a], "version_sequence")
    slots = [key for key, _ in groupby((r[2], r[3]) for r in feed)]
    require(slots == [(a, "primary"), (b, "temporary"), (b, "primary"),
                      (a, "temporary"), (a, "primary")], "slot_sequence")
    gap = max(right[0] - left[0] for left, right in zip(feed, feed[1:]))
    require(gap <= LIMIT and feed[0][0] <= LIMIT and duration - feed[-1][0] <= LIMIT, "gap")
    replies = sorted(r[0] + r[4] for r in feed)
    reply_gap = max(right - left for left, right in zip([0, *replies], replies))
    require(reply_gap <= LIMIT, "reply_gap")
    times = sorted(r[4] for r in rows)
    p95 = times[math.ceil(.95 * len(times)) - 1]
    require(p95 <= P95, "latency")
    return dict(durationSeconds=round(duration, 2), requests=len(rows), operations=dict(counts),
                versions=versions, routes=slots, errors=0, maxGapSeconds=round(gap, 3),
                maxReplyGapSeconds=round(reply_gap, 3),
                p95Ms=round(1000 * p95), p99Ms=round(1000 * times[math.ceil(.99 * len(times)) - 1]),
                maxMs=round(1000 * times[-1]))


class Load:
    def __init__(self, probe, cert):
        require(probe["domain"] == DOMAIN, "lab_only")
        self.probe = probe
        self.tls = ssl.create_default_context(cafile=str(cert))
        self.prefix = "lab_" + secrets.token_hex(8) + "_"
        self.expected = {}
        self.rows = []
        self.errors = Counter()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.cursor_path = "/api/feed/fresh?" + urlencode(dict(limit=1, cursor=probe["cursor"]))
        original, = json.loads(self.request(self.cursor_path)[0])["items"]
        self.cursor_post = original["id"]
        html = self.request("/login")[0]
        self.assets = {}
        for path in dict.fromkeys(re.findall(rb'(?:src|href)="(/_next/static/[^"]+\.js[^"]*)"', html)):
            key = path.decode("ascii")
            self.assets[key] = hashlib.sha256(self.request(key)[0]).digest()
        require(bool(self.assets), "no_assets")

    def request(self, path, body=None):
        headers = {"Origin": "https://" + DOMAIN, "Content-Type": "application/json"}
        if path.startswith("/api/"):
            headers["Cookie"] = "ImageBoard.Session=" + self.probe["cookie"]
        conn = http.client.HTTPSConnection(DOMAIN, context=self.tls, timeout=LIMIT)
        try:
            conn.request("GET" if body is None else "POST", path,
                         body=None if body is None else json.dumps(body).encode(), headers=headers)
            response = conn.getresponse()
            content = response.read()
            require(response.status in (200, 201) and content, "http_" + str(response.status))
            return content, response.getheader("X-ImageBoard-Revision"), response.getheader("X-ImageBoard-Slot")
        finally:
            conn.close()

    def sample(self, kind, tick):
        started = time.monotonic() - self.origin
        try:
            if kind == "asset":
                path = list(self.assets)[(tick // PERIOD[kind]) % len(self.assets)]
                raw, revision, slot = self.request(path)
                require(self.assets[path] == hashlib.sha256(raw).digest(), "asset_changed")
            elif kind == "post":
                marker = self.prefix + str(tick)
                raw, revision, slot = self.request("/api/posts", dict(communityId=None, text=marker))
                post = json.loads(raw)["id"]
                require(bool(post), "empty_id")
                with self.lock:
                    self.expected[marker] = post
            elif kind == "session":
                raw, revision, slot = self.request("/api/identity/session")
                require(json.loads(raw)["userId"] == self.probe["user"], "session_changed")
            else:
                path = self.cursor_path if kind == "cursor" else "/api/feed/fresh?limit=1"
                raw, revision, slot = self.request(path)
                items = json.loads(raw)["items"]
                require(bool(items), "empty_feed")
                if kind == "cursor":
                    check_cursor(items, self.cursor_post)
            elapsed = time.monotonic() - self.origin - started
            with self.lock:
                self.rows.append((started, kind, revision, slot, elapsed))
        except Exception as error:
            reason = str(error) if type(error) is ValueError and re.fullmatch(r"[a-z0-9_]+", str(error)) else type(error).__name__
            with self.lock:
                self.errors[(kind, reason)] += 1

    def send(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            tick = 0
            while not self.stop.wait(max(0, self.origin + tick - time.monotonic())):
                for kind, step in PERIOD.items():
                    if tick % step == 0:
                        pool.submit(self.sample, kind, tick)
                tick += 1
                if tick % 60 == 0:
                    with self.lock:
                        print("HTTPS", tick, len(self.rows), "errors", sum(self.errors.values()), flush=True)

    def verify_posts(self):
        found = []
        query = dict(limit=20)
        for _ in range(100):
            page = json.loads(self.request("/api/feed/fresh?" + urlencode(query))[0])
            found.extend((row["preview"], row["id"]) for row in page["items"]
                         if row["preview"].startswith(self.prefix))
            if not page["nextCursor"]:
                audit(self.expected, found)
                return
            query["cursor"] = page["nextCursor"]
        raise ValueError("unverified_tail")

    def measure(self, a, b, release, rollback):
        print(json.dumps(dict(profile=PERIOD, baseline=BASELINE, watch=WATCH, p95=P95, limit=LIMIT)), flush=True)
        self.origin = time.monotonic()
        client = threading.Thread(target=self.send)
        client.start()
        try:
            time.sleep(BASELINE)
            with self.lock:
                baseline = list(self.rows)
                require(not self.errors and all(any(r[1] == k for r in baseline) for k in PERIOD)
                        and all(r[1] == "asset" or r[2:4] == (a, "primary") for r in baseline), "baseline")
            print("OK baseline", len(baseline), flush=True)
            release()
            time.sleep(WATCH)
            start = time.monotonic()
            rollback()
            elapsed = time.monotonic() - start
            time.sleep(WATCH)
        finally:
            duration = time.monotonic() - self.origin
            self.stop.set()
            client.join()
            for kind in PERIOD:
                calls = [(round(r[0], 1), r[3], round(r[-1], 3)) for r in self.rows if r[1] == kind]
                print(kind, len(calls), "slowest", sorted(calls, key=lambda x:x[2])[-4:], flush=True)
            if self.errors:
                print("Ошибки", sorted(self.errors.items()), flush=True)
        require(not self.errors, "request_failures")
        report = summary(self.rows, a, b, duration)
        self.verify_posts()
        return dict(report, rollbackSeconds=round(elapsed, 2), baselineRequests=len(baseline),
                    baselineErrors=0, confirmed=len(self.expected), missing=0, duplicates=0, assets=len(self.assets))


def resources(app, db):
    from install import inspect
    memory, disk, cpus = map(int, inspect(app, r"""
awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo
df -Pm /var/lib/docker | awk 'NR==2{print $4}'
nproc
""", "headroom").split())
    available = int(inspect(db, """docker exec -u postgres ib-demo-db-database-1 psql -XAtq -d imageboard_demo -c "
SELECT current_setting('max_connections')::int - current_setting('superuser_reserved_connections')::int
 - current_setting('reserved_connections',true)::int - count(*) FROM pg_stat_activity WHERE backend_type='client backend'" """,
                            "connections"))
    return dict(memoryMiB=memory, diskMiB=disk, cpus=cpus, freeConnections=available)


def interactive(nodes):
    from install import inspect
    return {name: inspect(node, "last -w | awk '$2 ~ /^pts\\// {n++} END{print n+0}'", "interactive")
            for name, node in nodes.items()}


def exercise(probe, *, initial=False, version="v1.2.7", run=1841):
    from lab import release_trial as trial, status_trial
    from lab.boot import LAB
    from lab.replacement import connected
    from manifest import APP, DB
    import recovery

    entries = {}
    with status_trial.github(entries), connected() as nodes:
        app, db = nodes[APP], nodes[DB]
        a, b = trial.source(app)
        with trial.mirrors(app, [a, b]) as refs, trial.staging(app) as ssh:
            if initial:
                trial.release(ssh, nodes, entries, "v1.2.4", "v1.2.3", 1840, a, b, refs[a])
            from install import inspect
            current = json.loads(inspect(app, "cat /srv/imageboard/staging/state/current.json", "current"))
            if current["sha"] == b:
                a, b = b, a
            require(current["sha"] == a, "unknown_baseline")
            load = Load(probe, LAB / "lab.invalid.crt")
            before = recovery.dump_attempt(db, None)
            sessions = interactive(nodes)
            samples = [resources(app, db)]

            def release():
                trial.release(ssh, nodes, entries, version, current["version"], run, b, b, refs[b])
                samples.append(resources(app, db))

            def rollback():
                trial.invoke(ssh, entries, "rollback", run+1, b, workflow="rollback", version=current["version"])

            report = load.measure(a, b, release, rollback)
            samples.append(resources(app, db))
            recovery.check_probe(DOMAIN, probe)
            require(recovery.dump_attempt(db, before) == before, "extra_dump")
            require(sessions == interactive(nodes), "operator_session")
            report.update(extraDumps=0, interactiveSessions=0,
                          headroom={k:min(r[k] for r in samples) for k in samples[0]})
            print(json.dumps(report, sort_keys=True), flush=True)
            return report


def failures(probe):
    import base64
    from lab import preview_trial as preview, release_trial as trial, schema_trial, status_trial
    from lab.replacement import connected
    from manifest import APP, DB
    from install import inspect
    import recovery
    from schema import digest

    entries = {}
    with status_trial.github(entries), connected() as nodes:
        app, db = nodes[APP], nodes[DB]
        before = recovery.dump_attempt(db, None)
        sessions = interactive(nodes)
        original = trial.snapshot(nodes)
        a, b = trial.source(app)
        with trial.mirrors(app, [a, b]) as refs:
            candidate = trial.candidate(entries, "v1.2.8", "v1.2.7", 1843, b, b, refs[b])["manifest"]
            preview.interrupt(nodes, candidate, probe)
            recovery.check_probe(DOMAIN, probe)
            preview.fail_temporary(nodes, candidate, probe)
        require(original == trial.snapshot(nodes), "unexpected_restarts")
        # Две независимые истории SQL в /run одноразового APP. Сохраняем исходную историю.
        inspect(app, "test ! -e /run/lab-base && mv /run/lab-git /run/lab-base", "save_fixture")
        try:
            (sha, control), catalog = schema_trial.fixture(app)
            layers = {sha: (schema_trial.FILE, schema_trial.SQL), control: (schema_trial.FILE, schema_trial.ADDITION)}
            with trial.mirrors(app, [sha, control], sql=layers) as refs, trial.staging(app) as ssh:
                plan = trial.candidate(entries, "v1.2.9", "v1.2.7", 1844, sha, control, refs[sha], catalog)
                permit = status_trial.permit(entries, dict(sha=control, run="1844", attempt="1",
                                                           candidate=digest(plan)), "7"*64)
                trial.invoke(ssh, entries, "promote", 1844, control, expected=18, checksum=digest(plan), permit=permit,
                             plan=base64.b64encode(json.dumps(plan).encode()).decode())
                inspect(app, "cd /srv/imageboard/staging && test ! -e switch.json && "
                        "test ! -e state/schema-request.json && test ! -e state/pending-release.json", "no_hold")
        finally:
            inspect(app, "if test -e /run/lab-git; then mv /run/lab-git /run/lab-incompatible; fi; "
                    "mv /run/lab-base /run/lab-git", "restore_fixture")
        require(original == trial.snapshot(nodes), "unexpected_sql_change")
        require(sessions == interactive(nodes) and recovery.dump_attempt(db, before) == before, "extra_operation")
        recovery.check_probe(DOMAIN, probe)
        print("OK несовместимый SQL отклонён до применения, история, сеанс и контейнеры сохранены", flush=True)


def main():
    import yaml
    from lab import acceptance, actions_trial, status_trial
    from lab.boot import LAB, PROFILE
    from lab.replacement import seed
    from lab.restore import OWNER
    import recovery

    require(__debug__ and Path("/.dockerenv").is_file() and not Path("/sys/class/net/eth0").exists(), "isolated_lab")
    acceptance.main(OWNER, app_cpus=4)
    os.environ["SSL_CERT_FILE"] = str(LAB / "lab.invalid.crt")
    actions_trial.issuer()
    path = PROFILE / "install.yml"
    path.write_text(yaml.safe_dump(dict(yaml.safe_load(path.read_text()), enable_releases=True)))
    require(actions_trial.operator("register")["result"] == "verified", "register")
    status_trial.update()
    seed()
    probe = recovery.login_probe(DOMAIN, yaml.safe_load((PROFILE / "continuity.yml").read_text()))
    exercise(probe, initial=True)
    failures(probe)


if __name__ == "__main__":
    main()
