"""第91-100轮优化测试：全量回归、端到端流程与发布收尾。"""
import ast
import csv
import io
import json
import os
import re
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class R91StrayInitLines(unittest.TestCase):
    """第91轮：save/_flush_save/restore_backup_dialog 里误植了 __init__ 的
    初始化行，每次保存都清空名单控件缓存（第65轮增量渲染失效、全量重建）
    并重置搜索防抖器且不取消已排的搜索定时器（孤儿定时器、generation
    归零可能与旧定时器撞号）。只允许 __init__ 与 refresh_list 全量重建处
    重置 _roster_widgets，只允许 __init__ 创建 _search_debouncer。"""

    def _methods_assigning(self, attr):
        tree = ast.parse(read("app.py"))
        owners = []
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Assign) and any(
                            isinstance(t, ast.Attribute) and t.attr == attr
                            for t in sub.targets):
                        owners.append(node.name)
        return sorted(set(owners))

    def test_roster_widgets_reset_only_in_init_and_rebuild(self):
        self.assertEqual(sorted(self._methods_assigning("_roster_widgets")),
                         ["__init__", "refresh_list"])

    def test_search_debouncer_created_only_in_init(self):
        self.assertEqual(self._methods_assigning("_search_debouncer"),
                         ["__init__"])
        self.assertEqual(sorted(self._methods_assigning("_search_after_id")),
                         ["__init__", "_run_search", "_schedule_search"])


class R92EndToEnd(unittest.TestCase):
    """第92轮：端到端全链路——导入示例名单→新建场次→勾选→统计→催交
    文案/一键计划→导出对账→存档→重启恢复→新建下一场。"""

    def test_full_collection_chain(self):
        students, warnings = core.read_roster_file(
            os.path.join(ROOT, "sample_roster.csv"))
        self.assertEqual(len(students), 50)
        session = core.Session(subject="数学", homework="练习册第3页",
                               date="2026-12-29")
        # 勾选：第1组整组已交、2人迟交、1人请假、其余未交
        core.set_group_status(students, "第1组", core.STATUS_SUBMITTED)
        by_id = {s.student_id: s for s in students}
        by_id["20"].status = core.STATUS_LATE
        by_id["21"].status = core.STATUS_LATE
        by_id["22"].status = core.STATUS_EXCUSED
        dash = core.dashboard_stats(students)
        st = core.compute_stats(students)
        self.assertEqual(dash["stats"], st)
        self.assertEqual(st["total"], st["submitted"] + st["late"]
                         + st["excused"] + st["pending"])
        self.assertEqual(len(dash["pending"]), st["pending"])
        # 催交文案与一键计划
        plan = core.start_collection_plan(students, core.Settings(), session)
        self.assertTrue(plan["open_alert"])
        self.assertEqual(plan["pending"], st["pending"])
        self.assertTrue(plan["speak_text"].startswith(core.DEFAULT_TTS_TEXT))
        self.assertIn(f"{st['pending']}人未交", plan["speak_text"])
        # 导出并对账
        with tempfile.TemporaryDirectory() as td:
            csv_path = os.path.join(td, core.suggested_export_filename(session, td))
            self.assertEqual(core.write_csv(csv_path, students, session), 50)
            self.assertTrue(core.verify_csv_export(csv_path, students, session)["ok"])
            # 存档（带历史）→ 重启恢复
            history = core.append_history(
                [], core.make_history_record(students, session))
            data_path = os.path.join(td, "data.json")
            core.save_state(data_path, students, session, core.Settings(),
                            history=history)
            loaded = core.load_all_state(data_path)
        self.assertIsNone(loaded["warning"])
        self.assertEqual([s.status for s in loaded["students"]],
                         [s.status for s in students])
        self.assertEqual(loaded["session"].homework, "练习册第3页")
        self.assertEqual(len(loaded["history"]), 1)
        # 新建下一场：作业名递增、状态重置、历史保留
        nxt = core.next_session(loaded["session"])
        self.assertEqual(nxt.homework, "练习册第4页")
        core.reset_for_new_session(loaded["students"])
        self.assertTrue(all(s.status == core.STATUS_PENDING
                            for s in loaded["students"]))
        self.assertEqual(len(loaded["history"]), 1)

    def test_self_test_includes_e2e(self):
        ok, lines = core.run_self_test()
        self.assertTrue(ok, lines)
        self.assertTrue(any("端到端收作业链路" in ln and "[PASS]" in ln
                            for ln in lines))


