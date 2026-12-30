"""第41–50轮优化测试：全屏红光警示 + 云端 TTS 逻辑层。

全部无头：假时钟/临时目录/mock 合成与播放，不真实联网、不真实出声、
不启动 GUI。GUI 显示/全屏覆盖任务栏/Windows 播报未真机验证。
"""
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import core
import tts
from core import Student


def students_with(pending=0, submitted=0, excused=0):
    out, i = [], 0
    for status, n in (("pending", pending), ("submitted", submitted),
                      ("excused", excused)):
        for _ in range(n):
            i += 1
            out.append(Student(f"{i:02d}", f"学生{i}", "第1组", status=status))
    return out


class TestR41FlashSchedule(unittest.TestCase):
    def test_interval_and_hard_cap(self):
        s = core.flash_schedule(1.5, flash_on=True)
        self.assertEqual(s["period_ms"], 667)
        self.assertEqual(s["bright_ms"] + s["dark_ms"], 667)
        self.assertEqual(s["color"], core.ALERT_BRIGHT)
        # 设置被改成 99Hz 也突破不了 2Hz 光敏上限，半周期 ≥250ms
        fast = core.flash_schedule(99)
        self.assertEqual(fast["hz"], 2.0)
        self.assertGreaterEqual(fast["interval_ms"], 250)
        self.assertEqual(core.flash_schedule(float("nan"))["hz"], 1.5)

    def test_static_mode_and_elapsed_phase(self):
        static = core.flash_schedule(1.5, enabled=False, flash_on=False)
        self.assertIsNone(static["interval_ms"])
        self.assertEqual(static["color"], core.ALERT_BRIGHT)  # 静态恒亮红
        # 按绝对时间算相位：0ms 亮、400ms（>半周期333）暗、700ms 回亮
        self.assertTrue(core.flash_schedule(1.5, elapsed_ms=0)["is_bright"])
        self.assertFalse(core.flash_schedule(1.5, elapsed_ms=400)["is_bright"])
        self.assertTrue(core.flash_schedule(1.5, elapsed_ms=700)["is_bright"])


class TestR42AlertLayout(unittest.TestCase):
    def test_layout_scales_with_count_and_screen(self):
        few = core.alert_layout(6, 1920, 1080)
        many = core.alert_layout(50, 1366, 768)
        self.assertGreater(few["font_size"], many["font_size"])
        self.assertGreaterEqual(many["font_size"], 14)
        # 每页行数×格高不超过可用高度（不溢出屏幕）
        self.assertLessEqual(many["rows_per_page"] * many["cell_h"], 768 - 240)
        huge = core.alert_layout(120, 1366, 768)
        self.assertGreater(huge["pages"], 1)
        self.assertEqual(core.alert_layout(0)["pages"], 1)

    def test_pager_wraps_and_clamps_when_names_removed(self):
        pager = core.AlertPager(count=90, per_page=30, interval=6)
        self.assertEqual(pager.pages, 3)
        self.assertFalse(pager.tick(100.0))       # 首次只记时
        self.assertFalse(pager.tick(105.0))       # 未到 6 秒
        self.assertTrue(pager.tick(106.0))
        self.assertEqual(pager.page, 1)
        pager.tick(112.0); pager.tick(118.0)
        self.assertEqual(pager.page, 0)           # 循环回第一页
        pager.page = 2
        pager.set_count(10)                       # 点名勾掉大半，页码夹回
        self.assertEqual((pager.page, pager.pages), (0, 1))
        self.assertFalse(pager.tick(999.0))       # 单页不翻


class TestR43AlertTimeout(unittest.TestCase):
    def test_celebration_auto_close_countdown(self):
        st = core.alert_timeout_state(0, 100, pending=0, celebration_since=100)
        self.assertEqual(st["action"], "countdown")
        self.assertIn("自动退出", st["hint"])
        st = core.alert_timeout_state(0, 108, pending=0, celebration_since=100)
        self.assertEqual(st["action"], "close")

    def test_pending_never_force_closed_only_hint(self):
        st = core.alert_timeout_state(0, 299, pending=3)
        self.assertEqual(st["action"], "none")
        st = core.alert_timeout_state(0, 360, pending=3)
        self.assertEqual(st["action"], "hint")
        self.assertIn("6 分钟", st["hint"])


class TestR44AlertViewState(unittest.TestCase):
    def test_empty_and_all_excused_not_celebration(self):
        self.assertEqual(core.alert_view_state([])["mode"], "empty")
        v = core.alert_view_state(students_with(excused=5))
        self.assertEqual(v["mode"], "all_excused")
        self.assertFalse(v["should_flash"])

    def test_celebration_and_alert_modes(self):
        v = core.alert_view_state(students_with(submitted=3, excused=1))
        self.assertEqual((v["mode"], v["bg"]), ("celebration", core.ALERT_CELEBRATION_BG))
        v = core.alert_view_state(students_with(pending=2, submitted=1),
                                  flash_on=False, flash_enabled=True)
        self.assertEqual((v["mode"], v["pending"], v["bg"]),
                         ("alert", 2, core.ALERT_DARK))
        self.assertTrue(v["should_flash"])
        v = core.alert_view_state(students_with(pending=1), flash_enabled=False)
        self.assertFalse(v["should_flash"])
        self.assertEqual(v["bg"], core.ALERT_BRIGHT)  # 关闪烁=静态红


