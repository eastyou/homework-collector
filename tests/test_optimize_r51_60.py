"""第51-60轮优化测试：导出记录。临时目录真实生成文件并校验内容。"""
import csv
import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core
from core import Session, Student


def make_students():
    return [
        Student("01", "张三", "第1组", is_leader=True, status=core.STATUS_SUBMITTED),
        Student("02", "李四", "第1组", status=core.STATUS_PENDING),
        Student("03", "王五", "第2组", is_leader=True, status=core.STATUS_LATE),
        Student("04", "赵六", "第2组", status=core.STATUS_EXCUSED),
        Student("05", "钱七", "第2组", status=core.STATUS_PENDING),
    ]


class TestR51Filename(unittest.TestCase):
    def test_sanitize_illegal_reserved_and_long(self):
        self.assertEqual(core.sanitize_filename_part('数/学:练*习?"<>|'), "数_学_练_习")
        self.assertEqual(core.sanitize_filename_part("CON"), "CON_")
        self.assertEqual(core.sanitize_filename_part("com1"), "com1_")
        self.assertEqual(core.sanitize_filename_part("  作业...  "), "作业")
        self.assertEqual(core.sanitize_filename_part("///"), "未命名")
        self.assertLessEqual(len(core.sanitize_filename_part("长" * 100, 40)), 40)
        name = core.default_export_filename(
            Session("数/学", "练习册:第3/4页" + "长" * 60, "2026-12-29"), ext=".CSV!")
        self.assertTrue(name.startswith("2026-12-29_数_学_练习册_第3_4页"))
        self.assertTrue(name.endswith("_收作业记录.csv"))
        self.assertFalse(any(c in name for c in '\\/:*?"<>|'))

    def test_unique_numbering_in_real_dir(self):
        with tempfile.TemporaryDirectory() as d:
            base = "2026-12-29_数学_练习册_收作业记录.csv"
            self.assertEqual(os.path.basename(core.unique_export_path(d, base)), base)
            open(os.path.join(d, base), "w").close()
            open(os.path.join(d, base.replace(".csv", " (2).csv")), "w").close()
            got = core.unique_export_path(d, base)
            self.assertEqual(os.path.basename(got), base.replace(".csv", " (3).csv"))
            session = Session("数学", "练习册", "2026-12-29")
            self.assertEqual(core.suggested_export_filename(session, d),
                             base.replace(".csv", " (3).csv"))
            # 目录不存在时不编号、不崩
            self.assertEqual(core.suggested_export_filename(session, os.path.join(d, "nope")), base)


class TestR52FormulaInjection(unittest.TestCase):
    def test_safe_cell_rules(self):
        for bad in ("=2+2", "+cmd", "-2+3", "@SUM(A1)", "  =HYPERLINK(x)", "\t=1", "|calc", "%PATH%"):
            self.assertTrue(core.spreadsheet_safe_cell(bad).startswith("'"), bad)
        for good in ("张三", "第1组", "2026-12-29", "", "练习册第3页"):
            self.assertEqual(core.spreadsheet_safe_cell(good), good)

    def test_csv_and_xlsx_files_not_formula(self):
        students = [Student("01", "=2+2", "第1组"), Student("02", "@张三", "第1组")]
        session = Session("数学", "=危险作业", "2026-12-29")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.csv")
            core.write_csv(path, students, session)
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[1][2], "'=危险作业")
            self.assertEqual(rows[1][4], "'=2+2")
            self.assertEqual(rows[2][4], "'@张三")
            try:
                from openpyxl import load_workbook
            except ImportError:
                self.skipTest("openpyxl 未装")
            xpath = os.path.join(d, "out.xlsx")
            core.write_xlsx(xpath, students, session)
            ws = load_workbook(xpath).active
            self.assertEqual(ws.cell(row=2, column=5).value, "'=2+2")
            self.assertNotEqual(ws.cell(row=2, column=5).data_type, "f")


class TestR53XlsxStyle(unittest.TestCase):
    def test_column_widths_logic(self):
        widths = core.xlsx_column_widths(["学号", "作业"], [["01", "练习册第3页"], ["02", "长" * 40]])
        self.assertEqual(widths[0], 10)
        self.assertEqual(widths[1], 36)  # 超长夹取

    def test_xlsx_style_in_real_file(self):
        try:
            from openpyxl import load_workbook
        except ImportError:
            self.skipTest("openpyxl 未装")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.xlsx")
            n = core.write_xlsx(path, make_students(), Session("数学", "练习册", "2026-12-29"))
            self.assertEqual(n, 5)
            ws = load_workbook(path).active
            self.assertEqual(ws.freeze_panes, "A2")
            self.assertEqual(ws.auto_filter.ref, "A1:G6")
            self.assertEqual(ws.print_title_rows, "$1:$1")
            self.assertEqual(ws.page_setup.orientation, "landscape")
            self.assertEqual(ws.page_setup.fitToWidth, 1)
            self.assertTrue(ws.cell(row=1, column=1).font.bold)
            # 未交行(李四,第3行)红、迟交行(王五,第4行)黄、已交行无填充
            self.assertIn("FFC7CE", str(ws.cell(row=3, column=5).fill.start_color.rgb))
            self.assertIn("FFEB9C", str(ws.cell(row=4, column=5).fill.start_color.rgb))
            self.assertGreaterEqual(ws.column_dimensions["E"].width, 10)


