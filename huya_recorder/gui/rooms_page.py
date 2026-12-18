"""直播间列表页面。"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from ..naming import format_duration, human_size
from ..platforms import platform_info, room_native_id, room_platform
from .theme import (
    ACCENT,
    ACCENT_TEXT,
    BG,
    BORDER,
    CARD,
    CARD_HOVER,
    FIELD,
    FONT_FAMILY,
    GREEN,
    MUTED,
    RED,
    TEXT,
    TEXT_SOFT,
    YELLOW,
    font,
)
from .widgets import ScrollableFrame, draw_avatar, open_path, truncate

FILTERS = [
    ("all", "全部"),
    ("live", "直播/轮播"),
    ("recording", "录制中"),
    ("offline", "未开播"),
    ("error", "异常"),
]

STATUS_STYLES: dict[str, tuple[str, str, str]] = {
    "recording": ("录制中", "#FF9AA3", "#2E1B21"),
    "live": ("直播中", GREEN, "#132A20"),
    "replay": ("轮播中", "#C7A5FF", "#211B30"),
    "offline": ("未开播", MUTED, "#1E2A38"),
    "error": ("异常", RED, "#2E1B21"),
    "checking": ("检测中", "#7CBBFF", "#162738"),
}


class RoomCard:
    """单个直播间卡片（非 Frame 子类，内部维护 outer 容器）。"""

    def __init__(self, parent: tk.Misc, app: Any, data: dict[str, Any], settings: dict[str, Any]) -> None:
        self.app = app
        self.manager = app.manager
        self.data = dict(data)
        self._last_data = self.data
        self._last_settings = settings
        self._last_streamer: str | None = None
        self._last_room_id: str = ""
        self._pending_action: str | None = None
        self._last_width = 0
        self._progress_ratio: float | None = None

        self.outer = tk.Frame(
            parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        self.body = tk.Frame(self.outer, bg=CARD)
        self.body.pack(fill="x", padx=16, pady=13)

        self.top = tk.Frame(self.body, bg=CARD)
        self.top.pack(fill="x")
        self.top.grid_columnconfigure(1, weight=1)

        self.avatar = tk.Canvas(
            self.top, width=56, height=56, bg=CARD, highlightthickness=0
        )
        self.avatar.grid(row=0, column=0, rowspan=2, sticky="nw", padx=(0, 14))

        self.info = tk.Frame(self.top, bg=CARD)
        self.info.grid(row=0, column=1, sticky="nsew", padx=(0, 12))

        name_row = tk.Frame(self.info, bg=CARD)
        name_row.pack(fill="x", anchor="w")
        self.name_label = tk.Label(
            name_row, text="", bg=CARD, fg=TEXT, font=font(13, "bold"), anchor="w"
        )
        self.name_label.pack(side="left")
        self.status_pill = tk.Label(
            name_row,
            text="",
            bg="#1E2A38",
            fg=MUTED,
            font=font(9, "bold"),
            padx=8,
            pady=2,
        )
        self.status_pill.pack(side="left", padx=(10, 0))
        self.mode_pill = tk.Label(
            name_row,
            text="",
            bg=CARD_HOVER,
            fg=MUTED,
            font=font(9),
            padx=7,
            pady=2,
        )
        self.mode_pill.pack(side="left", padx=(6, 0))

        self.title_label = tk.Label(
            self.info,
            text="",
            bg=CARD,
            fg=TEXT_SOFT,
            font=font(10),
            anchor="w",
            justify="left",
            wraplength=500,
        )
        self.title_label.pack(fill="x", anchor="w", pady=(6, 0))

        self.meta_label = tk.Label(
            self.info,
            text="",
            bg=CARD,
            fg=MUTED,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=500,
        )
        self.meta_label.pack(fill="x", anchor="w", pady=(6, 0))

        self.error_label = tk.Label(
            self.info,
            text="",
            bg=CARD,
            fg=RED,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=500,
        )
        self.dance_label = tk.Label(
            self.info,
            text="",
            bg=CARD,
            fg=TEXT_SOFT,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=500,
        )

        self.actions = tk.Frame(self.top, bg=CARD)
        self.actions.grid(row=0, column=2, sticky="ne")
        self.primary_btn = ttk.Button(
            self.actions,
            text="等待开播",
            style="Ghost.TButton",
            width=13,
            state="disabled",
            command=self._toggle_recording,
        )
        self.primary_btn.pack(fill="x")
        sub_row = tk.Frame(self.actions, bg=CARD)
        sub_row.pack(fill="x", pady=(7, 0))
        sub_row.grid_columnconfigure(0, weight=1)
        sub_row.grid_columnconfigure(1, weight=1)
        self.open_btn = ttk.Button(
            sub_row,
            text="打开目录",
            style="TinyGhost.TButton",
            command=self._open_folder,
        )
        self.open_btn.grid(row=0, column=0, sticky="ew", padx=(0, 3))
        self.edit_btn = ttk.Button(
            sub_row, text="设置", style="TinyGhost.TButton", command=self._edit
        )
        self.edit_btn.grid(row=0, column=1, sticky="ew", padx=(3, 0))

        # 录制状态条
        self.rec_frame = tk.Frame(self.body, bg=CARD)
        rec_row = tk.Frame(self.rec_frame, bg=CARD)
        rec_row.pack(fill="x")
        self.rec_dot = tk.Label(
            rec_row, text="●", bg=CARD, fg=RED, font=(FONT_FAMILY, 10)
        )
        self.rec_dot.pack(side="left")
        self.rec_label = tk.Label(
            rec_row,
            text="",
            bg=CARD,
            fg=TEXT_SOFT,
            font=font(9),
            anchor="w",
        )
        self.rec_label.pack(side="left", padx=(6, 0))
        self.progress = tk.Canvas(
            self.rec_frame, height=5, bg=CARD, highlightthickness=0, bd=0
        )
        self.progress.bind("<Configure>", lambda _e: self._redraw_progress())
        self._rec_shown = False

        self.outer.bind("<Configure>", self._on_configure)
        self.update(data, settings)

    # ------------------------------------------------------------- look/layout
    def _on_configure(self, event: tk.Event) -> None:
        width = max(1, int(event.width))
        if width == self._last_width:
            return
        self._last_width = width
        wrap = max(240, width - 310)
        for label in (
            self.title_label,
            self.meta_label,
            self.error_label,
            self.dance_label,
        ):
            label.configure(wraplength=wrap)

    def _redraw_progress(self) -> None:
        ratio = self._progress_ratio
        if ratio is None:
            return
        self.progress.delete("all")
        width = max(10, self.progress.winfo_width())
        height = 5
        self.progress.create_rectangle(0, 0, width, height, fill=BORDER, outline="")
        fill_width = int(width * max(0.0, min(1.0, ratio)))
        if fill_width > 0:
            self.progress.create_rectangle(
                0, 0, max(2, fill_width), height, fill=ACCENT, outline=""
            )

    def _compute_progress(
        self, recording: dict[str, Any], settings: dict[str, Any]
    ) -> float | None:
        ratios: list[float] = []
        try:
            size_limit = int(settings.get("segment_size_mb") or 0)
            minutes_limit = float(settings.get("segment_minutes") or 0)
            size = float(recording.get("size") or 0)
            elapsed = float(recording.get("segment_duration") or 0)
        except (TypeError, ValueError):
            return None
        if size_limit > 0:
            ratios.append(size / (size_limit * 1024 * 1024))
        if minutes_limit > 0:
            ratios.append(elapsed / (minutes_limit * 60))
        if not ratios:
            return None
        return max(ratios)

    # ------------------------------------------------------------------ update
    def update(self, data: dict[str, Any], settings: dict[str, Any]) -> None:
        self.data = dict(data)
        self._last_data = self.data
        self._last_settings = settings
        room_id = str(data.get("room_id") or "")
        streamer = str(data.get("streamer") or "未知主播")
        status = str(data.get("status") or "checking")
        is_recording = bool(data.get("is_recording"))
        live_status = str(data.get("live_status") or "unknown")

        self.name_label.configure(text=truncate(streamer, 26))
        title = truncate(data.get("title") or "（暂无直播标题）", 66)
        self.title_label.configure(text=title)
        if streamer != self._last_streamer or room_id != self._last_room_id:
            draw_avatar(self.avatar, streamer, room_id, size=56)
            self._last_streamer = streamer
            self._last_room_id = room_id

        status_key = "recording" if is_recording else status
        label, fg, bg = STATUS_STYLES.get(status_key, STATUS_STYLES["checking"])
        self.status_pill.configure(text=label, fg=fg, bg=bg)

        if bool(data.get("manual_paused")):
            self.mode_pill.configure(text="自动暂停", fg=YELLOW, bg="#2E2918")
            if self.mode_pill.winfo_manager() != "pack":
                self.mode_pill.pack(side="left", padx=(6, 0))
        elif bool(data.get("manual_force")):
            self.mode_pill.configure(text="手动", fg="#7CBBFF", bg="#172A3D")
            if self.mode_pill.winfo_manager() != "pack":
                self.mode_pill.pack(side="left", padx=(6, 0))
        elif bool(data.get("auto_record")):
            if bool(data.get("dance_mode")):
                self.mode_pill.configure(text="仅跳舞", fg="#FFB463", bg="#322417")
            else:
                self.mode_pill.configure(text="自动", fg=MUTED, bg="#223044")
            if self.mode_pill.winfo_manager() != "pack":
                self.mode_pill.pack(side="left", padx=(6, 0))
        else:
            if self.mode_pill.winfo_manager() == "pack":
                self.mode_pill.pack_forget()

        quality = str(data.get("quality") or "auto")
        cdn = str(data.get("cdn") or "auto")
        quality_label = "自动" if quality == "auto" else quality
        cdn_label = "自动" if cdn == "auto" else cdn
        checked = data.get("last_checked") or 0
        if checked:
            try:
                checked_text = time.strftime("%H:%M:%S", time.localtime(float(checked)))
            except (TypeError, ValueError, OSError):
                checked_text = "—"
        else:
            checked_text = "等待首次检查"
        platform_name = platform_info(
            str(data.get("platform") or room_platform(room_id))
        ).name
        native = room_native_id(room_id, data.get("platform"))
        self.meta_label.configure(
            text=f"{platform_name} · 房间 {native} · 画质 {quality_label} · 线路 {cdn_label} · 检查 {checked_text}"
        )

        error = str(data.get("error") or "").strip()
        if error and not is_recording:
            count = int(data.get("consecutive_errors") or 0)
            prefix = f"连续 {count} 次错误：" if count > 1 else "错误："
            self.error_label.configure(text=truncate(prefix + error, 74))
            if self.error_label.winfo_manager() != "pack":
                self.error_label.pack(fill="x", anchor="w", pady=(3, 0))
        else:
            if self.error_label.winfo_manager() == "pack":
                self.error_label.pack_forget()

        dance = data.get("dance") or {}
        show_dance = (
            bool(data.get("dance_mode"))
            and live_status == "live"
            and not is_recording
        )
        if show_dance:
            running = bool(dance.get("running"))
            dancing = bool(dance.get("dancing"))
            reason = str(dance.get("reason") or "").strip()
            progress = float(dance.get("progress") or 0.0)
            if not running:
                text = "跳舞检测：等待启动…"
            elif reason:
                text = f"跳舞检测：{reason}"
            else:
                text = "跳舞检测中…"
            if progress > 0 and not dancing:
                text += f"（{min(99, int(progress * 100))}%）"
            self.dance_label.configure(
                text=truncate(text, 74), fg=GREEN if dancing else TEXT_SOFT
            )
            if self.dance_label.winfo_manager() != "pack":
                self.dance_label.pack(fill="x", anchor="w", pady=(3, 0))
        elif self.dance_label.winfo_manager() == "pack":
            self.dance_label.pack_forget()

        self._update_primary(status, live_status, is_recording)
        self._update_recording(data, settings, is_recording)

    def _update_primary(self, status: str, live_status: str, is_recording: bool) -> None:
        if self._pending_action is not None:
            return
        can_start = bool(self.data.get("can_start"))
        if is_recording:
            self.primary_btn.configure(
                text="停止录制", style="Danger.TButton", state="normal"
            )
        elif can_start:
            self.primary_btn.configure(
                text="开始录制", style="Accent.TButton", state="normal"
            )
        elif live_status == "replay" and not bool(self.data.get("record_replay")):
            self.primary_btn.configure(
                text="轮播未录制", style="Ghost.TButton", state="disabled"
            )
        elif status in ("offline",) or live_status == "offline":
            self.primary_btn.configure(
                text="等待开播", style="Ghost.TButton", state="disabled"
            )
        elif status == "checking":
            self.primary_btn.configure(
                text="检测中…", style="Ghost.TButton", state="disabled"
            )
        else:
            self.primary_btn.configure(
                text="暂不可录", style="Ghost.TButton", state="disabled"
            )

    def _update_recording(
        self, data: dict[str, Any], settings: dict[str, Any], is_recording: bool
    ) -> None:
        recording = data.get("recording") or {}
        if not is_recording:
            if self._rec_shown:
                self.rec_frame.pack_forget()
                self._rec_shown = False
            return
        if not self._rec_shown:
            self.rec_frame.pack(fill="x", pady=(11, 0))
            self._rec_shown = True

        duration = format_duration(float(recording.get("duration") or 0))
        seg_duration = format_duration(float(recording.get("segment_duration") or 0))
        size = human_size(float(recording.get("size") or 0))
        quality = str(recording.get("quality") or data.get("quality") or "")
        quality_label = "自动" if not quality or quality == "auto" else quality
        cdn = str(recording.get("cdn") or data.get("cdn") or "")
        cdn_label = "自动" if not cdn or cdn == "auto" else cdn
        parts = [
            f"录制中 {duration}",
            f"本段 {seg_duration}",
            size,
            quality_label,
        ]
        if cdn_label:
            parts.append(cdn_label)
        self.rec_label.configure(text=truncate(" · ".join(parts), 76))

        ratio = self._compute_progress(recording, settings)
        self._progress_ratio = ratio
        if ratio is None:
            if self.progress.winfo_manager() == "pack":
                self.progress.pack_forget()
        else:
            if self.progress.winfo_manager() != "pack":
                self.progress.pack(fill="x", pady=(8, 0))
            self.progress.update_idletasks()
            self._redraw_progress()

    # ----------------------------------------------------------------- actions
    def _toggle_recording(self) -> None:
        if self._pending_action is not None:
            return
        room_id = str(self.data.get("room_id") or "")
        recording = bool(self.data.get("is_recording"))
        pending = "stop" if recording else "start"
        self._pending_action = pending
        self.primary_btn.configure(
            state="disabled", text="正在停止…" if recording else "正在开始…"
        )
        try:
            if recording:
                self.manager.stop_recording(room_id)
            else:
                self.manager.start_recording(room_id)
        except Exception as exc:  # noqa: BLE001
            self._pending_action = None
            self._update_primary(
                str(self.data.get("status") or ""),
                str(self.data.get("live_status") or ""),
                bool(self.data.get("is_recording")),
            )
            messagebox.showerror("操作失败", str(exc), parent=self.outer.winfo_toplevel())
            return
        self.after(1500, self._finish_pending)
        self.app.request_snapshot()

    def _finish_pending(self) -> None:
        self._pending_action = None
        try:
            if not self.outer.winfo_exists():
                return
        except tk.TclError:
            return
        self._last_data = self.data
        self._update_primary(
            str(self._last_data.get("status") or ""),
            str(self._last_data.get("live_status") or ""),
            bool(self._last_data.get("is_recording")),
        )

    def _open_folder(self) -> None:
        open_path(self.data.get("folder") or "")

    def _edit(self) -> None:
        self.app.open_edit_dialog(str(self.data.get("room_id") or ""))


class RoomsPage(tk.Frame):
    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent, bg=BG)
        self.app = app
        self.manager = app.manager
        self.cards: dict[str, RoomCard] = {}
        self._rooms_by_id: dict[str, dict[str, Any]] = {}
        self._snapshot: dict[str, Any] = {}
        self._layout_sig: tuple[Any, ...] | None = None
        self._filter = "all"
        self._search = ""
        self._apply_after: str | None = None
        self._placeholder = "搜索主播、房间号或标题"
        self._search_placeholder_active = True
        self._empty_mode: str | None = None
        self._empty_frame: tk.Frame | None = None
        self._build()

    # --------------------------------------------------------------------- UI
    def _build(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=28, pady=(22, 0))

        title_row = tk.Frame(header, bg=BG)
        title_row.pack(fill="x")
        title_box = tk.Frame(title_row, bg=BG)
        title_box.pack(side="left")
        tk.Label(
            title_box, text="直播间", bg=BG, fg=TEXT, font=font(21, "bold")
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="自动监控开播、录制直播与轮播，按标题自动分段保存。",
            bg=BG,
            fg=MUTED,
            font=font(9),
        ).pack(anchor="w", pady=(3, 0))

        self.refresh_btn = ttk.Button(
            title_row, text="刷新全部", style="Ghost.TButton", command=self._refresh
        )
        self.refresh_btn.pack(side="right", padx=(10, 0))
        self.add_btn = ttk.Button(
            title_row,
            text="＋ 添加直播间",
            style="Accent.TButton",
            command=self.app.open_add_dialog,
        )
        self.add_btn.pack(side="right")

        filter_row = tk.Frame(header, bg=BG)
        filter_row.pack(fill="x", pady=(15, 0))
        self.search_entry = tk.Entry(
            filter_row,
            width=34,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            font=font(10),
        )
        self.search_entry.pack(side="left", ipady=6)
        self.search_entry.insert(0, self._placeholder)
        self.search_entry.configure(fg=MUTED)
        self.search_entry.bind("<FocusIn>", self._on_search_focus_in)
        self.search_entry.bind("<FocusOut>", self._on_search_focus_out)
        self.search_entry.bind("<KeyRelease>", self._on_search_key)
        self.search_entry.bind("<Escape>", self._on_search_escape)

        chips = tk.Frame(filter_row, bg=BG)
        chips.pack(side="left", padx=(16, 0))
        self.filter_buttons: dict[str, tk.Button] = {}
        for key, label in FILTERS:
            button = tk.Button(
                chips,
                text=label,
                command=lambda k=key: self._set_filter(k),
                bg=CARD,
                fg=TEXT_SOFT,
                activebackground=CARD_HOVER,
                activeforeground=TEXT,
                relief="flat",
                bd=0,
                highlightthickness=0,
                padx=11,
                pady=6,
                font=font(9, "bold"),
                cursor="hand2",
                width=8,
            )
            button.pack(side="left", padx=(0, 6))
            self.filter_buttons[key] = button

        stats = tk.Frame(self, bg=BG)
        stats.pack(fill="x", padx=22, pady=(18, 6))
        for index in range(4):
            stats.grid_columnconfigure(index, weight=1, uniform="stat")
        self.stat_values: dict[str, tk.Label] = {}
        self.stat_subs: dict[str, tk.Label] = {}
        definitions = [
            ("monitor", "监控房间", "全部直播间", "#7CBBFF"),
            ("live", "正在直播", "当前开播中", GREEN),
            ("recording", "正在录制", "录制任务进行中", ACCENT),
            ("files", "录制文件", "本次累计 0 B", "#C7A5FF"),
        ]
        for index, (key, title, subtitle, accent) in enumerate(definitions):
            card = tk.Frame(
                stats, bg=CARD, highlightbackground=BORDER, highlightthickness=1
            )
            card.grid(
                row=0,
                column=index,
                sticky="nsew",
                padx=(0 if index == 0 else 6, 0 if index == 3 else 6),
            )
            inner = tk.Frame(card, bg=CARD)
            inner.pack(fill="x", padx=14, pady=12)
            top = tk.Frame(inner, bg=CARD)
            top.pack(fill="x")
            tk.Label(
                top, text="●", bg=CARD, fg=accent, font=(FONT_FAMILY, 9)
            ).pack(side="left")
            tk.Label(
                top, text=title, bg=CARD, fg=MUTED, font=font(9)
            ).pack(side="left", padx=(5, 0))
            value = tk.Label(
                inner, text="—", bg=CARD, fg=TEXT, font=font(20, "bold"), anchor="w"
            )
            value.pack(fill="x", pady=(2, 0))
            sub = tk.Label(
                inner, text=subtitle, bg=CARD, fg=MUTED, font=font(9), anchor="w"
            )
            sub.pack(fill="x")
            self.stat_values[key] = value
            self.stat_subs[key] = sub

        self.scroll = ScrollableFrame(self, bg=BG)
        self.scroll.pack(fill="both", expand=True, padx=18, pady=(4, 12))

    # --------------------------------------------------------------- searching
    def _on_search_focus_in(self, _event: tk.Event) -> None:
        if self._search_placeholder_active:
            self.search_entry.delete(0, "end")
            self.search_entry.configure(fg=TEXT)
            self._search_placeholder_active = False

    def _on_search_focus_out(self, _event: tk.Event) -> None:
        if not self.search_entry.get().strip():
            self.search_entry.insert(0, self._placeholder)
            self.search_entry.configure(fg=MUTED)
            self._search_placeholder_active = True
            if self._search:
                self._search = ""
                self._schedule_filter_apply()

    def _on_search_key(self, _event: tk.Event) -> None:
        self._schedule_filter_apply()

    def _on_search_escape(self, _event: tk.Event) -> str:
        if self._search_placeholder_active:
            return "break"
        self.search_entry.delete(0, "end")
        self._search = ""
        self._schedule_filter_apply()
        return "break"

    def _current_search(self) -> str:
        if self._search_placeholder_active:
            return ""
        return self.search_entry.get().strip().lower()

    def _schedule_filter_apply(self) -> None:
        if self._apply_after is not None:
            try:
                self.after_cancel(self._apply_after)
            except Exception:  # noqa: BLE001
                pass
        self._apply_after = self.after(120, self._apply_filter)

    def _apply_filter(self) -> None:
        self._apply_after = None
        self._search = self._current_search()
        self._sync_layout(list(self._rooms_by_id.values()))

    def _set_filter(self, key: str) -> None:
        if self._filter == key:
            return
        self._filter = key
        self._style_filter_buttons()
        self._sync_layout(list(self._rooms_by_id.values()))

    def _style_filter_buttons(self) -> None:
        for key, button in self.filter_buttons.items():
            if key == self._filter:
                button.configure(
                    bg=ACCENT, fg=ACCENT_TEXT, activebackground="#FFA13F"
                )
            else:
                button.configure(
                    bg=CARD, fg=TEXT_SOFT, activebackground=CARD_HOVER
                )

    def _clear_filters(self) -> None:
        self._filter = "all"
        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, self._placeholder)
        self.search_entry.configure(fg=MUTED)
        self._search_placeholder_active = True
        self._search = ""
        self._style_filter_buttons()
        self._sync_layout(list(self._rooms_by_id.values()))

    # ------------------------------------------------------------------ refresh
    def _refresh(self) -> None:
        try:
            self.manager.refresh()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("刷新失败", str(exc), parent=self.winfo_toplevel())
            return
        self.refresh_btn.configure(state="disabled", text="刷新中…")
        self.app.request_snapshot()
        self.after(900, self._refresh_done)
        self.after(1800, self.app.request_snapshot)

    def _refresh_done(self) -> None:
        try:
            if self.refresh_btn.winfo_exists():
                self.refresh_btn.configure(state="normal", text="刷新全部")
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ filter
    def _matches(self, room: dict[str, Any]) -> bool:
        keyword = self._search
        if keyword:
            haystack = " ".join(
                str(room.get(key) or "") for key in ("streamer", "room_id", "title")
            ).lower()
            if keyword not in haystack:
                return False
        if self._filter == "all":
            return True
        if self._filter == "live":
            return bool(room.get("is_live")) or str(room.get("live_status")) in (
                "live",
                "replay",
            )
        if self._filter == "recording":
            return bool(room.get("is_recording"))
        if self._filter == "offline":
            return str(room.get("live_status")) == "offline"
        if self._filter == "error":
            return str(room.get("status")) == "error"
        return True

    # ------------------------------------------------------------------- layout
    def _render_empty(self, mode: str) -> None:
        if self._empty_mode == mode and self._empty_frame is not None:
            return
        self._empty_mode = mode
        if self._empty_frame is not None:
            self._empty_frame.destroy()
        frame = tk.Frame(self.scroll.inner, bg=BG)
        self._empty_frame = frame
        content = tk.Frame(frame, bg=BG)
        content.pack(pady=64)
        canvas = tk.Canvas(content, width=72, height=72, bg=BG, highlightthickness=0)
        canvas.pack()
        draw_avatar(canvas, "虎", "empty", size=72)
        if mode == "no_rooms":
            headline = "还没有添加直播间"
            detail = "添加一个直播间，开播后会自动为你录制。"
            button_text = "添加第一个直播间"
            command = self.app.open_add_dialog
        else:
            headline = "没有匹配的直播间"
            detail = "换一个搜索关键词，或者清除当前筛选条件。"
            button_text = "清除筛选"
            command = self._clear_filters
        tk.Label(
            content, text=headline, bg=BG, fg=TEXT, font=font(15, "bold")
        ).pack(pady=(14, 0))
        tk.Label(
            content, text=detail, bg=BG, fg=MUTED, font=font(10)
        ).pack(pady=(6, 0))
        ttk.Button(
            content, text=button_text, style="Accent.TButton", command=command
        ).pack(pady=(16, 0))

    def _sync_layout(self, rooms: list[dict[str, Any]]) -> None:
        rooms = list(rooms)
        room_ids = [str(room.get("room_id") or "") for room in rooms]
        id_set = set(room_ids)
        for rid in list(self.cards):
            if rid not in id_set:
                card = self.cards.pop(rid)
                card.outer.destroy()
        settings = self._snapshot.get("settings") or {}
        for room in rooms:
            rid = str(room.get("room_id") or "")
            if rid and rid not in self.cards:
                self.cards[rid] = RoomCard(self.scroll.inner, self.app, room, settings)
            if rid in self.cards:
                self.cards[rid].update(room, settings)

        visible = [
            str(room.get("room_id") or "")
            for room in rooms
            if self._matches(room)
        ]
        empty_mode = "none" if visible else ("no_rooms" if not rooms else "no_matches")
        sig = (tuple(room_ids), tuple(visible), empty_mode)
        if sig == self._layout_sig:
            return
        self._layout_sig = sig
        for card in self.cards.values():
            card.outer.pack_forget()
        if self._empty_frame is not None:
            self._empty_frame.pack_forget()
        for rid in visible:
            card = self.cards.get(rid)
            if card is not None:
                card.outer.pack(fill="x", padx=4, pady=5)
        if empty_mode != "none":
            self._render_empty(empty_mode)
            if self._empty_frame is not None:
                self._empty_frame.pack(fill="x", pady=(40, 10))

    # --------------------------------------------------------------- snapshots
    def _update_stats(self, snapshot: dict[str, Any]) -> None:
        counts = snapshot.get("counts") or {}
        stats = snapshot.get("stats") or {}
        monitor = int(counts.get("monitor") or 0)
        live = int(counts.get("live") or 0)
        recording = int(counts.get("recording") or 0)
        errors = int(counts.get("error") or 0)
        files = int(stats.get("files") or 0)
        total_bytes = float(stats.get("bytes") or 0)

        self.stat_values["monitor"].configure(text=str(monitor))
        self.stat_values["live"].configure(text=str(live))
        self.stat_values["recording"].configure(text=str(recording))
        self.stat_values["files"].configure(text=str(files))
        self.stat_subs["files"].configure(text=f"本次累计 {human_size(total_bytes)}")
        if errors:
            self.stat_subs["monitor"].configure(text=f"{errors} 个异常", fg=RED)
        else:
            self.stat_subs["monitor"].configure(text="全部直播间", fg=MUTED)
        self.filter_buttons["error"].configure(
            text=f"异常 {errors}" if errors else "异常"
        )

    def apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        self._snapshot = snapshot
        rooms = list(snapshot.get("rooms") or [])
        self._rooms_by_id = {
            str(room.get("room_id") or ""): room for room in rooms if room.get("room_id")
        }
        self._update_stats(snapshot)
        self._sync_layout(rooms)

    # ---------------------------------------------------------------- lifecycle
    def on_show(self) -> None:
        self.scroll.enable_wheel()

    def on_hide(self) -> None:
        self.scroll.disable_wheel()
