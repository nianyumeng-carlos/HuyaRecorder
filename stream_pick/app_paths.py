"""应用路径（兼容源码运行与 PyInstaller 打包）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "StreamPick"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """配置、日志与默认录制目录所在的目录（便携式：exe/项目根目录）。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(relative: str) -> Path:
    """读取随程序打包的资源文件。"""
    rel = Path(relative)
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS", get_app_dir()))
        candidate = base / rel
        if candidate.exists():
            return candidate
    return get_app_dir() / rel


def default_config_path() -> Path:
    override = os.environ.get("STREAM_PICK_CONFIG", "").strip()
    if not override:
        # 兼容 1.2 及更早版本使用的环境变量名。
        override = os.environ.get("HUYA_RECORDER_CONFIG", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return get_app_dir() / "config.json"


def default_log_dir(config_path: Path) -> Path:
    return Path(config_path).resolve().parent / "logs"