class R93FiftyStudentTiming(unittest.TestCase):
    """第93轮：50 人一轮收作业流程模拟计时（逻辑层）。云端实测口径：
    50 次点名+统计刷新+名单diff 约 5ms、搜索排序 5 次约 1ms、
    导出+存档(50场历史) 约 5ms。阈值放宽 100 倍防慢机器误报，
    只防数量级退化（如某次改动引入 O(n^2) 全量重算）。GUI 重绘耗时
    无法云端测，未真机验证。"""

    def test_one_round_logic_well_under_budget(self):
        students = core.sample_students()
        session = core.Session()
        rows = []
        start = time.perf_counter()
        for s in students:  # 逐个点名，每次刷新统计+名单diff计划
            s.cycle_status()
            dash = core.dashboard_stats(students)
            rows = core.roster_view_plan(rows, students)["rows"]
        self.assertEqual(dash["stats"]["submitted"], 50)
        for kw in ["未交", "第1组", "组长", "王", "未交 第2组"]:
            core.filter_students(students, kw)
            core.sort_students(students, "group")
        with tempfile.TemporaryDirectory() as td:
            core.write_csv(os.path.join(td, "x.csv"), students, session)
            core.save_state(os.path.join(td, "data.json"), students, session,
                            core.Settings(),
                            history=[core.make_history_record(students, session)] * 50)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 2.0, f"一轮逻辑耗时 {elapsed:.2f}s 超预算")


class R94LegacyArchiveCompat(unittest.TestCase):
    """第94轮：最早版 data.json 兼容——无 version/history/profiles/
    current_class，settings 无 theme/window_geometry，状态只有
    pending/submitted/excused（迟交是第8轮才加的）。旧档必须无警告
    加载、缺省字段补齐，保存后升级为新格式且数据不丢。"""

    LEGACY = {
        "students": [
            {"student_id": "01", "name": "王小明", "group": "第1组",
             "is_leader": True, "status": "submitted"},
            {"student_id": "02", "name": "李小红", "group": "第1组",
             "is_leader": False, "status": "pending"},
            {"student_id": "03", "name": "张伟", "group": "第2组",
             "is_leader": True, "status": "excused"},
        ],
        "session": {"subject": "语文", "homework": "抄写生字",
                    "date": "2026-12-28"},
        "settings": {"flash_enabled": False, "flash_hz": 1.0,
                     "tts_text": "请各组长组织上收作业", "tts_rate": 10,
                     "tts_voice": "zh-CN-XiaoxiaoNeural", "last_export_dir": ""},
    }

    def test_legacy_loads_clean_and_upgrades_on_save(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.LEGACY, f, ensure_ascii=False, indent=2)
            loaded = core.load_all_state(path)
            self.assertIsNone(loaded["warning"])  # 旧档不是损坏，不许吓老师
            self.assertTrue(loaded["file_ok"])
            self.assertEqual([s.status for s in loaded["students"]],
                             ["submitted", "pending", "excused"])
            self.assertEqual(loaded["session"].subject, "语文")
            self.assertFalse(loaded["settings"].flash_enabled)
            self.assertEqual(loaded["settings"].theme, "normal")
            self.assertEqual(loaded["history"], [])
            self.assertEqual(loaded["profiles"], {})
            self.assertEqual(loaded["current_class"], core.DEFAULT_CLASS)
            # 保存升级为新格式，再读数据不丢
            core.save_state(path, loaded["students"], loaded["session"],
                            loaded["settings"], history=loaded["history"],
                            profiles=loaded["profiles"],
                            current_class=loaded["current_class"])
            with open(path, encoding="utf-8") as f:
                upgraded = json.load(f)
            self.assertEqual(upgraded["version"], 2)
            for key in ("history", "profiles", "current_class"):
                self.assertIn(key, upgraded)
            reloaded = core.load_all_state(path)
            self.assertEqual([s.name for s in reloaded["students"]],
                             ["王小明", "李小红", "张伟"])
            self.assertEqual(reloaded["settings"].tts_rate, 10)


