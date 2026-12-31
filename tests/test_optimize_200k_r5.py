"""200K 第5轮：历史/周报/倒计时健壮性（实测复现后修复）。"""
import math
import unittest
from datetime import date

import core
from core import Session, Student

TODAY = date(2026, 12, 31)


class CountdownDirtyTest(unittest.TestCase):
    def test_format_dirty(self):
        self.assertEqual(core.format_countdown(float("nan")), "00:00")
        self.assertEqual(core.format_countdown(None), "00:00")
        self.assertEqual(core.format_countdown("abc"), "00:00")
        self.assertEqual(core.format_countdown("90"), "01:30")
        self.assertEqual(core.format_countdown(float("inf")), "99:59:59")
        self.assertEqual(core.format_countdown(-float("inf")), "-99:59:59")
        self.assertEqual(core.format_countdown(True), "00:00")
        self.assertEqual(core.format_countdown(10**18), "99:59:59")

    def test_state_dirty(self):
        self.assertEqual(core.countdown_state(float("nan"))["phase"], "urgent")
        self.assertEqual(core.countdown_state(None)["label"], "00:00")
        self.assertEqual(core.countdown_state(float("inf"))["phase"], "normal")

    def test_deadline_dirty_start(self):
        self.assertEqual(core.deadline_from(float("nan"), 5), 300)
        self.assertEqual(core.deadline_from(None, 5), 300)
        self.assertEqual(core.deadline_from(1000, 5), 1300)


class HistoryDirtyStatsTest(unittest.TestCase):
    HIST = [{"date": "2026-12-31", "subject": "数学", "homework": "练习",
             "stats": {"total": "x"},
             "students": [{"student_id": "01", "name": "张三", "status": "已交"},
                          {"student_id": "02", "name": "李四", "status": "没交"}]}]

    def test_weekly_recomputes(self):
        data = core.weekly_report_data(self.HIST, today=TODAY)
        self.assertEqual(data["session_count"], 1)
        self.assertEqual(data["sessions"][0]["submitted"], 1)
        self.assertEqual(data["total_pending"], 1)
        self.assertEqual(data["ranking"][0]["name"], "李四")

    def test_weekly_days_dirty(self):
        for days in ("abc", None, float("nan"), -3, 10**9):
            data = core.weekly_report_data(self.HIST, days=days, today=TODAY)
            self.assertGreaterEqual(data["days"], 1)
            self.assertLessEqual(data["days"], 366)

    def test_summary_no_fake_all_done(self):
        text = core.history_summary_text(self.HIST)
        self.assertIn("50.0%", text)
        self.assertIn("李四", text)
        self.assertNotIn("?%", text)

    def test_summary_limit_dirty(self):
        self.assertIn("历史场次", core.history_summary_text(self.HIST, limit="x"))


class HistoryChineseStatusTest(unittest.TestCase):
    HIST = [{"date": "2026-12-31", "subject": "数学", "homework": "练习",
             "students": [{"student_id": "01", "name": "张三", "status": "没交"},
                          {"student_id": "02", "name": "李四", "status": "晚交"},
                          {"student_id": "03", "name": "王五", "status": "√"}]}]

    def test_export_rows(self):
        rows = core.history_export_rows(self.HIST)
        self.assertEqual([r[-1] for r in rows], ["未交", "迟交", "已交"])
        pending = core.history_export_rows(self.HIST, only_pending=True)
        self.assertEqual([r[4] for r in pending], ["张三"])

    def test_pending_counts(self):
        counts = core.pending_counts(self.HIST, days=7, today=TODAY)
        by_name = {c["name"]: c for c in counts}
        self.assertEqual(by_name["张三"]["pending"], 1)
        self.assertEqual(by_name["李四"]["late"], 1)
        self.assertNotIn("王五", by_name)

    def test_pending_counts_days_dirty(self):
        self.assertTrue(core.pending_counts(self.HIST, days="x", today=TODAY))

    def test_compare_chinese_prev(self):
        now = [Student("01", "张三", status="submitted"),
               Student("02", "李四", status="pending")]
        cmp = core.compare_with_previous(
            now, Session("数学", "新作业", "2026-12-31"), self.HIST)
        self.assertEqual(cmp["improved"], ["张三"])
        self.assertEqual(cmp["regressed"], ["李四"])

    def test_subject_options_dirty(self):
        opts = core.subject_options(
            [{"subject": ["数学"]}, {"subject": 123}, {"subject": "美术"}])
        self.assertIn("美术", opts)


if __name__ == "__main__":
    unittest.main()
