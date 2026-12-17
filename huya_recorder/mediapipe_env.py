"""Windows 下让 MediaPipe 从纯 ASCII 路径加载。

MediaPipe 的 C++ 图运行时会用本地路径打开数据/模型文件；当 Python 包安装在
包含中文或其它非 ASCII 字符的路径（例如中文 Windows 用户名目录）时，
``mp.solutions.pose.Pose`` 会报 ``FileNotFoundError``，即使文件确实存在。
这里通过位于 ``C:\\Users\\Public`` 等 ASCII 路径下的目录联接（junction）导入
同一个包，让 MediaPipe 计算出的资源根目录保持纯 ASCII，不需要复制任何文件。
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

_PREPARED = False
_RUNTIME_ROOT: str | None = None


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    for name in ("PUBLIC", "ProgramData"):
        value = os.environ.get(name)
        if value:
            roots.append(Path(value) / "HuyaRecorder" / "mediapipe-runtime")
    roots.append(Path(r"C:\ProgramData") / "HuyaRecorder" / "mediapipe-runtime")
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def _remove_junction(path: Path) -> None:
    """只移除目录联接本身，不递归进入目标目录。"""
    try:
        os.rmdir(path)
    except OSError:
        pass


def prepare_mediapipe_import() -> str | None:
    """确保 ``import mediapipe`` 从 ASCII 路径加载。

    返回所使用的 ASCII 运行时目录；无需或无法准备时返回 ``None``。
    函数幂等，可在任意线程中首次导入 MediaPipe 之前调用。
    """
    global _PREPARED, _RUNTIME_ROOT
    if _PREPARED:
        return _RUNTIME_ROOT
    if sys.platform != "win32":
        _PREPARED = True
        return None
    try:
        spec = importlib.util.find_spec("mediapipe")
    except Exception:  # noqa: BLE001
        spec = None
    if spec is None or not spec.origin:
        _PREPARED = True
        return None
    package_dir = Path(spec.origin).resolve().parent
    if str(package_dir).isascii():
        _PREPARED = True
        return None

    # 先移除可能已从非 ASCII 路径导入的模块，确保下一次 import 命中联接路径。
    for name in list(sys.modules):
        if name == "mediapipe" or name.startswith("mediapipe."):
            del sys.modules[name]

    for runtime_root in _candidate_roots():
        if not str(runtime_root).isascii():
            continue
        link = runtime_root / "mediapipe"
        try:
            runtime_root.mkdir(parents=True, exist_ok=True)
            if link.exists():
                try:
                    same = os.path.samefile(link, package_dir)
                except OSError:
                    same = False
                if not same:
                    _remove_junction(link)
            if not link.exists():
                import _winapi

                _winapi.CreateJunction(str(package_dir), str(link))
            if not (link / "python" / "solutions" / "pose.py").exists():
                continue
            if str(runtime_root) not in sys.path:
                sys.path.insert(0, str(runtime_root))
            _RUNTIME_ROOT = str(runtime_root)
            _PREPARED = True
            return _RUNTIME_ROOT
        except OSError:
            continue
    _PREPARED = True
    return None