class R95ShortcutConsistency(unittest.TestCase):
    """第95轮：快捷键四方一致——core.SHORTCUTS 单源表、shortcut_action
    映射、app._on_key 处理器、help_text、README 表格。此前 README 漏了
    Ctrl+Shift+Z（能用但没写），本轮补上并用测试锁死防再漂移。"""

    def test_every_shortcut_maps_and_is_handled_and_documented(self):
        readme = read("README.md")
        help_body = core.help_text()
        # app 处理器表：AST 找 _on_key 里 handlers dict 的键
        tree = ast.parse(read("app.py"))
        handler_actions = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_on_key":
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Dict) and sub.keys and all(
                            isinstance(k, ast.Constant) for k in sub.keys):
                        handler_actions = {k.value for k in sub.keys}
        self.assertIsNotNone(handler_actions)
        table_actions = {e["action"] for e in core.SHORTCUTS}
        self.assertEqual(handler_actions, table_actions)
        for entry in core.SHORTCUTS:
            self.assertEqual(
                core.shortcut_action(entry["keysym"], ctrl=entry["ctrl"],
                                     shift=entry["shift"]),
                entry["action"], entry)
            self.assertIn(entry["keys"], help_body)
            self.assertIn(entry["keys"], readme)
        # 普通输入不拦截
        self.assertIsNone(core.shortcut_action("c", ctrl=True))
        self.assertIsNone(core.shortcut_action("a"))


class R96ExportReconciliationMatrix(unittest.TestCase):
    """第96轮：导出对账矩阵——四种状态混合名单（含公式开头姓名/作业名）
    × 全量/只导未交，CSV 独立读回逐行核对学号/状态人数与 dashboard
    统计一致，xlsx 读回同理（openpyxl 不可用时跳过 xlsx 部分）。"""

    def _roster(self):
        specs = [("01", "王小明", "submitted"), ("02", "=2+2", "pending"),
                 ("03", "李四", "late"), ("04", "王五", "excused"),
                 ("05", "赵六", "pending"), ("06", "钱七", "submitted")]
        return [core.Student(student_id=i, name=n, group="第1组", status=s)
                for i, n, s in specs]

    def test_csv_and_xlsx_reconcile_with_dashboard(self):
        students = self._roster()
        session = core.Session(subject="数学", homework="=练习册",
                               date="2026-12-29")
        dash = core.dashboard_stats(students)["stats"]
        label_of = core.STATUS_LABELS
        for only_pending in (False, True):
            expected = [s for s in students
                        if not only_pending or s.status == core.STATUS_PENDING]
            with tempfile.TemporaryDirectory() as td:
                csv_path = os.path.join(td, "out.csv")
                n = core.write_csv(csv_path, students, session,
                                   only_pending=only_pending)
                self.assertEqual(n, len(expected))
                with open(csv_path, encoding="utf-8-sig", newline="") as f:
                    rows = list(csv.reader(f))
                self.assertEqual(rows[0], core.EXPORT_HEADERS)
                body = rows[1:]
                self.assertEqual([r[3] for r in body],
                                 [s.student_id for s in expected])
                for row, s in zip(body, expected):
                    self.assertEqual(row[6], label_of[s.status])
                    self.assertEqual(row[0], "2026-12-29")
                if not only_pending:
                    counts = {}
                    for r in body:
                        counts[r[6]] = counts.get(r[6], 0) + 1
                    self.assertEqual(counts["已交"], dash["submitted"])
                    self.assertEqual(counts["未交"], dash["pending"])
                    self.assertEqual(counts["迟交"], dash["late"])
                    self.assertEqual(counts["请假/免交"], dash["excused"])
                    # 公式注入防护：= 开头姓名/作业被前置单引号
                    self.assertTrue(any(r[4] == "'=2+2" for r in body))
                    self.assertTrue(all(r[2] == "'=练习册" for r in body))
                self.assertTrue(core.verify_csv_export(
                    csv_path, students, session, only_pending=only_pending)["ok"])
                try:
                    import openpyxl
                except ImportError:
                    continue
                xlsx_path = os.path.join(td, "out.xlsx")
                core.write_xlsx(xlsx_path, students, session,
                                only_pending=only_pending)
                wb = openpyxl.load_workbook(xlsx_path)
                ws = wb.active
                xrows = [[c.value for c in row] for row in ws.iter_rows()]
                self.assertEqual(xrows[0], core.EXPORT_HEADERS)
                self.assertEqual([r[3] for r in xrows[1:]],
                                 [s.student_id for s in expected])
                self.assertEqual([r[6] for r in xrows[1:]],
                                 [label_of[s.status] for s in expected])