def make_history():
    s1 = Session("数学", "练习册", "2026-12-28")
    s2 = Session("语文", "抄写", "2026-12-29")
    return [core.make_history_record(make_students(), s2),
            core.make_history_record(make_students(), s1),
            {"date": "2026-12-27", "subject": "英语", "homework": "单词",
             "pending_names": ["旧记录甲"]},  # 无 students 明细的旧记录
            "坏记录", {"students": "不是列表"}]


class TestR54HistoryExport(unittest.TestCase):
    def test_merged_rows_sorted_and_fallback(self):
        rows = core.history_export_rows(make_history())
        self.assertEqual(len(rows), 5 + 5 + 1)
        self.assertEqual(rows[0][:3], ["2026-12-27", "英语", "单词"])  # 按日期排序
        self.assertEqual(rows[0][4:], ["旧记录甲", "", "未交"])
        pending = core.history_export_rows(make_history(), only_pending=True)
        self.assertTrue(all(r[-1] == "未交" for r in pending))
        self.assertEqual(len(pending), 2 + 2 + 1)
        math_only = core.history_export_rows(make_history(), subject="数学")
        self.assertEqual(len(math_only), 5)
        self.assertTrue(all(r[1] == "数学" for r in math_only))

    def test_history_files_real(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "hist.csv")
            n = core.write_history_csv(path, make_history())
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(n, 11)
            self.assertEqual(rows[0], core.EXPORT_HEADERS)
            self.assertEqual(len(rows), 12)
            name = core.history_export_filename(make_history())
            self.assertTrue(name.startswith("2026-12-27至2026-12-29_"))
            try:
                import openpyxl  # noqa
            except ImportError:
                self.skipTest("openpyxl 未装")
            xpath = os.path.join(d, "hist.xlsx")
            self.assertEqual(core.write_history_xlsx(xpath, make_history(), only_pending=True), 5)


class TestR55GroupExport(unittest.TestCase):
    def test_plan_and_files_real(self):
        session = Session("数学", "练习册", "2026-12-29")
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "groups")
            plan = core.write_group_exports(make_students(), session, out)
            self.assertEqual([i["group"] for i in plan], ["第1组", "第2组"])
            self.assertEqual([i["count"] for i in plan], [2, 3])
            for item in plan:
                self.assertTrue(os.path.isfile(item["path"]))
                self.assertIn(item["group"], item["filename"])
                with open(item["path"], encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.reader(f))
                self.assertEqual(len(rows), item["count"] + 1)
                self.assertTrue(all(r[5] == item["group"] for r in rows[1:]))
            # 再导一次不覆盖旧文件，自动编号
            plan2 = core.write_group_exports(make_students(), session, out)
            self.assertTrue(all("(2)" in i["filename"] for i in plan2))
            self.assertEqual(len(os.listdir(out)), 4)

    def test_only_pending_skips_done_group(self):
        students = make_students()
        students[1].status = core.STATUS_SUBMITTED  # 第1组交齐
        with tempfile.TemporaryDirectory() as d:
            plan = core.write_group_exports(
                students, Session("数学", "练习册", "2026-12-29"), d, only_pending=True)
            self.assertEqual([i["group"] for i in plan], ["第2组"])
            self.assertEqual(plan[0]["count"], 1)  # 只有钱七未交


class TestR56ClipboardStyles(unittest.TestCase):
    def test_three_styles(self):
        session = Session("数学", "练习册", "2026-12-29")
        group = core.pending_clipboard_text(make_students(), session)
        self.assertIn("第1组：李四", group)
        self.assertIn("第2组：钱七", group)
        compact = core.pending_clipboard_text(make_students(), session, "compact")
        self.assertEqual(compact.count("\n"), 0)  # 一行发群
        self.assertIn("还有2人未交：李四、钱七", compact)
        numbered = core.pending_clipboard_text(make_students(), session, "numbered")
        self.assertIn("1. 李四（第1组）", numbered)
        self.assertIn("2. 钱七（第2组）", numbered)
        # 未知版式回退按组版；交齐时三版一致
        self.assertEqual(core.pending_clipboard_text(make_students(), session, "bogus"), group)
        done = [Student("01", "张三", status=core.STATUS_SUBMITTED)]
        for style in core.CLIPBOARD_STYLES:
            self.assertIn("全部交齐", core.pending_clipboard_text(done, session, style))


