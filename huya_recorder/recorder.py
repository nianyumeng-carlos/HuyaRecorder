"""录制会话：调用 FFmpeg 持续录制 FLV，支持分段、标题变化切割、重连与故障转移。"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .config import GlobalSettings, RoomConfig, normalize_proxy
from .ffmpeg_utils import http_header_args
from .huya import DEFAULT_UA, HUYA_HOME, StreamCandidate, build_candidates, pick_quality
from .models import RoomInfo, SegmentResult
from .naming import format_duration, human_size, make_room_directory, make_segment_path, unique_path

if TYPE_CHECKING:  # pragma: no cover
    from .manager import RecorderManager

log = logging.getLogger("huya_recorder")

STOP_REASON_LABELS = {
    "manual": "手动停止",
    "live_ended": "直播已结束",
    "replay": "已切换为轮播",
    "auto_disabled": "已关闭自动录制",
    "room_removed": "直播间已删除",
    "app_exit": "退出程序",
    "dance_stopped": "检测到跳舞结束",
    "stopped": "录制已停止",
}

OUTPUT_FORMATS = {"flv": "flv", "ts": "mpegts", "mkv": "matroska"}


@dataclass
class SegmentOutcome:
    outcome: str = "start_failed"
    runtime: float = 0.0
    size: int = 0
    started: bool = False
    returncode: int | None = None
    stderr_tail: list[str] = field(default_factory=list)


def build_ffmpeg_command(
    ffmpeg_path: Path | str,
    url: str,
    output_path: Path,
    file_format: str = "flv",
    read_timeout_seconds: int = 30,
    proxy: str = "",
    headers: dict[str, str] | None = None,
) -> list[str]:
    muxer = OUTPUT_FORMATS.get(file_format, "flv")
    cmd = [
        str(ffmpeg_path),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "warning",
        "-y",
    ]
    if proxy:
        cmd.extend(["-http_proxy", proxy])
    cmd.extend(
        http_header_args(
            headers,
            default_user_agent=DEFAULT_UA,
            default_referer=HUYA_HOME,
        )
    )
    cmd.extend(
        [
            "-rw_timeout",
            str(max(5, int(read_timeout_seconds)) * 1_000_000),
            "-i",
            url,
            "-map",
            "0:v?",
            "-map",
            "0:a?",
            "-c",
            "copy",
            "-sn",
            "-dn",
            "-f",
            muxer,
            str(output_path),
        ]
    )
    return cmd


class RecorderSession(threading.Thread):
    """单个直播间的连续录制会话。由 RoomWorker 启动，同一房间同一时间最多一个。"""

    def __init__(self, manager: "RecorderManager", room_id: str, initial_info: RoomInfo) -> None:
        super().__init__(name=f"record-{room_id}", daemon=True)
        self.manager = manager
        self.room_id = room_id
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._stop_reason_code = ""
        self._info = initial_info
        self._session_started_at = time.time()
        self._announced = False
        self._cover_started = False
        # 单个媒体分段的实时状态（供界面显示）
        self._current_path: Path | None = None
        self._current_part = 0
        self._current_segment_title = initial_info.title or "未命名直播"
        self._current_quality = ""
        self._current_cdn = ""
        self._current_scheme = ""
        self._current_started_at = 0.0
        self._current_size = 0
        self._session_segments = 0
        self._session_bytes = 0
        self._segment_started_epoch = 0.0
        self._last_quality_warning = ""
        self._last_info_error_log = 0.0
        self._exit_reason = ""

    # ------------------------------------------------------------------ API
    def on_info(self, info: RoomInfo) -> None:
        """由 RoomWorker 推送新的可录制信息（仅 live/replay 且有线路时调用）。"""
        with self._lock:
            if not info.recordable:
                return
            if not info.title and self._info.title:
                info.title = self._info.title
            if not info.streamer and self._info.streamer:
                info.streamer = self._info.streamer
            self._info = info

    def request_stop(self, reason: str = "stopped") -> None:
        with self._lock:
            if not self._stop_reason_code:
                self._stop_reason_code = reason or "stopped"
        self._stop_event.set()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            path = self._current_path
            size = self._current_size
            if path is not None:
                try:
                    size = path.stat().st_size
                except OSError:
                    pass
            now = time.time()
            return {
                "active": self.is_alive() and not self._stop_event.is_set(),
                "recording": True,
                "session_started_at": self._session_started_at,
                "duration": max(0.0, now - self._session_started_at),
                "segment_duration": max(0.0, now - self._current_started_at) if self._current_started_at else 0.0,
                "size": size,
                "session_segments": self._session_segments,
                "session_bytes": self._session_bytes,
                "path": str(path) if path else "",
                "part": self._current_part,
                "segment_title": self._current_segment_title,
                "quality": self._current_quality,
                "cdn": self._current_cdn,
                "scheme": self._current_scheme,
            }

    # ------------------------------------------------------------- helpers
    def _info_snapshot(self) -> RoomInfo:
        with self._lock:
            return self._info

    def _label(self) -> str:
        info = self._info_snapshot()
        name = info.streamer or self.manager.room_name(self.room_id) or "未知主播"
        return f"[{self.room_id} {name}]"

    def _should_refresh_info(self, info: RoomInfo, settings: GlobalSettings) -> bool:
        max_age = max(60, settings.poll_interval * 3)
        return (time.time() - info.fetched_at) > max_age or not info.lines

    def _fetch_info(self) -> RoomInfo | None:
        try:
            return self.manager.client().fetch_room(self.room_id)
        except Exception as exc:  # noqa: BLE001 - 网络错误要重试
            now = time.time()
            if now - self._last_info_error_log >= 30:
                self._last_info_error_log = now
                log.warning("%s 刷新直播信息失败：%s", self._label(), exc)
            return None

    def _current_room_config(self) -> RoomConfig:
        return self.manager.get_room(self.room_id) or RoomConfig(room_id=self.room_id)

    def _mark_current(self, **kwargs: Any) -> None:
        with self._lock:
            for key, value in kwargs.items():
                setattr(self, key, value)

    def _announce_started(self, info: RoomInfo, quality_label: str, candidate: StreamCandidate, path: Path) -> None:
        with self._lock:
            if self._announced:
                return
            self._announced = True
        name = info.streamer or self.manager.room_name(self.room_id) or "未知主播"
        quality_text = quality_label or "服务器默认"
        log.info(
            "%s 开始录制：%s（画质 %s，线路 %s/%s）→ %s",
            self._label(),
            info.title or "未命名直播",
            quality_text,
            candidate.line.cdn,
            candidate.scheme,
            path,
        )
        self.manager.emit(
            "recording_started",
            room_id=self.room_id,
            name=name,
            title=info.title,
            path=str(path),
            quality=quality_text,
            cdn=candidate.line.cdn,
        )

    def _start_cover_download(self, info: RoomInfo, room_dir: Path, session_start_epoch: float) -> None:
        with self._lock:
            if self._cover_started or not info.cover_url:
                return
            self._cover_started = True
        cover_url = info.cover_url
        stamp = datetime.fromtimestamp(session_start_epoch).strftime("%Y%m%d-%H%M%S")
        path = unique_path(room_dir / f"封面-{stamp}.jpg")
        label = self._label()

        def worker() -> None:
            try:
                data = self.manager.client().fetch_bytes(cover_url)
                if not data or not (
                    data.startswith(b"\xff\xd8\xff")
                    or data.startswith(b"\x89PNG\r\n\x1a\n")
                    or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
                ):
                    log.debug("%s 封面内容不是有效图片，已跳过", label)
                    return
                path.write_bytes(data)
                log.debug("%s 已保存封面：%s", label, path)
            except Exception as exc:  # noqa: BLE001 - 封面失败不影响录制
                log.debug("%s 封面下载失败：%s", label, exc)

        threading.Thread(target=worker, name=f"cover-{self.room_id}", daemon=True).start()

    def _wait_or_stop(self, seconds: float, wake: threading.Event | None = None) -> bool:
        """等待指定秒数；收到停止请求立即返回 True。"""
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self._stop_event.wait(min(remaining, 0.25))
        return True

    # ------------------------------------------------------------- main run
    def run(self) -> None:
        failures = 0
        while not self._stop_event.is_set():
            info = self._info_snapshot()
            room_cfg = self._current_room_config()
            settings = self.manager.get_settings()
            if not info.recordable:
                self._exit_reason = STOP_REASON_LABELS["live_ended"]
                break
            if self._should_refresh_info(info, settings):
                fresh = self._fetch_info()
                if fresh is not None:
                    if not fresh.recordable:
                        self._exit_reason = (
                            STOP_REASON_LABELS["replay"]
                            if fresh.status == "replay"
                            else STOP_REASON_LABELS["live_ended"]
                        )
                        break
                    self.on_info(fresh)
                    info = fresh

            quality, warning = pick_quality(
                info,
                room_cfg.quality if room_cfg.quality and room_cfg.quality != "auto" else settings.default_quality,
            )
            if warning and warning != self._last_quality_warning:
                self._last_quality_warning = warning
                log.warning("%s %s", self._label(), warning)
            prefer_cdn = room_cfg.cdn if room_cfg.cdn and room_cfg.cdn != "auto" else settings.prefer_cdn
            candidates = build_candidates(info, quality, prefer_cdn)
            if not candidates:
                log.error("%s 没有可用的直播流线路（可能直播流信息已变化），稍后重试", self._label())
                failures += 1
                if self._wait_or_stop(min(settings.reconnect_delay * 2, 30)):
                    break
                continue

            candidate = candidates[failures % len(candidates)]
            ffmpeg_path = self.manager.ffmpeg_path()
            if ffmpeg_path is None:
                log.error("%s 未找到 FFmpeg，无法录制。请在设置中指定 ffmpeg.exe 路径。", self._label())
                self._exit_reason = "FFmpeg 不可用"
                break
            settings = self.manager.get_settings()
            record_root = self.manager.record_root()
            room_dir = make_room_directory(
                record_root,
                room_id=self.room_id,
                streamer=info.streamer or self.manager.room_name(self.room_id),
                template=settings.folder_template,
            )
            try:
                room_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                log.error("%s 无法创建录制目录 %s：%s", self._label(), room_dir, exc)
                self._exit_reason = "无法创建录制目录"
                break
            start_dt = datetime.now()
            part = self._session_segments + 1
            segment_title = info.title or "未命名直播"
            path = make_segment_path(
                room_dir,
                room_id=self.room_id,
                streamer=info.streamer or self.manager.room_name(self.room_id),
                title=segment_title,
                start=start_dt,
                part=part,
                ext=settings.file_format,
                template=settings.filename_template,
            )
            outcome = self._record_media(candidate, path, info, quality, start_dt, part, segment_title, settings)
            if outcome.started:
                self._start_cover_download(info, room_dir, start_dt.timestamp())

            if outcome.size > 0:
                finished = SegmentResult(
                    path=str(path),
                    room_id=self.room_id,
                    part=part,
                    title=segment_title,
                    started_at=start_dt.timestamp(),
                    ended_at=time.time(),
                    size=outcome.size,
                    quality=(quality.name if quality else "服务器默认"),
                    cdn=candidate.line.cdn,
                    scheme=candidate.scheme,
                    reason=outcome.outcome,
                )
                with self._lock:
                    self._session_segments += 1
                    self._session_bytes += outcome.size
                    self._current_path = None
                    self._current_size = 0
                    self._current_part = 0
                self.manager.record_segment(finished)
                if outcome.outcome == "title_changed":
                    log.info(
                        "%s 直播标题变化，已自动分段：第 %s 段已保存（%s）",
                        self._label(),
                        part,
                        human_size(outcome.size),
                    )
                elif outcome.outcome in ("duration_limit", "size_limit"):
                    limit_text = "达到时长上限" if outcome.outcome == "duration_limit" else "达到大小上限"
                    log.info(
                        "%s %s，第 %s 段已保存（%s，%s）",
                        self._label(),
                        limit_text,
                        part,
                        human_size(outcome.size),
                        format_duration(outcome.runtime),
                    )
            else:
                with self._lock:
                    self._current_path = None
                    self._current_size = 0
                    self._current_part = 0

            if outcome.outcome == "fatal":
                self._exit_reason = "FFmpeg 不可用"
                break
            if outcome.outcome == "stop":
                self._exit_reason = STOP_REASON_LABELS.get(
                    self._stop_reason_code or "stopped", "录制已停止"
                )
                break
            if outcome.outcome in ("duration_limit", "size_limit", "title_changed"):
                failures = 0
                if self._stop_event.is_set():
                    break
                continue

            # 已经录到数据后连接正常结束（部分 CDN 会定期断开 FLV 连接）
            # 视为正常断流，快速重连且不轮换线路；只有无数据的失败才退避。
            normal_drop = outcome.outcome == "end" and outcome.size > 0
            if normal_drop:
                if outcome.runtime >= 30:
                    log.warning("%s 直播流中断，已保存已录内容，准备重连", self._label())
                else:
                    log.debug("%s 直播流已结束，已保存已录内容，准备重连", self._label())
                failures = 0
            else:
                # 失败重连：轮换线路，刷新信息，退避等待
                if outcome.outcome == "start_failed":
                    if failures == 0:
                        log.error(
                            "%s 启动 FFmpeg 失败（线路 %s/%s）%s",
                            self._label(),
                            candidate.line.cdn,
                            candidate.scheme,
                            f"：{outcome.stderr_tail[-1]}" if outcome.stderr_tail else "",
                        )
                elif outcome.outcome == "stalled":
                    log.warning(
                        "%s 直播流超过 %s 秒没有新数据，准备重连（线路 %s）",
                        self._label(),
                        int(settings.stall_timeout),
                        candidate.line.cdn,
                    )
                elif outcome.outcome == "end":
                    if outcome.runtime >= 30:
                        log.warning("%s 直播流中断，已保存已录内容，准备重连", self._label())
                    elif failures == 0:
                        tail = (
                            outcome.stderr_tail[-1]
                            if outcome.stderr_tail
                            else "FFmpeg 提前退出"
                        )
                        log.warning(
                            "%s 录制失败（线路 %s/%s）：%s",
                            self._label(),
                            candidate.line.cdn,
                            candidate.scheme,
                            tail,
                        )
                if outcome.runtime >= 30:
                    failures = 0
                else:
                    failures += 1
            if self._stop_event.is_set():
                break

            fresh = self._fetch_info()
            if fresh is not None:
                if not fresh.recordable:
                    self._exit_reason = (
                        STOP_REASON_LABELS["replay"]
                        if fresh.status == "replay"
                        else STOP_REASON_LABELS["live_ended"]
                    )
                    break
                self.on_info(fresh)

            backoff = min(settings.reconnect_delay * (2 ** min(failures, 3)), 60)
            if self._wait_or_stop(backoff):
                break

        self._finalize()

    # ------------------------------------------------------ one media segment
    def _record_media(
        self,
        candidate: StreamCandidate,
        path: Path,
        info: RoomInfo,
        quality: Any,
        start_dt: datetime,
        part: int,
        segment_title: str,
        settings: GlobalSettings,
    ) -> SegmentOutcome:
        ffmpeg_path = self.manager.ffmpeg_path()
        if ffmpeg_path is None:
            return SegmentOutcome(outcome="fatal")
        cmd = build_ffmpeg_command(
            ffmpeg_path,
            candidate.url,
            path,
            settings.file_format,
            read_timeout_seconds=settings.stall_timeout,
            proxy=normalize_proxy(settings.proxy),
            headers=candidate.line.headers or None,
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
        except OSError as exc:
            return SegmentOutcome(
                outcome="start_failed",
                stderr_tail=[str(exc)],
                started=False,
            )

        stderr_lines: deque[str] = deque(maxlen=30)

        def drain_stderr() -> None:
            try:
                assert proc.stderr is not None
                for raw_line in proc.stderr:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line:
                        stderr_lines.append(line[:400])
            except Exception:  # noqa: BLE001
                pass

        stderr_thread = threading.Thread(
            target=drain_stderr, name=f"ffmpeg-stderr-{self.room_id}", daemon=True
        )
        stderr_thread.start()

        quality_label = quality.label if quality is not None else "服务器默认"
        start_mono = time.monotonic()
        self._mark_current(
            _current_path=path,
            _current_part=part,
            _current_segment_title=segment_title,
            _current_quality=quality_label,
            _current_cdn=candidate.line.cdn,
            _current_scheme=candidate.scheme,
            _current_started_at=start_dt.timestamp(),
            _current_size=0,
            _segment_started_epoch=start_dt.timestamp(),
        )
        self._announce_started(info, quality_label, candidate, path)
        self.manager.emit(
            "segment_started",
            room_id=self.room_id,
            part=part,
            path=str(path),
            title=segment_title,
            quality=quality_label,
            cdn=candidate.line.cdn,
        )

        outcome = "end"
        runtime = 0.0
        size = 0
        last_size = -1
        last_growth = start_mono
        while True:
            now = time.monotonic()
            runtime = now - start_mono
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if size != last_size:
                if size > last_size:
                    last_growth = now
                last_size = size
                with self._lock:
                    self._current_size = size

            if self._stop_event.is_set():
                outcome = "stop"
                break
            if proc.poll() is not None:
                outcome = "end"
                break

            latest_info = self._info_snapshot()
            latest_title = (latest_info.title or "").strip()
            if settings.split_on_title_change and latest_title and latest_title != segment_title:
                outcome = "title_changed"
                break
            if settings.segment_minutes > 0 and runtime >= settings.segment_minutes * 60:
                outcome = "duration_limit"
                break
            if settings.segment_size_mb > 0 and size >= settings.segment_size_mb * 1024 * 1024:
                outcome = "size_limit"
                break
            if now - last_growth >= settings.stall_timeout:
                outcome = "stalled"
                break
            self._stop_event.wait(0.25)

        self._stop_process(proc)
        try:
            stderr_thread.join(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        returncode = proc.poll()
        runtime = time.monotonic() - start_mono
        tail = list(stderr_lines)[-5:]

        if size <= 0 and outcome in ("end", "stalled", "stop"):
            # 没有数据的失败尝试不保留空文件
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if size > 0 and outcome in ("end", "stalled") and returncode not in (0, None):
            log.debug("%s FFmpeg 返回码 %s：%s", self._label(), returncode, " | ".join(tail[-2:]))
        return SegmentOutcome(
            outcome=outcome,
            runtime=runtime,
            size=size,
            started=True,
            returncode=returncode,
            stderr_tail=tail,
        )

    def _stop_process(self, proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
            except (OSError, ValueError):
                pass
            try:
                proc.wait(timeout=6.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        pass
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            if proc.stderr is not None:
                proc.stderr.close()
        except (OSError, ValueError):
            pass

    def _finalize(self) -> None:
        if not self._exit_reason:
            if self._stop_reason_code:
                self._exit_reason = STOP_REASON_LABELS.get(self._stop_reason_code, "录制已停止")
            else:
                self._exit_reason = "录制已结束"
        with self._lock:
            announced = self._announced
            segments = self._session_segments
            total_bytes = self._session_bytes
            self._current_path = None
            self._current_size = 0
        if announced or segments > 0:
            log.info(
                "%s 录制结束（%s），共 %s 个分段，%s，用时 %s",
                self._label(),
                self._exit_reason,
                segments,
                human_size(total_bytes),
                format_duration(time.time() - self._session_started_at),
            )
        self.manager.emit(
            "recording_stopped",
            room_id=self.room_id,
            name=self._info_snapshot().streamer or self.manager.room_name(self.room_id),
            reason=self._exit_reason,
            segments=segments,
            total_bytes=total_bytes,
        )
