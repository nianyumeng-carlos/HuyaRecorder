"""命令行界面。"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import unicodedata
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import APP_DISPLAY_NAME, __version__
from .app_paths import default_config_path, default_log_dir
from .config import load_config, normalize_proxy
from .errors import HuyaError
from .logging_setup import setup_logging
from .manager import RecorderManager
from .naming import format_duration, human_size
from .platforms import MultiPlatformClient, platform_info, supported_platform_text

log = logging.getLogger("huya_recorder")

STATUS_LABELS = {
    "recording": "录制中",
    "live": "直播中",
    "replay": "轮播中",
    "offline": "未开播",
    "error": "查询失败",
    "checking": "查询中",
}


def _configure_console_encoding() -> None:
    """让管道/重定向输出（尤其是 --json）稳定使用 UTF-8。

    交互式 Windows 终端下 Python 自带的控制台层已经是 Unicode；这里主要保证
    被其他程序捕获时 JSON 是合法的 UTF-8，而不是随系统 ANSI 代码页变化。
    """

    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def _display_width(text: str) -> int:
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def _truncate(text: str, width: int) -> str:
    text = str(text or "")
    if _display_width(text) <= width:
        return text
    out = ""
    used = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + w > max(1, width - 1):
            break
        out += ch
        used += w
    return out + "…"


def _pad(text: str, width: int) -> str:
    clipped = _truncate(text, width)
    return clipped + " " * max(0, width - _display_width(clipped))


def _format_table(headers: list[str], rows: list[list[str]], widths: list[int]) -> str:
    lines = ["  ".join(_pad(head, widths[i]) for i, head in enumerate(headers))]
    lines.append("  ".join("-" * width for width in widths))
    for row in rows:
        lines.append("  ".join(_pad(cell, widths[i]) for i, cell in enumerate(row)))
    return "\n".join(lines)


def _status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def _print_snapshot_rooms(snapshot: dict[str, Any]) -> None:
    rooms = snapshot.get("rooms") or []
    if not rooms:
        print("还没有添加直播间。使用 `huya-recorder add <房间号或链接>` 添加。")
        return
    rows: list[list[str]] = []
    for room in rooms:
        row = [
            room.get("room_id", ""),
            room.get("streamer", "") or "未知主播",
            _status_label(room.get("status", "")),
            "开" if room.get("auto_record") else "关",
            room.get("quality", "auto"),
            room.get("cdn", "auto"),
            room.get("title", ""),
        ]
        rows.append(row)
    print(
        _format_table(
            ["房间号", "主播", "状态", "自动", "画质", "线路", "标题"],
            rows,
            [12, 18, 10, 6, 10, 8, 36],
        )
    )


def _wait_for_initial(manager: RecorderManager, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        snapshot = manager.snapshot()
        rooms = snapshot.get("rooms") or []
        if not rooms:
            return
        if all(room.get("last_checked") for room in rooms):
            return
        time.sleep(0.1)


def _print_room_details(room: dict[str, Any]) -> None:
    print(f"房间号：{room.get('room_id', '')}")
    print(f"主播：{room.get('streamer', '') or '未知主播'}")
    print(f"标题：{room.get('title', '') or '（无）'}")
    print(f"状态：{_status_label(room.get('status', ''))}")
    print(f"自动录制：{'开' if room.get('auto_record') else '关'}"
          f"（模式：{'仅跳舞' if room.get('record_mode') == 'dance' else '全程'}，"
          f"画质：{room.get('quality', 'auto')}，线路：{room.get('cdn', 'auto')}，"
          f"录制轮播：{'是' if room.get('record_replay') else '否'}）")
    qualities = room.get("qualities") or []
    if qualities:
        print(f"可用画质：{'、'.join(qualities)}")
    cdns = room.get("cdns") or []
    if cdns:
        print(f"可用线路：{'、'.join(cdns)}")
    recording = room.get("recording")
    if recording:
        print(
            "正在录制：{path}\n"
            "  第 {part} 段，已录 {duration}（当前段），当前分段大小 {size}\n"
            "  画质：{quality}，线路：{cdn}/{scheme}".format(
                path=recording.get("path", ""),
                part=recording.get("part", 0),
                duration=format_duration(recording.get("duration", 0)),
                size=human_size(recording.get("size", 0)),
                quality=recording.get("quality", ""),
                cdn=recording.get("cdn", ""),
                scheme=recording.get("scheme", ""),
            )
        )
    elif room.get("manual_paused"):
        print("自动录制已暂停（手动停止后等待下次开播或手动开始）")
    if room.get("error"):
        print(f"最近错误：{room.get('error')}")
    if room.get("folder"):
        print(f"保存目录：{room['folder']}")


def _command_check(args: argparse.Namespace, config_path: Path) -> int:
    config = load_config(config_path)
    settings = config.settings
    client = MultiPlatformClient(
        proxy=normalize_proxy(settings.proxy),
        cookies_file=settings.cookies_file,
        cookies_from_browser=settings.cookies_from_browser,
    )
    info = client.fetch_room(args.ref)
    if args.json:
        print(json.dumps(info.to_dict(), ensure_ascii=False, indent=2))
        return 0
    platform = platform_info(info.platform)
    print(f"平台：{platform.name}")
    print(f"房间号：{info.room_id}")
    print(f"主播：{info.streamer or '未知主播'}")
    print(f"标题：{info.title or '（无）'}")
    print(f"状态：{info.status_label}")
    print(f"正在直播/可录制：{'是' if info.recordable else '否'}")
    if info.qualities:
        print("可用画质（按码率排序）：")
        for quality in info.qualities:
            print(f"  - {quality.label}")
    if info.lines:
        print(f"可用线路：{len(info.lines)} 条")
        seen: set[str] = set()
        for line in info.lines:
            if line.cdn not in seen:
                seen.add(line.cdn)
                print(f"  - {line.cdn}（线路 {line.line_index}，优先级 {line.priority}）")
    if info.cover_url:
        print(f"封面：{info.cover_url}")
    return 0


def _command_list(args: argparse.Namespace, manager: RecorderManager) -> int:
    _wait_for_initial(manager)
    snapshot = manager.snapshot()
    if args.json:
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    else:
        _print_snapshot_rooms(snapshot)
        counts = snapshot.get("counts") or {}
        stats = snapshot.get("stats") or {}
        print()
        print(
            f"监控 {counts.get('monitor', 0)} 个直播间，正在直播 {counts.get('live', 0)} 个，"
            f"录制中 {counts.get('recording', 0)} 个；本次已保存 {stats.get('files', 0)} 个文件，"
            f"共 {human_size(stats.get('bytes', 0))}"
        )
        ffmpeg_text = snapshot.get("ffmpeg_path") or "未找到"
        print(f"FFmpeg：{ffmpeg_text}")
    return 0


def _command_status(args: argparse.Namespace, manager: RecorderManager) -> int:
    if args.room_id:
        snapshot = manager.snapshot()
        matches = [room for room in snapshot["rooms"] if room.get("room_id") == args.room_id]
        if not matches:
            log.error("未找到直播间：%s", args.room_id)
            return 1
    _wait_for_initial(manager)
    snapshot = manager.snapshot()
    if args.room_id:
        matches = [room for room in snapshot["rooms"] if room.get("room_id") == args.room_id]
        if not matches:
            log.error("未找到直播间：%s", args.room_id)
            return 1
        if args.json:
            print(json.dumps(matches[0], ensure_ascii=False, indent=2))
        else:
            _print_room_details(matches[0])
    else:
        if args.json:
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        else:
            _print_snapshot_rooms(snapshot)
    return 0


def _command_add(args: argparse.Namespace, manager: RecorderManager) -> int:
    info = manager.resolve_room(args.ref)
    room = manager.add_room(
        info,
        auto_record=not args.no_auto,
        quality=args.quality,
        cdn=args.cdn,
        record_replay=args.record_replay,
        record_mode=args.mode,
        start_worker=False,
    )
    print(f"已添加直播间：{room.room_id} {room.streamer or '未知主播'}")
    print(f"状态：{info.status_label}；标题：{room.title or '（无）'}")
    if info.qualities:
        print("可用画质：")
        for quality in info.qualities:
            print(f"  - {quality.label}")
    if info.status == "offline":
        print("当前未开播，添加后将自动监控，开播时开始录制。")
    elif room.auto_record:
        print("自动录制已开启；运行 `huya-recorder run` 或打开图形界面后开始录制。")
    return 0


def _command_remove(args: argparse.Namespace, manager: RecorderManager) -> int:
    manager.remove_room(args.room_id)
    print(f"已删除直播间：{args.room_id}")
    return 0


def _command_run(args: argparse.Namespace, manager: RecorderManager) -> int:
    snapshot = manager.snapshot()
    log.info(
        "开始监控 %s 个直播间；按 Ctrl+C 退出",
        len(snapshot.get("rooms") or []),
    )
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        log.info("收到退出信号，正在停止录制并保存…")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="huya-recorder",
        description=(
            f"{APP_DISPLAY_NAME}（HuyaRecorder）—— 多平台直播自动录播命令行工具；"
            f"支持：{supported_platform_text()}"
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="配置文件路径（默认：程序目录下的 config.json，或环境变量 HUYA_RECORDER_CONFIG）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="检查直播间（不保存配置）")
    p_check.add_argument("ref", help="直播间链接、平台:房间号，或虎牙房间号")
    p_check.add_argument("--json", action="store_true", help="输出 JSON")

    p_add = sub.add_parser("add", help="添加直播间")
    p_add.add_argument("ref", help="直播间链接、平台:房间号，或虎牙房间号")
    p_add.add_argument("--quality", default="auto", help="画质名称或 auto（默认 auto）")
    p_add.add_argument("--cdn", default="auto", help="线路代码（如 AL、TX）或 auto（默认 auto）")
    p_add.add_argument("--no-auto", action="store_true", help="添加后不自动录制")
    p_add.add_argument("--record-replay", action="store_true", help="轮播时也录制")
    p_add.add_argument(
        "--mode",
        choices=("always", "dance"),
        default="always",
        help="录制模式：always 全程录制（默认），dance 仅跳舞时录制",
    )

    p_list = sub.add_parser("list", help="列出所有直播间")
    p_list.add_argument("--json", action="store_true", help="输出 JSON")

    p_status = sub.add_parser("status", help="查看状态（可指定房间）")
    p_status.add_argument("room_id", nargs="?", help="房间号（省略则显示全部）")
    p_status.add_argument("--json", action="store_true", help="输出 JSON")

    p_remove = sub.add_parser("remove", help="删除直播间")
    p_remove.add_argument("room_id", help="房间号")

    sub.add_parser("run", help="前台运行（自动录制所有已配置直播间，Ctrl+C 退出）")
    sub.add_parser("version", help="显示版本")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_console_encoding()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "version":
        print(f"HuyaRecorder {__version__}")
        return 0
    config_path = (args.config or default_config_path()).expanduser().resolve()
    setup_logging(default_log_dir(config_path), console=True)
    manager: RecorderManager | None = None
    try:
        if args.command == "check":
            return _command_check(args, config_path)
        manager = RecorderManager(config_path)
        if args.command == "add":
            return _command_add(args, manager)
        if args.command == "list":
            return _command_list(args, manager)
        if args.command == "status":
            return _command_status(args, manager)
        if args.command == "remove":
            return _command_remove(args, manager)
        if args.command == "run":
            return _command_run(args, manager)
        parser.error(f"未知命令：{args.command}")
        return 2
    except KeyboardInterrupt:
        log.info("已中断")
        return 130
    except (HuyaError, ValueError, RuntimeError, OSError) as exc:
        log.error("%s", exc)
        return 1
    except Exception as exc:  # noqa: BLE001
        log.exception("发生未预期错误：%s", exc)
        return 1
    finally:
        if manager is not None:
            try:
                manager.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("关闭管理器时出错")


if __name__ == "__main__":
    raise SystemExit(main())
