"""科代表收作业助手 —— 纯逻辑模块（无 GUI 依赖，可单元测试）。

状态四态：pending=未交，submitted=已交，late=迟交，excused=请假/免交。
迟交计入完成率（作业交了），但单独统计、导出标「迟交」。
完成率分母 = 总人数 - 免交人数（应交人数）。
"""
from __future__ import annotations

import csv
import functools
import io
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Iterable, Optional

# 第81轮：版本号/应用名单源——只在这里定义，app 窗口标题、--version、
# 打包脚本与 README 校验都引用它，改版本只改一处，防多处写死漂移。
__version__ = "1.1.0"
APP_NAME = "科代表收作业助手"
DATA_FILENAME = "data.json"
# 第86轮：落盘文件名/目录名常量集中（此前备份/日志/缓存目录名
# 散落在 core/app/tts 三处写死，改名漏一处就数据对不上）
BACKUP_DIRNAME = "backups"
LOG_FILENAME = "app.log"
TTS_CACHE_DIRNAME = "tts_cache"
LOCK_SUFFIX = ".lock"
SELFTEST_REPORT_FILENAME = "selftest-result.txt"


def app_title() -> str:
    """窗口标题（第81轮）：应用名+版本号单源拼接。"""
    return f"{APP_NAME} v{__version__}"


DEFAULT_TTS_TEXT = "请各组长组织上收作业"
ALERT_TEXT = "请未交作业的同学尽快上交"
STATUS_PENDING = "pending"
STATUS_SUBMITTED = "submitted"
STATUS_LATE = "late"
STATUS_EXCUSED = "excused"
STATUSES = (STATUS_PENDING, STATUS_SUBMITTED, STATUS_LATE, STATUS_EXCUSED)
STATUS_LABELS = {STATUS_PENDING: "未交", STATUS_SUBMITTED: "已交",
                 STATUS_LATE: "迟交", STATUS_EXCUSED: "请假/免交"}
# 点击循环顺序：未交 -> 已交 -> 迟交 -> 请假/免交 -> 未交
_CYCLE = {STATUS_PENDING: STATUS_SUBMITTED, STATUS_SUBMITTED: STATUS_LATE,
          STATUS_LATE: STATUS_EXCUSED, STATUS_EXCUSED: STATUS_PENDING}
# 200K第4轮：老师手改 data.json 常见中文状态/打勾符号，此前一律清回未交
_STATUS_ALIASES = {
    "未交": STATUS_PENDING, "没交": STATUS_PENDING, "pending": STATUS_PENDING,
    "已交": STATUS_SUBMITTED, "交了": STATUS_SUBMITTED, "√": STATUS_SUBMITTED,
    "✓": STATUS_SUBMITTED, "✔": STATUS_SUBMITTED, "submitted": STATUS_SUBMITTED,
    "done": STATUS_SUBMITTED,
    "迟交": STATUS_LATE, "晚交": STATUS_LATE, "late": STATUS_LATE,
    "请假": STATUS_EXCUSED, "免交": STATUS_EXCUSED, "请假/免交": STATUS_EXCUSED,
    "excused": STATUS_EXCUSED,
}


def normalize_status(raw) -> Optional[str]:
    """状态规范化（200K第4轮）：英文四态/中文标签/√ 都认，认不出返回 None。"""
    if not isinstance(raw, str):
        return None
    return _STATUS_ALIASES.get(raw.strip().lower())

FLASH_HZ_DEFAULT = 1.5
FLASH_HZ_MIN = 0.5
FLASH_HZ_MAX = 2.0  # 光敏安全上限


def clamp_flash_hz(hz: float) -> float:
    """闪烁频率夹取（第35轮）：NaN/布尔/乱填回默认——此前 NaN 会被夹成上限 2Hz，
    等于设置坏了反而闪得最快，光敏风险；±inf 按上下限夹。"""
    import math
    if isinstance(hz, bool):
        return FLASH_HZ_DEFAULT
    try:
        hz = float(hz)
    except (TypeError, ValueError):
        return FLASH_HZ_DEFAULT
    if math.isnan(hz):
        return FLASH_HZ_DEFAULT
    return max(FLASH_HZ_MIN, min(FLASH_HZ_MAX, hz))


def clamp_tts_rate(rate) -> int:
    """语速夹取 -50..+50（第35轮）：字符串数字/浮点可解析，NaN/布尔/乱填回 0。"""
    import math
    if isinstance(rate, bool):
        return 0
    try:
        rate = float(rate)
    except (TypeError, ValueError):
        return 0
    if math.isnan(rate):
        return 0
    return max(-50, min(50, round(rate)))


def clamp_countdown_minutes(minutes, default: float = 5) -> float:
    """倒计时分钟夹取 1..120（第35轮）：NaN 此前会被夹成 120 分钟，改回默认 5。"""
    import math
    if isinstance(minutes, bool):
        return float(default)
    try:
        minutes = float(minutes)
    except (TypeError, ValueError):
        return float(default)
    if math.isnan(minutes):
        return float(default)
    return max(1.0, min(120.0, minutes))


_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00ad\u2060"), None)


# 第68轮：正则预编译（此前 clean_name/_natural_key 每次调用 import re+现场编译）
_NAME_BULLET_RE = re.compile(r"^[•·\-—]\s*")
_NAME_PREFIX_RE = re.compile(
    r"^(?:no\.?\s*)?(?:\(|（|\[|【)?\d{1,3}\s*(?:\.|、|\)|）|\]|】|:|：)\s*",
    re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_FLOAT_ID_RE = re.compile(r"(\d+)\.0+")
_NATURAL_SPLIT_RE = re.compile(r"(\d+)")
_FULLWIDTH_DIGITS = {0xFF10 + i: str(i) for i in range(10)}


def clean_name(raw) -> str:
    """姓名清洗（第23轮）：剥序号前缀、去不可见字符与全角空格。

    老师名单常见脏数据：「1.张三」「2、李四」「（3）王五」序号混进姓名；
    复制粘贴带零宽字符/BOM；全角空格把「张　三」拆成两列。
    外文名中间的普通空格保留（John Smith 不动）。
    """
    # 第68轮快速路径：绝大多数姓名本来就干净（读档/导入时每人都要过一遍），
    # 无空格/不可见/序号前缀迹象时直接返回，跳过 3 次正则替换
    if isinstance(raw, str) and raw and raw == raw.strip() \
            and " " not in raw and "\u3000" not in raw \
            and raw[0] not in "•·-—0123456789（([【" \
            and raw[-1] not in " 。，,;；" \
            and not raw.lower().startswith("no") \
            and all(ord(c) >= 32 and ord(c) not in _INVISIBLE for c in raw):
        return raw
    name = str(raw or "").translate(_INVISIBLE)
    name = "".join(c for c in name if ord(c) >= 32 or c == " ")
    name = name.replace("\u3000", "").strip()
    name = _NAME_BULLET_RE.sub("", name)
    name = _NAME_PREFIX_RE.sub("", name)
    name = name.strip(" 。，,;；")
    if " " in name and all("\u4e00" <= c <= "\u9fff" for c in name.replace(" ", "")):
        name = name.replace(" ", "")
    return _WHITESPACE_RE.sub(" ", name).strip()


def normalize_student_id(raw, width: int = 2) -> str:
    """学号规范化（第24轮）：Excel 把学号变浮点「1.0」、全角数字「０１」、
    带空格「 1 」都统一成补零字符串「01」；长学号（20260101）原样保留不截断；
    非纯数字学号（A01）只去空格/不可见字符。空返回空串。"""
    sid = str(raw or "").translate(_INVISIBLE).strip().replace("\u3000", "").replace(" ", "")
    sid = sid.translate(_FULLWIDTH_DIGITS)  # 全角数字→半角
    m = _FLOAT_ID_RE.fullmatch(sid)
    if m:
        sid = m.group(1)
    if sid.isdigit():
        sid = sid.lstrip("0") or "0"
        sid = sid.zfill(max(1, int(width)))
    return sid


@dataclass
class Student:
    student_id: str
    name: str
    group: str = ""
    is_leader: bool = False
    status: str = STATUS_PENDING

    def __post_init__(self) -> None:
        self.student_id = str(self.student_id).translate(_INVISIBLE).strip()
        self.name = clean_name(self.name)
        self.group = str(self.group or "").strip()
        self.is_leader = bool(self.is_leader)
        self.status = normalize_status(self.status) or STATUS_PENDING

    def cycle_status(self) -> str:
        self.status = _CYCLE[self.status]
        return self.status

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Student":
        return cls(
            student_id=d.get("student_id", ""),
            name=d.get("name", ""),
            group=d.get("group", ""),
            is_leader=d.get("is_leader", False),
            status=d.get("status", STATUS_PENDING),
        )


def _parse_session_date(raw) -> str:
    """场次日期解析（200K第4轮）：ISO、带时间的 ISO、2026/12/31、2026.12.31
    都取日期部分；此前带 T 的日期被整段丢弃改回今天，历史对不上。"""
    text = str(raw or "").strip().replace("/", "-").replace(".", "-")
    return date.fromisoformat(text[:10]).isoformat()


@dataclass
class Session:
    subject: str = "数学"
    homework: str = "今日作业"
    date: str = field(default_factory=lambda: date.today().isoformat())

    def __post_init__(self) -> None:
        # 第35轮：类型/空值/坏日期在构造时就修正，下游 .strip() 不再有崩的风险
        self.subject = str(self.subject).strip()[:30] if self.subject is not None else ""
        self.subject = self.subject or "数学"
        self.homework = str(self.homework).strip()[:60] if self.homework is not None else ""
        self.homework = self.homework or "今日作业"
        try:
            self.date = _parse_session_date(self.date)
        except (TypeError, ValueError):
            self.date = date.today().isoformat()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Session":
        d = d or {}
        return cls(subject=d.get("subject", "数学"), homework=d.get("homework", "今日作业"),
                   date=d.get("date") or date.today().isoformat())


@dataclass
class Settings:
    flash_enabled: bool = True
    flash_hz: float = FLASH_HZ_DEFAULT
    tts_text: str = DEFAULT_TTS_TEXT
    tts_rate: int = 0          # -50..+50（百分比，edge-tts 风格）
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    last_export_dir: str = ""
    window_geometry: str = ""  # 第73轮：上次窗口尺寸/位置
    theme: str = "normal"  # 第74轮：normal/high_contrast

    def __post_init__(self) -> None:
        # 第35轮：所有设置值统一夹取/校验，存档被手改坏也不带病运行
        self.flash_enabled = _parse_bool(self.flash_enabled, default=True)
        self.flash_hz = clamp_flash_hz(self.flash_hz)
        self.tts_rate = clamp_tts_rate(self.tts_rate)
        text = self.tts_text.strip() if isinstance(self.tts_text, str) else ""
        self.tts_text = text[:200] if text else DEFAULT_TTS_TEXT
        import re
        voice = self.tts_voice.strip() if isinstance(self.tts_voice, str) else ""
        self.tts_voice = voice if re.fullmatch(
            r"[A-Za-z]{2,3}-[A-Za-z]{2,4}-[A-Za-z]+Neural", voice) else "zh-CN-XiaoxiaoNeural"
        self.last_export_dir = self.last_export_dir if isinstance(
            self.last_export_dir, str) else ""
        self.window_geometry = normalize_window_geometry(self.window_geometry)
        self.theme = normalize_theme(self.theme)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        d = d or {}
        return cls(
            flash_enabled=d.get("flash_enabled", True),
            flash_hz=d.get("flash_hz", FLASH_HZ_DEFAULT),
            tts_text=d.get("tts_text", DEFAULT_TTS_TEXT),
            tts_rate=d.get("tts_rate", 0),
            tts_voice=d.get("tts_voice", "zh-CN-XiaoxiaoNeural"),
            last_export_dir=d.get("last_export_dir", ""),
            window_geometry=d.get("window_geometry", ""),
            theme=d.get("theme", "normal"),
        )


# ---------------------------------------------------------------- 示例名单
_SAMPLE_NAMES = [
    "王小明", "李小红", "张伟", "刘洋", "陈静", "杨帆", "黄磊", "周婷", "吴昊", "徐雪",
    "孙鹏", "胡蝶", "朱军", "高翔", "林娜", "何勇", "郭敏", "罗强", "梁爽", "宋杰",
    "郑爽", "谢天", "韩梅", "唐磊", "冯雪", "于洋", "董洁", "萧然", "程晨", "曹阳",
    "袁泉", "邓超", "许晴", "傅雷", "沈括", "曾毅", "彭飞", "吕布", "苏轼", "卢俊",
    "蒋欣", "蔡伦", "贾宝", "丁香", "魏征", "薛仁", "叶问", "阎罗", "余华", "潘安",
]


def sample_students() -> list[Student]:
    """约 50 人示例名单：8 组，每组第一人是组长。"""
    students = []
    for i, name in enumerate(_SAMPLE_NAMES, start=1):
        group_no = (i - 1) // 7 + 1  # 每组约 7 人，共 8 组
        students.append(Student(
            student_id=f"{i:02d}", name=name, group=f"第{group_no}组",
            is_leader=((i - 1) % 7 == 0),
        ))
    return students


# ---------------------------------------------------------------- 统计（纯函数）
def completion_rate(done: int, due: int) -> float:
    """完成率单源（第85轮）：此前 compute_stats/dashboard_stats/按组/周报
    四处各写一遍 (done/due if due>0 else 1.0)，口径改一处漏三处。
    due=0（空名单/全员免交）按 1.0，极端状态另由 stats_state 区分。"""
    return (done / due) if due > 0 else 1.0


def compute_stats(students: Iterable[Student]) -> dict:
    students = list(students)
    total = len(students)
    submitted = sum(1 for s in students if s.status == STATUS_SUBMITTED)
    late = sum(1 for s in students if s.status == STATUS_LATE)
    excused = sum(1 for s in students if s.status == STATUS_EXCUSED)
    pending = total - submitted - late - excused
    due = total - excused
    rate = completion_rate(submitted + late, due)
    return {
        "total": total, "submitted": submitted, "late": late, "pending": pending,
        "excused": excused, "due": due, "rate": rate,
        "rate_percent": round(rate * 100, 1),
    }


def stats_state(students: Iterable[Student]) -> dict:
    """极端统计状态判定（第30轮）：空名单/全员请假不能误报「全部交齐」。

    code: empty 空名单 / all_excused 全员请假免交 / all_done 真交齐 / in_progress 收取中。
    """
    students = list(students)
    st = compute_stats(students)
    if st["total"] == 0:
        code, label = "empty", "名单为空，请先导入名单"
    elif st["due"] == 0:
        code, label = "all_excused", "全员请假/免交，无需收作业"
    elif st["pending"] == 0:
        code, label = "all_done", "全部交齐 🎉"
    else:
        code, label = "in_progress", f"还有 {st['pending']} 人未交"
    return {"code": code, "label": label, **st}


def pending_students(students: Iterable[Student]) -> list[Student]:
    return [s for s in students if s.status == STATUS_PENDING]


def pending_by_group(students: Iterable[Student]) -> dict[str, int]:
    result: dict[str, int] = {}
    for s in students:
        g = s.group or "未分组"
        result.setdefault(g, 0)
        if s.status == STATUS_PENDING:
            result[g] += 1
    return result


SORT_MODES = ("id", "group", "status", "name")
SORT_LABELS = {"id": "学号", "group": "组别", "status": "状态(未交优先)", "name": "姓名"}
_STATUS_SORT_ORDER = {STATUS_PENDING: 0, STATUS_SUBMITTED: 1, STATUS_LATE: 2, STATUS_EXCUSED: 3}


@functools.lru_cache(maxsize=4096)
def _natural_key(text: str) -> tuple:
    """自然序键：'2' < '10'、'第2组' < '第10组'。

    第68轮：预编译 split + lru_cache——组别/学号集合小且反复排序，
    此前 500 人按组排序每人算两次键、每次现场编译正则。"""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p)
                 for p in _NATURAL_SPLIT_RE.split(str(text)) if p != "")


def sort_students(students: Iterable[Student], mode: str = "id") -> list[Student]:
    """名单排序（第3轮），返回新列表不改原顺序。未知 mode 按学号。"""
    items = list(students)
    if mode == "group":
        key = lambda s: (_natural_key(s.group or UNGROUPED), _natural_key(s.student_id))
    elif mode == "status":
        key = lambda s: (_STATUS_SORT_ORDER.get(s.status, 9), _natural_key(s.student_id))
    elif mode == "name":
        key = lambda s: (s.name, _natural_key(s.student_id))
    else:
        key = lambda s: _natural_key(s.student_id)
    return sorted(items, key=key)


_SEARCH_STATUS_WORDS = {"未交": STATUS_PENDING, "没交": STATUS_PENDING,
                        "未交作业": STATUS_PENDING,
                        "已交": STATUS_SUBMITTED, "交了": STATUS_SUBMITTED,
                        "交齐": STATUS_SUBMITTED,
                        "迟交": STATUS_LATE, "晚交": STATUS_LATE,
                        "请假": STATUS_EXCUSED, "免交": STATUS_EXCUSED,
                        "假": STATUS_EXCUSED}
_CN_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_GROUP_SHORTHAND_RE = re.compile(r"^(?:第)?(\d+|[一二两三四五六七八九十])组$")


def _matches_token(s: Student, token: str) -> bool:
    """单搜索词匹配（200K第1轮增强）：状态口语别名（没交/交了/晚交）、
    组别简写（3组/三组/第3组等价）、否定（!未交 / -组长 / 非组长）、
    或（未交|迟交 任一满足）。普通词仍为姓名/学号/组别子串。"""
    token = (token or "").strip()
    if not token:
        return True
    if "|" in token:  # 或：任一分支满足
        return any(_matches_token(s, part) for part in token.split("|") if part)
    if token[0] in "!-－" or token.startswith("非"):
        inner = token[1:] if token[0] in "!-－" else token[2:] if token.startswith("非是") else token[1:]
        return not _matches_token(s, inner) if inner else True
    if token in _SEARCH_STATUS_WORDS:
        return s.status == _SEARCH_STATUS_WORDS[token]
    if token in ("组长", "小组长"):
        return s.is_leader
    m = _GROUP_SHORTHAND_RE.match(token)
    if m:
        num = m.group(1)
        n = int(num) if num.isdigit() else _CN_DIGITS.get(num, -1)
        gm = _GROUP_SHORTHAND_RE.match((s.group or "").strip())
        if gm:
            gnum = gm.group(1)
            gn = int(gnum) if gnum.isdigit() else _CN_DIGITS.get(gnum, -2)
            return gn == n
        return token in (s.group or "")
    return token in s.name or token in s.student_id or token in s.group


def filter_students(students: Iterable[Student], keyword: str = "",
                    only_pending: bool = False) -> list[Student]:
    """搜索过滤（第4轮升级）：多关键词空格分隔、全部满足才显示（AND）。

    每词可为姓名/学号/组别子串，或状态词（未交/没交/已交/交了/迟交/请假），
    或「组长」，或组别简写「3组/三组」；词首 !/- /非 表示否定，| 表示或。
    例：「未交 3组」「!已交」「未交|迟交」「03 没交」。
    """
    tokens = (keyword or "").replace("　", " ").split()
    out = []
    for s in students:
        if only_pending and s.status != STATUS_PENDING:
            continue
        if tokens and not all(_matches_token(s, t) for t in tokens):
            continue
        out.append(s)
    return out


def roster_row_key(s: Student) -> tuple:
    """名单一行渲染键（第65轮）：这些字段任一变化才需要重绘该行按钮。"""
    return (s.student_id, s.name, s.group, bool(s.is_leader), s.status)


def roster_view_plan(old_rows: list, students: Iterable[Student]) -> dict:
    """名单增量渲染计划（第65轮）纯逻辑：对比上次渲染的行键与本次可见名单。

    此前每次点名/搜索按键都销毁+重建全部按钮（500 人=1000 个控件，
    教室旧电脑明显卡）。现在：可见集合与顺序不变时只 update 变化行
    （点名通常只变 1 行）；集合/顺序变了才 rebuild 全量。
    old_rows 为上次 roster_row_key 列表（按渲染顺序）。"""
    new_rows = [roster_row_key(s) for s in students]
    old_by_id = {row[0]: row for row in old_rows}
    new_ids = [row[0] for row in new_rows]
    old_ids = [row[0] for row in old_rows]
    new_id_set = set(new_ids)
    update = [row[0] for row in new_rows
              if row[0] in old_by_id and old_by_id[row[0]] != row]
    create = [sid for sid in new_ids if sid not in old_by_id]
    remove = [sid for sid in old_ids if sid not in new_id_set]
    return {"rebuild": old_ids != new_ids, "update": update,
            "create": create, "remove": remove, "rows": new_rows}


