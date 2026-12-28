import unittest
from pathlib import Path
import yaml
from jinja2 import Environment, StrictUndefined
from test_application import render


class MonitoringTests(unittest.TestCase):
    def test_each_forwarder_reads_only_its_profile_log(self):
        profiles = yaml.safe_load(Path("inventory.yml").read_text())["all"]["vars"]["profiles"]
        tasks = yaml.safe_load(Path("roles/monitoring/tasks/main.yml").read_text())
        env = next(t["environment"] for t in tasks if t.get("register") == "exporters")
        spec = yaml.safe_load(Path("../monitoring/host.yml").read_text())
        container = spec["services"]["ib-telemetry"]["environment"]
        config = yaml.safe_load(Path("../monitoring/agent.yml").read_text())
        include, = config["receivers"]["filelog"]["include"]
        jinja = Environment(undefined=StrictUndefined)
        paths = {name: "/events/" + p["project"] + ".log" for name, p in profiles.items()}
        for target, profile in profiles.items():
            self.assertEqual(container["DEPLOYMENT_ENVIRONMENT"], "${DEPLOYMENT_ENVIRONMENT:?}")
            self.assertEqual(jinja.from_string(env["DEPLOYMENT_ENVIRONMENT"]).render(target=target), target)
            path = include
            for key, value in container.items():
                if "${env:" + key + "}" in path:
                    self.assertEqual(value, "${" + key + ":?}")
                    setting = jinja.from_string(env[key]).render(
                        profile=profile, group_names=["application"], target=target)
                    path = path.replace("${env:" + key + "}", setting)
            self.assertEqual([target], [name for name, log in paths.items() if Path(log).match(path)])
            self.assertIn("/var/log/nginx/" + Path(paths[target]).name, render("site.conf", target))
        statements = config["processors"]["transform"]["metric_statements"][0]["statements"]
        self.assertIn('set(attributes["deployment_environment"], "${env:DEPLOYMENT_ENVIRONMENT}")',
                      statements)

    def test_signals_and_bounds(self):
        for file in ("agent", "collector"):
            spec = yaml.safe_load(Path("../monitoring", file + ".yml").read_text())
            self.assertEqual(set(spec["service"]["pipelines"]), {"logs", "metrics"})
            self.assertLessEqual(spec["exporters"]["otlphttp"]["sending_queue"]["queue_size"], 256)
        self.assertEqual("168h", yaml.safe_load(Path("../monitoring/loki.yml").read_text())["limits_config"]["retention_period"])
        command = yaml.safe_load(Path("../monitoring/compose.yml").read_text())["services"]["prometheus"]["command"]
        self.assertIn("--storage.tsdb.retention.time=14d", command)
        self.assertIn("--storage.tsdb.retention.size=8000000000B", command)

    def test_local_exporters_use_docker_dns(self):
        mon = Path("../monitoring")
        for address in ("node:9100", "containers:8080"):
            self.assertIn(address, (mon / "prometheus.yml.j2").read_text())
        spec = yaml.safe_load((mon / "host.yml").read_text())
        for name in ("node", "containers"):
            self.assertIn("scrape", spec["services"][name]["networks"])

    def test_changed_config_reconciles_container(self):
        mon = Path("../monitoring")
        for file, services in [("host", ["ib-telemetry"]),
                               ("compose", ["prometheus", "collector", "loki", "grafana", "blackbox"])]:
            spec = yaml.safe_load((mon / (file + ".yml")).read_text())
            for service in services:
                self.assertIn("ib.config", spec["services"][service]["labels"])
