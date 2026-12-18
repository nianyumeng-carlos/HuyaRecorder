"""添加直播间 / 编辑直播间 对话框。"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from ..models import RoomInfo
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
    SURFACE,
    TEXT,
    TEXT_SOFT,
    YELLOW,
    apply_dark_titlebar,
    font,
)
from .widgets import center_window, draw_avatar, open_path, truncate

AUTO_LABEL = "自动选择"
RECORD_MODE_ALWAYS = "全程录制"
RECORD_MODE_DANCE = "仅跳舞时录制"
RECORD_MODE_VALUES = [RECORD_MODE_ALWAYS, RECORD_MODE_DANCE]


def _status_palette(status: str) -> tuple[str, str]:
    if status == "live":
        return "直播中", GREEN
    if status == "replay":
        return "轮播中", "#C7A5FF"
    return "未开播", MUTED


class AddRoomDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, manager: Any) -> None:
        super().__init__(parent)
        self.title("添加直播间")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.manager = manager
        self.info: RoomInfo | None = None
        self.room: Any = None
        self._busy = False
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._placeholder = "输入直播间链接或 平台:房间号，例如 douyu:9999"
        self._placeholder_active = True
        self._closed = False
        self._build()
        center_window(self, parent, 620, 700)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        apply_dark_titlebar(self)
        self.grab_set()
        self.after(80, self._tick)
        self.after(120, self.entry.focus_set)

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=28, pady=22)

        tk.Label(
            wrap, text="添加直播间", bg=BG, fg=TEXT, font=font(17, "bold"), anchor="w"
        ).pack(fill="x")
        tk.Label(
            wrap,
            text="支持虎牙、斗鱼、B站、抖音、TikTok、YouTube、快手、小红书、PandaTV。",
            bg=BG,
            fg=MUTED,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(4, 14))

        row = tk.Frame(wrap, bg=BG)
        row.pack(fill="x")
        self.entry = ttk.Entry(row, font=font(11))
        self.entry.pack(side="left", fill="x", expand=True, ipady=3)
        self.entry.insert(0, self._placeholder)
        self.entry.configure(foreground=MUTED)
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        self.entry.bind("<Return>", lambda _e: self._query())
        self.query_button = ttk.Button(
            row, text="查询直播间", style="Accent.TButton", command=self._query
        )
        self.query_button.pack(side="left", padx=(10, 0))

        self.status_label = tk.Label(
            wrap, text="", bg=BG, fg=MUTED, font=font(9), anchor="w", justify="left"
        )
        self.status_label.pack(fill="x", pady=(7, 8))

        # 预览卡片
        preview = tk.Frame(
            wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        preview.pack(fill="x")
        inner = tk.Frame(preview, bg=CARD)
        inner.pack(fill="x", padx=16, pady=14)
        self.avatar = tk.Canvas(
            inner, width=52, height=52, bg=CARD, highlightthickness=0
        )
        self.avatar.grid(row=0, column=0, rowspan=3, sticky="nw", padx=(0, 14))
        self.name_label = tk.Label(
            inner, text="等待查询", bg=CARD, fg=TEXT, font=font(12, "bold"), anchor="w"
        )
        self.name_label.grid(row=0, column=1, sticky="w")
        self.title_label = tk.Label(
            inner,
            text="查询后在这里预览主播与直播状态",
            bg=CARD,
            fg=TEXT_SOFT,
            font=font(10),
            anchor="w",
            justify="left",
            wraplength=410,
        )
        self.title_label.grid(row=1, column=1, sticky="w", pady=(5, 4))
        self.meta_label = tk.Label(
            inner, text="房间号 —", bg=CARD, fg=MUTED, font=font(9), anchor="w"
        )
        self.meta_label.grid(row=2, column=1, sticky="w")
        self.status_pill = tk.Label(
            inner,
            text="",
            bg=CARD,
            fg=MUTED,
            font=font(9, "bold"),
            padx=8,
            pady=2,
        )
        self.status_pill.grid(row=0, column=2, sticky="ne", padx=(8, 0))
        inner.grid_columnconfigure(1, weight=1)
        draw_avatar(self.avatar, "虎", "0")

        # 偏好
        tk.Label(
            wrap, text="录制偏好", bg=BG, fg=TEXT, font=font(11, "bold"), anchor="w"
        ).pack(fill="x", pady=(18, 8))
        options = tk.Frame(
            wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        options.pack(fill="x")
        body = tk.Frame(options, bg=CARD)
        body.pack(fill="x", padx=16, pady=12)

        checks = tk.Frame(body, bg=CARD)
        checks.grid(row=0, column=0, columnspan=3, sticky="w")
        self.auto_var = tk.BooleanVar(value=True)
        self.replay_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            checks,
            text="自动监控并录制",
            variable=self.auto_var,
            style="Card.TCheckbutton",
        ).pack(side="left")
        ttk.Checkbutton(
            checks,
            text="同时录制轮播/重播",
            variable=self.replay_var,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(22, 0))

        tk.Label(body, text="录制模式", bg=CARD, fg=TEXT_SOFT, font=font(10)).grid(
            row=1, column=0, sticky="w", pady=(12, 0)
        )
        self.mode_var = tk.StringVar(value=RECORD_MODE_ALWAYS)
        self.mode_combo = ttk.Combobox(
            body,
            textvariable=self.mode_var,
            values=RECORD_MODE_VALUES,
            state="readonly",
            width=24,
        )
        self.mode_combo.grid(row=1, column=1, sticky="w", padx=(14, 0), pady=(12, 0))

        tk.Label(body, text="画质", bg=CARD, fg=TEXT_SOFT, font=font(10)).grid(
            row=2, column=0, sticky="w", pady=(10, 0)
        )
        self.quality_var = tk.StringVar(value=AUTO_LABEL)
        self.quality_combo = ttk.Combobox(
            body,
            textvariable=self.quality_var,
            values=[AUTO_LABEL],
            state="readonly",
            width=24,
        )
        self.quality_combo.grid(row=2, column=1, sticky="w", padx=(14, 0), pady=(10, 0))

        tk.Label(body, text="线路", bg=CARD, fg=TEXT_SOFT, font=font(10)).grid(
            row=3, column=0, sticky="w", pady=(10, 0)
        )
        self.cdn_var = tk.StringVar(value=AUTO_LABEL)
        self.cdn_combo = ttk.Combobox(
            body,
            textvariable=self.cdn_var,
            values=[AUTO_LABEL],
            state="readonly",
            width=24,
        )
        self.cdn_combo.grid(row=3, column=1, sticky="w", padx=(14, 0), pady=(10, 0))
        tk.Label(
            body,
            text="线路保持“自动选择”时，会按线路优先级自动尝试可用 CDN。\n"
            "“仅跳舞时录制”会先用低画质检测动作，确认跳舞后才开始录制。",
            bg=CARD,
            fg=MUTED,
            font=font(9),
            justify="left",
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))

        # 底部按钮
        footer = tk.Frame(wrap, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(20, 0))
        self.add_button = ttk.Button(
            footer, text="添加到列表", style="Accent.TButton", command=self._add, state="disabled"
        )
        self.add_button.pack(side="right")
        ttk.Button(footer, text="取消", style="Ghost.TButton", command=self._cancel).pack(
            side="right", padx=(0, 10)
        )

    # ---------------------------------------------------------- placeholder
    def _on_focus_in(self, _event: tk.Event) -> None:
        if self._placeholder_active:
            self.entry.delete(0, "end")
            self.entry.configure(foreground=TEXT)
            self._placeholder_active = False

    def _on_focus_out(self, _event: tk.Event) -> None:
        if not self.entry.get().strip():
            self.entry.insert(0, self._placeholder)
            self.entry.configure(foreground=MUTED)
            self._placeholder_active = True

    def _current_ref(self) -> str:
        text = self.entry.get().strip()
        if self._placeholder_active or text == self._placeholder:
            return ""
        return text

    # ------------------------------------------------------------- querying
    def _set_status(self, text: str, color: str = MUTED) -> None:
        self.status_label.configure(text=truncate(text, 110), fg=color)

    def _query(self) -> None:
        if self._busy:
            return
        ref = self._current_ref()
        if not ref:
            self._set_status("请输入直播间链接或房间号。", YELLOW)
            self.entry.focus_set()
            return
        self._busy = True
        self.info = None
        self.add_button.configure(state="disabled")
        self.query_button.configure(state="disabled")
        self._reset_preview()
        self._set_status("正在查询直播间信息，请稍候…", MUTED)
        self.entry.configure(state="disabled")

        def worker() -> None:
            try:
                info = self.manager.resolve_room(ref)
            except Exception as exc:  # noqa: BLE001
                self._queue.put(("error", exc))
            else:
                self._queue.put(("ok", info))

        threading.Thread(target=worker, name="gui-resolve-room", daemon=True).start()

    def _reset_preview(self) -> None:
        draw_avatar(self.avatar, "直", "0")
        self.name_label.configure(text="等待查询")
        self.title_label.configure(text="查询后在这里预览主播与直播状态")
        self.meta_label.configure(text="房间号 —")
        self.status_pill.configure(text="", bg=CARD, fg=MUTED)

    def _tick(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "ok":
                    self._on_query_ok(payload)
                else:
                    self._on_query_error(payload)
        except queue.Empty:
            pass
        self.after(100, self._tick)

    def _finish_query(self) -> None:
        self._busy = False
        self.query_button.configure(state="normal")
        self.entry.configure(state="normal")

    def _on_query_ok(self, info: RoomInfo) -> None:
        self._finish_query()
        self.info = info
        name = info.streamer or "未知主播"
        status_text, color = _status_palette(info.status)
        platform = platform_info(info.platform)
        native = info.native_id or room_native_id(info.room_id)
        draw_avatar(self.avatar, platform.glyph or name, info.room_id)
        self.name_label.configure(text=truncate(name, 28))
        self.title_label.configure(text=truncate(info.title or "（无标题）", 46))
        self.meta_label.configure(
            text=f"{platform.name} · 房间 {native} · {len(info.lines)} 条线路 · {len(info.qualities)} 种画质"
        )
        self.status_pill.configure(text=status_text, fg=color)

        quality_names: list[str] = []
        for quality in info.qualities:
            if quality.name not in quality_names:
                quality_names.append(quality.name)
        cdn_names: list[str] = []
        for line in info.lines:
            if line.cdn not in cdn_names:
                cdn_names.append(line.cdn)

        self.quality_combo.configure(values=[AUTO_LABEL] + quality_names)
        self.cdn_combo.configure(values=[AUTO_LABEL] + cdn_names)
        settings = self.manager.get_settings()
        preferred_quality = (settings.default_quality or "auto").strip()
        preferred_cdn = (settings.prefer_cdn or "auto").strip()
        self.quality_var.set(
            preferred_quality if preferred_quality in quality_names else AUTO_LABEL
        )
        self.cdn_var.set(preferred_cdn if preferred_cdn in cdn_names else AUTO_LABEL)
        self.add_button.configure(state="normal")

        if info.status == "offline":
            self._set_status("直播间当前未开播，添加后会持续监控，开播时自动录制。", MUTED)
        elif info.status == "replay":
            self._set_status("直播间当前为轮播；如需录制，请勾选“同时录制轮播/重播”。", MUTED)
        elif not info.lines:
            self._set_status("当前为直播状态，但未获取到可用直播流（可能是特殊直播）。", YELLOW)
        else:
            self._set_status("查询成功，请确认录制偏好后添加到列表。", GREEN)

    def _on_query_error(self, exc: BaseException) -> None:
        self._finish_query()
        self.info = None
        self._reset_preview()
        self.add_button.configure(state="disabled")
        message = str(exc) or exc.__class__.__name__
        self._set_status(f"查询失败：{message}", RED)

    # ---------------------------------------------------------------- actions
    def _add(self) -> None:
        if self.info is None or self._busy:
            return
        quality = self.quality_var.get()
        quality = "auto" if quality == AUTO_LABEL else quality
        cdn = self.cdn_var.get()
        cdn = "auto" if cdn == AUTO_LABEL else cdn
        try:
            room = self.manager.add_room(
                self.info,
                auto_record=bool(self.auto_var.get()),
                quality=quality,
                cdn=cdn,
                record_replay=bool(self.replay_var.get()),
                record_mode=(
                    "dance" if self.mode_var.get() == RECORD_MODE_DANCE else "always"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"添加失败：{exc}", RED)
            return
        self.room = room
        self._close()

    def _cancel(self) -> None:
        self._close()

    def _close(self) -> None:
        self._closed = True
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()

    def show(self) -> Any:
        self.wait_window(self)
        return self.room


class EditRoomDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        manager: Any,
        data: dict[str, Any],
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.title("直播间设置")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.manager = manager
        self.data = data
        self.room_id = str(data.get("room_id") or "")
        self._on_changed = on_changed
        self._closed = False
        self._build()
        center_window(self, parent, 590, 610)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        apply_dark_titlebar(self)
        self.grab_set()

    def _build(self) -> None:
        data = self.data
        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=28, pady=22)

        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x")
        avatar = tk.Canvas(head, width=52, height=52, bg=BG, highlightthickness=0)
        avatar.pack(side="left", padx=(0, 14))
        platform = platform_info(room_platform(self.room_id))
        draw_avatar(avatar, platform.glyph or data.get("streamer") or "直", self.room_id)
        title_box = tk.Frame(head, bg=BG)
        title_box.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_box,
            text=truncate(data.get("streamer") or "未知主播", 28),
            bg=BG,
            fg=TEXT,
            font=font(15, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            title_box,
            text=f"{platform.name} · 房间 {room_native_id(self.room_id)}",
            bg=BG,
            fg=MUTED,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))
        tk.Label(
            wrap,
            text=truncate(data.get("title") or "（暂无直播标题）", 48),
            bg=CARD,
            fg=TEXT_SOFT,
            font=font(10),
            anchor="w",
            justify="left",
            padx=12,
            pady=9,
            wraplength=510,
        ).pack(fill="x", pady=(14, 16))

        section = tk.Frame(
            wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        section.pack(fill="x")
        body = tk.Frame(section, bg=CARD)
        body.pack(fill="x", padx=16, pady=12)

        checks = tk.Frame(body, bg=CARD)
        checks.grid(row=0, column=0, columnspan=2, sticky="w")
        self.auto_var = tk.BooleanVar(value=bool(data.get("auto_record", True)))
        self.replay_var = tk.BooleanVar(value=bool(data.get("record_replay", False)))
        ttk.Checkbutton(
            checks, text="自动监控并录制", variable=self.auto_var, style="Card.TCheckbutton"
        ).pack(side="left")
        ttk.Checkbutton(
            checks,
            text="同时录制轮播/重播",
            variable=self.replay_var,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(22, 0))

        qualities = [str(item) for item in (data.get("qualities") or []) if item]
        cdns = [str(item) for item in (data.get("cdns") or []) if item]
        current_quality = str(data.get("quality") or "auto")
        current_cdn = str(data.get("cdn") or "auto")
        if current_quality != "auto" and current_quality not in qualities:
            qualities.append(current_quality)
        if current_cdn != "auto" and current_cdn not in cdns:
            cdns.append(current_cdn)

        tk.Label(body, text="录制模式", bg=CARD, fg=TEXT_SOFT, font=font(10)).grid(
            row=1, column=0, sticky="w", pady=(13, 0)
        )
        current_mode = str(data.get("record_mode") or "always")
        self.mode_var = tk.StringVar(
            value=RECORD_MODE_DANCE if current_mode == "dance" else RECORD_MODE_ALWAYS
        )
        self.mode_combo = ttk.Combobox(
            body,
            textvariable=self.mode_var,
            values=RECORD_MODE_VALUES,
            state="readonly",
            width=26,
        )
        self.mode_combo.grid(row=1, column=1, sticky="w", padx=(14, 0), pady=(13, 0))

        tk.Label(body, text="录制画质", bg=CARD, fg=TEXT_SOFT, font=font(10)).grid(
            row=2, column=0, sticky="w", pady=(10, 0)
        )
        self.quality_var = tk.StringVar(
            value=AUTO_LABEL if current_quality == "auto" else current_quality
        )
        self.quality_combo = ttk.Combobox(
            body,
            textvariable=self.quality_var,
            values=[AUTO_LABEL] + qualities,
            state="readonly",
            width=26,
        )
        self.quality_combo.grid(row=2, column=1, sticky="w", padx=(14, 0), pady=(10, 0))

        tk.Label(body, text="首选线路", bg=CARD, fg=TEXT_SOFT, font=font(10)).grid(
            row=3, column=0, sticky="w", pady=(10, 0)
        )
        self.cdn_var = tk.StringVar(value=AUTO_LABEL if current_cdn == "auto" else current_cdn)
        self.cdn_combo = ttk.Combobox(
            body,
            textvariable=self.cdn_var,
            values=[AUTO_LABEL] + cdns,
            state="readonly",
            width=26,
        )
        self.cdn_combo.grid(row=3, column=1, sticky="w", padx=(14, 0), pady=(10, 0))

        if not qualities and not cdns:
            tk.Label(
                body,
                text="提示：直播间当前未开播时暂无画质/线路列表，可先刷新后再编辑。",
                bg=CARD,
                fg=MUTED,
                font=font(9),
                wraplength=500,
                justify="left",
            ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))

        # 保存目录
        folder = str(data.get("folder") or "")
        box = tk.Frame(
            wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        box.pack(fill="x", pady=(14, 0))
        fbody = tk.Frame(box, bg=CARD)
        fbody.pack(fill="x", padx=16, pady=11)
        tk.Label(fbody, text="录制目录", bg=CARD, fg=TEXT_SOFT, font=font(10)).pack(
            anchor="w"
        )
        path_row = tk.Frame(fbody, bg=CARD)
        path_row.pack(fill="x", pady=(5, 0))
        tk.Label(
            path_row,
            text=truncate(folder or "—", 54),
            bg=CARD,
            fg=MUTED,
            font=font(9),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            path_row,
            text="打开目录",
            style="TinyGhost.TButton",
            command=lambda: open_path(folder),
        ).pack(side="right")

        footer = tk.Frame(wrap, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(20, 0))
        ttk.Button(
            footer, text="移除直播间", style="Remove.TButton", command=self._remove
        ).pack(side="left")
        ttk.Button(
            footer, text="保存设置", style="Accent.TButton", command=self._save
        ).pack(side="right")
        ttk.Button(footer, text="取消", style="Ghost.TButton", command=self._close).pack(
            side="right", padx=(0, 10)
        )

        self.status_label = tk.Label(
            wrap, text="", bg=BG, fg=MUTED, font=font(9), anchor="w"
        )
        self.status_label.pack(side="bottom", fill="x", pady=(8, 0))

    def _save(self) -> None:
        quality = self.quality_var.get()
        quality = "auto" if quality == AUTO_LABEL else quality
        cdn = self.cdn_var.get()
        cdn = "auto" if cdn == AUTO_LABEL else cdn
        try:
            self.manager.update_room(
                self.room_id,
                auto_record=bool(self.auto_var.get()),
                quality=quality,
                cdn=cdn,
                record_replay=bool(self.replay_var.get()),
                record_mode=(
                    "dance" if self.mode_var.get() == RECORD_MODE_DANCE else "always"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"保存失败：{exc}", fg=RED)
            return
        if self._on_changed is not None:
            try:
                self._on_changed()
            except Exception:  # noqa: BLE001
                pass
        self._close()

    def _remove(self) -> None:
        name = self.data.get("streamer") or self.room_id
        if not messagebox.askyesno(
            "移除直播间",
            f"确定从列表中移除「{name}」（房间 {self.room_id}）吗？\n"
            "如果正在录制，当前录制会被停止并保存已录内容。",
            parent=self,
        ):
            return
        try:
            self.manager.remove_room(self.room_id)
        except Exception as exc:  # noqa: BLE001
            self.status_label.configure(text=f"移除失败：{exc}", fg=RED)
            return
        if self._on_changed is not None:
            try:
                self._on_changed()
            except Exception:  # noqa: BLE001
                pass
        self._close()

    def _close(self) -> None:
        self._closed = True
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()

    def show(self) -> None:
        self.wait_window(self)


# 避免未使用告警（保留给未来主题切换使用的颜色）
_ = (ACCENT, ACCENT_TEXT, CARD_HOVER, FIELD, SURFACE)