class StatusHistory:
    """状态撤销栈（第1轮）：改状态前 push 快照，误触后 undo 恢复。

    只存 (学号→状态) 快照，不存名单本身；名单增删后 undo 时
    不存在的学号自动忽略，不会把已删学生变回来。相同快照不重复入栈。
    """

    def __init__(self, limit: int = 50) -> None:
        self.limit = max(1, int(limit))
        self._stack: list[dict[str, str]] = []
        self._redo_stack: list[dict[str, str]] = []  # 第10轮：重做栈

    @staticmethod
    def _snapshot(students: Iterable[Student]) -> dict[str, str]:
        return {s.student_id: s.status for s in students}

    def push(self, students: Iterable[Student]) -> bool:
        snap = self._snapshot(students)
        if self._stack and self._stack[-1] == snap:
            return False
        self._stack.append(snap)
        del self._stack[:-self.limit]
        self._redo_stack.clear()  # 新操作后旧重做失效
        return True

    @property
    def can_undo(self) -> bool:
        return bool(self._stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def __len__(self) -> int:
        return len(self._stack)

    @staticmethod
    def _apply(snap: dict[str, str], students: Iterable[Student]) -> bool:
        changed = False
        for s in students:
            prev = snap.get(s.student_id)
            if prev in STATUSES and prev != s.status:
                s.status = prev
                changed = True
        return changed

    def undo(self, students: Iterable[Student]) -> bool:
        """恢复最近一次快照。栈空返回 False；返回是否真的改了状态。"""
        students = list(students)
        if not self._stack:
            return False
        self._redo_stack.append(self._snapshot(students))
        return self._apply(self._stack.pop(), students)

    def redo(self, students: Iterable[Student]) -> bool:
        """重做刚撤销的操作（第10轮）。无可重做返回 False。"""
        students = list(students)
        if not self._redo_stack:
            return False
        self._stack.append(self._snapshot(students))
        del self._stack[:-self.limit]
        return self._apply(self._redo_stack.pop(), students)

    def clear(self) -> None:
        self._stack.clear()
        self._redo_stack.clear()

    @property
    def can_undo(self) -> bool:  # 第76轮：按钮可用状态
        return bool(self._stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)


# 快捷键单源表（第80轮）：映射逻辑、帮助窗口、README 都以此为准，
# 改快捷键只改这里，帮助文案自动生成不会与实际行为漂移。
SHORTCUTS = [
    {"keys": "F7", "keysym": "F7", "ctrl": False, "shift": False,
     "action": "start", "description": "一键开始收作业（警示+播报）"},
    {"keys": "F5", "keysym": "F5", "ctrl": False, "shift": False,
     "action": "alert", "description": "全屏红光警示"},
    {"keys": "F6", "keysym": "F6", "ctrl": False, "shift": False,
     "action": "speak", "description": "语音播报催交"},
    {"keys": "Esc", "keysym": "Escape", "ctrl": False, "shift": False,
     "action": "close_alert", "description": "退出警示屏"},
    {"keys": "F1", "keysym": "F1", "ctrl": False, "shift": False,
     "action": "help", "description": "打开帮助/快捷键一览"},
    {"keys": "Ctrl+E", "keysym": "e", "ctrl": True, "shift": False,
     "action": "export", "description": "导出 CSV 记录"},
    {"keys": "Ctrl+Z", "keysym": "z", "ctrl": True, "shift": False,
     "action": "undo", "description": "撤销上一步状态修改"},
    {"keys": "Ctrl+Y", "keysym": "y", "ctrl": True, "shift": False,
     "action": "redo", "description": "重做"},
    {"keys": "Ctrl+Shift+Z", "keysym": "z", "ctrl": True, "shift": True,
     "action": "redo", "description": "重做（同 Ctrl+Y）"},
    {"keys": "Ctrl+Shift+C", "keysym": "c", "ctrl": True, "shift": True,
     "action": "copy_pending", "description": "复制未交名单"},
]


def shortcut_action(keysym: str, ctrl: bool = False, shift: bool = False) -> Optional[str]:
    """快捷键映射纯逻辑（第10轮，第80轮改查单源表 SHORTCUTS）。
    无匹配返回 None（不拦截正常输入，如普通 Ctrl+C 复制）。"""
    key = (keysym or "").strip()
    if ctrl:
        key = key.lower()
    for entry in SHORTCUTS:
        if entry["keysym"] == key and entry["ctrl"] == bool(ctrl) \
                and entry["shift"] == bool(shift):
            return entry["action"]
    return None


def help_text() -> str:
    """帮助文案（第80轮）：快捷键段由 SHORTCUTS 自动生成，与实际映射同源。"""
    lines = ["科代表收作业助手 — 使用帮助", "",
             "点姓名循环切换状态：未交（红）→ 已交（绿）→ 迟交（橙）→ 请假/免交（灰）。",
             "搜索可组合：如「未交 第1组」「组长」。", "",
             "快捷键："]
    width = max(len(e["keys"]) for e in SHORTCUTS)
    for entry in SHORTCUTS:
        lines.append(f"  {entry['keys']:<{width}}  {entry['description']}")
    lines += ["",
              "光敏安全：警示闪烁上限 2Hz，班里有光敏同学请在「设置」关闪烁改静态红。",
              "数据只存本机 data.json；新建场次会把本场存入历史。",
              "界面主题/窗口位置会自动记住；投影泛白可在设置切换高对比主题。"]
    return "\n".join(lines)


def set_all_status(students: Iterable[Student], status: str) -> int:
    # 200K第6轮：中文状态「已交/√」与存档/历史口径统一，此前此处抛错
    raw_status, status = status, normalize_status(status)
    if status is None:
        raise ValueError(f"未知状态: {raw_status}")
    n = 0
    for s in students:
        s.status = status
        n += 1
    return n


UNGROUPED = "未分组"


def list_groups(students: Iterable[Student]) -> list[str]:
    """按名单出现顺序列出组别（空组别归为「未分组」），供整组操作下拉选择。"""
    groups: list[str] = []
    seen: set[str] = set()  # 第68轮：集合判重 O(n)，此前 list 线性查找 O(n×组数)
    for s in students:
        g = s.group or UNGROUPED
        if g not in seen:
            seen.add(g)
            groups.append(g)
    return groups


def set_group_status(students: Iterable[Student], group: str, status: str) -> int:
    """整组标记（第2轮）：组长整组上交时一键标已交/取消。

    请假/免交与迟交者不被整组操作覆盖（已判定状态不被整组抹掉）；返回实际改变人数。
    """
    raw_status, status = status, normalize_status(status)
    if status is None:
        raise ValueError(f"未知状态: {raw_status}")
    changed = 0
    for s in students:
        if (s.group or UNGROUPED) != group:
            continue
        if s.status in (STATUS_EXCUSED, STATUS_LATE) and status != s.status:
            continue
        if s.status != status:
            s.status = status
            changed += 1
    return changed


def add_student(students: list[Student], name: str, student_id: str = "",
                group: str = "", is_leader: bool = False) -> Student:
    name = clean_name(name)
    if not name:
        raise ValueError("姓名不能为空")
    student_id = normalize_student_id(student_id)
    if student_id and any(s.student_id == student_id for s in students):
        raise ValueError(f"学号 {student_id} 已存在，不能重复添加")
    if not student_id:
        used = {s.student_id for s in students}
        n = len(students) + 1
        while f"{n:02d}" in used:
            n += 1
        student_id = f"{n:02d}"
    student = Student(student_id=student_id, name=name, group=normalize_group(group),
                      is_leader=is_leader)
    students.append(student)
    return student


def remove_student(students: list[Student], student_id: str) -> bool:
    for i, s in enumerate(students):
        if s.student_id == student_id:
            del students[i]
            return True
    return False


def new_session_message(students: Iterable[Student], session: Session) -> str:
    """新建场次确认文案（第5轮防误触）：说清将清空多少已交记录、可撤销。"""
    st = compute_stats(students)
    head = (f"当前场次：{session.date} {session.subject}《{session.homework}》\n"
            f"已交 {st['submitted']} 人、迟交 {st['late']} 人、未交 {st['pending']} 人、请假/免交 {st['excused']} 人。\n")
    if st["submitted"] == 0 and st["late"] == 0 and st["excused"] == 0:
        return head + "目前还没有勾选记录，新建场次只会更新日期，名单保留。继续？"
    return (head + "新建场次将把所有人重置为未交（名单保留）。\n"
            "误操作后可用 Ctrl+Z 撤销恢复。确定继续？")


def reset_for_new_session(students: Iterable[Student]) -> int:
    """新场次重置：全员回未交（含请假者，新场次重新判定）。返回改变人数。"""
    changed = 0
    for s in students:
        if s.status != STATUS_PENDING:
            s.status = STATUS_PENDING
            changed += 1
    return changed


# ---------------------------------------------------------------- 名单导入
_HEADER_ALIASES = {
    "学号": "student_id", "编号": "student_id", "序号": "student_id", "座号": "student_id",
    "学籍号": "student_id", "student_id": "student_id", "id": "student_id", "no": "student_id",
    "姓名": "name", "名字": "name", "学生姓名": "name", "name": "name",
    "组别": "group", "分组": "group", "小组": "group", "所在组": "group", "所在小组": "group",
    "组号": "group", "group": "group",
    "组长": "is_leader", "是否组长": "is_leader", "职务": "is_leader", "角色": "is_leader",
    "身份": "is_leader", "is_leader": "is_leader", "leader": "is_leader",
}
_TRUE_WORDS = {"1", "true", "yes", "y", "是", "组长", "副组长", "★", "☆", "*", "√", "✓", "对"}
_LEADER_WORDS = _TRUE_WORDS | {"组员", "成员", "否", "0", "false", "no", "n", ""}


def normalize_group(raw) -> str:
    """组别规范化（第26轮）：「1」「1组」「第1」统一成「第1组」，与整组操作/统计对齐；
    自定义组名（红队、A组）原样保留。"""
    import re
    group = str(raw or "").translate(_INVISIBLE).strip().replace("\u3000", "")
    group = group.translate({0xFF10 + i: str(i) for i in range(10)})
    m = re.fullmatch(r"(?:第)?(\d+)(?:组)?", group)
    if m:
        return f"第{int(m.group(1))}组"
    # 200K第2轮：中文数字组别「第三组/三组/第十二组」统一成阿拉伯数字，
    # 否则与整组操作/按组统计对不齐（老师手写名单常见）
    m = re.fullmatch(r"(?:第)?([一二三四五六七八九十]{1,3})组", group)
    if m:
        n = _cn_number(m.group(1))
        if n:
            return f"第{n}组"
    return group


_CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_number(text: str) -> int:
    """中文数字→整数（200K第2轮）：支持 一~九十九，解析不了返回 0。"""
    if not text:
        return 0
    if "十" not in text:
        return _CN_DIGITS.get(text, 0)
    tens, _, ones = text.partition("十")
    t = _CN_DIGITS.get(tens, 1) if tens else 1
    o = _CN_DIGITS.get(ones, 0) if ones else 0
    if (tens and tens not in _CN_DIGITS) or (ones and ones not in _CN_DIGITS):
        return 0
    return t * 10 + o


def _infer_row(row: list[str]) -> Optional[tuple[str, str, str, str]]:
    """无表头列序识别（第26轮）：按单元格长相分类，而非写死 学号,姓名,组别。

    能认：姓名,组别,组长 / 姓名,组长 / 姓名,学号 / 学号,姓名,组别,职务 等。
    分类不明确（两个都像姓名）返回 None，调用方退回旧的默认列序。
    """
    import re
    cells = [c.strip() for c in row]
    sid = name = group = leader_raw = ""
    rest = []
    for cell in cells:
        if not cell:
            continue
        if re.fullmatch(r"\d{1,3}\s*[.、)）]|\([0-9]{1,3}\)|（\d{1,3}）|[①-⑳]", cell):
            continue  # 200K第2轮：序号列「1.」「2、」「④」不是学号，跳过
        if cell.lower() in _LEADER_WORDS and cell and (cell in ("组长", "副组长", "组员", "成员", "★", "☆", "√", "✓")
                                                      or leader_raw == "" and len(cells) >= 3
                                                      and cell.lower() in ("是", "否")):
            leader_raw = cell
        elif re.fullmatch(r"第\d+组|\d+组|第[一二三四五六七八九十]{1,3}组|[一二三四五六七八九十]{1,3}组", cell):
            group = cell
        elif re.fullmatch(r"1\d{10}", cell):
            continue  # 200K第2轮：11位手机号列不是学号，忽略（家长电话常见于名单表）
        elif re.fullmatch(r"\d+(\.0+)?", cell.translate({0xFF10 + i: str(i) for i in range(10)})):
            if not sid:
                sid = cell
            elif not group:
                group = cell  # 第二个纯数字多半是组号
            else:
                rest.append(cell)
        else:
            rest.append(cell)
    if len(rest) != 1:
        return None
    name = rest[0]
    return sid, name, group, leader_raw


_DELIMITERS = (",", "，", "\t", ";", "；", "|", "｜")


def detect_delimiter(lines: list[str]) -> Optional[str]:
    """分隔符自动识别（第22轮）：按「多少行含此分隔符、每行列数是否一致」打分。

    Excel 粘贴是制表符、欧洲版 csv 是分号、中文输入法常打出全角逗号，
    混排时选覆盖行数最多的那个；都不像分隔符时返回 None（按空格切）。
    """
    best, best_score = None, (0, 0)
    sample = [ln for ln in lines if ln.strip()][:50]
    for sep in _DELIMITERS:
        counts = [ln.count(sep) for ln in sample]
        hit_lines = sum(1 for c in counts if c > 0)
        if not hit_lines:
            continue
        # 覆盖行数优先，其次总出现次数；单行名单也认（hit_lines=1）
        score = (hit_lines, sum(counts))
        if score > best_score:
            best, best_score = sep, score
    return best


def _split_line(line: str) -> list[str]:
    sep = detect_delimiter([line])
    if sep:
        return [p.strip() for p in line.split(sep)]
    return line.split()


MAX_ROSTER = 500        # 单班名单上限（第29轮）：超此数多半导错成全年级名单
ROSTER_WARN_SIZE = 120  # 超过此人数提醒核对是否导错文件
MAX_WARNINGS = 50       # 解析提示上限，防坏文件刷出几千条提示卡界面


def _next_free_id(used: set[str]) -> str:
    n = 1
    while f"{n:02d}" in used:
        n += 1
    return f"{n:02d}"


def _roster_rows(lines: list[str]) -> list[list[str]]:
    """名单文本行→单元格行（第87轮从 parse_roster_text 拆出）：
    先识别分隔符（逗号/全角逗号/制表符/分号/竖线）再用 csv 解析
    （处理引号内含分隔符）；无分隔符时按空格切分多列。"""
    delimiter = detect_delimiter(lines)
    if delimiter:
        reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
        return [[c.strip() for c in row] for row in reader
                if any(c.strip() for c in row)]
    return [ln.split() for ln in lines]


def _roster_row_fields(row: list[str],
                       col_map: Optional[dict[str, int]]) -> tuple[str, str, str, str]:
    """一行单元格→(学号,姓名,组别,组长原始值)（第87轮拆出）。
    有表头按列映射；无表头按列数与长相推断（两列默认 学号,姓名，
    第二列含「组」且首列非数字则 姓名,组别）。"""
    if col_map:
        def get(field_name: str, default: str = "") -> str:
            i = col_map.get(field_name)
            return row[i] if i is not None and i < len(row) else default
        return get("student_id"), get("name"), get("group"), get("is_leader")
    if len(row) == 1:
        return "", row[0], "", ""
    inferred = _infer_row(row)
    if inferred is not None:
        return inferred
    if len(row) == 2:
        if "组" in row[1] and not row[0].isdigit():
            return "", row[0], row[1], ""
        return row[0], row[1], "", ""
    return row[0], row[1], row[2], (row[3] if len(row) > 3 else "")


def _cap_roster_result(students: list[Student],
                       warnings: list[str]) -> tuple[list[Student], list[str]]:
    """超大名单防护与提示封顶（第87轮拆出，规则同第29轮）：
    >500 人截断、>120 人提醒、提示超限汇总成一条。"""
    if len(students) > MAX_ROSTER:
        warnings.append(f"名单共 {len(students)} 人，超过单班上限 {MAX_ROSTER} 人，"
                        f"已只导入前 {MAX_ROSTER} 人，请核对是否导错文件")
        students = students[:MAX_ROSTER]
    elif len(students) > ROSTER_WARN_SIZE:
        warnings.append(f"名单共 {len(students)} 人，人数偏多，请核对是否导错文件（单班通常不超过 {ROSTER_WARN_SIZE} 人）")
    if len(warnings) > MAX_WARNINGS:
        omitted = len(warnings) - MAX_WARNINGS
        warnings = warnings[:MAX_WARNINGS] + [f"另有 {omitted} 条解析提示已省略"]
    return students, warnings


def parse_roster_text(text: str) -> tuple[list[Student], list[str]]:
    """解析 txt/csv 名单文本。返回 (学生列表, 提示列表)。

    支持：一行一个姓名；学号,姓名,组别[,组长]；带表头（学号/姓名/组别/组长）。
    空行跳过，重复姓名保留但给出提示，学号缺失自动编号。
    """
    warnings: list[str] = []
    students: list[Student] = []
    if text is None:
        return [], ["文件内容为空"]
    import re as _re
    text = text.translate(_INVISIBLE)
    # 全角空格在两个汉字之间是姓名内空格（去掉），其余位置当列分隔（转普通空格）
    text = _re.sub(r"(?<=[\u4e00-\u9fff])\u3000(?=[\u4e00-\u9fff])", "", text)
    text = text.replace("\u3000", " ")
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if ln]
    if not lines:
        return [], ["文件内容为空，没有可导入的名单"]

    rows = _roster_rows(lines)  # 第87轮拆出

    # 200K第2轮：首行是标题（如「一班名单」「学生名单」）且后面还有数据行时跳过，
    # 否则标题会被当成一个学生导入
    if len(rows) >= 2 and len(rows[0]) == 1 and _re.fullmatch(
            r".{0,12}(名单|花名册|学生表)", rows[0][0].strip()):
        warnings.append(f"已跳过标题行「{rows[0][0].strip()}」")
        rows = rows[1:]

    col_map: Optional[dict[str, int]] = None
    first = rows[0]
    mapped = {_HEADER_ALIASES.get(c.lower(), _HEADER_ALIASES.get(c)): i
              for i, c in enumerate(first) if _HEADER_ALIASES.get(c.lower(), _HEADER_ALIASES.get(c))}
    if "name" in mapped:
        col_map = mapped
        rows = rows[1:]
        if not rows:
            return [], ["只有表头，没有学生数据"]

    seen_names: dict[str, int] = {}
    used_ids: set[str] = set()
    for idx, row in enumerate(rows, start=1):
        sid, name, group, leader_raw = _roster_row_fields(row, col_map)
        name = clean_name(name)
        if not name:
            warnings.append(f"第 {idx} 行姓名为空，已跳过")
            continue
        if name in seen_names:
            warnings.append(f"姓名重复：{name}（已保留，请核对是否同一人）")
        seen_names[name] = seen_names.get(name, 0) + 1
        sid = normalize_student_id(sid)
        # 第25轮：学号全局唯一（撤销/点名/历史都按学号对人，重复会串人）。
        # 显式学号重复→后者自动换新号并报告；缺号自动编号避开已用号。
        if sid and sid in used_ids:
            new_sid = _next_free_id(used_ids)
            warnings.append(f"学号重复：{sid}（{name}）已自动改为 {new_sid}，请核对")
            sid = new_sid
        elif not sid:
            sid = _next_free_id(used_ids)
        used_ids.add(sid)
        students.append(Student(
            student_id=sid, name=name, group=normalize_group(group),
            is_leader=str(leader_raw).strip().lower() in _TRUE_WORDS,
        ))
    if not students and not warnings:
        warnings.append("没有解析到任何学生")
    return _cap_roster_result(students, warnings)  # 第87轮拆出


