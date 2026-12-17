"""日志查看页面。"""

from __future__ import annotations

import logging
import queue
import re
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import ttk
from typing import Any

from ..app_paths import default_log_dir
from .theme import (
    BG,
    BORDER,
    CARD,
    FIELD,
    MUTED,
    RED,
    TEXT,
    TEXT_SOFT,
    YELLOW,
    font,
    mono,
)
from .widgets import open_path, truncate

_LEVEL_RE = re.compile(r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]")
_FILE_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


class LogsPage(tk.Frame):
    MAX_LINES = 2000
    POLL_MS = 200

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent, bg=BG)
        self.app = app
        self.log_dir = Path(getattr(app, "log_dir", None) or default_log_dir(app.manager.config_path))
        self._entries: deque[tuple[int | None, str]] = deque(maxlen=self.MAX_LINES)
        self._placeholder_shown = False
        self._poll_after: str | None = None
        self._info_after: str | None = None
        self._build()
        self._load_initial()
        self._schedule_poll()

    # ------------------------------------------------------------------- build
    def _build(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=28, pady=(22, 10))
        tk.Label(
            header, text="日志", bg=BG, fg=TEXT, font=font(20, "bold"), anchor="w"
        ).pack(fill="x")
        tk.Label(
            header,
            text="查看程序运行日志；录制、检查和错误信息会实时显示在这里。",
            bg=BG,
            fg=MUTED,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(4, 10))

        toolbar = tk.Frame(header, bg=BG)
        toolbar.pack(fill="x")
        self.info_label = tk.Label(
            toolbar, text="", bg=BG, fg=MUTED, font=font(9), anchor="w"
        )
        self.info_label.pack(side="left")

        ttk.Button(
            toolbar, text="打开日志目录", style="Ghost.TButton", command=self._open_dir
        ).pack(side="right")
        ttk.Button(
            toolbar, text="清空显示", style="TinyGhost.TButton", command=self._clear
        ).pack(side="right", padx=(0, 6))
        ttk.Button(
            toolbar, text="复制", style="TinyGhost.TButton", command=self._copy
        ).pack(side="right", padx=(0, 6))

        card = tk.Frame(self, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="both", expand=True, padx=28, pady=(0, 18))

        self.text = tk.Text(
            card,
            bg=FIELD,
            fg=TEXT_SOFT,
            insertbackground=TEXT,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=mono(9),
            wrap="word",
            padx=14,
            pady=12,
            spacing1=2,
            spacing3=2,
            selectbackground="#2B3D54",
            selectforeground=TEXT,
            state="disabled",
        )
        scrollbar = ttk.Scrollbar(
            card, orient="vertical", command=self.text.yview, style="Vertical.TScrollbar"
        )
        scrollbar.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=scrollbar.set)
        self.text.pack(side="left", fill="both", expand=True)

        self.text.tag_configure("info", foreground=TEXT_SOFT)
        self.text.tag_configure("debug", foreground=MUTED)
        self.text.tag_configure("warning", foreground=YELLOW)
        self.text.tag_configure("error", foreground=RED)
        self.text.tag_configure("placeholder", foreground=MUTED)

    # ------------------------------------------------------------- text helpers
    @staticmethod
    def _tag_for_level(levelno: int | None) -> str:
        if levelno is None:
            return "info"
        if levelno >= logging.ERROR:
            return "error"
        if levelno >= logging.WARNING:
            return "warning"
        if levelno >= logging.INFO:
            return "info"
        return "debug"

    def _show_placeholder(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", "暂无日志。程序运行时的检查、录制和错误信息会显示在这里。\n", "placeholder")
        self.text.configure(state="disabled")
        self._placeholder_shown = True

    def _at_bottom(self) -> bool:
        try:
            return self.text.yview()[1] >= 0.995
        except Exception:  # noqa: BLE001
            return True

    def _scroll_to_end(self) -> None:
        self.text.see("end")

    def _append_entry(self, levelno: int | None, line: str, scroll: bool = True) -> None:
        if self._placeholder_shown:
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.configure(state="disabled")
            self._placeholder_shown = False
        line = line.rstrip("\r\n")
        tag = self._tag_for_level(levelno)
        self.text.configure(state="normal")
        self.text.insert("end", line + "\n", tag)
        self.text.configure(state="disabled")

    def _trim_text(self) -> None:
        try:
            total = int(self.text.index("end-1c").split(".")[0]) - 1
        except Exception:  # noqa: BLE001
            return
        if total > self.MAX_LINES:
            cutoff = total - self.MAX_LINES + 200
            self.text.configure(state="normal")
            self.text.delete("1.0", f"{cutoff}.0")
            self.text.configure(state="disabled")

    def _update_info(self, extra: str | None = None) -> None:
        count = len(self._entries)
        text = extra if extra else f"共 {count} 条日志"
        if extra:
            text = f"{extra} · 当前显示 {count} 条"
        self.info_label.configure(text=text)

    # --------------------------------------------------------------- log input
    def _file_line_level(self, line: str) -> int | None:
        match = _LEVEL_RE.search(line)
        if match:
            return _FILE_LEVELS.get(match.group(1))
        return None

    @staticmethod
    def _read_tail(path: Path, max_lines: int = 250, max_bytes: int = 256 * 1024) -> list[str]:
        if not path.is_file():
            return []
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            data = handle.read()
        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        if size > max_bytes and lines:
            # 第一行很可能是被截断的半行，丢弃。
            lines = lines[1:]
        return lines[-max_lines:]

    def _log_file(self) -> Path:
        return self.log_dir / "huya-recorder.log"

    def _load_initial(self) -> None:
        lines = self._read_tail(self._log_file())
        for line in lines:
            self._entries.append((self._file_line_level(line), line))
        # 队列里的旧日志已经同步写入日志文件，直接丢弃以避免与文件内容重复。
        log_queue = getattr(self.app, "log_queue", None)
        if log_queue is not None:
            while True:
                try:
                    log_queue.get_nowait()
                except queue.Empty:
                    break
                except Exception:  # noqa: BLE001
                    break
        if self._entries:
            self._placeholder_shown = True
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.configure(state="disabled")
            self._placeholder_shown = False
            for levelno, line in self._entries:
                self._append_entry(levelno, line, scroll=False)
            self._scroll_to_end()
        else:
            self._show_placeholder()
        self._update_info()

    def _schedule_poll(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self._poll_after = self.after(self.POLL_MS, self._poll)
        except Exception:  # noqa: BLE001
            self._poll_after = None

    def _poll(self) -> None:
        self._poll_after = None
        if not self.winfo_exists():
            return
        log_queue = getattr(self.app, "log_queue", None)
        if log_queue is not None:
            batch: list[tuple[int | None, str]] = []
            while len(batch) < 300:
                try:
                    levelno, line = log_queue.get_nowait()
                except queue.Empty:
                    break
                except Exception:  # noqa: BLE001
                    break
                batch.append((levelno, line))
            if batch:
                at_bottom = self._at_bottom()
                for levelno, line in batch:
                    line = str(line)
                    self._entries.append((levelno, line))
                    self._append_entry(levelno, line, scroll=False)
                self._trim_text()
                if at_bottom:
                    self._scroll_to_end()
                self._update_info()
        self._schedule_poll()

    # ----------------------------------------------------------------- actions
    def _open_dir(self) -> None:
        open_path(self.log_dir)

    def _copy(self) -> None:
        content = self.text.get("1.0", "end-1c")
        try:
            self.clipboard_clear()
            self.clipboard_append(content)
        except Exception:  # noqa: BLE001
            return
        self._info_after_set("已复制到剪贴板")

    def _info_after_set(self, text: str) -> None:
        self._update_info(text)
        if self._info_after is not None:
            try:
                self.after_cancel(self._info_after)
            except Exception:  # noqa: BLE001
                pass
        self._info_after = self.after(1800, self._info_after_reset)

    def _info_after_reset(self) -> None:
        self._info_after = None
        if self.winfo_exists():
            self._update_info()

    def _clear(self) -> None:
        self._entries.clear()
        self._show_placeholder()
        self._update_info("已清空显示")

    # ---------------------------------------------------------------- external
    def apply_snapshot(self, snapshot: dict[str, Any]) -> None:
        # 日志页面不需要快照数据；保留接口与其他页面一致。
        return

    def on_show(self) -> None:
        self._scroll_to_end()

    def on_hide(self) -> None:
        return

    def destroy(self) -> None:  # noqa: D401
        for attr in ("_poll_after", "_info_after"):
            after_id = getattr(self, attr, None)
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except Exception:  # noqa: BLE001
                    pass
        super().destroy()
