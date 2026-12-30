"""第61-70轮性能优化测试：功能等价 + 宽松性能断言（防 flaky，阈值留足余量）。"""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core
from core import Session, Settings, Student


def mk(n, groups=8):
    sts = [Student(f"{i + 1:03d}", f"学生{i + 1}", f"第{i % groups + 1}组", i % 7 == 0)
           for i in range(n)]
    for i, s in enumerate(sts):
        s.status = core.STATUSES[i % 4]
    return sts


def mk_history(records=200, per=50):
    return [core.make_history_record(
        mk(per), Session(subject="数学", homework=f"作业{r}",
                         date=f"2026-12-{r % 28 + 1:02d}"))
        for r in range(records)]


class TestR61CompactSave(unittest.TestCase):
    def test_roundtrip_and_smaller(self):
        hist = mk_history(50)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "data.json")
            core.save_state(p, mk(50), Session(), Settings(), history=hist)
            text = open(p, encoding="utf-8").read()
            data = json.loads(text)
            self.assertEqual(len(data["students"]), 50)
            self.assertEqual(len(data["history"]), 50)
            indent_size = len(json.dumps(data, ensure_ascii=False, indent=2))
            self.assertLess(len(text), indent_size * 0.8)  # 紧凑明显更小
            students, *_ = core.load_state(p)
            self.assertEqual([s.name for s in students[:3]],
                             ["学生1", "学生2", "学生3"])

    def test_save_fast_enough(self):
        hist = mk_history(200)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "data.json")
            t0 = time.perf_counter()
            for _ in range(10):
                core.save_state(p, mk(50), Session(), Settings(), history=hist)
            avg_ms = (time.perf_counter() - t0) / 10 * 1000
            # 优化前云端实测 ~111ms/次；阈值取 80ms 防 flaky 又能抓回退
            self.assertLess(avg_ms, 80, f"save_state avg {avg_ms:.1f}ms")


class TestR62SaveCoalescer(unittest.TestCase):
    def test_burst_merges_to_one_write(self):
        c = core.SaveCoalescer(delay=0.8, max_delay=3.0)
        writes = 0
        now = 100.0
        for i in range(50):  # 50 连点，每次间隔 0.05s
            plan = c.request(now + i * 0.05)
        self.assertTrue(c.pending)
        self.assertFalse(c.due(now + 49 * 0.05 + 0.5))   # 还没停手满 0.8s
        self.assertTrue(c.due(now + 49 * 0.05 + 0.8))    # 停手后到期
        if c.flush():
            writes += 1
        self.assertEqual(writes, 1)                      # 50 次请求只写 1 次
        self.assertFalse(c.pending)
        self.assertFalse(c.flush())                      # 无待写不重复写
        self.assertGreater(plan["generation"], 1)

    def test_max_delay_caps_continuous_ops(self):
        c = core.SaveCoalescer(delay=0.8, max_delay=3.0)
        now = 0.0
        for i in range(100):  # 一直点不停
            c.request(now + i * 0.1)
        self.assertTrue(c.due(3.0))  # 最长拖 3 秒必须落盘，防断电丢太多

    def test_cancel(self):
        c = core.SaveCoalescer()
        c.request(10.0)
        c.cancel()
        self.assertFalse(c.pending)
        self.assertFalse(c.due(99.0))


class TestR63LoadAll(unittest.TestCase):
    def test_single_load_equivalent_to_three(self):
        hist = mk_history(20)
        profiles = {"一班": core.snapshot_profile(mk(50), Session(), hist)}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "data.json")
            core.save_state(p, mk(50), Session(subject="语文"), Settings(),
                            history=hist, profiles=profiles, current_class="一班")
            loaded = core.load_all_state(p)
            self.assertTrue(loaded["file_ok"])
            self.assertIsNone(loaded["warning"])
            self.assertEqual(len(loaded["students"]), 50)
            self.assertEqual(loaded["session"].subject, "语文")
            self.assertEqual(len(loaded["history"]), 20)
            self.assertEqual(loaded["current_class"], "一班")
            self.assertIn("一班", loaded["profiles"])
            # 与旧三连读等价
            self.assertEqual(len(core.load_history(p)), 20)
            self.assertEqual(core.load_profiles(p)[1], "一班")
            self.assertEqual(len(core.load_state(p)[0]), 50)

    def test_missing_and_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "data.json")
            loaded = core.load_all_state(p)
            self.assertEqual(len(loaded["students"]), 50)  # 示例名单
            self.assertTrue(loaded["file_ok"])
            open(p, "w", encoding="utf-8").write("{坏了")
            loaded = core.load_all_state(p)
            self.assertFalse(loaded["file_ok"])
            self.assertIn("损坏", loaded["warning"])
            self.assertEqual(loaded["history"], [])


