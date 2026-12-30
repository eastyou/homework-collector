"""科代表收作业助手（Windows 10/11）—— Tkinter 主程序。

快捷键：F5 全屏红光警示 / F6 语音播报 / Esc 退出警示 / Ctrl+E 导出 CSV。
名单与勾选状态保存在程序目录 data.json，重启自动恢复。
云端开发说明：本文件在 Linux 云端编写，未在 Windows 真机验证（见 README）。
"""
from __future__ import annotations

import os
import sys
import time
import tkinter as tk
from datetime import date
from typing import Optional
from tkinter import filedialog, messagebox, simpledialog, ttk

import core
from core import (ALERT_TEXT, DEFAULT_TTS_TEXT, STATUS_EXCUSED, STATUS_LABELS,
                  STATUS_LATE, STATUS_PENDING, STATUS_SUBMITTED)
from tts import TTSPlayer

APP_NAME = core.APP_NAME  # 第81轮：单源定义在 core
VERSION = core.__version__


def data_path() -> str:
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, core.DATA_FILENAME)


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(core.app_title())
        self.minsize(900, 600)
        self._data_file = data_path()  # 第36轮：主目录不可写时降级后切到备用路径
        self._lock = core.acquire_instance_lock(self._data_file)  # 第37轮：多开检测
        self._dirty = core.DirtyTracker()  # 第40轮：未保存状态保护
        self._save_coalescer = core.SaveCoalescer()  # 第62轮：连点合并写入
        self._save_after_id = None
        self._roster_widgets = {}  # 第65轮：学号→(cell,按钮,删除钮,行键)
        self._roster_rows = []
        self._roster_layout_sig = None  # 第72轮：名单自适应布局签名
        self._search_debouncer = core.Debouncer(delay=0.15, max_delay=0.6)  # 第66轮
        self._search_after_id = None
        _loaded = core.load_all_state(self._data_file)  # 第63轮：一次解析拿全量
        self.students, self.session, self.settings = (
            _loaded["students"], _loaded["session"], _loaded["settings"])
        warn = _loaded["warning"]
        self._state_file_ok = _loaded["file_ok"]  # 第64轮：自检免重读
        self.records = _loaded["history"]
        self.profiles, self.current_class = _loaded["profiles"], _loaded["current_class"]
        # 第73轮：恢复上次窗口位置，副屏/投影断开导致越界时自动移回主屏
        _geo = core.clamp_window_geometry(
            self.settings.window_geometry,
            screens=[(0, 0, self.winfo_screenwidth(), self.winfo_screenheight())])
        self.geometry(_geo["geometry"])
        self.tts = TTSPlayer()
        self.history = core.StatusHistory()  # 第1轮：误触撤销栈
        self.alert_win: tk.Toplevel | None = None
        self._alert_after_id = None
        self._alert_flash_on = True
        self._alert_opened_at = 0.0      # 第43轮：超时/庆祝自动关闭
        self._alert_celebration_since = None
        self._alert_tick_id = None
        self._alert_pager = core.AlertPager()  # 第42轮：名单分页轮播
        self._timer_deadline = None
        self._timer_after_id = None
        self._timer_announced = False
        self._theme = core.theme_palette(self.settings.theme)  # 第74轮
        self._status_queue = core.StatusMessageQueue()  # 第75轮
        self._action_buttons = {}
        self._buttons = {}  # 第76轮：动作名→按钮（可用状态统一刷新）
        self._build_ui()
        self._bind_keys()
        self.refresh()
        if warn:
            self._log(warn)
            self.after(300, lambda: messagebox.showwarning(APP_NAME, warn))
        if self._lock["conflict"]:
            self._log(self._lock["message"])
            self.after(600, lambda: messagebox.showwarning(APP_NAME, self._lock["message"]))
        elif self._lock["message"]:
            self._set_status(self._lock["message"])
        self.after(30000, self._lock_heartbeat)
        self.after(1000, self._status_tick)  # 第75轮：状态消息过期清除
        report = core.startup_self_check(data_path(), known_state_ok=self._state_file_ok)  # 第39/64轮
        if not report["ok"]:
            self._log(report["summary"])
            self._set_status(report["summary"], core.STATUS_IMPORTANT)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _log(self, message: str) -> None:
        core.append_error_log(core.log_path_for(data_path()), message)  # 第38轮

    def _set_status(self, text, priority=core.STATUS_INFO) -> None:
        """状态栏统一入口（第75轮）：走消息队列，重要消息不被普通提示刷掉。"""
        shown = self._status_queue.push(text, time.time(), priority)
        if hasattr(self, "status_label"):
            self.status_label.configure(text=shown)

    def _status_tick(self) -> None:
        shown = self._status_queue.current(time.time())
        if self.status_label.cget("text") != shown:
            self.status_label.configure(text=shown)
        self.after(1000, self._status_tick)

    def _lock_heartbeat(self) -> None:
        if self._lock["acquired"]:
            core.heartbeat_instance_lock(data_path())
        self.after(30000, self._lock_heartbeat)

    # ------------------------------------------------------------ 界面
    def _add_button(self, parent, key, text, command, side="left", padx=2, **kwargs) -> ttk.Button:
        """建按钮并登记引用（第76轮）；注意 pack() 返回 None 不能链式赋值。"""
        btn = ttk.Button(parent, text=text, command=command, **kwargs)
        btn.pack(side=side, padx=padx)
        if key:
            self._buttons[key] = btn
        return btn

    def _refresh_button_states(self) -> None:
        """按 core.action_availability 统一启停按钮（第76轮）。"""
        availability = core.action_availability(
            self.students, history_count=len(self.records),
            can_undo=self.history.can_undo, can_redo=self.history.can_redo)
        for key, btn in list(self._buttons.items()) + list(self._action_buttons.items()):
            if key in availability and btn is not None:
                btn.configure(state="normal" if availability[key]["enabled"]
                              else "disabled")

    def _build_ui(self) -> None:
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="科目").grid(row=0, column=0, padx=2)
        self.subject_var = tk.StringVar(value=self.session.subject)
        self.subject_combo = ttk.Combobox(top, textvariable=self.subject_var, width=10,
                                          values=core.subject_options(self.records))
        self.subject_combo.grid(row=0, column=1, padx=2)
        self.subject_combo.bind("<<ComboboxSelected>>", lambda e: self._apply_subject_template())
        ttk.Label(top, text="作业").grid(row=0, column=2, padx=2)
        self.homework_var = tk.StringVar(value=self.session.homework)
        ttk.Entry(top, textvariable=self.homework_var, width=18).grid(row=0, column=3, padx=2)
        ttk.Label(top, text="日期").grid(row=0, column=4, padx=2)
        self.date_var = tk.StringVar(value=self.session.date)
        ttk.Entry(top, textvariable=self.date_var, width=12).grid(row=0, column=5, padx=2)
        self._buttons["new_session"] = ttk.Button(top, text="新建场次(重置勾选)", command=self.new_session)
        self._buttons["new_session"].grid(row=0, column=6, padx=6)
        for var in (self.subject_var, self.homework_var, self.date_var):
            var.trace_add("write", lambda *_: self._sync_session())

        bar = ttk.Frame(self, padding=(8, 0))
        bar.pack(fill="x")
        ttk.Label(bar, text="搜索(可组合:未交 第1组)").pack(side="left")
        self.search_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search_var, width=14).pack(side="left", padx=4)
        # 第66轮：搜索防抖——此前每个按键都 filter+sort+重绘一遍名单
        self.search_var.trace_add("write", lambda *_: self._schedule_search())
        self.only_pending_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="只看未交", variable=self.only_pending_var,
                        command=self.refresh_list).pack(side="left", padx=4)
        ttk.Label(bar, text="排序").pack(side="left", padx=(8, 0))
        self.sort_var = tk.StringVar(value=core.SORT_LABELS["id"])
        sort_combo = ttk.Combobox(bar, textvariable=self.sort_var, state="readonly", width=14,
                                  values=list(core.SORT_LABELS.values()))
        sort_combo.pack(side="left", padx=4)
        sort_combo.bind("<<ComboboxSelected>>", lambda e: self.refresh_list())
        for key, label, cmd in [
            ("undo", "撤销 (Ctrl+Z)", self.undo_status),
            ("redo", "重做 (Ctrl+Y)", self.redo_status),
            ("select_all", "全选已交", lambda: self._set_all(STATUS_SUBMITTED)),
            ("select_none", "全不选(全未交)", lambda: self._set_all(STATUS_PENDING)),
            (None, "添加学生", self.add_student_dialog),
            (None, "导入名单", self.import_roster),
            (None, "恢复示例名单", self.restore_sample),
        ]:
            self._add_button(bar, key, label, cmd)

        group_bar = ttk.Frame(self, padding=(8, 4))
        group_bar.pack(fill="x")
        ttk.Label(group_bar, text="整组操作").pack(side="left")
        self.group_var = tk.StringVar()
        self.group_combo = ttk.Combobox(group_bar, textvariable=self.group_var,
                                        state="readonly", width=12)
        self.group_combo.pack(side="left", padx=4)
        self._add_button(group_bar, "group_submit", "整组已交",
                         lambda: self._set_group(STATUS_SUBMITTED))
        self._add_button(group_bar, "group_pending", "整组未交",
                         lambda: self._set_group(STATUS_PENDING))
        ttk.Label(group_bar, text="（请假/免交者不被整组覆盖）").pack(side="left", padx=4)
        ttk.Label(group_bar, text="班级").pack(side="left", padx=(16, 0))
        self.class_var = tk.StringVar(value=self.current_class)
        self.class_combo = ttk.Combobox(group_bar, textvariable=self.class_var, width=12,
                                        values=core.class_names(self.profiles, self.current_class))
        self.class_combo.pack(side="left", padx=4)
        ttk.Button(group_bar, text="切换/新建班级", command=self.switch_class_dialog).pack(side="left", padx=2)
        ttk.Label(group_bar, text="倒计时(分钟)").pack(side="left", padx=(16, 0))
        self.timer_var = tk.StringVar(value="5")
        ttk.Entry(group_bar, textvariable=self.timer_var, width=5).pack(side="left", padx=2)
        ttk.Button(group_bar, text="开始倒计时", command=self.start_timer).pack(side="left", padx=2)
        ttk.Button(group_bar, text="取消", command=self.cancel_timer).pack(side="left", padx=2)
        self.timer_label = ttk.Label(group_bar, text="", font=("Microsoft YaHei", 13, "bold"))
        self.timer_label.pack(side="left", padx=8)

        actions = ttk.Frame(self, padding=8)
        actions.pack(fill="x")
        self._action_buttons["start"] = tk.Button(actions, text="▶ 开始收作业 (F7)", bg=self._theme["action"]["start"]["bg"], fg=self._theme["action"]["start"]["fg"],
                  font=("Microsoft YaHei", 13, "bold"), command=self.start_collection)
        self._action_buttons["start"].pack(side="left", padx=4)
        self._action_buttons["alert"] = tk.Button(actions, text="🔴 全屏红光警示 (F5)", bg=self._theme["action"]["alert"]["bg"], fg=self._theme["action"]["alert"]["fg"],
                  font=("Microsoft YaHei", 13, "bold"), command=self.open_alert)
        self._action_buttons["alert"].pack(side="left", padx=4)
        self._action_buttons["speak"] = tk.Button(actions, text="🔊 语音播报 (F6)", bg=self._theme["action"]["speak"]["bg"], fg=self._theme["action"]["speak"]["fg"],
                  font=("Microsoft YaHei", 13, "bold"), command=self.speak)
        self._action_buttons["speak"].pack(side="left", padx=4)
        self._add_button(actions, None, "停止播报", self.tts.stop)
        self._add_button(actions, "export", "导出CSV (Ctrl+E)", lambda: self.export("csv"))
        self._add_button(actions, "export_pending", "只导出未交", lambda: self.export("csv", only_pending=True))
        self._add_button(actions, "export_xlsx", "导出Excel", lambda: self.export("xlsx"))
        self._add_button(actions, "export_by_group", "按组导出", self.export_by_group)
        self._add_button(actions, "copy_pending", "复制未交名单", self.copy_pending)
        self._add_button(actions, "copy_compact", "复制简洁版", lambda: self.copy_pending("compact"))
        self._add_button(actions, "copy_leader", "复制组长催交清单", self.copy_leader_checklist)
        self._add_button(actions, "history", "历史场次", self.show_history)
        self._add_button(actions, "pending_image", "导出未交图片", self.export_pending_image)
        self._add_button(actions, "roll_call", "点名模式", self.open_roll_call)
        ttk.Button(actions, text="设置", command=self.open_settings).pack(side="right", padx=2)
        ttk.Button(actions, text="帮助 (F1)", command=self.show_help).pack(side="right", padx=2)
        self.status_label = ttk.Label(self, text="", padding=(8, 2))
        self.status_label.pack(fill="x")

        body = ttk.Frame(self, padding=8)
        body.pack(fill="both", expand=True)
        left = ttk.LabelFrame(body, text="名单（点击姓名切换：未交→已交→迟交→请假/免交）")
        left.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(left, highlightthickness=0)
        scrollbar = ttk.Scrollbar(left, orient="vertical", command=self.canvas.yview)
        self.list_frame = ttk.Frame(self.canvas)
        self.list_frame.bind("<Configure>",
                             lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._canvas_window = self.canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw")
        # 第72轮：窗口拉伸时名单区宽度变化→列数/字号自适应（签名变了才重排）
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>",
                             lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))

        right = ttk.LabelFrame(body, text="统计", width=280)
        right.pack(side="right", fill="y", padx=(8, 0))
        self.stats_label = tk.Label(right, text="", justify="left",
                                    bg=self._theme["surface"], fg=self._theme["text"],
                                    font=("Microsoft YaHei", 13))
        self.stats_label.pack(anchor="w", padx=8, pady=6)
        # 第78轮：自绘进度条（ttk 在 Windows 主题下不听 background 改色）
        self.progress = tk.Canvas(right, width=240, height=20, highlightthickness=0)
        self.progress.pack(padx=8, pady=4)
        self.progress_label = ttk.Label(right, text="")
        self.progress_label.pack(padx=8)
        ttk.Label(right, text="未交名单：", font=("Microsoft YaHei", 11, "bold")).pack(anchor="w", padx=8)
        self.pending_text = tk.Text(right, width=32, height=22,
                                    bg=self._theme["pending_bg"], fg=self._theme["pending_fg"],
                                    font=("Microsoft YaHei", 11))
        self.pending_text.pack(padx=8, pady=4, fill="both", expand=True)
        self.pending_text.configure(state="disabled")

    def _bind_keys(self) -> None:
        self.bind_all("<KeyPress>", self._on_key)

    def _on_key(self, event) -> Optional[str]:
        action = core.shortcut_action(event.keysym,
                                      ctrl=bool(event.state & 0x0004),
                                      shift=bool(event.state & 0x0001))
        handlers = {"alert": self.open_alert, "speak": self.speak,
                    "start": self.start_collection, "close_alert": self.close_alert,
                    "export": lambda: self.export("csv"), "undo": self.undo_status,
                    "redo": self.redo_status, "copy_pending": self.copy_pending,
                    "help": self.show_help}
        if action in handlers:
            handlers[action]()
            return "break"
        return None

    # ------------------------------------------------------------ 数据同步
    def _apply_subject_template(self) -> None:
        self._sync_session()
        if core.apply_subject_template(self.session, self.subject_var.get()):
            self.homework_var.set(self.session.homework)
        self.save()

    def _sync_session(self) -> None:
        self.session.subject = self.subject_var.get().strip() or "未填科目"
        self.session.homework = self.homework_var.get().strip() or "未填作业"
        self.session.date = self.date_var.get().strip() or date.today().isoformat()
        self.save()

    def save(self, immediate: bool = False) -> bool:
        """保存（第62轮合并写入）：普通勾选/打字先合并，停手 0.8 秒写一次，
        连续操作最长拖 3 秒；immediate=True（退出/新建场次/导入/切换班级/
        设置/恢复备份）立即落盘。合并中返回 True 表示已登记待写。"""
        self._dirty.mark_dirty()
        if not immediate:
            plan = self._save_coalescer.request(time.time())
            if self._save_after_id is not None:
                self.after_cancel(self._save_after_id)
            self._save_after_id = self.after(
                plan["wait_ms"], lambda gen=plan["generation"]: self._flush_save(gen))
            return True
        if self._save_after_id is not None:
            self.after_cancel(self._save_after_id)
            self._save_after_id = None
        self._save_coalescer.flush()
        return self._save_now()

    def _flush_save(self, generation: int) -> None:
        self._save_after_id = None
        if generation != self._save_coalescer.generation or not self._save_coalescer.pending:
            return  # 旧定时器/已被立即保存清掉
        if not self._save_coalescer.due(time.time()):
            self._save_after_id = self.after(
                self._save_coalescer.remaining_ms(time.time()),
                lambda gen=generation: self._flush_save(gen))
            return
        self._save_coalescer.flush()
        self._save_now()

    def _save_now(self) -> bool:
        try:  # 第73轮：保存时顺带记住当前窗口位置（最大化/最小化不记）
            if self.state() == "normal" and self.winfo_width() > 100:
                self.settings.window_geometry = core.format_window_geometry(
                    self.winfo_width(), self.winfo_height(),
                    self.winfo_x(), self.winfo_y())
        except tk.TclError:
            pass
        try:
            result = core.save_state_with_fallback(
                self._data_file, self.students, self.session, self.settings,
                history=self.records, profiles=self.profiles,
                current_class=self.current_class)
        except Exception as exc:  # 保存绝不能把界面带崩，脏标记留着退出时确认
            self._log(f"保存异常：{exc}")
            self._set_status(f"⚠ 保存异常：{exc}", core.STATUS_IMPORTANT)
            return False
        if result["degraded"]:
            self._data_file = result["path"]  # 本次运行后续都存备用位置
        if result["message"]:
            self._log(result["message"])
            self._set_status(result["message"],
                             core.STATUS_IMPORTANT if not result["ok"] or result["degraded"]
                             else core.STATUS_INFO)
        if result["ok"]:
            self._dirty.mark_saved()
        return result["ok"]

    def _schedule_search(self) -> None:
        plan = self._search_debouncer.request(time.time())
        if self._search_after_id is not None:
            self.after_cancel(self._search_after_id)
        self._search_after_id = self.after(
            plan["wait_ms"], lambda gen=plan["generation"]: self._run_search(gen))

    def _run_search(self, generation: int) -> None:
        self._search_after_id = None
        if generation != self._search_debouncer.generation:
            return
        if not self._search_debouncer.due(time.time()):
            self._search_after_id = self.after(
                self._search_debouncer.remaining_ms(time.time()),
                lambda gen=generation: self._run_search(gen))
            return
        self._search_debouncer.flush()
        self.refresh_list()

    def _current_roster_layout(self) -> dict:
        width = self.canvas.winfo_width() if hasattr(self, "canvas") else 0
        return core.roster_layout(width if width > 50 else 760, len(self.students))

    def _on_canvas_configure(self, event) -> None:
        self.canvas.itemconfigure(self._canvas_window, width=event.width)
        if core.roster_layout(event.width, len(self.students))["signature"] \
                != self._roster_layout_sig:
            self.after_idle(self.refresh_list)

    def apply_theme(self) -> None:
        """切换主题后刷新已建控件配色（第74轮）；名单强制重排换色。"""
        self._theme = core.theme_palette(self.settings.theme)
        for key, btn in self._action_buttons.items():
            btn.configure(bg=self._theme["action"][key]["bg"],
                          fg=self._theme["action"][key]["fg"])
        self.stats_label.configure(bg=self._theme["surface"], fg=self._theme["text"])
        self.pending_text.configure(bg=self._theme["pending_bg"],
                                    fg=self._theme["pending_fg"])
        self._roster_rows = []
        self.refresh_list()

    def refresh(self) -> None:
        groups = core.list_groups(self.students)
        self.group_combo.configure(values=groups)
        if self.group_var.get() not in groups:
            self.group_var.set(groups[0] if groups else "")
        self.refresh_list()
        self.refresh_stats()

    @staticmethod
    def _roster_button_text(s) -> str:
        leader = "★" if s.is_leader else ""
        return f"{s.student_id} {s.name}{leader}\n{s.group} · {STATUS_LABELS[s.status]}"

    def refresh_list(self) -> None:
        visible = core.filter_students(self.students, self.search_var.get(),
                                       self.only_pending_var.get())
        mode = next((m for m, label in core.SORT_LABELS.items()
                     if label == self.sort_var.get()), "id")
        visible = core.sort_students(visible, mode)
        layout = self._current_roster_layout()  # 第72轮：列数/字号随宽度
        if layout["signature"] != self._roster_layout_sig:
            self._roster_rows = []  # 布局变了强制全量重排，增量路径排不了版
        plan = core.roster_view_plan(self._roster_rows, visible)  # 第65轮增量渲染
        if not plan["rebuild"] and self._roster_widgets:
            by_id = {s.student_id: s for s in visible}
            for sid in plan["update"]:  # 点名通常只变 1 行，不再重建全部按钮
                s = by_id[sid]
                _cell, btn, del_btn, _key = self._roster_widgets[sid]
                btn.configure(text=self._roster_button_text(s),
                              bg=self._theme["status"][s.status]["bg"],
                              fg=self._theme["status"][s.status]["fg"])
                del_btn.configure(
                    command=lambda sid=s.student_id, name=s.name: self.delete_student(sid, name))
                self._roster_widgets[sid] = (_cell, btn, del_btn, core.roster_row_key(s))
            self._roster_rows = plan["rows"]
            return
        for child in self.list_frame.winfo_children():
            child.destroy()
        self._roster_widgets = {}
        cols = layout["cols"]
        self._roster_layout_sig = layout["signature"]
        for col in range(cols):
            self.list_frame.columnconfigure(col, weight=1)
        if not visible:  # 第79轮：空状态引导，不留一片空白
            kind = core.roster_empty_kind(
                self.students, self.search_var.get(), self.only_pending_var.get())
            state = core.empty_state(kind or "search")
            tk.Label(self.list_frame, text=state["text"], justify="left",
                     font=("Microsoft YaHei", 13), fg=self._theme["text"],
                     padx=16, pady=16).grid(row=0, column=0, columnspan=cols,
                                            sticky="w")
        for i, s in enumerate(visible):
            cell = tk.Frame(self.list_frame, padx=3, pady=3)
            cell.grid(row=i // cols, column=i % cols, sticky="ew")
            btn = tk.Button(cell, text=self._roster_button_text(s),
                            width=layout["button_chars"], height=2,
                            bg=self._theme["status"][s.status]["bg"],
                            fg=self._theme["status"][s.status]["fg"],
                            font=("Microsoft YaHei", layout["font_size"]),
                            command=lambda sid=s.student_id: self.toggle_student(sid))
            touch = core.touch_target_layout(layout["font_size"])  # 第77轮触控尺寸
            btn.pack(side="left", ipady=touch["button_ipady"])
            del_btn = tk.Button(
                cell, text="✕", width=touch["delete_chars"],
                font=("Microsoft YaHei", layout["font_size"]),
                command=lambda sid=s.student_id, name=s.name: self.delete_student(sid, name))
            del_btn.pack(side="left", fill="y", ipadx=touch["delete_ipadx"],
                         ipady=touch["delete_ipady"])
            self._roster_widgets[s.student_id] = (cell, btn, del_btn, core.roster_row_key(s))
        self._roster_rows = plan["rows"]

    def refresh_stats(self) -> None:
        dash = core.dashboard_stats(self.students)  # 第67轮：单遍聚合
        st = dash["stats"]
        group_lines = dash["group_text"]
        self.stats_label.configure(text=(
            f"总人数 {st['total']}　已交 {st['submitted']}\n"
            f"未交 {st['pending']}　迟交 {st['late']}　请假/免交 {st['excused']}\n"
            f"完成率 {st['rate_percent']}%\n按组进度：\n{group_lines}"
        ))
        appearance = core.progress_appearance(
            st["rate_percent"], total=st["total"], pending=st["pending"],
            theme=self.settings.theme)
        width = self.progress.winfo_width()
        width = width if width > 50 else 240
        self.progress.delete("all")
        self.progress.create_rectangle(0, 0, width, 20, fill=appearance["trough"],
                                       outline="#999999")
        fill_w = width * appearance["percent"] / 100.0
        if fill_w > 0:
            self.progress.create_rectangle(0, 0, fill_w, 20,
                                           fill=appearance["color"], outline="")
        self.progress.create_text(
            width / 2, 10, text=f"{appearance['percent']}%",
            fill=core.best_text_color(appearance["color"] if fill_w > width / 2
                                      else appearance["trough"]),
            font=("Microsoft YaHei", 10, "bold"))
        self.progress_label.configure(text=appearance["label"])
        pending = dash["pending"]
        self.pending_text.configure(state="normal")
        self.pending_text.delete("1.0", "end")
        if pending:
            pending_body = "\n".join(
                f"{s.student_id} {s.name}（{s.group}）" for s in pending)
        else:  # 第79轮：无未交时给下一步引导
            kind = {"empty": "roster", "all_excused": "all_excused"}.get(
                dash["code"], "no_pending")
            pending_body = core.empty_state(kind)["text"]
        self.pending_text.insert("1.0", pending_body)
        self.pending_text.configure(state="disabled")
        self._refresh_button_states()  # 第76轮

    # ------------------------------------------------------------ 操作
    def undo_status(self) -> None:
        if self.history.undo(self.students):
            self.save()
            self.refresh()
            if self.alert_win is not None and self.alert_win.winfo_exists():
                # 第44轮：撤销/重做改变名单后同步警示模式与闪烁
                if self._alert_view()["mode"] != "celebration":
                    self._alert_celebration_since = None
                self._render_alert()
                if self._alert_after_id is None:
                    self._schedule_flash()
            self._set_status("已撤销上一步状态修改。")
        else:
            self._set_status("没有可撤销的操作。")

    def redo_status(self) -> None:
        if self.history.redo(self.students):
            self.save()
            self.refresh()
            if self.alert_win is not None and self.alert_win.winfo_exists():
                # 第44轮：撤销/重做改变名单后同步警示模式与闪烁
                if self._alert_view()["mode"] != "celebration":
                    self._alert_celebration_since = None
                self._render_alert()
                if self._alert_after_id is None:
                    self._schedule_flash()
            self._set_status("已重做。")
        else:
            self._set_status("没有可重做的操作。")

    def toggle_student(self, student_id: str) -> None:
        self.history.push(self.students)
        for s in self.students:
            if s.student_id == student_id:
                s.cycle_status()
                break
        self.save()
        self.refresh()

    def _set_all(self, status: str) -> None:
        self.history.push(self.students)
        core.set_all_status(self.students, status)
        self.save()
        self.refresh()

    def _set_group(self, status: str) -> None:
        group = self.group_var.get()
        if not group:
            return
        self.history.push(self.students)
        changed = core.set_group_status(self.students, group, status)
        self.save()
        self.refresh()
        self._set_status(
            f"{group} 已标记为{STATUS_LABELS[status]}（改变 {changed} 人，可 Ctrl+Z 撤销）。")

    def new_session(self) -> None:
        self._sync_session()
        nxt = core.next_session(self.session)
        if not messagebox.askyesno(APP_NAME, core.new_session_message(self.students, self.session)
                                   + f"\n新场次将设为：{nxt.date} {nxt.subject}《{nxt.homework}》。"):
            return
        self.history.push(self.students)  # 误重置可 Ctrl+Z 恢复
        archived = core.has_checked_record(self.students)
        if archived:  # 第11轮：重置前先把本场存入历史
            self.records = core.append_history(
                self.records, core.make_history_record(self.students, self.session))
        changed = core.reset_for_new_session(self.students)
        self.session = nxt  # 第15轮：复制上一场设置，作业名自动递增
        self.subject_var.set(nxt.subject)
        self.homework_var.set(nxt.homework)
        self.date_var.set(nxt.date)
        self._sync_session()
        self.save(immediate=True)
        self.refresh()
        self._set_status(f"已新建场次，重置 {changed} 人（Ctrl+Z 可撤销）"
                                         + ("，上一场已存入历史。" if archived else "。"))

    def add_student_dialog(self) -> None:
        name = simpledialog.askstring(APP_NAME, "学生姓名：", parent=self)
        if not name:
            return
        group = simpledialog.askstring(APP_NAME, "组别（如 第1组，可空）：", parent=self) or ""
        try:
            core.add_student(self.students, name, group=group)
        except ValueError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            return
        self.save()
        self.refresh()

    def delete_student(self, student_id: str, name: str) -> None:
        if messagebox.askyesno(APP_NAME, f"删除学生 {name}（{student_id}）？"):
            core.remove_student(self.students, student_id)
            self.save()
            self.refresh()

    def import_roster(self) -> None:
        path = filedialog.askopenfilename(
            title="导入名单（txt 一行一姓名 / csv 学号,姓名,组别）",
            filetypes=[("名单文件", "*.txt *.csv"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            students, warnings = core.read_roster_file(path)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"读取失败：{exc}")
            return
        if not students:
            messagebox.showwarning(APP_NAME, "导入失败：\n" + "\n".join(warnings or ["没有解析到学生"]))
            return
        preview = core.import_preview_text(self.students, students, warnings)  # 第28轮冲突报告
        if not messagebox.askyesno(APP_NAME, preview):
            return
        plan = core.suggest_group_plan(students)  # 第27轮：无组别自动分组建议
        if plan["ungrouped"] >= 8 and messagebox.askyesno(APP_NAME, plan["message"] + "是否自动分组？"):
            core.auto_group_students(students)
        self.students = students
        self.history.clear()
        self.save(immediate=True)
        self.refresh()
        msg = f"已导入 {len(students)} 人。"
        if warnings:
            msg += "\n提示：\n" + "\n".join(warnings[:10])
        messagebox.showinfo(APP_NAME, msg)

    def restore_sample(self) -> None:
        if messagebox.askyesno(APP_NAME, "恢复 50 人示例名单？当前名单会被替换。"):
            self.students = core.sample_students()
            self.history.clear()
            self.save(immediate=True)
            self.refresh()

    # ------------------------------------------------------------ 倒计时（第16轮）
    def start_timer(self) -> None:
        self.cancel_timer()
        self._timer_deadline = core.deadline_from(time.time(), self.timer_var.get())
        self._timer_announced = False
        self._tick_timer()

    def cancel_timer(self) -> None:
        if self._timer_after_id is not None:
            try:
                self.after_cancel(self._timer_after_id)
            except tk.TclError:
                pass
            self._timer_after_id = None
        self._timer_deadline = None
        if hasattr(self, "timer_label"):
            self.timer_label.configure(text="")

    def _tick_timer(self) -> None:
        if self._timer_deadline is None:
            return
        state = core.countdown_state(self._timer_deadline - time.time())
        color = self._theme["countdown"][state["phase"]]  # 第71/74轮：主题配色
        self.timer_label.configure(
            text=f"⏳ {state['label']} {state['hint']}", foreground=color)
        if state["phase"] == "overdue" and not self._timer_announced:
            self._timer_announced = True
            self.speak("收作业时间到，请各组长把作业送到讲台。")
            return  # 到点停表，不再刷新
        self._timer_after_id = self.after(500, self._tick_timer)

    def switch_class_dialog(self) -> None:
        target = core.normalize_class_name(self.class_var.get())
        if target == self.current_class:
            self._set_status(f"当前已是「{target}」。")
            return
        exists = target in self.profiles
        if not exists and not messagebox.askyesno(
                APP_NAME, f"班级「{target}」不存在，新建它（示例名单）并切换过去？\n当前班数据会自动保存。"):
            self.class_var.set(self.current_class)
            return
        self._sync_session()
        (self.profiles, self.students, self.session, self.records, created) = core.switch_class(
            self.profiles, self.current_class, target, self.students, self.session, self.records)
        self.current_class = target
        self.history.clear()
        self.subject_var.set(self.session.subject)
        self.homework_var.set(self.session.homework)
        self.date_var.set(self.session.date)
        self.class_combo.configure(values=core.class_names(self.profiles, self.current_class))
        self.save(immediate=True)
        self.refresh()
        self._set_status(
            f"已{'新建并' if created else ''}切换到班级「{target}」（{len(self.students)} 人）。")

    def show_history(self) -> None:
        win = tk.Toplevel(self)
        win.title("历史场次")
        win.geometry("640x420")
        win.transient(self)
        text = tk.Text(win, font=("Microsoft YaHei", 11), wrap="word")
        text.pack(fill="both", expand=True, padx=10, pady=10)
        self._sync_session()
        history_head = (core.empty_state("history")["text"] + "\n\n"
                        if not self.records else "")
        text.insert("1.0", history_head
                    + core.compare_text(self.students, self.session, self.records)
                    + "\n\n" + core.history_summary_text(self.records, limit=50)
                    + "\n\n" + core.frequent_pending_text(self.records, days=7))
        text.configure(state="disabled")
        btns = ttk.Frame(win)
        btns.pack(pady=8)
        ttk.Button(btns, text="导出全部历史CSV",
                   command=lambda: self.export_history(False)).pack(side="left", padx=2)
        ttk.Button(btns, text="只导出历史未交",
                   command=lambda: self.export_history(True)).pack(side="left", padx=2)
        ttk.Button(btns, text="导出周报CSV", command=self.export_weekly_report).pack(side="left", padx=2)
        ttk.Button(btns, text="复制周报", command=self.copy_weekly_report).pack(side="left", padx=2)
        ttk.Button(btns, text="关闭", command=win.destroy).pack(side="left", padx=2)

    # ------------------------------------------------------------ 导出
    def export_history(self, only_pending: bool = False) -> None:
        if not self.records:
            messagebox.showinfo(APP_NAME, "暂无历史场次可导出。新建场次后本场会自动存入历史。")
            return
        initial_dir = core.resolve_export_dir(self.settings.last_export_dir)["path"]
        filename = core.history_export_filename(self.records, only_pending, "csv")
        if os.path.isdir(initial_dir):
            filename = os.path.basename(core.unique_export_path(initial_dir, filename))
        path = filedialog.asksaveasfilename(
            title="导出历史记录", initialdir=initial_dir, initialfile=filename,
            defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            n = core.write_history_csv(path, self.records, only_pending)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"导出失败：{exc}")
            return
        self.settings.last_export_dir = os.path.dirname(path)
        self.save()
        self._set_status(f"已导出历史 {n} 行到 {path}")
        messagebox.showinfo(APP_NAME, f"已导出 {len(self.records)} 场共 {n} 行：\n{path}")

    def export_weekly_report(self) -> None:
        if not self.records:
            messagebox.showinfo(APP_NAME, "暂无历史场次，无法生成周报。")
            return
        initial_dir = core.resolve_export_dir(self.settings.last_export_dir)["path"]
        filename = f"收作业周报_{date.today().isoformat()}.csv"
        filename = os.path.basename(core.unique_export_path(initial_dir, filename))
        path = filedialog.asksaveasfilename(
            title="导出周报", initialdir=initial_dir, initialfile=filename,
            defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            data = core.write_weekly_report_csv(path, self.records)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"导出周报失败：{exc}")
            return
        self.settings.last_export_dir = os.path.dirname(path)
        self.save()
        messagebox.showinfo(APP_NAME, f"周报已导出（{data['session_count']}场，"
                                      f"整体完成率{data['overall_rate_percent']}%）：\n{path}")

    def copy_weekly_report(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(core.weekly_report_text(self.records))
        self.update()
        self._set_status("周报已复制，可粘贴发给老师。")

    def export(self, kind: str, only_pending: bool = False) -> None:
        self._sync_session()
        initial_dir = core.resolve_export_dir(self.settings.last_export_dir)["path"]
        filename = core.suggested_export_filename(self.session, initial_dir, only_pending, kind)
        path = filedialog.asksaveasfilename(
            title="导出记录", initialdir=initial_dir, initialfile=filename,
            defaultextension=f".{kind}", filetypes=[(kind.upper(), f"*.{kind}")])
        if not path:
            return
        try:
            if kind == "xlsx":
                n = core.write_xlsx(path, self.students, self.session, only_pending)
            else:
                n = core.write_csv(path, self.students, self.session, only_pending)
        except ImportError:
            messagebox.showwarning(
                APP_NAME, "未安装 openpyxl，无法导出 Excel，已回退导出 CSV。\n"
                          "如需 Excel：pip install openpyxl 后重试。")
            path = os.path.splitext(path)[0] + ".csv"
            n = core.write_csv(path, self.students, self.session, only_pending)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"导出失败：{exc}")
            return
        self.settings.last_export_dir = os.path.dirname(path)
        self.save()
        check = ""
        if path.lower().endswith(".csv"):  # 第57轮：导出后读回对账
            result = core.verify_csv_export(path, self.students, self.session, only_pending)
            check = "（对账通过）" if result["ok"] else "（⚠ 对账异常：" + "；".join(result["issues"]) + "）"
        self._set_status(f"已导出 {n} 行到 {path}{check}")
        if messagebox.askyesno(APP_NAME, f"已导出 {n} 行{check}：\n{path}\n\n打开所在文件夹？"):
            self.open_export_folder(path)

    def open_export_folder(self, path: str) -> None:
        """导出后打开文件夹并选中文件（第59轮，命令构造在 core，逻辑已测）。"""
        import subprocess
        try:
            subprocess.Popen(core.open_folder_command(path))
        except OSError as exc:
            messagebox.showwarning(APP_NAME, f"打开文件夹失败：{exc}\n文件在：{path}")

    def export_by_group(self) -> None:
        self._sync_session()
        directory = filedialog.askdirectory(
            title="选择按组导出文件夹（每组一个CSV）",
            initialdir=core.resolve_export_dir(self.settings.last_export_dir)["path"])
        if not directory:
            return
        try:
            plan = core.write_group_exports(self.students, self.session, directory)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"按组导出失败：{exc}")
            return
        self.settings.last_export_dir = directory
        self.save()
        detail = "；".join(f"{i['group']} {i['count']}人" for i in plan)
        self._set_status(f"已按组导出 {len(plan)} 个文件到 {directory}")
        messagebox.showinfo(APP_NAME, f"已按组导出 {len(plan)} 个文件：\n{detail}\n{directory}")

    def export_pending_image(self) -> None:
        self._sync_session()
        filename = core.suggested_export_filename(
            self.session, self.settings.last_export_dir, only_pending=True, ext="png")
        path = filedialog.asksaveasfilename(
            title="导出未交名单图片", initialfile=filename,
            initialdir=core.resolve_export_dir(self.settings.last_export_dir)["path"],
            defaultextension=".png", filetypes=[("PNG 图片", "*.png")])
        if not path:
            return
        try:
            n = core.render_pending_png(path, self.students, self.session)
        except RuntimeError as exc:  # Pillow 未装：降级复制文本
            self.copy_pending()
            messagebox.showwarning(APP_NAME, str(exc) + "\n已改为复制未交名单文本到剪贴板。")
            return
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"导出图片失败：{exc}")
            return
        self.settings.last_export_dir = os.path.dirname(path)
        self.save()
        self._set_status(f"未交名单图片已导出（{n} 人）：{path}")
        messagebox.showinfo(APP_NAME, f"已导出未交名单图片（{n} 人）：\n{path}")

    def copy_pending(self, style: str = "group") -> None:
        self._sync_session()
        text = core.pending_clipboard_text(self.students, self.session, style)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self._set_status("未交名单已复制，可粘贴到微信/QQ 群。")

    def copy_leader_checklist(self) -> None:
        self._sync_session()
        self.clipboard_clear()
        self.clipboard_append(core.leader_checklist_text(self.students, self.session))
        self.update()
        self._set_status("组长催交清单已复制，可粘贴到微信/QQ 群。")

    # ------------------------------------------------------------ 点名模式（第19轮）
    def open_roll_call(self) -> None:
        rc = core.RollCall(self.students)
        if rc.finished(self.students):
            messagebox.showinfo(APP_NAME, "没有未交的同学，全部交齐 🎉")
            return
        win = tk.Toplevel(self)
        win.title("点名模式")
        win.geometry("520x380")
        win.transient(self)
        name_label = tk.Label(win, text="", font=("Microsoft YaHei", 44, "bold"), fg="#b00000")
        name_label.pack(pady=(36, 6))
        info_label = ttk.Label(win, text="", font=("Microsoft YaHei", 13))
        info_label.pack(pady=4)

        def render() -> None:
            cur = rc.current(self.students)
            if cur is None:
                name_label.configure(text="🎉 全部交齐", fg="#0a7d2c")
            else:
                leader = "★组长" if cur.is_leader else ""
                name_label.configure(text=cur.name, fg="#b00000")
                info_label.configure(
                    text=f"{cur.student_id} · {cur.group or '未分组'}{leader}　{rc.progress_text(self.students)}")
                return
            info_label.configure(text=rc.progress_text(self.students))

        def do_mark(status) -> None:
            self.history.push(self.students)
            if rc.mark(self.students, status) is not None:
                self.save()
                self.refresh()
            render()

        def do_skip() -> None:
            rc.skip(self.students)
            render()

        def do_speak() -> None:
            cur = rc.current(self.students)
            if cur is not None:
                self.speak(f"{cur.name}，请交作业。")

        btns = ttk.Frame(win)
        btns.pack(pady=20)
        for label, cmd in [("✓ 已交", lambda: do_mark(STATUS_SUBMITTED)),
                           ("迟交", lambda: do_mark(STATUS_LATE)),
                           ("请假/免交", lambda: do_mark(STATUS_EXCUSED)),
                           ("跳过→", do_skip), ("🔊 念名字", do_speak),
                           ("结束点名", win.destroy)]:
            ttk.Button(btns, text=label, command=cmd).pack(side="left", padx=4)
        render()

    # ------------------------------------------------------------ TTS
    def speak(self, text: str | None = None) -> None:
        self._sync_session()
        if text is None:
            text = core.build_reminder_text(self.settings.tts_text, self.students, self.session)
        started = self.tts.speak(text, voice=self.settings.tts_voice,
                                 rate=self.settings.tts_rate,
                                 on_done=lambda ok, msg: self.after(
                                     0, lambda: self._set_status(("🔊 " if ok else "⚠ ") + msg,
                                     core.STATUS_INFO if ok else core.STATUS_IMPORTANT)))
        if not started:
            msg = "正在播报同一句，请勿重复点击（可先停止）。"
        elif self.tts.last_speak_state in ("queued", "replaced"):
            msg = f"已排队，当前播完自动播报：「{text}」"  # 第49轮队列
        else:
            msg = f"正在播报：「{text}」…"
        self._set_status(msg)

    def start_collection(self) -> None:
        self._sync_session()
        plan = core.start_collection_plan(self.students, self.settings, self.session)
        if plan["open_alert"]:
            self.open_alert()
        if plan["speak_text"]:
            self.speak(plan["speak_text"])
        self._set_status(plan["message"])

    # ------------------------------------------------------------ 全屏警示
    def open_alert(self) -> None:
        if self.alert_win is not None and self.alert_win.winfo_exists():
            self.alert_win.lift()
            self._render_alert()
            return
        win = tk.Toplevel(self)
        self.alert_win = win
        win.attributes("-fullscreen", True)
        win.attributes("-topmost", True)
        win.configure(bg="#d40000")
        win.bind("<Escape>", lambda e: self.close_alert())
        win.bind("<F6>", lambda e: self.speak())
        self._alert_flash_on = True
        self._alert_opened_at = time.time()  # 第43轮
        self._alert_celebration_since = None
        self._alert_pager = core.AlertPager()
        self._render_alert()
        self._schedule_flash()
        self._schedule_alert_tick()

    def _alert_view(self) -> dict:
        return core.alert_view_state(self.students, flash_on=self._alert_flash_on,
                                     flash_enabled=self.settings.flash_enabled,
                                     flash_hz=self.settings.flash_hz)

    def _schedule_flash(self) -> None:
        # 第41轮：节律走 core.flash_schedule（≤2Hz 硬上限）；定时器 id
        # 触发后必须清掉，否则旧 id 残留会让闪烁停了也重启不了
        self._alert_after_id = None
        if self.alert_win is None or not self.alert_win.winfo_exists():
            return
        if not self._alert_view()["should_flash"]:
            return
        sched = core.flash_schedule(self.settings.flash_hz, enabled=True,
                                    flash_on=self._alert_flash_on)
        self._alert_after_id = self.alert_win.after(sched["interval_ms"], self._flash_tick)

    def _flash_tick(self) -> None:
        self._alert_after_id = None
        if self.alert_win is None or not self.alert_win.winfo_exists():
            return
        self._alert_flash_on = not self._alert_flash_on
        sched = core.flash_schedule(self.settings.flash_hz, enabled=True,
                                    flash_on=self._alert_flash_on)
        self._paint_alert(sched["color"])
        self._schedule_flash()

    def _schedule_alert_tick(self) -> None:
        """每秒检查：分页轮播（第42轮）+ 超时/庆祝自动关闭（第43轮）。"""
        if self.alert_win is None or not self.alert_win.winfo_exists():
            self._alert_tick_id = None
            return
        view = self._alert_view()
        if view["mode"] == "celebration" and self._alert_celebration_since is None:
            self._alert_celebration_since = time.time()
            self._render_alert()
        elif view["mode"] == "alert":
            self._alert_celebration_since = None
            if self._alert_pager.tick(time.time()):
                self._render_alert()
        state = core.alert_timeout_state(
            self._alert_opened_at, time.time(), view["pending"],
            celebration_since=self._alert_celebration_since)
        if state["action"] == "close":
            self.close_alert()
            self._set_status("全部交齐，警示屏已自动退出。")
            return
        if state["hint"] and hasattr(self, "_alert_hint_label"):
            try:
                self._alert_hint_label.configure(text=state["hint"])
            except tk.TclError:
                pass
        self._alert_tick_id = self.alert_win.after(1000, self._schedule_alert_tick)

    def _paint_alert(self, color: str) -> None:
        if self.alert_win is None:
            return
        self.alert_win.configure(bg=color)
        for child in self.alert_win.winfo_children():
            try:
                child.configure(bg=color)
            except tk.TclError:
                pass
            for grand in child.winfo_children():
                try:
                    grand.configure(bg=color)
                except tk.TclError:
                    pass

    def _render_alert(self) -> None:
        win = self.alert_win
        if win is None or not win.winfo_exists():
            return
        for child in win.winfo_children():
            child.destroy()
        view = self._alert_view()  # 第44轮：四模式状态机，空/全请假不误报交齐
        bg = view["bg"]
        win.configure(bg=bg)
        if view["mode"] != "alert":
            tk.Label(win, text=view["headline"], bg=bg, fg="white",
                     font=("Microsoft YaHei", 56, "bold")).pack(expand=True)
            if view["subline"]:
                tk.Label(win, text=view["subline"], bg=bg, fg="white",
                         font=("Microsoft YaHei", 24)).pack()
            self._alert_hint_label = tk.Label(win, text="", bg=bg, fg="white",
                                              font=("Microsoft YaHei", 16))
            self._alert_hint_label.pack()
            tk.Button(win, text="退出 (Esc)", font=("Microsoft YaHei", 16),
                      command=self.close_alert).pack(pady=30, ipadx=24, ipady=10)
            return
        pending = core.pending_students(self.students)
        layout = core.alert_layout(len(pending), win.winfo_screenwidth(),
                                   win.winfo_screenheight())  # 第42轮自适应布局
        self._alert_pager.per_page = layout["per_page"]
        self._alert_pager.set_count(len(pending))
        start, end, page, pages = core.alert_page_range(
            len(pending), self._alert_pager.page, layout["per_page"])
        tk.Label(win, text=view["headline"], bg=bg, fg="white",
                 font=("Microsoft YaHei", layout["title_font"], "bold"),
                 wraplength=layout["cols"] * 220).pack(pady=(30, 8))
        sub = view["subline"] + (f"（第 {page + 1}/{pages} 页，自动轮播）" if pages > 1 else "")
        tk.Label(win, text=sub, bg=bg, fg="yellow",
                 font=("Microsoft YaHei", layout["count_font"], "bold")).pack(pady=8)
        names = tk.Frame(win, bg=bg)
        names.pack(expand=True, fill="both", padx=40)
        for i, s in enumerate(pending[start:end]):
            tk.Button(names, text=f"{s.name}\n{s.group}", bg="white", fg="#b00000",
                      font=("Microsoft YaHei", layout["font_size"], "bold"),
                      width=12, height=2,
                      command=lambda sid=s.student_id: self._alert_mark_submitted(sid)
                      ).grid(row=i // layout["cols"], column=i % layout["cols"],
                             padx=6, pady=6, sticky="nsew")
        self._alert_hint_label = tk.Label(win, text="", bg=bg, fg="white",
                                          font=("Microsoft YaHei", 14))
        self._alert_hint_label.pack()
        tk.Button(win, text="退出警示 (Esc)", font=("Microsoft YaHei", 16),
                  command=self.close_alert).pack(pady=20, ipadx=24, ipady=10)

    def _alert_mark_submitted(self, student_id: str) -> None:
        self.history.push(self.students)
        for s in self.students:
            if s.student_id == student_id:
                s.status = STATUS_SUBMITTED
                break
        self.save()
        self.refresh()
        if self._alert_view()["mode"] == "celebration":
            self._alert_celebration_since = time.time()  # 第43轮：开始自动关闭倒计时
        self._render_alert()
        if self._alert_after_id is None:
            self._schedule_flash()

    def close_alert(self) -> None:
        if self.alert_win is not None and self.alert_win.winfo_exists():
            for after_id in (self._alert_after_id, self._alert_tick_id):
                if after_id is not None:
                    try:
                        self.alert_win.after_cancel(after_id)
                    except tk.TclError:
                        pass
            self.alert_win.destroy()
        self.alert_win = None
        self._alert_after_id = None
        self._alert_tick_id = None
        self._alert_celebration_since = None

    def show_help(self) -> None:
        """帮助窗口（第80轮）：文案由 core.help_text 生成，与快捷键映射同源。"""
        win = tk.Toplevel(self)
        win.title("使用帮助")
        win.geometry("520x420")
        win.transient(self)
        text = tk.Text(win, font=("Microsoft YaHei", 12), wrap="word")
        text.pack(fill="both", expand=True, padx=12, pady=12)
        text.insert("1.0", core.help_text())
        text.configure(state="disabled")
        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=(0, 10))

    # ------------------------------------------------------------ 设置
    def open_settings(self) -> None:
        win = tk.Toplevel(self)
        win.title("设置")
        win.geometry("460x440")
        win.transient(self)
        flash_var = tk.BooleanVar(value=self.settings.flash_enabled)
        ttk.Checkbutton(win, text="警示屏闪烁（关=静态红，光敏同学请关）",
                        variable=flash_var).pack(anchor="w", padx=16, pady=10)
        ttk.Label(win, text="闪烁频率 Hz（0.5–2.0，上限 2Hz 光敏安全）").pack(anchor="w", padx=16)
        hz_var = tk.DoubleVar(value=self.settings.flash_hz)
        ttk.Scale(win, from_=core.FLASH_HZ_MIN, to=core.FLASH_HZ_MAX, variable=hz_var).pack(
            fill="x", padx=16)
        ttk.Label(win, text="播报文案（可用占位符 {未交人数} {未交名单} {科目} {作业}）").pack(anchor="w", padx=16, pady=(12, 0))
        text_var = tk.StringVar(value=self.settings.tts_text)
        ttk.Entry(win, textvariable=text_var, width=44).pack(padx=16)
        ttk.Label(win, text="语速（-50 慢 … +50 快）").pack(anchor="w", padx=16, pady=(12, 0))
        rate_var = tk.IntVar(value=self.settings.tts_rate)
        ttk.Scale(win, from_=-50, to=50, variable=rate_var).pack(fill="x", padx=16)
        ttk.Label(win, text="音色（edge-tts，如 zh-CN-XiaoxiaoNeural / zh-CN-YunxiNeural）").pack(
            anchor="w", padx=16, pady=(12, 0))
        voice_var = tk.StringVar(value=self.settings.tts_voice)
        ttk.Entry(win, textvariable=voice_var, width=44).pack(padx=16)
        ttk.Label(win, text="界面主题").pack(anchor="w", padx=16, pady=(12, 0))
        theme_var = tk.StringVar(value=core.THEME_LABELS[core.normalize_theme(self.settings.theme)])
        ttk.Combobox(win, textvariable=theme_var, state="readonly", width=30,
                     values=list(core.THEME_LABELS.values())).pack(padx=16, anchor="w")

        def save_settings() -> None:
            self.settings.flash_enabled = flash_var.get()
            self.settings.flash_hz = core.clamp_flash_hz(hz_var.get())
            self.settings.tts_text = text_var.get().strip() or DEFAULT_TTS_TEXT
            self.settings.tts_rate = core.clamp_tts_rate(rate_var.get())
            self.settings.tts_voice = voice_var.get().strip() or "zh-CN-XiaoxiaoNeural"
            self.settings.theme = next(
                (k for k, v in core.THEME_LABELS.items() if v == theme_var.get()),
                core.THEME_NORMAL)
            self.apply_theme()  # 第74轮
            self.save(immediate=True)
            self._set_status("设置已保存。")
            win.destroy()

        ttk.Button(win, text="保存", command=save_settings).pack(pady=(16, 4))
        ttk.Button(win, text="从最近备份恢复数据", command=self.restore_backup_dialog).pack(pady=4)

    def restore_backup_dialog(self) -> None:
        backups = core.list_backups(data_path())
        if not backups:
            messagebox.showinfo(APP_NAME, "还没有备份。程序保存时会自动在 backups 文件夹留备份。")
            return
        if not messagebox.askyesno(
                APP_NAME, f"用最近备份「{os.path.basename(backups[0])}」覆盖当前数据？\n"
                          "当前数据会先自动备份一份，可再恢复回来。"):
            return
        # 第62轮：先取消待写的合并保存，防它在恢复后把旧内存数据写回覆盖
        if self._save_after_id is not None:
            self.after_cancel(self._save_after_id)
            self._save_after_id = None
        self._save_coalescer.cancel()
        ok, msg = core.restore_backup(data_path())
        if not ok:
            messagebox.showerror(APP_NAME, msg)
            return
        _loaded = core.load_all_state(data_path())  # 第63轮：一次解析
        self.students, self.session, self.settings = (
            _loaded["students"], _loaded["session"], _loaded["settings"])
        self.records = _loaded["history"]
        self.profiles, self.current_class = _loaded["profiles"], _loaded["current_class"]
        self.subject_var.set(self.session.subject)
        self.homework_var.set(self.session.homework)
        self.date_var.set(self.session.date)
        self.class_var.set(self.current_class)
        self.history.clear()
        self.refresh()
        self._set_status(msg)

    def _on_close(self) -> None:
        # 第40轮：先保存+决策，保存失败必须确认才退出（取消则留在界面）
        decision = self._dirty.exit_decision(self.save(immediate=True))
        if decision["action"] == "confirm" and not messagebox.askyesno(
                APP_NAME, decision["message"]):
            return
        self.cancel_timer()
        self.close_alert()
        self.tts.stop()
        if self._lock["acquired"]:
            core.release_instance_lock(data_path())
        self.destroy()


