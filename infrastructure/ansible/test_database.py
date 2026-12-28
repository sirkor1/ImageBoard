import unittest
import yaml
from pathlib import Path
from disk import check_space


class DatabaseTests(unittest.TestCase):
    def test_disk_reserve(self):
        with self.assertRaises(ValueError):
            check_space(12_000_000_000, 4_000_000_000)
        self.assertEqual(10_000_000_000, check_space(15_000_000_000, 4_000_000_000))

    def test_external_data_and_bindings(self):
        spec = yaml.safe_load(Path("../database/compose.yml").read_text())
        self.assertTrue(spec["volumes"]["data"]["external"])
        self.assertEqual(set(spec["services"]), {"database", "exporter"})
        for service in spec["services"].values():
            self.assertTrue(service["ports"][0].startswith("${DB_IP:?}"))
