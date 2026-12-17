"""查找本机 FFmpeg。"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from .app_paths import get_app_dir, resource_path


def _expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path)))


def _candidate_paths(preferred: str = "") -> list[Path]:
    candidates: list[Path] = []

    def add(path: Path | str | None) -> None:
        if not path:
            return
        candidate = Path(path)
        if candidate.is_dir():
            candidate = candidate / "ffmpeg.exe"
        candidates.append(candidate)

    if preferred:
        add(_expand(preferred))
    add(os.environ.get("FFMPEG_PATH", ""))
    app_dir = get_app_dir()
    add(app_dir / "ffmpeg.exe")
    add(app_dir / "bin" / "ffmpeg.exe")
    add(resource_path("ffmpeg.exe"))
    add(resource_path("bin/ffmpeg.exe"))
    which = shutil.which("ffmpeg")
    if which:
        add(which)
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        winget_packages = _expand(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if winget_packages.is_dir():
            try:
                for path in winget_packages.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"):
                    add(path)
            except OSError:
                pass
        add(_expand(local_app_data) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe")
    add(r"C:\ffmpeg\bin\ffmpeg.exe")
    add(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe")
    add(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe")
    user_profile = os.environ.get("USERPROFILE", "")
    if user_profile:
        add(_expand(user_profile) / "scoop" / "shims" / "ffmpeg.exe")
    return candidates


def find_ffmpeg(preferred: str = "") -> Path | None:
    seen: set[str] = set()
    for candidate in _candidate_paths(preferred):
        try:
            key = str(candidate).casefold()
            if key in seen:
                continue
            seen.add(key)
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None