def decode_roster_bytes(raw: bytes) -> tuple[Optional[str], str]:
    """名单文件编码探测（第21轮）：返回 (文本, 编码名)，无法识别返回 (None, 原因)。

    覆盖老师电脑常见来源：Excel/记事本另存的 UTF-16（带/不带 BOM）、
    UTF-8 BOM、GBK/GB18030、UTF-32 BOM。二进制垃圾（误选 .xlsx/.exe）
    直接拒绝并说明，不把乱码当姓名导入。
    """
    if not raw:
        return "", "empty"
    bom_map = [(b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
               (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"),
               (b"\xef\xbb\xbf", "utf-8-sig")]
    for bom, enc in bom_map:
        if raw.startswith(bom):
            try:
                return raw.decode(enc), enc
            except UnicodeDecodeError:
                return None, f"文件带 {enc} 标记但内容损坏，请重新另存后再导入"
    # 无 BOM 的 UTF-16：中文/ASCII 文本里每隔一字节一个 \x00，特征很明显
    if len(raw) >= 4 and b"\x00" in raw:
        even_nulls = raw[0::2].count(0) / max(1, len(raw[0::2]))
        odd_nulls = raw[1::2].count(0) / max(1, len(raw[1::2]))
        guess = None
        if odd_nulls > 0.3 and even_nulls < 0.05:
            guess = "utf-16-le"
        elif even_nulls > 0.3 and odd_nulls < 0.05:
            guess = "utf-16-be"
        if guess:
            try:
                return raw.decode(guess), guess
            except UnicodeDecodeError:
                pass
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        # 解码成功但满是控制字符 = 多半是二进制文件误选，拒绝导入
        controls = sum(1 for c in text if ord(c) < 32 and c not in "\r\n\t")
        if controls > max(4, len(text) * 0.02):
            return None, "这不像文本名单（可能是 Excel .xlsx 或其他二进制文件），请另存为 csv/txt 后再导入"
        return text, enc
    return None, "文件编码无法识别，请另存为 UTF-8 后再导入"


def read_roster_file(path: str) -> tuple[list[Student], list[str]]:
    """读 txt/csv 名单文件，编码自动探测（第21轮，见 decode_roster_bytes）。"""
    with open(path, "rb") as f:
        raw = f.read()
    text, enc_or_reason = decode_roster_bytes(raw)
    if text is None:
        return [], [enc_or_reason]
    return parse_roster_text(text)


def suggest_group_plan(students: Iterable[Student], group_size: int = 7) -> dict:
    """自动分组建议（第27轮）：名单没组别时，按每组约 group_size 人给出分组方案预览。"""
    students = list(students)
    # 200K第6轮：group_size 为 NaN/字符串/布尔时此前崩溃，回默认 7
    if isinstance(group_size, bool):
        group_size = 7
    try:
        group_size = int(group_size)
    except (TypeError, ValueError, OverflowError):
        group_size = 7
    group_size = max(2, min(20, group_size))
    ungrouped = [s for s in students if not s.group]
    import math, re
    existing = [int(m.group(1)) for g in list_groups(students)
                if (m := re.fullmatch(r"第(\d+)组", g))]
    start = max(existing, default=0) + 1
    new_groups = math.ceil(len(ungrouped) / group_size) if ungrouped else 0
    return {"ungrouped": len(ungrouped), "group_size": group_size,
            "new_groups": new_groups, "start_group": start,
            "message": (f"{len(ungrouped)} 人未分组，可按每组约 {group_size} 人"
                        f"自动分成 {new_groups} 组（第{start}组起，每组第一人任组长）。"
                        if ungrouped else "名单已有组别，无需自动分组。")}


def auto_group_students(students: list[Student], group_size: int = 7,
                        set_leaders: bool = True) -> int:
    """给未分组学生自动分组（第27轮）：已有组别的人不动，新组号接续已有最大组号，
    每组第一人设为组长（该组已有组长则不覆盖）。返回被分组人数。"""
    plan = suggest_group_plan(students, group_size)
    if not plan["ungrouped"]:
        return 0
    size, group_no, in_group, assigned = plan["group_size"], plan["start_group"], 0, 0
    for s in students:
        if s.group:
            continue
        if in_group >= size:
            group_no += 1
            in_group = 0
        s.group = f"第{group_no}组"
        if set_leaders and in_group == 0:
            s.is_leader = True
        in_group += 1
        assigned += 1
    return assigned


def import_preview(current: Iterable[Student], incoming: Iterable[Student],
                   warnings: Optional[list] = None) -> dict:
    """导入预览与冲突报告（第28轮）：替换名单前先算清将发生什么。

    冲突分两类：学号相同但姓名不同（多半名单串行/换人）、姓名相同但学号不同
    （多半学号填错或同名不同人）；另报新增/消失姓名、组别与组长数、未分组数。
    """
    current, incoming = list(current), list(incoming)
    cur_by_id = {s.student_id: s for s in current}
    cur_by_name = {s.name: s for s in current}
    id_conflicts, name_conflicts = [], []
    for s in incoming:
        old = cur_by_id.get(s.student_id)
        if old and old.name != s.name:
            id_conflicts.append(f"学号{s.student_id}：现名单「{old.name}」→新名单「{s.name}」")
        old_name = cur_by_name.get(s.name)
        if old_name and old_name.student_id != s.student_id:
            name_conflicts.append(f"「{s.name}」：现学号{old_name.student_id}→新学号{s.student_id}")
    cur_names, inc_names = {s.name for s in current}, {s.name for s in incoming}
    # 200K第6轮：新名单内部学号重复此前不报，导入后点名/去重会串人
    seen_ids, duplicate_ids = set(), []
    for s in incoming:
        if s.student_id in seen_ids and s.student_id not in duplicate_ids:
            duplicate_ids.append(s.student_id)
        seen_ids.add(s.student_id)
    return {
        "current_count": len(current), "incoming_count": len(incoming),
        "groups": list_groups(incoming),
        "leaders": sum(1 for s in incoming if s.is_leader),
        "ungrouped": sum(1 for s in incoming if not s.group),
        "id_conflicts": id_conflicts, "name_conflicts": name_conflicts,
        "duplicate_ids": duplicate_ids,
        "new_names": sorted(inc_names - cur_names),
        "removed_names": sorted(cur_names - inc_names),
        "warnings": list(warnings or []),
    }


def import_preview_text(current: Iterable[Student], incoming: Iterable[Student],
                        warnings: Optional[list] = None, max_items: int = 5) -> str:
    """导入确认文案（第28轮）：替换前把人数变化、冲突、增减姓名说清，防导错班名单。"""
    # 200K第6轮：max_items 脏值（None/NaN/字符串）此前崩，夹取 1..50
    if isinstance(max_items, bool):
        max_items = 5
    try:
        max_items = int(max_items)
    except (TypeError, ValueError, OverflowError):
        max_items = 5
    max_items = max(1, min(50, max_items))
    pv = import_preview(current, incoming, warnings)
    lines = [f"解析到 {pv['incoming_count']} 人（当前名单 {pv['current_count']} 人），"
             f"{len(pv['groups'])} 个组、组长 {pv['leaders']} 人"
             + (f"、未分组 {pv['ungrouped']} 人" if pv["ungrouped"] else "") + "。",
             "导入将替换当前名单（勾选状态清零）。"]
    def brief(label, items) -> None:
        if items:
            shown = "；".join(items[:max_items])
            more = f" 等共{len(items)}项" if len(items) > max_items else ""
            lines.append(f"{label}：{shown}{more}")
    brief("⚠ 新名单学号重复", pv.get("duplicate_ids", []))
    brief("⚠ 学号冲突", pv["id_conflicts"])
    brief("⚠ 姓名学号不一致", pv["name_conflicts"])
    brief("新增姓名", pv["new_names"])
    brief("将消失姓名", pv["removed_names"])
    brief("解析提示", pv["warnings"])
    lines.append("确定导入？")
    return "\n".join(lines)


# ---------------------------------------------------------------- 导出
EXPORT_HEADERS = ["日期", "科目", "作业", "学号", "姓名", "组别", "状态"]


def export_rows(students: Iterable[Student], session: Session,
                only_pending: bool = False) -> list[list[str]]:
    rows = []
    for s in students:
        if only_pending and s.status != STATUS_PENDING:
            continue
        rows.append([session.date, session.subject, session.homework,
                     s.student_id, s.name, s.group, STATUS_LABELS[s.status]])
    return rows


# 200K第3轮：Excel/WPS 与 XML 不接受的控制字符（保留 \t\n\r）+ 孤立代理项。
# 历史记录/手改存档可带入这类字符，此前 xlsx 直接抛 IllegalCharacterError、
# CSV 写盘 UnicodeEncodeError，整份导出失败。
_ILLEGAL_CELL_RE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
# 公式触发符前可被表格软件忽略的前导字符（空格/制表/垂直制表/换页/BOM/
# 零宽/不换行空格/全角空格），此前 \x0b=cmd、\ufeff=cmd 可绕过防护
_FORMULA_LEAD = " \t\r\n\x0b\x0c\ufeff\u200b\u200c\u200d\u00a0\u3000"


def spreadsheet_safe_cell(value) -> str:
    """公式注入防护（第52轮）：单元格以 = + - @ | % 开头（可带前导空格/制表符）时，
    Excel/WPS 会当公式执行（姓名、作业名都可能被填成这样）。按 OWASP 建议前置
    单引号强制按文本显示；普通文本与负数样式的学号等一律同样处理，宁可多一个引号。
    200K第3轮：先剥非法控制字符/孤立代理项（防 xlsx/CSV 整份导出崩溃），
    前导忽略字符集扩到垂直制表/BOM/零宽/不换行空格，堵绕过。"""
    text = "" if value is None else str(value)
    if _ILLEGAL_CELL_RE.search(text):
        text = _ILLEGAL_CELL_RE.sub("", text)
    # 第70轮快速路径：绝大多数单元格首字正常，免 lstrip 全串扫描
    if not text or text[0] not in _FORMULA_LEAD + "=+-@|%":
        return text
    stripped = text.lstrip(_FORMULA_LEAD)
    if stripped[:1] in ("=", "+", "-", "@", "|", "%"):
        return "'" + text
    return text


def sanitize_sheet_title(value, fallback: str = "收作业记录") -> str:
    """xlsx 工作表名清洗（200K第3轮）：Excel 禁止 \\ / ? * [ ] : 且不许以
    单引号开头/结尾、长度 ≤31。此前组名「[红队]」按组导出 xlsx 直接
    ValueError 崩溃（文件名清洗不处理方括号）。非法字符换成空格并合并。"""
    text = _ILLEGAL_CELL_RE.sub("", str(value or ""))
    text = re.sub(r"[\\/?*\[\]:]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" '")
    text = text[:31].rstrip(" '")
    return text or fallback


def rows_to_csv_text(rows: list[list[str]], headers: Optional[list] = None) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([spreadsheet_safe_cell(h) for h in (headers or EXPORT_HEADERS)])
    # 第70轮：生成器流式写出，不再先建一份 10k 行的中间 list-of-lists
    writer.writerows([spreadsheet_safe_cell(c) for c in row] for row in rows)
    return buf.getvalue()


def write_csv(path: str, students: Iterable[Student], session: Session,
              only_pending: bool = False) -> int:
    """写 CSV（UTF-8 BOM，Excel 打开中文不乱码）。返回数据行数。"""
    rows = export_rows(students, session, only_pending=only_pending)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(rows_to_csv_text(rows))
    return len(rows)


@functools.lru_cache(maxsize=8192)
def _display_width(text: str) -> int:
    """显示宽度（汉字记2）。第70轮缓存：历史导出 10k 行里日期/科目/组别/
    状态/姓名大量重复，缓存命中后列宽计算从逐字扫描变查表。"""
    return sum(2 if ord(c) > 127 else 1 for c in text)


def xlsx_column_widths(headers: list, rows: list) -> list:
    """xlsx 列宽计算（第53轮，纯逻辑）：按内容显示宽度（汉字记2）估算，
    夹取 10–36，避免作业名长列被截断、学号列过宽。"""
    # 第70轮：单遍扫行（此前每列扫一遍全部行，10k行7列=7万次单元格宽度计算）；
    # 某列已达上限 34（+2=36 封顶）后跳过该列后续计算，结果与旧版逐列等价
    longest = [_display_width(str(h)) for h in headers]
    capped = [w >= 34 for w in longest]
    for row in rows:
        if all(capped):
            break
        for i, cell in enumerate(row):
            if i >= len(longest) or capped[i]:
                continue
            w = _display_width(str(cell))
            if w > longest[i]:
                longest[i] = w
                capped[i] = w >= 34
    return [max(10, min(36, w + 2)) for w in longest]


_STATUS_FILLS = {STATUS_LABELS[STATUS_PENDING]: "FFC7CE",
                 STATUS_LABELS[STATUS_LATE]: "FFEB9C",
                 STATUS_LABELS[STATUS_EXCUSED]: "D9D9D9"}


def write_rows_xlsx(path: str, headers: list, rows: list,
                    sheet_title: str = "收作业记录", status_column: int = -1) -> int:
    """通用 xlsx 写出（第53轮样式增强）：表头深底白字加粗、冻结表头、自动筛选、
    按内容列宽、打印标题行+横向适宽、状态行配色（未交红/迟交黄/请假灰）。
    openpyxl 不可用时抛 ImportError，由调用方提示回退 CSV。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = sanitize_sheet_title(sheet_title)  # 200K第3轮：方括号组名不再崩
    ws.sheet_properties.tabColor = "0A7D2C"
    # 200K第3轮：xlsx 单格上限 32767 字符，超长截断防 Excel 判文件损坏（CSV 不截）
    ws.append([spreadsheet_safe_cell(h)[:32767] for h in headers])
    header_fill = PatternFill(start_color="305496", end_color="305496", fill_type="solid")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22
    fills = {color: PatternFill(start_color=color, end_color=color, fill_type="solid")
             for color in set(_STATUS_FILLS.values())}  # 第70轮：填充对象复用，不逐行新建
    for row in rows:
        ws.append([spreadsheet_safe_cell(c)[:32767] for c in row])  # 第52轮防公式注入
        status = row[status_column] if row and -len(row) <= status_column < len(row) else ""
        fill_color = _STATUS_FILLS.get(str(status))
        if fill_color:
            for cell in ws[ws.max_row]:
                cell.fill = fills[fill_color]
    ws.freeze_panes = "A2"
    if headers:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(rows) + 1)}"
        for i, width in enumerate(xlsx_column_widths(headers, rows), start=1):
            ws.column_dimensions[get_column_letter(i)].width = width
    ws.print_title_rows = "1:1"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.save(path)
    return len(rows)


def write_xlsx(path: str, students: Iterable[Student], session: Session,
               only_pending: bool = False) -> int:
    """写 xlsx（样式见 write_rows_xlsx）。openpyxl 不可用时抛 ImportError。"""
    rows = export_rows(students, session, only_pending=only_pending)
    return write_rows_xlsx(path, EXPORT_HEADERS, rows)


def history_export_rows(history: list, only_pending: bool = False,
                        subject: Optional[str] = None) -> list:
    """历史多场次合并导出行（第54轮）：所有场次拼成一张表（同 EXPORT_HEADERS），
    按日期→科目→作业排序；旧记录没有 students 明细时用 pending_names 兜底出未交行；
    坏记录/坏学生项跳过不崩。subject 给定时只导该科。"""
    rows = []
    # 第69轮：先按科目过滤再排序（此前全历史排序后才过滤），学生明细单遍处理
    records = [r for r in (history or []) if isinstance(r, dict)
               and not (subject and r.get("subject") != subject)]
    records.sort(key=lambda r: (str(r.get("date", "")), str(r.get("subject", "")),
                                str(r.get("homework", ""))))
    for r in records:
        base = [str(r.get("date", "")), str(r.get("subject", "")), str(r.get("homework", ""))]
        students = [s for s in (r.get("students") or []) if isinstance(s, dict)]
        if students:
            for s in students:
                # 200K第5轮：手改历史的中文状态「已交/晚交」此前全导成未交
                status = normalize_status(s.get("status")) or STATUS_PENDING
                if only_pending and status != STATUS_PENDING:
                    continue
                rows.append(base + [str(s.get("student_id", "")), str(s.get("name", "")),
                                    str(s.get("group", "")), STATUS_LABELS[status]])
        else:
            names = r.get("pending_names")
            for name in names if isinstance(names, (list, tuple)) else []:
                rows.append(base + ["", str(name), "", STATUS_LABELS[STATUS_PENDING]])
    return rows


def write_history_csv(path: str, history: list, only_pending: bool = False,
                      subject: Optional[str] = None) -> int:
    """历史合并导出 CSV（UTF-8 BOM + 公式注入防护）。返回数据行数。"""
    rows = history_export_rows(history, only_pending, subject)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(rows_to_csv_text(rows))
    return len(rows)


def write_history_xlsx(path: str, history: list, only_pending: bool = False,
                       subject: Optional[str] = None) -> int:
    """历史合并导出 xlsx（样式同单场）。openpyxl 不可用抛 ImportError。"""
    rows = history_export_rows(history, only_pending, subject)
    return write_rows_xlsx(path, EXPORT_HEADERS, rows, sheet_title="历史收作业记录")


def history_export_filename(history: list, only_pending: bool = False, ext: str = "csv") -> str:
    """历史导出文件名：带场次日期范围，如 2026-12-22至2026-12-29_历史收作业记录.csv。"""
    # 200K第3轮：只认合法 ISO 日期——手改存档的「2026/12/31」「../../etc」
    # 此前原样进文件名，斜杠会变成子目录甚至路径穿越
    dates = []
    for r in history or []:
        if isinstance(r, dict) and r.get("date"):
            try:
                dates.append(date.fromisoformat(str(r["date"])).isoformat())
            except ValueError:
                continue
    dates.sort()
    span = f"{dates[0]}至{dates[-1]}_" if dates else ""
    suffix = "_历史未交名单" if only_pending else "_历史收作业记录"
    safe_ext = "".join(c for c in str(ext or "csv").lower() if c.isalnum()) or "csv"
    return f"{span}全部场次{suffix}.{safe_ext}"


def group_export_plan(students: Iterable[Student], session: Session, directory: str,
                      ext: str = "csv", only_pending: bool = False) -> list:
    """按组导出数据准备（第55轮）：每组一份计划（组别/文件名/完整路径/行/人数），
    文件名带组别且与目录现有文件重名自动编号；only_pending 时无未交的组不生成空文件。"""
    students = list(students)
    plan = []
    taken = set()
    for group in list_groups(students):
        members = [s for s in students if (s.group or UNGROUPED) == group]
        rows = export_rows(members, session, only_pending=only_pending)
        if only_pending and not rows:
            continue
        base = default_export_filename(session, only_pending, ext)
        stem, _, extension = base.rpartition(".")
        filename = f"{stem}_{sanitize_filename_part(group, 20)}.{extension}"
        path = unique_export_path(directory, filename)
        while path in taken:  # 同批计划内也不能撞名（组名清洗后相同等情况）
            path = unique_export_path(directory, os.path.basename(path).replace(
                f".{extension}", f" (2).{extension}"))
        taken.add(path)
        plan.append({"group": group, "filename": os.path.basename(path), "path": path,
                     "rows": rows, "count": len(rows),
                     "pending": sum(1 for s in members if s.status == STATUS_PENDING)})
    return plan


def write_group_exports(students: Iterable[Student], session: Session, directory: str,
                        ext: str = "csv", only_pending: bool = False) -> list:
    """按组导出落盘（第55轮）：每组一个 csv/xlsx 文件，目录不存在自动建。
    返回每组结果（含 path/count）；xlsx 缺 openpyxl 时抛 ImportError 不写半成品。"""
    os.makedirs(directory, exist_ok=True)
    plan = group_export_plan(students, session, directory, ext, only_pending)
    if ext == "xlsx":
        import openpyxl  # noqa: F401  先确认依赖可用，避免写一半才失败
    for item in plan:
        if ext == "xlsx":
            write_rows_xlsx(item["path"], EXPORT_HEADERS, item["rows"],
                            sheet_title=f"{item['group']}收作业记录")
        else:
            with open(item["path"], "w", encoding="utf-8-sig", newline="") as f:
                f.write(rows_to_csv_text(item["rows"]))
    return plan


def verify_export_rows(rows: list, students: Iterable[Student], session: Session,
                       only_pending: bool = False) -> dict:
    """导出对账（第57轮）：导出行与当前统计逐项核对——行数、各状态人数、
    学号集合、场次字段。返回 {ok, issues, expected_rows, actual_rows, status_counts}。"""
    students = list(students)
    # 200K第3轮：导出会剥非法控制字符，对账预期同口径清洗，免误报不一致
    expected = [[_ILLEGAL_CELL_RE.sub("", c) for c in row]
                for row in export_rows(students, session, only_pending=only_pending)]
    issues = []
    if len(rows) != len(expected):
        issues.append(f"行数不一致：导出{len(rows)}行，应为{len(expected)}行")
    def counts(rs) -> dict[str, int]:
        result = {}
        for r in rs:
            if len(r) >= 7:
                result[r[6]] = result.get(r[6], 0) + 1
        return result
    actual_counts, expected_counts = counts(rows), counts(expected)
    if actual_counts != expected_counts:
        issues.append(f"状态人数不一致：导出{actual_counts}，应为{expected_counts}")
    actual_ids = [r[3] for r in rows if len(r) >= 7]
    expected_ids = [r[3] for r in expected]
    if sorted(actual_ids) != sorted(expected_ids):
        missing = sorted(set(expected_ids) - set(actual_ids))
        extra = sorted(set(actual_ids) - set(expected_ids))
        if missing:
            issues.append(f"缺学号：{'、'.join(missing[:10])}")
        if extra:
            issues.append(f"多学号：{'、'.join(extra[:10])}")
        if len(actual_ids) != len(set(actual_ids)):
            issues.append("导出中有重复学号")
    for r in rows:
        if len(r) != 7:
            issues.append("存在列数不是7的行")
            break
        if list(r[:3]) != [_ILLEGAL_CELL_RE.sub("", c) for c in
                           (session.date, session.subject, session.homework)]:
            issues.append("存在场次字段（日期/科目/作业）不一致的行")
            break
    return {"ok": not issues, "issues": issues, "expected_rows": len(expected),
            "actual_rows": len(rows), "status_counts": actual_counts}


def verify_csv_export(path: str, students: Iterable[Student], session: Session,
                      only_pending: bool = False) -> dict:
    """读回刚导出的 CSV 做对账（第57轮）：查 BOM、表头、行内容与统计一致。
    公式防护的单引号前缀在比对前还原。文件读不了返回 ok=False 与原因，不抛异常。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        return {"ok": False, "issues": [f"导出文件读不回：{exc}"],
                "expected_rows": 0, "actual_rows": 0, "status_counts": {}}
    issues = []
    if not raw.startswith(b"\xef\xbb\xbf"):
        issues.append("缺少UTF-8 BOM，Excel打开可能乱码")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {"ok": False, "issues": issues + ["导出文件不是UTF-8编码"],
                "expected_rows": 0, "actual_rows": 0, "status_counts": {}}
    parsed = list(csv.reader(io.StringIO(text)))
    if not parsed or parsed[0] != EXPORT_HEADERS:
        issues.append("表头与预期不一致")
        parsed = parsed[1:] if parsed else []
    else:
        parsed = parsed[1:]
    def unsafecell(c) -> str:
        # 200K第3轮：与 spreadsheet_safe_cell 同口径，跳过前导忽略字符再判触发符
        if c.startswith("'") and c[1:].lstrip(_FORMULA_LEAD)[:1] in ("=", "+", "-", "@", "|", "%"):
            return c[1:]
        return c
    rows = [[unsafecell(c) for c in r] for r in parsed if r]
    result = verify_export_rows(rows, students, session, only_pending)
    result["issues"] = issues + result["issues"]
    result["ok"] = not result["issues"]
    return result


def resolve_export_dir(saved: str = "", home: Optional[str] = None) -> dict:
    """导出目录记忆回退（第58轮）：记住的上次目录可能被删/是U盘已拔/存的是文件路径。
    依次尝试：saved 本身（展开 ~ 与环境变量）→ saved 的父目录 → 桌面 → 主目录 → 当前目录。
    返回 {path, source, changed}，changed 表示与 saved 不同（调用方应更新记忆）。"""
    home = home or os.path.expanduser("~")
    candidates = []
    raw = str(saved or "").strip()
    if raw:
        expanded = os.path.expandvars(os.path.expanduser(raw))
        candidates.append((expanded, "saved"))
        parent = os.path.dirname(expanded.rstrip("/\\"))
        if parent and parent != expanded:
            candidates.append((parent, "saved_parent"))
    candidates.append((os.path.join(home, "Desktop"), "desktop"))
    candidates.append((home, "home"))
    for path, source in candidates:
        if path and os.path.isdir(path):
            return {"path": path, "source": source, "changed": source != "saved"}
    return {"path": os.getcwd(), "source": "cwd", "changed": True}


def open_folder_command(path: str, platform: Optional[str] = None) -> list:
    """导出后打开文件夹的命令构造（第59轮，纯逻辑可测）：
    Windows 用 explorer /select,文件路径 定位并选中文件（路径含空格/逗号也整体作一个参数）；
    给的是目录或文件已不存在时直接打开目录。macOS open -R，Linux xdg-open 目录。"""
    import sys
    platform = platform or sys.platform
    target = os.path.abspath(str(path or "."))
    is_file = os.path.isfile(target)
    # 文件→父目录；存在的目录→自身；路径已不存在→退到父目录（explorer 打开不存在路径会报错）
    folder = target if os.path.isdir(target) else os.path.dirname(target)
    if platform.startswith("win"):
        if is_file:
            return ["explorer.exe", f"/select,{target}"]
        return ["explorer.exe", folder]
    if platform == "darwin":
        return ["open", "-R", target] if is_file else ["open", folder]
    return ["xdg-open", folder]


def _record_stats(record: dict) -> dict:
    """历史记录统计：优先用存档 stats，缺失/损坏时从 students 明细重算。"""
    stats = record.get("stats")
    if isinstance(stats, dict):
        # 200K第5轮：stats 缺键/字符串/None/负数/NaN 此前让周报 KeyError 或算错，
        # 校验不过就从 students 明细重算（Student 会规范化中文状态）
        import math
        keys = ("total", "submitted", "late", "pending", "excused", "due")
        try:
            clean = {k: int(stats[k]) for k in keys}
            rate = float(stats["rate_percent"])
            if (all(not isinstance(stats[k], bool) and clean[k] >= 0 for k in keys)
                    and math.isfinite(rate) and 0 <= rate <= 100
                    and clean["submitted"] + clean["late"] + clean["pending"]
                    + clean["excused"] == clean["total"]):
                clean["rate"] = rate / 100
                clean["rate_percent"] = round(rate, 1)
                return clean
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
    students = []
    for item in record.get("students") or []:
        if isinstance(item, dict):
            students.append(Student(str(item.get("student_id", "")), str(item.get("name", "")),
                                    str(item.get("group", "")), status=item.get("status", STATUS_PENDING)))
    return compute_stats(students)


def _accumulate_pending(agg: dict, record: dict) -> None:
    """把一场历史的学生未交/迟交累加进 agg（第69轮抽出，周报与排行共用单遍）。"""
    for s in record.get("students") or []:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("student_id") or s.get("name") or "")
        if not sid:
            continue
        entry = agg.get(sid)
        if entry is None:
            entry = agg[sid] = {"student_id": sid, "name": s.get("name", sid),
                                "group": s.get("group", ""), "pending": 0,
                                "late": 0, "sessions": 0}
        entry["name"] = str(s.get("name") or entry["name"])
        entry["group"] = str(s.get("group") or entry["group"])
        entry["sessions"] += 1
        status = normalize_status(s.get("status")) or STATUS_PENDING
        if status == STATUS_PENDING:
            entry["pending"] += 1
        elif status == STATUS_LATE:
            entry["late"] += 1


def _ranking_from_agg(agg: dict, sessions: int) -> list[dict]:
    result = [e for e in agg.values() if e["pending"] or e["late"]]
    result.sort(key=lambda e: (-e["pending"], -e["late"], _natural_key(e["student_id"])))
    for e in result:
        e["total_sessions"] = sessions
    return result


def weekly_report_data(history: list, days: int = 7,
                       today: Optional[date] = None) -> dict:
    """周报数据（第60轮）：近 days 天每场完成率 + 整体加权完成率 + 未交排行（含零未交者不列）。
    坏日期记录跳过；未来日期不计。"""
    from datetime import timedelta
    today = today or date.today()
    try:
        days = max(1, min(366, int(days))) if not isinstance(days, bool) else 7
    except (TypeError, ValueError, OverflowError):
        days = 7
    cutoff = today - timedelta(days=days - 1)
    sessions = []
    agg: dict[str, dict] = {}  # 第69轮：排行同遍累加，不再调 pending_counts 重扫
    for r in history or []:
        if not isinstance(r, dict):
            continue
        try:
            rec_date = date.fromisoformat(str(r.get("date", "")))
        except ValueError:
            continue
        if rec_date < cutoff or rec_date > today:
            continue
        _accumulate_pending(agg, r)
        st = _record_stats(r)
        sessions.append({"date": rec_date.isoformat(), "subject": str(r.get("subject", "")),
                         "homework": str(r.get("homework", "")), "total": st["total"],
                         "submitted": st["submitted"], "late": st["late"],
                         "pending": st["pending"], "excused": st["excused"],
                         "due": st["due"], "rate_percent": st["rate_percent"]})
    sessions.sort(key=lambda x: (x["date"], x["subject"]))
    due = sum(x["due"] for x in sessions)
    done = sum(x["submitted"] + x["late"] for x in sessions)
    return {"days": days, "from": cutoff.isoformat(), "to": today.isoformat(),
            "sessions": sessions, "session_count": len(sessions),
            "overall_rate_percent": round(completion_rate(done, due) * 100, 1),
            "total_pending": sum(x["pending"] for x in sessions),
            "ranking": _ranking_from_agg(agg, len(sessions))}


WEEKLY_SESSION_HEADERS = ["日期", "科目", "作业", "总人数", "已交", "迟交", "未交", "请假/免交", "完成率%"]
WEEKLY_RANKING_HEADERS = ["学号", "姓名", "组别", "统计场次", "未交次数", "迟交次数"]


def weekly_report_csv_text(history: list, days: int = 7,
                           today: Optional[date] = None,
                           data: Optional[dict] = None) -> str:
    """周报 CSV 文本（第60轮）：场次汇总段 + 未交排行段，一张表发给老师。
    data 给定时直接用（第69轮：落盘时不再算两遍）。"""
    if data is None:
        data = weekly_report_data(history, days, today)
    lines = [f"收作业周报（{data['from']} 至 {data['to']}，共{data['session_count']}场，"
             f"整体完成率{data['overall_rate_percent']}%）", ""]
    session_rows = [[x["date"], x["subject"], x["homework"], x["total"], x["submitted"],
                     x["late"], x["pending"], x["excused"], x["rate_percent"]]
                    for x in data["sessions"]]
    lines.append(rows_to_csv_text(session_rows, WEEKLY_SESSION_HEADERS).rstrip("\r\n"))
    lines.append("")
    lines.append("未交/迟交排行")
    ranking_rows = [[e["student_id"], e["name"], e["group"], e["sessions"],
                     e["pending"], e["late"]] for e in data["ranking"]]
    lines.append(rows_to_csv_text(ranking_rows, WEEKLY_RANKING_HEADERS).rstrip("\r\n"))
    return "\r\n".join(lines) + "\r\n"


def write_weekly_report_csv(path: str, history: list, days: int = 7,
                            today: Optional[date] = None) -> dict:
    """周报落盘（UTF-8 BOM）。返回 weekly_report_data 供界面报告。"""
    data = weekly_report_data(history, days, today)  # 第69轮：只算一遍
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(weekly_report_csv_text(history, days, today, data=data))
    return data


def weekly_report_text(history: list, days: int = 7,
                       today: Optional[date] = None) -> str:
    """周报剪贴板版（发老师/家长群的简短汇报）。"""
    data = weekly_report_data(history, days, today)
    lines = [f"【收作业周报】{data['from']} 至 {data['to']}：共{data['session_count']}场，"
             f"整体完成率{data['overall_rate_percent']}%，累计未交{data['total_pending']}人次。"]
    if data["ranking"]:
        top = "、".join(f"{e['name']}未交{e['pending']}次" for e in data["ranking"][:5])
        lines.append(f"未交较多：{top}。")
    else:
        lines.append("本周全部交齐 🎉")
    return "\n".join(lines)


def build_reminder_text(template: str, students: Iterable[Student],
                        session: Optional[Session] = None, max_names: int = 10) -> str:
    """催交播报文案（第6轮）：自动带未交人数与名单。

    模板占位符：{未交人数} {未交名单} {已交人数} {科目} {作业} {日期}。
    模板就是默认文案时自动追加未交情况；自定义文案无占位符则原样播报（尊重用户）。
    未交名单最多念 max_names 人，超出念「等共N人」，避免播报太久。
    """
    students = list(students)
    pending = pending_students(students)
    st = compute_stats(students)
    names = [s.name for s in pending]
    if len(names) > max_names:
        names_text = "、".join(names[:max_names]) + f"，等共{len(names)}人"
    elif names:
        names_text = "、".join(names)
    else:
        names_text = "无"
    text = (template or "").strip() or DEFAULT_TTS_TEXT
    replacements = {
        "{未交人数}": str(len(pending)), "{未交名单}": names_text,
        "{已交人数}": str(st["submitted"]),
        "{迟交人数}": str(st["late"]), "{请假人数}": str(st["excused"]),
        "{总人数}": str(st["total"]),
        "{完成率}": (f"{round(completion_rate(st['submitted'] + st['late'], st['due']) * 100)}%"
                     if st["due"] else "0%"),
        "{科目}": session.subject if session else "",
        "{作业}": session.homework if session else "",
        "{日期}": session.date if session else "",
    }
    if any(k in text for k in replacements):
        for k, v in replacements.items():
            text = text.replace(k, v)
        # 200K第1轮：未知占位符剥离，播报不念出「{未知}」花括号
        text = re.sub(r"\{[^{}]{1,20}\}", "", text)
        return re.sub(r"\s{2,}", " ", text).strip()
    if text == DEFAULT_TTS_TEXT:
        if pending:
            return f"{DEFAULT_TTS_TEXT}。还有{len(pending)}人未交：{names_text}，请尽快上交。"
        return f"{DEFAULT_TTS_TEXT}。作业已全部交齐，谢谢大家。"
    return text


def start_collection_plan(students: Iterable[Student], settings: Settings,
                          session: Optional[Session] = None) -> dict:
    """一键开始收作业的动作计划（第7轮，纯逻辑，GUI 只执行）。

    有未交 → 开全屏警示 + 播报催交文案；已交齐 → 不开警示，只播报交齐。
    """
    students = list(students)
    state = stats_state(students)  # 第30轮：空名单/全员请假不误报交齐、不开警示不播报催交
    if state["code"] == "empty":
        return {"pending": 0, "open_alert": False, "speak_text": "",
                "message": "名单为空，请先导入名单再开始收作业。"}
    if state["code"] == "all_excused":
        return {"pending": 0, "open_alert": False,
                "speak_text": "全员请假或免交，本次无需收作业。",
                "message": "全员请假/免交，无需收作业。"}
    pending = len(pending_students(students))
    text = build_reminder_text(settings.tts_text, students, session)
    if pending > 0:
        return {"pending": pending, "open_alert": True, "speak_text": text,
                "message": f"开始收作业：未交 {pending} 人，警示屏+播报已启动。"}
    return {"pending": 0, "open_alert": False, "speak_text": text,
            "message": "已全部交齐，无需警示。"}


CLIPBOARD_STYLES = ("group", "compact", "numbered")


def pending_clipboard_text(students: Iterable[Student], session: Session,
                           style: str = "group") -> str:
    """未交名单剪贴板文案（第56轮三版式，发微信/QQ群）：
    group=按组版（默认，旧行为不变）；compact=简洁版（一行名单+催交句，适合群公告）；
    numbered=编号版（逐人编号+组别，适合老师逐个核对）。未知 style 回退按组版。"""
    # 200K第1轮：发群名单按组别自然序+学号稳定排序，不随勾选顺序漂移
    pending = sorted(pending_students(students),
                     key=lambda x: (_natural_key(x.group or UNGROUPED),
                                    _natural_key(x.student_id)))
    head = f"{session.date} {session.subject}《{session.homework}》未交名单（{len(pending)}人）："
    if not pending:
        return head + "\n全部交齐 🎉"
    if style == "compact":
        names = "、".join(s.name for s in pending)
        return (f"【{session.subject}作业提醒】{session.date}《{session.homework}》"
                f"还有{len(pending)}人未交：{names}。请以上同学尽快交到组长处，谢谢！")
    if style == "numbered":
        lines = [head]
        for i, s in enumerate(pending, start=1):
            lines.append(f"{i}. {s.name}（{s.group or UNGROUPED}）")
        lines.append("请以上同学尽快上交。")
        return "\n".join(lines)
    lines = [head]
    by_group: dict[str, list[str]] = {}
    for s in pending:
        by_group.setdefault(s.group or "未分组", []).append(s.name)
    for group, names in by_group.items():
        lines.append(f"{group}：{'、'.join(names)}")
    return "\n".join(lines)


def leader_checklist_text(students: Iterable[Student], session: Session) -> str:
    """组长催交清单（第9轮）：按组点名组长列未交，复制后发群里各组长照单催。

    每组一行：【组别】组长X：未交 A、B（N人）；交齐的组标 ✓；请假者单列不催。
    """
    students = list(students)
    lines = [f"{session.date} {session.subject}《{session.homework}》组长催交清单："]
    for group in list_groups(students):
        members = [s for s in students if (s.group or UNGROUPED) == group]
        leaders = [s.name for s in members if s.is_leader]
        leader_text = "、".join(leaders) if leaders else "（未设置）"
        pending = [s.name for s in members if s.status == STATUS_PENDING]
        excused = [s.name for s in members if s.status == STATUS_EXCUSED]
        if pending:
            line = f"【{group}】组长{leader_text}：未交 {'、'.join(pending)}（{len(pending)}人）"
        else:
            line = f"【{group}】组长{leader_text}：已交齐 ✓"
        if excused:
            line += f"；请假/免交 {'、'.join(excused)}"
        lines.append(line)
    return "\n".join(lines)


_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(1, 10)}


def sanitize_filename_part(value, max_length: int = 40) -> str:
    """导出文件名片段清洗（第51轮）：非法字符/控制字符→下划线，合并连续下划线与
    空格，去首尾点/空格（Windows 不允许文件名以点或空格结尾），超长截断，
    Windows 保留名（CON/PRN/COM1…）加下划线后缀。清洗后为空回退「未命名」。"""
    import re
    text = str(value or "")
    text = "".join("_" if c in '\\/:*?"<>|' or ord(c) < 32
                   or ord(c) in (0x200B, 0x200C, 0x200D, 0xFEFF) else c
                   for c in text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"_{2,}", "_", text).strip(" ._")
    text = text[:max(1, int(max_length))].rstrip(" ._")
    if not text:
        return "未命名"
    # 200K第1轮：COM1.txt 这类「保留名+扩展名」在 Windows 同样非法
    stem = text.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        text += "_"
    return text


def default_export_filename(session: Session, only_pending: bool = False, ext: str = "csv") -> str:
    suffix = "_未交名单" if only_pending else "_收作业记录"
    safe_ext = "".join(c for c in str(ext or "csv").lower() if c.isalnum()) or "csv"
    subject = sanitize_filename_part(session.subject, 20)
    homework = sanitize_filename_part(session.homework, 40)
    return f"{session.date}_{subject}_{homework}{suffix}.{safe_ext}"


def unique_export_path(directory: str, filename: str) -> str:
    """重名自动编号（第51轮）：目标已存在时依次试「名 (2).ext」「名 (3).ext」，
    避免同日同科目导出两次互相覆盖。directory 为空时按当前目录。"""
    directory = str(directory or ".")
    filename = os.path.basename(str(filename or "导出.csv"))
    stem, dot, ext = filename.rpartition(".")
    if not dot:
        stem, ext = filename, ""
    candidate = os.path.join(directory, filename)
    n = 2
    while os.path.exists(candidate):
        numbered = f"{stem} ({n})" + (f".{ext}" if ext else "")
        candidate = os.path.join(directory, numbered)
        n += 1
    return candidate


def suggested_export_filename(session: Session, directory: str = "",
                              only_pending: bool = False, ext: str = "csv") -> str:
    """给保存对话框的建议文件名：默认名 + 与导出目录现有文件重名时自动编号。"""
    filename = default_export_filename(session, only_pending, ext)
    if directory and os.path.isdir(directory):
        return os.path.basename(unique_export_path(directory, filename))
    return filename


# ---------------------------------------------------------------- 历史场次（第11轮）
HISTORY_LIMIT = 200


def has_checked_record(students: Iterable[Student]) -> bool:
    """本场是否已勾过（有人非未交），没勾过的新场次不值得存历史。"""
    return any(s.status != STATUS_PENDING for s in students)


def make_history_record(students: Iterable[Student], session: Session,
                        recorded_at: Optional[str] = None) -> dict:
    """把当前场次定格成一条历史记录：科目/日期/作业/统计/每人状态。"""
    students = list(students)
    st = compute_stats(students)
    return {
        "date": session.date, "subject": session.subject, "homework": session.homework,
        "recorded_at": recorded_at or datetime.now().isoformat(timespec="seconds"),
        "stats": st,
        "pending_names": [s.name for s in pending_students(students)],
        "students": [{"student_id": s.student_id, "name": s.name,
                      "group": s.group, "status": s.status} for s in students],
    }


def append_history(history: list, record: dict, limit: int = HISTORY_LIMIT) -> list:
    """存入历史：同日期+科目+作业视为同一场，覆盖旧记录防重复；超上限丢最旧。"""
    key = (record.get("date"), record.get("subject"), record.get("homework"))
    out = [r for r in (history or []) if isinstance(r, dict)
           and (r.get("date"), r.get("subject"), r.get("homework")) != key]
    out.append(record)
    return out[-max(1, int(limit)):]


def history_summary_text(history: list, limit: int = 10) -> str:
    """历史场次列表文本（最新在前），供查看/复制。"""
    records = [r for r in (history or []) if isinstance(r, dict)]
    if not records:
        return "暂无历史场次。新建场次时，本场记录会自动存入历史。"
    lines = [f"历史场次（共 {len(records)} 场，最新在前）："]
    try:
        limit = max(1, int(limit)) if not isinstance(limit, bool) else 10
    except (TypeError, ValueError, OverflowError):
        limit = 10
    for r in reversed(records[-limit:]):
        st = _record_stats(r)  # 200K第5轮：脏 stats 重算，不再显示 ?%/假交齐
        names = r.get("pending_names")
        if isinstance(names, (list, tuple)):
            pending = [str(n) for n in names]
        else:
            pending = [str(s.get("name", "")) for s in r.get("students") or []
                       if isinstance(s, dict)
                       and (normalize_status(s.get("status")) or STATUS_PENDING)
                       == STATUS_PENDING]
        lines.append(
            f"{r.get('date', '')} {r.get('subject', '')}《{r.get('homework', '')}》"
            f" 完成率 {st.get('rate_percent', '?')}% 未交 {len(pending)}人"
            + (f"：{'、'.join(pending)}" if pending else "（交齐）"))
    return "\n".join(lines)


SUBJECT_TEMPLATES = {
    "语文": "抄写生字", "数学": "练习册", "英语": "抄写单词", "物理": "物理作业",
    "化学": "化学作业", "生物": "生物作业", "历史": "历史作业", "地理": "地理作业",
    "政治": "政治作业", "信息科技": "信息科技作业",
}


def subject_options(history: Optional[list] = None) -> list[str]:
    """科目下拉选项（第13轮）：常用科目模板在前，历史里用过的其他科目按频次补后。"""
    options = list(SUBJECT_TEMPLATES)
    freq: dict[str, int] = {}
    for r in history or []:
        subj = r.get("subject") if isinstance(r, dict) else None
        if isinstance(subj, str) and subj.strip() and subj not in SUBJECT_TEMPLATES:
            freq[subj] = freq.get(subj, 0) + 1
    options.extend(sorted(freq, key=lambda s: (-freq[s], s)))
    return options


def apply_subject_template(session: Session, subject: str,
                           overwrite_homework: bool = False) -> bool:
    """套用科目模板（第13轮）：换科目时作业名还是默认值就自动换成该科常用作业。

    用户手写过的作业名不被覆盖（除非 overwrite_homework=True）。返回作业名是否被改。
    """
    subject = (subject or "").strip()
    if not subject:
        return False
    session.subject = subject
    default = SUBJECT_TEMPLATES.get(subject)
    if not default:
        return False
    defaults = set(SUBJECT_TEMPLATES.values()) | {"今日作业", "未填作业", ""}
    if overwrite_homework or session.homework.strip() in defaults:
        changed = session.homework != default
        session.homework = default
        return changed
    return False


_CN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_NAMES = {v: k for k, v in _CN_DIGITS.items()}


def _cn_to_int(text: str) -> Optional[int]:
    if text == "十":
        return 10
    if "十" in text:
        tens, _, ones = text.partition("十")
        if tens and tens not in _CN_DIGITS:
            return None
        if ones and ones not in _CN_DIGITS:
            return None
        return _CN_DIGITS.get(tens, 1) * 10 + _CN_DIGITS.get(ones, 0)
    return _CN_DIGITS.get(text)


def _int_to_cn(n: int) -> str:
    if n < 10:
        return _CN_NAMES[n]
    if n == 10:
        return "十"
    if n < 20:
        return "十" + _CN_NAMES[n - 10]
    tens, ones = divmod(n, 10)
    return _CN_NAMES[tens] + "十" + (_CN_NAMES[ones] if ones else "")


def increment_homework_name(name: str) -> str:
    """作业名递增（第15轮）：练习册第3页→第4页、第十课→第十一课、P09→P10。

    只递增最后一个数字；四位以上数字（如年份）不动；无数字原样返回。
    """
    import re
    name = str(name or "")
    matches = list(re.finditer(r"\d+", name))
    if matches:
        m = matches[-1]
        if len(m.group()) >= 4:
            return name
        bumped = str(int(m.group()) + 1).zfill(len(m.group()))
        return name[:m.start()] + bumped + name[m.end():]
    cn = list(re.finditer(r"[一二三四五六七八九十]+", name))
    if cn:
        m = cn[-1]
        value = _cn_to_int(m.group())
        if value is not None and value < 99:
            return name[:m.start()] + _int_to_cn(value + 1) + name[m.end():]
    return name


def next_session(prev: Session, today: Optional[date] = None) -> Session:
    """复制上一场设置开新场（第15轮）：科目不变、作业名递增、日期更新为今天。"""
    return Session(subject=prev.subject,
                   homework=increment_homework_name(prev.homework),
                   date=(today or date.today()).isoformat())


def _safe_seconds(value) -> float:
    """倒计时秒数清洗（200K第5轮）：None/字符串/NaN 此前直接崩界面刷新，
    ±inf/天文数字夹到 ±99:59:59，布尔按无效处理。"""
    import math
    if isinstance(value, bool):
        return 0.0
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if math.isnan(v):
        return 0.0
    return max(-359999.0, min(359999.0, v))


def format_countdown(seconds: float) -> str:
    """秒数→倒计时显示（第16轮）：05:00 / 1:05:00 / 超时 -01:30。"""
    seconds = _safe_seconds(seconds)
    total = int(round(abs(seconds)))
    sign = "-" if seconds < 0 else ""
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{sign}{h}:{m:02d}:{s:02d}"
    return f"{sign}{m:02d}:{s:02d}"


def countdown_state(remaining_seconds: float) -> dict:
    """倒计时阶段（第16轮）：normal>60s / warning≤60s / urgent≤10s / overdue<0。"""
    remaining = _safe_seconds(remaining_seconds)
    if remaining < 0:
        phase, hint = "overdue", "时间到，请组长把作业送到讲台"
    elif remaining <= 10:
        phase, hint = "urgent", "最后10秒"
    elif remaining <= 60:
        phase, hint = "warning", "还剩不到1分钟"
    else:
        phase, hint = "normal", "收作业进行中"
    return {"remaining": remaining, "phase": phase, "hint": hint,
            "label": format_countdown(remaining)}


def deadline_from(start_ts: float, minutes: float) -> float:
    """由开始时刻+分钟数算截止时刻，分钟数夹取 1–120 防误填（第35轮含 NaN）。"""
    import math
    try:
        start = float(start_ts)
    except (TypeError, ValueError, OverflowError):
        start = 0.0
    if isinstance(start_ts, bool) or not math.isfinite(start):
        start = 0.0
    return start + clamp_countdown_minutes(minutes) * 60


def pending_card_layout(students: Iterable[Student], session: Session,
                        width: int = 1080, cols: int = 4) -> dict:
    """未交名单图片的数据准备层（第17轮）：算好标题/网格/画布尺寸，渲染层照画即可。

    不依赖任何图片库，可单测；PIL 不可用时界面降级为复制文本名单。
    """
    pending = pending_students(students)
    cols = max(1, int(cols))
    width = max(320, int(width))
    margin, header_h, cell_h, footer_h = 40, 170, 84, 70
    rows = (len(pending) + cols - 1) // cols if pending else 1
    height = header_h + rows * cell_h + footer_h
    cells = []
    for i, s in enumerate(pending):
        r, c = divmod(i, cols)
        cell_w = (width - margin * 2) // cols
        cells.append({"name": s.name, "group": s.group or UNGROUPED,
                      "x": margin + c * cell_w, "y": header_h + r * cell_h,
                      "w": cell_w - 12, "h": cell_h - 12})
    return {
        "width": width, "height": height, "cols": cols, "rows": rows,
        "title": f"{session.subject}《{session.homework}》未交名单",
        "subtitle": f"{session.date}　未交 {len(pending)} 人，请尽快上交",
        "empty_text": "全部交齐 🎉" if not pending else "",
        "cells": cells, "margin": margin, "header_h": header_h,
        "colors": {"bg": "#fff5f5", "title": "#b00000", "text": "#222222",
                   "cell_bg": "#ffd7d7", "cell_text": "#7a0000", "sub": "#666666"},
    }


def render_pending_png(path: str, students: Iterable[Student], session: Session) -> int:
    """把未交名单渲染成 PNG 发群（第17轮）。Pillow 未装时抛 RuntimeError 供降级提示。

    返回未交人数。字体优先 Windows 微软雅黑，找不到退回默认字体。
    """
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError("未安装 Pillow，无法生成图片；可改用「复制未交名单」发群，"
                           "或 pip install Pillow 后重试。") from exc
    layout = pending_card_layout(students, session)
    colors = layout["colors"]
    img = Image.new("RGB", (layout["width"], layout["height"]), colors["bg"])
    draw = ImageDraw.Draw(img)

    def font(size) -> object:
        for candidate in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
                          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            try:
                return ImageFont.truetype(candidate, size)
            except (OSError, ValueError):  # 第84轮收窄：字体文件缺失/损坏
                continue
        return ImageFont.load_default()

    draw.text((layout["margin"], 36), layout["title"], fill=colors["title"], font=font(52))
    draw.text((layout["margin"], 104), layout["subtitle"], fill=colors["sub"], font=font(34))
    if layout["empty_text"]:
        draw.text((layout["margin"], layout["header_h"] + 10), layout["empty_text"],
                  fill="#0a7d2c", font=font(48))
    for cell in layout["cells"]:
        draw.rounded_rectangle([cell["x"], cell["y"], cell["x"] + cell["w"],
                                cell["y"] + cell["h"]], radius=14, fill=colors["cell_bg"])
        draw.text((cell["x"] + 18, cell["y"] + 8), cell["name"],
                  fill=colors["cell_text"], font=font(36))
        draw.text((cell["x"] + 18, cell["y"] + 50), cell["group"],
                  fill=colors["sub"], font=font(24))
    img.save(path, "PNG")
    return len(layout["cells"])


def _group_stats_row(group: str, counts: dict) -> dict:
    total = counts["total"]
    due = total - counts["excused"]
    done = counts["submitted"] + counts["late"]
    rate = completion_rate(done, due)
    return {"group": group, "total": total, "submitted": counts["submitted"],
            "late": counts["late"], "pending": counts["pending"],
            "excused": counts["excused"], "due": due, "rate": rate,
            "rate_percent": round(rate * 100, 1), "done": done,
            "all_done": counts["pending"] == 0}


def group_progress(students: Iterable[Student]) -> list[dict]:
    """按组进度（第18轮）：每组完成率（分母扣请假/免交、迟交算完成）与未交数。

    组别顺序与名单出现顺序一致；整组请假时完成率记 100%。
    第67轮改单遍字典累加：此前每组扫一遍全名单 O(人数×组数)，
    500人70组实测 2.21ms→单遍约 0.1ms 量级。"""
    groups: dict[str, dict] = {}
    for s in students:
        counts = groups.setdefault(
            s.group or UNGROUPED,
            {"total": 0, "submitted": 0, "late": 0, "pending": 0, "excused": 0})
        counts["total"] += 1
        if s.status in counts:
            counts[s.status] += 1
        else:  # 非法状态按未交（与 compute_stats 的 pending=总数-其余一致）
            counts["pending"] += 1
    return [_group_stats_row(g, c) for g, c in groups.items()]


def dashboard_stats(students: Iterable[Student]) -> dict:
    """统计区一站式单遍聚合（第67轮）：一次遍历同时产出总统计、未交名单、
    按组进度、极端状态标签。此前 refresh_stats 分别调 compute_stats+
    group_progress_text+pending_students+stats_state 共扫名单约 6 遍。"""
    students = list(students)
    groups: dict[str, dict] = {}
    pending = []
    submitted = late = excused = 0
    for s in students:
        counts = groups.setdefault(
            s.group or UNGROUPED,
            {"total": 0, "submitted": 0, "late": 0, "pending": 0, "excused": 0})
        counts["total"] += 1
        if s.status == STATUS_SUBMITTED:
            submitted += 1
            counts["submitted"] += 1
        elif s.status == STATUS_LATE:
            late += 1
            counts["late"] += 1
        elif s.status == STATUS_EXCUSED:
            excused += 1
            counts["excused"] += 1
        else:
            pending.append(s)
            counts["pending"] += 1
    total = len(students)
    pending_n = total - submitted - late - excused
    due = total - excused
    rate = completion_rate(submitted + late, due)
    stats = {"total": total, "submitted": submitted, "late": late,
             "pending": pending_n, "excused": excused, "due": due,
             "rate": rate, "rate_percent": round(rate * 100, 1)}
    if total == 0:
        code, label = "empty", "名单为空，请先导入名单"
    elif due == 0:
        code, label = "all_excused", "全员请假/免交，无需收作业"
    elif pending_n == 0:
        code, label = "all_done", "全部交齐 🎉"
    else:
        code, label = "in_progress", f"还有 {pending_n} 人未交"
    group_rows = [_group_stats_row(g, c) for g, c in groups.items()]
    return {"stats": stats, "pending": pending, "groups": group_rows,
            "group_text": _group_progress_lines(group_rows),
            "code": code, "label": label}


def _group_progress_lines(group_rows: list) -> str:
    lines = []
    for g in group_rows:
        if g["all_done"]:
            lines.append(f"  {g['group']}：已交齐 ✓（{g['done']}/{g['due']}）")
        else:
            lines.append(f"  {g['group']}：完成 {g['done']}/{g['due']}"
                         f"（{g['rate_percent']}%）未交 {g['pending']}")
    return "\n".join(lines)


def group_progress_text(students: Iterable[Student]) -> str:
    """按组进度文本（第18轮）：第1组 完成 6/7（85.7%）未交1；交齐的组标 ✓。"""
    return _group_progress_lines(group_progress(students))


class RollCall:
    """点名模式（第19轮）：逐个轮播未交者，交了点已交、没到先跳过稍后回来。

    只记学号队列；学生被删或已被别处勾掉时自动跳过，不卡死。
    """

    def __init__(self, students: Iterable[Student]) -> None:
        self._queue = [s.student_id for s in students if s.status == STATUS_PENDING]
        self.total = len(self._queue)
        self.marked = 0
        self.skipped = 0

    def _prune(self, students: list[Student]) -> dict:
        by_id = {s.student_id: s for s in students}
        self._queue = [sid for sid in self._queue
                       if sid in by_id and by_id[sid].status == STATUS_PENDING]
        return by_id

    def remaining(self, students: Iterable[Student]) -> list[Student]:
        by_id = self._prune(list(students))
        return [by_id[sid] for sid in self._queue]

    def current(self, students: Iterable[Student]) -> Optional[Student]:
        rest = self.remaining(students)
        return rest[0] if rest else None

    def finished(self, students: Iterable[Student]) -> bool:
        return not self.remaining(students)

    def mark(self, students: Iterable[Student], status: str) -> Optional[Student]:
        """给当前点名者标状态并前进。status 须为已交/迟交/请假，非法抛 ValueError。"""
        raw_status, status = status, normalize_status(status)
        if status not in (STATUS_SUBMITTED, STATUS_LATE, STATUS_EXCUSED):
            raise ValueError(f"点名标记状态非法: {raw_status}")
        students = list(students)
        cur = self.current(students)
        if cur is None:
            return None
        cur.status = status
        self._queue.pop(0)
        self.marked += 1
        return cur

    def skip(self, students: Iterable[Student]) -> Optional[Student]:
        """当前人先跳过排到队尾，稍后还会点到。只剩一人时原地不动。"""
        students = list(students)
        cur = self.current(students)
        if cur is None:
            return None
        if len(self._queue) > 1:
            self._queue.append(self._queue.pop(0))
            self.skipped += 1
        return self.current(students)

    def progress_text(self, students: Iterable[Student]) -> str:
        rest = len(self.remaining(students))
        if rest == 0:
            return f"点名完成：共 {self.total} 人，已处理 {self.marked} 人，全部交齐 🎉"
        return f"点名中：还剩 {rest} 人（开始时 {self.total} 人，已处理 {self.marked} 人）"


def compare_with_previous(students: Iterable[Student], session: Session,
                          history: list) -> Optional[dict]:
    """与上一场对比（第20轮）：同科目最近一场（不含本场自身存档）完成率/未交变化。

    按学号对人：进步=上场未交本场已交/迟交；退步=上场已交本场未交；
    仍未交=两场都未交。无同科目历史返回 None。
    """
    students = list(students)
    prev = None
    for r in reversed(history or []):
        if not isinstance(r, dict) or r.get("subject") != session.subject:
            continue
        if (r.get("date"), r.get("homework")) == (session.date, session.homework):
            continue  # 本场自己的存档不算上一场
        prev = r
        break
    if prev is None:
        return None
    now = compute_stats(students)
    prev_stats = _record_stats(prev)  # 200K第5轮：脏 stats 重算
    prev_by_id = {str(s.get("student_id")): s for s in prev.get("students") or []
                  if isinstance(s, dict)}
    improved, regressed, still_pending = [], [], []
    for s in students:
        before = normalize_status(
            (prev_by_id.get(s.student_id) or {}).get("status"))
        if before == STATUS_PENDING and s.status in (STATUS_SUBMITTED, STATUS_LATE):
            improved.append(s.name)
        elif before in (STATUS_SUBMITTED, STATUS_LATE) and s.status == STATUS_PENDING:
            regressed.append(s.name)
        elif before == STATUS_PENDING and s.status == STATUS_PENDING:
            still_pending.append(s.name)
    prev_rate = prev_stats.get("rate_percent")
    return {
        "prev_date": prev.get("date", ""), "prev_homework": prev.get("homework", ""),
        "rate_now": now["rate_percent"], "rate_prev": prev_rate,
        "rate_delta": round(now["rate_percent"] - prev_rate, 1) if prev_rate is not None else None,
        "pending_now": now["pending"],
        "pending_prev": prev_stats["pending"],
        "improved": improved, "regressed": regressed, "still_pending": still_pending,
    }


def compare_text(students: Iterable[Student], session: Session, history: list) -> str:
    """与上一场对比文本（第20轮），无可比历史时给说明。"""
    cmp = compare_with_previous(students, session, history)
    if cmp is None:
        return f"暂无{session.subject}的历史场次可对比（新建场次存档后即可对比）。"
    delta = cmp["rate_delta"]
    trend = "持平" if delta == 0 else (f"上升 {delta} 个百分点 📈" if delta > 0
                                       else f"下降 {abs(delta)} 个百分点 📉")
    lines = [f"与上一场对比（{cmp['prev_date']}《{cmp['prev_homework']}》）："
             f"完成率 {cmp['rate_prev']}% → {cmp['rate_now']}%（{trend}），"
             f"未交 {cmp['pending_prev']} → {cmp['pending_now']} 人。"]
    if cmp["improved"]:
        lines.append(f"进步（上场未交本场已交）：{'、'.join(cmp['improved'])}")
    if cmp["regressed"]:
        lines.append(f"退步（上场已交本场未交）：{'、'.join(cmp['regressed'])}")
    if cmp["still_pending"]:
        lines.append(f"连续未交：{'、'.join(cmp['still_pending'])}")
    return "\n".join(lines)


def pending_counts(history: list, days: Optional[int] = 7,
                   today: Optional[date] = None, subject: Optional[str] = None) -> list[dict]:
    """多次未交统计（第12轮）：近 days 天内每人未交/迟交次数，未交多者靠前。

    days=None 统计全部历史；日期无法解析的记录在限天数时跳过。按学号聚合，
    姓名取最近一次记录里的（改名后不分裂）。
    """
    from datetime import timedelta
    today = today or date.today()
    if days is not None:
        try:
            days = max(1, min(3660, int(days))) if not isinstance(days, bool) else 7
        except (TypeError, ValueError, OverflowError):
            days = 7
    cutoff = today - timedelta(days=days - 1) if days else None
    agg: dict[str, dict] = {}
    sessions = 0
    for r in history or []:
        if not isinstance(r, dict):
            continue
        if subject and r.get("subject") != subject:
            continue
        if cutoff is not None:
            try:
                rec_date = date.fromisoformat(str(r.get("date", "")))
            except ValueError:
                continue
            if rec_date < cutoff or rec_date > today:
                continue
        sessions += 1
        _accumulate_pending(agg, r)  # 第69轮：与周报共用累加逻辑
    return _ranking_from_agg(agg, sessions)


def frequent_pending_text(history: list, days: Optional[int] = 7,
                          today: Optional[date] = None, top: int = 10) -> str:
    """「本周未交最多」文本（第12轮），供历史窗口查看/发给老师。"""
    counts = pending_counts(history, days=days, today=today)
    scope = f"近{days}天" if days else "全部历史"
    if not counts:
        return f"{scope}没有未交/迟交记录，全部交齐 🎉"
    lines = [f"{scope}未交次数排行（共统计 {counts[0]['total_sessions']} 场）："]
    for i, e in enumerate(counts[:max(1, int(top))], start=1):
        extra = f"，迟交 {e['late']} 次" if e["late"] else ""
        lines.append(f"{i}. {e['name']}（{e['group'] or UNGROUPED}）未交 {e['pending']} 次{extra}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 多班级隔离（第14轮）
DEFAULT_CLASS = "默认班级"


def normalize_class_name(name: str) -> str:
    name = "".join(c for c in str(name or "").strip() if c not in '\\/:*?"<>|')
    return name[:30] or DEFAULT_CLASS


def snapshot_profile(students: list[Student], session: Session, history: list) -> dict:
    """把当前班级的名单/场次/历史打包存档（深拷贝，与运行中数据隔离）。"""
    return json.loads(json.dumps({
        "students": [s.to_dict() for s in students],
        "session": session.to_dict(), "history": list(history or []),
    }, ensure_ascii=False, separators=(",", ":")))  # 第61轮：同上走 C 编码器


def restore_profile(profile) -> tuple[list[Student], Session, list]:
    """从班级存档恢复；存档损坏/为空时给示例名单，不崩。"""
    if not isinstance(profile, dict):
        return sample_students(), Session(), []
    try:
        clean, _ = _sanitize_students(profile.get("students"))  # 第34轮：班级存档同样自愈
        students = [Student.from_dict(d) for d in clean]
    except (TypeError, ValueError, KeyError, AttributeError):  # 第84轮收窄
        students = []
    if not students:
        students = sample_students()
    history = profile.get("history", [])
    return (students, Session.from_dict(profile.get("session")),
            [r for r in history if isinstance(r, dict)] if isinstance(history, list) else [])


def switch_class(profiles: dict, current_name: str, target_name: str,
                 students: list[Student], session: Session, history: list) -> tuple[dict, list[Student], Session, list, bool]:
    """切换班级（第14轮）：先存当前班，再载入目标班（不存在则新建示例名单）。

    返回 (profiles, students, session, history, 是否新建)。各班数据互不串扰：
    存档与载入都走深拷贝，改 A 班勾选不影响 B 班存档。
    """
    profiles = dict(profiles or {})
    current_name = normalize_class_name(current_name)
    target_name = normalize_class_name(target_name)
    profiles[current_name] = snapshot_profile(students, session, history)
    if target_name == current_name:
        return profiles, students, session, list(history or []), False
    if target_name in profiles:
        new_students, new_session, new_history = restore_profile(
            json.loads(json.dumps(profiles[target_name], ensure_ascii=False)))
        return profiles, new_students, new_session, new_history, False
    new_students = sample_students()
    new_session = Session(subject=session.subject, homework=session.homework)
    profiles[target_name] = snapshot_profile(new_students, new_session, [])
    return profiles, new_students, new_session, [], True


def class_names(profiles: dict, current_name: str = "") -> list[str]:
    names = sorted((profiles or {}).keys(), key=_natural_key)
    current = normalize_class_name(current_name) if current_name else ""
    if current and current not in names:
        names.insert(0, current)
    return names


# ---------------------------------------------------------------- 存档自愈（第34轮）
def _parse_bool(raw, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return raw != 0
    if isinstance(raw, str):
        return raw.strip().lower() in ("true", "1", "yes", "是", "√", "组长", "y")
    return default


def _sanitize_students(raw) -> tuple[list[dict], list[str]]:
    repairs: list[str] = []
    if not isinstance(raw, list):
        return [], ["students 不是列表，已清空"] if raw is not None else []
    out, used, dropped, reassigned, fixed_status = [], set(), 0, 0, 0
    for entry in raw:
        if not isinstance(entry, dict):
            dropped += 1
            continue
        name = clean_name(entry.get("name", ""))
        if not name:
            dropped += 1
            continue
        raw_sid = entry.get("student_id", "")
        sid = "" if isinstance(raw_sid, bool) else normalize_student_id(raw_sid)
        if not sid or sid in used:
            sid = _next_free_id(used)
            reassigned += 1
        used.add(sid)
        status = normalize_status(entry.get("status", STATUS_PENDING))
        if status is None:
            status = STATUS_PENDING
            fixed_status += 1
        out.append({"student_id": sid, "name": name,
                    "group": normalize_group(entry.get("group", ""))[:30],
                    "is_leader": _parse_bool(entry.get("is_leader", False)),
                    "status": status})
    if dropped:
        repairs.append(f"丢弃 {dropped} 条无效学生记录")
    if reassigned:
        repairs.append(f"{reassigned} 人学号缺失/重复已重新编号")
    if fixed_status:
        repairs.append(f"{fixed_status} 人非法状态已改回未交")
    return out, repairs


def sanitize_state_data(data) -> tuple[dict, list[str]]:
    """存档字段类型校验与修复（第34轮）：能修的逐项修并报告，不整档丢弃。

    缺可选字段（旧版本 data.json）不算损坏、不报告；类型错/重复学号/非法状态/
    坏日期才修。返回 (干净存档 dict, 修复说明列表)。
    """
    if not isinstance(data, dict):
        return {}, ["存档顶层不是对象"]
    repairs: list[str] = []
    students, r = _sanitize_students(data.get("students"))
    repairs += r
    session = data.get("session")
    if session is not None and not isinstance(session, dict):
        repairs.append("session 类型错误已重置")
        session = {}
    session = dict(session or {})
    for key, default in (("subject", "数学"), ("homework", "今日作业")):
        if key in session and not isinstance(session[key], str):
            session[key] = str(session[key]) if session[key] is not None else default
            repairs.append(f"session.{key} 类型已修正")
    if "date" in session:
        try:
            session["date"] = _parse_session_date(session["date"])
        except (TypeError, ValueError):
            session["date"] = date.today().isoformat()
            repairs.append("session.date 非法已改回今天")
    settings = data.get("settings")
    if settings is not None and not isinstance(settings, dict):
        repairs.append("settings 类型错误已重置")
        settings = {}
    history = data.get("history")
    if history is not None and not isinstance(history, list):
        repairs.append("history 类型错误已清空")
        history = []
    history = [h for h in (history or []) if isinstance(h, dict)][-HISTORY_LIMIT:]
    profiles = data.get("profiles")
    if profiles is not None and not isinstance(profiles, dict):
        repairs.append("profiles 类型错误已清空")
        profiles = {}
    clean_profiles = {}
    for name, profile in (profiles or {}).items():
        if not isinstance(profile, dict):
            repairs.append(f"班级「{name}」存档无效已丢弃")
            continue
        p_students, p_repairs = _sanitize_students(profile.get("students"))
        repairs += [f"班级「{name}」{x}" for x in p_repairs]
        class_name = normalize_class_name(str(name))
        if class_name in clean_profiles:  # 200K第4轮：规范化后重名不再静默覆盖整班
            n = 2
            while f"{class_name}（{n}）" in clean_profiles:
                n += 1
            repairs.append(f"班级「{name}」与已有班级重名，已改存为「{class_name}（{n}）」")
            class_name = f"{class_name}（{n}）"
        clean_profiles[class_name] = {
            "students": p_students,
            "session": profile.get("session") if isinstance(profile.get("session"), dict) else {},
            "history": [h for h in profile.get("history", []) if isinstance(h, dict)]
                       if isinstance(profile.get("history"), list) else [],
        }
    current = data.get("current_class")
    clean = {"version": data.get("version") if isinstance(data.get("version"), int)
             and not isinstance(data.get("version"), bool) else 2,
             "students": students, "session": session, "settings": dict(settings or {}),
             "history": history, "profiles": clean_profiles,
             "current_class": normalize_class_name(current) if isinstance(current, str) and current
                              else DEFAULT_CLASS}
    return clean, repairs


# ---------------------------------------------------------------- 持久化
def atomic_write_text(path: str, text: str) -> None:
    """原子写文件（第31轮）：同目录唯一临时文件 → flush+fsync → os.replace。

    此前固定名 path+".tmp"：两个实例同时保存会互相踩临时文件；且没 fsync，
    写一半断电可能留下半截 data.json。失败时清理临时文件、旧文件原样保留。
    """
    import tempfile
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:  # 目录项落盘（Windows 上可能不支持，尽力而为不报错）
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


BACKUP_KEEP = 5
BACKUP_MIN_INTERVAL = 600  # 秒：勾选时频繁保存，备份最多每 10 分钟一份


def backup_dir_for(path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(path)), BACKUP_DIRNAME)


def list_backups(path: str) -> list[str]:
    """列出 data.json 的备份（新→旧）。命名 backups/<主名>-YYYYmmdd-HHMMSS[-n].json。"""
    stem = os.path.splitext(os.path.basename(path))[0]
    directory = backup_dir_for(path)
    try:
        names = [n for n in os.listdir(directory)
                 if n.startswith(stem + "-") and n.endswith(".json")]
    except OSError:
        return []
    names.sort(reverse=True)  # 时间戳命名，字典序即时间序
    return [os.path.join(directory, n) for n in names]


def maybe_backup_state(path: str, keep: int = BACKUP_KEEP,
                       min_interval: float = BACKUP_MIN_INTERVAL,
                       now: Optional[datetime] = None) -> Optional[str]:
    """保存前备份旧档（第32轮）：轮换保留最近 keep 份，节流防刷屏。

    只备份能解析的 JSON（损坏档备份会把好备份挤出轮换）；备份失败不抛异常、
    不阻断正常保存。返回新建备份路径，未备份返回 None。
    """
    import shutil
    if not os.path.isfile(path):
        return None
    now = now or datetime.now()
    existing = list_backups(path)
    if existing and min_interval > 0:
        # 节流按备份文件名里的时间戳判断（与 now 同口径，不受文件 mtime/时区影响）
        import re
        m = re.search(r"-(\d{8})-(\d{6})", os.path.basename(existing[0]))
        if m:
            try:
                last = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
                if 0 <= (now - last).total_seconds() < min_interval:
                    return None
            except ValueError:
                pass
    try:
        if not isinstance(_read_state_json(path), dict):
            return None
    except (OSError, ValueError):  # 第84轮收窄：读文件/JSON 解析（含 UnicodeDecodeError）
        return None
    stem = os.path.splitext(os.path.basename(path))[0]
    directory = backup_dir_for(path)
    try:
        os.makedirs(directory, exist_ok=True)
        base = f"{stem}-{now:%Y%m%d-%H%M%S}"
        dest, n = os.path.join(directory, base + ".json"), 1
        while os.path.exists(dest):
            n += 1
            dest = os.path.join(directory, f"{base}-{n}.json")
        shutil.copyfile(path, dest)
    except OSError:
        return None
    keep = max(1, min(50, int(keep)))
    for old in list_backups(path)[keep:]:
        try:
            os.unlink(old)
        except OSError:
            pass
    return dest


def save_state(path: str, students: list[Student], session: Session, settings: Settings,
               history: Optional[list] = None, profiles: Optional[dict] = None,
               current_class: str = "", backup: bool = True) -> None:
    data = {
        "version": 2,
        "students": [s.to_dict() for s in students],
        "session": session.to_dict(),
        "settings": settings.to_dict(),
        "history": list(history or []),
        "profiles": profiles or {},
        "current_class": normalize_class_name(current_class) if current_class else DEFAULT_CLASS,
    }
    if backup:
        maybe_backup_state(path)
    # 第61轮：紧凑序列化。indent=2 会让 json 退回纯 Python 编码器，
    # 典型档(50人+200场历史)实测 dumps 112.7ms→16.4ms，每次点名保存都卡；
    # data.json 是机器读的存档不需要缩进可读性，备份同理。
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def save_state_with_fallback(path: str, students: list[Student], session: Session,
                             settings: Settings, history: Optional[list] = None,
                             profiles: Optional[dict] = None, current_class: str = "",
                             fallback_dir: Optional[str] = None) -> dict:
    """保存降级（第36轮）：主目录只读/无权限/被占用时自动存备用目录，不崩不丢。

    返回 {ok, path, degraded, message}；两处都失败 ok=False 也不抛异常，
    由界面提示老师手动处理（换目录/查权限），勾选状态仍在内存里。
    """
    try:
        save_state(path, students, session, settings, history=history,
                   profiles=profiles, current_class=current_class)
        return {"ok": True, "path": path, "degraded": False, "message": ""}
    except OSError as primary_exc:
        if fallback_dir is None:
            import tempfile
            fallback_dir = os.path.join(tempfile.gettempdir(), "homework-collector")
        fallback_path = os.path.join(fallback_dir, os.path.basename(path))
        if os.path.abspath(fallback_path) == os.path.abspath(path):
            return {"ok": False, "path": path, "degraded": False,
                    "message": f"保存失败（{primary_exc}），请检查程序目录是否只读。"}
        try:
            save_state(fallback_path, students, session, settings, history=history,
                       profiles=profiles, current_class=current_class)
        except OSError as fallback_exc:
            return {"ok": False, "path": path, "degraded": False,
                    "message": (f"保存失败：主目录（{primary_exc}）、备用目录"
                                f"（{fallback_exc}）都写不进去，数据暂存内存，"
                                "请勿关程序，先导出记录并检查磁盘/权限。")}
        return {"ok": True, "path": fallback_path, "degraded": True,
                "message": (f"⚠ 程序目录写不进去（{primary_exc}），已改存备用位置："
                            f"{fallback_path}。请把程序移到可写目录，"
                            "或把该文件拷回程序目录改名为 data.json。")}


# ---------------------------------------------------------------- 多开锁（第37轮）
LOCK_STALE_SECONDS = 120


def lock_path_for(data_path: str) -> str:
    return data_path + LOCK_SUFFIX


def _read_lock(data_path: str) -> Optional[dict]:
    try:
        with open(lock_path_for(data_path), encoding="utf-8") as f:
            lock = json.load(f)
        if isinstance(lock, dict) and isinstance(lock.get("pid"), int) \
                and isinstance(lock.get("ts"), (int, float)):
            return lock
    except (OSError, ValueError, TypeError, AttributeError):  # 第84轮收窄
        pass
    return None


def acquire_instance_lock(data_path: str, pid: Optional[int] = None,
                          now: Optional[float] = None,
                          stale_seconds: float = LOCK_STALE_SECONDS) -> dict:
    """多开检测（第37轮）：锁文件记录 pid+心跳时间。

    另一个实例心跳新鲜 → conflict=True 且不抢锁（界面警告老师关掉一个，
    仍允许继续用，避免把人锁死在教室）；锁过期/损坏/是自己 → 接管。
    """
    import time as _time
    pid = os.getpid() if pid is None else int(pid)
    now = _time.time() if now is None else float(now)
    existing = _read_lock(data_path)
    if existing and existing["pid"] != pid:
        age = now - float(existing["ts"])
        if 0 <= age < stale_seconds:
            return {"acquired": False, "conflict": True, "owner_pid": existing["pid"],
                    "lock_path": lock_path_for(data_path),
                    "message": ("检测到已有一个「科代表收作业助手」窗口在运行。"
                                "两个窗口同时勾选会互相覆盖数据，建议关掉其中一个。")}
    try:
        atomic_write_text(lock_path_for(data_path),
                          json.dumps({"pid": pid, "ts": now}, ensure_ascii=False))
    except OSError as exc:
        return {"acquired": False, "conflict": False, "owner_pid": None,
                "lock_path": lock_path_for(data_path),
                "message": f"无法写入运行锁（{exc}），多开检测不可用。"}
    took_over = bool(existing and existing["pid"] != pid)
    return {"acquired": True, "conflict": False, "owner_pid": pid,
            "lock_path": lock_path_for(data_path),
            "message": "已接管过期运行锁（上个窗口可能异常退出）。" if took_over else ""}


def heartbeat_instance_lock(data_path: str, pid: Optional[int] = None,
                            now: Optional[float] = None) -> bool:
    """刷新自己锁的心跳；锁已被别人接管则不抢回，返回 False。"""
    import time as _time
    pid = os.getpid() if pid is None else int(pid)
    now = _time.time() if now is None else float(now)
    existing = _read_lock(data_path)
    if not existing or existing["pid"] != pid:
        return False
    try:
        atomic_write_text(lock_path_for(data_path),
                          json.dumps({"pid": pid, "ts": now}, ensure_ascii=False))
        return True
    except OSError:
        return False


def release_instance_lock(data_path: str, pid: Optional[int] = None) -> bool:
    """退出时释放自己的锁；别人的锁不动。"""
    pid = os.getpid() if pid is None else int(pid)
    existing = _read_lock(data_path)
    if not existing or existing["pid"] != pid:
        return False
    try:
        os.unlink(lock_path_for(data_path))
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 异常日志（第38轮）
LOG_MAX_BYTES = 256 * 1024
LOG_KEEP = 3


def log_path_for(data_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(data_path)), LOG_FILENAME)


def append_error_log(log_path: str, message: str, max_bytes: int = LOG_MAX_BYTES,
                     keep: int = LOG_KEEP, now: Optional[datetime] = None) -> bool:
    """追加一条异常日志并轮换（第38轮）：app.log → app.log.1 → .2 → .3。

    永远不抛异常（日志写不进去不能拖垮收作业），返回是否写成功。
    """
    try:
        now = now or datetime.now()
        line = f"[{now:%Y-%m-%d %H:%M:%S}] " + " | ".join(
            str(message).splitlines()) + "\n"
        keep = max(0, min(10, int(keep)))
        max_bytes = max(1024, int(max_bytes))
        directory = os.path.dirname(os.path.abspath(log_path))
        os.makedirs(directory, exist_ok=True)
        try:
            size = os.path.getsize(log_path)
        except OSError:
            size = 0
        if size + len(line.encode("utf-8")) > max_bytes and size > 0:
            for i in range(keep, 0, -1):
                src = log_path if i == 1 else f"{log_path}.{i - 1}"
                dst = f"{log_path}.{i}"
                try:
                    if os.path.exists(src):
                        os.replace(src, dst)
                except OSError:
                    pass
            if keep == 0:
                try:
                    os.unlink(log_path)
                except OSError:
                    pass
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line)
        return True
    except (OSError, ValueError, TypeError):  # 第84轮收窄：写日志失败不影响主流程
        return False


