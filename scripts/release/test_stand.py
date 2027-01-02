import subprocess
import traceback
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from test_images import sample
from unittest.mock import Mock, patch

from stand import check, wait_http, browser_count, proxy_failure


class Stand(unittest.TestCase):
    def test_unreachable_web_does_not_expose_probe_in_runner_traceback(self):
        with patch("stand.HTTPConnection") as client:
            client.return_value.request.side_effect = ConnectionRefusedError("ECONNREFUSED")
            try:
                proxy_failure(Mock(), "http://127.0.0.1:1234")
            except (OSError, ValueError):
                self.assertNotRegex(traceback.format_exc(), "PrivateMarker|cursor=|session=|ECONNREFUSED")
            else:
                self.fail("Недоступный Web должен остановить сборку")

    def test_only_one_clean_proxy_failure_is_accepted(self):
        for status, output in [(500, "WebProxyFailed\n"), (502, "WebProxyFailed\n"),
                               (500, ""), (500, "WebProxyFailed\nWebProxyFailed\n"),
                               *((500, "WebProxyFailed\n" + line) for line in
                                 ("PrivateMarker", "/api/feed/fresh?cursor=x", "Cookie: session=x",
                                  "Error: getaddrinfo ENOTFOUND api", "ECONNREFUSED", "EAI_AGAIN"))]:
            with self.subTest(status=status, output=output), patch("stand.HTTPConnection") as client:
                connection = client.return_value
                connection.getresponse.return_value.status = status
                compose = Mock(side_effect=[Mock(), Mock(stdout="ready\n"), Mock(), Mock(stdout="ready\n" + output)])
                if status == 500 and output == "WebProxyFailed\n":
                    proxy_failure(compose, "http://127.0.0.1:1234")
                    connection.request.assert_called_once_with("GET", "/api/feed/fresh?cursor=PrivateMarker",
                                                               headers={"Cookie": "session=PrivateMarker"})
                else:
                    with self.assertRaises(ValueError) as error:
                        proxy_failure(compose, "http://127.0.0.1:1234")
                    self.assertNotIn("PrivateMarker", str(error.exception))

    def test_failed_probe_is_never_uploaded_and_tears_down_the_project(self):
        def simulate(args, **kwargs):
            if "logs" in args:
                kwargs["stdout"].write("before probe")
            return Mock(stdout="127.0.0.1:1234")

        with TemporaryDirectory() as folder, patch("stand.Path", return_value=Path(folder)), \
                patch("stand.wait_http"), patch("stand.browser"), \
                patch("stand.subprocess.run", side_effect=simulate) as run, \
                patch("stand.proxy_failure", side_effect=ValueError("rejected")):
            with self.assertRaisesRegex(ValueError, "rejected"):
                check(sample(), "ghcr.io/example/imageboard")
            self.assertEqual(next(Path(folder).rglob("services.log")).read_text(), "before probe")
            self.assertEqual([c.args[0][6] for c in run.call_args_list][-2:], ["logs", "down"])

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
