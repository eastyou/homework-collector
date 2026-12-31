# -*- coding: utf-8 -*-
"""200K 第2轮：导入健壮性（中文数字组别/序号列/手机号列/副组长/标题行）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core  # noqa: E402


class TestCnGroup(unittest.TestCase):
    def test_cn_numeral_group_normalized(self):
        s, _ = core.parse_roster_text("张三,第三组,组长\n李四,第三组\n赵六,第十二组")
        self.assertEqual([x.group for x in s], ["第3组", "第3组", "第12组"])
        self.assertEqual([x.name for x in s], ["张三", "李四", "赵六"])

    def test_cn_group_without_di(self):
        s, _ = core.parse_roster_text("张三,三组\n李四,十组\n王五,二十组")
        self.assertEqual([x.group for x in s], ["第3组", "第10组", "第20组"])

    def test_normalize_group_cn_direct(self):
        self.assertEqual(core.normalize_group("第一组"), "第1组")
        self.assertEqual(core.normalize_group("红队"), "红队")  # 自定义组名不动

    def test_cn_number_bounds(self):
        self.assertEqual(core._cn_number("九十九"), 99)
        self.assertEqual(core._cn_number("十"), 10)
        self.assertEqual(core._cn_number("百"), 0)


class TestOrdinalAndPhone(unittest.TestCase):
    def test_ordinal_prefix_not_student_id(self):
        s, _ = core.parse_roster_text("1. 张三\n2、李四\n3) 王五\n④ 赵六")
        self.assertEqual([x.name for x in s], ["张三", "李四", "王五", "赵六"])
        self.assertEqual([x.student_id for x in s], ["01", "02", "03", "04"])

    def test_phone_column_ignored(self):
        s, _ = core.parse_roster_text(
            "张三,3组,组长,13800138000\n李四,3组,,13900139000")
        self.assertEqual([x.student_id for x in s], ["01", "02"])
        self.assertTrue(s[0].is_leader)

    def test_long_student_id_kept(self):
        s, _ = core.parse_roster_text("学号,姓名\n20260101,张三")
        self.assertEqual(s[0].student_id, "20260101")


class TestLeaderWords(unittest.TestCase):
    def test_deputy_leader_and_star(self):
        s, _ = core.parse_roster_text("王五,第一组,副组长")
        self.assertTrue(s[0].is_leader)
        s, _ = core.parse_roster_text("李四\t第1组\t☆")
        self.assertTrue(s[0].is_leader)
        self.assertEqual(s[0].name, "李四")


class TestTitleRow(unittest.TestCase):
    def test_title_row_skipped_with_warning(self):
        s, w = core.parse_roster_text("一班名单\n张三\n李四")
        self.assertEqual([x.name for x in s], ["张三", "李四"])
        self.assertTrue(any("标题行" in x for x in w))

    def test_single_name_not_title(self):
        s, _ = core.parse_roster_text("张三")
        self.assertEqual(len(s), 1)


if __name__ == "__main__":
    unittest.main()
