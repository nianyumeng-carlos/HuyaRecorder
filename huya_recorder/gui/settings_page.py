"""设置页面。"""

from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from string import Formatter
from tkinter import filedialog, ttk
from typing import Any

from .. import __version__
from ..app_paths import default_log_dir
from ..config import (
    GlobalSettings,
    normalize_dance_sensitivity,
    normalize_proxy,
)
from ..naming import (
    DEFAULT_FILENAME_TEMPLATE,
    DEFAULT_FOLDER_TEMPLATE,
    make_room_directory,
    make_segment_path,
)
from ..winstartup import set_launch_at_startup
from .theme import (
    ACCENT,
    BG,
    BORDER,
    CARD,
    FIELD,
    GREEN,
    MUTED,
    RED,
    TEXT,
    TEXT_SOFT,
    YELLOW,
    font,
    mono,
)
from .widgets import ScrollableFrame, open_path, truncate

FORMAT_OPTIONS: list[tuple[str, str]] = [
    ("flv", "FLV（FLV 原始流，推荐）"),
    ("ts", "TS（MPEG-TS）"),
    ("mkv", "MKV（Matroska）"),
]
FORMAT_DISPLAY = dict(FORMAT_OPTIONS)
AUTO_QUALITY_LABEL = "自动（最高优先级）"
AUTO_CDN_LABEL = "自动（按线路优先级）"
QUALITY_PRESETS = ["原画", "蓝光", "超清", "高清", "流畅"]
CDN_PRESETS = ["TX", "AL", "HW", "SH", "HY"]
COOKIE_BROWSER_OPTIONS = [
    ("", "不读取浏览器"),
    ("chrome", "Chrome"),
    ("edge", "Edge"),
    ("firefox", "Firefox"),
    ("chromium", "Chromium"),
    ("brave", "Brave"),
    ("opera", "Opera"),
    ("vivaldi", "Vivaldi"),
    ("safari", "Safari"),
]
COOKIE_BROWSER_DISPLAY = dict(COOKIE_BROWSER_OPTIONS)
COOKIE_BROWSER_BY_DISPLAY = {label: code for code, label in COOKIE_BROWSER_OPTIONS}
DANCE_SENSITIVITY_OPTIONS = [
    ("low", "低（防误报）"),
    ("normal", "标准（推荐）"),
    ("high", "高（更灵敏）"),
]
DANCE_SENSITIVITY_DISPLAY = dict(DANCE_SENSITIVITY_OPTIONS)
DANCE_SENSITIVITY_BY_DISPLAY = {label: code for code, label in DANCE_SENSITIVITY_OPTIONS}

FOLDER_FIELDS = {"room_id", "streamer"}
FILENAME_FIELDS = {"room_id", "streamer", "title", "start_time", "date", "time", "part"}


