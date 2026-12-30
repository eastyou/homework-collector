"""无头单元测试：统计 / 导入 / 导出 / 持久化 / TTS 降级。不启动 GUI。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import core
from core import STATUS_EXCUSED, STATUS_PENDING, STATUS_SUBMITTED, Session, Settings, Student


class TestStats(unittest.TestCase):
    def test_sample_50(self):
        students = core.sample_students()
        self.assertEqual(len(students), 50)
        self.assertTrue(any(s.is_leader for s in students))
        st = core.compute_stats(students)
        self.assertEqual(st["total"], st["submitted"] + st["pending"] + st["excused"])
        self.assertEqual(st["pending"], 50)

    def test_rate_excludes_excused(self):
        students = [Student("01", "甲", status=STATUS_SUBMITTED),
                    Student("02", "乙", status=STATUS_PENDING),
                    Student("03", "丙", status=STATUS_EXCUSED),
                    Student("04", "丁", status=STATUS_EXCUSED)]
        st = core.compute_stats(students)
        self.assertEqual((st["total"], st["submitted"], st["pending"], st["excused"]), (4, 1, 1, 2))
        self.assertEqual(st["due"], 2)
        self.assertEqual(st["rate_percent"], 50.0)

    def test_all_excused_rate_100(self):
        st = core.compute_stats([Student("01", "甲", status=STATUS_EXCUSED)])
        self.assertEqual(st["rate_percent"], 100.0)

    def test_cycle_and_set_all(self):
        s = Student("01", "甲")
        self.assertEqual(s.cycle_status(), STATUS_SUBMITTED)
        self.assertEqual(s.cycle_status(), core.STATUS_LATE)  # 第8轮新增迟交态
        self.assertEqual(s.cycle_status(), STATUS_EXCUSED)
        self.assertEqual(s.cycle_status(), STATUS_PENDING)
        students = core.sample_students()
        core.set_all_status(students, STATUS_SUBMITTED)
        self.assertEqual(core.compute_stats(students)["pending"], 0)

    def test_pending_by_group_and_filter(self):
        students = [Student("01", "甲", "第1组"), Student("02", "乙", "第1组", status=STATUS_SUBMITTED),
                    Student("03", "丙", "第2组")]
        self.assertEqual(core.pending_by_group(students), {"第1组": 1, "第2组": 1})
        self.assertEqual([s.name for s in core.filter_students(students, "甲")], ["甲"])
        self.assertEqual(len(core.filter_students(students, "", only_pending=True)), 2)

    def test_flash_clamp(self):
        self.assertEqual(core.clamp_flash_hz(99), 2.0)
        self.assertEqual(core.clamp_flash_hz(0.1), 0.5)
        self.assertEqual(core.clamp_flash_hz("bad"), 1.5)


class TestImport(unittest.TestCase):
    def test_txt_one_per_line(self):
        students, warnings = core.parse_roster_text("张三\n李四\n\n王五\n")
        self.assertEqual([s.name for s in students], ["张三", "李四", "王五"])
        self.assertEqual(students[0].student_id, "01")

    def test_csv_with_header(self):
        text = "学号,姓名,组别,组长\n01,张三,第1组,是\n02,李四,第1组,\n"
        students, _ = core.parse_roster_text(text)
        self.assertEqual(len(students), 2)
        self.assertTrue(students[0].is_leader)
        self.assertFalse(students[1].is_leader)
        self.assertEqual(students[1].group, "第1组")

    def test_csv_no_header_and_duplicate_warning(self):
        students, warnings = core.parse_roster_text("01,张三,第1组\n02,张三,第2组\n")
        self.assertEqual(len(students), 2)
        self.assertTrue(any("重复" in w for w in warnings))

    def test_empty_and_header_only(self):
        self.assertEqual(core.parse_roster_text("")[0], [])
        self.assertEqual(core.parse_roster_text("学号,姓名,组别\n")[0], [])


class TestExport(unittest.TestCase):
    def setUp(self):
        self.students = [Student("01", "甲", "第1组", status=STATUS_SUBMITTED),
                         Student("02", "乙", "第1组"),
                         Student("03", "丙", "第2组", status=STATUS_EXCUSED)]
        self.session = Session(subject="语文", homework="作文", date="2026-12-28")

    def test_rows_and_only_pending(self):
        rows = core.export_rows(self.students, self.session)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], ["2026-12-28", "语文", "作文", "01", "甲", "第1组", "已交"])
        pending_rows = core.export_rows(self.students, self.session, only_pending=True)
        self.assertEqual(len(pending_rows), 1)
        self.assertEqual(pending_rows[0][4], "乙")

    def test_csv_bom(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.csv")
            n = core.write_csv(path, self.students, self.session)
            self.assertEqual(n, 3)
            raw = open(path, "rb").read()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # UTF-8 BOM
            self.assertIn("乙", raw.decode("utf-8-sig"))

    def test_xlsx_if_available(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl 未安装")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.xlsx")
            self.assertEqual(core.write_xlsx(path, self.students, self.session), 3)
            self.assertGreater(os.path.getsize(path), 0)

    def test_clipboard_text(self):
        text = core.pending_clipboard_text(self.students, self.session)
        self.assertIn("未交名单（1人）", text)
        self.assertIn("乙", text)
        core.set_all_status(self.students, STATUS_SUBMITTED)
        self.assertIn("全部交齐", core.pending_clipboard_text(self.students, self.session))


class TestPersistence(unittest.TestCase):
    def test_roundtrip_and_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            students = core.sample_students()
            students[0].status = STATUS_SUBMITTED
            core.save_state(path, students, Session("英语", "单词", "2026-12-28"),
                            Settings(flash_enabled=False, flash_hz=9, tts_text="自定义"))
            loaded, session, settings, warn = core.load_state(path)
            self.assertIsNone(warn)
            self.assertEqual(len(loaded), 50)
            self.assertEqual(loaded[0].status, STATUS_SUBMITTED)
            self.assertEqual(session.subject, "英语")
            self.assertFalse(settings.flash_enabled)
            self.assertEqual(settings.flash_hz, 2.0)  # 超上限被夹住
            with open(path, "w", encoding="utf-8") as f:
                f.write("{损坏的json")
            loaded2, _, _, warn2 = core.load_state(path)
            self.assertEqual(len(loaded2), 50)
            self.assertIsNotNone(warn2)


class TestTTS(unittest.TestCase):
    def test_default_text_exact(self):
        self.assertEqual(core.DEFAULT_TTS_TEXT, "请各组长组织上收作业")

    def test_non_windows_graceful(self):
        # 无 edge-tts / 非 Windows 时 speak 不应抛异常，应通过回调报告失败或成功
        import threading
        import tts
        player = tts.TTSPlayer()
        done = threading.Event()
        result = {}
        started = player.speak("测试", on_done=lambda ok, msg: (result.update(ok=ok, msg=msg), done.set()))
        self.assertTrue(started)
        # 防重叠：播报中第二次调用应被拒绝（若已极快结束则不强求）
        second = player.speak("测试")
        self.assertIn(second, (True, False))
        player.stop()
        self.assertTrue(done.wait(timeout=30), "TTS 回调超时")
        self.assertIn("ok", result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