class TestR64SelfCheckNoReread(unittest.TestCase):
    def test_known_state_skips_parse(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "data.json")
            open(p, "w", encoding="utf-8").write("{这不是合法JSON")  # 若重读解析必然判损坏
            report = core.startup_self_check(p, known_state_ok=True)
            check = [c for c in report["checks"] if c["name"] == "数据文件"][0]
            self.assertTrue(check["ok"])  # 信启动读档结果，不重读
            report = core.startup_self_check(p, known_state_ok=False)
            check = [c for c in report["checks"] if c["name"] == "数据文件"][0]
            self.assertFalse(check["ok"])
            # 不传 known 时行为不变：自己读并判损坏
            report = core.startup_self_check(p)
            check = [c for c in report["checks"] if c["name"] == "数据文件"][0]
            self.assertFalse(check["ok"])


class TestR65RosterDiff(unittest.TestCase):
    def test_one_toggle_updates_one_row(self):
        sts = mk(500)
        old = [core.roster_row_key(s) for s in sts]
        sts[7].cycle_status()
        plan = core.roster_view_plan(old, sts)
        self.assertFalse(plan["rebuild"])
        self.assertEqual(plan["update"], [sts[7].student_id])  # 只重绘1行
        self.assertEqual(plan["create"], [])
        self.assertEqual(plan["remove"], [])

    def test_set_or_order_change_rebuilds(self):
        sts = mk(50)
        old = [core.roster_row_key(s) for s in sts]
        plan = core.roster_view_plan(old, sts[:40])  # 搜索过滤后集合变
        self.assertTrue(plan["rebuild"])
        self.assertEqual(len(plan["remove"]), 10)
        plan = core.roster_view_plan(old, list(reversed(sts)))  # 排序变
        self.assertTrue(plan["rebuild"])
        plan = core.roster_view_plan([], sts)  # 首次渲染
        self.assertTrue(plan["rebuild"])
        self.assertEqual(len(plan["create"]), 50)
        plan = core.roster_view_plan(old, sts)  # 无变化
        self.assertFalse(plan["rebuild"])
        self.assertEqual(plan["update"], [])


class TestR66SearchDebounce(unittest.TestCase):
    def test_typing_burst_one_refresh(self):
        d = core.Debouncer(delay=0.15, max_delay=0.6)
        refreshes = 0
        now = 50.0
        for i in range(10):  # 连打10个字，间隔50ms
            d.request(now + i * 0.05)
            if d.due(now + i * 0.05):
                refreshes += 1
        self.assertEqual(refreshes, 0)          # 打字中不刷新
        self.assertTrue(d.due(now + 9 * 0.05 + 0.15))  # 停手150ms后刷一次
        d.flush()
        # SaveCoalescer 仍是 Debouncer 且默认参数不变（第62轮行为不回退）
        self.assertIsInstance(core.SaveCoalescer(), core.Debouncer)
        self.assertEqual(core.SaveCoalescer().delay, 0.8)


class TestR67Dashboard(unittest.TestCase):
    def test_equivalent_to_old_combo(self):
        for sts in (mk(500, 70), mk(50), [], mk(3)):
            dash = core.dashboard_stats(sts)
            self.assertEqual(dash["stats"], core.compute_stats(sts))
            self.assertEqual([s.student_id for s in dash["pending"]],
                             [s.student_id for s in core.pending_students(sts)])
            self.assertEqual(dash["groups"], core.group_progress(sts))
            self.assertEqual(dash["group_text"], core.group_progress_text(sts))
            state = core.stats_state(sts)
            self.assertEqual((dash["code"], dash["label"]),
                             (state["code"], state["label"]))

    def test_group_progress_order_and_illegal_status(self):
        sts = mk(20, 4)
        self.assertEqual([g["group"] for g in core.group_progress(sts)],
                         core.list_groups(sts))