# ---------------------------------------------------------------- 启动自检（第39轮）
def _dir_writable(directory: str) -> tuple[bool, str]:
    import tempfile
    try:
        os.makedirs(directory, exist_ok=True)
        fd, probe = tempfile.mkstemp(dir=directory, prefix=".probe-")
        os.close(fd)
        os.unlink(probe)
        return True, "可写"
    except OSError as exc:
        return False, f"不可写（{exc}）"


def startup_self_check(data_path: str, cache_dir: Optional[str] = None,
                       min_free_mb: float = 50,
                       known_state_ok: Optional[bool] = None) -> dict:
    """启动自检（第39轮）：开机就查数据/备份/缓存目录可写性、存档可解析、
    磁盘剩余空间，问题在状态栏+日志里报出来，而不是收作业中途才发现存不上。"""
    import shutil
    base = os.path.dirname(os.path.abspath(data_path))
    checks = []
    ok, detail = _dir_writable(base)
    checks.append({"name": "数据目录", "ok": ok, "detail": f"{base} {detail}"})
    if not os.path.exists(data_path):
        checks.append({"name": "数据文件", "ok": True, "detail": "尚不存在（首次使用）"})
    else:
        if known_state_ok is not None:
            # 第64轮：启动读档（load_all_state）刚验证过，不再把整个
            # data.json 读一遍解析（典型档实测自检 20ms 里大半是它）
            valid = bool(known_state_ok)
        else:
            try:
                with open(data_path, "rb") as f:
                    valid = _valid_state_text(_decode_state_bytes(f.read())) is not None
            except (OSError, UnicodeDecodeError):
                valid = False
        backups = list_backups(data_path)
        checks.append({"name": "数据文件", "ok": valid,
                       "detail": "可正常读取" if valid else
                                 f"已损坏，将尝试从 {len(backups)} 份备份恢复"})
    ok, detail = _dir_writable(backup_dir_for(data_path))
    checks.append({"name": "备份目录", "ok": ok, "detail": detail})
    ok, detail = _dir_writable(cache_dir or os.path.join(base, TTS_CACHE_DIRNAME))
    checks.append({"name": "语音缓存目录", "ok": ok, "detail": detail})
    try:
        free_mb = shutil.disk_usage(base).free / (1024 * 1024)
        checks.append({"name": "磁盘剩余", "ok": free_mb >= min_free_mb,
                       "detail": f"剩余 {free_mb:.0f} MB" +
                                 ("" if free_mb >= min_free_mb else "，空间不足请清理")})
    except OSError as exc:
        checks.append({"name": "磁盘剩余", "ok": False, "detail": f"无法检测（{exc}）"})
    problems = [c for c in checks if not c["ok"]]
    summary = ("启动自检通过（" + "、".join(c["name"] for c in checks) + "）"
               if not problems else
               "⚠ 启动自检发现问题：" + "；".join(
                   f"{c['name']}：{c['detail']}" for c in problems))
    return {"ok": not problems, "checks": checks, "summary": summary}


