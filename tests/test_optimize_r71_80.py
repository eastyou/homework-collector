"""第71-80轮优化测试：界面体验逻辑层（GUI 显示未真机验证）。"""
import unittest

import core
from core import Student


class TestR71Contrast(unittest.TestCase):
    def test_known_ratios_and_parsing(self):
        self.assertAlmostEqual(core.contrast_ratio("#000000", "#ffffff"), 21.0, places=1)
        self.assertAlmostEqual(core.contrast_ratio("white", "black"), 21.0, places=1)
        self.assertAlmostEqual(core.contrast_ratio("#fff", "#fff"), 1.0, places=6)
        # 顺序无关
        self.assertAlmostEqual(core.contrast_ratio("#b00000", "#ffffff"),
                               core.contrast_ratio("#ffffff", "#b00000"), places=9)
        self.assertEqual(core.parse_hex_color("#0a7"), (0, 170, 119))
        for bad in ("", "#12", "#gggggg", None, "blueish"):
            with self.assertRaises(ValueError):
                core.parse_hex_color(bad)

    def test_all_ui_pairs_pass_wcag(self):
        audit = core.audit_color_pairs(core.ui_color_pairs())
        failures = [a for a in audit if not a["ok"]]
        self.assertEqual(failures, [], f"配色未过对比度下限: {failures}")
        # 状态/主按钮/倒计时是正文级，必须 >=4.5
        for a in audit:
            if a["min_ratio"] == 4.5:
                self.assertGreaterEqual(a["ratio"], 4.5, a)

    def test_best_text_color(self):
        self.assertEqual(core.best_text_color("#ffffff"), "#000000")
        self.assertEqual(core.best_text_color("#7a0000"), "#ffffff")
        self.assertEqual(core.best_text_color("#ffd7d7"), "#000000")


class TestR72RosterLayout(unittest.TestCase):
    def test_narrow_window_no_clipped_column(self):
        # 最小窗口名单区约560px：旧固定4列必裁，新布局列宽总和不超可用宽
        layout = core.roster_layout(560, 50)
        self.assertLessEqual(layout["cols"] * layout["cell_width"], 560)
        self.assertLess(layout["cols"], 4)
        for width in (320, 560, 760, 1000, 1366, 1920, 2560):
            lay = core.roster_layout(width, 50)
            if lay["cols"] > 1:
                self.assertLessEqual(lay["cols"] * lay["cell_width"], width, lay)
            self.assertTrue(1 <= lay["cols"] <= 7)

    def test_font_tiers_and_count_adjust(self):
        self.assertEqual(core.roster_layout(560, 50)["font_size"], 10)
        self.assertEqual(core.roster_layout(760, 50)["font_size"], 11)
        self.assertEqual(core.roster_layout(1600, 50)["font_size"], 14)
        self.assertGreater(core.roster_layout(1600, 50)["cols"],
                           core.roster_layout(760, 50)["cols"])
        # 人少放大、人多缩小，封顶/保底
        self.assertEqual(core.roster_layout(760, 10)["font_size"], 12)
        self.assertEqual(core.roster_layout(1600, 10)["font_size"], 14)
        self.assertEqual(core.roster_layout(760, 500)["font_size"], 10)

    def test_bad_input_fallback(self):
        for bad in (None, "abc", -100, 0):
            lay = core.roster_layout(bad, "x")
            self.assertGreaterEqual(lay["cols"], 1)
            self.assertTrue(10 <= lay["font_size"] <= 14)


