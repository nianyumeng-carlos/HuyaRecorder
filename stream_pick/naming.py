"""文件名/目录名生成与清理。"""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

DEFAULT_FOLDER_TEMPLATE = "{room_id}-{streamer}"
DEFAULT_FILENAME_TEMPLATE = "录制-{room_id}-{start_time}-{part}-{title}"

_INVALID_MAP = str.maketrans(
    {
        "<": "＜",
        ">": "＞",
        ":": "：",
        '"': "＂",
        "/": "／",
        "\\": "＼",
        "|": "｜",
        "?": "？",
        "*": "＊",
    }
)
_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}


def sanitize_component(value: object, max_len: int = 120, fallback: str = "未命名") -> str:
    """把任意文本变成 Windows 下安全的一段文件名。"""
    text = str(value if value is not None else "")
    text = text.translate(_INVALID_MAP)
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = text.rstrip(" .")
    if not text:
        text = fallback
    # 保留扩展名/路径分隔的安全余量；超长时截断并去掉尾部空白。
    if len(text) > max_len:
        text = text[:max_len].rstrip(" .") or fallback
    if text.upper() in _RESERVED_NAMES:
        text = f"_{text}"
    return text


def format_component(template: str, values: dict[str, str], fallback: str = "未命名") -> str:
    """用模板格式化一个路径组件，并保证结果安全。"""
    safe_values = {key: sanitize_component(val, max_len=160) for key, val in values.items()}
    try:
        rendered = str(template).format_map(safe_values)
    except Exception:
        rendered = fallback
    return sanitize_component(rendered, fallback=fallback)


def format_values(
    *,
    room_id: str,
    streamer: str,
    title: str,
    start: datetime,
    part: int,
) -> dict[str, str]:
    return {
        "room_id": str(room_id),
        "streamer": streamer or room_id,
        "title": title or "未命名直播",
        "start_time": start.strftime("%Y%m%d-%H%M%S"),
        "date": start.strftime("%Y%m%d"),
        "time": start.strftime("%H%M%S"),
        "part": f"{part:03d}",
    }


def make_room_directory(
    root: Path,
    *,
    room_id: str,
    streamer: str,
    template: str = DEFAULT_FOLDER_TEMPLATE,
) -> Path:
    values = {
        "room_id": sanitize_component(room_id),
        "streamer": sanitize_component(streamer or room_id),
    }
    try:
        rendered = str(template).format_map(values)
    except Exception:
        rendered = f"{values['room_id']}-{values['streamer']}"
    rendered = sanitize_component(rendered, max_len=120, fallback=values["room_id"])
    return Path(root) / rendered


def make_segment_path(
    room_dir: Path,
    *,
    room_id: str,
    streamer: str,
    title: str,
    start: datetime,
    part: int,
    ext: str = "flv",
    template: str = DEFAULT_FILENAME_TEMPLATE,
    max_len: int = 160,
) -> Path:
    values = format_values(
        room_id=room_id,
        streamer=streamer,
        title=title,
        start=start,
        part=part,
    )
    stem = format_component(template, values, fallback=f"录制-{room_id}-{values['start_time']}-{values['part']}")
    ext = ext.lower().lstrip(".")
    if not ext:
        ext = "flv"
    full_name = f"{stem}.{ext}"
    if len(full_name) > max_len:
        stem = stem[: max(1, max_len - len(ext) - 1)].rstrip(" .") or "录制"
        full_name = f"{stem}.{ext}"
    return room_dir / full_name


def unique_path(path: Path) -> Path:
    """若目标已存在，追加 _2/_3...；仅用于封面等非序号文件。"""
    path = Path(path)
    if not path.exists():
        return path
    for index in range(2, 10000):
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem}_{int(time.time())}{path.suffix}")


def human_size(num_bytes: float) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