# ---------------------------------------------------------------- 保存合并（第62轮）
class Debouncer:
    """通用防抖/合并（第62轮保存合并、第66轮搜索防抖共用）纯逻辑：连点勾选/打字改科目时，
    此前每次都全量写盘（典型档实测约 20ms/次，50 连点≈1 秒卡顿+50 次落盘）。
    现在请求先合并：停手 delay 秒后写一次，连续操作最长拖 max_delay 秒
    必须落盘（防断电丢太多）；退出/重要操作走 immediate 立即写。
    GUI 用 after(wait_ms) 定时回调，generation 防旧定时器误触发。"""

    def __init__(self, delay: float = 0.8, max_delay: float = 3.0) -> None:
        self.delay = max(0.05, float(delay))
        self.max_delay = max(self.delay, float(max_delay))
        self._first_at = None
        self._deadline = None
        self.generation = 0

    @property
    def pending(self) -> bool:
        return self._deadline is not None

    def request(self, now: float) -> dict:
        """登记一次保存请求，返回 {wait_ms, generation} 供 GUI 设定时器。"""
        if self._first_at is None:
            self._first_at = now
        self._deadline = min(now + self.delay, self._first_at + self.max_delay)
        self.generation += 1
        return {"wait_ms": max(1, round((self._deadline - now) * 1000)),
                "generation": self.generation}

    def due(self, now: float) -> bool:
        return self._deadline is not None and now >= self._deadline

    def remaining_ms(self, now: float) -> int:
        if self._deadline is None:
            return 0
        return max(1, round((self._deadline - now) * 1000))

    def flush(self) -> bool:
        """到期/立即保存时调用：清待写状态，返回此前是否有待写。"""
        had = self.pending
        self._first_at = self._deadline = None
        self.generation += 1
        return had

    def cancel(self) -> None:
        self.flush()


