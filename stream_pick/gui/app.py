"""图形界面主窗口。"""

from __future__ import annotations

import argparse
import ctypes
import logging
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from .. import APP_DISPLAY_NAME, __version__
from ..app_paths import default_config_path, default_log_dir, resource_path
from ..logging_setup import setup_logging
from ..manager import RecorderManager
from ..naming import human_size
from ..winstartup import migrate_legacy_launch_entry
from .dialogs import AddRoomDialog, EditRoomDialog
from .logs_page import LogsPage
from .rooms_page import RoomsPage
from .settings_page import SettingsPage
from .theme import (
    ACCENT,
    BG,
    BORDER,
    CARD,
    CARD_HOVER,
    GREEN,
    MUTED,
    RED,
    SURFACE,
    TEXT,
    TEXT_SOFT,
    apply_dark_titlebar,
    enable_dpi_awareness,
    font,
    set_app_user_model_id,
    setup_theme,
)
from .widgets import bind_click_recursive, truncate

log = logging.getLogger("stream_pick")

WINDOW_TITLE = "拾流 StreamPick"
MUTEX_NAME = "Local\\StreamPick.GUI.v1"
NAV_ITEMS = [
    ("rooms", "直播间", "rooms"),
    ("settings", "设置", "settings"),
    ("logs", "日志", "logs"),
]

_SINGLE_INSTANCE_HANDLE: Any = None


# -------------------------------------------------------------- native helpers
def _win_message_box(title: str, message: str, flags: int) -> int:
    if sys.platform != "win32":
        return 0
    try:
        user32 = ctypes.windll.user32
        user32.MessageBoxW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint,
        ]
        user32.MessageBoxW.restype = ctypes.c_int
        return int(user32.MessageBoxW(None, message, title, flags))
    except Exception:  # noqa: BLE001
        return 0


def _show_info(message: str, title: str = WINDOW_TITLE) -> None:
    if _win_message_box(title, message, 0x40 | 0x40000 | 0x10000) == 0:
        try:
            print(f"{title}: {message}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass


def _show_error(message: str, title: str = WINDOW_TITLE) -> None:
    if _win_message_box(title, message, 0x10 | 0x40000 | 0x10000) == 0:
        try:
            print(f"{title}: {message}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass


def _show_yes_no(title: str, message: str) -> bool:
    if sys.platform == "win32":
        result = _win_message_box(title, message, 0x4 | 0x30 | 0x40000 | 0x10000)
        if result:
            return result == 6  # IDYES
    return messagebox.askyesno(title, message)


def _acquire_single_instance() -> tuple[bool, Any]:
    if sys.platform != "win32":
        return True, None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.CreateMutexW(None, 0, MUTEX_NAME)
        last_error = ctypes.get_last_error()
        if not handle:
            return True, None
        if last_error == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False, None
        return True, handle
    except Exception:  # noqa: BLE001
        return True, None


def _release_single_instance(handle: Any) -> None:
    if not handle or sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        pass


def _focus_existing_window() -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        pass


def _draw_nav_icon(canvas: tk.Canvas, kind: str, color: str) -> None:
    canvas.delete("all")
    if kind == "rooms":
        for x, y in ((2, 2), (10, 2), (2, 10), (10, 10)):
            canvas.create_rectangle(x, y, x + 6, y + 6, outline=color, width=2)
    elif kind == "settings":
        for y, knob in ((4, 7), (9, 12), (14, 5)):
            canvas.create_line(2, y, 16, y, fill=color, width=1)
            canvas.create_oval(knob - 2, y - 2, knob + 2, y + 2, fill=color, outline=color)
    else:
        canvas.create_rectangle(4, 2, 14, 16, outline=color, width=1)
        for y in (6, 9, 12):
            canvas.create_line(7, y, 11, y, fill=color, width=1)


def _make_tray_image() -> Any:
    from PIL import Image, ImageDraw

    icon_path = resource_path("assets/icon.png")
    if icon_path.is_file():
        try:
            with Image.open(icon_path) as opened:
                return opened.convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:  # noqa: BLE001
            pass
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2, 2, 62, 62), radius=16, fill=(255, 138, 31, 255))
    draw.ellipse((14, 14, 50, 50), fill=(255, 247, 240, 255))
    draw.polygon([(28, 22), (28, 42), (44, 32)], fill=(255, 138, 31, 255))
    return image


