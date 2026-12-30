"""Нулевая ошибка без реального трафика и совместимого возврата ничего не доказывает."""
import unittest

from lab import continuity as c


class Report(unittest.TestCase):
    def setUp(self):
        self.rows = [(i, "feed", "a" if i < 30 or i >= 60 else "b",
                      "temporary" if 30 <= i < 40 or 60 <= i < 70 else "primary", .1)
                     for i in range(90)]
        self.rows.extend((i, kind, "a" if i < 30 or i >= 60 else "b", "primary", .1)
                         for kind, step in c.PERIOD.items() if kind != "feed" for i in range(0, 90, step))

    def test_require_traffic_on_all_routes_and_watch_for_gaps(self):
        self.assertEqual(c.summary(self.rows, "a", "b", 90)["versions"], ["a", "b", "a"])
        for rows in ([], self.rows[:30], [r for r in self.rows if r[3] != "temporary"],
                     [r for r in self.rows if not 30 <= r[0] <= 45],
                     [(*r[:4], 5.1) for r in self.rows], [*self.rows, (2,"feed","a","primary",13)],
                     [*self.rows, (2,"feed","x","primary",.1)]):
            with self.assertRaises(ValueError):
                c.summary(rows, "a", "b", 90)

    def test_cursor_checks_exact_next_post(self):
        c.check_cursor([{"id": "expected"}], "expected")
        for rows in ([], [{"id": "new"}], [{"id": "expected"}, {"id": "new"}]):
            with self.assertRaises(ValueError):
                c.check_cursor(rows, "expected")

    def test_last_response_can_complete_after_end_of_schedule(self):
        rows = [(*r[:4], 2.7 if r[0] == 89 else .1) for r in self.rows]
        report = c.summary(rows, "a", "b", 89.9)
        self.assertEqual(report["operations"]["feed"], 90)
        self.assertAlmostEqual(report["maxReplyGapSeconds"], 3.6)

    def test_exactly_once_even_if_ids_are_distinct(self):
        c.audit({"c1": "id1"}, [("c1", "id1")])
        for rows in ([], [("c1", "other")], [("c1", "id1"), ("c1", "id1")],
                     [("c1", "id1"), ("c1", "id2")]):
            with self.assertRaises(ValueError):
                c.audit({"c1": "id1"}, rows)