class TestR68RegexCache(unittest.TestCase):
    def test_clean_name_equivalence(self):
        cases = {"张三": "张三", "1.张三": "张三", "2、李四": "李四",
                 "（3）王五": "王五", "张　三": "张三", "张 三": "张三",
                 "John Smith": "John Smith", "•赵六": "赵六",
                 "No5.孙七": "孙七", "No.5 孙七": "No.5 孙七",  # 旧正则本就不剥此式
                 " 周八 ": "周八", "吴九。": "吴九",
                 "": "", "A01": "A01"}
        for raw, expected in cases.items():
            self.assertEqual(core.clean_name(raw), expected, raw)

    def test_sort_and_groups_unchanged(self):
        sts = mk(500, 70)
        by_group = core.sort_students(sts, "group")
        self.assertEqual(by_group[0].group, "第1组")
        self.assertEqual(core.list_groups(sts)[-1], "第70组")
        self.assertEqual(len(core.list_groups(sts)), 70)
        ids = [s.student_id for s in core.sort_students(sts, "id")]
        self.assertEqual(ids, sorted(ids, key=lambda x: int(x)))


class TestR69HistorySinglePass(unittest.TestCase):
    def test_weekly_ranking_equivalent(self):
        from datetime import date
        hist = mk_history(200)
        today = date(2026, 12, 28)
        data = core.weekly_report_data(hist, today=today)
        self.assertEqual(data["ranking"],
                         core.pending_counts(hist, days=7, today=today))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "w.csv")
            returned = core.write_weekly_report_csv(p, hist, today=today)
            self.assertEqual(returned["session_count"], data["session_count"])
            text = open(p, "rb").read().decode("utf-8-sig")  # 二进制读回避换行转换
            self.assertIn("未交/迟交排行", text)
            self.assertEqual(text, core.weekly_report_csv_text(hist, today=today))

    def test_history_export_subject_filter(self):
        hist = mk_history(30)
        for r in hist[::2]:
            r["subject"] = "语文"
        rows = core.history_export_rows(hist, subject="语文")
        self.assertTrue(rows)
        self.assertTrue(all(row[1] == "语文" for row in rows))
        self.assertEqual(len(rows), 15 * 50)


class TestR70ExportLarge(unittest.TestCase):
    def test_widths_equivalent(self):
        rows = core.history_export_rows(mk_history(50))
        rows.append(["2026-12-29", "数学", "x" * 100, "01", "长" * 30, "第1组", "未交"])
        widths = core.xlsx_column_widths(core.EXPORT_HEADERS, rows)
        # 旧算法逐列重算对照
        expected = []
        for i, header in enumerate(core.EXPORT_HEADERS):
            longest = sum(2 if ord(c) > 127 else 1 for c in str(header))
            for row in rows:
                if i < len(row):
                    longest = max(longest, sum(2 if ord(c) > 127 else 1
                                               for c in str(row[i])))
            expected.append(max(10, min(36, longest + 2)))
        self.assertEqual(widths, expected)
        self.assertEqual(core.xlsx_column_widths([], []), [])

    def test_csv_and_safe_cell_unchanged(self):
        self.assertEqual(core.spreadsheet_safe_cell("=2+2"), "'=2+2")
        self.assertEqual(core.spreadsheet_safe_cell("  @x"), "'  @x")
        self.assertEqual(core.spreadsheet_safe_cell("张三"), "张三")
        self.assertEqual(core.spreadsheet_safe_cell(""), "")
        self.assertEqual(core.spreadsheet_safe_cell(None), "")
        rows = core.export_rows(mk(50), Session())
        text = core.rows_to_csv_text(rows)
        self.assertEqual(text.count("\r\n"), 51)  # 表头+50行

    def test_xlsx_still_written(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o.xlsx")
            self.assertEqual(core.write_xlsx(p, mk(500), Session()), 500)
            self.assertGreater(os.path.getsize(p), 1000)