class TestR73WindowGeometry(unittest.TestCase):
    def test_parse_format_normalize(self):
        self.assertEqual(core.parse_window_geometry("1080x720+100+50"),
                         {"width": 1080, "height": 720, "x": 100, "y": 50})
        self.assertEqual(core.parse_window_geometry("900x600-1920+0")["x"], -1920)
        for bad in ("", "1080x720", "0x720+0+0", "abc", None):
            self.assertIsNone(core.parse_window_geometry(bad))
        self.assertEqual(core.normalize_window_geometry(" 1080x720+100+50 "),
                         "1080x720+100+50")
        self.assertEqual(core.normalize_window_geometry("junk"), "")

    def test_offscreen_moved_back_visible_kept(self):
        screen = [(0, 0, 1920, 1080)]
        kept = core.clamp_window_geometry("1080x720+100+50", screen)
        self.assertFalse(kept["moved"])
        self.assertEqual(kept["geometry"], "1080x720+100+50")
        # 副屏上关的程序：坐标在主屏外 → 移回主屏居中
        moved = core.clamp_window_geometry("1080x720+2500+100", screen)
        self.assertTrue(moved["moved"])
        self.assertTrue(0 <= moved["x"] and moved["x"] + moved["width"] <= 1920)
        # 双屏时负坐标副屏位置合法保留
        dual = [(0, 0, 1920, 1080), (-1920, 0, 1920, 1080)]
        self.assertFalse(core.clamp_window_geometry(
            "1080x720-1500+50", dual)["moved"])
        # 标题栏被拖到屏幕上方之外也救回
        self.assertTrue(core.clamp_window_geometry(
            "1080x720+100-500", screen)["moved"])

    def test_size_clamp_and_settings_roundtrip(self):
        small = core.clamp_window_geometry("400x300+0+0", [(0, 0, 1366, 768)])
        self.assertEqual((small["width"], small["height"]), (900, 600))
        tiny_screen = core.clamp_window_geometry("", [(0, 0, 800, 500)])
        self.assertLessEqual(tiny_screen["width"], 800)
        self.assertLessEqual(tiny_screen["height"], 500)
        settings = core.Settings.from_dict({"window_geometry": "1200x800+10+20"})
        self.assertEqual(settings.to_dict()["window_geometry"], "1200x800+10+20")
        self.assertEqual(core.Settings(window_geometry="bad").window_geometry, "")
        self.assertEqual(core.Settings.from_dict({}).window_geometry, "")


class TestR74Theme(unittest.TestCase):
    def test_high_contrast_meets_aaa_normal_meets_aa(self):
        hc = core.audit_color_pairs(
            [{**pair, "min_ratio": 7.0} for pair in core.theme_color_pairs("high_contrast")])
        self.assertEqual([a for a in hc if not a["ok"]], [])
        normal = core.audit_color_pairs(core.theme_color_pairs("normal"))
        self.assertEqual([a for a in normal if not a["ok"]], [])

    def test_normalize_and_palette_isolation(self):
        self.assertEqual(core.normalize_theme("high_contrast"), "high_contrast")
        for bad in ("dark", "", None, 42):
            self.assertEqual(core.normalize_theme(bad), "normal")
        palette = core.theme_palette("high_contrast")
        palette["status"][core.STATUS_PENDING]["bg"] = "#000000"
        self.assertNotEqual(
            core.THEMES["high_contrast"]["status"][core.STATUS_PENDING]["bg"],
            "#000000")  # 深拷贝，改副本不污染全局

    def test_settings_theme_roundtrip(self):
        settings = core.Settings.from_dict({"theme": "high_contrast"})
        self.assertEqual(settings.theme, "high_contrast")
        self.assertEqual(settings.to_dict()["theme"], "high_contrast")
        self.assertEqual(core.Settings(theme="neon").theme, "normal")
        self.assertEqual(core.Settings.from_dict({}).theme, "normal")  # 旧存档兼容


class TestR75StatusQueue(unittest.TestCase):
    def test_important_not_overwritten_by_info(self):
        q = core.StatusMessageQueue()
        self.assertEqual(q.push("⚠ 保存失败", 0, core.STATUS_IMPORTANT), "⚠ 保存失败")
        # 普通提示排队，不刷掉重要消息
        self.assertEqual(q.push("已撤销", 1), "⚠ 保存失败")
        self.assertEqual(q.current(29), "⚠ 保存失败")
        # 重要消息 30 秒过期后，排队的普通消息才显示（寿命从排队结束起算）
        self.assertEqual(q.current(31), "已撤销")
        self.assertEqual(q.current(31 + 13), "")  # 普通消息 12 秒后过期清除

    def test_latest_same_priority_and_dedupe(self):
        q = core.StatusMessageQueue()
        q.push("第一条", 0)
        self.assertEqual(q.push("第二条", 1), "第二条")
        q.push("第二条", 2)  # 同文案续命不堆叠
        self.assertEqual(q.pending_count(2), 2)
        self.assertEqual(q.current(13.5), "第二条")  # 续命到 14 秒
        self.assertEqual(q.push("", 3), "第二条")  # 空消息不冲掉现有
        q.clear()
        self.assertEqual(q.current(3), "")

    def test_new_important_replaces_and_ttl_clamp(self):
        q = core.StatusMessageQueue()
        q.push("旧警告", 0, core.STATUS_IMPORTANT)
        self.assertEqual(q.push("新警告", 1, core.STATUS_IMPORTANT, ttl=0), "新警告")
        self.assertEqual(q.current(2.5), "旧警告")  # ttl 夹到至少1秒后回落旧警告
        self.assertEqual(q.current(100), "")


