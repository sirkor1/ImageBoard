import unittest

from candidate import next_version, changes, require_main


class Candidate(unittest.TestCase):
    def test_ref(self):
        for ref in ("refs/tags/main", "refs/heads/feature"):
            with self.assertRaises(ValueError):
                require_main(ref)
        require_main("refs/heads/main")

    def test_versions(self):
        self.assertEqual("v0.1.0", next_version(None, "minor", set()))
        self.assertEqual("v0.0.1", next_version(None, "patch", set()))
        self.assertEqual("v1.0.0", next_version("v0.2.3", "major", set()))
        self.assertEqual("v0.3.0", next_version("v0.2.3", "minor", set()))
        self.assertEqual("v0.2.5", next_version("v0.2.3", "patch", {"v0.2.4"}))
        with self.assertRaises(ValueError):
            next_version("preview", "patch", set())

    def test_links(self):
        note = changes("DVP-22: исправить (#12)", "sirkor1/ImageBoard")
        self.assertIn("browse/DVP-22", note)
        self.assertIn("pull/12", note)
