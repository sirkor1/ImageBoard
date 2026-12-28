import copy
import unittest
from pathlib import Path

import yaml
from inventory import validate


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.source = yaml.safe_load(Path(__file__).with_name("inventory.yml").read_text())
        self.profiles = self.source["all"]["vars"]["profiles"]

    def test_move_role(self):
        hosts = self.source["all"]["children"]["application"]["hosts"]
        hosts["NEW-01"] = hosts.pop("APP-01")
        self.assertEqual(validate(self.source, "demo")["application"], "10.10.0.10")

    def test_incomplete_or_unknown(self):
        with self.assertRaises(ValueError):
            validate(self.source, "prod")
        del self.profiles["demo"]["keys"]
        with self.assertRaises(ValueError):
            validate(self.source, "demo")

    def test_cross_environment_aliases(self):
        for name in self.profiles["demo"]:
            with self.subTest(name=name):
                invalid = copy.deepcopy(self.source)
                invalid["all"]["vars"]["profiles"]["load-test"][name] = self.profiles["demo"][name]
                with self.assertRaises(ValueError):
                    validate(invalid, "load-test")
