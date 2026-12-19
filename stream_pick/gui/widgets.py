"""通用界面组件与小工具。"""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
import unicodedata
import zlib
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

from .theme import AVATAR_COLORS, BG, BORDER, CARD, CARD_HOVER, FONT_FAMILY


def display_width(text: str) -> int:
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def truncate(text: Any, limit: int) -> str:
    """按显示宽度截断，中文字符占 2 列。"""
    value = str(text if text is not None else "")
    if display_width(value) <= limit:
        return value
    out: list[str] = []
    used = 0
    for ch in value:
        width = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + width > max(1, limit - 2):
            break
        out.append(ch)
        used += width
    return "".join(out) + "…"


class ScrollableFrame(tk.Frame):
    """带垂直滚动条的画布容器，内容放在 `.inner` 中。"""

    def __init__(self, parent: tk.Misc, bg: str = BG, **kwargs: Any) -> None:
        super().__init__(parent, bg=bg, **kwargs)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vbar = ttk.Scrollbar(
            self, orient="vertical", command=self.canvas.yview, style="Vertical.TScrollbar"
        )
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.vbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self._wheel_enabled = False

    def _on_inner_configure(self, _event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)

    def _on_wheel(self, event: tk.Event) -> str:
        if self.canvas.winfo_height() < self.inner.winfo_reqheight():
            delta = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(delta * 3, "units")
        return "break"

    def enable_wheel(self) -> None:
        if not self._wheel_enabled:
            self.bind_all("<MouseWheel>", self._on_wheel)
            self._wheel_enabled = True

    def disable_wheel(self) -> None:
        if self._wheel_enabled:
            self.unbind_all("<MouseWheel>")
            self._wheel_enabled = False

    def scroll_to_top(self) -> None:
        self.canvas.yview_moveto(0.0)


def center_window(window: tk.Toplevel, parent: tk.Misc, width: int, height: int) -> None:
    window.update_idletasks()
    try:
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        x = px + (pw - width) // 2
        y = py + (ph - height) // 2
    except Exception:  # noqa: BLE001
        x = (window.winfo_screenwidth() - width) // 2
        y = (window.winfo_screenheight() - height) // 2
    x = max(10, min(x, window.winfo_screenwidth() - width - 10))
    y = max(10, min(y, window.winfo_screenheight() - height - 40))
    window.geometry(f"{width}x{height}+{x}+{y}")


def open_path(path: str | Path) -> None:
    target = Path(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception:  # noqa: BLE001
        pass


def reveal_path(path: str | Path) -> None:
    target = Path(path)
    if not target.exists():
        parent = target.parent
        if parent.exists():
            open_path(parent)
        return
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(str(target))])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            open_path(target.parent)
    except Exception:  # noqa: BLE001
        open_path(target.parent)


def make_pill(parent: tk.Misc, text: str, fg: str, bg: str) -> tk.Label:
    return tk.Label(
        parent,
        text=text,
        fg=fg,
        bg=bg,
        font=("Microsoft YaHei UI", 9, "bold"),
        padx=9,
        pady=2,
    )


def clear_children(widget: tk.Misc) -> None:
    for child in widget.winfo_children():
        child.destroy()


def bind_click_recursive(widget: tk.Misc, callback: Callable[[], None]) -> None:
    widget.bind("<Button-1>", lambda _event: callback(), add="+")
    for child in widget.winfo_children():
        bind_click_recursive(child, callback)


def hline(parent: tk.Misc, bg: str = BORDER) -> tk.Frame:
    return tk.Frame(parent, bg=bg, height=1)


def avatar_color(room_id: str) -> str:
    return AVATAR_COLORS[zlib.crc32(str(room_id).encode("utf-8")) % len(AVATAR_COLORS)]


def draw_avatar(canvas: tk.Canvas, text: str, room_id: str, size: int = 52) -> None:
    canvas.delete("all")
    color = avatar_color(room_id)
    canvas.create_oval(1, 1, size - 1, size - 1, fill=color, outline=color)
    letter = (text or "虎").strip()[:1] or "虎"
    canvas.create_text(
        size / 2,
        size / 2,
        text=letter,
        fill="#FFFFFF",
        font=(FONT_FAMILY, int(size * 0.38), "bold"),
    )


class HoverFrame(tk.Frame):
    """简单鼠标悬停高亮容器。"""

    def __init__(
        self,
        parent: tk.Misc,
        bg: str = CARD,
        hover_bg: str = CARD_HOVER,
        border: str = BORDER,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            parent,
            bg=bg,
            highlightbackground=border,
            highlightcolor=border,
            highlightthickness=1,
            **kwargs,
        )
        self._bg = bg
        self._hover = hover_bg
        self._border = border
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def _on_enter(self, _event: tk.Event) -> None:
        self.configure(highlightbackground=self._hover)

    def _on_leave(self, _event: tk.Event) -> None:
        self.configure(highlightbackground=self._border)