class SettingsPage(tk.Frame):
    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent, bg=BG)
        self.app = app
        self.manager = app.manager
        self._settings = self.manager.get_settings()
        self._create_vars(self._settings)
        self._build()
        for var in (
            self.var_record_root,
            self.var_folder_template,
            self.var_filename_template,
            self.var_format,
        ):
            var.trace_add("write", self._update_template_preview)
        self._refresh_choice_values()
        self._update_template_preview()
        self._set_status("修改设置后点击“保存设置”生效。", MUTED)

    # --------------------------------------------------------------- variables
    def _create_vars(self, settings: GlobalSettings) -> None:
        self.var_record_root = tk.StringVar(value=settings.record_root)
        self.var_format = tk.StringVar(
            value=FORMAT_DISPLAY.get(settings.file_format, FORMAT_DISPLAY["flv"])
        )
        self.var_segment_minutes = tk.StringVar(value=str(settings.segment_minutes))
        self.var_segment_size = tk.StringVar(value=str(settings.segment_size_mb))
        self.var_split_title = tk.BooleanVar(value=settings.split_on_title_change)
        self.var_save_cover = tk.BooleanVar(value=settings.save_cover)
        self.var_folder_template = tk.StringVar(value=settings.folder_template)
        self.var_filename_template = tk.StringVar(value=settings.filename_template)
        self.var_quality = tk.StringVar(value=self._display_quality(settings.default_quality))
        self.var_cdn = tk.StringVar(value=self._display_cdn(settings.prefer_cdn))
        self.var_proxy = tk.StringVar(value=settings.proxy)
        self.var_cookies_file = tk.StringVar(value=settings.cookies_file)
        self.var_cookies_browser = tk.StringVar(
            value=COOKIE_BROWSER_DISPLAY.get(
                (settings.cookies_from_browser or "").strip().lower(),
                COOKIE_BROWSER_DISPLAY[""],
            )
        )
        self.var_poll_interval = tk.StringVar(value=str(settings.poll_interval))
        self.var_reconnect_delay = tk.StringVar(value=str(settings.reconnect_delay))
        self.var_stall_timeout = tk.StringVar(value=str(settings.stall_timeout))
        self.var_dance_sensitivity = tk.StringVar(
            value=DANCE_SENSITIVITY_DISPLAY.get(
                normalize_dance_sensitivity(settings.dance_sensitivity),
                DANCE_SENSITIVITY_DISPLAY["normal"],
            )
        )
        self.var_dance_start_seconds = tk.StringVar(value=str(settings.dance_start_seconds))
        self.var_dance_stop_seconds = tk.StringVar(value=str(settings.dance_stop_seconds))
        self.var_ffmpeg_path = tk.StringVar(value=settings.ffmpeg_path)
        self.var_minimize_to_tray = tk.BooleanVar(value=settings.minimize_to_tray)
        self.var_notify = tk.BooleanVar(value=settings.notify)
        self.var_launch_at_startup = tk.BooleanVar(value=settings.launch_at_startup)

    @staticmethod
    def _display_quality(value: str) -> str:
        if not value or value.lower() == "auto":
            return AUTO_QUALITY_LABEL
        return value

    @staticmethod
    def _display_cdn(value: str) -> str:
        if not value or value.lower() == "auto":
            return AUTO_CDN_LABEL
        return value

    def _selected_format(self) -> str:
        display = self.var_format.get().strip()
        for code, label in FORMAT_OPTIONS:
            if display == label:
                return code
        if display in ("flv", "ts", "mkv"):
            return display
        return "flv"

    # ------------------------------------------------------------------- build
    def _build(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=28, pady=(22, 8))
        tk.Label(
            header, text="设置", bg=BG, fg=TEXT, font=font(20, "bold"), anchor="w"
        ).pack(fill="x")
        tk.Label(
            header,
            text="调整录制、命名与运行选项。修改完成后点击底部“保存设置”。",
            bg=BG,
            fg=MUTED,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

        self._build_save_bar()

        self.scroll = ScrollableFrame(self, bg=BG)
        self.scroll.pack(fill="both", expand=True)
        inner = self.scroll.inner

        self._build_recording_section(inner)
        self._build_dance_section(inner)
        self._build_naming_section(inner)
        self._build_stream_section(inner)
        self._build_ffmpeg_section(inner)
        self._build_window_section(inner)
        self._build_paths_section(inner)

        tk.Frame(inner, bg=BG, height=16).pack(fill="x")

    def _build_save_bar(self) -> None:
        bar = tk.Frame(self, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        bar.pack(side="bottom", fill="x", padx=28, pady=(10, 16))
        row = tk.Frame(bar, bg=CARD)
        row.pack(fill="x", padx=16, pady=12)

        self.save_button = ttk.Button(
            row, text="保存设置", style="Accent.TButton", command=self._save
        )
        self.save_button.pack(side="right")
        ttk.Button(
            row, text="填入默认值", style="Ghost.TButton", command=self._reset_defaults
        ).pack(side="right", padx=(0, 8))

        self.status_label = tk.Label(
            row,
            text="",
            bg=CARD,
            fg=MUTED,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=640,
        )
        self.status_label.pack(side="left", fill="x", expand=True, padx=(0, 12))

    def _section(self, parent: tk.Misc, title: str, subtitle: str) -> tk.Frame:
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="x", padx=28, pady=(10, 0))
        tk.Label(
            wrap, text=title, bg=BG, fg=TEXT, font=font(12, "bold"), anchor="w"
        ).pack(fill="x")
        tk.Label(
            wrap,
            text=subtitle,
            bg=BG,
            fg=MUTED,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=760,
        ).pack(fill="x", pady=(2, 7))
        card = tk.Frame(wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x")
        body = tk.Frame(card, bg=CARD)
        body.pack(fill="x", padx=18, pady=11)
        body.grid_columnconfigure(1, weight=1)
        return body

    @staticmethod
    def _control(body: tk.Frame, row: int, label: str) -> tk.Frame:
        tk.Label(
            body, text=label, bg=CARD, fg=TEXT_SOFT, font=font(10), anchor="w"
        ).grid(row=row, column=0, sticky="nw", padx=(0, 18), pady=7)
        ctrl = tk.Frame(body, bg=CARD)
        ctrl.grid(row=row, column=1, sticky="ew", pady=7)
        return ctrl

    @staticmethod
    def _hint(body: tk.Frame, row: int, text: str) -> None:
        tk.Label(
            body,
            text=text,
            bg=CARD,
            fg=MUTED,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=620,
        ).grid(row=row, column=1, sticky="w", pady=(0, 3))

    # ------------------------------------------------------------- sections UI
    def _build_recording_section(self, parent: tk.Misc) -> None:
        body = self._section(
            parent, "录制与保存", "选择录制文件的保存位置、封装格式和自动分段规则。"
        )

        ctrl = self._control(body, 0, "保存目录")
        ttk.Entry(ctrl, textvariable=self.var_record_root, font=font(10)).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            ctrl, text="浏览…", style="Ghost.TButton", command=self._browse_root
        ).pack(side="left", padx=(8, 0))
        ttk.Button(ctrl, text="打开", style="TinyGhost.TButton", command=self._open_root).pack(
            side="left", padx=(6, 0)
        )
        self._hint(body, 1, "相对路径以配置文件所在目录为基准；留空会使用默认目录 recordings。")

        ctrl = self._control(body, 2, "文件格式")
        ttk.Combobox(
            ctrl,
            textvariable=self.var_format,
            values=[label for _code, label in FORMAT_OPTIONS],
            state="readonly",
            width=26,
            font=font(10),
        ).pack(side="left")
        self._hint(body, 3, "所有格式均直接复制直播流，不重新编码，录制时 CPU 占用很低。")

        ctrl = self._control(body, 4, "单文件最长时长")
        ttk.Entry(ctrl, textvariable=self.var_segment_minutes, width=9, font=font(10)).pack(
            side="left"
        )
        tk.Label(
            ctrl, text="分钟（0 表示不限制）", bg=CARD, fg=MUTED, font=font(9)
        ).pack(side="left", padx=(8, 0))

        ctrl = self._control(body, 5, "单文件大小上限")
        ttk.Entry(ctrl, textvariable=self.var_segment_size, width=9, font=font(10)).pack(
            side="left"
        )
        tk.Label(
            ctrl, text="MB（0 表示不限制）", bg=CARD, fg=MUTED, font=font(9)
        ).pack(side="left", padx=(8, 0))
        self._hint(body, 6, "达到任一上限后自动切分为下一个分段文件，直播不会中断。")

        ctrl = self._control(body, 7, "")
        ttk.Checkbutton(
            ctrl,
            text="直播标题变化时自动切分文件",
            variable=self.var_split_title,
            style="Card.TCheckbutton",
        ).pack(anchor="w")
        ctrl = self._control(body, 8, "")
        ttk.Checkbutton(
            ctrl,
            text="开播时保存直播封面到直播间目录",
            variable=self.var_save_cover,
            style="Card.TCheckbutton",
        ).pack(anchor="w")

    def _build_dance_section(self, parent: tk.Misc) -> None:
        body = self._section(
            parent,
            "跳舞检测",
            "仅跳舞模式会先用低画质检测流分析音乐节拍与人体动作；检测数据不写入磁盘，"
            "确认在跳舞后才开始高画质录制。",
        )

        ctrl = self._control(body, 0, "检测灵敏度")
        ttk.Combobox(
            ctrl,
            textvariable=self.var_dance_sensitivity,
            values=[label for _code, label in DANCE_SENSITIVITY_OPTIONS],
            state="readonly",
            width=24,
            font=font(10),
        ).pack(side="left")
        self._hint(
            body,
            1,
            "灵敏度越高越容易触发录制，也越容易被聊天时的肢体动作误触；"
            "建议先用“标准”，再按实际录制效果校准。",
        )

        ctrl = self._control(body, 2, "开始确认时间")
        ttk.Entry(
            ctrl, textvariable=self.var_dance_start_seconds, width=9, font=font(10)
        ).pack(side="left")
        tk.Label(ctrl, text="秒（2–60）", bg=CARD, fg=MUTED, font=font(9)).pack(
            side="left", padx=(8, 0)
        )
        self._hint(
            body,
            3,
            "连续检测到跳舞动作达到该时长后才开始录制；太短容易把聊天动作当成跳舞。",
        )

        ctrl = self._control(body, 4, "结束确认时间")
        ttk.Entry(
            ctrl, textvariable=self.var_dance_stop_seconds, width=9, font=font(10)
        ).pack(side="left")
        tk.Label(ctrl, text="秒（5–300）", bg=CARD, fg=MUTED, font=font(9)).pack(
            side="left", padx=(8, 0)
        )
        self._hint(
            body,
            5,
            "连续未检测到跳舞超过该时长后停止录制；建议 20–40 秒，避免短暂停顿把一次跳舞切成多段。",
        )

    def _build_naming_section(self, parent: tk.Misc) -> None:
        body = self._section(
            parent, "命名规则", "决定录制文件夹与文件名；变量写在英文花括号中，留空会使用默认模板。"
        )

        ctrl = self._control(body, 0, "文件夹模板")
        ttk.Entry(ctrl, textvariable=self.var_folder_template, font=font(10)).pack(fill="x")
        self._hint(body, 1, "可用变量：{room_id} 房间号，{streamer} 主播昵称。")

        ctrl = self._control(body, 2, "文件名模板")
        ttk.Entry(ctrl, textvariable=self.var_filename_template, font=font(10)).pack(fill="x")
        self._hint(
            body,
            3,
            "可用变量：{room_id} 房间号，{streamer} 主播昵称，{title} 直播标题，"
            "{start_time} 开始时间，{date} 日期，{time} 时间，{part} 分段序号。",
        )

        ctrl = self._control(body, 4, "路径预览")
        self.preview_label = tk.Label(
            ctrl,
            text="",
            bg=CARD,
            fg=TEXT_SOFT,
            font=mono(9),
            anchor="w",
            justify="left",
            wraplength=720,
        )
        self.preview_label.pack(fill="x")

    def _build_stream_section(self, parent: tk.Misc) -> None:
        body = self._section(
            parent, "直播流与网络", "控制画质与线路选择、访问代理，以及断流时的自动恢复。"
        )

        ctrl = self._control(body, 0, "默认画质")
        self.quality_combo = ttk.Combobox(
            ctrl, textvariable=self.var_quality, state="normal", width=26, font=font(10)
        )
        self.quality_combo.pack(side="left")
        self._hint(
            body,
            1,
            "自动会按“原画 → 蓝光 → 超清 → 高清 → 流畅”选择最高可用画质；也可直接输入自定义画质名称。",
        )

        ctrl = self._control(body, 2, "首选线路")
        self.cdn_combo = ttk.Combobox(
            ctrl, textvariable=self.var_cdn, state="normal", width=26, font=font(10)
        )
        self.cdn_combo.pack(side="left")
        self._hint(
            body,
            3,
            "可填写 CDN 名称（如 TX、AL、HW）；填写后优先使用该线路，自动时按线路优先级选择。",
        )

        ctrl = self._control(body, 4, "访问代理")
        ttk.Entry(ctrl, textvariable=self.var_proxy, font=font(10)).pack(fill="x")
        self._hint(
            body,
            5,
            "留空表示直连；仅支持 http:// 或 https:// 代理，例如 http://127.0.0.1:7890。",
        )

        ctrl = self._control(body, 6, "开播检查间隔")
        ttk.Entry(ctrl, textvariable=self.var_poll_interval, width=9, font=font(10)).pack(
            side="left"
        )
        tk.Label(ctrl, text="秒（3–3600）", bg=CARD, fg=MUTED, font=font(9)).pack(
            side="left", padx=(8, 0)
        )

        ctrl = self._control(body, 7, "断流重连等待")
        ttk.Entry(ctrl, textvariable=self.var_reconnect_delay, width=9, font=font(10)).pack(
            side="left"
        )
        tk.Label(ctrl, text="秒（1–300）", bg=CARD, fg=MUTED, font=font(9)).pack(
            side="left", padx=(8, 0)
        )

        ctrl = self._control(body, 8, "无数据超时")
        ttk.Entry(ctrl, textvariable=self.var_stall_timeout, width=9, font=font(10)).pack(
            side="left"
        )
        tk.Label(
            ctrl, text="秒（10–600），超过后按断流处理", bg=CARD, fg=MUTED, font=font(9)
        ).pack(side="left", padx=(8, 0))

        ctrl = self._control(body, 9, "cookies 文件")
        ttk.Entry(ctrl, textvariable=self.var_cookies_file, font=font(10)).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            ctrl, text="浏览...", style="Ghost.TButton", command=self._browse_cookies_file
        ).pack(side="left", padx=(8, 0))

        ctrl = self._control(body, 10, "cookies 浏览器")
        self.cookies_browser_combo = ttk.Combobox(
            ctrl,
            textvariable=self.var_cookies_browser,
            values=[label for _, label in COOKIE_BROWSER_OPTIONS],
            state="readonly",
            width=24,
            font=font(10),
        )
        self.cookies_browser_combo.pack(side="left")
        self._hint(
            body,
            11,
            "YouTube、TikTok、小红书等平台可能需要登录 cookies。"
            "可指定 Netscape 格式 cookies.txt，或读取本机浏览器（浏览器需已登录对应平台）。",
        )

    def _build_ffmpeg_section(self, parent: tk.Misc) -> None:
        body = self._section(
            parent, "FFmpeg", "录制 FLV / TS / MKV 需要 FFmpeg；留空时自动在 PATH 与常见目录中查找。"
        )

        ctrl = self._control(body, 0, "FFmpeg 路径")
        ttk.Entry(ctrl, textvariable=self.var_ffmpeg_path, font=font(10)).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            ctrl, text="浏览…", style="Ghost.TButton", command=self._browse_ffmpeg
        ).pack(side="left", padx=(8, 0))
        self._hint(body, 1, "可以填写 ffmpeg.exe 的完整路径；保存后会立即重新检测。")

        ctrl = self._control(body, 2, "检测状态")
        self.ffmpeg_status_label = tk.Label(
            ctrl,
            text="尚未检测",
            bg=CARD,
            fg=MUTED,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=650,
        )
        self.ffmpeg_status_label.pack(fill="x")

    def _build_window_section(self, parent: tk.Misc) -> None:
        body = self._section(
            parent, "窗口、托盘与启动", "控制关闭窗口时的行为、系统通知和开机自启动。"
        )

        ctrl = self._control(body, 0, "")
        ttk.Checkbutton(
            ctrl,
            text="点击关闭按钮时最小化到系统托盘（而不是退出程序）",
            variable=self.var_minimize_to_tray,
            style="Card.TCheckbutton",
        ).pack(anchor="w")

        ctrl = self._control(body, 1, "")
        ttk.Checkbutton(
            ctrl,
            text="开始录制、录制结束或录制出错时发送系统通知",
            variable=self.var_notify,
            style="Card.TCheckbutton",
        ).pack(anchor="w")

        ctrl = self._control(body, 2, "")
        ttk.Checkbutton(
            ctrl,
            text="开机时自动启动（最小化到托盘）",
            variable=self.var_launch_at_startup,
            style="Card.TCheckbutton",
        ).pack(anchor="w")

        self._hint(
            body,
            3,
            "开机启动项写入当前用户注册表（HKCU），无需管理员权限；点击“保存设置”时生效。",
        )

    def _build_paths_section(self, parent: tk.Misc) -> None:
        body = self._section(parent, "配置与日志", "查看配置文件和日志目录，方便备份配置或排查问题。")

        ctrl = self._control(body, 0, "配置文件")
        self.config_path_label = tk.Label(
            ctrl, text="", bg=CARD, fg=TEXT_SOFT, font=mono(9), anchor="w"
        )
        self.config_path_label.pack(side="left", fill="x", expand=True)
        ttk.Button(
            ctrl, text="打开目录", style="TinyGhost.TButton", command=self._open_config_dir
        ).pack(side="left", padx=(8, 0))

        ctrl = self._control(body, 1, "日志目录")
        self.log_path_label = tk.Label(
            ctrl, text="", bg=CARD, fg=TEXT_SOFT, font=mono(9), anchor="w"
        )
        self.log_path_label.pack(side="left", fill="x", expand=True)
        ttk.Button(
            ctrl, text="打开目录", style="TinyGhost.TButton", command=self._open_logs
        ).pack(side="left", padx=(8, 0))

        foot = tk.Frame(parent, bg=BG)
        foot.pack(fill="x", padx=28, pady=(14, 0))
        tk.Label(
            foot,
            text=f"HuyaRecorder v{__version__} · 本地录制，所有文件都保存在本机。",
            bg=BG,
            fg=MUTED,
            font=font(9),
            anchor="w",
        ).pack(fill="x")

    # -------------------------------------------------------------- combos etc
    def _refresh_choice_values(self) -> None:
        qualities = [AUTO_QUALITY_LABEL, *QUALITY_PRESETS]
        current_quality = self.var_quality.get().strip()
        if current_quality and current_quality not in qualities:
            qualities.append(current_quality)
        if hasattr(self, "quality_combo"):
            self.quality_combo.configure(values=qualities)

        cdns = [AUTO_CDN_LABEL, *CDN_PRESETS]
        current_cdn = self.var_cdn.get().strip()
        if current_cdn and current_cdn not in cdns:
            cdns.append(current_cdn)
        if hasattr(self, "cdn_combo"):
            self.cdn_combo.configure(values=cdns)

    def _update_template_preview(self, *_args: Any) -> None:
        if not hasattr(self, "preview_label"):
            return
        try:
            root_text = self.var_record_root.get().strip() or "recordings"
            folder_template = (
                self.var_folder_template.get().strip() or DEFAULT_FOLDER_TEMPLATE
            )
            filename_template = (
                self.var_filename_template.get().strip() or DEFAULT_FILENAME_TEMPLATE
            )
            room_dir = make_room_directory(
                Path(root_text),
                room_id="660000",
                streamer="虎牙主播",
                template=folder_template,
            )
            path = make_segment_path(
                room_dir,
                room_id="660000",
                streamer="虎牙主播",
                title="直播标题示例",
                start=datetime(2026, 1, 2, 3, 4, 5),
                part=1,
                ext=self._selected_format(),
                template=filename_template,
            )
            text = str(path)
        except Exception:
            text = "（模板存在错误，保存时会给出提示）"
        self.preview_label.configure(text=truncate(text, 108))

    # --------------------------------------------------------------- bindings
    def _browse_root(self) -> None:
        current = self.var_record_root.get().strip()
        if current:
            initial = Path(current).expanduser()
            if not initial.is_absolute():
                initial = self.manager.config_path.parent / initial
        else:
            initial = self.manager.record_root()
        if not initial.exists():
            parent = initial
            while parent != parent.parent and not parent.exists():
                parent = parent.parent
            initial = parent
        if initial.is_file():
            initial = initial.parent
        chosen = filedialog.askdirectory(
            parent=self, initialdir=str(initial), title="选择录制保存目录"
        )
        if chosen:
            self.var_record_root.set(chosen)

    def _open_root(self) -> None:
        raw = self.var_record_root.get().strip() or "recordings"
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.manager.config_path.parent / path
        open_path(path)

    def _browse_ffmpeg(self) -> None:
        current = self.var_ffmpeg_path.get().strip()
        initial: Path | None = None
        if current:
            candidate = Path(current).expanduser()
            if candidate.is_file():
                candidate = candidate.parent
            if candidate.is_dir():
                initial = candidate
        options: dict[str, Any] = {
            "parent": self,
            "title": "选择 ffmpeg.exe",
            "filetypes": [
                ("FFmpeg 可执行文件", "ffmpeg.exe"),
                ("可执行文件", "*.exe"),
                ("所有文件", "*.*"),
            ],
        }
        if initial:
            options["initialdir"] = str(initial)
        chosen = filedialog.askopenfilename(**options)
        if chosen:
            self.var_ffmpeg_path.set(chosen)

    def _browse_cookies_file(self) -> None:
        options: dict[str, Any] = {
            "parent": self,
            "title": "选择 cookies.txt",
            "filetypes": [
                ("cookies.txt", "*.txt"),
                ("所有文件", "*.*"),
            ],
        }
        chosen = filedialog.askopenfilename(**options)
        if chosen:
            self.var_cookies_file.set(chosen)

    def _open_config_dir(self) -> None:
        open_path(self.manager.config_path.parent)

    def _log_dir(self) -> Path:
        log_dir = getattr(self.app, "log_dir", None)
        if log_dir:
            return Path(log_dir)
        return default_log_dir(self.manager.config_path)

    def _open_logs(self) -> None:
        open_path(self._log_dir())

    # ---------------------------------------------------------------- actions
    def _set_status(self, text: str, color: str = MUTED) -> None:
        self.status_label.configure(text=text, fg=color)

    def _parse_int(self, var: tk.StringVar, name: str, minimum: int, maximum: int) -> int:
        raw = var.get().strip()
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ValueError(f"“{name}”必须是整数") from None
        if value < minimum or value > maximum:
            raise ValueError(f"“{name}”应在 {minimum}–{maximum} 之间")
        return value

    @staticmethod
    def _validate_template(template: str, allowed: set[str], name: str) -> None:
        if not template:
            raise ValueError(f"{name}不能为空")
        try:
            parsed = list(Formatter().parse(template))
        except ValueError as exc:
            raise ValueError(f"{name}格式有误：{exc}") from None
        for _literal, field_name, format_spec, conversion in parsed:
            if field_name is None:
                continue
            base = field_name.split(".")[0].split("[")[0].strip()
            if base not in allowed:
                raise ValueError(f"{name}包含不支持的变量 {{{field_name}}}")
            if format_spec or conversion:
                raise ValueError(f"{name}不支持格式说明或转换符号")

    def _collect_settings(self) -> GlobalSettings:
        base = self.manager.get_settings()

        record_root = self.var_record_root.get().strip()
        if not record_root:
            raise ValueError("保存目录不能为空")
        folder_template = self.var_folder_template.get().strip()
        filename_template = self.var_filename_template.get().strip()
        self._validate_template(folder_template, FOLDER_FIELDS, "文件夹模板")
        self._validate_template(filename_template, FILENAME_FIELDS, "文件名模板")

        proxy_raw = self.var_proxy.get().strip()
        proxy = normalize_proxy(proxy_raw)
        if proxy and not proxy.lower().startswith(("http://", "https://")):
            raise ValueError("访问代理仅支持 http:// 或 https:// 地址")

        file_format = self._selected_format()
        quality = self.var_quality.get().strip()
        if not quality or quality == AUTO_QUALITY_LABEL or quality.lower() == "auto":
            quality = "auto"
        cdn = self.var_cdn.get().strip()
        if not cdn or cdn == AUTO_CDN_LABEL or cdn.lower() == "auto":
            cdn = "auto"
        sensitivity_display = self.var_dance_sensitivity.get().strip()
        sensitivity = DANCE_SENSITIVITY_BY_DISPLAY.get(sensitivity_display, "normal")
        cookies_browser_display = self.var_cookies_browser.get().strip()
        cookies_from_browser = COOKIE_BROWSER_BY_DISPLAY.get(
            cookies_browser_display, cookies_browser_display.lower()
        )

        return replace(
            base,
            record_root=record_root,
            poll_interval=self._parse_int(self.var_poll_interval, "开播检查间隔", 3, 3600),
            segment_minutes=self._parse_int(self.var_segment_minutes, "单文件最长时长", 0, 20160),
            segment_size_mb=self._parse_int(self.var_segment_size, "单文件大小上限", 0, 2_000_000),
            split_on_title_change=bool(self.var_split_title.get()),
            save_cover=bool(self.var_save_cover.get()),
            default_quality=quality,
            prefer_cdn=cdn,
            reconnect_delay=self._parse_int(self.var_reconnect_delay, "断流重连等待", 1, 300),
            stall_timeout=self._parse_int(self.var_stall_timeout, "无数据超时", 10, 600),
            dance_sensitivity=normalize_dance_sensitivity(sensitivity),
            dance_start_seconds=self._parse_int(
                self.var_dance_start_seconds, "开始确认时间", 2, 60
            ),
            dance_stop_seconds=self._parse_int(
                self.var_dance_stop_seconds, "结束确认时间", 5, 300
            ),
            ffmpeg_path=self.var_ffmpeg_path.get().strip(),
            proxy=proxy,
            cookies_file=self.var_cookies_file.get().strip(),
            cookies_from_browser=cookies_from_browser,
            file_format=file_format,
            folder_template=folder_template,
            filename_template=filename_template,
            minimize_to_tray=bool(self.var_minimize_to_tray.get()),
            notify=bool(self.var_notify.get()),
            launch_at_startup=bool(self.var_launch_at_startup.get()),
        )

    def _save(self) -> None:
        try:
            settings = self._collect_settings()
        except ValueError as exc:
            self._set_status(f"保存失败：{exc}", RED)
            self.bell()
            return

        previous = self.manager.get_settings()
        try:
            set_launch_at_startup(settings.launch_at_startup)
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"保存失败：无法更新开机启动项（{exc}）", RED)
            return

        try:
            self.manager.update_settings(settings)
        except Exception as exc:  # noqa: BLE001
            try:
                set_launch_at_startup(previous.launch_at_startup)
            except Exception:  # noqa: BLE001
                pass
            self._set_status(f"保存失败：{exc}", RED)
            return

        self._settings = settings
        self._refresh_choice_values()
        self._set_status("设置已保存，新的参数会应用到后续录制与开播检查。", GREEN)
        try:
            self.app.request_snapshot()
        except Exception:  # noqa: BLE001
            pass

    def _reset_defaults(self) -> None:
        defaults = GlobalSettings()
        self.var_record_root.set(defaults.record_root)
        self.var_format.set(FORMAT_DISPLAY[defaults.file_format])
        self.var_segment_minutes.set(str(defaults.segment_minutes))
        self.var_segment_size.set(str(defaults.segment_size_mb))
        self.var_split_title.set(defaults.split_on_title_change)
        self.var_save_cover.set(defaults.save_cover)
        self.var_folder_template.set(defaults.folder_template)
        self.var_filename_template.set(defaults.filename_template)
        self.var_quality.set(self._display_quality(defaults.default_quality))
        self.var_cdn.set(self._display_cdn(defaults.prefer_cdn))
        self.var_proxy.set(defaults.proxy)
        self.var_cookies_file.set(defaults.cookies_file)
        self.var_cookies_browser.set(
            COOKIE_BROWSER_DISPLAY.get(
                (defaults.cookies_from_browser or "").strip().lower(),
                COOKIE_BROWSER_DISPLAY[""],
            )
        )
        self.var_poll_interval.set(str(defaults.poll_interval))
        self.var_reconnect_delay.set(str(defaults.reconnect_delay))
        self.var_stall_timeout.set(str(defaults.stall_timeout))
        self.var_dance_sensitivity.set(
            DANCE_SENSITIVITY_DISPLAY.get(
                normalize_dance_sensitivity(defaults.dance_sensitivity),
                DANCE_SENSITIVITY_DISPLAY["normal"],
            )
        )
        self.var_dance_start_seconds.set(str(defaults.dance_start_seconds))
        self.var_dance_stop_seconds.set(str(defaults.dance_stop_seconds))
        self.var_ffmpeg_path.set(defaults.ffmpeg_path)
        self.var_minimize_to_tray.set(defaults.minimize_to_tray)
        self.var_notify.set(defaults.notify)
        self.var_launch_at_startup.set(defaults.launch_at_startup)
        self._refresh_choice_values()
        self._set_status("已填入默认值，点击“保存设置”后生效。", YELLOW)

    # ---------------------------------------------------------------- external
    def apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        if not self.winfo_exists():
            return
        ready = bool(snapshot.get("ffmpeg_ready"))
        ffmpeg_path = str(snapshot.get("ffmpeg_path") or "")
        if ready and ffmpeg_path:
            self.ffmpeg_status_label.configure(
                text=f"● 已找到：{truncate(ffmpeg_path, 80)}", fg=GREEN
            )
        elif ready:
            self.ffmpeg_status_label.configure(text="● 已找到 FFmpeg", fg=GREEN)
        else:
            self.ffmpeg_status_label.configure(
                text="● 未找到 FFmpeg，请安装后重试，或在上方填写 ffmpeg.exe 的完整路径。",
                fg=RED,
            )

        config_path = str(snapshot.get("config_path") or self.manager.config_path)
        self.config_path_label.configure(text=truncate(config_path, 72))
        log_dir = str(self._log_dir())
        self.log_path_label.configure(text=truncate(log_dir, 72))

    def on_show(self) -> None:
        self.scroll.enable_wheel()
        try:
            self.apply_snapshot(self.app.manager.snapshot())
        except Exception:  # noqa: BLE001
            pass

    def on_hide(self) -> None:
        self.scroll.disable_wheel()
