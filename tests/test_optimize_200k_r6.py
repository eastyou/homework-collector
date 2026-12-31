"""200K 第6轮：播报读法/状态入口一致性/脏参数/导入学号重复。"""
import math
import unittest

import core
import tts
from core import Student


class TestSpokenNumbers(unittest.TestCase):
    def test_decimal_minutes_not_half_converted(self):
        self.assertEqual(tts.spoken_number_text("还剩2.5分钟"), "还剩二点五分钟")
        self.assertEqual(tts.spoken_number_text("0.5分钟"), "零点五分钟")

    def test_percent(self):
        self.assertEqual(tts.spoken_number_text("完成率85%"), "完成率百分之八十五")
        self.assertEqual(tts.spoken_number_text("完成率85.5％"), "完成率百分之八十五点五")

    def test_range(self):
        self.assertEqual(tts.spoken_number_text("第3-5组"), "第三至五组")

    def test_year_and_id_untouched(self):
        self.assertEqual(tts.spoken_number_text("2026年学号01"), "2026年学号01")


class TestTtsSanitizeDirty(unittest.TestCase):
    def test_bool_nan_inf_fall_back(self):
        for v in (True, None, math.nan, math.inf, -math.inf):
            self.assertEqual(tts.sanitize_tts_text(v), core.DEFAULT_TTS_TEXT, v)

    def test_url_and_emoji_not_spoken(self):
        out = tts.sanitize_tts_text("请看 https://example.com/a?b=1 😀 未交名单")
        self.assertNotIn("http", out)
        self.assertIn("未交名单", out)

    def test_dirty_max_chars(self):
        for v in (None, "x", math.nan, True):
            self.assertTrue(tts.sanitize_tts_text("你好世界", v))
            self.assertTrue(tts.split_tts_segments("你好世界这是一个测试", v))


class TestNumberToChineseDirty(unittest.TestCase):
    def test_dirty_returns_empty(self):
        for v in (True, None, math.nan, math.inf, 3.9, "x"):
            self.assertEqual(core.number_to_chinese(v), "", v)

    def test_integral_float_and_str(self):
        self.assertEqual(core.number_to_chinese(12.0), "十二")
        self.assertEqual(core.number_to_chinese("12"), "十二")


class TestChineseStatusEntrypoints(unittest.TestCase):
    def test_set_all_and_group_chinese(self):
        students = [Student("01", "张三", group="第1组")]
        self.assertEqual(core.set_group_status(students, "第1组", "已交"), 1)
        self.assertEqual(students[0].status, core.STATUS_SUBMITTED)
        core.set_all_status(students, "没交")
        self.assertEqual(students[0].status, core.STATUS_PENDING)
        with self.assertRaises(ValueError):
            core.set_all_status(students, "bogus")

    def test_rollcall_mark_chinese_and_pending_rejected(self):
        students = [Student("01", "张三")]
        rc = core.RollCall(students)
        with self.assertRaises(ValueError):
            rc.mark(students, "未交")
        rc.mark(students, "√")
        self.assertEqual(students[0].status, core.STATUS_SUBMITTED)


class TestDirtyParamsAndImportDup(unittest.TestCase):
    def test_suggest_group_dirty_size(self):
        for v in (math.nan, "x", None, True):
            plan = core.suggest_group_plan([Student("01", "甲")], v)
            self.assertTrue(2 <= plan["group_size"] <= 20, v)

    def test_import_duplicate_ids_reported(self):
        pv = core.import_preview([], [Student("01", "甲"), Student("01", "乙")])
        self.assertEqual(pv["duplicate_ids"], ["01"])
        text = core.import_preview_text(
            [], [Student("01", "甲"), Student("01", "乙")], max_items=None)
        self.assertIn("学号重复", text)

    def test_import_text_dirty_max_items(self):
        for v in (0, -1, None, "x", math.nan):
            self.assertIn("确定导入？",
                          core.import_preview_text([], [Student("01", "甲")],
                                                   ["w"], max_items=v))


if __name__ == "__main__":
    unittest.main()
