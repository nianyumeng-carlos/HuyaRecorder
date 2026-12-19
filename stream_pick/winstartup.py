"""Windows 开机自启动（当前用户 Run 注册表项）。"""

from __future__ import annotations

import sys
from pathlib import Path

from .app_paths import is_frozen

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "StreamPick"
LEGACY_VALUE_NAMES = ("HuyaRecorder",)


def startup_command(app_entry: Path | None = None) -> str:
    if is_frozen():
        return f'"{Path(sys.executable).resolve()}" --minimized'
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    if pythonw.exists():
        python = pythonw
    if app_entry is None:
        app_entry = Path(__file__).resolve().parent.parent / "gui_entry.py"
    return f'"{python}" "{Path(app_entry).resolve()}" --minimized'


def set_launch_at_startup(enabled: bool, app_entry: Path | None = None) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, startup_command(app_entry))
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
        for legacy in LEGACY_VALUE_NAMES:
            try:
                winreg.DeleteValue(key, legacy)
            except FileNotFoundError:
                pass


def migrate_legacy_launch_entry(enabled: bool) -> None:
    """若存在旧版 HuyaRecorder 开机自启项，则迁移到新名称或清理。"""
    if sys.platform != "win32":
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            legacy_found = False
            for legacy in LEGACY_VALUE_NAMES:
                try:
                    winreg.QueryValueEx(key, legacy)
                    legacy_found = True
                except FileNotFoundError:
                    pass
        if not legacy_found:
            return
        set_launch_at_startup(enabled)
    except OSError:
        return


def is_launch_at_startup_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, VALUE_NAME)
            return True
    except (FileNotFoundError, OSError):
        return False
