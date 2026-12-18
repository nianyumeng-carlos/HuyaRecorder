"""配置读写与校验。"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from .naming import DEFAULT_FILENAME_TEMPLATE, DEFAULT_FOLDER_TEMPLATE

log = logging.getLogger("huya_recorder")

CONFIG_VERSION = 1
RECORD_MODES = ("always", "dance")
DANCE_SENSITIVITIES = ("low", "normal", "high")


def _to_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "是")
    return default


def _to_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _to_text(value: Any, default: str, max_len: int = 2000) -> str:
    if value is None:
        return default
    text = str(value).strip()
    if len(text) > max_len:
        text = text[:max_len]
    return text


def normalize_record_mode(value: Any) -> str:
    """把录制模式归一到 always / dance。"""
    text = str(value or "").strip().lower()
    aliases = {
        "全程": "always",
        "全程录制": "always",
        "always": "always",
        "跳舞": "dance",
        "仅跳舞": "dance",
        "仅跳舞时录制": "dance",
        "dance": "dance",
    }
    return aliases.get(text, "always")


def normalize_dance_sensitivity(value: Any) -> str:
    """把跳舞检测灵敏度归一到 low / normal / high。"""
    text = str(value or "").strip().lower()
    aliases = {
        "低": "low",
        "低（防误报）": "low",
        "防误报": "low",
        "low": "low",
        "标准": "normal",
        "标准（推荐）": "normal",
        "推荐": "normal",
        "normal": "normal",
        "中": "normal",
        "高": "high",
        "高（更灵敏）": "high",
        "灵敏": "high",
        "high": "high",
    }
    return aliases.get(text, text if text in DANCE_SENSITIVITIES else "normal")


@dataclass
class GlobalSettings:
    record_root: str = "recordings"
    poll_interval: int = 10
    segment_minutes: int = 120
    segment_size_mb: int = 0
    split_on_title_change: bool = True
    save_cover: bool = True
    default_quality: str = "auto"
    prefer_cdn: str = "auto"
    reconnect_delay: int = 3
    stall_timeout: int = 30
    dance_sensitivity: str = "normal"
    dance_start_seconds: int = 5
    dance_stop_seconds: int = 25
    ffmpeg_path: str = ""
    proxy: str = ""
    cookies_file: str = ""
    cookies_from_browser: str = ""
    file_format: str = "flv"
    folder_template: str = DEFAULT_FOLDER_TEMPLATE
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    minimize_to_tray: bool = True
    notify: bool = True
    launch_at_startup: bool = False

    @classmethod
    def from_dict(cls, data: Any) -> "GlobalSettings":
        defaults = cls()
        if not isinstance(data, dict):
            return defaults
        raw_format = _to_text(data.get("file_format"), defaults.file_format).lower()
        if raw_format not in ("flv", "ts", "mkv"):
            raw_format = "flv"
        record_root = _to_text(data.get("record_root"), defaults.record_root)
        if not record_root:
            record_root = defaults.record_root
        folder_template = _to_text(data.get("folder_template"), defaults.folder_template)
        if not folder_template:
            folder_template = defaults.folder_template
        filename_template = _to_text(data.get("filename_template"), defaults.filename_template)
        if not filename_template:
            filename_template = defaults.filename_template
        cookies_from_browser = _to_text(
            data.get("cookies_from_browser"), "", 40
        ).lower()
        browser_aliases = {
            "谷歌": "chrome",
            "微软": "edge",
            "火狐": "firefox",
        }
        cookies_from_browser = browser_aliases.get(cookies_from_browser, cookies_from_browser)
        if cookies_from_browser not in (
            "",
            "chrome",
            "chromium",
            "firefox",
            "edge",
            "opera",
            "safari",
            "vivaldi",
            "brave",
            "whale",
            "waterfox",
        ):
            cookies_from_browser = ""

        return cls(
            record_root=record_root,
            poll_interval=_to_int(data.get("poll_interval"), defaults.poll_interval, 3, 3600),
            segment_minutes=_to_int(data.get("segment_minutes"), defaults.segment_minutes, 0, 20160),
            segment_size_mb=_to_int(data.get("segment_size_mb"), defaults.segment_size_mb, 0, 2_000_000),
            split_on_title_change=_to_bool(
                data.get("split_on_title_change"), defaults.split_on_title_change
            ),
            save_cover=_to_bool(data.get("save_cover"), defaults.save_cover),
            default_quality=_to_text(data.get("default_quality"), defaults.default_quality, 80) or "auto",
            prefer_cdn=_to_text(data.get("prefer_cdn"), defaults.prefer_cdn, 40) or "auto",
            reconnect_delay=_to_int(data.get("reconnect_delay"), defaults.reconnect_delay, 1, 300),
            stall_timeout=_to_int(data.get("stall_timeout"), defaults.stall_timeout, 10, 600),
            dance_sensitivity=normalize_dance_sensitivity(data.get("dance_sensitivity")),
            dance_start_seconds=_to_int(
                data.get("dance_start_seconds"), defaults.dance_start_seconds, 2, 60
            ),
            dance_stop_seconds=_to_int(
                data.get("dance_stop_seconds"), defaults.dance_stop_seconds, 5, 300
            ),
            ffmpeg_path=_to_text(data.get("ffmpeg_path"), defaults.ffmpeg_path),
            proxy=_to_text(data.get("proxy"), defaults.proxy),
            cookies_file=_to_text(data.get("cookies_file"), defaults.cookies_file),
            cookies_from_browser=cookies_from_browser,
            file_format=raw_format,
            folder_template=folder_template,
            filename_template=filename_template,
            minimize_to_tray=_to_bool(data.get("minimize_to_tray"), defaults.minimize_to_tray),
            notify=_to_bool(data.get("notify"), defaults.notify),
            launch_at_startup=_to_bool(data.get("launch_at_startup"), defaults.launch_at_startup),
        )


@dataclass
class RoomConfig:
    room_id: str
    streamer: str = ""
    title: str = ""
    auto_record: bool = True
    quality: str = "auto"
    cdn: str = "auto"
    record_replay: bool = False
    record_mode: str = "always"
    platform: str = "huya"

    @classmethod
    def from_dict(cls, data: Any) -> "RoomConfig | None":
        if not isinstance(data, dict):
            return None
        room_id = _to_text(data.get("room_id") or data.get("RoomId"), "")
        if not room_id:
            return None
        platform = _to_text(data.get("platform"), "", 20).lower()
        if not platform:
            prefix = room_id.split(":", 1)[0].lower() if ":" in room_id else ""
            platform = prefix if prefix in (
                "douyu",
                "bilibili",
                "douyin",
                "tiktok",
                "youtube",
                "kuaishou",
                "xiaohongshu",
                "pandatv",
            ) else "huya"
        aliases = {
            "bili": "bilibili",
            "b站": "bilibili",
            "xhs": "xiaohongshu",
            "rednote": "xiaohongshu",
            "ks": "kuaishou",
            "yt": "youtube",
            "panda": "pandatv",
        }
        platform = aliases.get(platform, platform)
        if platform not in (
            "huya",
            "douyu",
            "bilibili",
            "douyin",
            "tiktok",
            "youtube",
            "kuaishou",
            "xiaohongshu",
            "pandatv",
        ):
            platform = "huya"
        return cls(
            room_id=room_id,
            streamer=_to_text(data.get("streamer"), "", 200),
            title=_to_text(data.get("title"), "", 500),
            auto_record=_to_bool(data.get("auto_record"), True),
            quality=_to_text(data.get("quality"), "auto", 80) or "auto",
            cdn=_to_text(data.get("cdn"), "auto", 40) or "auto",
            record_replay=_to_bool(data.get("record_replay"), False),
            record_mode=normalize_record_mode(data.get("record_mode")),
            platform=platform,
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AppConfig:
    version: int = CONFIG_VERSION
    settings: GlobalSettings = field(default_factory=GlobalSettings)
    rooms: list[RoomConfig] = field(default_factory=list)

    def room(self, room_id: str) -> RoomConfig | None:
        for room in self.rooms:
            if room.room_id == room_id:
                return room
        return None

    def to_dict(self) -> dict:
        return {
            "version": CONFIG_VERSION,
            "settings": asdict(self.settings),
            "rooms": [room.to_dict() for room in self.rooms],
        }

    @classmethod
    def from_dict(cls, data: Any) -> "AppConfig":
        if not isinstance(data, dict):
            return cls()
        settings = GlobalSettings.from_dict(data.get("settings") or data.get("global"))
        rooms: list[RoomConfig] = []
        seen: set[str] = set()
        raw_rooms = data.get("rooms")
        if isinstance(raw_rooms, list):
            for item in raw_rooms:
                room = RoomConfig.from_dict(item)
                if room is None or room.room_id in seen:
                    continue
                seen.add(room.room_id)
                rooms.append(room)
        return cls(version=CONFIG_VERSION, settings=settings, rooms=rooms)


def _backup_corrupt(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}")
    try:
        os.replace(path, backup)
    except OSError:
        backup = path.with_name(f"{path.name}.bak")
        try:
            backup.write_bytes(path.read_bytes())
        except OSError:
            pass
    return backup


def load_config(path: Path) -> AppConfig:
    path = Path(path)
    if not path.exists():
        config = AppConfig()
        try:
            save_config(path, config)
        except OSError as exc:
            log.warning("无法写入初始配置文件 %s：%s", path, exc)
        return config
    try:
        text = path.read_text(encoding="utf-8-sig")
        data = json.loads(text)
        return AppConfig.from_dict(data)
    except (OSError, ValueError, TypeError) as exc:
        try:
            backup = _backup_corrupt(path)
            log.error("配置文件损坏，已备份到 %s 并使用默认配置：%s", backup, exc)
        except OSError:
            log.error("配置文件损坏，使用默认配置：%s", exc)
        config = AppConfig()
        try:
            save_config(path, config)
        except OSError:
            pass
        return config


def save_config(path: Path, config: AppConfig) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        tmp.write_text(
            json.dumps(config.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def resolve_record_root(config_path: Path, settings: GlobalSettings) -> Path:
    raw = os.path.expandvars(os.path.expanduser(settings.record_root or "recordings"))
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = Path(config_path).resolve().parent / candidate
    return candidate.resolve(strict=False)


_PROXY_PATTERN = re.compile(r"^(https?|socks5h?)://", re.IGNORECASE)


def normalize_proxy(proxy: str) -> str:
    value = (proxy or "").strip()
    if not value:
        return ""
    if not _PROXY_PATTERN.match(value):
        value = "http://" + value
    return value


def settings_field_names() -> list[str]:
    return [item.name for item in fields(GlobalSettings)]
