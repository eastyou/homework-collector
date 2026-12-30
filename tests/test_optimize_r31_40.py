"""第31–40轮优化测试：持久化、异常恢复与防呆。"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core
from core import Session, Settings, Student


class TestR31AtomicWrite(unittest.TestCase):
    def test_creates_parent_dir_and_no_tmp_residue(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "deep", "data.json")
            core.save_state(path, core.sample_students(), Session(), Settings())
            loaded, _, _, warn = core.load_state(path)
            self.assertIsNone(warn)
            self.assertEqual(len(loaded), 50)
            residue = [n for n in os.listdir(os.path.dirname(path)) if n.startswith(".tmp-")]
            self.assertEqual(residue, [])

    def test_replace_failure_keeps_old_file_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            core.atomic_write_text(path, "旧内容")
            with mock.patch("core.os.replace", side_effect=OSError("模拟断电/占用")):
                with self.assertRaises(OSError):
                    core.atomic_write_text(path, "新内容")
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "旧内容")
            self.assertEqual([n for n in os.listdir(d) if n.startswith(".tmp-")], [])


class TestR32BackupRotation(unittest.TestCase):
    def test_rotation_keeps_newest_n_and_throttles(self):
        from datetime import datetime, timedelta
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            core.save_state(path, core.sample_students(), Session(), Settings())
            self.assertEqual(core.list_backups(path), [])  # 首次保存无旧档可备份
            t0 = datetime(2026, 12, 29, 21, 0, 0)
            first = core.maybe_backup_state(path, keep=3, min_interval=600, now=t0)
            self.assertIsNotNone(first)
            # 节流：10 分钟内再备份被跳过
            self.assertIsNone(core.maybe_backup_state(
                path, keep=3, min_interval=600, now=t0 + timedelta(seconds=60)))
            # 备份文件 mtime 是真实当前时间，节流判断用它；后续用 min_interval=0 测轮换
            for i in range(1, 6):
                core.maybe_backup_state(path, keep=3, min_interval=0,
                                        now=t0 + timedelta(minutes=20 * i))
            backups = core.list_backups(path)
            self.assertEqual(len(backups), 3)
            self.assertIn("224000", os.path.basename(backups[0]))  # 最新一份在最前

    def test_corrupt_file_not_backed_up_and_save_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{损坏")
            self.assertIsNone(core.maybe_backup_state(path, min_interval=0))
            core.save_state(path, core.sample_students(), Session(), Settings())
            self.assertEqual(core.list_backups(path), [])
            self.assertEqual(len(core.load_state(path)[0]), 50)


class TestR33RestoreBackup(unittest.TestCase):
    def _make_with_backup(self, d):
        path = os.path.join(d, "data.json")
        students = [Student("01", "真实学生甲", "第1组", True, core.STATUS_SUBMITTED),
                    Student("02", "真实学生乙", "第1组")]
        core.save_state(path, students, Session("语文", "生字"), Settings())
        core.maybe_backup_state(path, min_interval=0)
        return path

    def test_corrupt_main_recovers_real_roster_from_backup(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._make_with_backup(d)
            with open(path, "w", encoding="utf-8") as f:
                f.write("{半截json")
            loaded, session, _, warn = core.load_state(path)
            self.assertEqual([s.name for s in loaded], ["真实学生甲", "真实学生乙"])
            self.assertEqual(loaded[0].status, core.STATUS_SUBMITTED)
            self.assertEqual(session.subject, "语文")
            self.assertIn("备份", warn)

    def test_restore_rejects_bad_backup_and_keeps_main(self):
        with tempfile.TemporaryDirectory() as d:
            path = self._make_with_backup(d)
            bad = os.path.join(d, "bad.json")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("[1,2,3]")
            ok, _ = core.restore_backup(path, bad)
            self.assertFalse(ok)
            self.assertEqual(core.load_state(path)[0][0].name, "真实学生甲")
            ok2, msg2 = core.restore_backup(os.path.join(d, "不存在", "data.json"))
            self.assertFalse(ok2)
            self.assertIn("没有", msg2)


class TestR34Sanitize(unittest.TestCase):
    def test_dirty_archive_self_heals_with_report(self):
        dirty = {
            "students": [
                {"student_id": "01", "name": "甲", "group": "第1组",
                 "is_leader": "false", "status": "submitted"},
                {"student_id": "01", "name": "乙", "status": "乱填的状态"},
                {"student_id": "", "name": "丙", "is_leader": "是"},
                {"name": ""}, "不是字典", None,
            ],
            "session": {"subject": 123, "homework": None, "date": "昨天"},
            "settings": "坏了", "history": {"不是": "列表"},
            "profiles": {"一班": {"students": [{"student_id": "01", "name": "丁"},
                                               {"student_id": "01", "name": "戊"}]},
                         "坏班": 42},
            "current_class": 999,
        }
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(dirty, f, ensure_ascii=False)
            loaded, session, settings, warn = core.load_state(path)
            self.assertEqual([s.name for s in loaded], ["甲", "乙", "丙"])
            self.assertEqual(len({s.student_id for s in loaded}), 3)  # 学号已去重
            self.assertFalse(loaded[0].is_leader)   # "false" 不再被当 True
            self.assertTrue(loaded[2].is_leader)
            self.assertEqual(loaded[1].status, core.STATUS_PENDING)
            self.assertEqual(session.subject, "123")
            from datetime import date
            self.assertEqual(session.date, date.today().isoformat())
            self.assertIn("自动修复", warn)
            profiles, current = core.load_profiles(path)
            ids = [s["student_id"] for s in profiles["一班"]["students"]]
            self.assertEqual(len(set(ids)), 2)
            self.assertNotIn("坏班", profiles)
            self.assertEqual(core.load_history(path), [])

    def test_old_archive_without_optional_fields_no_warning(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"students": [{"student_id": "01", "name": "甲"}]}, f,
                          ensure_ascii=False)
            loaded, _, _, warn = core.load_state(path)
            self.assertEqual(len(loaded), 1)
            self.assertIsNone(warn)  # 旧版本缺字段不算损坏


class TestR35SettingsClamp(unittest.TestCase):
    def test_nan_and_garbage_clamps(self):
        nan, inf = float("nan"), float("inf")
        self.assertEqual(core.clamp_flash_hz(nan), 1.5)   # 不再变上限 2Hz
        self.assertEqual(core.clamp_flash_hz(inf), 2.0)
        self.assertEqual(core.clamp_flash_hz(-inf), 0.5)
        self.assertEqual(core.clamp_flash_hz("1.8"), 1.8)
        self.assertEqual(core.clamp_flash_hz(True), 1.5)
        self.assertEqual(core.clamp_tts_rate(nan), 0)
        self.assertEqual(core.clamp_tts_rate("30"), 30)
        self.assertEqual(core.clamp_tts_rate(999), 50)
        self.assertEqual(core.deadline_from(1000, nan), 1300)  # NaN 回默认 5 分钟
        self.assertEqual(core.clamp_countdown_minutes("abc"), 5)

    def test_settings_and_session_sanitized_on_construct(self):
        s = Settings(flash_enabled="false", flash_hz=float("nan"), tts_text=123,
                     tts_rate="快", tts_voice="乱填音色", last_export_dir=42)
        self.assertFalse(s.flash_enabled)
        self.assertEqual(s.flash_hz, 1.5)
        self.assertEqual(s.tts_text, core.DEFAULT_TTS_TEXT)
        self.assertEqual(s.tts_rate, 0)
        self.assertEqual(s.tts_voice, "zh-CN-XiaoxiaoNeural")
        self.assertEqual(s.last_export_dir, "")
        s2 = Settings(tts_text="x" * 500, tts_voice="zh-CN-YunxiNeural")
        self.assertEqual(len(s2.tts_text), 200)
        self.assertEqual(s2.tts_voice, "zh-CN-YunxiNeural")
        sess = Session(subject=None, homework="  ", date="2026-13-45")
        self.assertEqual(sess.subject, "数学")
        self.assertEqual(sess.homework, "今日作业")
        from datetime import date
        self.assertEqual(sess.date, date.today().isoformat())


class TestR36SaveFallback(unittest.TestCase):
    def test_primary_unwritable_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            primary = os.path.join(d, "data.json")
            os.makedirs(primary)  # 主路径被目录占用，写入必然失败（模拟只读/占用）
            fallback_dir = os.path.join(d, "fallback")
            result = core.save_state_with_fallback(
                primary, core.sample_students(), Session(), Settings(),
                fallback_dir=fallback_dir)
            self.assertTrue(result["ok"])
            self.assertTrue(result["degraded"])
            self.assertIn("备用位置", result["message"])
            loaded, _, _, warn = core.load_state(result["path"])
            self.assertEqual(len(loaded), 50)
            self.assertIsNone(warn)

    def test_both_fail_reports_without_raising_and_primary_ok(self):
        with tempfile.TemporaryDirectory() as d:
            primary = os.path.join(d, "data.json")
            os.makedirs(primary)
            blocker = os.path.join(d, "blocker")
            with open(blocker, "w") as f:
                f.write("x")
            result = core.save_state_with_fallback(
                primary, core.sample_students(), Session(), Settings(),
                fallback_dir=os.path.join(blocker, "sub"))
            self.assertFalse(result["ok"])
            self.assertIn("请勿关程序", result["message"])
            ok_path = os.path.join(d, "ok", "data.json")
            result2 = core.save_state_with_fallback(
                ok_path, core.sample_students(), Session(), Settings(),
                fallback_dir=os.path.join(d, "fb"))
            self.assertTrue(result2["ok"])
            self.assertFalse(result2["degraded"])


class TestR37InstanceLock(unittest.TestCase):
    def test_second_instance_conflicts_stale_takes_over(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            first = core.acquire_instance_lock(path, pid=111, now=1000)
            self.assertTrue(first["acquired"])
            second = core.acquire_instance_lock(path, pid=222, now=1010)
            self.assertTrue(second["conflict"])
            self.assertFalse(second["acquired"])
            self.assertIn("互相覆盖", second["message"])
            # 心跳刷新后仍冲突；心跳停了超 120 秒可接管
            self.assertTrue(core.heartbeat_instance_lock(path, pid=111, now=1100))
            self.assertTrue(core.acquire_instance_lock(path, pid=222, now=1150)["conflict"])
            takeover = core.acquire_instance_lock(path, pid=222, now=1300)
            self.assertTrue(takeover["acquired"])
            self.assertIn("接管", takeover["message"])

    def test_release_only_own_and_corrupt_lock_takeover(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            core.acquire_instance_lock(path, pid=111, now=1000)
            self.assertFalse(core.release_instance_lock(path, pid=222))
            self.assertTrue(os.path.exists(core.lock_path_for(path)))
            self.assertTrue(core.release_instance_lock(path, pid=111))
            self.assertFalse(os.path.exists(core.lock_path_for(path)))
            with open(core.lock_path_for(path), "w", encoding="utf-8") as f:
                f.write("坏锁")
            self.assertTrue(core.acquire_instance_lock(path, pid=333, now=2000)["acquired"])
            self.assertFalse(core.heartbeat_instance_lock(path, pid=999, now=2010))


class TestR38ErrorLog(unittest.TestCase):
    def test_append_and_rotation(self):
        from datetime import datetime
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "app.log")
            now = datetime(2026, 12, 29, 21, 30, 0)
            for i in range(80):
                ok = core.append_error_log(log, f"第{i}条异常\n第二行",
                                           max_bytes=1024, keep=2, now=now)
                self.assertTrue(ok)
            self.assertTrue(os.path.exists(log + ".1"))
            self.assertTrue(os.path.exists(log + ".2"))
            self.assertFalse(os.path.exists(log + ".3"))
            with open(log, encoding="utf-8") as f:
                content = f.read()
            self.assertIn("[2026-12-29 21:30:00] 第79条异常 | 第二行", content)
            self.assertLessEqual(os.path.getsize(log), 1024 + 100)

    def test_unwritable_log_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            log_dir = os.path.join(d, "app.log")
            os.makedirs(log_dir)  # 日志路径被目录占用
            self.assertFalse(core.append_error_log(log_dir, "写不进去"))
            self.assertEqual(core.log_path_for(os.path.join(d, "data.json")),
                             os.path.join(d, "app.log"))


class TestR39SelfCheck(unittest.TestCase):
    def test_healthy_and_first_run(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            report = core.startup_self_check(path)
            self.assertTrue(report["ok"], report["summary"])
            self.assertIn("首次使用", report["checks"][1]["detail"])
            core.save_state(path, core.sample_students(), Session(), Settings())
            report2 = core.startup_self_check(path)
            self.assertTrue(report2["ok"], report2["summary"])
            self.assertEqual(len(report2["checks"]), 5)

    def test_corrupt_data_and_unwritable_dir_reported(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{损坏")
            report = core.startup_self_check(path)
            self.assertFalse(report["ok"])
            self.assertIn("数据文件", report["summary"])
            blocker = os.path.join(d, "blocker")
            with open(blocker, "w") as f:
                f.write("x")
            report2 = core.startup_self_check(os.path.join(blocker, "data.json"))
            self.assertFalse(report2["checks"][0]["ok"])  # 数据目录不可写


class TestR40DirtyTracker(unittest.TestCase):
    def test_exit_decision_table(self):
        tracker = core.DirtyTracker()
        self.assertEqual(tracker.exit_decision(None)["action"], "close")
        tracker.mark_dirty()
        self.assertEqual(tracker.exit_decision(True)["action"], "close")
        decision = tracker.exit_decision(False)
        self.assertEqual(decision["action"], "confirm")
        self.assertIn("丢失", decision["message"])
        self.assertEqual(tracker.exit_decision(None)["action"], "confirm")
        tracker.mark_saved()
        self.assertEqual(tracker.exit_decision(False)["action"], "close")

    def test_failed_save_keeps_dirty_via_fallback_result(self):
        with tempfile.TemporaryDirectory() as d:
            primary = os.path.join(d, "data.json")
            os.makedirs(primary)
            blocker = os.path.join(d, "blocker")
            with open(blocker, "w") as f:
                f.write("x")
            tracker = core.DirtyTracker()
            tracker.mark_dirty()
            result = core.save_state_with_fallback(
                primary, core.sample_students(), Session(), Settings(),
                fallback_dir=os.path.join(blocker, "sub"))
            if result["ok"]:
                tracker.mark_saved()
            self.assertTrue(tracker.dirty)
            self.assertEqual(tracker.exit_decision(result["ok"])["action"], "confirm")


if __name__ == "__main__":
    unittest.main()