class TestR76ButtonAvailability(unittest.TestCase):
    def _students(self, statuses):
        return [Student(f"{i+1:02d}", f"学生{i+1}", "第1组", status=st)
                for i, st in enumerate(statuses)]

    def test_in_progress_all_enabled(self):
        avail = core.action_availability(
            self._students([core.STATUS_PENDING, core.STATUS_SUBMITTED]),
            can_undo=True)
        for key in ("start", "alert", "speak", "copy_pending", "roll_call",
                    "export_pending", "pending_image", "undo"):
            self.assertTrue(avail[key]["enabled"], key)
        self.assertFalse(avail["redo"]["enabled"])
        self.assertIn("重做", avail["redo"]["reason"])

    def test_all_done_disables_pending_actions_only(self):
        avail = core.action_availability(
            self._students([core.STATUS_SUBMITTED, core.STATUS_LATE]))
        for key in ("alert", "copy_pending", "copy_compact", "export_pending",
                    "pending_image", "roll_call"):
            self.assertFalse(avail[key]["enabled"], key)
            self.assertIn("交齐", avail[key]["reason"])
        # 播报感谢/导出全表/组长清单确认仍可用
        for key in ("start", "speak", "export", "copy_leader", "history"):
            self.assertTrue(avail[key]["enabled"], key)

    def test_empty_and_all_excused(self):
        empty = core.action_availability([])
        self.assertFalse(empty["start"]["enabled"])
        self.assertIn("导入", empty["start"]["reason"])
        self.assertTrue(empty["history"]["enabled"])  # 点开看空状态引导
        excused = core.action_availability(self._students([core.STATUS_EXCUSED]))
        self.assertFalse(excused["alert"]["enabled"])
        self.assertIn("请假", excused["alert"]["reason"])
        self.assertTrue(excused["export"]["enabled"])

    def test_history_can_undo_redo_flags(self):
        students = self._students([core.STATUS_PENDING])
        history = core.StatusHistory()
        self.assertFalse(history.can_undo)
        history.push(students)
        students[0].status = core.STATUS_SUBMITTED
        self.assertTrue(history.can_undo)
        self.assertTrue(history.undo(students))
        self.assertTrue(history.can_redo)


class TestR77TouchTarget(unittest.TestCase):
    def test_targets_meet_48px_across_fonts_and_scales(self):
        for font in (10, 11, 12, 13, 14):
            for scale in (1.0, 1.25, 1.5):
                lay = core.touch_target_layout(font, scale)
                self.assertGreaterEqual(lay["name_height_px"], 48, lay)
                self.assertGreaterEqual(lay["delete_width_px"], 48, lay)
                self.assertGreaterEqual(lay["delete_chars"], 3)

    def test_smaller_font_needs_more_padding(self):
        self.assertGreaterEqual(core.touch_target_layout(10)["button_ipady"],
                                core.touch_target_layout(14)["button_ipady"])
        self.assertGreaterEqual(core.touch_target_layout(10)["delete_ipadx"],
                                core.touch_target_layout(14)["delete_ipadx"])

    def test_bad_input_clamped(self):
        for font, scale in ((None, None), ("x", float("nan")), (100, 99), (1, 0)):
            lay = core.touch_target_layout(font, scale)
            self.assertTrue(9 <= lay["font_size"] <= 20)
            self.assertTrue(0.75 <= lay["scale"] <= 2.5)
            self.assertGreaterEqual(lay["name_height_px"], 48)


