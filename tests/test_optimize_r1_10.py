"""第 1–10 轮优化的自动化测试（无头，不启动 GUI）。每轮一个 TestCase 类。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import core
from core import STATUS_EXCUSED, STATUS_PENDING, STATUS_SUBMITTED, Session, Student


class TestR1Undo(unittest.TestCase):
    """第1轮：误触撤销（StatusHistory）。"""

    def test_undo_restores_previous_statuses(self):
        students = [Student("01", "甲"), Student("02", "乙", status=STATUS_SUBMITTED)]
        h = core.StatusHistory()
        h.push(students)
        core.set_all_status(students, STATUS_SUBMITTED)
        self.assertTrue(h.can_undo)
        self.assertTrue(h.undo(students))
        self.assertEqual([s.status for s in students], [STATUS_PENDING, STATUS_SUBMITTED])

    def test_empty_undo_and_dedupe_and_limit(self):
        students = [Student("01", "甲")]
        h = core.StatusHistory(limit=2)
        self.assertFalse(h.undo(students))
        self.assertTrue(h.push(students))
        self.assertFalse(h.push(students))  # 相同快照不重复入栈
        for st in (STATUS_SUBMITTED, STATUS_EXCUSED, STATUS_PENDING):
            students[0].status = st
            h.push(students)
        self.assertLessEqual(len(h), 2)

    def test_undo_ignores_deleted_student(self):
        students = [Student("01", "甲"), Student("02", "乙")]
        h = core.StatusHistory()
        h.push(students)
        students.pop()  # 乙被删
        students[0].status = STATUS_SUBMITTED
        self.assertTrue(h.undo(students))
        self.assertEqual(len(students), 1)
        self.assertEqual(students[0].status, STATUS_PENDING)



class TestR2GroupMark(unittest.TestCase):
    """第2轮：整组标记/取消，请假者不被覆盖。"""

    def setUp(self):
        self.students = [
            Student("01", "甲", "第1组"), Student("02", "乙", "第1组", status=STATUS_EXCUSED),
            Student("03", "丙", "第1组", status=STATUS_SUBMITTED),
            Student("04", "丁", "第2组"), Student("05", "戊", ""),
        ]

    def test_list_groups_order_and_ungrouped(self):
        self.assertEqual(core.list_groups(self.students), ["第1组", "第2组", "未分组"])

    def test_set_group_submitted_skips_excused(self):
        changed = core.set_group_status(self.students, "第1组", STATUS_SUBMITTED)
        self.assertEqual(changed, 1)  # 只有甲改变，丙本就已交，乙请假不覆盖
        self.assertEqual([s.status for s in self.students[:3]],
                         [STATUS_SUBMITTED, STATUS_EXCUSED, STATUS_SUBMITTED])
        self.assertEqual(self.students[3].status, STATUS_PENDING)  # 别组不受影响

    def test_set_group_pending_and_bad_status(self):
        core.set_group_status(self.students, "第1组", STATUS_SUBMITTED)
        changed = core.set_group_status(self.students, "第1组", STATUS_PENDING)
        self.assertEqual(changed, 2)
        self.assertEqual(self.students[1].status, STATUS_EXCUSED)
        with self.assertRaises(ValueError):
            core.set_group_status(self.students, "第1组", "nope")


class TestR3Sort(unittest.TestCase):
    """第3轮：名单排序。"""

    def setUp(self):
        self.students = [
            Student("10", "丙", "第10组", status=STATUS_SUBMITTED),
            Student("2", "乙", "第2组"),
            Student("01", "甲", "第2组", status=STATUS_EXCUSED),
        ]

    def test_id_natural_order(self):
        self.assertEqual([s.student_id for s in core.sort_students(self.students, "id")],
                         ["01", "2", "10"])

    def test_group_and_status_order(self):
        self.assertEqual([s.name for s in core.sort_students(self.students, "group")],
                         ["甲", "乙", "丙"])  # 第2组在第10组前，组内按学号
        self.assertEqual([s.name for s in core.sort_students(self.students, "status")],
                         ["乙", "丙", "甲"])  # 未交→已交→请假

    def test_name_unknown_mode_and_no_mutation(self):
        original = list(self.students)
        self.assertEqual([s.name for s in core.sort_students(self.students, "name")],
                         ["丙", "乙", "甲"])  # Unicode 序（丙<乙<甲），仅验证确定性排序
        self.assertEqual([s.student_id for s in core.sort_students(self.students, "???")],
                         ["01", "2", "10"])
        self.assertEqual(self.students, original)


class TestR4Search(unittest.TestCase):
    """第4轮：多关键词组合搜索。"""

    def setUp(self):
        self.students = [
            Student("01", "甲", "第1组", is_leader=True),
            Student("02", "乙", "第1组", status=STATUS_SUBMITTED),
            Student("03", "丙", "第2组", is_leader=True),
            Student("04", "丁", "第2组", status=STATUS_EXCUSED),
        ]

    def names(self, kw, **kw2):
        return [s.name for s in core.filter_students(self.students, kw, **kw2)]

    def test_multi_token_and(self):
        self.assertEqual(self.names("未交 第1组"), ["甲"])
        self.assertEqual(self.names("第2组　未交"), ["丙"])  # 全角空格也可
        self.assertEqual(self.names("未交 第9组"), [])

    def test_status_and_leader_words(self):
        self.assertEqual(self.names("组长"), ["甲", "丙"])
        self.assertEqual(self.names("已交"), ["乙"])
        self.assertEqual(self.names("请假"), ["丁"])
        self.assertEqual(self.names("免交"), ["丁"])
        self.assertEqual(self.names("组长 未交"), ["甲", "丙"])

    def test_backward_compat_single_token(self):
        self.assertEqual(self.names("02"), ["乙"])       # 学号
        self.assertEqual(self.names("丙"), ["丙"])       # 姓名
        self.assertEqual(self.names("第1组"), ["甲", "乙"])  # 组别
        self.assertEqual(self.names("", only_pending=True), ["甲", "丙"])


class TestR5NewSessionGuard(unittest.TestCase):
    """第5轮：新建场次防误触文案与重置。"""

    def test_message_shows_counts_and_undo_hint(self):
        students = [Student("01", "甲", status=STATUS_SUBMITTED), Student("02", "乙"),
                    Student("03", "丙", status=STATUS_EXCUSED)]
        msg = core.new_session_message(students, Session("语文", "作文", "2026-12-29"))
        self.assertIn("已交 1 人", msg)
        self.assertIn("未交 1 人", msg)
        self.assertIn("Ctrl+Z", msg)

    def test_message_when_nothing_to_lose(self):
        msg = core.new_session_message([Student("01", "甲")], Session())
        self.assertIn("还没有勾选记录", msg)

    def test_reset_and_undo_recovery(self):
        students = [Student("01", "甲", status=STATUS_SUBMITTED),
                    Student("02", "乙", status=STATUS_EXCUSED), Student("03", "丙")]
        h = core.StatusHistory()
        h.push(students)
        self.assertEqual(core.reset_for_new_session(students), 2)
        self.assertTrue(all(s.status == STATUS_PENDING for s in students))
        self.assertTrue(h.undo(students))  # 误重置可恢复
        self.assertEqual([s.status for s in students],
                         [STATUS_SUBMITTED, STATUS_EXCUSED, STATUS_PENDING])


class TestR6ReminderText(unittest.TestCase):
    """第6轮：催交播报文案自动带未交人数/名单。"""

    def test_default_template_appends_pending(self):
        students = [Student("01", "甲"), Student("02", "乙", status=STATUS_SUBMITTED),
                    Student("03", "丙")]
        text = core.build_reminder_text(core.DEFAULT_TTS_TEXT, students, Session("数学", "练习册"))
        self.assertTrue(text.startswith("请各组长组织上收作业"))
        self.assertIn("还有2人未交：甲、丙", text)

    def test_placeholders_and_custom_verbatim(self):
        students = [Student("01", "甲"), Student("02", "乙", status=STATUS_SUBMITTED)]
        text = core.build_reminder_text("{科目}{作业}还有{未交人数}人未交：{未交名单}",
                                        students, Session("英语", "单词"))
        self.assertEqual(text, "英语单词还有1人未交：甲")
        self.assertEqual(core.build_reminder_text("安静，开始收作业", students),
                         "安静，开始收作业")  # 自定义无占位符原样

    def test_all_done_and_name_cap(self):
        done = [Student("01", "甲", status=STATUS_SUBMITTED)]
        self.assertIn("全部交齐", core.build_reminder_text(core.DEFAULT_TTS_TEXT, done))
        many = [Student(f"{i:02d}", f"生{i}") for i in range(1, 16)]
        text = core.build_reminder_text(core.DEFAULT_TTS_TEXT, many, max_names=10)
        self.assertIn("等共15人", text)
        self.assertNotIn("生15", text)


class TestR7StartCollection(unittest.TestCase):
    """第7轮：一键开始收作业联动计划。"""

    def test_pending_opens_alert_and_speaks(self):
        students = [Student("01", "甲"), Student("02", "乙", status=STATUS_SUBMITTED)]
        plan = core.start_collection_plan(students, core.Settings(), Session("数学", "练习"))
        self.assertTrue(plan["open_alert"])
        self.assertEqual(plan["pending"], 1)
        self.assertIn("还有1人未交：甲", plan["speak_text"])

    def test_all_done_no_alert(self):
        students = [Student("01", "甲", status=STATUS_SUBMITTED),
                    Student("02", "乙", status=STATUS_EXCUSED)]
        plan = core.start_collection_plan(students, core.Settings())
        self.assertFalse(plan["open_alert"])
        self.assertEqual(plan["pending"], 0)
        self.assertIn("全部交齐", plan["speak_text"])

    def test_custom_template_respected(self):
        settings = core.Settings(tts_text="各组长收{科目}作业，未交{未交人数}人")
        plan = core.start_collection_plan([Student("01", "甲")], settings, Session("语文", "作文"))
        self.assertEqual(plan["speak_text"], "各组长收语文作业，未交1人")


class TestR8LateStatus(unittest.TestCase):
    """第8轮：迟交标记。"""

    def test_stats_late_counts_toward_rate(self):
        students = [Student("01", "甲", status=STATUS_SUBMITTED),
                    Student("02", "乙", status=core.STATUS_LATE),
                    Student("03", "丙"),
                    Student("04", "丁", status=STATUS_EXCUSED)]
        st = core.compute_stats(students)
        self.assertEqual((st["submitted"], st["late"], st["pending"], st["excused"]), (1, 1, 1, 1))
        self.assertEqual(st["total"], st["submitted"] + st["late"] + st["pending"] + st["excused"])
        self.assertEqual(st["rate_percent"], 66.7)  # (已交+迟交)/应交3

    def test_late_not_pending_anywhere(self):
        students = [Student("01", "甲", "第1组", status=core.STATUS_LATE),
                    Student("02", "乙", "第1组")]
        self.assertEqual([s.name for s in core.pending_students(students)], ["乙"])
        self.assertEqual(core.pending_by_group(students), {"第1组": 1})
        rows = core.export_rows(students, Session("数学", "练习", "2026-12-29"))
        self.assertEqual(rows[0][-1], "迟交")
        self.assertEqual(len(core.export_rows(students, Session(), only_pending=True)), 1)
        self.assertEqual([s.name for s in core.filter_students(students, "迟交")], ["甲"])

    def test_cycle_persistence_and_group_skip(self):
        s = Student("01", "甲", "第1组")
        self.assertEqual([s.cycle_status() for _ in range(4)],
                         [STATUS_SUBMITTED, core.STATUS_LATE, STATUS_EXCUSED, STATUS_PENDING])
        restored = Student.from_dict(Student("02", "乙", status=core.STATUS_LATE).to_dict())
        self.assertEqual(restored.status, core.STATUS_LATE)
        students = [Student("01", "甲", "第1组", status=core.STATUS_LATE),
                    Student("02", "乙", "第1组")]
        core.set_group_status(students, "第1组", STATUS_SUBMITTED)
        self.assertEqual(students[0].status, core.STATUS_LATE)  # 整组不抹掉迟交记录
        self.assertEqual(students[1].status, STATUS_SUBMITTED)


class TestR9LeaderChecklist(unittest.TestCase):
    """第9轮：组长催交清单。"""

    def test_per_group_leader_and_pending(self):
        students = [
            Student("01", "甲", "第1组", is_leader=True, status=STATUS_SUBMITTED),
            Student("02", "乙", "第1组"),
            Student("03", "丙", "第1组", status=STATUS_EXCUSED),
            Student("04", "丁", "第2组", is_leader=True, status=STATUS_SUBMITTED),
            Student("05", "戊", "第2组", status=core.STATUS_LATE),
        ]
        text = core.leader_checklist_text(students, Session("数学", "练习册", "2026-12-29"))
        self.assertIn("组长催交清单", text)
        self.assertIn("【第1组】组长甲：未交 乙（1人）；请假/免交 丙", text)
        self.assertIn("【第2组】组长丁：已交齐 ✓", text)  # 迟交算交齐不催

    def test_no_leader_and_ungrouped(self):
        text = core.leader_checklist_text([Student("01", "甲")], Session())
        self.assertIn("【未分组】组长（未设置）：未交 甲（1人）", text)


class TestR10RedoAndShortcuts(unittest.TestCase):
    """第10轮：重做 + 快捷键映射。"""

    def test_undo_redo_roundtrip(self):
        students = [Student("01", "甲"), Student("02", "乙")]
        h = core.StatusHistory()
        h.push(students)
        students[0].status = STATUS_SUBMITTED
        self.assertTrue(h.undo(students))
        self.assertEqual(students[0].status, STATUS_PENDING)
        self.assertTrue(h.can_redo)
        self.assertTrue(h.redo(students))
        self.assertEqual(students[0].status, STATUS_SUBMITTED)
        self.assertFalse(h.redo(students))

    def test_new_action_clears_redo(self):
        students = [Student("01", "甲")]
        h = core.StatusHistory()
        h.push(students)
        students[0].status = STATUS_SUBMITTED
        h.undo(students)
        self.assertTrue(h.can_redo)
        h.push(students)  # 新操作
        self.assertFalse(h.can_redo)

    def test_shortcut_mapping(self):
        self.assertEqual(core.shortcut_action("F5"), "alert")
        self.assertEqual(core.shortcut_action("F6"), "speak")
        self.assertEqual(core.shortcut_action("F7"), "start")
        self.assertEqual(core.shortcut_action("Escape"), "close_alert")
        self.assertEqual(core.shortcut_action("e", ctrl=True), "export")
        self.assertEqual(core.shortcut_action("z", ctrl=True), "undo")
        self.assertEqual(core.shortcut_action("y", ctrl=True), "redo")
        self.assertEqual(core.shortcut_action("Z", ctrl=True, shift=True), "redo")
        self.assertEqual(core.shortcut_action("C", ctrl=True, shift=True), "copy_pending")
        self.assertIsNone(core.shortcut_action("a"))
        self.assertIsNone(core.shortcut_action("c", ctrl=True))  # 普通复制不拦截
        self.assertIsNone(core.shortcut_action(""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
