import json
import unittest
from pathlib import Path
import yaml
from jinja2 import Environment, StrictUndefined
from test_application import render


class MonitoringTests(unittest.TestCase):
    def test_install_and_reconcile_use_the_same_telemetry_labels(self):
        from control import telemetry_labels
        import hashlib
        labels = telemetry_labels("generation")
        tasks = yaml.safe_load(Path("roles/monitoring/tasks/main.yml").read_text())
        engine = Environment(undefined=StrictUndefined)
        for key in ("agent", "collector"):
            value = next(t["environment"][key.upper()+"_REVISION"] for t in tasks
                         if key.upper()+"_REVISION" in t.get("environment", {}))
            raw = Path("../monitoring", key + ".yml").read_text().rstrip()
            expected = hashlib.sha256((raw + "generation").encode()).hexdigest()
            self.assertEqual(engine.from_string(value).render(telemetry_labels=labels), expected)

    def test_grafana_revision_tracks_provisioned_dashboards(self):
        grafana = Path("../monitoring/grafana")
        provider, = yaml.safe_load((grafana / "provisioning/dashboards/provider.yml").read_text())["providers"]
        self.assertTrue(provider["options"]["foldersFromFilesStructure"])
        compose = yaml.safe_load(Path("../monitoring/compose.yml").read_text())
        self.assertIn(f"./dashboards:{provider['options']['path']}:ro", compose["services"]["grafana"]["volumes"])

        tasks = yaml.safe_load(Path("roles/monitoring/tasks/main.yml").read_text())
        receiver = next(t for t in tasks if t.get("register") == "receiver")
        env = receiver["environment"]
        jinja = Environment(undefined=StrictUndefined)
        # Проверяем вход хеша, используя пути вместо содержимого файлов.
        jinja.filters["hash"] = lambda value, algorithm: value
        import re
        from jinja2.nativetypes import NativeEnvironment
        engine = NativeEnvironment(undefined=StrictUndefined)
        engine.filters.update(basename=lambda f: Path(f).name, regex_replace=lambda s, pat, repl: re.sub(pat, repl, s))
        paths = engine.from_string(receiver["vars"]["dashboard_sources"]).render(
            dashboards=list(json.loads(Path("dashboards.json").read_text()).values()), mon_dir="../monitoring")
        inputs = jinja.from_string(env["GRAFANA_REVISION"]).render(
            lookup=lambda kind, path: path, query=lambda kind, *args: args, dashboard_sources=paths,
            mon_dir="../monitoring", secret_revision="test", telegram_chat=123)
        for path in grafana.glob("*.json"):
            self.assertIn(path.as_posix(), inputs)

    def test_api_and_runtime_dashboards_use_one_environment_and_provisioned_source(self):
        grafana = Path("../monitoring/grafana")
        sources = yaml.safe_load((grafana / "provisioning/datasources/sources.yml").read_text())
        prometheus = next(s["uid"] for s in sources["datasources"] if s["type"] == "prometheus")
        for filename, uid in (("api.json", "ib-api"), ("dotnet-runtime.json", "ib-dotnet-runtime")):
            with self.subTest(filename=filename):
                path = grafana / filename
                self.assertTrue(path.is_file(), filename)
                board = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(uid, board["uid"])
                environment, = board["templating"]["list"]
                self.assertEqual("environment", environment["name"])
                self.assertFalse(environment["multi"] or environment["includeAll"])
                self.assertEqual(prometheus, environment["datasource"]["uid"])
                # Окружение должно быть видно уже при первом экспорте HTTP, до метрик CLR.
                self.assertIn("http_server_request_duration_seconds_count", environment["query"]["query"])
                self.assertIn("deployment_environment", environment["query"]["query"])
                self.assertTrue(board["panels"])
                for panel in board["panels"]:
                    self.assertEqual(prometheus, panel["datasource"]["uid"])
                    for target in panel["targets"]:
                        self.assertEqual(prometheus, target["datasource"]["uid"])
                        self.assertIn('deployment_environment="$environment"', target["expr"])
                        self.assertNotIn("$window", target["expr"])

    def test_delivery_preserves_messages_and_application_fields(self):
        agent = yaml.safe_load(Path("../monitoring/agent.yml").read_text())
        transform = agent["processors"]["transform"]
        self.assertEqual([{"context": "resource", "statements": [
            'set(attributes["deployment.environment.name"], "${env:DEPLOYMENT_ENVIRONMENT}")'
        ]}], transform["log_statements"])
        self.assertEqual([{"context": "datapoint", "statements": [
            'set(attributes["deployment_environment"], "${env:DEPLOYMENT_ENVIRONMENT}")'
        ]}], transform["metric_statements"])
        self.assertEqual(["memory_limiter", "transform", "batch"],
                         agent["service"]["pipelines"]["logs"]["processors"])
        collector = yaml.safe_load(Path("../monitoring/collector.yml").read_text())
        self.assertEqual(["memory_limiter"], collector["service"]["pipelines"]["logs"]["processors"])

    def test_only_app_forwards_logs_and_nginx_writes_no_request_data(self):
        tasks = yaml.safe_load(Path("roles/monitoring/tasks/main.yml").read_text())
        task = next(t for t in tasks if t.get("register") == "exporters")
        jinja = Environment(undefined=StrictUndefined)
        for target in ("demo", "load-test"):
            site = render("site.conf", target)
            formats = [line.split(" ", 2)[2] for line in site.splitlines() if line.startswith("log_format ")]
            self.assertEqual(["'$status $request_time';"], formats)
            self.assertNotIn("ib-*.log", task["environment"]["EVENT_FILE"])
            for role in ("application", "database", "monitoring"):
                command = jinja.from_string(task["ansible.builtin.command"]).render(
                    profile={"project": "test"}, group_names=[role], target=target)
                self.assertEqual("--profile forward" in command, role == "application")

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
