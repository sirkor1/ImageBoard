import unittest

from lab.matrix import compare, clean


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.before = {"APP-01": {"services": {"api": ["1", "t", 0], "web": ["2", "t", 1]},
                                  "volumes": ["v"]}}

    def test_actual_restarts_and_replacements(self):
        after = {"APP-01": {"services": {"api": ["1", "u", 0], "web": ["3", "u", 0]},
                            "volumes": ["v"]}}
        self.assertEqual(compare(self.before, after), ["APP-01/api", "APP-01/web"])
        self.assertEqual(compare(self.before, self.before), [])
        after["APP-01"]["services"]["api"][0] = "4"
        self.assertEqual(compare(self.before, after, "APP-01"), [])

    def test_incomplete_measurement_is_not_a_pass(self):
        for bad in ({}, {"APP-01": {"services": {}, "volumes": ["v"]}},
                    {"APP-01": {**self.before["APP-01"], "volumes": []}}):
            with self.assertRaises(AssertionError):
                compare(self.before, bad)

    def test_evidence_has_no_private_fields(self):
        sample = dict(result="planned", endpoint="secret", changes=[
            dict(node="APP-01", service="ib-telemetry", action="recreate", diff="secret")])
        self.assertEqual(clean(sample), dict(result="planned", changes=["APP-01/ib-telemetry/recreate"]))