class R97AlertSpeakMatrix(unittest.TestCase):
    """第97轮：警示+播报联动全状态矩阵——空名单/全员请假/全交齐/
    只有迟交/有未交 五种名单状态 × 闪烁开/关，核对 start_collection_plan、
    alert_view_state、action_availability 三处决策互相一致：
    开警示 ⇔ 有未交 ⇔ 警示模式 alert ⇔ 催交按钮可用。"""

    def _mk(self, statuses):
        return [core.Student(student_id=f"{i:02d}", name=f"学生{i}",
                             group="第1组", status=s)
                for i, s in enumerate(statuses, start=1)]

    def test_decision_matrix_consistent(self):
        cases = {
            "empty": [],
            "all_excused": ["excused", "excused"],
            "celebration": ["submitted", "submitted"],
            "late_only": ["submitted", "late"],
            "alert": ["submitted", "pending", "excused"],
        }
        for name, statuses in cases.items():
            students = self._mk(statuses)
            has_pending = any(s == "pending" for s in statuses)
            for flash in (True, False):
                settings = core.Settings(flash_enabled=flash)
                plan = core.start_collection_plan(students, settings)
                view = core.alert_view_state(
                    students, flash_enabled=flash,
                    flash_hz=settings.flash_hz)
                avail = core.action_availability(students)
                self.assertEqual(plan["open_alert"], has_pending, (name, flash))
                self.assertEqual(view["mode"] == "alert", has_pending,
                                 (name, flash))
                self.assertEqual(view["should_flash"], has_pending and flash,
                                 (name, flash))
                self.assertEqual(avail["alert"]["enabled"], has_pending,
                                 (name, flash))
                self.assertEqual(avail["copy_pending"]["enabled"], has_pending,
                                 (name, flash))
                self.assertEqual(plan["pending"], view["pending"], (name, flash))
                if name == "empty":
                    self.assertEqual(plan["speak_text"], "")
                    self.assertEqual(view["mode"], "empty")
                elif name == "all_excused":
                    self.assertIn("无需收作业", plan["speak_text"])
                    self.assertEqual(view["mode"], "all_excused")
                elif has_pending:
                    self.assertIn(core.DEFAULT_TTS_TEXT, plan["speak_text"])
                    self.assertIn("学生2", plan["speak_text"])
                else:  # 交齐（含只有迟交）：只播报不开警示
                    self.assertIn("全部交齐", plan["speak_text"])
                    self.assertEqual(view["mode"], "celebration")


