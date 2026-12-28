import unittest
from xml.etree import ElementTree as ET

from reports import count


class Reports(unittest.TestCase):
    def test_junit(self):
        self.assertEqual(1, count(ET.fromstring('<testsuite><testcase/></testsuite>')))

    def test_trx(self):
        self.assertEqual(1, count(ET.fromstring(
            '<TestRun xmlns="urn:trx"><Results><UnitTestResult outcome="Passed"/></Results></TestRun>')))

    def test_empty_skipped_and_failed(self):
        for case in ('', '<testcase><skipped/></testcase>', '<testcase><error/></testcase>',
                     '<testcase/><testcase><failure/></testcase>', '<UnitTestResult outcome="Failed"/>'):
            with self.subTest(case=case), self.assertRaises(ValueError):
                count(ET.fromstring(f'<suite>{case}</suite>'))