class SaveCoalescer(Debouncer):
    """保存合并写入（第62轮）：停手 0.8s 写一次、连续操作最长拖 3s。"""

    def __init__(self, delay: float = 0.8, max_delay: float = 3.0) -> None:
        super().__init__(delay=delay, max_delay=max_delay)


# ---------------------------------------------------------------- 退出保护（第40轮）
class DirtyTracker:
    """未保存状态脏标记（第40轮）：改动后 mark_dirty，保存成功 mark_saved。

    退出决策：不脏→直接关；脏但退出前保存成功→关；脏且保存失败→必须
    让老师确认才关（此前保存失败也照样关窗，勾选记录静默丢失）。
    """

    def __init__(self) -> None:
        self.dirty = False

    def mark_dirty(self) -> None:
        self.dirty = True

    def mark_saved(self) -> None:
        self.dirty = False

    def exit_decision(self, save_ok: Optional[bool]) -> dict:
        if not self.dirty or save_ok:
            return {"action": "close", "message": ""}
        return {"action": "confirm",
                "message": ("⚠ 数据保存失败，勾选记录只存在内存里。\n"
                            "现在退出将丢失本次记录。\n\n"
                            "建议：先点「取消」回去导出记录/检查磁盘与权限。\n"
                            "仍要退出吗？")}


def _decode_state_bytes(raw: bytes) -> str:
    """存档解码（200K第4轮）：记事本另存的 UTF-8 BOM / GBK(ANSI) 存档此前
    整档判损坏回示例名单；与名单导入同口径 utf-8-sig → gb18030 兜底。"""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


def _read_state_json(path: str) -> object:
    with open(path, "rb") as f:
        return json.loads(_decode_state_bytes(f.read()))


