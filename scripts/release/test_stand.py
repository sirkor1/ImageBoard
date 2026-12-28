import subprocess
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from test_images import sample
from unittest.mock import patch

from stand import check, wait_http, browser_count


class Stand(unittest.TestCase):
    def test_api_unavailable(self):
        with patch("stand.urlopen", side_effect=OSError), self.assertRaises(TimeoutError):
            wait_http("http://127.0.0.1:1", healthy=True, timeout=0.01)

    def test_one_run_is_insufficient(self):
        with self.assertRaises(ValueError):
            browser_count(1)
        browser_count(2)

    def test_failed_migration_cleans_only_this_project(self):
        def simulate(args, **kwargs):
            if "run" in args:
                raise subprocess.CalledProcessError(1, args)

        with TemporaryDirectory() as folder, patch("stand.Path", return_value=Path(folder)), \
                patch("stand.subprocess.run", side_effect=simulate) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                check(sample(), "ghcr.io/example/imageboard")
        commands = [c.args[0] for c in run.call_args_list]
        self.assertEqual(["up", "run", "logs", "down"], [c[6] for c in commands])
        self.assertEqual(1, len({c[3] for c in commands}))
        self.assertTrue(commands[0][3].startswith("candidate-"))
        self.assertNotIn("api", commands[0])
