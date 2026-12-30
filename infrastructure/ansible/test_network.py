import unittest
from pathlib import Path
import yaml
from jinja2 import Environment, StrictUndefined
from inventory import validate


class NetworkTests(unittest.TestCase):
    def test_operator_and_ci_have_separate_paths_before_the_default_drop(self):
        source = yaml.safe_load(Path("inventory.yml").read_text())
        ips = validate(source, "demo")
        template = Environment(undefined=StrictUndefined).from_string(
            Path("roles/network/templates/access.nft.j2").read_text())
        for role, address in zip(ips, ("10.20.0.1", "10.20.0.10", "10.20.0.11")):
            rules = template.render(group_names=[role], private_interface="eth1", vpn_interface="wg0",
                                    app_ip=ips["application"], db_ip=ips["database"],
                                    mon_ip=ips["monitoring"], profiles=source["all"]["vars"]["profiles"],
                                    access_address=address, access_phase="trial",
                                    access_source="192.0.2.1")
            self.assertIn(f'ip saddr 10.20.0.2 ip daddr {address} tcp dport 22 accept', rules)
            self.assertIn(f'ip saddr 10.20.0.5-10.20.0.6 ip daddr {address} tcp dport 22 accept', rules)
            self.assertEqual("ip saddr 10.20.0.3-10.20.0.4" in rules, role == "application")
            self.assertLess(rules.index("iifname \"wg0\" drop"), rules.index("fib daddr"))
            self.assertIn("ip saddr @recovery", rules)
            self.assertIn("ip saddr @hold", rules)
            self.assertEqual(rules.count("tcp dport 2223"), int(role == "monitoring"))
            if role == "monitoring":
                self.assertIn('iifname "eth1" ip saddr 10.10.0.10 ip daddr 10.10.0.30 tcp dport 2223 accept', rules)

    def test_duplicate_ip(self):
        source = yaml.safe_load(Path("inventory.yml").read_text())
        source["all"]["children"]["database"]["hosts"]["DB-01"]["ansible_host"] = "10.10.0.10"
        with self.assertRaises(ValueError):
            validate(source, "demo")

    def test_rules_per_role(self):
        source = yaml.safe_load(Path("inventory.yml").read_text())
        ips = validate(source, "demo")
        template = Environment(undefined=StrictUndefined).from_string(
            Path("roles/network/templates/access.nft.j2").read_text())
        for role in ips:
            rules = template.render(group_names=[role], private_interface="ens6",
                                    vpn_interface="wg0", app_ip=ips["application"],
                                    db_ip=ips["database"], mon_ip=ips["monitoring"],
                                    profiles=source["all"]["vars"]["profiles"])
            self.assertIn("priority -110", rules)
            self.assertIn('iifname "wg0" tcp dport 22 accept', rules)
            self.assertEqual("5432" in rules, role == "database")
            self.assertEqual("3000" in rules, role == "monitoring")
            self.assertEqual("80, 443" in rules, role == "application")
            self.assertNotIn("10.10.0.30 tcp dport 5432", rules)
            self.assertEqual(rules.count("tcp dport 2222"), int(role == "database"))
            self.assertNotIn("tcp dport 2223", rules)
            if role == "database":
                self.assertIn('iifname "ens6" ip saddr 10.10.0.30 ip daddr 10.10.0.20 tcp dport 2222 accept', rules)

    def test_reserved_overlay_network(self):
        source = yaml.safe_load(Path("inventory.yml").read_text())
        source["all"]["vars"]["private_subnet"] = "10.20.0.0/24"
        for group in source["all"]["children"].values():
            for node in group["hosts"].values():
                node["ansible_host"] = node["ansible_host"].replace("10.10.", "10.20.")
        with self.assertRaises(ValueError):
            validate(source, "demo")

    def test_infrastructure_ports_reserved(self):
        for port in (2222, 9100, 8081):
            for name in ("demo", "load-test"):
                with self.subTest(port=port, profile=name):
                    source = yaml.safe_load(Path("inventory.yml").read_text())
                    source["all"]["vars"]["profiles"][name]["db_port"] = port
                    with self.assertRaises(ValueError):
                        validate(source, "demo")