def _valid_state_text(text: str) -> Optional[dict]:
    """校验存档文本是合法存档（dict 且 students 为列表），合法返回 dict。"""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):  # 第84轮收窄：JSON 解析失败
        return None
    if isinstance(data, dict) and isinstance(data.get("students"), list):
        return data
    return None


def restore_backup(path: str, backup_path: Optional[str] = None) -> tuple[bool, str]:
    """从备份恢复（第33轮）：先校验备份合法才覆盖主档，覆盖前给当前档留一份备份。

    backup_path 为空时用最新一份。返回 (是否成功, 说明)，失败时主档原样不动。
    """
    candidates = [backup_path] if backup_path else list_backups(path)
    if not candidates:
        return False, "没有可用的备份（backups 文件夹为空）。"
    for candidate in candidates:
        try:
            with open(candidate, "rb") as f:
                text = _decode_state_bytes(f.read())
        except (OSError, UnicodeDecodeError):
            continue
        if _valid_state_text(text) is None:
            continue
        maybe_backup_state(path, min_interval=0)  # 当前档若合法，先留后路
        try:
            atomic_write_text(path, text)
        except OSError as exc:
            return False, f"恢复失败（写入出错：{exc}），原数据未改动。"
        return True, f"已从备份恢复：{os.path.basename(candidate)}"
    return False, "备份文件已损坏，无法恢复，原数据未改动。"


def load_all_state(path: str) -> dict:
    """一次读档拿全量（第63轮）：名单/场次/设置/历史/多班级/警告。

    此前启动时 load_state+load_history+load_profiles 把同一个 data.json
    读+解析+自愈三遍（典型档实测约 64ms），现在只解析一遍。
    返回 dict 含 file_ok（原文件是否可解析，供启动自检免重读，见第64轮）。"""
    base = {"students": sample_students(), "session": Session(),
            "settings": Settings(), "history": [], "profiles": {},
            "current_class": DEFAULT_CLASS, "warning": None, "file_ok": True}
    if not os.path.exists(path):
        return base
    try:
        data = _read_state_json(path)
        if not isinstance(data, dict):
            raise ValueError("存档顶层不是对象")
        data, repairs = sanitize_state_data(data)  # 第34轮：逐项自愈并报告
        students = [Student.from_dict(d) for d in data["students"]] or sample_students()
        return {"students": students,
                "session": Session.from_dict(data.get("session")),
                "settings": Settings.from_dict(data.get("settings")),
                "history": data.get("history", []),
                "profiles": data.get("profiles", {}),
                "current_class": data.get("current_class", DEFAULT_CLASS),
                "warning": ("数据已自动修复：" + "；".join(repairs) + "。") if repairs else None,
                "file_ok": True}
    except Exception as exc:  # 损坏容错：第33轮先从备份救真实名单，而不是直接回示例
        ok, msg = restore_backup(path)
        if ok:
            try:
                data = _read_state_json(path)
                data, _ = sanitize_state_data(data if isinstance(data, dict) else {})
                students = [Student.from_dict(d) for d in data.get("students", [])] \
                    or sample_students()
                return {"students": students,
                        "session": Session.from_dict(data.get("session")),
                        "settings": Settings.from_dict(data.get("settings")),
                        "history": data.get("history", []),
                        "profiles": data.get("profiles", {}),
                        "current_class": data.get("current_class", DEFAULT_CLASS),
                        "warning": f"数据文件损坏（{exc}），{msg}。",
                        "file_ok": False}
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pass  # 第84轮收窄：备份也坏就走示例名单兜底
        return {**base, "file_ok": False,
                "warning": f"数据文件损坏（{exc}），已恢复示例名单。原文件：{path}"}


def load_state(path: str) -> tuple[list[Student], Session, Settings, Optional[str]]:
    """返回 (名单, 场次, 设置, 警告)。文件不存在→示例名单；损坏→先试备份恢复，
    无可用备份→示例名单+警告，不崩溃。（第63轮起内部走 load_all_state 单次解析）"""
    loaded = load_all_state(path)
    return loaded["students"], loaded["session"], loaded["settings"], loaded["warning"]


def load_history(path: str) -> list:
    """读历史场次（第11轮）。旧 data.json 无 history 字段/文件损坏 → 空列表，不崩。"""
    try:
        data = _read_state_json(path)
        return sanitize_state_data(data)[0].get("history", [])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []  # 第84轮收窄


def load_profiles(path: str) -> tuple[dict, str]:
    """读多班级存档（第14轮）。旧 data.json 无此字段 → ({}, 默认班级)，不崩。"""
    try:
        data = _read_state_json(path)
        clean, _ = sanitize_state_data(data)
        return clean.get("profiles", {}), clean.get("current_class", DEFAULT_CLASS)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}, DEFAULT_CLASS  # 第84轮收窄


# ---------------------------------------------------------------- 警示屏逻辑（第41-44轮）
ALERT_BRIGHT = "#e60000"
ALERT_DARK = "#7a0000"
ALERT_CELEBRATION_BG = "#0a7d2c"
ALERT_NEUTRAL_BG = "#444444"


def flash_schedule(hz, enabled: bool = True, elapsed_ms: Optional[float] = None,
                   flash_on: bool = True) -> dict:
    """闪烁节律（第41轮）：频率→周期/亮暗时长/当前颜色，纯计算。

    光敏安全：频率先经 clamp_flash_hz 夹到 ≤2Hz，半周期因此 ≥250ms，
    任何设置（含手改存档的 99Hz）都突破不了上限。占空比 50%。
    给 elapsed_ms 时按绝对时间算相位（定时器迟到也不累积漂移）；
    不给则按 flash_on 布尔。静态模式（enabled=False）恒亮红、无定时。
    """
    hz = clamp_flash_hz(hz)
    period_ms = int(round(1000.0 / hz))
    bright_ms = period_ms // 2
    dark_ms = period_ms - bright_ms
    if not enabled:
        return {"hz": hz, "enabled": False, "period_ms": period_ms,
                "bright_ms": bright_ms, "dark_ms": dark_ms,
                "interval_ms": None, "is_bright": True, "color": ALERT_BRIGHT}
    if elapsed_ms is not None:
        try:
            elapsed = max(0.0, float(elapsed_ms))
        except (TypeError, ValueError):
            elapsed = 0.0
        phase = elapsed % period_ms
        is_bright = phase < bright_ms
        # 距下一次翻转还有多久（至少 30ms，防定时器忙等）
        interval = int(max(30, (bright_ms - phase) if is_bright else (period_ms - phase)))
    else:
        is_bright = bool(flash_on)
        interval = bright_ms if is_bright else dark_ms
    return {"hz": hz, "enabled": True, "period_ms": period_ms,
            "bright_ms": bright_ms, "dark_ms": dark_ms,
            "interval_ms": max(250, interval) if elapsed_ms is None else interval,
            "is_bright": is_bright,
            "color": ALERT_BRIGHT if is_bright else ALERT_DARK}


