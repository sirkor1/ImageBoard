import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import watch


class WatchTests(unittest.TestCase):
    def test_rpo_and_recovery(self):
        for age, expected in ((82799, "ok"), (82800, "risk"), (86400, "risk"),
                              (86401, "expired"), (-61, "clock")):
            self.assertEqual(watch.status(100000 - age, 100000, True), expected)
        self.assertEqual(watch.status(None, 100000, True), "missing")
        self.assertEqual(watch.status(99999, 100000, False), "failed")
        self.assertEqual(watch.status(99999, 100000, True), "ok")

    def test_notification_contains_only_state_and_never_redirects(self):
        with patch("watch.http.client.HTTPSConnection") as https:
            response = https.return_value.getresponse.return_value
            response.status = 204
            watch.send("https://observer.invalid/secret", "risk")
            self.assertEqual(https.return_value.request.call_args.args, ("POST", "/secret", b"risk"))
            response.status = 301
            with self.assertRaises(ValueError):
                watch.send("https://observer.invalid/secret", "risk")
            self.assertEqual(https.call_count, 2)
            for url in ("http://observer.invalid/x", "https://x:y@observer.invalid/", "https://x.invalid/a\nb"):
                with self.assertRaises(ValueError):
                    watch.send(url, "ok")
            self.assertEqual(https.call_count, 2)

    def test_removed_copy_cannot_keep_a_green_metric(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stamp = 1730000000
            archive = directory / (str(stamp * 10**9) + "-" + "1" * 64 + ".dump.age")
            archive.write_bytes(b"fixture")
            self.assertEqual(watch.archive_stamp(directory, stamp), stamp)
            archive.unlink()
            self.assertIsNone(watch.archive_stamp(directory, stamp))

    def test_content_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            file = directory / "managed"
            file.write_text("original")
            expected = watch.revision([file])
            file.write_text("drift")
            self.assertNotEqual(watch.revision([file]), expected)
