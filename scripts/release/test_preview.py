"""Бюджет пары, защита тома и повтор после потери связи."""
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import json

import preview


class Preview(unittest.TestCase):
    def test_first_update_requires_exact_published_pair_and_unchanged_schema(self):
        import deploy
        from schema import save, read
        with tempfile.TemporaryDirectory() as tmp, patch.object(preview, "ROOT", Path(tmp)):
            root = Path(tmp)
            state = root / "state"
            (state / "published").mkdir(parents=True)
            old = dict(version="v0.1.1", sha="b36c7fdcc9531d2598a163c6c7f54c5d0205b62b",
                       run="https://github.com/sirkor1/ImageBoard/actions/runs/52500291562",
                       schema={"initial": {}}, images=dict(api="api", web="web"))
            new = dict(version="v0.1.2", previousRelease=old["version"], schema=old["schema"],
                       images=dict(api="next-api", web="next-web", migrator="migrator"), run="next")
            save(state / "schema.json", old["schema"])
            save(state / "current.json", old)
            with patch.object(preview, "capacity", return_value="runtime"):
                with self.assertRaises(ValueError):
                    preview.admit(root, new, "a"*64)
                save(state / "published/v0.1.1.json", old)
                preview.admit(root, new, "a"*64)
                for change in (dict(schema={"new": {}}), dict(previousRelease="v0.0.1"), dict(version="v0.1.3")):
                    with self.assertRaises(ValueError):
                        preview.admit(root, dict(new, **change), "a"*64)
                save(state / "current.json", dict(old, sha="0"*40))
                with self.assertRaises(ValueError):
                    preview.admit(root, new, "a"*64)
            save(state / "current.json", old)
            pair = [old]

            def validate(_, data, ids, **kwargs):
                self.assertEqual(pair[-1], data)
                if data == new:
                    raise TimeoutError("new pair")
                return {"api": "healthy"}

            image = dict(Id="checked", Config=dict(Labels={"io.imageboard.preview": "1", "io.imageboard.switch": "1"}))
            with patch.object(preview, "inspect", return_value=image), patch.object(preview, "consumers"), \
                    patch.object(deploy, "compose"), patch.object(deploy, "confirm", side_effect=validate) as confirm, \
                    patch.object(deploy, "preflight", return_value={"api": "checked"}), patch.object(deploy, "actual"), \
                    patch.object(deploy, "record_event"), patch.object(preview, "ensure"), \
                    patch.object(deploy, "replace", side_effect=lambda _, data: pair.append(data)), \
                    patch("schema.release_plan", return_value=(old["schema"], ["pending"])) as plan, \
                    patch("traffic.switch", side_effect=AssertionError("parallel pair")):
                with self.assertRaisesRegex(ValueError, "first_update_preflight"):
                    deploy.deploy(root, new, "registry", reviewed_schema=new["schema"])
                self.assertEqual(pair, [old])
                plan.return_value = old["schema"], []
                with self.assertRaisesRegex(TimeoutError, "new pair"):
                    deploy.deploy(root, new, "registry", reviewed_schema=new["schema"])
                self.assertEqual(pair, [old, new, old])
                self.assertEqual(read(state / "current.json"), old)
                confirm.side_effect = None
                confirm.return_value = {"api": "healthy"}
                event = deploy.deploy(root, new, "registry", reviewed_schema=new["schema"])
                self.assertEqual(event["result"], "verified")
                self.assertEqual(read(state / "current.json"), new)
                self.assertEqual(read(state / "previous.json"), old)

    def test_serving_cpu_quota_preserves_reserve_for_web_and_primary(self):
        for count in (1, 2, 3, 4, 8):
            self.assertEqual(preview.api_cpus(False, count), "0.75")
            self.assertEqual(preview.api_cpus(True, count), "2.0" if count >= 4 else "0.75")

    def test_capacity_includes_both_pools_and_reserve(self):
        facts = dict(memory=1800, cpu=2, disk=4096, pool=24, slots=56)
        self.assertEqual(preview.budget(**facts), "ok")
        for field, value, reason in [("memory", 510, "memory"), ("cpu", 1, "cpu"),
                                     ("disk", 200, "disk"), ("pool", 100, "connections"),
                                     ("slots", 55, "connections")]:
            self.assertEqual(preview.budget(**{**facts,field:value}), reason)

    def test_capacity_refusal_before_first_write(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(preview, "capacity", return_value="disk"), \
                patch.object(preview, "docker") as command:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "capacity_disk"):
                preview.start(root, {}, {})
            command.assert_not_called()
            self.assertEqual(list(root.iterdir()), [])

    def test_resume_releases_own_resources_before_new_budget_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root/"state"
            state.mkdir()
            data = dict(sha="1"*40, images={"api":"a","web":"b"}, version="v1.2.4", run="same")
            request = dict(plan="b"*64, version=data["version"], run=data["run"])
            (state/"pending-release.json").write_text(json.dumps(request))
            (root/"preview.json").write_text(json.dumps(preview.record(data)))
            with patch.object(preview, "stop") as stop, patch.object(preview, "ensure") as ensure:
                with self.assertRaisesRegex(ValueError, "preview_conflict"):
                    preview.admit(root, data, "c"*64)
                stop.assert_not_called()
                preview.admit(root, data, request["plan"])
                stop.assert_called_once()
                ensure.assert_called_once()

    def test_recover_verified_release_after_switch_interruption(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(preview, "ensure") as ensure:
            root = Path(tmp)
            (root/"state").mkdir()
            data = dict(sha="1"*40, images={"api":"a","web":"b"}, version="v1.2.4", run="same")
            request = dict(plan="b"*64, version=data["version"], run=data["run"])
            (root/"state/pending-release.json").write_text(json.dumps(request))
            preview.admit(root, data, request["plan"])
            ensure.assert_called_once()
            preview.remember(root, data)
            preview.admit(root, data, request["plan"])
            ensure.assert_called_once()
            self.assertFalse(preview.accepted(root,dict(data, run="other")))

    def test_preview_requires_all_own_scripts_even_if_old_web_can_serve_them(self):
        with patch.object(preview, "request", return_value=(None,b"public")), \
                patch.object(preview, "direct_asset", side_effect=[b"public",b""]) as direct:
            with self.assertRaisesRegex(ValueError, "preview_assets"):
                preview.assets("demo.invalid", b'<link href="/_next/static/site.css"><script src="/_next/static/a.js">')
            self.assertEqual(direct.call_count, 2)

    def test_only_same_candidate_can_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = dict(sha="1"*40, images={"api":"a","web":"b"}, version="v1.2.4")
            saved = preview.record(data)
            (root/"preview.json").write_text(json.dumps(saved))
            preview.match(root, data)
            for prop, wrong in (("sha","2"*40), ("version","v1.2.5"), ("images",{"api":"b","web":"a"})):
                with self.assertRaisesRegex(ValueError,"preview_conflict"):
                    preview.match(root, {**data,prop:wrong})
