"""Бюджет пары, защита тома и повтор после потери связи."""
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import json

import preview


class Preview(unittest.TestCase):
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
