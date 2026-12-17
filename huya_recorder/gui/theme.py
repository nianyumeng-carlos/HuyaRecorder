"""界面配色、ttk 样式与 Windows 外观辅助。"""

from __future__ import annotations

import ctypes
import sys
from typing import Any

FONT_FAMILY = "Microsoft YaHei UI"
MONO_FAMILY = "Cascadia Mono"

BG = "#0E131A"
SURFACE = "#131B25"
CARD = "#18222F"
CARD_ALT = "#1D2938"
CARD_HOVER = "#223044"
BORDER = "#2A3849"
BORDER_LIGHT = "#35475C"
FIELD = "#0D141D"
TEXT = "#EAF0F8"
TEXT_SOFT = "#C4CFDD"
MUTED = "#8796AB"
ACCENT = "#FF8A1F"
ACCENT_HOVER = "#FFA13F"
ACCENT_DARK = "#D96C08"
ACCENT_TEXT = "#1C1206"
GREEN = "#38D391"
RED = "#FF5E6C"
BLUE = "#5AA9FF"
PURPLE = "#B992FF"
YELLOW = "#FFC857"

COLORS = {
    "bg": BG,
    "surface": SURFACE,
    "card": CARD,
    "card_alt": CARD_ALT,
    "card_hover": CARD_HOVER,
    "border": BORDER,
    "border_light": BORDER_LIGHT,
    "field": FIELD,
    "text": TEXT,
    "text_soft": TEXT_SOFT,
    "muted": MUTED,
    "accent": ACCENT,
    "accent_hover": ACCENT_HOVER,
    "accent_dark": ACCENT_DARK,
    "accent_text": ACCENT_TEXT,
    "green": GREEN,
    "red": RED,
    "blue": BLUE,
    "purple": PURPLE,
    "yellow": YELLOW,
}

AVATAR_COLORS = [
    "#FF8A1F",
    "#4AA8FF",
    "#38D391",
    "#B992FF",
    "#FF5E6C",
    "#FFC857",
    "#4FD1C5",
    "#F472B6",
]


def font(size: int = 10, weight: str = "normal") -> tuple[str, int, str]:
    return (FONT_FAMILY, size, weight)


def mono(size: int = 9) -> tuple[str, int]:
    return (MONO_FAMILY, size)