class TestR57VerifyExport(unittest.TestCase):
    def test_verify_rows_ok_and_tampered(self):
        session = Session("数学", "练习册", "2026-12-29")
        rows = core.export_rows(make_students(), session)
        result = core.verify_export_rows(rows, make_students(), session)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status_counts"], {"已交": 1, "未交": 2, "迟交": 1, "请假/免交": 1})
        tampered = [r[:] for r in rows[:-1]]  # 删一行
        bad = core.verify_export_rows(tampered, make_students(), session)
        self.assertFalse(bad["ok"])
        self.assertTrue(any("行数" in i or "缺学号" in i for i in bad["issues"]))

    def test_verify_csv_file_real_and_corrupt(self):
        session = Session("数学", "练习册", "2026-12-29")
        students = make_students() + [Student("06", "=公式名", "第1组")]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.csv")
            core.write_csv(path, students, session)
            self.assertTrue(core.verify_csv_export(path, students, session)["ok"])
            with open(path, "wb") as f:  # 篡改：无BOM+少行
                f.write("日期,科目\n2026-12-29,数学\n".encode("utf-8"))
            bad = core.verify_csv_export(path, students, session)
            self.assertFalse(bad["ok"])
            self.assertTrue(any("BOM" in i for i in bad["issues"]))
            missing = core.verify_csv_export(os.path.join(d, "nope.csv"), students, session)
            self.assertFalse(missing["ok"])


class TestR58ExportDir(unittest.TestCase):
    def test_resolve_fallback_chain(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, "Desktop"))
            saved = os.path.join(home, "exports")
            os.makedirs(saved)
            r = core.resolve_export_dir(saved, home=home)
            self.assertEqual((r["path"], r["source"], r["changed"]), (saved, "saved", False))
            # 存的是文件路径 → 回退父目录
            f = os.path.join(saved, "a.csv"); open(f, "w").close()
            r = core.resolve_export_dir(f, home=home)
            self.assertEqual((r["path"], r["source"]), (saved, "saved_parent"))
            # 目录被删（U盘拔了）→ 回退桌面
            r = core.resolve_export_dir(os.path.join(home, "gone", "deep"), home=home)
            self.assertEqual(r["source"], "desktop")
            self.assertTrue(r["changed"])
            # 空记忆 → 桌面；无桌面 → 主目录
            self.assertEqual(core.resolve_export_dir("", home=home)["source"], "desktop")
            os.rmdir(os.path.join(home, "Desktop"))
            self.assertEqual(core.resolve_export_dir("", home=home)["path"], home)


class TestR59OpenFolder(unittest.TestCase):
    def test_command_construction(self):
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "带 空格,逗号.csv")
            open(f, "w").close()
            cmd = core.open_folder_command(f, platform="win32")
            self.assertEqual(cmd[0], "explorer.exe")
            self.assertEqual(cmd[1], f"/select,{os.path.abspath(f)}")  # 整体一个参数
            self.assertEqual(core.open_folder_command(d, platform="win32"),
                             ["explorer.exe", os.path.abspath(d)])
            gone = os.path.join(d, "已删除.csv")
            self.assertEqual(core.open_folder_command(gone, platform="win32")[1],
                             os.path.abspath(d))  # 文件已删→打开其父目录
            self.assertEqual(core.open_folder_command(f, platform="darwin")[:2], ["open", "-R"])
            self.assertEqual(core.open_folder_command(f, platform="linux"),
                             ["xdg-open", os.path.abspath(d)])


class TestR60WeeklyReport(unittest.TestCase):
    def test_weekly_data_math(self):
        today = date(2026, 12, 29)
        history = make_history() + [
            {"date": "2026-12-01", "subject": "数学", "homework": "旧作业",
             "students": [{"student_id": "02", "name": "李四", "group": "第1组",
                           "status": "pending"}]},  # 超出7天不计
            {"date": "坏日期", "subject": "数学", "homework": "x", "students": []}]
        data = core.weekly_report_data(history, days=7, today=today)
        self.assertEqual(data["session_count"], 3)  # 27/28/29三场
        # 每场 due=4, done=2 → 整体50%
        self.assertEqual(data["overall_rate_percent"], 50.0)
        self.assertEqual(data["total_pending"], 2 + 2 + 0)  # 旧记录无stats按明细重算 pending_names不计入场次统计
        names = [e["name"] for e in data["ranking"]]
        self.assertIn("李四", names)
        self.assertIn("钱七", names)

    def test_weekly_files_and_text_real(self):
        today = date(2026, 12, 29)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "周报.csv")
            data = core.write_weekly_report_csv(path, make_history(), today=today)
            raw = open(path, "rb").read()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            text = raw.decode("utf-8-sig")
            self.assertIn("收作业周报", text)
            self.assertIn("日期,科目,作业", text)
            self.assertIn("未交/迟交排行", text)
            self.assertIn("李四", text)
            self.assertEqual(data["session_count"], 3)
        brief = core.weekly_report_text(make_history(), today=today)
        self.assertIn("整体完成率50.0%", brief)
        self.assertIn("未交较多", brief)
        empty = core.weekly_report_text([], today=today)
        self.assertIn("全部交齐", empty)


if __name__ == "__main__":
    unittest.main()
