import unittest
import yaml
from pathlib import Path


class BaseTests(unittest.TestCase):
    def test_no_secret_in_diff(self):
        tasks = yaml.safe_load(Path("roles/base/tasks/main.yml").read_text())
        copies = [t for t in tasks if "secret_source" in str(t)]
        self.assertTrue(copies)
        for task in copies:
            self.assertTrue(task["no_log"])
            self.assertFalse(task["diff"])
            self.assertEqual("0600", task["ansible.builtin.copy"]["mode"])
        self.assertFalse(any("restart" in str(t) for t in tasks))
