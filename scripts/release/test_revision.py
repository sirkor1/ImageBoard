"""Два коммита, одна установленная версия обработчика, без сети и рабочих ключей."""
import base64
from datetime import datetime, timezone
import hashlib
import io
import time
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import identity
import remote
from schema import digest, read, save
from test_images import sample


@unittest.skipUnless(shutil.which("git"), "Нужен Git для создания двух настоящих коммитов")
class Revision(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src = self.base / "source"
        self.src.mkdir()
        self.git("init", "--quiet")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")
        self.index = self.src / "infrastructure/release/migrations.json"
        self.index.parent.mkdir(parents=True)
        self.sql = self.src / "src/Modules/Users/Persistence/Migrations"
        self.sql.mkdir(parents=True)
        self.add_sql("1")
        self.first = self.commit()
        self.add_sql("2")
        # Чужие скрипты не должны стать обработчиком второго выпуска.
        fake = self.src / "scripts/release/remote.py"
        fake.parent.mkdir(parents=True)
        fake.write_text("raise RuntimeError('not the handler')")
        self.second = self.commit()

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
            cwd=self.src, text=True, timeout=15).strip()

    def add_sql(self, version):
        path = self.sql / f"{version}_new.sql"
        sql = f"-- +goose Up\nCREATE TABLE users.test_{version}(id int);\n"
        path.write_bytes(sql.encode())
        records = read(self.index) if self.index.exists() else {}
        records["users/" + version] = dict(file=path.name, risk="expand",
                                           online=dict(read="both", write="both", retry="reconcile"),
                                           hash=hashlib.sha256(sql.encode()).hexdigest())
        save(self.index, records)

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_select_a_after_push_b_and_recheck_after_approval(self):
        import io
        from zipfile import ZipFile
        import promote
        from test_build_record import fixture
        from build_record import make_record
        from schema import digest

        self.git("tag", "v0.1.1", self.first)
        self.git("commit", "--allow-empty", "-qm", "DVP-158 control")
        control = self.git("rev-parse", "HEAD")
        run, images, receipts = fixture()
        run["head_sha"] = images["sha"] = self.second
        receipts = [v.replace("a"*40, self.second) for v in receipts]
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.src)
        record = make_record(run, images, receipts)
        blobs, items = {}, []

        def artifact(key, name, filename, data):
            stream = io.BytesIO()
            with ZipFile(stream, "w") as archive:
                archive.writestr(filename, json.dumps(data))
            blobs[key] = stream.getvalue()
            return dict(name=name, id=key, expired=False, size_in_bytes=len(blobs[key]), expires_at="later",
                        workflow_run=dict(id=11 if key == 41 else 71, head_sha=self.second),
                        digest="sha256:" + hashlib.sha256(blobs[key]).hexdigest())

        items.append(artifact(41, "build-" + self.second + "-1", "build.json", record))
        for name in ("stand-" + self.second, "dotnet-results", "web-results", "java-http-results"):
            items.append(dict(name=name + "-1", expired=False, size_in_bytes=13, expires_at="later",
                              workflow_run=dict(id=11, head_sha=self.second), digest="sha256:" + "a"*64))
        base = dict(tag_name="v0.1.1", draft=False, prerelease=False, published_at="2026")
        routes = {"actions/runs/11/attempts/1": run, "releases/latest": base,
                  "actions/runs/11/artifacts?per_page=100": dict(total_count=5, artifacts=items)}
        api = promote.GitHub("sirkor1/ImageBoard", "test")
        env = dict(GITHUB_SHA=control, GITHUB_RUN_ID="71", GITHUB_OUTPUT="out", GITHUB_STEP_SUMMARY="summary",
                   NOTE="", BUILD_RUN="11", BUILD_ATTEMPT="1", LEVEL="patch")
        with patch.object(api, "request", side_effect=routes.__getitem__), \
                patch.object(promote, "download", side_effect=blobs.__getitem__):
            blocked = dict(record["schema"])
            blocked["users/2"] = dict(blocked["users/2"], risk="breaking")
            with patch.object(promote, "select", return_value=(dict(record, schema=blocked), items[0], "later")), \
                    patch.object(promote, "read_catalog", side_effect=[blocked, {"users/1": blocked["users/1"]}]):
                with self.assertRaisesRegex(ValueError, "обслуживан"):
                    promote.plan(api, env)
                self.assertFalse(Path("plan.json").exists())
            promote.plan(api, env)
            plan = read(Path("plan.json"))
            self.assertEqual((plan["manifest"]["sha"], plan["manifest"]["control"]), (self.second, control))
            self.assertNotIn("DVP-158 control", plan["notes"])
            routes["actions/artifacts/42"] = artifact(42, "plan-1", "plan.json", plan)
            env.update(EXPECTED=digest(plan), PLAN_ID="42")
            self.assertEqual(promote.approved(api, env), plan)
            with patch.object(promote, "read_catalog", return_value=blocked), self.assertRaises(ValueError):
                promote.approved(api, env)
            items[2]["expired"] = True
            with self.assertRaises(ValueError):
                promote.approved(api, env)
            items[2]["expired"] = False
            base["tag_name"] = "v0.1.2"
            with self.assertRaisesRegex(ValueError, "База"):
                promote.reserve(api, promote.approved(api, env)["manifest"], env["EXPECTED"], resume_only=True)

    def test_two_releases_on_one_installation(self):
        root = self.base / "staging"
        (root / "state").mkdir(parents=True)
        (root / "environment.lock").touch()
        installed = self.base / self.first
        self.git("clone", "--quiet", "--no-checkout", str(self.src), str(installed))
        self.git("-C", str(installed), "checkout", "--quiet", "--detach", self.first)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(installed)
        live = {}
        initial = json.loads(self.git("show", self.first + ":infrastructure/release/migrations.json"))
        save(root / "state/schema.json", initial)
        history = list(initial)
        now = int(time.time())
        approved_at = datetime.fromtimestamp(now, timezone.utc).isoformat()

        def jobs(url, **kwargs):
            self.assertIn(f"/actions/runs/{msg['run']}/jobs?", url)
            job = dict(id=9, run_id=int(msg["run"]), run_attempt=1, name=decision,
                       conclusion="success", head_sha=sha, completed_at=approved_at)
            return io.BytesIO(json.dumps(dict(total_count=1, jobs=[job])).encode())

        def dispatch(**fields):
            nonlocal msg
            msg = dict(sha=sha, run=str(n), attempt="1", oidc="test", target="staging", **fields)
            stream = io.BytesIO(json.dumps(msg).encode())
            return remote.dispatch("staging", remote.parse("staging", "imageboard", stream))

        def migrate(root, image, mode):
            if mode == "plan":
                target = read(root / "state/attempt.json")["schema"]
                return dict(applied=history.copy(), pending=[k for k in target if k not in history])
            if mode == "release":
                history[:] = list(read(root / "state/attempt.json")["schema"])
            return history.copy()

        def run_info(path):
            if path == f"actions/runs/{msg['run']}":
                return dict(id=int(msg["run"]), head_sha=sha, head_branch="main", event="workflow_dispatch",
                            run_attempt=1, path=f".github/workflows/{remote.workflow(msg)}.yml", status="in_progress")
            if path == f"actions/runs/{n+10}/attempts/1":
                return dict(id=n+10, run_attempt=1, event="push", head_branch="main", head_sha=sha,
                            head_repository=dict(id=1511668061), path=".github/workflows/build-candidate.yml",
                            status="completed", conclusion="success")
            if path in ("git/ref/heads/" + remote.PREFIX + version, "git/ref/tags/" + version):
                return dict(object=dict(sha=sha))
            if path == "releases/latest":
                return dict(tag_name=data["previousRelease"])
            if path == "releases/tags/" + version:
                return dict(draft=False, prerelease=False, tag_name=version, assets=assets)
            self.fail(path)

        msg = None
        ids = {k: {"id": k} for k in ("api", "web")}
        with patch.object(remote, "ROOT", self.base), \
                patch.object(remote, "INSTALLED", Path("/opt/imageboard") / self.first), \
                patch.dict("sys.modules", jwt=Mock()), patch("identity.verify"), \
                patch("identity.urlopen", side_effect=jobs), \
                patch.object(remote, "public", side_effect=run_info), \
                patch("revision.ORIGIN", self.src.as_uri()), \
                patch("revision.PROTOCOL", "file"), \
                patch("deploy.verify"), patch("deploy.preflight", return_value=ids), patch("deploy.confirm", return_value=ids), \
                patch("deploy.actual", side_effect=lambda *a: live.copy()), \
                patch("deploy.replace", side_effect=lambda _, data: live.update(sha=data["sha"])), \
                patch("schema.migrator", side_effect=migrate):
            for n, sha in enumerate((self.first, self.second), 1):
                version = f"v0.1.{n}"
                schema = json.loads(self.git("show", sha + ":infrastructure/release/migrations.json"))
                data = dict(sample(), sha=sha, version=version, schema=schema, control=sha, delivery=self.first,
                            previousRelease=f"v0.1.{n-1}", build=dict(id=n+10, attempt=1, artifact=n+30, migratorPlan=1),
                            run=f"https://github.com/{remote.REPO}/actions/runs/{n}")
                data["images"] = {k: v.replace("example/", "sirkor1/") for k, v in data["images"].items()}
                plan = dict(manifest=data, notes="release")
                permit = dict(permit=f"{now+7200}:" + "f"*64, checksum=digest(plan))
                decision = "release-approved-" + identity.combined(digest(plan), "f"*64)
                encoded = base64.b64encode(json.dumps(plan).encode()).decode()
                with self.assertRaisesRegex(ValueError, "план"):
                    changed = base64.b64encode(json.dumps(dict(plan, notes="edited")).encode()).decode()
                    dispatch(operation="promote", plan=changed, **permit)
                dispatch(operation="promote", plan=encoded, **permit)
                receipt = dict(permit, caller="create-release", version=version)
                report = dispatch(operation="proof", **receipt)
                self.assertEqual(report["manifest"], data)
                self.assertEqual(report["proof"]["plan"], digest(plan))
                assets = [dict(name=name, digest="sha256:" + hashlib.sha256(json.dumps(value, indent=2).encode()).hexdigest())
                          for name, value in (("manifest.json", data), ("verification.json", report["proof"]))]
                dispatch(operation="finalize", **receipt)
                self.assertEqual(read(root / "state/current.json"), data)
                self.assertEqual(read(root / f"state/published/{version}.json"), data)
                self.assertEqual(read(root / "state/schema.json"), schema)
            self.assertEqual(read(root / "state/previous.json")["sha"], self.first)
            self.assertEqual(live["sha"], self.second)
            n = 3
            decision = "rollback-approved-v0.1.1-0"
            dispatch(operation="rollback", version="v0.1.1")
            self.assertEqual(live["sha"], self.first)
            self.assertEqual(read(root / "state/current.json")["sha"], self.first)
            self.assertEqual(read(root / "state/schema.json"), schema)
            self.assertEqual(self.git("-C", str(installed), "rev-parse", "HEAD"), self.first)

    def test_reject_modified_sql_and_symlink(self):
        from revision import checked_catalog
        with patch("revision.ORIGIN", self.src.as_uri()), patch("revision.PROTOCOL", "file"):
            path = self.sql / "2_new.sql"
            path.write_bytes(b"CREATE TABLE unexpected(id int);")
            with self.assertRaisesRegex(ValueError, "SQL"):
                checked_catalog(self.commit())
            obj = self.git("hash-object", "-w", str(path))
            self.git("update-index", "--add", "--cacheinfo", "120000," + obj + "," +
                     path.relative_to(self.src).as_posix())
            self.git("commit", "-qm", "link")
            with self.assertRaisesRegex(ValueError, "обычный файл"):
                checked_catalog(self.git("rev-parse", "HEAD"))

    def test_reject_wrong_or_missing_commit(self):
        from revision import checked_catalog
        with patch("revision.ORIGIN", self.src.as_uri()), patch("revision.PROTOCOL", "file"):
            with self.assertRaises(ValueError):
                checked_catalog("main")
            with self.assertRaises(subprocess.CalledProcessError):
                checked_catalog("a" * 40)

    def test_refuse_wrong_fetch_head_before_reading_any_blob(self):
        from revision import checked_catalog
        with patch("revision.git", side_effect=[b"", b"", self.second.encode()]), \
                patch("revision.read_catalog") as read_catalog:
            with self.assertRaisesRegex(ValueError, "другой коммит"):
                checked_catalog(self.first)
            read_catalog.assert_not_called()
