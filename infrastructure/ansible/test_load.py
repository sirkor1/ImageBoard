import unittest
from pathlib import Path
import yaml
from load_guard import prepare, credible


class LoadTests(unittest.TestCase):
    def test_destination_and_space(self):
        inv = yaml.safe_load(Path("inventory.yml").read_text())
        record = dict(target="load-test", address="10.10.0.10", database="imageboard_load",
                      volume="ib-load-db", synthetic=True, sha="a" * 40, seed=42,
                      free=14_000_000_000, peak=2_000_000_000, telemetry=True,
                      mon_free=22_000_000_000, backup_busy=False)
        for k, v in dict(target="demo", address="127.0.0.1", database="imageboard_demo",
                         volume="ib-demo-db", free=10, telemetry=False, synthetic=False,
                         mon_free=21_999_999_999, backup_busy=True).items():
            with self.assertRaises(ValueError):
                prepare(inv, dict(record, **{k: v}))
        self.assertEqual("load.example.org", prepare(inv, record)["LOAD_DOMAIN"])
        self.assertFalse(credible(0.98, 0))
        self.assertFalse(credible(0.25, 1))
        self.assertTrue(credible(0.5, 0))
