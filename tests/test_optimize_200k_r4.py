"""200K 第4轮：存档健壮性（BOM/GBK、中文状态、学号规范化、班级重名）。"""
import json
import os
import tempfile
import unittest

import core


def _write(tmp, raw: bytes) -> str:
    path = os.path.join(tmp, "data.json")
    with open(path, "wb") as f:
        f.write(raw)
    return path


class TestStateEncoding(unittest.TestCase):
    def test_bom_state_loads_real_roster(self):
        data = {"students": [{"student_id": "01", "name": "张三"}]}
        raw = b"\xef\xbb\xbf" + json.dumps(data, ensure_ascii=False).encode()
        with tempfile.TemporaryDirectory() as tmp:
            loaded = core.load_all_state(_write(tmp, raw))
        self.assertTrue(loaded["file_ok"])
        self.assertEqual([s.name for s in loaded["students"]], ["张三"])

    def test_gbk_state_loads_real_roster(self):
        data = {"students": [{"student_id": "01", "name": "张三"}]}
        raw = json.dumps(data, ensure_ascii=False).encode("gbk")
        with tempfile.TemporaryDirectory() as tmp:
            loaded = core.load_all_state(_write(tmp, raw))
            self.assertEqual(core.load_history(_write(tmp, raw)), [])
        self.assertTrue(loaded["file_ok"])
        self.assertEqual([s.name for s in loaded["students"]], ["张三"])

    def test_startup_check_accepts_bom(self):
        data = {"students": [{"student_id": "01", "name": "张三"}]}
        raw = b"\xef\xbb\xbf" + json.dumps(data, ensure_ascii=False).encode()
        with tempfile.TemporaryDirectory() as tmp:
            result = core.startup_self_check(_write(tmp, raw))
        check = [c for c in result["checks"] if c["name"] == "数据文件"][0]
        self.assertTrue(check["ok"])


class TestSanitizeStudents(unittest.TestCase):
    def test_chinese_statuses_recognized(self):
        clean, _ = core.sanitize_state_data({"students": [
            {"student_id": "01", "name": "甲", "status": "已交"},
            {"student_id": "02", "name": "乙", "status": "请假"},
            {"student_id": "03", "name": "丙", "status": "√"},
            {"student_id": "04", "name": "丁", "status": "晚交"},
            {"student_id": "05", "name": "戊", "status": "没交"},
        ]})
        self.assertEqual([s["status"] for s in clean["students"]],
                         ["submitted", "excused", "submitted", "late", "pending"])

    def test_unknown_status_still_pending(self):
        clean, repairs = core.sanitize_state_data(
            {"students": [{"student_id": "01", "name": "甲", "status": "??"}]})
        self.assertEqual(clean["students"][0]["status"], "pending")
        self.assertTrue(any("非法状态" in r for r in repairs))

    def test_student_constructor_chinese_status(self):
        self.assertEqual(core.Student("01", "甲", status="已交").status, "submitted")

    def test_id_float_fullwidth_dedup(self):
        clean, _ = core.sanitize_state_data({"students": [
            {"student_id": 1.0, "name": "甲"},
            {"student_id": "０２", "name": "乙"},
            {"student_id": "1", "name": "丙"},  # 与 01 规范化后冲突→重编号
        ]})
        ids = [s["student_id"] for s in clean["students"]]
        self.assertEqual(ids[:2], ["01", "02"])
        self.assertEqual(len(set(ids)), 3)

    def test_group_normalized_and_capped(self):
        clean, _ = core.sanitize_state_data({"students": [
            {"student_id": "01", "name": "甲", "group": "第三组"},
            {"student_id": "02", "name": "乙", "group": "x" * 500},
        ]})
        self.assertEqual(clean["students"][0]["group"], "第3组")
        self.assertLessEqual(len(clean["students"][1]["group"]), 30)


class TestSanitizeMisc(unittest.TestCase):
    def test_profile_name_collision_keeps_both(self):
        clean, repairs = core.sanitize_state_data({"profiles": {
            "一班": {"students": [{"student_id": "01", "name": "甲"}]},
            " 一班 ": {"students": [{"student_id": "01", "name": "乙"}]},
        }})
        self.assertEqual(sorted(clean["profiles"]), ["一班", "一班（2）"])
        self.assertTrue(any("重名" in r for r in repairs))

    def test_session_date_with_time_and_slashes(self):
        clean, _ = core.sanitize_state_data(
            {"session": {"date": "2026-12-31T10:00:00"}})
        self.assertEqual(clean["session"]["date"], "2026-12-31")
        self.assertEqual(core.Session(date="2026/12/31").date, "2026-12-31")

    def test_version_bool_reset(self):
        clean, _ = core.sanitize_state_data({"version": True, "students": []})
        self.assertEqual(clean["version"], 2)


if __name__ == "__main__":
    unittest.main()
