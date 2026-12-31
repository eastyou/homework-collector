"""云端 TTS 播报：优先 edge-tts 云端合成，失败降级 Windows SAPI 离线播报。

- 默认文案一字不差：「请各组长组织上收作业」（core.DEFAULT_TTS_TEXT）
- edge-tts 是可选依赖（见 requirements.txt）；没装/断网/合成失败 → SAPI。
- Windows 上 mp3 用 winmm (MCI) 播放，无需额外播放器；SAPI 用 PowerShell System.Speech。
- 非 Windows 环境优雅降级：尝试系统播放器（afplay/ffplay/mpv），都没有则返回失败信息，不崩溃。
- 防重叠：播报中再次调用直接返回 False；stop() 可中途停止。
- 第45-50轮：文案分段合成、数字中文读法、缓存清理、失败分类重试、
  最新优先播报队列、入口文案清洗与语速映射（逻辑可测，不联网不出声）。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from core import (DEFAULT_TTS_TEXT, TTS_CACHE_DIRNAME, clamp_tts_rate,
                  number_to_chinese)

IS_WINDOWS = sys.platform.startswith("win")


# ---------------------------------------------------------------- 入口规范化（第50轮）
_VOICE_RE = re.compile(r"[A-Za-z]{2,3}-[A-Za-z]{2,4}-[A-Za-z]+Neural")
TTS_TEXT_MAX = 300


def sanitize_tts_text(text, max_chars: int = TTS_TEXT_MAX) -> str:
    """播报文案清洗（第50轮）：去控制字符/零宽字符、未替换占位符兜底删除
    （此前模板写错 {未交人數} 会把花括号原样念出来）、去 Markdown 符号、
    折叠空白、超长在句读处截断。清洗后为空回默认文案。"""
    # 200K第6轮：布尔/NaN/inf 此前念出 True/nan/inf；max_chars 脏值此前崩
    if isinstance(max_chars, bool):
        max_chars = TTS_TEXT_MAX
    try:
        max_chars = int(max_chars)
    except (TypeError, ValueError, OverflowError):
        max_chars = TTS_TEXT_MAX
    max_chars = max(10, min(2000, max_chars))
    if isinstance(text, bool) or text is None:
        text = ""
    elif isinstance(text, float) and (text != text or text in (float("inf"), float("-inf"))):
        text = ""
    else:
        text = str(text)
    # 链接与表情符号不念：此前整串 URL/emoji 会被逐字合成
    text = re.sub(r"https?://\S+|www\.\S+", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", text)
    text = "".join(c for c in text if ord(c) >= 32 and ord(c) != 127)
    text = re.sub(r"[\u200b-\u200d\ufeff]", "", text)
    text = re.sub(r"\{[^{}]{0,20}\}", "", text)  # 未替换占位符不念出来
    text = text.replace("*", "").replace("#", "").replace("`", "")
    text = re.sub(r"\s+", " ", text).strip(" ，,；;、")
    if len(text) > max_chars:
        cut = text[:max_chars]
        for sep in "。！？；":
            idx = cut.rfind(sep)
            if idx >= max_chars // 2:
                cut = cut[:idx + 1]
                break
        text = cut.strip()
    return text or DEFAULT_TTS_TEXT


def edge_rate_str(rate) -> str:
    """语速百分比 → edge-tts rate 字符串（第50轮）：夹取后恒带符号，如 +20%。"""
    return f"{clamp_tts_rate(rate):+d}%"


def sapi_rate_value(rate) -> int:
    """语速百分比 → SAPI Rate -10..10（第50轮）：±50% 对应 ±10，线性映射。"""
    return max(-10, min(10, round(clamp_tts_rate(rate) / 5)))


def normalize_tts_request(text=DEFAULT_TTS_TEXT, voice="zh-CN-XiaoxiaoNeural",
                          rate=0) -> dict:
    """播报请求规范化（第50轮）：文案清洗、音色非法回默认、语速夹取并
    同时给出 edge/SAPI 两种映射，worker 不再各自乱算。"""
    voice = voice.strip() if isinstance(voice, str) else ""
    if not _VOICE_RE.fullmatch(voice):
        voice = "zh-CN-XiaoxiaoNeural"
    rate = clamp_tts_rate(rate)
    return {"text": sanitize_tts_text(text), "voice": voice, "rate": rate,
            "edge_rate": edge_rate_str(rate), "sapi_rate": sapi_rate_value(rate)}


# ---------------------------------------------------------------- 分段与读法（第45-46轮）
def split_tts_segments(text: str, max_chars: int = 50) -> list[str]:
    """长文案分段（第45轮）：先按句读切句，过长句再按顿号/逗号切，
    还长则硬切。分段合成的好处：第一段先出声、单段失败不拖垮整段、
    缓存粒度细（名单变了只重合成名单段）。"""
    text = sanitize_tts_text(text, max_chars=2000)
    if isinstance(max_chars, bool):
        max_chars = 50
    try:
        max_chars = int(max_chars)
    except (TypeError, ValueError, OverflowError):
        max_chars = 50
    max_chars = max(10, min(500, max_chars))
    pieces = [p for p in re.split(r"(?<=[。！？；])", text) if p.strip()]
    segments: list[str] = []
    for piece in pieces:
        while len(piece) > max_chars:
            window = piece[:max_chars]
            cut = max(window.rfind("、"), window.rfind("，"), window.rfind(","))
            if cut < max_chars // 3:
                cut = max_chars - 1
            segments.append(piece[:cut + 1].strip())
            piece = piece[cut + 1:].strip()
        if piece.strip():
            segments.append(piece.strip())
    return segments or [DEFAULT_TTS_TEXT]


def spoken_number_text(text: str) -> str:
    """数字中文读法（第46轮）：只转播报语境里的数字——N人/N组/第N/共N/
    N页/N课/N分钟，避免把年份学号念错；12人→十二人、第3组→第三组。
    显示文案不动（状态栏仍显示数字），只在送合成前转换。"""
    text = str(text or "")
    # 200K第6轮：小数/百分比/区间先转，否则 2.5分钟会念成「2.五分钟」
    def _dec(whole: str, frac: str) -> str:
        return (number_to_chinese(int(whole)) + "点"
                + "".join(number_to_chinese(int(c)) for c in frac))
    text = re.sub(r"(\d+)\.(\d+)(%|％)",
                  lambda m: "百分之" + _dec(m.group(1), m.group(2)), text)
    text = re.sub(r"(\d+)\.(\d+)(分钟|秒|分)",
                  lambda m: _dec(m.group(1), m.group(2)) + m.group(3), text)
    text = re.sub(r"(\d+)(%|％)",
                  lambda m: "百分之" + number_to_chinese(int(m.group(1))), text)
    text = re.sub(r"第(\d+)\s*[-~～]\s*(\d+)",
                  lambda m: "第" + number_to_chinese(int(m.group(1)))
                  + "至" + number_to_chinese(int(m.group(2))), text)
    text = re.sub(r"第(\d+)", lambda m: "第" + number_to_chinese(int(m.group(1))), text)
    text = re.sub(r"(\d+)(人|组|页|课|名|次|分钟|秒)",
                  lambda m: number_to_chinese(int(m.group(1))) + m.group(2), text)
    text = re.sub(r"共(\d+)", lambda m: "共" + number_to_chinese(int(m.group(1))), text)
    return text


def prepare_spoken_segments(text: str, max_chars: int = 50) -> list[str]:
    """送合成前的完整准备：分段 + 每段数字读法转换。"""
    return [spoken_number_text(seg) for seg in split_tts_segments(text, max_chars)]


# ---------------------------------------------------------------- 缓存清理（第47轮）
CACHE_MAX_FILES = 100
CACHE_MAX_BYTES = 50 * 1024 * 1024
CACHE_MAX_AGE = 30 * 24 * 3600
CACHE_MIN_VALID_BYTES = 512  # 小于此多半是合成中断的残片，不能复用


def prune_tts_cache(cache_dir: str, max_files: int = CACHE_MAX_FILES,
                    max_bytes: int = CACHE_MAX_BYTES,
                    max_age_seconds: float = CACHE_MAX_AGE,
                    now: float | None = None, protect: str | None = None) -> dict:
    """缓存清理（第47轮）：此前 tts_cache 只进不出，名单天天变、缓存
    无限涨。策略：先删过期（>30天），再按最久未用删到文件数/总大小
    上限内；只删 tts_*.mp3，protect 的文件（刚合成要播的）不删。
    删失败不抛异常。返回删除统计。"""
    now = time.time() if now is None else now
    result = {"deleted": 0, "freed_bytes": 0, "remaining": 0}
    try:
        names = [n for n in os.listdir(cache_dir)
                 if n.startswith("tts_") and n.endswith(".mp3")]
    except OSError:
        return result
    entries = []
    for name in names:
        path = os.path.join(cache_dir, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        entries.append({"path": path, "size": st.st_size, "mtime": st.st_mtime})
    entries.sort(key=lambda e: e["mtime"])  # 最旧在前

    def _delete(entry) -> bool:
        if protect and os.path.abspath(entry["path"]) == os.path.abspath(protect):
            return False
        try:
            os.unlink(entry["path"])
        except OSError:
            return False
        result["deleted"] += 1
        result["freed_bytes"] += entry["size"]
        return True

    kept = []
    for e in entries:  # 过期与残片先清
        if now - e["mtime"] > max_age_seconds or e["size"] < CACHE_MIN_VALID_BYTES:
            if not _delete(e):
                kept.append(e)
        else:
            kept.append(e)
    total = sum(e["size"] for e in kept)
    while kept and (len(kept) > max_files or total > max_bytes):
        victim = kept[0]
        if protect and os.path.abspath(victim["path"]) == os.path.abspath(protect):
            break
        kept.pop(0)
        if _delete(victim):
            total -= victim["size"]
    result["remaining"] = len(kept)
    return result


# ---------------------------------------------------------------- 失败分类与重试（第48轮）
def classify_tts_error(exc: BaseException) -> str:
    """edge-tts 失败分类（第48轮）：决定重试还是立刻降级。
    missing_dep=没装依赖（重试无意义）；timeout/network=可能瞬时故障；
    empty=合成残片；unknown=其他。"""
    if isinstance(exc, (ImportError, ModuleNotFoundError)):
        return "missing_dep"
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if isinstance(exc, TimeoutError) or "timeout" in name or "timed out" in msg:
        return "timeout"
    if "为空" in str(exc) or "empty" in msg:
        return "empty"
    if isinstance(exc, (ConnectionError, OSError)) or any(
            k in msg or k in name for k in
            ("connect", "network", "dns", "getaddrinfo", "ssl", "eof", "reset")):
        return "network"
    return "unknown"


def tts_retry_plan(kind: str, attempt: int) -> dict:
    """重试决策（第48轮）：瞬时故障最多重试 1 次（教室里等太久不如
    立刻离线播报）；没装依赖/未知错误不重试直接降级 SAPI。"""
    if kind in ("timeout", "network", "empty") and attempt < 1:
        return {"retry": True, "backoff_seconds": 0.8, "then": "retry_cloud"}
    return {"retry": False, "backoff_seconds": 0, "then": "fallback_sapi"}


# ---------------------------------------------------------------- 播报队列（第49轮）
class SpeechQueue:
    """最新优先播报队列状态机（第49轮）：播报中再按 F6 此前直接拒绝，
    老师以为没按上。现在：空闲→立即播；播报中→排队一个待播（最新
    覆盖旧待播，如倒计时到点文案盖过催交文案）；与正在播的相同→
    拒绝防重复念。stop 清空待播。"""

    def __init__(self) -> None:
        self.current_key: str | None = None
        self.pending = None  # (key, payload)

    def submit(self, key: str, payload) -> str:
        if self.current_key is None:
            self.current_key = key
            return "started"
        if key == self.current_key:
            return "rejected_same"
        replaced = self.pending is not None
        self.pending = (key, payload)
        return "replaced" if replaced else "queued"

    def finish_current(self) -> object:
        """当前播完：有待播则提升为当前并返回其 payload，否则空闲。"""
        if self.pending is not None:
            key, payload = self.pending
            self.pending = None
            self.current_key = key
            return payload
        self.current_key = None
        return None

    def clear(self) -> None:
        self.current_key = None
        self.pending = None


def _cache_dir() -> str:
    base = os.path.dirname(os.path.abspath(__file__))
    if getattr(sys, "frozen", False):  # PyInstaller 打包后
        base = os.path.dirname(os.path.abspath(sys.executable))
    path = os.path.join(base, TTS_CACHE_DIRNAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        import tempfile
        path = os.path.join(tempfile.gettempdir(), "homework_collector_tts")
        os.makedirs(path, exist_ok=True)
    return path


def _cache_path(text: str, voice: str, rate: int, cache_dir: str | None = None) -> str:
    key = hashlib.sha256(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()[:24]
    return os.path.join(cache_dir or _cache_dir(), f"tts_{key}.mp3")


def synthesize_edge_tts(text: str, voice: str, rate: int, out_path: str) -> None:
    """用 edge-tts 云端合成 mp3。未安装或断网时抛异常，由调用方降级。"""
    import asyncio

    import edge_tts  # 可选依赖，未装会 ImportError

    rate_str = edge_rate_str(rate)

    async def _run():
        communicate = edge_tts.Communicate(text, voice, rate=rate_str)
        # 第48轮：云端合成加 15 秒超时，教室网络卡住时不无限等，超时走重试/降级
        await asyncio.wait_for(communicate.save(out_path), timeout=15)

    asyncio.run(_run())
    if not (os.path.exists(out_path) and os.path.getsize(out_path) > 0):
        raise RuntimeError("edge-tts 合成结果为空")


class TTSPlayer:
    """线程安全的播报器。speak() 非阻塞，on_done(ok, message) 在后台线程回调。"""

    def __init__(self, synthesizer=None, mp3_player=None, sapi_speaker=None,
                 sleep_fn=None, cache_dir: str | None = None) -> None:
        # 依赖可注入（第48轮）：测试用 mock 合成/播放，不联网不出声
        self._synthesizer = synthesizer or synthesize_edge_tts
        self._mp3_player = mp3_player  # None 时用内置 _play_mp3
        self._sapi_speaker = sapi_speaker  # None 时用内置 _speak_sapi
        self._sleep = sleep_fn or time.sleep
        self._cache_dir_override = cache_dir
        self._lock = threading.Lock()
        self._speaking = False
        self._queue = SpeechQueue()
        self.last_speak_state = ""
        self._proc: subprocess.Popen | None = None
        self._stop_flag = threading.Event()
        self._mci_alias = "hw_tts"

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._speaking

    def speak(self, text: str = DEFAULT_TTS_TEXT, voice: str = "zh-CN-XiaoxiaoNeural",
              rate: int = 0, on_done=None) -> bool:
        """开始播报（第49轮队列）：空闲立即播；播报中排队最新一条
        （返回 True，last_speak_state=queued/replaced）；与正在播的
        相同文案拒绝（False，防重复念同一句）。"""
        req = normalize_tts_request(text, voice, rate)
        with self._lock:
            state = self._queue.submit(req["text"], (req, on_done))
            self.last_speak_state = state
            if state == "rejected_same":
                return False
            if state != "started":
                return True  # 已排队，当前播完自动接播
            self._speaking = True
        self._stop_flag.clear()
        t = threading.Thread(target=self._speak_worker, args=(req, on_done), daemon=True)
        t.start()
        return True

    def stop(self) -> None:
        with self._lock:
            self._queue.clear()  # 第49轮：停止同时清掉待播，不停完又念排队的
        self._stop_flag.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        if IS_WINDOWS:
            self._mci(f"stop {self._mci_alias}")
            self._mci(f"close {self._mci_alias}")

    # ------------------------------------------------------------ 内部
    def _finish(self, on_done, ok: bool, message: str) -> bool:
        self._proc = None
        if on_done is not None:
            try:
                on_done(ok, message)
            except Exception:  # 第84轮保留宽捕获：界面回调异常不可预知，不能带崩播报线程
                pass
        # 第49轮：有排队待播且未被 stop 时自动接播
        with self._lock:
            nxt = None if self._stop_flag.is_set() else self._queue.finish_current()
            if self._stop_flag.is_set():
                self._queue.clear()
            if nxt is None:
                self._speaking = False
        if nxt is not None:
            req, next_done = nxt
            t = threading.Thread(target=self._speak_worker,
                                 args=(req, next_done), daemon=True)
            t.start()

    def _synthesize_with_retry(self, segment: str, req: dict, mp3: str) -> None:
        """单段云端合成（第48轮）：按失败分类决定重试 1 次或立刻降级。"""
        attempt = 0
        while True:
            try:
                self._synthesizer(segment, req["voice"], req["rate"], mp3)
                return
            except Exception as exc:  # 第84轮保留：edge-tts 第三方异常类型不可枚举
                plan = tts_retry_plan(classify_tts_error(exc), attempt)
                if not plan["retry"] or self._stop_flag.is_set():
                    raise
                attempt += 1
                self._sleep(plan["backoff_seconds"])

    def _speak_worker(self, req, on_done) -> None:
        text, voice, rate = req["text"], req["voice"], req["rate"]
        # 1) 云端 edge-tts：分段合成+缓存复用（第45/47轮）
        try:
            cache_dir = self._cache_dir_override or _cache_dir()
            for segment in prepare_spoken_segments(text):
                if self._stop_flag.is_set():
                    return self._finish(on_done, False, "已停止")
                mp3 = _cache_path(segment, voice, rate, cache_dir)
                valid = os.path.exists(mp3) and os.path.getsize(mp3) >= CACHE_MIN_VALID_BYTES
                if not valid:
                    if os.path.exists(mp3):
                        try:
                            os.unlink(mp3)  # 残片缓存删掉重合成，不复用坏文件
                        except OSError:
                            pass
                    self._synthesize_with_retry(segment, req, mp3)
                    prune_tts_cache(cache_dir, protect=mp3)
                if self._stop_flag.is_set():
                    return self._finish(on_done, False, "已停止")
                if self._mp3_player is not None:
                    self._mp3_player(mp3)
                else:
                    self._play_mp3(mp3)
            return self._finish(on_done, True, "云端语音播报完成")
        except Exception as cloud_exc:  # 第84轮保留：云端合成/播放失败统一降级 SAPI
            if self._stop_flag.is_set():
                return self._finish(on_done, False, "已停止")
            kind = classify_tts_error(cloud_exc)
            cloud_msg = f"云端 TTS 不可用（{kind}：{cloud_exc}）"
        # 2) 降级：Windows SAPI 离线播报（念数字读法转换后的整段）
        try:
            spoken = spoken_number_text(text)
            if self._sapi_speaker is not None:
                self._sapi_speaker(spoken, rate)
            else:
                self._speak_sapi(spoken, rate)
            return self._finish(on_done, True, cloud_msg + "，已用离线语音播报")
        except Exception as sapi_exc:  # 第84轮保留：SAPI 子进程失败统一报错
            return self._finish(on_done, False, f"{cloud_msg}；离线播报也失败（{sapi_exc}）")

    def _mci(self, command: str) -> None:
        import ctypes
        ctypes.windll.winmm.mciSendStringW(command, None, 0, None)

    def _play_mp3(self, path: str) -> None:
        if IS_WINDOWS:
            self._mci(f'close {self._mci_alias}')
            self._mci(f'open "{path}" type mpegvideo alias {self._mci_alias}')
            self._mci(f"play {self._mci_alias} wait")
            self._mci(f"close {self._mci_alias}")
            return
        for player, args in (("afplay", []), ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"]),
                             ("mpv", ["--no-video"]), ("mpg123", ["-q"])):
            exe = shutil.which(player)
            if exe:
                self._proc = subprocess.Popen([exe, *args, path],
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._proc.wait()
                return
        raise RuntimeError("当前系统没有可用的 mp3 播放器（非 Windows 环境）")

    def _speak_sapi(self, text: str, rate: int) -> None:
        if not IS_WINDOWS:
            raise RuntimeError("SAPI 离线播报仅支持 Windows")
        sapi_rate = sapi_rate_value(rate)  # 第50轮统一映射
        safe_text = text.replace("'", "''")
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {sapi_rate}; "
            f"$s.Speak('{safe_text}')"
        )
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._proc.wait()
        if self._proc.returncode not in (0, None) and not self._stop_flag.is_set():
            raise RuntimeError(f"PowerShell SAPI 退出码 {self._proc.returncode}")