class TestR45Segmentation(unittest.TestCase):
    def test_long_names_split_at_punctuation(self):
        names = "、".join(f"学生{i}" for i in range(1, 21))
        text = f"请各组长组织上收作业。还有20人未交：{names}，请尽快上交。"
        segs = tts.split_tts_segments(text, max_chars=50)
        self.assertGreater(len(segs), 2)
        self.assertTrue(all(len(s) <= 51 for s in segs))
        self.assertEqual(segs[0], "请各组长组织上收作业。")
        self.assertIn("学生1", "".join(segs))

    def test_short_and_empty(self):
        self.assertEqual(tts.split_tts_segments(core.DEFAULT_TTS_TEXT),
                         [core.DEFAULT_TTS_TEXT])
        self.assertEqual(tts.split_tts_segments(""), [core.DEFAULT_TTS_TEXT])


class TestR46SpokenNumbers(unittest.TestCase):
    def test_number_to_chinese(self):
        cases = {0: "零", 3: "三", 10: "十", 12: "十二", 20: "二十",
                 45: "四十五", 101: "一百零一", 110: "一百一十", 1001: "一千零一"}
        for n, want in cases.items():
            self.assertEqual(core.number_to_chinese(n), want, n)

    def test_spoken_context_only(self):
        self.assertEqual(tts.spoken_number_text("还有12人未交，第3组请催交"),
                         "还有十二人未交，第三组请催交")
        self.assertEqual(tts.spoken_number_text("共20人，练习册第5页"),
                         "共二十人，练习册第五页")
        # 年份/学号不乱转
        self.assertEqual(tts.spoken_number_text("2026年学号01"), "2026年学号01")
        segs = tts.prepare_spoken_segments("还有2人未交：甲、乙，请尽快上交。")
        self.assertIn("二人", segs[0])


