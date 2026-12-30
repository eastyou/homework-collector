"""第 11-20 轮优化测试：场次与历史、日常收作业流程（无头逻辑层）。"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core
from core import (STATUS_EXCUSED, STATUS_LATE, STATUS_PENDING, STATUS_SUBMITTED,
                  Session, Settings, Student)


def mk(sid, name, group="第1组", status=STATUS_PENDING, leader=False):
    return Student(student_id=sid, name=name, group=group, status=status, is_leader=leader)


class TestR11History(unittest.TestCase):
    def test_record_snapshot(self):
        students = [mk("01", "甲", status=STATUS_SUBMITTED), mk("02", "乙"),
                    mk("03", "丙", status=STATUS_LATE), mk("04", "丁", status=STATUS_EXCUSED)]
        rec = core.make_history_record(students, Session("数学", "练习册", "2026-12-29"),
                                       recorded_at="2026-12-29T08:00:00")
        self.assertEqual(rec["pending_names"], ["乙"])
        self.assertEqual(rec["stats"]["pending"], 1)
        self.assertEqual(rec["students"][2]["status"], STATUS_LATE)
        self.assertTrue(core.has_checked_record(students))
        self.assertFalse(core.has_checked_record([mk("01", "甲")]))

    def test_append_dedupe_and_limit(self):
        h = []
        for i in range(5):
            h = core.append_history(h, {"date": f"2026-12-2{i}", "subject": "数学",
                                        "homework": "作业", "pending_names": [], "stats": {}}, limit=3)
        self.assertEqual(len(h), 3)
        h = core.append_history(h, {"date": "2026-12-24", "subject": "数学",
                                    "homework": "作业", "pending_names": ["甲"], "stats": {}})
        self.assertEqual(len(h), 3)  # 同场覆盖不重复
        self.assertEqual(h[-1]["pending_names"], ["甲"])

    def test_summary_and_old_data_compat(self):
        self.assertIn("暂无历史", core.history_summary_text([]))
        rec = core.make_history_record([mk("01", "甲")], Session("语文", "生字", "2026-12-28"))
        text = core.history_summary_text([rec])
        self.assertIn("语文", text)
        self.assertIn("甲", text)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            # 旧版 data.json：无 history 字段
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"students": [mk("01", "甲").to_dict()],
                           "session": Session().to_dict(), "settings": Settings().to_dict()}, f)
            self.assertEqual(core.load_history(path), [])
            students, session, settings, warn = core.load_state(path)
            self.assertIsNone(warn)
            core.save_state(path, students, session, settings, history=[rec])
            self.assertEqual(len(core.load_history(path)), 1)
            self.assertEqual(core.load_history(os.path.join(d, "不存在.json")), [])


if __name__ == "__main__":
    unittest.main()


class TestR12FrequentPending(unittest.TestCase):
    def _rec(self, d, statuses):
        students = [mk(sid, name, status=st) for sid, name, st in statuses]
        return core.make_history_record(students, Session("数学", "作业", d))

    def test_counts_window_and_rank(self):
        from datetime import date as _date
        history = [
            self._rec("2026-12-20", [("01", "甲", STATUS_PENDING)]),  # 超出7天窗口
            self._rec("2026-12-27", [("01", "甲", STATUS_PENDING), ("02", "乙", STATUS_PENDING)]),
            self._rec("2026-12-28", [("01", "甲", STATUS_LATE), ("02", "乙", STATUS_PENDING)]),
            self._rec("2026-12-29", [("01", "甲", STATUS_PENDING), ("02", "乙", STATUS_SUBMITTED)]),
        ]
        counts = core.pending_counts(history, days=7, today=_date(2026, 12, 29))
        self.assertEqual([(c["name"], c["pending"], c["late"]) for c in counts],
                         [("甲", 2, 1), ("乙", 2, 0)])  # 未交同数时迟交多者靠前
        self.assertEqual(counts[0]["total_sessions"], 3)
        all_counts = core.pending_counts(history, days=None, today=_date(2026, 12, 29))
        self.assertEqual(all_counts[0]["pending"], 3)  # 全部历史含旧记录

    def test_text_and_empty(self):
        from datetime import date as _date
        self.assertIn("没有未交", core.frequent_pending_text([], today=_date(2026, 12, 29)))
        history = [self._rec("2026-12-29", [("01", "甲", STATUS_PENDING)])]
        text = core.frequent_pending_text(history, today=_date(2026, 12, 29))
        self.assertIn("1. 甲", text)
        self.assertIn("未交 1 次", text)
        bad = [{"date": "不是日期", "students": [{"student_id": "01", "name": "甲", "status": "pending"}]}]
        self.assertEqual(core.pending_counts(bad, days=7, today=_date(2026, 12, 29)), [])


class TestR13SubjectTemplates(unittest.TestCase):
    def test_options_history_subjects_appended_by_freq(self):
        history = [{"subject": "美术"}, {"subject": "音乐"}, {"subject": "美术"}, {"subject": "数学"}]
        options = core.subject_options(history)
        self.assertEqual(options[:3], ["语文", "数学", "英语"])
        self.assertEqual(options[-2:], ["美术", "音乐"])  # 模板外科目按频次
        self.assertEqual(core.subject_options([]), list(core.SUBJECT_TEMPLATES))

    def test_apply_template_respects_custom_homework(self):
        session = Session("数学", "今日作业", "2026-12-29")
        self.assertTrue(core.apply_subject_template(session, "英语"))
        self.assertEqual((session.subject, session.homework), ("英语", "抄写单词"))
        session.homework = "背诵第3课课文"  # 用户手写的不覆盖
        self.assertFalse(core.apply_subject_template(session, "语文"))
        self.assertEqual(session.homework, "背诵第3课课文")
        self.assertTrue(core.apply_subject_template(session, "语文", overwrite_homework=True))
        self.assertEqual(session.homework, "抄写生字")
        self.assertFalse(core.apply_subject_template(session, "  "))
        self.assertFalse(core.apply_subject_template(session, "美术"))  # 无模板只换科目
        self.assertEqual(session.subject, "美术")


class TestR14MultiClass(unittest.TestCase):
    def test_switch_isolation(self):
        a_students = [mk("01", "甲班甲", status=STATUS_SUBMITTED)]
        profiles, students, session, history, created = core.switch_class(
            {}, "初一(1)班", "初一(2)班", a_students, Session("数学", "练习册"), [{"date": "x"}])
        self.assertTrue(created)
        self.assertEqual(len(students), 50)  # 新班示例名单
        students[0].status = STATUS_SUBMITTED
        # 切回 1 班：原勾选与历史完好，2 班的改动不串扰
        profiles, back, back_session, back_history, created = core.switch_class(
            profiles, "初一(2)班", "初一(1)班", students, session, history)
        self.assertFalse(created)
        self.assertEqual([s.name for s in back], ["甲班甲"])
        self.assertEqual(back[0].status, STATUS_SUBMITTED)
        self.assertEqual(back_history, [{"date": "x"}])
        # 再切到 2 班，刚才的勾选还在
        profiles, again, _, _, _ = core.switch_class(
            profiles, "初一(1)班", "初一(2)班", back, back_session, back_history)
        self.assertEqual(again[0].status, STATUS_SUBMITTED)

    def test_normalize_and_old_file_compat(self):
        self.assertEqual(core.normalize_class_name("  "), core.DEFAULT_CLASS)
        self.assertEqual(core.normalize_class_name("初一/1班"), "初一1班")
        self.assertEqual(core.class_names({"初一(2)班": {}}, "初一(1)班"),
                         ["初一(1)班", "初一(2)班"])
        students, session, history = core.restore_profile("损坏数据")
        self.assertEqual(len(students), 50)
        self.assertEqual(history, [])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"students": []}, f)  # 旧文件无 profiles
            self.assertEqual(core.load_profiles(path), ({}, core.DEFAULT_CLASS))


class TestR15NextSession(unittest.TestCase):
    def test_increment_arabic(self):
        self.assertEqual(core.increment_homework_name("练习册第3页"), "练习册第4页")
        self.assertEqual(core.increment_homework_name("P09"), "P10")
        self.assertEqual(core.increment_homework_name("抄写单词"), "抄写单词")  # 无数字不变
        self.assertEqual(core.increment_homework_name("2026年作业"), "2026年作业")  # 年份不动

    def test_increment_chinese_and_next_session(self):
        from datetime import date as _date
        self.assertEqual(core.increment_homework_name("第十课生字"), "第十一课生字")
        self.assertEqual(core.increment_homework_name("背诵第九课"), "背诵第十课")
        self.assertEqual(core.increment_homework_name("第二十九课"), "第三十课")
        nxt = core.next_session(Session("语文", "第十课生字", "2026-12-28"), today=_date(2026, 12, 29))
        self.assertEqual((nxt.subject, nxt.homework, nxt.date), ("语文", "第十一课生字", "2026-12-29"))


class TestR16Countdown(unittest.TestCase):
    def test_format(self):
        self.assertEqual(core.format_countdown(300), "05:00")
        self.assertEqual(core.format_countdown(65), "01:05")
        self.assertEqual(core.format_countdown(3900), "1:05:00")
        self.assertEqual(core.format_countdown(-90), "-01:30")
        self.assertEqual(core.format_countdown(0), "00:00")

    def test_phases_and_deadline_clamp(self):
        self.assertEqual(core.countdown_state(300)["phase"], "normal")
        self.assertEqual(core.countdown_state(60)["phase"], "warning")
        self.assertEqual(core.countdown_state(10)["phase"], "urgent")
        self.assertEqual(core.countdown_state(-1)["phase"], "overdue")
        self.assertIn("时间到", core.countdown_state(-1)["hint"])
        self.assertEqual(core.deadline_from(1000, 5), 1300)
        self.assertEqual(core.deadline_from(1000, 0), 1060)       # 最少1分钟
        self.assertEqual(core.deadline_from(1000, 999), 1000 + 7200)  # 最多120分钟
        self.assertEqual(core.deadline_from(1000, "abc"), 1300)   # 误填默认5分钟


class TestR17PendingImage(unittest.TestCase):
    def test_layout_math(self):
        students = [mk(f"{i:02d}", f"学生{i}") for i in range(1, 10)]  # 9人未交
        students.append(mk("10", "已交者", status=STATUS_SUBMITTED))
        layout = core.pending_card_layout(students, Session("数学", "练习册", "2026-12-29"), cols=4)
        self.assertEqual(layout["rows"], 3)
        self.assertEqual(len(layout["cells"]), 9)
        self.assertIn("未交 9 人", layout["subtitle"])
        self.assertTrue(all(0 <= c["x"] < layout["width"] for c in layout["cells"]))
        self.assertTrue(all(c["y"] + c["h"] <= layout["height"] for c in layout["cells"]))
        empty = core.pending_card_layout([mk("01", "甲", status=STATUS_SUBMITTED)], Session())
        self.assertEqual(empty["cells"], [])
        self.assertIn("全部交齐", empty["empty_text"])

    def test_render_png_or_degrade(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "pending.png")
            try:
                n = core.render_pending_png(path, [mk("01", "甲"), mk("02", "乙")], Session())
            except RuntimeError as exc:  # Pillow 未装环境：必须给出降级说明
                self.assertIn("Pillow", str(exc))
            else:
                self.assertEqual(n, 2)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")


class TestR18GroupProgress(unittest.TestCase):
    def test_progress_math(self):
        students = [
            mk("01", "甲", "第1组", STATUS_SUBMITTED), mk("02", "乙", "第1组", STATUS_LATE),
            mk("03", "丙", "第1组", STATUS_PENDING), mk("04", "丁", "第1组", STATUS_EXCUSED),
            mk("05", "戊", "第2组", STATUS_SUBMITTED), mk("06", "己", "第2组", STATUS_EXCUSED),
            mk("07", "庚", "", STATUS_EXCUSED),
        ]
        progress = core.group_progress(students)
        self.assertEqual([g["group"] for g in progress], ["第1组", "第2组", "未分组"])
        self.assertEqual((progress[0]["done"], progress[0]["due"], progress[0]["rate_percent"]),
                         (2, 3, 66.7))  # 迟交算完成、请假扣分母
        self.assertTrue(progress[1]["all_done"])
        self.assertEqual(progress[2]["rate_percent"], 100.0)  # 整组请假记100%

    def test_progress_text(self):
        students = [mk("01", "甲", "第1组", STATUS_SUBMITTED), mk("02", "乙", "第1组"),
                    mk("03", "丙", "第2组", STATUS_SUBMITTED)]
        text = core.group_progress_text(students)
        self.assertIn("第1组：完成 1/2（50.0%）未交 1", text)
        self.assertIn("第2组：已交齐 ✓", text)
        self.assertEqual(core.group_progress_text([]), "")


class TestR19RollCall(unittest.TestCase):
    def test_mark_skip_flow(self):
        students = [mk("01", "甲"), mk("02", "乙", status=STATUS_SUBMITTED),
                    mk("03", "丙"), mk("04", "丁")]
        rc = core.RollCall(students)
        self.assertEqual(rc.total, 3)
        self.assertEqual(rc.current(students).name, "甲")
        self.assertEqual(rc.skip(students).name, "丙")       # 甲排到队尾
        self.assertEqual(rc.mark(students, STATUS_SUBMITTED).name, "丙")
        self.assertEqual(rc.current(students).name, "丁")
        rc.mark(students, STATUS_LATE)
        self.assertEqual(rc.current(students).name, "甲")    # 跳过的回来
        rc.mark(students, STATUS_EXCUSED)
        self.assertTrue(rc.finished(students))
        self.assertIn("点名完成", rc.progress_text(students))
        self.assertIsNone(rc.mark(students, STATUS_SUBMITTED))

    def test_prune_deleted_and_invalid_status(self):
        students = [mk("01", "甲"), mk("02", "乙")]
        rc = core.RollCall(students)
        students[0].status = STATUS_SUBMITTED  # 别处已勾掉
        self.assertEqual(rc.current(students).name, "乙")
        core.remove_student(students, "02")    # 被删除
        self.assertTrue(rc.finished(students))
        with self.assertRaises(ValueError):
            rc.mark(students, STATUS_PENDING)
        single = [mk("01", "甲")]
        rc2 = core.RollCall(single)
        self.assertEqual(rc2.skip(single).name, "甲")  # 只剩一人跳过不消失


class TestR20ComparePrevious(unittest.TestCase):
    def test_compare_math(self):
        prev_students = [mk("01", "甲"), mk("02", "乙", status=STATUS_SUBMITTED),
                         mk("03", "丙"), mk("04", "丁", status=STATUS_SUBMITTED)]
        history = [core.make_history_record(prev_students, Session("数学", "练习册第3页", "2026-12-28"))]
        now = [mk("01", "甲", status=STATUS_SUBMITTED),   # 进步
               mk("02", "乙"),                            # 退步
               mk("03", "丙"),                            # 连续未交
               mk("04", "丁", status=STATUS_LATE)]
        cmp = core.compare_with_previous(now, Session("数学", "练习册第4页", "2026-12-29"), history)
        self.assertEqual(cmp["rate_prev"], 50.0)
        self.assertEqual(cmp["rate_now"], 50.0)
        self.assertEqual(cmp["rate_delta"], 0.0)
        self.assertEqual(cmp["improved"], ["甲"])
        self.assertEqual(cmp["regressed"], ["乙"])
        self.assertEqual(cmp["still_pending"], ["丙"])
        text = core.compare_text(now, Session("数学", "练习册第4页", "2026-12-29"), history)
        self.assertIn("连续未交：丙", text)

    def test_no_history_and_self_archive_excluded(self):
        now = [mk("01", "甲", status=STATUS_SUBMITTED)]
        session = Session("英语", "抄写单词", "2026-12-29")
        self.assertIsNone(core.compare_with_previous(now, session, []))
        self.assertIn("暂无英语", core.compare_text(now, session, []))
        # 历史里只有本场自己的存档、或只有其他科目，都不算上一场
        own = [core.make_history_record(now, session)]
        self.assertIsNone(core.compare_with_previous(now, session, own))
        other = [core.make_history_record(now, Session("语文", "生字", "2026-12-28"))]
        self.assertIsNone(core.compare_with_previous(now, session, other))
