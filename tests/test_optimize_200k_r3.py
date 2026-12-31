# -*- coding: utf-8 -*-
"""200K 第3轮：导出健壮性（工作表名/控制字符/公式绕过/历史文件名/超长单元格）。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core  # noqa: E402


class TestSheetTitle(unittest.TestCase):
    def test_bracket_group_title(self):
        self.assertEqual(core.sanitize_sheet_title("[第1组]收作业记录"), "第1组 收作业记录")

    def test_all_illegal_chars_and_quotes(self):
        self.assertEqual(core.sanitize_sheet_title("'a/b\\c?d*e[f]g:h'"), "a b c d e f g h")

    def test_length_and_fallback(self):
        self.assertLessEqual(len(core.sanitize_sheet_title("组" * 50)), 31)
        self.assertEqual(core.sanitize_sheet_title("[]:*?"), "收作业记录")
        self.assertEqual(core.sanitize_sheet_title(""), "收作业记录")

    def test_group_xlsx_bracket_group_no_crash(self):
        with tempfile.TemporaryDirectory() as d:
            s = [core.Student("01", "张三", "[红队]")]
            plan = core.write_group_exports(s, core.Session(), d, ext="xlsx")
            self.assertEqual(len(plan), 1)
            self.assertTrue(os.path.exists(plan[0]["path"]))


class TestIllegalCellChars(unittest.TestCase):
    def test_control_and_surrogate_stripped(self):
        self.assertEqual(core.spreadsheet_safe_cell("张\x01三\x0b"), "张三")
        self.assertEqual(core.spreadsheet_safe_cell("a\ud800b"), "ab")
        self.assertEqual(core.spreadsheet_safe_cell("a\tb\nc"), "a\tb\nc")  # 合法空白保留

    def test_xlsx_control_chars_no_crash(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.xlsx")
            n = core.write_rows_xlsx(p, core.EXPORT_HEADERS,
                                     [["2026-12-31", "数学", "作业\x01", "01",
                                       "张\x0b三", "", "未交"]])
            self.assertEqual(n, 1)
            self.assertGreater(os.path.getsize(p), 0)

    def test_csv_surrogate_writes(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.csv")
            s = [core.Student("01", "张三")]
            sess = core.Session(homework="作业\ud800")
            self.assertEqual(core.write_csv(p, s, sess), 1)
            self.assertTrue(core.verify_csv_export(p, s, sess)["ok"])

    def test_xlsx_long_cell_truncated(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.xlsx")
            core.write_rows_xlsx(p, ["h"], [["x" * 40000]])
            from openpyxl import load_workbook
            ws = load_workbook(p).active
            self.assertEqual(len(ws["A2"].value), 32767)


class TestFormulaBypass(unittest.TestCase):
    def test_invisible_leads_blocked(self):
        for bad in ("\x0b=cmd", "\x0c=cmd", "\ufeff=cmd", "\u200b=cmd",
                    "\u00a0=cmd", "\u3000@cmd", "\ufeff +cmd"):
            self.assertTrue(core.spreadsheet_safe_cell(bad).startswith("'"), repr(bad))

    def test_normal_text_untouched(self):
        self.assertEqual(core.spreadsheet_safe_cell("\ufeff张三"), "\ufeff张三")
        self.assertEqual(core.spreadsheet_safe_cell("第3组"), "第3组")


class TestHistoryFilename(unittest.TestCase):
    def test_slash_and_traversal_dates_ignored(self):
        name = core.history_export_filename(
            [{"date": "2026/12/31"}, {"date": "../../etc"}])
        self.assertNotIn("/", name)
        self.assertNotIn("..", name)
        self.assertEqual(name, "全部场次_历史收作业记录.csv")

    def test_valid_span_kept(self):
        name = core.history_export_filename(
            [{"date": "2026-12-29"}, {"date": "bad"}, {"date": "2026-12-22"}],
            only_pending=True, ext="xlsx")
        self.assertEqual(name, "2026-12-22至2026-12-29_全部场次_历史未交名单.xlsx")


if __name__ == "__main__":
    unittest.main()