class TestR47CachePrune(unittest.TestCase):
    def _make(self, d, name, size, age_seconds, now):
        path = os.path.join(d, name)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        os.utime(path, (now - age_seconds, now - age_seconds))
        return path

    def test_expired_fragment_and_count_limit(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            self._make(d, "tts_old.mp3", 2000, 40 * 86400, now)      # 过期
            self._make(d, "tts_frag.mp3", 100, 0, now)               # 残片
            keep = [self._make(d, f"tts_{i}.mp3", 2000, 100 - i, now)
                    for i in range(5)]
            other = self._make(d, "note.txt", 2000, 40 * 86400, now)  # 非缓存不动
            r = tts.prune_tts_cache(d, max_files=3, now=now)
            self.assertEqual(r["remaining"], 3)
            self.assertTrue(os.path.exists(keep[-1]))   # 最新的留
            self.assertTrue(os.path.exists(other))
            self.assertFalse(os.path.exists(os.path.join(d, "tts_old.mp3")))

    def test_size_limit_and_protect(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            paths = [self._make(d, f"tts_{i}.mp3", 3000, 100 - i, now)
                     for i in range(4)]
            r = tts.prune_tts_cache(d, max_files=100, max_bytes=7000,
                                    now=now, protect=paths[0])
            # 最旧的被保护则停删（刚合成要播的文件不能删）
            self.assertTrue(os.path.exists(paths[0]))
            self.assertEqual(r["deleted"], 0)


class TestR48RetryFallback(unittest.TestCase):
    def test_classify_and_plan(self):
        self.assertEqual(tts.classify_tts_error(ImportError("no edge_tts")),
                         "missing_dep")
        self.assertEqual(tts.classify_tts_error(TimeoutError()), "timeout")
        self.assertEqual(tts.classify_tts_error(ConnectionError("reset")), "network")
        self.assertEqual(tts.classify_tts_error(RuntimeError("合成结果为空")), "empty")
        self.assertFalse(tts.tts_retry_plan("missing_dep", 0)["retry"])
        self.assertTrue(tts.tts_retry_plan("network", 0)["retry"])
        self.assertFalse(tts.tts_retry_plan("network", 1)["retry"])  # 只重试1次

    def test_worker_retries_once_then_succeeds(self):
        calls = {"synth": 0, "play": 0, "sapi": 0}

        def flaky_synth(text, voice, rate, out):
            calls["synth"] += 1
            if calls["synth"] == 1:
                raise ConnectionError("network reset")
            with open(out, "wb") as f:
                f.write(b"x" * 2048)

        with tempfile.TemporaryDirectory() as d:
            player = tts.TTSPlayer(
                synthesizer=flaky_synth,
                mp3_player=lambda p: calls.__setitem__("play", calls["play"] + 1),
                sapi_speaker=lambda t, r: calls.__setitem__("sapi", calls["sapi"] + 1),
                sleep_fn=lambda s: None, cache_dir=d)
            done = threading.Event(); result = {}
            player.speak("请各组长组织上收作业",
                         on_done=lambda ok, msg: (result.update(ok=ok, msg=msg), done.set()))
            self.assertTrue(done.wait(5))
            self.assertTrue(result["ok"])
            self.assertEqual((calls["synth"], calls["play"], calls["sapi"]), (2, 1, 0))

    def test_missing_dep_goes_straight_to_sapi(self):
        calls = {"synth": 0, "sapi_text": ""}

        def no_dep(text, voice, rate, out):
            calls["synth"] += 1
            raise ImportError("No module named edge_tts")

        with tempfile.TemporaryDirectory() as d:
            player = tts.TTSPlayer(
                synthesizer=no_dep, mp3_player=lambda p: None,
                sapi_speaker=lambda t, r: calls.__setitem__("sapi_text", t),
                sleep_fn=lambda s: None, cache_dir=d)
            done = threading.Event(); result = {}
            player.speak("还有3人未交",
                         on_done=lambda ok, msg: (result.update(ok=ok, msg=msg), done.set()))
            self.assertTrue(done.wait(5))
            self.assertTrue(result["ok"])
            self.assertEqual(calls["synth"], 1)  # 没装依赖不重试
            self.assertEqual(calls["sapi_text"], "还有三人未交")  # 离线也念中文数字
            self.assertIn("missing_dep", result["msg"])


class TestR49SpeechQueue(unittest.TestCase):
    def test_queue_state_machine(self):
        q = tts.SpeechQueue()
        self.assertEqual(q.submit("a", "A"), "started")
        self.assertEqual(q.submit("a", "A2"), "rejected_same")
        self.assertEqual(q.submit("b", "B"), "queued")
        self.assertEqual(q.submit("c", "C"), "replaced")  # 最新覆盖待播
        self.assertEqual(q.finish_current(), "C")
        self.assertIsNone(q.finish_current())
        self.assertEqual(q.submit("d", "D"), "started")
        q.clear()
        self.assertEqual(q.submit("e", "E"), "started")

    def test_player_queues_latest_and_stop_clears(self):
        gate = threading.Event()
        played = []

        def slow_synth(text, voice, rate, out):
            gate.wait(5)
            with open(out, "wb") as f:
                f.write(b"x" * 2048)

        with tempfile.TemporaryDirectory() as d:
            player = tts.TTSPlayer(
                synthesizer=slow_synth,
                mp3_player=lambda p: played.append(p),
                sapi_speaker=lambda t, r: None,
                sleep_fn=lambda s: None, cache_dir=d)
            done = []
            self.assertTrue(player.speak("第一句", on_done=lambda ok, m: done.append("1")))
            time.sleep(0.05)
            self.assertTrue(player.speak("第二句", on_done=lambda ok, m: done.append("2")))
            self.assertEqual(player.last_speak_state, "queued")
            self.assertFalse(player.speak("第一句"))  # 与正在播相同拒绝
            gate.set()
            deadline = time.time() + 5
            while len(done) < 2 and time.time() < deadline:
                time.sleep(0.02)
            self.assertEqual(done, ["1", "2"])  # 排队的自动接播
            self.assertEqual(len(played), 2)


class TestR50NormalizeRequest(unittest.TestCase):
    def test_sanitize_placeholder_control_and_truncate(self):
        self.assertEqual(tts.sanitize_tts_text("还有{未交人數}人未交\x00\x07"),
                         "还有人未交")
        self.assertEqual(tts.sanitize_tts_text("  请  各组长 **收作业** "),
                         "请 各组长 收作业")
        self.assertEqual(tts.sanitize_tts_text(""), core.DEFAULT_TTS_TEXT)
        long_text = "请交作业。" * 100
        self.assertLessEqual(len(tts.sanitize_tts_text(long_text)), 300)

    def test_rate_mapping_and_voice_fallback(self):
        self.assertEqual(tts.edge_rate_str(20), "+20%")
        self.assertEqual(tts.edge_rate_str(-999), "-50%")
        self.assertEqual(tts.edge_rate_str("bad"), "+0%")
        self.assertEqual(tts.sapi_rate_value(50), 10)
        self.assertEqual(tts.sapi_rate_value(-50), -10)
        self.assertEqual(tts.sapi_rate_value(0), 0)
        req = tts.normalize_tts_request("收作业", voice="乱填的音色", rate=float("nan"))
        self.assertEqual(req["voice"], "zh-CN-XiaoxiaoNeural")
        self.assertEqual((req["rate"], req["edge_rate"], req["sapi_rate"]),
                         (0, "+0%", 0))


if __name__ == "__main__":
    unittest.main()
