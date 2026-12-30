import unittest
import json
from pathlib import Path
from jinja2 import Environment, StrictUndefined
import yaml


def render(name, target):
    profile = yaml.safe_load(Path("inventory.yml").read_text())["all"]["vars"]["profiles"][target]
    template = Path("roles/application/templates", name + ".j2").read_text()
    return Environment(undefined=StrictUndefined).from_string(template).render(
        target=target, profile=profile, app_ip="10.10.0.10", mon_ip="10.10.0.30")


class ApplicationTests(unittest.TestCase):
    def test_release_paths_and_proxy(self):
        config = json.loads(render("config.json", "demo"))
        self.assertEqual(config["keys"], "ib-demo-keys")
        self.assertEqual(config["login"], "https://demo.example.org/login")
        for target in ("demo", "load-test"):
            site = render("site.conf", target)
            self.assertIn("proxy_set_header X-Expected-User-Id", site)
            self.assertIn("proxy_set_header traceparent", site)
            self.assertNotIn("$request_uri", site)
            self.assertIn("no-store", site)
            self.assertEqual("listen 443 ssl" in site, target == "demo")
            self.assertEqual("location = /static/cat {" in site, target == "demo")