def main(argv=None) -> int:
    """入口（第82轮）：--self-test 无界面自检（打包后验证，退出码 0=全过）；
    --version 打印版本；无参数正常开窗。windowed exe 无控制台时 stdout 可能
    为 None，自检报告同时写到程序目录 selftest-result.txt 供查看。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--version" in argv:
        _emit(core.app_title())
        return 0
    if "--self-test" in argv:
        ok, lines = core.run_self_test()
        report = "\n".join(lines)
        _emit(report)
        try:
            out = os.path.join(os.path.dirname(os.path.abspath(data_path())),
                               core.SELFTEST_REPORT_FILENAME)
            with open(out, "w", encoding="utf-8") as f:
                f.write(report + "\n")
        except OSError:
            pass  # 写不了报告文件不影响退出码结论
        return 0 if ok else 1
    app = App()
    app.mainloop()
    return 0


def _emit(text: str) -> None:
    try:
        # Windows 控制台默认 cp1252 时 print 中文会 UnicodeEncodeError，
        # 先把 stdout 切到 utf-8（windowed exe 无 stdout 时 reconfigure 可能抛错，忽略）
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError, AttributeError):
            pass
        print(text)
    except (OSError, ValueError, AttributeError):
        pass  # windowed exe 无 stdout 时静默，靠退出码+报告文件


if __name__ == "__main__":
    sys.exit(main())