class StreamPickApp:
    def __init__(self, root: tk.Tk, config_path: Path, minimized: bool = False) -> None:
        self.root = root
        self.config_path = Path(config_path)
        self.minimized = bool(minimized)
        self.log_dir = default_log_dir(self.config_path)
        self.log_queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self._event_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._tray_queue: queue.Queue[str] = queue.Queue()

        self._quitting = False
        self._shutdown_done = False
        self._force_snapshot = False
        self._tick_after: str | None = None
        self._last_tick_error = 0.0
        self._last_snapshot: dict[str, Any] | None = None
        self._current_page: str | None = None
        self._nav_items: dict[str, dict[str, Any]] = {}
        self._ffmpeg_ready: bool | None = None
        self._window_hidden = False
        self._titlebar_applied = False
        self._dialog_open = False
        self._tray_hint_shown = False
        self._minimize_to_tray = True
        self._notify_enabled = True
        self.tray: Any = None
        self._tray_thread: threading.Thread | None = None
        self._brand_icon: Any = None
        self._brand_icon_source: Any = None
        self._window_icon: Any = None
        self.manager: RecorderManager | None = None

        self._configure_window()
        setup_logging(self.log_dir, ui_sink=self._enqueue_log)
        log.info("启动图形界面（配置：%s）", self.config_path)
        log.info("日志目录：%s", self.log_dir)

        self.manager = RecorderManager(self.config_path, event_hook=self._on_manager_event)
        try:
            settings = self.manager.get_settings()
            self._minimize_to_tray = bool(settings.minimize_to_tray)
            self._notify_enabled = bool(settings.notify)
            try:
                migrate_legacy_launch_entry(bool(settings.launch_at_startup))
            except Exception:  # noqa: BLE001
                log.exception("迁移旧版开机启动项时出错")

            self._build_ui()
            self._create_tray()
            self.root.protocol("WM_DELETE_WINDOW", self._on_close_requested)
            self._bind_shortcuts()
            self._tick()
            self._finalize_startup()
        except Exception:
            self.shutdown()
            raise

    # ---------------------------------------------------------------- logging
    def _enqueue_log(self, levelno: int, text: str) -> None:
        self.log_queue.put((levelno, text))

    def _on_manager_event(self, kind: str, payload: dict[str, Any]) -> None:
        # 管理器/录制线程中调用：只入队，不能直接碰 Tk。
        self._event_queue.put((kind, dict(payload)))

    # ---------------------------------------------------------------- window
    def _configure_window(self) -> None:
        root = self.root
        root.title(WINDOW_TITLE)
        root.configure(bg=BG)
        setup_theme(root)
        width, height = 1180, 760
        try:
            screen_w = root.winfo_screenwidth()
            screen_h = root.winfo_screenheight()
            x = max(20, (screen_w - width) // 2)
            y = max(20, (screen_h - height) // 2 - 20)
            root.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:  # noqa: BLE001
            root.geometry(f"{width}x{height}")
        root.minsize(1060, 680)

        ico = resource_path("assets/icon.ico")
        if ico.is_file():
            try:
                root.iconbitmap(default=str(ico))
            except Exception:  # noqa: BLE001
                pass
        png = resource_path("assets/icon.png")
        if png.is_file():
            try:
                self._window_icon = tk.PhotoImage(file=str(png))
                root.iconphoto(True, self._window_icon)
            except Exception:  # noqa: BLE001
                pass

    def _bind_shortcuts(self) -> None:
        self.root.bind_all("<Control-Key-1>", lambda _e: self.select_page("rooms"))
        self.root.bind_all("<Control-Key-2>", lambda _e: self.select_page("settings"))
        self.root.bind_all("<Control-Key-3>", lambda _e: self.select_page("logs"))

    def _finalize_startup(self) -> None:
        if self.minimized and self.tray is not None:
            self.root.withdraw()
            self._window_hidden = True
            log.info("已最小化启动到系统托盘")
        else:
            if self.minimized and self.tray is None:
                log.warning("系统托盘不可用，无法最小化启动，已显示主窗口")
            self.show_window()

    def show_window(self) -> None:
        try:
            self.root.deiconify()
            try:
                self.root.state("normal")
            except tk.TclError:
                pass
            self.root.lift()
            self._window_hidden = False
            if not self._titlebar_applied:
                self.root.update_idletasks()
                apply_dark_titlebar(self.root)
                self._titlebar_applied = True
                self.root.after(180, self._apply_titlebar)
            self.root.after(40, self._focus_window)
        except tk.TclError:
            pass

    def _apply_titlebar(self) -> None:
        if self._quitting:
            return
        try:
            if self.root.winfo_exists():
                apply_dark_titlebar(self.root)
        except tk.TclError:
            pass

    def _focus_window(self) -> None:
        if self._quitting:
            return
        try:
            if self.root.winfo_exists() and self.root.winfo_viewable():
                self.root.focus_force()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------- tray
    def _create_tray(self) -> None:
        try:
            import pystray
        except Exception as exc:  # noqa: BLE001
            log.warning("系统托盘不可用（缺少 pystray/Pillow）：%s", exc)
            return
        try:
            image = _make_tray_image()
            menu = pystray.Menu(
                pystray.MenuItem(
                    "显示主窗口",
                    lambda _icon, _item: self._tray_queue.put("show"),
                    default=True,
                ),
                pystray.MenuItem(
                    "开始录制所有直播",
                    lambda _icon, _item: self._tray_queue.put("start_all"),
                ),
                pystray.MenuItem(
                    "停止全部录制",
                    lambda _icon, _item: self._tray_queue.put("stop_all"),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "退出",
                    lambda _icon, _item: self._tray_queue.put("quit"),
                ),
            )
            icon = pystray.Icon("StreamPick", image, APP_DISPLAY_NAME, menu)
        except Exception as exc:  # noqa: BLE001
            log.warning("创建系统托盘图标失败：%s", exc)
            return

        self.tray = icon
        self._tray_thread = threading.Thread(
            target=self._run_tray, args=(icon,), name="huya-tray", daemon=True
        )
        self._tray_thread.start()

    def _run_tray(self, icon: Any) -> None:
        try:
            icon.run()
        except Exception as exc:  # noqa: BLE001
            log.warning("系统托盘运行失败：%s", exc)
            self._tray_queue.put("tray_failed")

    def _stop_tray(self) -> None:
        icon = self.tray
        self.tray = None
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                pass
        thread = self._tray_thread
        self._tray_thread = None
        if thread is not None and thread.is_alive():
            try:
                thread.join(timeout=1.0)
            except Exception:  # noqa: BLE001
                pass

    def _notify(self, title: str, message: str) -> None:
        if not self._notify_enabled:
            return
        tray = self.tray
        if tray is None:
            return
        try:
            tray.notify(message[:220], title[:64])
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------------------- UI build
    def _build_ui(self) -> None:
        self.shell = tk.Frame(self.root, bg=BG)
        self.shell.pack(fill="both", expand=True)

        self._build_sidebar(self.shell)

        self.main_area = tk.Frame(self.shell, bg=BG)
        self.main_area.pack(side="left", fill="both", expand=True)

        self._build_banner()
        self.banner.pack(fill="x")
        self.page_container = tk.Frame(self.main_area, bg=BG)
        self.page_container.pack(fill="both", expand=True)
        self.banner.pack_forget()
        self.page_container.grid_rowconfigure(0, weight=1)
        self.page_container.grid_columnconfigure(0, weight=1)

        self.rooms_page = RoomsPage(self.page_container, self)
        self.settings_page = SettingsPage(self.page_container, self)
        self.logs_page = LogsPage(self.page_container, self)
        self.pages = {
            "rooms": self.rooms_page,
            "settings": self.settings_page,
            "logs": self.logs_page,
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

        self._current_page = None
        self.select_page("rooms")

    def _build_sidebar(self, parent: tk.Misc) -> None:
        self.sidebar = tk.Frame(parent, bg=SURFACE, width=214)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=SURFACE)
        brand.pack(fill="x", padx=18, pady=(22, 14))
        png = resource_path("assets/icon.png")
        if png.is_file():
            try:
                self._brand_icon_source = tk.PhotoImage(file=str(png))
                self._brand_icon = self._brand_icon_source.subsample(11)
                tk.Label(brand, image=self._brand_icon, bg=SURFACE).pack(
                    side="left", padx=(0, 10)
                )
            except Exception:  # noqa: BLE001
                self._brand_icon = None
        brand_text = tk.Frame(brand, bg=SURFACE)
        brand_text.pack(side="left", fill="x", expand=True)
        tk.Label(
            brand_text,
            text=APP_DISPLAY_NAME,
            bg=SURFACE,
            fg=TEXT,
            font=font(14, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            brand_text,
            text="STREAM PICK",
            bg=SURFACE,
            fg=MUTED,
            font=font(8),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

        tk.Frame(self.sidebar, bg=BORDER, height=1).pack(fill="x", padx=16, pady=(0, 10))

        for key, title, kind in NAV_ITEMS:
            frame = tk.Frame(self.sidebar, bg=SURFACE, height=42)
            frame.pack(fill="x", padx=12, pady=2)
            frame.pack_propagate(False)
            indicator = tk.Frame(frame, bg=SURFACE, width=3)
            indicator.pack(side="left", fill="y")
            canvas = tk.Canvas(
                frame, width=18, height=18, bg=SURFACE, highlightthickness=0
            )
            canvas.pack(side="left", padx=(12, 10))
            label = tk.Label(
                frame,
                text=title,
                bg=SURFACE,
                fg=TEXT_SOFT,
                font=font(10),
                anchor="w",
            )
            label.pack(side="left", fill="x", expand=True)
            self._nav_items[key] = {
                "frame": frame,
                "indicator": indicator,
                "canvas": canvas,
                "label": label,
                "kind": kind,
            }
            self._bind_nav_item(key)
        self._update_nav_styles()

        bottom = tk.Frame(self.sidebar, bg=SURFACE)
        bottom.pack(side="bottom", fill="x", padx=14, pady=(0, 14))
        tk.Frame(bottom, bg=BORDER, height=1).pack(fill="x", pady=(0, 10))
        self.sidebar_summary_label = tk.Label(
            bottom,
            text="直播中 0  ·  录制中 0",
            bg=SURFACE,
            fg=TEXT_SOFT,
            font=font(9),
            anchor="w",
        )
        self.sidebar_summary_label.pack(fill="x", pady=(0, 8))

        self.ffmpeg_row = tk.Frame(bottom, bg=SURFACE)
        self.ffmpeg_row.pack(fill="x", pady=(0, 10))
        self.ffmpeg_dot = tk.Label(
            self.ffmpeg_row, text="●", bg=SURFACE, fg=MUTED, font=font(9)
        )
        self.ffmpeg_dot.pack(side="left")
        self.ffmpeg_status_label = tk.Label(
            self.ffmpeg_row,
            text="正在检测 FFmpeg…",
            bg=SURFACE,
            fg=MUTED,
            font=font(9),
            anchor="w",
        )
        self.ffmpeg_status_label.pack(side="left", padx=(6, 0))
        bind_click_recursive(self.ffmpeg_row, lambda: self.select_page("settings"))
        for widget in (self.ffmpeg_row, self.ffmpeg_dot, self.ffmpeg_status_label):
            widget.configure(cursor="hand2")

        tk.Label(
            bottom,
            text=f"StreamPick v{__version__}\n本地录制 · 文件仅保存在本机",
            bg=SURFACE,
            fg=MUTED,
            font=font(8),
            anchor="w",
            justify="left",
        ).pack(fill="x")

    def _bind_nav_item(self, key: str) -> None:
        item = self._nav_items[key]
        widgets = (item["frame"], item["indicator"], item["canvas"], item["label"])
        for widget in widgets:
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", lambda _e, k=key: self.select_page(k))
            if widget is not item["indicator"]:
                widget.bind(
                    "<Enter>",
                    lambda _e, k=key: self._update_nav_styles(hover=k),
                )
                widget.bind("<Leave>", lambda _e: self._update_nav_styles())

    def _update_nav_styles(self, hover: str | None = None) -> None:
        for key, item in self._nav_items.items():
            active = key == self._current_page
            hovering = key == hover and not active
            bg = CARD if (active or hovering) else SURFACE
            fg = TEXT if (active or hovering) else TEXT_SOFT
            icon_color = ACCENT if active else (TEXT if hovering else MUTED)
            indicator_color = ACCENT if active else bg
            item["frame"].configure(bg=bg)
            item["indicator"].configure(bg=indicator_color)
            item["canvas"].configure(bg=bg)
            _draw_nav_icon(item["canvas"], item["kind"], icon_color)
            item["label"].configure(
                bg=bg,
                fg=fg,
                font=font(10, "bold" if active else "normal"),
            )

    def _build_banner(self) -> None:
        self.banner = tk.Frame(
            self.main_area,
            bg="#2E1B21",
            highlightbackground="#5A2E35",
            highlightthickness=1,
        )
        row = tk.Frame(self.banner, bg="#2E1B21")
        row.pack(fill="x", padx=18, pady=8)
        tk.Label(row, text="●", bg="#2E1B21", fg=RED, font=font(9)).pack(side="left")
        tk.Label(
            row,
            text="未检测到 FFmpeg，无法开始录制。请安装 FFmpeg，或在设置中指定 ffmpeg.exe 的路径。",
            bg="#2E1B21",
            fg="#FFC1C7",
            font=font(9),
            anchor="w",
        ).pack(side="left", fill="x", expand=True, padx=(8, 10))
        ttk.Button(
            row,
            text="前往设置",
            style="TinyGhost.TButton",
            command=lambda: self.select_page("settings"),
        ).pack(side="right")

    # -------------------------------------------------------------- navigation
    def select_page(self, key: str) -> None:
        if key not in getattr(self, "pages", {}):
            return
        if self._current_page == key:
            return
        if self._current_page is not None:
            old = self.pages.get(self._current_page)
            if old is not None:
                try:
                    old.on_hide()
                except Exception:  # noqa: BLE001
                    log.exception("页面隐藏回调失败：%s", self._current_page)
        self._current_page = key
        page = self.pages[key]
        page.tkraise()
        try:
            page.on_show()
        except Exception:  # noqa: BLE001
            log.exception("页面显示回调失败：%s", key)
        self._update_nav_styles()

    # ------------------------------------------------------------ page callbacks
    def request_snapshot(self) -> None:
        if self._quitting:
            return
        self._force_snapshot = True
        if self._tick_after is not None:
            try:
                self.root.after_cancel(self._tick_after)
            except Exception:  # noqa: BLE001
                pass
        try:
            self._tick_after = self.root.after(0, self._tick)
        except tk.TclError:
            self._tick_after = None

    def open_add_dialog(self) -> None:
        if self._quitting or self._dialog_open:
            return
        self._dialog_open = True
        room = None
        try:
            dialog = AddRoomDialog(self.root, self.manager)
            room = dialog.show()
        except Exception as exc:  # noqa: BLE001
            log.exception("打开添加直播间对话框失败")
            messagebox.showerror(APP_DISPLAY_NAME, f"打开添加直播间对话框失败：{exc}", parent=self.root)
        finally:
            self._dialog_open = False
        if room is not None:
            self.request_snapshot()
            self.root.after(800, self.request_snapshot)

    def open_edit_dialog(self, room_id: str) -> None:
        if self._quitting or self._dialog_open:
            return
        snapshot = self._last_snapshot or {}
        data = next(
            (
                room
                for room in snapshot.get("rooms") or []
                if str(room.get("room_id") or "") == str(room_id)
            ),
            None,
        )
        if data is None:
            return
        self._dialog_open = True
        try:
            dialog = EditRoomDialog(
                self.root, self.manager, data, on_changed=self.request_snapshot
            )
            dialog.show()
        except Exception as exc:  # noqa: BLE001
            log.exception("打开直播间设置对话框失败")
            messagebox.showerror(APP_DISPLAY_NAME, f"打开直播间设置失败：{exc}", parent=self.root)
        finally:
            self._dialog_open = False
        self.request_snapshot()

    # ---------------------------------------------------------------- snapshots
    def _tick(self) -> None:
        self._tick_after = None
        if self._quitting:
            return
        try:
            self._process_tray_actions()
            if self._quitting:
                return
            self._drain_events()
            snapshot = self.manager.snapshot()
            self._apply_snapshot(snapshot)
        except Exception:  # noqa: BLE001
            now = time.monotonic()
            if now - self._last_tick_error > 10.0:
                self._last_tick_error = now
                log.exception("刷新界面快照失败")
        if not self._quitting and self.root.winfo_exists():
            try:
                self._tick_after = self.root.after(400, self._tick)
            except tk.TclError:
                self._tick_after = None

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self._event_queue.get_nowait()
            except queue.Empty:
                break
            except Exception:  # noqa: BLE001
                break
            self._force_snapshot = True
            if self._quitting:
                continue
            if kind == "recording_started":
                name = str(payload.get("name") or "主播")
                title = str(payload.get("title") or "未命名直播")
                self._notify("开始录制", f"{name} 开始录制\n{truncate(title, 56)}")
            elif kind == "recording_stopped":
                reason = str(payload.get("reason") or "录制结束")
                if reason == "退出程序":
                    continue
                segments = int(payload.get("segments") or 0)
                if segments <= 0:
                    continue
                name = str(payload.get("name") or "主播")
                total_bytes = float(payload.get("total_bytes") or 0)
                self._notify(
                    "录制结束",
                    f"{name}\n{reason} · {segments} 个分段 · {human_size(total_bytes)}",
                )

    def _apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        if self._quitting:
            return
        self._force_snapshot = False
        self._last_snapshot = snapshot
        settings = snapshot.get("settings") or {}
        self._minimize_to_tray = bool(settings.get("minimize_to_tray", self._minimize_to_tray))
        self._notify_enabled = bool(settings.get("notify", self._notify_enabled))

        try:
            self.rooms_page.apply_snapshot(snapshot)
        except Exception:  # noqa: BLE001
            log.exception("刷新直播间页面失败")
        try:
            self.settings_page.apply_snapshot(snapshot)
        except Exception:  # noqa: BLE001
            log.exception("刷新设置页面失败")

        counts = snapshot.get("counts") or {}
        live = int(counts.get("live") or 0)
        recording = int(counts.get("recording") or 0)
        errors = int(counts.get("error") or 0)
        summary = f"直播中 {live}  ·  录制中 {recording}"
        if errors:
            summary += f"  ·  异常 {errors}"
        self.sidebar_summary_label.configure(text=summary)

        self._set_ffmpeg_display(bool(snapshot.get("ffmpeg_ready")))

    def _set_ffmpeg_display(self, ready: bool) -> None:
        if ready == self._ffmpeg_ready:
            return
        self._ffmpeg_ready = ready
        if ready:
            self.ffmpeg_dot.configure(fg=GREEN)
            self.ffmpeg_status_label.configure(text="FFmpeg 就绪", fg=TEXT_SOFT)
            self.banner.pack_forget()
        else:
            self.ffmpeg_dot.configure(fg=RED)
            self.ffmpeg_status_label.configure(text="未找到 FFmpeg · 点击设置", fg=RED)
            self.banner.pack(fill="x", before=self.page_container)

    # -------------------------------------------------------------- tray actions
    def _process_tray_actions(self) -> None:
        while True:
            try:
                action = self._tray_queue.get_nowait()
            except queue.Empty:
                break
            except Exception:  # noqa: BLE001
                break
            if action == "show":
                self.show_window()
            elif action == "start_all":
                self._start_all_live()
            elif action == "stop_all":
                self._stop_all()
            elif action == "quit":
                self._request_quit()
                if self._quitting:
                    return
            elif action == "tray_failed":
                failed_icon = self.tray
                self.tray = None
                if failed_icon is not None:
                    try:
                        failed_icon.stop()
                    except Exception:  # noqa: BLE001
                        pass
                if self._window_hidden:
                    self.show_window()

    def _start_all_live(self) -> None:
        try:
            self.manager.start_all_live()
        except Exception as exc:  # noqa: BLE001
            log.warning("开始录制所有直播失败：%s", exc)
        self._force_snapshot = True

    def _stop_all(self) -> None:
        try:
            self.manager.stop_all()
        except Exception as exc:  # noqa: BLE001
            log.warning("停止全部录制失败：%s", exc)
        self._force_snapshot = True

    # ----------------------------------------------------------------- closing
    def _on_close_requested(self) -> None:
        if self._quitting:
            return
        if self._minimize_to_tray and self.tray is not None:
            self._hide_to_tray()
        else:
            self._request_quit()

    def _hide_to_tray(self) -> None:
        try:
            self.root.withdraw()
        except tk.TclError:
            return
        self._window_hidden = True
        if self._notify_enabled and not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._notify(APP_DISPLAY_NAME, "程序已最小化到系统托盘，录制会继续进行。")

    def _request_quit(self) -> None:
        if self._quitting:
            return
        recording = 0
        if self._last_snapshot:
            recording = int((self._last_snapshot.get("counts") or {}).get("recording") or 0)
        if recording > 0:
            message = (
                f"当前有 {recording} 个直播间正在录制。\n"
                "退出程序将停止录制，并尽量保存已录内容。\n\n确定要退出吗？"
            )
            try:
                visible = bool(self.root.winfo_exists() and self.root.winfo_viewable())
            except tk.TclError:
                visible = False
            if visible:
                confirmed = messagebox.askyesno(
                    f"退出{APP_DISPLAY_NAME}", message, parent=self.root
                )
            else:
                confirmed = _show_yes_no(f"退出{APP_DISPLAY_NAME}", message)
            if not confirmed:
                return
        self._quitting = True
        self._force_snapshot = False
        if self._tick_after is not None:
            try:
                self.root.after_cancel(self._tick_after)
            except Exception:  # noqa: BLE001
                pass
            self._tick_after = None
        self._stop_tray()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._quitting = True
        if self._tick_after is not None:
            try:
                self.root.after_cancel(self._tick_after)
            except Exception:  # noqa: BLE001
                pass
            self._tick_after = None
        self._stop_tray()
        if self.manager is not None:
            try:
                self.manager.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("关闭录制管理器时出错")
        log.info("%s已退出", APP_DISPLAY_NAME)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="StreamPick",
        description=f"{APP_DISPLAY_NAME} · 多平台直播自动录制工具（图形界面）",
    )
    parser.add_argument("--config", help="配置文件路径（默认为程序目录下的 config.json）")
    parser.add_argument(
        "--minimized", action="store_true", help="启动后最小化到系统托盘"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args, _unknown = parser.parse_known_args(argv)
    if sys.platform == "win32":
        enable_dpi_awareness()
        set_app_user_model_id("StreamPick.GUI")

    global _SINGLE_INSTANCE_HANDLE
    allowed, handle = _acquire_single_instance()
    if not allowed:
        _focus_existing_window()
        _show_info(f"{APP_DISPLAY_NAME}已经在运行中。\n请查看任务栏或系统托盘中的图标。")
        return 0
    _SINGLE_INSTANCE_HANDLE = handle

    config_path = (Path(args.config).expanduser() if args.config else default_config_path())
    config_path = config_path.resolve()

    root = tk.Tk()
    root.withdraw()
    app: StreamPickApp | None = None
    code = 0
    try:
        app = StreamPickApp(root, config_path, minimized=bool(args.minimized))
        root.mainloop()
    except Exception as exc:  # noqa: BLE001
        log.exception("图形界面运行失败：%s", exc)
        _show_error(f"{APP_DISPLAY_NAME}运行失败：\n{exc}")
        code = 1
    finally:
        if app is not None:
            try:
                app.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("退出时发生错误")
        try:
            root.destroy()
        except Exception:  # noqa: BLE001
            pass
        _release_single_instance(_SINGLE_INSTANCE_HANDLE)
        _SINGLE_INSTANCE_HANDLE = None
    return code


if __name__ == "__main__":
    raise SystemExit(main())