def enable_dpi_awareness() -> None:
    """在创建 Tk 之前调用，避免高分屏下界面被系统位图缩放。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def set_app_user_model_id(app_id: str = "HuyaRecorder.GUI") -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:  # noqa: BLE001
        pass


def apply_dark_titlebar(window: Any) -> None:
    """尽可能让 Windows 10/11 的标题栏使用深色。不支持时静默忽略。"""
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetParent.restype = ctypes.c_void_p
        child = int(window.winfo_id())
        hwnd = user32.GetParent(child) or child
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        value = ctypes.c_int(1)
        for attribute in (20, 19):
            dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:  # noqa: BLE001
        pass


def setup_theme(root: Any) -> None:
    """配置 ttk 控件样式；窗口创建后调用一次。"""
    from tkinter import ttk

    root.configure(bg=BG)
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", ACCENT_TEXT)
    root.option_add("*TCombobox*Listbox.font", f"{{{FONT_FAMILY}}} 10")

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:  # noqa: BLE001
        pass

    style.configure(
        ".",
        background=BG,
        foreground=TEXT,
        fieldbackground=FIELD,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        troughcolor=SURFACE,
        font=font(10),
        focuscolor=ACCENT,
    )
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD)
    style.configure("Surface.TFrame", background=SURFACE)

    # ------------------------------------------------------------- buttons
    style.configure(
        "TButton",
        background=CARD_ALT,
        foreground=TEXT,
        bordercolor=BORDER,
        lightcolor=CARD_ALT,
        darkcolor=CARD_ALT,
        padding=(14, 8),
        relief="flat",
        borderwidth=1,
        font=font(10),
        anchor="center",
    )
    style.map(
        "TButton",
        background=[("disabled", "#202A38"), ("pressed", "#26364A"), ("active", CARD_HOVER)],
        foreground=[("disabled", "#647187")],
        bordercolor=[("active", BORDER_LIGHT)],
        lightcolor=[("active", CARD_HOVER)],
        darkcolor=[("active", CARD_HOVER)],
    )

    style.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground=ACCENT_TEXT,
        bordercolor=ACCENT,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
        font=font(10, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", "#4A3A2A"), ("pressed", ACCENT_DARK), ("active", ACCENT_HOVER)],
        foreground=[("disabled", "#9A8B7B")],
        bordercolor=[("active", ACCENT_HOVER), ("pressed", ACCENT_DARK)],
        lightcolor=[("active", ACCENT_HOVER), ("pressed", ACCENT_DARK)],
        darkcolor=[("active", ACCENT_HOVER), ("pressed", ACCENT_DARK)],
    )

    style.configure(
        "Ghost.TButton",
        background=CARD,
        foreground=TEXT_SOFT,
        bordercolor=BORDER,
        lightcolor=CARD,
        darkcolor=CARD,
        padding=(12, 7),
    )
    style.map(
        "Ghost.TButton",
        background=[("pressed", "#1B2A3C"), ("active", CARD_HOVER)],
        foreground=[("active", TEXT)],
        bordercolor=[("active", BORDER_LIGHT)],
    )

    style.configure(
        "TinyGhost.TButton",
        background=CARD,
        foreground=TEXT_SOFT,
        bordercolor=BORDER,
        padding=(10, 4),
        font=font(9),
    )
    style.map(
        "TinyGhost.TButton",
        background=[("pressed", "#1B2A3C"), ("active", CARD_HOVER)],
        foreground=[("active", TEXT)],
        bordercolor=[("active", BORDER_LIGHT)],
    )

    style.configure(
        "Danger.TButton",
        background="#D93F4C",
        foreground="#FFFFFF",
        bordercolor="#D93F4C",
        lightcolor="#D93F4C",
        darkcolor="#D93F4C",
        font=font(10, "bold"),
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", "#4A2A2E"), ("pressed", "#B02E3A"), ("active", "#E85562")],
        foreground=[("disabled", "#9B777B")],
        bordercolor=[("active", "#E85562")],
        lightcolor=[("active", "#E85562")],
        darkcolor=[("active", "#E85562")],
    )

    style.configure(
        "Remove.TButton",
        background="#2A1A20",
        foreground="#FF8A95",
        bordercolor="#4A2932",
        lightcolor="#2A1A20",
        darkcolor="#2A1A20",
        padding=(12, 7),
    )
    style.map(
        "Remove.TButton",
        background=[("active", "#3A232B"), ("pressed", "#22141A")],
        foreground=[("active", "#FFB0B8")],
    )

    style.configure(
        "Link.TButton",
        background=CARD,
        foreground=BLUE,
        bordercolor=CARD,
        lightcolor=CARD,
        darkcolor=CARD,
        padding=(4, 2),
        font=font(9),
    )
    style.map(
        "Link.TButton",
        background=[("active", CARD)],
        foreground=[("active", "#86C2FF")],
        bordercolor=[("active", CARD)],
    )

    # ----------------------------------------------------------- text input
    style.configure(
        "TEntry",
        fieldbackground=FIELD,
        foreground=TEXT,
        insertcolor=TEXT,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        padding=(9, 7),
    )
    style.map(
        "TEntry",
        fieldbackground=[("disabled", "#111923"), ("readonly", "#111923")],
        foreground=[("disabled", MUTED), ("readonly", MUTED)],
        bordercolor=[("focus", ACCENT), ("disabled", BORDER)],
        lightcolor=[("focus", ACCENT)],
        darkcolor=[("focus", ACCENT)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=FIELD,
        background=CARD_ALT,
        foreground=TEXT,
        arrowcolor=TEXT_SOFT,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        padding=(9, 7),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", FIELD), ("disabled", "#111923")],
        foreground=[("readonly", TEXT), ("disabled", MUTED)],
        background=[("active", CARD_HOVER), ("pressed", CARD_HOVER)],
        arrowcolor=[("active", TEXT)],
        bordercolor=[("focus", ACCENT), ("active", BORDER_LIGHT)],
        lightcolor=[("focus", ACCENT)],
        darkcolor=[("focus", ACCENT)],
    )

    # -------------------------------------------------------- checkbutton
    style.configure(
        "Card.TCheckbutton",
        background=CARD,
        foreground=TEXT,
        padding=(0, 4),
        font=font(10),
    )
    style.map(
        "Card.TCheckbutton",
        background=[("active", CARD)],
        foreground=[("disabled", MUTED)],
        indicatorcolor=[("selected", ACCENT), ("!selected", FIELD)],
    )

    style.configure(
        "Vertical.TScrollbar",
        background="#334155",
        troughcolor=BG,
        bordercolor=BG,
        arrowcolor=MUTED,
        lightcolor="#334155",
        darkcolor="#334155",
        gripcount=0,
        arrowsize=11,
        width=11,
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", "#475569"), ("pressed", ACCENT)],
    )
    style.configure(
        "TSeparator",
        background=BORDER,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
    )
