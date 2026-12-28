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
        self.assertIn("--storage.tsdb.retention.size=12GB", command)
