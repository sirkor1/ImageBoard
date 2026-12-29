"""Два коммита, одна установленная версия обработчика, без сети и рабочих ключей."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import remote
from schema import read, save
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
        sql = f"CREATE TABLE test_{version}(id int);\n"
        path.write_bytes(sql.encode())
        records = read(self.index) if self.index.exists() else {}
        records["users/" + version] = dict(file=path.name, risk="expand",
                                           hash=hashlib.sha256(sql.encode()).hexdigest())
        save(self.index, records)

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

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
        history = []
        artifacts = {}

        def download(cmd, **kwargs):
            self.assertEqual(cmd[:3], ["gh", "run", "download"])
            for name, body in artifacts.items():
                (Path(cmd[cmd.index("--dir") + 1]) / name).write_bytes(body)

        def migrate(root, image, mode):
            if mode == "release":
                history[:] = list(read(root / "state/attempt.json")["schema"])
            return history.copy()

        def run_info(path):
            return dict(head_sha=sha, head_branch="main", event="workflow_dispatch", run_attempt=1,
                        path=f".github/workflows/{remote.WORKFLOWS[msg['operation']]}.yml",
                        status="in_progress")

        ids = {k: {"id": k} for k in ("api", "web")}
        with patch.object(remote, "ROOT", self.base), \
                patch.object(remote, "INSTALLED", Path("/opt/imageboard") / self.first), \
                patch.object(remote, "authenticate"), patch.object(remote, "check_environment"), \
                patch.object(remote, "public", side_effect=run_info), \
                patch.object(remote, "GitHub") as github, \
                patch.object(remote, "subprocess", wraps=subprocess) as commands, \
                patch("revision.ORIGIN", self.src.as_uri()), \
                patch("revision.PROTOCOL", "file"), \
                patch("deploy.preflight", return_value=ids), patch("deploy.confirm", return_value=ids), \
                patch("deploy.actual", side_effect=lambda *a: live.copy()), \
                patch("deploy.replace", side_effect=lambda _, data: live.update(sha=data["sha"])), \
                patch("schema.migrator", side_effect=migrate), \
                patch("publish.publish", side_effect=lambda api, folder: read(folder / "manifest.json")):
            commands.run.side_effect = download
            for n, sha in enumerate((self.first, self.second), 1):
                version = f"v0.1.{n}"
                schema = json.loads(self.git("show", sha + ":infrastructure/release/migrations.json"))
                data = dict(sample(), sha=sha, version=version, schema=schema,
                            run=f"https://github.com/{remote.REPO}/actions/runs/{n}")
                data["images"] = {k: v.replace("example/", "sirkor1/") for k, v in data["images"].items()}
                artifacts = {"manifest.json": json.dumps(data).encode(), "notes.md": b"release"}
                listing = "".join(f"{hashlib.sha256(raw).hexdigest()}  {name}\n"
                                  for name, raw in artifacts.items())
                msg = dict(sha=sha, run=str(n), attempt="1", operation="deploy", token="test",
                           artifact=f"candidate-{sha}-1", checksum=hashlib.sha256(listing.encode()).hexdigest())
                github.return_value.ref.return_value = sha
                remote.dispatch("staging", msg)
                self.assertEqual(read(root / "state/current.json"), data)
                self.assertEqual(read(root / f"state/published/{version}.json"), data)
                self.assertEqual(read(root / "state/schema.json"), schema)
            self.assertEqual(read(root / "state/previous.json")["sha"], self.first)
            self.assertEqual(live["sha"], self.second)
            msg = dict(operation="rollback", run="3", attempt="1", sha=self.second, version="v0.1.1")
            remote.dispatch("staging", msg)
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
