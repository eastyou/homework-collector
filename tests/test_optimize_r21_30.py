"""第21-30轮优化测试：健壮性/边界（一）名单导入与数据校验。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core
from core import Student, Session, Settings


class TestR21Encoding(unittest.TestCase):
    def _read(self, raw: bytes):
        fd, path = tempfile.mkstemp(suffix=".txt")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            return core.read_roster_file(path)
        finally:
            os.unlink(path)

    def test_utf16_and_utf8bom_and_gbk(self):
        for enc in ("utf-16", "utf-16-le", "utf-16-be", "utf-8-sig", "gbk", "gb18030"):
            students, _ = self._read("01,张三,第1组\n02,李四,第1组".encode(enc))
            self.assertEqual([s.name for s in students], ["张三", "李四"], enc)

    def test_binary_garbage_rejected(self):
        students, warnings = self._read(bytes(range(256)) * 4)
        self.assertEqual(students, [])
        self.assertTrue(warnings)
        text, reason = core.decode_roster_bytes(b"PK\x03\x04" + bytes(200))
        self.assertIsNone(text)
        self.assertIn("二进制", reason)

    def test_empty_file(self):
        students, warnings = self._read(b"")
        self.assertEqual(students, [])
        self.assertTrue(warnings)

class TestR22Delimiter(unittest.TestCase):
    def test_detect_and_parse_variants(self):
        for sep in (",", "，", "\t", ";", "；", "|"):
            text = sep.join(["01", "张三", "第1组"]) + "\n" + sep.join(["02", "李四", "第2组"])
            self.assertEqual(core.detect_delimiter(text.split("\n")), sep)
            students, _ = core.parse_roster_text(text)
            self.assertEqual([(x.name, x.group) for x in students],
                             [("张三", "第1组"), ("李四", "第2组")], repr(sep))

    def test_excel_paste_with_header_and_quoted(self):
        text = "学号\t姓名\t组别\n01\t张三\t第1组\n02\t李四\t第1组"
        students, _ = core.parse_roster_text(text)
        self.assertEqual([x.name for x in students], ["张三", "李四"])
        students, _ = core.parse_roster_text('01,"张,三",第1组')
        self.assertEqual(students[0].name, "张,三")

    def test_space_columns_and_single_name(self):
        students, _ = core.parse_roster_text("01 张三 第1组\n02 李四 第1组")
        self.assertEqual([(x.student_id, x.name) for x in students],
                         [("01", "张三"), ("02", "李四")])
        self.assertIsNone(core.detect_delimiter(["张三", "李四"]))

class TestR23CleanName(unittest.TestCase):
    def test_sequence_prefix_stripped(self):
        students, _ = core.parse_roster_text("1.张三\n2、李四\n（3）王五\n[4]赵六\n5)钱七")
        self.assertEqual([x.name for x in students], ["张三", "李四", "王五", "赵六", "钱七"])

    def test_invisible_and_fullwidth(self):
        self.assertEqual(core.clean_name("张\u3000三"), "张三")
        self.assertEqual(core.clean_name("\ufeff李\u200b四"), "李四")
        self.assertEqual(core.clean_name("John Smith"), "John Smith")
        students, _ = core.parse_roster_text("张\u3000三\n李四")
        self.assertEqual([x.name for x in students], ["张三", "李四"])

    def test_add_student_cleans_and_rejects_empty(self):
        st = []
        core.add_student(st, " 1. 张 三 ")
        self.assertEqual(st[0].name, "张三")
        with self.assertRaises(ValueError):
            core.add_student(st, "2.")

class TestR24NormalizeId(unittest.TestCase):
    def test_excel_float_fullwidth_space(self):
        self.assertEqual(core.normalize_student_id("1.0"), "01")
        self.assertEqual(core.normalize_student_id("０２"), "02")
        self.assertEqual(core.normalize_student_id(" 3 "), "03")
        self.assertEqual(core.normalize_student_id("20260101"), "20260101")
        self.assertEqual(core.normalize_student_id("A01"), "A01")
        self.assertEqual(core.normalize_student_id(""), "")

    def test_import_normalizes_ids(self):
        students, _ = core.parse_roster_text("1.0,张三,第1组\n2,李四,第1组\n１０,王五,第2组")
        self.assertEqual([x.student_id for x in students], ["01", "02", "10"])

    def test_student_and_add_normalize(self):
        self.assertEqual(Student("2", "甲").student_id, "2")  # 旧数据学号不被悄悄改写
        st = [Student("01", "甲")]
        added = core.add_student(st, "乙", student_id="2.0")
        self.assertEqual(added.student_id, "02")

class TestR25DuplicateId(unittest.TestCase):
    def test_dup_explicit_id_reassigned_with_warning(self):
        students, warnings = core.parse_roster_text("01,张三,第1组\n01,李四,第1组\n02,王五,第1组")
        ids = [x.student_id for x in students]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(students[0].student_id, "01")
        self.assertTrue(any("学号重复" in w for w in warnings))

    def test_auto_id_avoids_explicit_and_same_name_kept(self):
        students, warnings = core.parse_roster_text("张三\n01,张三,第2组")
        self.assertEqual(len(students), 2)  # 同名不同人保留
        self.assertEqual(len({x.student_id for x in students}), 2)
        self.assertTrue(any("姓名重复" in w for w in warnings))

    def test_add_student_dup_id_rejected(self):
        st = [Student("01", "甲")]
        with self.assertRaises(ValueError):
            core.add_student(st, "乙", student_id="1.0")  # 规范化后与01冲突
        self.assertEqual(len(st), 1)

class TestR26ColumnInfer(unittest.TestCase):
    def test_name_group_leader_order(self):
        students, _ = core.parse_roster_text("张三,第1组,组长\n李四,第1组,组员\n王五,第2组,")
        self.assertEqual([(x.name, x.group, x.is_leader) for x in students],
                         [("张三", "第1组", True), ("李四", "第1组", False), ("王五", "第2组", False)])
        students, _ = core.parse_roster_text("张三,组长\n李四,")
        self.assertTrue(students[0].is_leader)

    def test_header_aliases_and_duty_column(self):
        text = "序号,学生姓名,所在小组,职务,备注\n1,张三,1,组长,无\n2,李四,1,组员,无"
        students, _ = core.parse_roster_text(text)
        self.assertEqual([(x.student_id, x.name, x.group, x.is_leader) for x in students],
                         [("01", "张三", "第1组", True), ("02", "李四", "第1组", False)])

    def test_group_normalize(self):
        self.assertEqual(core.normalize_group("1"), "第1组")
        self.assertEqual(core.normalize_group("２组"), "第2组")
        self.assertEqual(core.normalize_group("红队"), "红队")
        students, _ = core.parse_roster_text("01,张三,3\n02,李四,第4")
        self.assertEqual([x.group for x in students], ["第3组", "第4组"])

class TestR27AutoGroup(unittest.TestCase):
    def test_plan_and_assign(self):
        students, _ = core.parse_roster_text("\n".join(f"学生{i}" for i in range(1, 16)))
        plan = core.suggest_group_plan(students, group_size=7)
        self.assertEqual((plan["ungrouped"], plan["new_groups"]), (15, 3))
        self.assertEqual(core.auto_group_students(students, group_size=7), 15)
        self.assertEqual(core.list_groups(students), ["第1组", "第2组", "第3组"])
        leaders = [x.name for x in students if x.is_leader]
        self.assertEqual(leaders, ["学生1", "学生8", "学生15"])

    def test_existing_groups_untouched_numbering_continues(self):
        students = [Student("01", "甲", "第2组", is_leader=True),
                    Student("02", "乙"), Student("03", "丙")]
        self.assertEqual(core.auto_group_students(students, group_size=7), 2)
        self.assertEqual(students[0].group, "第2组")
        self.assertEqual([x.group for x in students[1:]], ["第3组", "第3组"])

    def test_no_ungrouped_noop_and_size_clamp(self):
        students = core.sample_students()
        self.assertEqual(core.auto_group_students(students), 0)
        plan = core.suggest_group_plan([Student("01", "甲")], group_size=999)
        self.assertEqual(plan["group_size"], 20)

class TestR28ImportPreview(unittest.TestCase):
    def test_conflicts_detected(self):
        current = [Student("01", "张三", "第1组"), Student("02", "李四", "第1组")]
        incoming = [Student("01", "王五", "第1组"), Student("03", "李四", "第2组"),
                    Student("04", "赵六")]
        pv = core.import_preview(current, incoming, ["提示一条"])
        self.assertEqual(len(pv["id_conflicts"]), 1)
        self.assertIn("张三", pv["id_conflicts"][0])
        self.assertEqual(len(pv["name_conflicts"]), 1)
        self.assertEqual(set(pv["new_names"]), {"赵六", "王五"})
        self.assertEqual(pv["removed_names"], ["张三"])
        self.assertEqual(pv["ungrouped"], 1)

    def test_preview_text_and_clean_import(self):
        current = core.sample_students()
        text = core.import_preview_text(current, current, [])
        self.assertIn("50 人", text)
        self.assertNotIn("冲突", text)
        self.assertIn("确定导入", text)

    def test_empty_current(self):
        pv = core.import_preview([], [Student("01", "甲", "第1组", is_leader=True)])
        self.assertEqual((pv["current_count"], pv["leaders"]), (0, 1))

class TestR29Oversize(unittest.TestCase):
    def test_huge_roster_truncated_with_warning(self):
        text = "\n".join(f"学生{i}" for i in range(600))
        students, warnings = core.parse_roster_text(text)
        self.assertEqual(len(students), core.MAX_ROSTER)
        self.assertTrue(any("上限" in w for w in warnings))
        self.assertEqual(len({x.student_id for x in students}), core.MAX_ROSTER)

    def test_large_class_warns_but_keeps_all(self):
        text = "\n".join(f"学生{i}" for i in range(150))
        students, warnings = core.parse_roster_text(text)
        self.assertEqual(len(students), 150)
        self.assertTrue(any("人数偏多" in w for w in warnings))

    def test_warnings_capped(self):
        text = "\n".join(["张三"] * 200)  # 每行都触发姓名重复提示
        students, warnings = core.parse_roster_text(text)
        self.assertLessEqual(len(warnings), core.MAX_WARNINGS + 1)
        self.assertTrue(any("已省略" in w for w in warnings))

class TestR30ExtremeStats(unittest.TestCase):
    def test_empty_and_all_excused_not_all_done(self):
        self.assertEqual(core.stats_state([])["code"], "empty")
        excused = [Student("01", "甲", status=core.STATUS_EXCUSED),
                   Student("02", "乙", status=core.STATUS_EXCUSED)]
        self.assertEqual(core.stats_state(excused)["code"], "all_excused")
        done = [Student("01", "甲", status=core.STATUS_SUBMITTED),
                Student("02", "乙", status=core.STATUS_LATE)]
        self.assertEqual(core.stats_state(done)["code"], "all_done")
        self.assertEqual(core.stats_state([Student("01", "甲")])["code"], "in_progress")

    def test_start_plan_extremes(self):
        plan = core.start_collection_plan([], Settings(), Session())
        self.assertFalse(plan["open_alert"])
        self.assertEqual(plan["speak_text"], "")
        self.assertIn("名单为空", plan["message"])
        excused = [Student("01", "甲", status=core.STATUS_EXCUSED)]
        plan = core.start_collection_plan(excused, Settings(), Session())
        self.assertFalse(plan["open_alert"])
        self.assertIn("无需收作业", plan["message"])

    def test_stats_identity_extremes(self):
        for students in ([], [Student("01", "甲", status=core.STATUS_EXCUSED)],
                         [Student("01", "甲", status=core.STATUS_LATE)]):
            st = core.compute_stats(students)
            self.assertEqual(st["total"],
                             st["submitted"] + st["late"] + st["pending"] + st["excused"])


if __name__ == "__main__":
    unittest.main()