class R98BackupAndClassIsolationChain(unittest.TestCase):
    """第98轮：备份恢复+多班级隔离全链路——A班勾选→切B班改动→切回A
    不串扰→存档→备份→再改存档→主档损坏→自动从备份恢复且双班数据
    与隔离都完好。"""

    def test_backup_restore_keeps_classes_isolated(self):
        profiles = {}
        a_students = [core.Student("01", "甲一", "第1组", True, "submitted"),
                       core.Student("02", "甲二", "第1组", False, "pending")]
        a_session = core.Session(subject="数学", homework="练习册")
        profiles, b_students, b_session, b_hist, created = core.switch_class(
            profiles, "三(1)班", "三(2)班", a_students, a_session, [])
        self.assertTrue(created)
        b_students[0].status = "excused"  # B 班改动
        profiles, a_back, a_sess2, _, created = core.switch_class(
            profiles, "三(2)班", "三(1)班", b_students, b_session, b_hist)
        self.assertFalse(created)
        self.assertEqual([(s.name, s.status) for s in a_back],
                         [("甲一", "submitted"), ("甲二", "pending")])
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "data.json")
            core.save_state(path, a_back, a_sess2, core.Settings(),
                            profiles=profiles, current_class="三(1)班")
            backup = core.maybe_backup_state(path, min_interval=0)
            self.assertIsNotNone(backup)
            # 备份后再改一版存档（节流内不产生新备份），然后主档损坏
            a_back[1].status = "submitted"
            core.save_state(path, a_back, a_sess2, core.Settings(),
                            profiles=profiles, current_class="三(1)班")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{损坏的JSON")
            loaded = core.load_all_state(path)
            self.assertFalse(loaded["file_ok"])
            self.assertIn("备份", loaded["warning"])
            # 恢复的是备份版（甲二仍未交），不是损坏前最后一版
            self.assertEqual([(s.name, s.status) for s in loaded["students"]],
                             [("甲一", "submitted"), ("甲二", "pending")])
            self.assertEqual(loaded["current_class"], "三(1)班")
            self.assertIn("三(2)班", loaded["profiles"])
            # 恢复后切到 B 班，B 班改动仍在、与 A 班不串
            _, b_back, _, _, _ = core.switch_class(
                loaded["profiles"], "三(1)班", "三(2)班",
                loaded["students"], loaded["session"], loaded["history"])
            self.assertEqual(b_back[0].status, "excused")
            self.assertNotIn("甲一", [s.name for s in b_back])


class R99ReleaseDocs(unittest.TestCase):
    """第99轮：README 逐项核对修正+升版+发布说明。核对发现：README
    「文件损坏自动恢复示例名单」已过时（第33轮起优先备份恢复）、
    文件清单测试范围停在 r81_90、缺 CHANGELOG。本轮修正并升 v1.1.0。"""

    def test_version_changelog_readme_consistent(self):
        self.assertEqual(core.__version__, "1.1.0")
        readme = read("README.md")
        self.assertIn("v1.1.0", readme.splitlines()[0])
        self.assertIn("优先从自动备份恢复真实名单", readme)
        self.assertIn("test_optimize_r91_100.py", readme)
        self.assertIn("CHANGELOG.md", readme)
        changelog = read("CHANGELOG.md")
        self.assertIn("v1.1.0", changelog)
        self.assertIn("v1.0.0", changelog)
        for batch in ("第 1–10 轮", "第 41–50 轮", "第 91–100 轮"):
            self.assertIn(batch, changelog)
        self.assertIn("未在 Windows 真机验证", changelog)


class R100OptimizeLogIntegrity(unittest.TestCase):
    """第100轮：OPTIMIZE-LOG 完整性自检——100 轮一行不少、编号 1-100
    各出现一次且顺序递增、每行含改进点与验证结果两列。"""

    def test_log_has_exactly_100_rounds_in_order(self):
        rows = []
        for line in read("OPTIMIZE-LOG.md").splitlines():
            m = re.match(r"^\| 第(\d+)轮 \| (.+) \| (.+) \|$", line)
            if m:
                rows.append((int(m.group(1)), m.group(2), m.group(3)))
        self.assertEqual([n for n, _, _ in rows], list(range(1, 101)))
        for n, improvement, verification in rows:
            self.assertGreater(len(improvement), 10, f"第{n}轮改进点过短")
            self.assertGreater(len(verification), 5, f"第{n}轮验证结果过短")
