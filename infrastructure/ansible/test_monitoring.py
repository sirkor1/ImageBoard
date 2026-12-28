import unittest
from pathlib import Path
import yaml


class MonitoringTests(unittest.TestCase):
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
