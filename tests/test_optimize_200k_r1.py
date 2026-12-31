# -*- coding: utf-8 -*-
"""200K台账第1轮：搜索口语化/播报占位符/文件名保留名/剪贴板排序。"""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core
from core import Student, Session

def mk():
    return [Student("01","张三","第1组",True,core.STATUS_PENDING),
            Student("02","李四","第1组",False,core.STATUS_SUBMITTED),
            Student("03","王五","第3组",True,core.STATUS_LATE),
            Student("04","赵六","第3组",False,core.STATUS_EXCUSED),
            Student("05","孙七","第10组",False,core.STATUS_PENDING)]

class Search200k(unittest.TestCase):
    def names(self,q): return [s.name for s in core.filter_students(mk(),q)]
    def test_alias_pending(self): self.assertEqual(self.names("没交"),["张三","孙七"])
    def test_alias_submitted(self): self.assertEqual(self.names("交了"),["李四"])
    def test_alias_late(self): self.assertEqual(self.names("晚交"),["王五"])
    def test_group_shorthand_digit(self): self.assertEqual(self.names("3组"),["王五","赵六"])
    def test_group_shorthand_cn(self): self.assertEqual(self.names("三组"),["王五","赵六"])
    def test_group10_not_match_group1(self): self.assertEqual(self.names("1组"),["张三","李四"])
    def test_negation_status(self): self.assertEqual(self.names("!未交"),["李四","王五","赵六"])
    def test_negation_leader(self): self.assertEqual(self.names("-组长"),["李四","赵六","孙七"])
    def test_negation_cn(self): self.assertEqual(self.names("非组长"),["李四","赵六","孙七"])
    def test_or(self): self.assertEqual(self.names("未交|迟交"),["张三","王五","孙七"])
    def test_combo(self): self.assertEqual(self.names("没交 1组"),["张三"])
    def test_empty(self): self.assertEqual(len(self.names("")),5)

class Reminder200k(unittest.TestCase):
    def test_new_placeholders(self):
        t=core.build_reminder_text("共{总人数}人，已交{已交人数}，迟交{迟交人数}，请假{请假人数}，完成率{完成率}",mk(),Session())
        self.assertEqual(t,"共5人，已交1，迟交1，请假1，完成率50%")
    def test_unknown_placeholder_stripped(self):
        t=core.build_reminder_text("还剩{未交人数}人 {未知占位}",mk(),Session())
        self.assertNotIn("{",t); self.assertIn("还剩2人",t)
    def test_empty_students_rate(self):
        t=core.build_reminder_text("完成率{完成率}",[],Session()); self.assertEqual(t,"完成率0%")

class Filename200k(unittest.TestCase):
    def test_reserved_with_ext(self): self.assertTrue(core.sanitize_filename_part("COM1.txt").endswith("_"))
    def test_reserved_plain(self): self.assertEqual(core.sanitize_filename_part("con"),"con_")
    def test_normal_ext_kept(self): self.assertEqual(core.sanitize_filename_part("语文作业.csv"),"语文作业.csv")
    def test_zero_width_removed(self): self.assertNotIn("\u200b",core.sanitize_filename_part("作\u200b业"))

class Clipboard200k(unittest.TestCase):
    def test_deterministic_sort(self):
        students=list(reversed(mk()))
        t=core.pending_clipboard_text(students,Session(date="2026-12-31",subject="语文",homework="练习"),style="numbered")
        self.assertLess(t.index("张三"),t.index("孙七"))
    def test_compact_sorted(self):
        t=core.pending_clipboard_text(list(reversed(mk())),Session(subject="语文",homework="练习"),style="compact")
        self.assertLess(t.index("张三"),t.index("孙七"))

if __name__=="__main__": unittest.main()