def alert_layout(count: int, screen_w: int = 1920, screen_h: int = 1080) -> dict:
    """警示屏未交名单布局（第42轮）：按人数与屏幕尺寸算列数/字号/分页。

    此前固定 6 列 18 号字：50 人未交=9 行，1366×768 教室投影直接溢出屏幕
    底下的人点不到。现在：列数随屏宽、字号随人数缩小，实在放不下就分页
    轮播（每页容量按最小可读字号算），保证每页都完整落在屏幕内。
    """
    count = max(0, int(count))
    screen_w = max(640, int(screen_w or 1920))
    screen_h = max(480, int(screen_h or 1080))
    title_font = 48 if screen_w >= 1600 else (40 if screen_w >= 1200 else 32)
    count_font = 36 if screen_w >= 1600 else (30 if screen_w >= 1200 else 24)
    # 标题+人数+退出按钮约占 300px（小屏按比例缩）
    reserved_h = 300 if screen_h >= 900 else 240
    avail_w = screen_w - 80
    avail_h = max(200, screen_h - reserved_h)
    cols = max(3, min(8, avail_w // 190))
    # 字号档位：人少字大（后排可读），人多缩小但不低于 14
    if count <= 12:
        font = 26
    elif count <= 24:
        font = 21
    elif count <= 40:
        font = 18
    elif count <= 60:
        font = 16
    else:
        font = 14
    cell_h = font * 3 + 18  # 姓名+组别两行 + 内边距
    rows_fit = max(1, avail_h // cell_h)
    # 若当前字号放不下且还能缩，先缩字号再分页
    while font > 14 and count > cols * rows_fit:
        font -= 2
        cell_h = font * 3 + 18
        rows_fit = max(1, avail_h // cell_h)
    per_page = max(1, cols * rows_fit)
    pages = max(1, -(-count // per_page)) if count else 1
    return {"count": count, "cols": cols, "rows_per_page": rows_fit,
            "per_page": per_page, "pages": pages, "font_size": font,
            "title_font": title_font, "count_font": count_font,
            "cell_h": cell_h}


def alert_page_range(count: int, page: int, per_page: int) -> tuple[int, int, int, int]:
    """分页范围（第42轮）：返回 (start, end, 夹取后的page, 总页数)。
    名单变少（点名勾掉）时页码自动夹回有效范围，不显示空白页。"""
    count = max(0, int(count))
    per_page = max(1, int(per_page))
    pages = max(1, -(-count // per_page)) if count else 1
    page = max(0, min(pages - 1, int(page)))
    start = page * per_page
    return start, min(count, start + per_page), page, pages


class AlertPager:
    """警示屏分页轮播状态机（第42轮）：多页时每 interval 秒翻一页循环，
    单页不翻；名单变化 set_count 夹页码。假时钟可测。"""

    def __init__(self, count: int = 0, per_page: int = 30, interval: float = 6.0) -> None:
        self.per_page = max(1, int(per_page))
        self.interval = max(2.0, float(interval))
        self.page = 0
        self._last_flip: Optional[float] = None
        self.set_count(count)

    def set_count(self, count: int) -> None:
        _, _, self.page, self.pages = alert_page_range(count, self.page, self.per_page)
        self.count = max(0, int(count))

    def tick(self, now: float) -> bool:
        """到翻页时间返回 True 并翻页；单页恒 False。"""
        if self.pages <= 1:
            self._last_flip = now
            return False
        if self._last_flip is None:
            self._last_flip = now
            return False
        if now - self._last_flip >= self.interval:
            self.page = (self.page + 1) % self.pages
            self._last_flip = now
            return True
        return False


def alert_timeout_state(opened_at: float, now: float, pending: int,
                        celebration_since: Optional[float] = None,
                        celebration_seconds: float = 8.0,
                        long_open_seconds: float = 300.0) -> dict:
    """警示屏超时逻辑（第43轮）：交齐庆祝屏 8 秒自动关闭（不用老师走回
    讲台按 Esc）；还有未交时绝不强关（催交中途消失更糟），只在开太久
    （默认 5 分钟）时给一行提醒文案。"""
    if pending <= 0 and celebration_since is not None:
        remaining = celebration_seconds - max(0.0, now - celebration_since)
        if remaining <= 0:
            return {"action": "close", "hint": "", "remaining": 0}
        return {"action": "countdown",
                "hint": f"{int(remaining) + (1 if remaining % 1 else 0)} 秒后自动退出（Esc 立即退出）",
                "remaining": remaining}
    elapsed = max(0.0, now - opened_at) if opened_at is not None else 0.0
    if pending > 0 and elapsed >= long_open_seconds:
        return {"action": "hint",
                "hint": f"警示屏已显示 {int(elapsed // 60)} 分钟，按 Esc 可退出",
                "remaining": None}
    return {"action": "none", "hint": "", "remaining": None}


def alert_view_state(students: Iterable[Student], flash_on: bool = True,
                     flash_enabled: bool = True, flash_hz: float = FLASH_HZ_DEFAULT) -> dict:
    """警示屏视图状态机（第44轮）：名单实时变化时决定显示什么。

    此前未交=0 一律「全部交齐」：空名单、全员请假也误报交齐（第30轮
    修了统计区与一键开始，警示屏漏了）。现在四模式：empty/all_excused
    中性灰不闪、celebration 真交齐绿、alert 红闪。should_flash 供 GUI
    决定是否启动/停止闪烁定时器。
    """
    students = list(students)
    state = stats_state(students)
    pending = pending_students(students)
    if state["code"] == "empty":
        return {"mode": "empty", "pending": 0, "headline": "名单为空",
                "subline": "请先导入名单", "bg": ALERT_NEUTRAL_BG,
                "should_flash": False, "names": []}
    if state["code"] == "all_excused":
        return {"mode": "all_excused", "pending": 0, "headline": "全员请假/免交",
                "subline": "本次无需收作业", "bg": ALERT_NEUTRAL_BG,
                "should_flash": False, "names": []}
    if not pending:
        return {"mode": "celebration", "pending": 0, "headline": "🎉 全部交齐！",
                "subline": "", "bg": ALERT_CELEBRATION_BG,
                "should_flash": False, "names": []}
    sched = flash_schedule(flash_hz, enabled=flash_enabled, flash_on=flash_on)
    return {"mode": "alert", "pending": len(pending), "headline": f"⚠ {ALERT_TEXT}",
            "subline": f"未交 {len(pending)} 人（点姓名即可勾掉）",
            "bg": sched["color"], "should_flash": bool(flash_enabled),
            "names": [s.name for s in pending]}


def number_to_chinese(n: int) -> str:
    """整数转中文读法（第46轮）：0..9999，播报人数/组号用。
    12→十二、20→二十、101→一百零一、110→一百一十。超范围原样数字。"""
    # 200K第6轮：布尔/None/NaN/非整数浮点此前念出 True/None/nan 或截断，
    # 脏值回空串由播报层兜底；12.0/"12" 仍正常读
    if isinstance(n, bool) or n is None:
        return ""
    if isinstance(n, float):
        if n != n or n in (float("inf"), float("-inf")) or not n.is_integer():
            return ""
        n = int(n)
    try:
        n = int(n)
    except (TypeError, ValueError, OverflowError):
        return ""
    if n < 0 or n > 9999:
        return str(n)
    if n == 0:
        return "零"
    digits = "零一二三四五六七八九"
    units = ["", "十", "百", "千"]
    text = ""
    zero_pending = False
    s = str(n)
    for i, ch in enumerate(s):
        d = int(ch)
        unit = units[len(s) - 1 - i]
        if d == 0:
            zero_pending = True
            continue
        if zero_pending and text:
            text += "零"
        zero_pending = False
        # 十位是 1 且是最高位：十/十二，不念一十
        if not (d == 1 and unit == "十" and i == 0):
            text += digits[d]
        text += unit
    return text


# ---------------------------------------------------------------- 界面体验（第71-80轮）
_NAMED_COLORS = {"white": (255, 255, 255), "black": (0, 0, 0),
                 "yellow": (255, 255, 0), "red": (255, 0, 0)}


def parse_hex_color(color) -> tuple[int, int, int]:
    """解析 #rgb/#rrggbb/常用英文色名（第71轮）；非法抛 ValueError。"""
    text = str(color or "").strip().lower()
    if text in _NAMED_COLORS:
        return _NAMED_COLORS[text]
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3 and all(c in "0123456789abcdef" for c in text):
        text = "".join(c * 2 for c in text)
    if len(text) != 6 or any(c not in "0123456789abcdef" for c in text):
        raise ValueError(f"无法解析颜色: {color!r}")
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def relative_luminance(color) -> float:
    """WCAG 2.x 相对亮度（第71轮）：sRGB 分量线性化后加权。"""
    def linear(channel: int) -> float:
        value = channel / 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    r, g, b = (linear(c) for c in parse_hex_color(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(foreground, background) -> float:
    """WCAG 对比度 1..21（第71轮），与前景/背景顺序无关。"""
    lum_a, lum_b = relative_luminance(foreground), relative_luminance(background)
    lighter, darker = max(lum_a, lum_b), min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def best_text_color(background, candidates=("#000000", "#ffffff")) -> str:
    """在候选文字色里选与底色对比度最高者（第71轮）。"""
    return max(candidates, key=lambda c: contrast_ratio(c, background))


def audit_color_pairs(pairs: Iterable[dict]) -> list[dict]:
    """批量审计配色（第71轮）：每项 {name,fg,bg,min_ratio?}，
    返回逐项 {name,ratio,min_ratio,ok}，供测试守住投影可读下限。"""
    result = []
    for pair in pairs:
        minimum = float(pair.get("min_ratio", 4.5))
        ratio = contrast_ratio(pair["fg"], pair["bg"])
        result.append({"name": pair.get("name", ""), "fg": pair["fg"],
                       "bg": pair["bg"], "ratio": round(ratio, 2),
                       "min_ratio": minimum, "ok": ratio >= minimum})
    return result


# 状态按钮配色从 app 散落常量收进 core（第71轮）：fg 一律深色字，
# 四种浅底与黑字对比度都远超 WCAG AA 正文 4.5:1，投影泛白也读得清。
STATUS_COLORS = {
    STATUS_PENDING: {"bg": "#ffd7d7", "fg": "#5c0000"},
    STATUS_SUBMITTED: {"bg": "#d7f5d7", "fg": "#064d1a"},
    STATUS_LATE: {"bg": "#ffe0b2", "fg": "#5f3600"},
    STATUS_EXCUSED: {"bg": "#e8e8e8", "fg": "#333333"},
}
ACTION_COLORS = {
    "start": {"bg": "#0a7d2c", "fg": "#ffffff"},
    "alert": {"bg": "#c40000", "fg": "#ffffff"},
    "speak": {"bg": "#0057d4", "fg": "#ffffff"},
}
# 倒计时文字在白底上（第71轮把 warning 从 #d46a00 加深到过 AA 的 #a34d00）
COUNTDOWN_COLORS = {"normal": "#0a7d2c", "warning": "#a34d00",
                    "urgent": "#b00000", "overdue": "#b00000"}


def ui_color_pairs() -> list[dict]:
    """全界面关键配色清单（第71轮）：状态/主按钮/倒计时/警示屏。
    警示大标题与人数是粗体大字，WCAG 大字下限 3:1；其余正文 4.5:1。"""
    pairs = [{"name": f"状态-{STATUS_LABELS[s]}", **c}
             for s, c in STATUS_COLORS.items()]
    pairs += [{"name": f"主按钮-{k}", **c} for k, c in ACTION_COLORS.items()]
    pairs += [{"name": f"倒计时-{k}", "fg": c, "bg": "#ffffff"}
              for k, c in COUNTDOWN_COLORS.items()]
    pairs += [
        {"name": "警示标题-亮红", "fg": "#ffffff", "bg": ALERT_BRIGHT, "min_ratio": 3.0},
        {"name": "警示标题-深红", "fg": "#ffffff", "bg": ALERT_DARK, "min_ratio": 3.0},
        {"name": "警示人数-亮红", "fg": "#ffff00", "bg": ALERT_BRIGHT, "min_ratio": 3.0},
        {"name": "警示人数-深红", "fg": "#ffff00", "bg": ALERT_DARK, "min_ratio": 3.0},
        {"name": "警示姓名按钮", "fg": "#b00000", "bg": "#ffffff"},
        {"name": "庆祝屏", "fg": "#ffffff", "bg": ALERT_CELEBRATION_BG, "min_ratio": 3.0},
        {"name": "中性屏", "fg": "#ffffff", "bg": ALERT_NEUTRAL_BG, "min_ratio": 3.0},
    ]
    return pairs


def roster_layout(available_width, count: int = 50) -> dict:
    """名单区字号/列数自适应（第72轮）：按名单区实际宽度算。

    此前固定 4 列 11 号字：窗口缩到最小 900 宽时名单区只剩约 560px，
    第 4 列被画布裁掉点不到；大屏投影又字太小。现在宽→字大列多，
    窄→字小列少，且保证 cols×cell_width 不超过可用宽度（放不下 2 列
    时退到 1 列也不裁切）。人数少字再放大一档，人多缩小一档。
    cell_width 按 Tk 按钮文本宽度估算：按钮字符宽×字号像素 + 删除钮
    与内边距，是保守估算，真实像素以 Windows 渲染为准（未真机验证）。
    """
    try:
        width = int(float(available_width))
    except (TypeError, ValueError):
        width = 760
    width = max(240, width)
    try:
        count = max(0, int(count))
    except (TypeError, ValueError):
        count = 50
    if width >= 1500:
        font = 14
    elif width >= 1150:
        font = 13
    elif width >= 850:
        font = 12
    elif width >= 600:
        font = 11
    else:
        font = 10
    if 0 < count <= 24:
        font = min(14, font + 1)
    elif count > 120:
        font = max(10, font - 1)
    button_chars = 16 if font <= 11 else (15 if font == 12 else 14)
    cell_width = button_chars * font + 48  # 删除钮约36 + 单元格内边距12
    cols = max(1, min(7, width // cell_width))
    return {"cols": cols, "font_size": font, "button_chars": button_chars,
            "cell_width": cell_width, "available_width": width,
            "signature": (cols, font, button_chars)}


_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$")


def parse_window_geometry(text: object) -> Optional[dict]:
    """解析 Tk geometry「宽x高+X+Y」（第73轮），X/Y 可为负（副屏在左侧）。
    非法/尺寸为 0 返回 None。"""
    match = _GEOMETRY_RE.match(str(text or "").strip())
    if not match:
        return None
    width, height, x, y = (int(g) for g in match.groups())
    if width <= 0 or height <= 0:
        return None
    return {"width": width, "height": height, "x": x, "y": y}


def format_window_geometry(width, height, x, y) -> str:
    return f"{int(width)}x{int(height)}{int(x):+d}{int(y):+d}"


def normalize_window_geometry(text) -> str:
    """存档里的窗口位置清洗（第73轮）：合法规范化，非法回空串用默认。"""
    parsed = parse_window_geometry(text)
    if parsed is None:
        return ""
    return format_window_geometry(parsed["width"], parsed["height"],
                                  parsed["x"], parsed["y"])


def clamp_window_geometry(text, screens=((0, 0, 1920, 1080),),
                          min_width: int = 900, min_height: int = 600,
                          default_size=(1080, 720)) -> dict:
    """窗口位置越界修正（第73轮）：记住上次位置，但防窗口丢在屏幕外。

    教室常见坑：在办公室副屏/投影上关的程序，换到教室单屏打开，
    记住的坐标在屏幕外，窗口「消失」。规则：与任一屏幕交集足够
    （标题栏可达：横向重叠≥200px 且顶部在屏内）就保留原位（含负坐标
    副屏）；交集太小/完全在外则居中回主屏；尺寸夹到 [最小, 主屏]。
    screens 为 (x,y,w,h) 列表，第一块为主屏。返回含 geometry 字符串
    与是否修正过（moved/resized）供提示与测试。
    """
    screens = [tuple(int(v) for v in s) for s in screens
               if len(s) == 4 and s[2] > 0 and s[3] > 0] or [(0, 0, 1920, 1080)]
    primary = screens[0]
    parsed = parse_window_geometry(text)
    if parsed is None:
        width = min(default_size[0], primary[2])
        height = min(default_size[1], primary[3])
        x = primary[0] + max(0, (primary[2] - width) // 2)
        y = primary[1] + max(0, (primary[3] - height) // 2)
        return {"geometry": format_window_geometry(width, height, x, y),
                "width": width, "height": height, "x": x, "y": y,
                "moved": True, "resized": True, "reason": "无记录，默认居中"}
    width = max(min(min_width, primary[2]), min(parsed["width"], max(s[2] for s in screens)))
    height = max(min(min_height, primary[3]), min(parsed["height"], max(s[3] for s in screens)))
    x, y = parsed["x"], parsed["y"]
    resized = (width, height) != (parsed["width"], parsed["height"])

    def overlap(screen) -> tuple[int, int]:
        ox = max(0, min(x + width, screen[0] + screen[2]) - max(x, screen[0]))
        oy = max(0, min(y + height, screen[1] + screen[3]) - max(y, screen[1]))
        return ox, oy

    # 标题栏可达判定：某块屏上横向重叠够宽、窗口顶部落在屏内
    reachable = any(overlap(s)[0] >= min(200, width)
                    and s[1] - 10 <= y < s[1] + s[3] - 40 for s in screens)
    if reachable:
        return {"geometry": format_window_geometry(width, height, x, y),
                "width": width, "height": height, "x": x, "y": y,
                "moved": False, "resized": resized, "reason": "原位置可见，保留"}
    width = min(width, primary[2])
    height = min(height, primary[3])
    x = primary[0] + max(0, (primary[2] - width) // 2)
    y = primary[1] + max(0, (primary[3] - height) // 2)
    return {"geometry": format_window_geometry(width, height, x, y),
            "width": width, "height": height, "x": x, "y": y,
            "moved": True, "resized": resized,
            "reason": "原位置在屏幕外（副屏/投影已断开？），已移回主屏"}


THEME_NORMAL = "normal"
THEME_HIGH_CONTRAST = "high_contrast"
THEME_LABELS = {THEME_NORMAL: "普通", THEME_HIGH_CONTRAST: "高对比（投影泛白/视力弱）"}
# 主题配色（第74轮）：普通主题沿用第71轮配色；高对比主题状态/主按钮/
# 倒计时全部冲 WCAG AAA 正文 7:1，教室投影泛白、后排也分得清状态。
THEMES = {
    THEME_NORMAL: {
        "status": STATUS_COLORS, "action": ACTION_COLORS,
        "countdown": COUNTDOWN_COLORS,
        "surface": "#ffffff", "text": "#222222",
        "pending_bg": "#ffffff", "pending_fg": "#222222",
    },
    THEME_HIGH_CONTRAST: {
        "status": {
            STATUS_PENDING: {"bg": "#ffc9c9", "fg": "#5c0000"},
            STATUS_SUBMITTED: {"bg": "#bff0bf", "fg": "#003d12"},
            STATUS_LATE: {"bg": "#ffd9a0", "fg": "#4d2c00"},
            STATUS_EXCUSED: {"bg": "#ffffff", "fg": "#000000"},
        },
        "action": {
            "start": {"bg": "#005c1f", "fg": "#ffffff"},
            "alert": {"bg": "#a80000", "fg": "#ffffff"},
            "speak": {"bg": "#003d99", "fg": "#ffffff"},
        },
        "countdown": {"normal": "#005c1f", "warning": "#7a3c00",
                      "urgent": "#8f0000", "overdue": "#8f0000"},
        "surface": "#ffffff", "text": "#000000",
        "pending_bg": "#ffffcc", "pending_fg": "#000000",
    },
}


def normalize_theme(value) -> str:
    """主题名清洗（第74轮）：只认 normal/high_contrast，其余回普通。"""
    return value if value in THEMES else THEME_NORMAL


def theme_palette(name) -> dict:
    """取主题配色深拷贝（第74轮）：调用方改动不污染全局主题表。"""
    import copy
    return copy.deepcopy(THEMES[normalize_theme(name)])


def theme_color_pairs(name) -> list[dict]:
    """某主题的正文级配色清单（第74轮），供对比度审计。"""
    palette = THEMES[normalize_theme(name)]
    pairs = [{"name": f"状态-{STATUS_LABELS[s]}", **c}
             for s, c in palette["status"].items()]
    pairs += [{"name": f"主按钮-{k}", **c} for k, c in palette["action"].items()]
    pairs += [{"name": f"倒计时-{k}", "fg": c, "bg": palette["surface"]}
              for k, c in palette["countdown"].items()]
    pairs.append({"name": "统计文字", "fg": palette["text"], "bg": palette["surface"]})
    pairs.append({"name": "未交名单", "fg": palette["pending_fg"],
                  "bg": palette["pending_bg"]})
    return pairs


STATUS_INFO = 0
STATUS_IMPORTANT = 2


class StatusMessageQueue:
    """状态栏消息队列（第75轮）：重要消息不被普通提示刷掉。

    此前状态栏谁最后写谁显示：保存失败/自检警告刚出现，下一次点名
    的普通提示就把它冲没了，老师根本没看见。现在按优先级排队：
    重要消息（保存异常/自检/多开）显示期间普通消息排队等候，重要
    消息过期后才轮到（排队时间不计入普通消息寿命）；同优先级最新
    一条优先；每条带 TTL 过期自动清除，状态栏不留陈年提示。
    假时钟可测（now 由调用方传入）。
    """

    DEFAULT_TTL = {STATUS_INFO: 12.0, STATUS_IMPORTANT: 30.0}

    def __init__(self) -> None:
        self._entries: list[dict] = []
        self._seq = 0

    def _purge(self, now: float) -> None:
        self._entries = [e for e in self._entries if e["expires_at"] > now]

    def push(self, text, now: float, priority: int = STATUS_INFO,
             ttl: Optional[float] = None) -> str:
        text = str(text or "").strip()
        if not text:
            return self.current(now)
        priority = STATUS_IMPORTANT if priority >= STATUS_IMPORTANT else STATUS_INFO
        if ttl is None:
            ttl = self.DEFAULT_TTL[priority]
        ttl = max(1.0, float(ttl))
        self._purge(now)
        # 同文案重复推送只续命不堆叠（连点撤销不刷屏）
        self._entries = [e for e in self._entries if e["text"] != text]
        # 被更高优先级挡住时，寿命从挡路者过期后起算，排队不白等
        blockers = [e["expires_at"] for e in self._entries
                    if e["priority"] > priority]
        start = max([now] + blockers)
        self._seq += 1
        self._entries.append({"text": text, "priority": priority,
                              "expires_at": start + ttl, "seq": self._seq})
        return self.current(now)

    def current(self, now: float) -> str:
        self._purge(now)
        if not self._entries:
            return ""
        best = max(self._entries, key=lambda e: (e["priority"], e["seq"]))
        return best["text"]

    def pending_count(self, now: float) -> int:
        self._purge(now)
        return len(self._entries)

    def clear(self) -> None:
        self._entries.clear()


def action_availability(students: Iterable[Student], history_count: int = 0,
                        can_undo: bool = False, can_redo: bool = False) -> dict:
    """按钮可用状态逻辑（第76轮）：无意义的操作直接禁用，防误点空操作。

    此前全部交齐后「复制未交名单/只导出未交/点名模式」照样可点，
    点了要么复制一句「全部交齐」要么弹空窗口，老师以为程序坏了。
    返回 {动作: {enabled, reason}}，reason 供状态栏/测试说明禁用原因。
    历史场次按钮恒可用（点开有空状态引导，见第79轮）。
    """
    students = list(students)
    state = stats_state(students)
    total = len(students)
    pending = state["pending"] if "pending" in state else len(pending_students(students))
    has_pending = pending > 0
    has_roster = total > 0

    def entry(enabled: bool, reason: str = "") -> dict:
        return {"enabled": bool(enabled), "reason": "" if enabled else reason}

    no_roster = "名单为空，请先导入名单"
    no_pending = ("全员请假/免交，无需催交" if state["code"] == "all_excused"
                  else "已全部交齐，无未交可催")
    return {
        "start": entry(has_roster, no_roster),
        "alert": entry(has_pending, no_roster if not has_roster else no_pending),
        "speak": entry(has_roster, no_roster),
        "export": entry(has_roster, no_roster),
        "export_pending": entry(has_pending, no_roster if not has_roster else no_pending),
        "export_xlsx": entry(has_roster, no_roster),
        "export_by_group": entry(has_roster, no_roster),
        "copy_pending": entry(has_pending, no_roster if not has_roster else no_pending),
        "copy_compact": entry(has_pending, no_roster if not has_roster else no_pending),
        "copy_leader": entry(has_roster, no_roster),
        "pending_image": entry(has_pending, no_roster if not has_roster else no_pending),
        "roll_call": entry(has_pending, no_roster if not has_roster else no_pending),
        "history": entry(True),
        "undo": entry(can_undo, "没有可撤销的操作"),
        "redo": entry(can_redo, "没有可重做的操作"),
        "group_submit": entry(has_roster, no_roster),
        "group_pending": entry(has_roster, no_roster),
        "select_all": entry(has_roster, no_roster),
        "select_none": entry(has_roster, no_roster),
        "new_session": entry(has_roster, no_roster),
    }


def touch_target_layout(font_size=11, scale: float = 1.0,
                        min_target_px: int = 48) -> dict:
    """触控目标尺寸计算（第77轮）：教室触屏白板上手指点得准。

    参照 WCAG 2.5.8/平台规范最小触控目标约 44-48px。此前名单删除钮
    只有 2 字符宽约 30px，挨着姓名按钮，手指一偏就误删。按字号估算
    两行姓名按钮与单行删除钮的像素尺寸，算出需要补的 ipady/ipadx，
    保证估算高/宽都 ≥ min_target_px。scale 为显示缩放（125%=1.25）。
    像素为估算口径（Tk 实际渲染随字体/DPI 变），未真机验证。
    """
    try:
        font = float(font_size)
    except (TypeError, ValueError):
        font = 11.0
    font = max(9.0, min(20.0, font))
    try:
        scale = float(scale)
    except (TypeError, ValueError):
        scale = 1.0
    if scale != scale or scale in (float("inf"), float("-inf")):
        scale = 1.0
    scale = max(0.75, min(2.5, scale))
    target = max(40, int(min_target_px))
    # 字号(pt)→像素约 ×96/72，行高再 ×1.2；按钮边框/内边距约 8px
    line_px = font * (96 / 72) * 1.2 * scale
    name_text_px = 2 * line_px + 8
    import math
    button_ipady = max(2, math.ceil(max(0.0, target - name_text_px) / 2))
    name_height_px = name_text_px + 2 * button_ipady
    # 删除钮：单字宽约字号像素，width 字符数 + ipadx 补到目标宽
    char_px = font * (96 / 72) * 0.75 * scale
    delete_chars = 3
    delete_base_px = delete_chars * char_px + 8
    delete_ipadx = max(2, math.ceil(max(0.0, target - delete_base_px) / 2))
    delete_width_px = delete_base_px + 2 * delete_ipadx
    # 删除钮高度与姓名钮对齐（pack fill=y 时由姓名钮撑高），单独估算也达标
    delete_ipady = max(button_ipady,
                       math.ceil(max(0.0, target - (line_px + 8)) / 2))
    return {"font_size": font, "scale": scale, "min_target_px": target,
            "button_ipady": int(button_ipady),
            "name_height_px": round(name_height_px, 1),
            "delete_chars": delete_chars, "delete_ipadx": int(delete_ipadx),
            "delete_ipady": int(delete_ipady),
            "delete_width_px": round(delete_width_px, 1),
            "cell_pady": 4}


_PROGRESS_COLORS = {
    THEME_NORMAL: {"empty": "#9e9e9e", "low": "#c40000", "mid": "#d46a00",
                   "high": "#0057d4", "done": "#0a7d2c", "trough": "#e8e8e8"},
    THEME_HIGH_CONTRAST: {"empty": "#595959", "low": "#a80000", "mid": "#8a4b00",
                          "high": "#003d99", "done": "#005c1f", "trough": "#ffffff"},
}


def progress_appearance(rate_percent, total: int = 0, pending: int = 0,
                        theme: str = THEME_NORMAL) -> dict:
    """进度条外观逻辑（第78轮）：颜色随完成率分档，远看就知道收得咋样。

    <50% 红（刚开始催）、50-79% 橙、80-99% 蓝（快了）、100% 绿；
    空名单灰且不误报 100%。rate 做 NaN/越界夹取。返回
    {band,color,trough,percent,label}，GUI 只负责画。
    """
    import math
    try:
        percent = float(rate_percent)
    except (TypeError, ValueError):
        percent = 0.0
    if math.isnan(percent):
        percent = 0.0
    percent = max(0.0, min(100.0, percent))
    colors = _PROGRESS_COLORS[normalize_theme(theme)]
    if not total:
        band, label = "empty", "暂无名单"
        percent = 0.0
    elif percent >= 100:
        band, label = "done", "全部交齐 🎉"
    elif percent >= 80:
        band, label = "high", f"快交齐了，还差 {pending} 人"
    elif percent >= 50:
        band, label = "mid", f"过半了，还有 {pending} 人未交"
    else:
        band, label = "low", f"刚开始，还有 {pending} 人未交"
    return {"band": band, "color": colors[band], "trough": colors["trough"],
            "percent": round(percent, 1), "label": label}


_EMPTY_STATES = {
    "roster": ("名单是空的", "还没有学生，先把班级名单导进来。",
               "点上方「导入名单」（txt/csv），或「添加学生」手动加，或「恢复示例名单」先演练。"),
    "search": ("没找到符合的学生", "搜索条件可能太严，或姓名/学号写错了。",
               "清空搜索框，或去掉一个关键词再试（多关键词是「全部满足」）。"),
    "only_pending_done": ("没有未交的学生 🎉", "当前筛选下无人未交。",
                          "取消勾选「只看未交」可看全名单。"),
    "no_pending": ("全部交齐 🎉", "没有未交名单。",
                   "可点「新建场次」开始下一份作业，本场会自动存入历史。"),
    "all_excused": ("全员请假/免交", "本次无需收作业。",
                    "可点「新建场次」开始下一份作业。"),
    "history": ("暂无历史场次", "还没有存档过的收作业记录。",
                "收完一轮后点「新建场次」，本场会自动存入历史，这里就能看对比与排行。"),
}


def empty_state(kind: str) -> dict:
    """空状态文案（第79轮）：标题+说明+下一步动作，不留空白让人猜。
    未知 kind 回退名单空状态。text 为三行合并版供文本框直接显示。"""
    title, detail, action = _EMPTY_STATES.get(kind, _EMPTY_STATES["roster"])
    return {"kind": kind if kind in _EMPTY_STATES else "roster",
            "title": title, "detail": detail, "action": action,
            "text": f"{title}\n{detail}\n👉 {action}"}


def roster_empty_kind(students: Iterable[Student], query: str = "",
                      only_pending: bool = False) -> Optional[str]:
    """名单区该显示哪种空状态（第79轮）：有可见学生返回 None。
    区分真空名单/搜不到/只看未交但已交齐——此前三者都是一片空白，
    老师分不清是名单丢了还是交齐了。"""
    students = list(students)
    if filter_students(students, query, only_pending):
        return None
    if not students:
        return "roster"
    if only_pending and not pending_students(students):
        return "only_pending_done"
    return "search"


# ---------------------------------------------------------------- 无界面自检（第82轮）
def run_self_test() -> tuple[bool, list[str]]:
    """打包后 exe 无界面自检（第82轮）：不启动 GUI、不联网、不碰真实 data.json，
    在临时目录跑核心逻辑冒烟，返回 (全部通过?, 逐项报告行)。
    用途：Windows 打包后 `科代表收作业助手.exe --self-test` 看退出码 0/1，
    验证 PyInstaller 把 core/依赖打全了（此前只能双击开窗肉眼看）。"""
    import tempfile
    checks: list[tuple[str, bool]] = []

    def check(name: str, fn) -> None:
        try:
            checks.append((name, bool(fn())))
        except Exception:  # 自检本身绝不能崩，单项失败记 FAIL 继续
            checks.append((name, False))

    students = sample_students()
    check("示例名单50人", lambda: len(students) == 50)
    check("统计一致性", lambda: compute_stats(students)["total"] == 50)
    check("默认播报文案", lambda: DEFAULT_TTS_TEXT == "请各组长组织上收作业")
    check("闪烁频率上限2Hz", lambda: clamp_flash_hz(99) == FLASH_HZ_MAX == 2.0)
    check("名单解析", lambda: len(parse_roster_text("张三\n李四\n")[0]) == 2)
    check("快捷键映射", lambda: shortcut_action("F5") is not None)
    check("配色对比度审计", lambda: all(p["ok"] for p in audit_color_pairs(ui_color_pairs())))

    def _roundtrip() -> bool:
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, DATA_FILENAME)
            save_state(path, students, Session(), Settings())
            loaded = load_all_state(path)
            csv_path = os.path.join(td, "export.csv")
            write_csv(csv_path, students, Session())
            with open(csv_path, "rb") as f:
                bom = f.read(3) == b"\xef\xbb\xbf"
            return len(loaded["students"]) == 50 and bom
    check("存档往返+CSV导出BOM", _roundtrip)

    def _e2e() -> bool:
        # 第92轮：端到端冒烟（导入→勾选→统计→催交文案→导出对账→存档恢复），
        # 打包后自检不只查零件、也查整条收作业链路没断
        roster, _ = parse_roster_text(
            "学号,姓名,组别,组长\n01,张三,第1组,组长\n02,李四,第1组,\n03,王五,第2组,组长\n")
        roster[0].status = STATUS_SUBMITTED
        roster[2].status = STATUS_EXCUSED
        session = Session(subject="数学", homework="练习册第3页")
        st = compute_stats(roster)
        reminder = build_reminder_text(DEFAULT_TTS_TEXT, roster, session)
        with tempfile.TemporaryDirectory() as td:
            csv_path = os.path.join(td, "export.csv")
            write_csv(csv_path, roster, session)
            reconciled = verify_csv_export(csv_path, roster, session)["ok"]
            data_path = os.path.join(td, DATA_FILENAME)
            save_state(data_path, roster, session, Settings(),
                       history=append_history([], make_history_record(roster, session)))
            loaded = load_all_state(data_path)
        return (st["pending"] == 1 and "李四" in reminder and reconciled
                and [s.status for s in loaded["students"]]
                == [STATUS_SUBMITTED, STATUS_PENDING, STATUS_EXCUSED]
                and len(loaded["history"]) == 1)
    check("端到端收作业链路", _e2e)

    lines = [f"{app_title()} self-test"]
    lines += [f"[{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks]
    all_ok = all(ok for _, ok in checks)
    lines.append(f"结果：{'全部通过' if all_ok else '有失败项'}"
                 f"（{sum(ok for _, ok in checks)}/{len(checks)}）")
    return all_ok, lines


def windows_version_info_text() -> str:
    """生成 PyInstaller Windows 版本资源文件内容（第89轮）：
    exe 属性页能看到产品名/版本号（此前 exe 属性一片空白，老师分不清版本）。
    版本号走 __version__ 单源；spec 打包时调用本函数写临时文件传入。"""
    parts = [int(p) for p in __version__.split(".")] + [0]
    quad = ", ".join(str(p) for p in parts[:4])
    return f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers=({quad}), prodvers=({quad})),
  kids=[
    StringFileInfo([StringTable("080404B0", [
      StringStruct("CompanyName", "{APP_NAME}"),
      StringStruct("FileDescription", "{APP_NAME}"),
      StringStruct("FileVersion", "{__version__}"),
      StringStruct("InternalName", "homework-collector"),
      StringStruct("OriginalFilename", "{APP_NAME}.exe"),
      StringStruct("ProductName", "{APP_NAME}"),
      StringStruct("ProductVersion", "{__version__}"),
    ])]),
    VarFileInfo([VarStruct("Translation", [2052, 1200])]),
  ],
)
'''