class TestR78ProgressAppearance(unittest.TestCase):
    def test_bands_and_boundaries(self):
        cases = [(0, "low"), (49.9, "low"), (50, "mid"), (79.9, "mid"),
                 (80, "high"), (99.9, "high"), (100, "done")]
        for rate, band in cases:
            got = core.progress_appearance(rate, total=50, pending=5)
            self.assertEqual(got["band"], band, rate)
        self.assertIn("还差 5 人", core.progress_appearance(90, 50, 5)["label"])
        self.assertIn("交齐", core.progress_appearance(100, 50, 0)["label"])

    def test_empty_and_clamp(self):
        empty = core.progress_appearance(100, total=0, pending=0)
        self.assertEqual(empty["band"], "empty")
        self.assertEqual(empty["percent"], 0.0)  # 空名单不误报100%
        self.assertEqual(core.progress_appearance(float("nan"), 50, 5)["percent"], 0.0)
        self.assertEqual(core.progress_appearance(150, 50, 0)["percent"], 100.0)
        self.assertEqual(core.progress_appearance(-5, 50, 5)["percent"], 0.0)
        self.assertEqual(core.progress_appearance("x", 50, 5)["band"], "low")

    def test_theme_variants_differ_and_readable(self):
        normal = core.progress_appearance(30, 50, 35, "normal")
        hc = core.progress_appearance(30, 50, 35, "high_contrast")
        self.assertNotEqual(normal["color"], hc["color"])
        # 填充色与白字/黑字至少一种过3:1（条内百分比大字）
        for appearance in (normal, hc):
            self.assertGreaterEqual(
                core.contrast_ratio(core.best_text_color(appearance["color"]),
                                    appearance["color"]), 3.0)


class TestR79EmptyStates(unittest.TestCase):
    def test_all_kinds_have_action_guidance(self):
        for kind in ("roster", "search", "only_pending_done", "no_pending",
                     "all_excused", "history"):
            state = core.empty_state(kind)
            self.assertTrue(state["title"] and state["detail"] and state["action"], kind)
            self.assertIn(state["title"], state["text"])
            self.assertIn("👉", state["text"])
        self.assertEqual(core.empty_state("bogus")["kind"], "roster")

    def test_roster_empty_kind_distinguishes_causes(self):
        done = [Student("01", "张三", "第1组", status=core.STATUS_SUBMITTED)]
        pending = [Student("01", "张三", "第1组")]
        self.assertEqual(core.roster_empty_kind([]), "roster")
        self.assertEqual(core.roster_empty_kind(done, only_pending=True),
                         "only_pending_done")
        self.assertEqual(core.roster_empty_kind(pending, query="不存在的人"),
                         "search")
        self.assertIsNone(core.roster_empty_kind(pending))
        self.assertIsNone(core.roster_empty_kind(done))
        # 只看未交+搜不到已交者：仍有未交时归搜索问题
        self.assertEqual(core.roster_empty_kind(pending, query="李四",
                                                only_pending=True), "search")


class TestR80ShortcutSingleSource(unittest.TestCase):
    def test_every_table_entry_maps_and_no_duplicate_combo(self):
        combos = [(e["keysym"], e["ctrl"], e["shift"]) for e in core.SHORTCUTS]
        self.assertEqual(len(combos), len(set(combos)))
        for entry in core.SHORTCUTS:
            self.assertEqual(
                core.shortcut_action(entry["keysym"], entry["ctrl"], entry["shift"]),
                entry["action"], entry)

    def test_old_mapping_regression(self):
        self.assertEqual(core.shortcut_action("F5"), "alert")
        self.assertEqual(core.shortcut_action("Escape"), "close_alert")
        self.assertEqual(core.shortcut_action("E", ctrl=True), "export")
        self.assertEqual(core.shortcut_action("z", ctrl=True, shift=True), "redo")
        self.assertIsNone(core.shortcut_action("c", ctrl=True))  # 普通复制不拦截
        self.assertIsNone(core.shortcut_action("F5", ctrl=True))
        self.assertIsNone(core.shortcut_action("a"))
        self.assertEqual(core.shortcut_action("F1"), "help")

    def test_help_text_generated_from_table(self):
        text = core.help_text()
        for entry in core.SHORTCUTS:
            self.assertIn(entry["keys"], text)
            self.assertIn(entry["description"], text)
        self.assertIn("光敏", text)


if __name__ == "__main__":
    unittest.main()
