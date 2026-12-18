"""多房间录制管理器与 RoomWorker 状态机。"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .config import (
    AppConfig,
    GlobalSettings,
    RoomConfig,
    load_config,
    normalize_proxy,
    normalize_record_mode,
    resolve_record_root,
    save_config,
)
from .dance import DanceWatcher
from .errors import InvalidRoomRefError
from .ffmpeg_utils import find_ffmpeg
from .models import RoomInfo, SegmentResult
from .naming import make_room_directory
from .platforms import (
    MultiPlatformClient,
    canonical_room_id,
    normalize_input_ref,
    normalize_platform,
    split_room_key,
)
from .recorder import RecorderSession

log = logging.getLogger("huya_recorder")

EventHook = Callable[[str, dict[str, Any]], None]


class RoomWorker(threading.Thread):
    """单个直播间的后台监控/录制状态机。

    设计要点：
    - 轮询在独立线程执行，绝不阻塞主循环，退出时无需等待网络请求。
    - 录制会话由本线程创建；会话负责媒体分段的持续录像与重连。
    - 主循环每 0.25 秒处理命令、轮询结果、会话状态，实现快速响应停止。
    """

    POLL_TICK = 0.2

    def __init__(
        self,
        manager: "RecorderManager",
        room_id: str,
        initial_info: RoomInfo | None = None,
    ) -> None:
        super().__init__(name=f"room-{room_id}", daemon=True)
        self.manager = manager
        self.room_id = room_id
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._stop_reason = ""
        self._wake = threading.Event()
        self._commands: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._results: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._poll_thread: threading.Thread | None = None
        self._polling = False
        self._force_poll = False
        self._next_poll = 0.0
        self._next_session_attempt = 0.0
        self._last_ffmpeg_warn = 0.0
        self._empty_lines_warned = False
        self._last_status = ""
        self._last_live_id = ""
        self._last_title = ""
        self._session: RecorderSession | None = None
        self._session_started_manual = False
        self._dance_watcher: Any = None
        self._dance_results: queue.Queue[tuple[Any, dict[str, Any]]] = queue.Queue()
        self._dance_dancing = False
        self._dance_snapshot: dict[str, Any] | None = None
        self._dance_snapshot_at = 0.0
        self.info: RoomInfo | None = initial_info
        self.last_error = ""
        self.last_checked = 0.0
        self.consecutive_errors = 0
        self.manual_force = False
        self.manual_paused = False
        if initial_info is not None:
            self._last_status = initial_info.status
            self._last_live_id = (
                initial_info.live_id if initial_info.status in ("live", "replay") else ""
            )
            self._last_title = initial_info.title
            self.last_checked = time.time()

    # ------------------------------------------------------------- commands
    def post_command(self, command: str, payload: Any = None) -> None:
        self._commands.put((command, payload))
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def stop(self, reason: str = "app_exit") -> None:
        with self._lock:
            if not self._stop_reason:
                self._stop_reason = reason or "app_exit"
            self._stop_event.set()
            session = self._session
            watcher = self._dance_watcher
        if session is not None:
            try:
                session.request_stop(self._stop_reason)
            except Exception:  # noqa: BLE001
                pass
        if watcher is not None:
            try:
                watcher.stop(self._stop_reason)
            except Exception:  # noqa: BLE001
                pass
        self._wake.set()

    def join_all(self, timeout: float = 8.0) -> None:
        deadline = time.monotonic() + max(0.0, timeout)
        self.join(timeout=max(0.0, deadline - time.monotonic()))
        with self._lock:
            session = self._session
            watcher = self._dance_watcher
        if session is not None:
            try:
                session.join(timeout=max(0.0, deadline - time.monotonic()))
            except Exception:  # noqa: BLE001
                pass
        if watcher is not None:
            try:
                watcher.join(timeout=max(0.0, deadline - time.monotonic()))
            except Exception:  # noqa: BLE001
                pass

    # --------------------------------------------------------------- helpers
    def _label(self) -> str:
        with self._lock:
            info = self.info
        name = ""
        if info is not None:
            name = info.streamer
        if not name:
            cfg = self.manager.get_room(self.room_id)
            name = cfg.streamer if cfg else ""
        return f"[{self.room_id} {name or '未知主播'}]"

    def _get_cfg(self) -> RoomConfig:
        return self.manager.get_room(self.room_id) or RoomConfig(room_id=self.room_id)

    def _live_key(self, info: RoomInfo | None) -> str:
        if info is None or info.status not in ("live", "replay"):
            return ""
        return info.live_id or ""

    def _trigger_poll(self) -> None:
        with self._lock:
            if self._polling:
                self._force_poll = True
            else:
                self._next_poll = 0.0
        self._wake.set()

    # ---------------------------------------------------------------- polling
    def _poll_worker(self, client: Any) -> None:
        try:
            info = client.fetch_room(self.room_id)
            self._results.put(("ok", info))
        except Exception as exc:  # noqa: BLE001
            self._results.put(("error", exc))
        finally:
            self._wake.set()

    def _maybe_start_poll(self) -> None:
        if self._stop_event.is_set():
            return
        with self._lock:
            if self._polling:
                return
            now = time.monotonic()
            interval = self.manager.get_settings().poll_interval
            if self._next_poll > now + interval:
                self._next_poll = now + interval
            if self._next_poll > now:
                return
            self._polling = True
            self._next_poll = now + interval
        try:
            client = self.manager.client()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._polling = False
            self._handle_error(exc)
            with self._lock:
                self._next_poll = time.monotonic() + self.manager.get_settings().poll_interval
            return
        thread = threading.Thread(
            target=self._poll_worker,
            args=(client,),
            name=f"poll-{self.room_id}",
            daemon=True,
        )
        with self._lock:
            self._poll_thread = thread
        thread.start()

    def _process_poll_results(self) -> None:
        handled = False
        while True:
            try:
                kind, payload = self._results.get_nowait()
            except queue.Empty:
                break
            handled = True
            with self._lock:
                self._polling = False
                self._poll_thread = None
            if kind == "ok":
                self._handle_info(payload)
            else:
                self._handle_error(payload)
            now = time.monotonic()
            with self._lock:
                force = self._force_poll
                self._force_poll = False
                interval = self.manager.get_settings().poll_interval
                self._next_poll = now if force else now + interval
        if handled:
            self._wake.set()

    # ------------------------------------------------------- dance observation
    def _on_dance_update(self, watcher: Any, reading: dict[str, Any]) -> None:
        self._dance_results.put((watcher, dict(reading)))
        self._wake.set()

    def _process_dance_results(self) -> None:
        while True:
            try:
                watcher, reading = self._dance_results.get_nowait()
            except queue.Empty:
                break
            if watcher is not self._dance_watcher:
                continue
            self._dance_dancing = bool(reading.get("dancing"))
            self._dance_snapshot = reading
            self._dance_snapshot_at = time.monotonic()
        with self._lock:
            watcher = self._dance_watcher
        if watcher is not None and not watcher.is_alive():
            self._dance_dancing = False

    def _should_watch(self, cfg: RoomConfig, info: RoomInfo | None) -> bool:
        if normalize_record_mode(cfg.record_mode) != "dance":
            return False
        if info is None or not info.recordable:
            return False
        if info.status == "replay" and not cfg.record_replay:
            return False
        if not cfg.auto_record or self.manual_paused:
            return False
        if self.manual_force:
            return False
        return info.status == "live"

    def _ensure_dance_watcher(self, cfg: RoomConfig, info: RoomInfo | None) -> None:
        watcher = self._dance_watcher
        if watcher is not None and not watcher.is_alive():
            watcher = None
            self._dance_watcher = None
            self._dance_dancing = False
            self._dance_snapshot = None
        if not self._should_watch(cfg, info):
            if watcher is not None:
                try:
                    watcher.stop("paused")
                except Exception:  # noqa: BLE001
                    pass
            return
        if watcher is not None:
            return
        assert info is not None
        holder: dict[str, Any] = {"watcher": None}

        def on_update(reading: dict[str, Any]) -> None:
            self._on_dance_update(holder["watcher"], reading)

        try:
            new_watcher = self.manager._make_watcher(self.room_id, info, on_update)
        except Exception as exc:  # noqa: BLE001
            log.error("%s 创建跳舞检测失败：%s", self._label(), exc)
            return
        holder["watcher"] = new_watcher
        self._dance_watcher = new_watcher
        self._dance_dancing = False
        self._dance_snapshot = None
        self._dance_results = queue.Queue()
        new_watcher.start()

    def _handle_error(self, exc: BaseException) -> None:
        now = time.time()
        self.consecutive_errors += 1
        self.last_error = str(exc) or exc.__class__.__name__
        self.last_checked = now
        if self.consecutive_errors == 1 or self.consecutive_errors % 10 == 0:
            log.warning("%s 查询直播间失败（第 %s 次）：%s", self._label(), self.consecutive_errors, exc)

    def _handle_info(self, info: RoomInfo) -> None:
        now = time.time()
        was_error = bool(self.last_error)
        label = self._label()
        cfg = self._get_cfg()
        with self._lock:
            old_status = self._last_status
            old_title = self._last_title
            old_key = self._last_live_id
            old_force = self.manual_force
            status = info.status
            new_key = self._live_key(info)
            broadcast_changed = (status != old_status) or (
                bool(new_key) and bool(old_key) and new_key != old_key
            )
            if broadcast_changed:
                # 首次查询（old_status 为空）时保留用户刚刚发起的“开始录制”请求；
                # 若首个结果不是可录制状态，则该请求无意义，需要清除。
                if old_status:
                    clear_flags = True
                else:
                    clear_flags = status == "offline" or (
                        status == "replay" and not cfg.record_replay
                    )
                if clear_flags:
                    self.manual_force = False
                    self.manual_paused = False
                # 新场直播/轮播不受上一场录制结束后的冷却时间限制
                self._next_session_attempt = 0.0
            self.info = info
            self.last_error = ""
            self.consecutive_errors = 0
            self.last_checked = now
            self._last_status = status
            self._last_live_id = new_key
            self._last_title = info.title
            session = self._session
            watcher = self._dance_watcher
        # 状态日志（在锁外写日志）
        if was_error:
            log.info("%s 直播间查询恢复正常", label)
        if old_status != status:
            if status == "live":
                if old_status in ("", "offline", "replay"):
                    log.info("%s 开播：%s", label, info.title or "未命名直播")
            elif status == "replay":
                if old_status in ("", "live", "offline"):
                    log.info("%s 进入轮播", label)
            elif status == "offline":
                if old_status in ("live", "replay"):
                    log.info("%s 已下播", label)
                else:
                    log.debug("%s 当前未开播", label)
        elif status == "live" and old_title and info.title and old_title != info.title:
            log.info("%s 直播标题更新：%s", label, info.title)
        if old_force and status == "offline":
            log.info("%s 直播间当前未开播，已取消开始录制", label)
        if status == "live" and not info.lines:
            if not self._empty_lines_warned:
                self._empty_lines_warned = True
                log.warning("%s 显示直播中，但未获取到直播流（可能是特殊/付费直播）", label)
        else:
            self._empty_lines_warned = False

        # 让界面/下次启动能显示最新的主播名与标题（不每次写盘）
        self.manager.update_room_metadata(self.room_id, info)
        if session is not None and info.recordable:
            try:
                session.on_info(info)
            except Exception as exc:  # noqa: BLE001
                log.debug("%s 推送直播信息到录制会话失败：%s", label, exc)
        if watcher is not None and info.recordable:
            try:
                watcher.on_info(info)
            except Exception as exc:  # noqa: BLE001
                log.debug("%s 推送直播信息到跳舞检测会话失败：%s", label, exc)

    # --------------------------------------------------------------- commands
    def _process_commands(self) -> None:
        while True:
            try:
                command, payload = self._commands.get_nowait()
            except queue.Empty:
                break
            if command == "start_manual":
                self._command_start(payload or {})
            elif command == "stop_manual":
                self._command_stop(payload or {})
            elif command == "refresh":
                self._trigger_poll()
            elif command == "reload":
                self._wake.set()

    def _command_start(self, payload: dict[str, Any]) -> None:
        quiet = bool(payload.get("quiet"))
        cfg = self._get_cfg()
        with self._lock:
            info = self.info
            session = self._session
            session_alive = bool(session is not None and session.is_alive())
        if self._stop_event.is_set():
            return
        if info is None:
            if not quiet:
                self.manual_force = True
                self.manual_paused = False
                log.info("%s 正在查询直播间信息…", self._label())
            self._trigger_poll()
            return
        if info.status == "offline":
            if not quiet:
                log.info("%s 当前未开播，无法开始录制", self._label())
            return
        if info.status == "replay" and not cfg.record_replay:
            if not quiet:
                log.info("%s 当前为轮播，仅直播时录制（可在编辑中开启“录制轮播”）", self._label())
            return
        if not info.recordable:
            if info.status == "live":
                self.manual_force = True
                self.manual_paused = False
                if not quiet:
                    log.warning("%s 暂未获取到直播流，将在获取到后尝试录制", self._label())
                self._trigger_poll()
            return
        self.manual_force = True
        self.manual_paused = False
        with self._lock:
            self._next_session_attempt = 0.0
            if session_alive:
                self._session_started_manual = True
        self._reconcile()

    def _command_stop(self, payload: dict[str, Any]) -> None:
        quiet = bool(payload.get("quiet"))
        with self._lock:
            session = self._session
            session_alive = bool(session is not None and session.is_alive())
            had_force = self.manual_force
        if not session_alive and not had_force:
            return
        self.manual_force = False
        self.manual_paused = True
        with self._lock:
            self._session_started_manual = False
        if session_alive and session is not None:
            session.request_stop("manual")
        elif not quiet and had_force:
            log.info("%s 已取消开始录制", self._label())

    # --------------------------------------------------------------- reconcile
    def _reconcile(self) -> None:
        if self._stop_event.is_set():
            return
        cfg = self._get_cfg()
        with self._lock:
            info = self.info
            session = self._session
            started_manual = self._session_started_manual
        if session is not None and not session.is_alive():
            self._handle_session_finished(session)
            session = None
        if session is not None:
            reason = ""
            if self._stop_event.is_set():
                reason = self._stop_reason or "app_exit"
            elif info is not None:
                if info.status == "offline":
                    reason = "live_ended"
                elif info.status == "replay" and not cfg.record_replay:
                    reason = "replay"
                elif self.manual_paused:
                    reason = "manual"
                elif not cfg.auto_record and not started_manual:
                    reason = "auto_disabled"
                elif (
                    cfg.record_mode == "dance"
                    and not started_manual
                    and not self._dance_ready()
                ):
                    reason = "dance_stopped"
            if reason:
                try:
                    session.request_stop(reason)
                except Exception:  # noqa: BLE001
                    pass
            return

        if not self._should_start(cfg, info):
            return
        now = time.monotonic()
        if now < self._next_session_attempt:
            return
        if self.manager.ffmpeg_path() is None:
            if now - self._last_ffmpeg_warn >= 60:
                self._last_ffmpeg_warn = now
                log.error("%s 未找到 FFmpeg，无法开始录制。请安装 FFmpeg 或在设置中指定其路径。", self._label())
            return
        assert info is not None
        dance_auto = (
            cfg.record_mode == "dance"
            and not (self.manual_force and not self.manual_paused)
        )
        try:
            new_session = self.manager._make_session(self.room_id, info)
            with self._lock:
                self._session = new_session
                self._session_started_manual = bool(self.manual_force and not self.manual_paused)
            new_session.start()
            if dance_auto:
                log.info("%s 检测到跳舞，开始录制", self._label())
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._session = None
                self._session_started_manual = False
            log.error("%s 启动录制会话失败：%s", self._label(), exc)
            self._next_session_attempt = time.monotonic() + 1.0

    def _should_start(self, cfg: RoomConfig, info: RoomInfo | None) -> bool:
        if info is None or not info.recordable:
            return False
        if info.status == "replay" and not cfg.record_replay:
            return False
        if self.manual_force and not self.manual_paused:
            return True
        if not (cfg.auto_record and not self.manual_paused):
            return False
        if cfg.record_mode == "dance":
            return self._dance_ready()
        return True

    def _dance_ready(self) -> bool:
        watcher = self._dance_watcher
        return bool(
            self._dance_dancing and watcher is not None and watcher.is_alive()
        )

    def _handle_session_finished(self, session: RecorderSession) -> None:
        with self._lock:
            if self._session is not session:
                return
            self._session = None
            self._session_started_manual = False
            # 短暂冷却，避免会话立即异常退出时热循环；新开播会在 _handle_info 中清零
            self._next_session_attempt = time.monotonic() + 1.0

    # ------------------------------------------------------------------ run
    def run(self) -> None:
        try:
            while not self._stop_event.is_set():
                self._process_commands()
                self._process_poll_results()
                self._process_dance_results()
                self._maybe_start_poll()
                self._ensure_dance_watcher(self._get_cfg(), self.info)
                self._reconcile()
                self._wake.wait(self.POLL_TICK)
                self._wake.clear()
        finally:
            reason = self._stop_reason or "app_exit"
            with self._lock:
                session = self._session
                watcher = self._dance_watcher
            if session is not None:
                try:
                    session.request_stop(reason)
                except Exception:  # noqa: BLE001
                    pass
            if watcher is not None:
                try:
                    watcher.stop(reason)
                except Exception:  # noqa: BLE001
                    pass

    # ---------------------------------------------------------------- snapshot
    def snapshot(self, cfg: RoomConfig) -> dict[str, Any]:
        with self._lock:
            info = self.info
            session = self._session
            last_error = self.last_error
            last_checked = self.last_checked
            manual_force = self.manual_force
            manual_paused = self.manual_paused
            polling = self._polling
            consecutive_errors = self.consecutive_errors
            watcher = self._dance_watcher
        session_snap: dict[str, Any] | None = None
        session_alive = False
        if session is not None:
            try:
                session_alive = session.is_alive()
                if session_alive:
                    session_snap = session.snapshot()
            except Exception:  # noqa: BLE001
                session_alive = False
                session_snap = None
        dance_snap: dict[str, Any] | None = None
        if watcher is not None:
            try:
                if watcher.is_alive():
                    dance_snap = watcher.snapshot()
            except Exception:  # noqa: BLE001
                dance_snap = None
        if dance_snap is None:
            dance_snap = {
                "state": "idle",
                "dancing": False,
                "score": 0.0,
                "audio_score": 0.0,
                "pose_score": 0.0,
                "motion_score": 0.0,
                "visual_score": 0.0,
                "bpm": 0.0,
                "reason": "未在检测跳舞" if cfg.record_mode != "dance" else "等待跳舞检测",
                "pose_visible": False,
                "pose_available": False,
                "progress": 0.0,
                "connected": False,
                "running": False,
            }
        status = "checking"
        if session_alive:
            status = "recording"
        elif last_error:
            status = "error"
        elif info is not None:
            status = info.status
        streamer = (info.streamer if info and info.streamer else "") or cfg.streamer
        title = (info.title if info and info.title else "") or cfg.title
        live_status = info.status if info else "unknown"
        cdns: list[str] = []
        for line in (info.lines if info else []):
            if line.cdn not in cdns:
                cdns.append(line.cdn)
        qualities = [quality.name for quality in (info.qualities if info else [])]
        can_start = bool(
            info is not None
            and info.recordable
            and (info.status == "live" or (info.status == "replay" and cfg.record_replay))
        )
        return {
            "room_id": self.room_id,
            "streamer": streamer,
            "title": title,
            "status": status,
            "live_status": live_status,
            "is_live": bool(info is not None and info.status == "live"),
            "is_recording": session_alive,
            "can_start": can_start,
            "recording": session_snap,
            "error": last_error,
            "consecutive_errors": consecutive_errors,
            "last_checked": last_checked,
            "polling": polling,
            "auto_record": bool(cfg.auto_record),
            "quality": cfg.quality,
            "cdn": cfg.cdn,
            "record_replay": bool(cfg.record_replay),
            "record_mode": cfg.record_mode,
            "dance_mode": cfg.record_mode == "dance",
            "dance": dance_snap,
            "dance_dancing": bool(dance_snap.get("dancing")),
            "qualities": qualities,
            "qualities_detail": [quality.to_dict() for quality in (info.qualities if info else [])],
            "cdns": cdns,
            "streamer_uid": info.channel_uid if info else "",
            "live_id": info.live_id if info else "",
            "manual_force": manual_force,
            "manual_paused": manual_paused,
            "platform": cfg.platform,
            "native_id": split_room_key(self.room_id, cfg.platform)[1],
        }


class RecorderManager:
    """应用核心：配置、客户端、房间 worker 与会话统计。"""

    def __init__(
        self,
        config_path: Path,
        client_factory: Callable[[str], Any] | None = None,
        session_factory: Callable[[Any, str, RoomInfo], Any] | None = None,
        watcher_factory: Callable[[Any, str, RoomInfo, Callable[[dict[str, Any]], None]], Any]
        | None = None,
        event_hook: EventHook | None = None,
        ffmpeg_finder: Callable[[str], Path | None] = find_ffmpeg,
    ) -> None:
        self.config_path = Path(config_path)
        self._lock = threading.RLock()
        self._ffmpeg_lock = threading.Lock()
        self._client_lock = threading.Lock()
        self._event_hook = event_hook
        self._client_factory = client_factory
        self._session_factory = session_factory
        self._watcher_factory = watcher_factory
        self._ffmpeg_finder = ffmpeg_finder
        self._ffmpeg_path: Path | None = None
        self._ffmpeg_pref: str | None = None
        self._ffmpeg_checked = 0.0
        self._client: Any = None
        self._client_proxy = ""
        self._client_options: tuple[str, str] = ("", "")
        self._workers: dict[str, RoomWorker] = {}
        self._stats = {"files": 0, "bytes": 0}
        self._shutting_down = False
        self.config = load_config(self.config_path)
        with self._lock:
            settings = replace(self.config.settings)
            rooms = list(self.config.rooms)
        log.info(
            "已加载配置：%s（监控 %s 个直播间，录制目录：%s）",
            self.config_path,
            len(rooms),
            resolve_record_root(self.config_path, settings),
        )
        self._resolve_ffmpeg(force=True)
        for room in rooms:
            self._spawn_worker(room.room_id)

    # ----------------------------------------------------------- basic access
    def emit(self, kind: str, **payload: Any) -> None:
        hook = self._event_hook
        if hook is None:
            return
        try:
            hook(kind, payload)
        except Exception:  # noqa: BLE001 - UI 回调异常不能影响录制
            log.debug("事件回调失败：%s", kind, exc_info=True)

    def get_settings(self) -> GlobalSettings:
        with self._lock:
            return replace(self.config.settings)

    def get_room(self, room_id: str) -> RoomConfig | None:
        with self._lock:
            room = self.config.room(room_id)
            return replace(room) if room is not None else None

    def room_name(self, room_id: str) -> str:
        with self._lock:
            room = self.config.room(room_id)
            return room.streamer if room is not None else ""

    def record_root(self) -> Path:
        return resolve_record_root(self.config_path, self.get_settings())

    def client(self) -> Any:
        with self._lock:
            settings = replace(self.config.settings)
        proxy = normalize_proxy(settings.proxy)
        options = (
            str(settings.cookies_file or "").strip(),
            str(settings.cookies_from_browser or "").strip().lower(),
        )
        with self._client_lock:
            if (
                self._client is None
                or self._client_proxy != proxy
                or self._client_options != options
            ):
                factory = self._client_factory
                if factory is not None:
                    self._client = factory(proxy)
                else:
                    self._client = MultiPlatformClient(
                        proxy,
                        timeout=12.0,
                        cookies_file=options[0],
                        cookies_from_browser=options[1],
                    )
                self._client_proxy = proxy
                self._client_options = options
            return self._client

    def resolve_room(self, ref: str) -> RoomInfo:
        text = str(ref or "").strip()
        try:
            _platform, _native, key = normalize_input_ref(text)
        except InvalidRoomRefError:
            # 短链（v.kuaishou.com、xhslink 等）需要先由 HTTP 客户端跟随跳转。
            return self.client().fetch_room(text)
        return self.client().fetch_room(key)

    # ----------------------------------------------------------------- ffmpeg
    def _resolve_ffmpeg(self, force: bool = False) -> Path | None:
        with self._ffmpeg_lock:
            pref = self.get_settings().ffmpeg_path
            now = time.monotonic()
            cached = self._ffmpeg_path
            if not force and pref == self._ffmpeg_pref:
                if cached is not None:
                    try:
                        if cached.exists():
                            return cached
                    except OSError:
                        pass
                elif now - self._ffmpeg_checked < 15:
                    return None
            path = self._ffmpeg_finder(pref)
            changed = path != self._ffmpeg_path or pref != self._ffmpeg_pref
            self._ffmpeg_path = path
            self._ffmpeg_pref = pref
            self._ffmpeg_checked = now
        if changed:
            if path is not None:
                log.info("FFmpeg 就绪：%s", path)
            else:
                log.error(
                    "未找到 FFmpeg。请安装 FFmpeg 或在本工具“设置”中填写 ffmpeg.exe 的完整路径。"
                )
        return path

    def ffmpeg_path(self) -> Path | None:
        return self._resolve_ffmpeg(force=False)

    # ------------------------------------------------------------- persistence
    def _persist(self) -> bool:
        with self._lock:
            config = self.config
            path = self.config_path
        try:
            save_config(path, config)
            return True
        except OSError as exc:
            log.error("保存配置失败 %s：%s", path, exc)
            return False

    # ---------------------------------------------------------------- workers
    def _spawn_worker(self, room_id: str, initial_info: RoomInfo | None = None) -> RoomWorker:
        worker = RoomWorker(self, room_id, initial_info)
        with self._lock:
            self._workers[room_id] = worker
        worker.start()
        return worker

    def _make_session(self, room_id: str, info: RoomInfo) -> Any:
        factory = self._session_factory
        if factory is None:
            return RecorderSession(self, room_id, info)
        return factory(self, room_id, info)

    def _make_watcher(
        self,
        room_id: str,
        info: RoomInfo,
        on_update: Callable[[dict[str, Any]], None],
    ) -> Any:
        factory = self._watcher_factory
        if factory is None:
            return DanceWatcher(self, room_id, info, on_update=on_update)
        return factory(self, room_id, info, on_update)

    def update_room_metadata(self, room_id: str, info: RoomInfo) -> None:
        with self._lock:
            room = self.config.room(room_id)
            if room is None:
                return
            if info.streamer and room.streamer != info.streamer:
                room.streamer = info.streamer[:200]
            if info.title and room.title != info.title:
                room.title = info.title[:500]

    def refresh(self, room_id: str | None = None) -> None:
        if room_id is not None:
            with self._lock:
                worker = self._workers.get(room_id)
            if worker is None:
                raise ValueError(f"未找到直播间：{room_id}")
            worker.post_command("refresh")
            return
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.post_command("refresh")

    # --------------------------------------------------------------- room CRUD
    def add_room(
        self,
        info: RoomInfo,
        *,
        auto_record: bool = True,
        quality: str = "auto",
        cdn: str = "auto",
        record_replay: bool = False,
        record_mode: str = "always",
        start_worker: bool = True,
    ) -> RoomConfig:
        room_id = str(info.room_id or "").strip()
        if not room_id:
            raise ValueError("直播间信息无效：缺少房间号")
        platform = normalize_platform(getattr(info, "platform", ""), "huya") or "huya"
        platform, native = split_room_key(room_id, platform)
        room_id = canonical_room_id(platform, native)
        try:
            info.platform = platform
            info.native_id = native
            info.room_id = room_id
        except Exception:  # noqa: BLE001 - 兼容自定义 info 对象
            pass
        with self._lock:
            if self.config.room(room_id) is not None:
                raise ValueError(f"直播间 {room_id} 已在列表中")
            if self._shutting_down:
                raise RuntimeError("应用正在退出")
            room = RoomConfig(
                room_id=room_id,
                streamer=(info.streamer or "")[:200],
                title=(info.title or "")[:500],
                auto_record=bool(auto_record),
                quality=(quality or "auto").strip()[:80] or "auto",
                cdn=(cdn or "auto").strip()[:40] or "auto",
                record_replay=bool(record_replay),
                record_mode=normalize_record_mode(record_mode),
                platform=platform,
            )
            self.config.rooms.append(room)
            worker: RoomWorker | None = None
            if start_worker:
                worker = RoomWorker(self, room_id, info)
                self._workers[room_id] = worker
        if worker is not None:
            worker.start()
        self._persist()
        log.info(
            "已添加直播间：[%s %s]（自动录制：%s，模式：%s，画质：%s）",
            room_id,
            room.streamer or "未知主播",
            "开" if room.auto_record else "关",
            "仅跳舞" if room.record_mode == "dance" else "全程",
            room.quality,
        )
        return room

    def update_room(
        self,
        room_id: str,
        *,
        auto_record: bool | None = None,
        quality: str | None = None,
        cdn: str | None = None,
        record_replay: bool | None = None,
        record_mode: str | None = None,
    ) -> RoomConfig:
        with self._lock:
            room = self.config.room(room_id)
            if room is None:
                raise ValueError(f"未找到直播间：{room_id}")
            if auto_record is not None:
                room.auto_record = bool(auto_record)
            if quality is not None:
                room.quality = (quality or "auto").strip()[:80] or "auto"
            if cdn is not None:
                room.cdn = (cdn or "auto").strip()[:40] or "auto"
            if record_replay is not None:
                room.record_replay = bool(record_replay)
            if record_mode is not None:
                room.record_mode = normalize_record_mode(record_mode)
            updated = replace(room)
            worker = self._workers.get(room_id)
        self._persist()
        if worker is not None:
            worker.wake()
        log.info(
            "已更新直播间设置：[%s %s]（自动录制：%s，模式：%s，画质：%s，线路：%s）",
            room_id,
            updated.streamer or "未知主播",
            "开" if updated.auto_record else "关",
            "仅跳舞" if updated.record_mode == "dance" else "全程",
            updated.quality,
            updated.cdn,
        )
        return updated

    def remove_room(self, room_id: str) -> None:
        with self._lock:
            room = self.config.room(room_id)
            if room is None:
                raise ValueError(f"未找到直播间：{room_id}")
            name = room.streamer
            worker = self._workers.pop(room_id, None)
            self.config.rooms = [item for item in self.config.rooms if item.room_id != room_id]
        if worker is not None:
            worker.stop("room_removed")
            worker.join_all(timeout=12.0)
        self._persist()
        log.info("已删除直播间：[%s %s]", room_id, name or "未知主播")

    # ------------------------------------------------------------- recording UI
    def start_recording(self, room_id: str) -> None:
        with self._lock:
            worker = self._workers.get(room_id)
            if worker is None:
                raise ValueError(f"未找到直播间：{room_id}")
        worker.post_command("start_manual")

    def stop_recording(self, room_id: str) -> None:
        with self._lock:
            worker = self._workers.get(room_id)
            if worker is None:
                raise ValueError(f"未找到直播间：{room_id}")
        worker.post_command("stop_manual")

    def start_all_live(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.post_command("start_manual", {"quiet": True})

    def stop_all(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.post_command("stop_manual", {"quiet": True})

    def update_settings(self, settings: GlobalSettings) -> None:
        with self._lock:
            if self._shutting_down:
                raise RuntimeError("应用正在退出")
            self.config.settings = settings
        self._persist()
        self._resolve_ffmpeg(force=True)
        log.info("设置已保存")
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.wake()

    # ------------------------------------------------------------- stats/snapshot
    def record_segment(self, result: SegmentResult) -> None:
        with self._lock:
            self._stats["files"] += 1
            self._stats["bytes"] += int(result.size)
        self.emit(
            "segment_recorded",
            room_id=result.room_id,
            path=result.path,
            bytes=result.size,
            part=result.part,
            title=result.title,
            reason=result.reason,
        )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            settings = replace(self.config.settings)
            rooms = [replace(room) for room in self.config.rooms]
            workers = dict(self._workers)
            stats = dict(self._stats)
            shutting_down = self._shutting_down
        root = resolve_record_root(self.config_path, settings)
        data_rooms: list[dict[str, Any]] = []
        for room in rooms:
            worker = workers.get(room.room_id)
            if worker is not None:
                data = worker.snapshot(room)
            else:
                data = {
                    "room_id": room.room_id,
                    "platform": room.platform,
                    "native_id": split_room_key(room.room_id, room.platform)[1],
                    "streamer": room.streamer,
                    "title": room.title,
                    "status": "checking",
                    "live_status": "unknown",
                    "is_live": False,
                    "is_recording": False,
                    "can_start": False,
                    "recording": None,
                    "error": "",
                    "auto_record": room.auto_record,
                    "quality": room.quality,
                    "cdn": room.cdn,
                    "record_replay": room.record_replay,
                    "record_mode": room.record_mode,
                    "dance_mode": room.record_mode == "dance",
                    "dance": {
                        "state": "idle",
                        "dancing": False,
                        "score": 0.0,
                        "reason": "等待跳舞检测" if room.record_mode == "dance" else "未在检测跳舞",
                        "progress": 0.0,
                        "running": False,
                    },
                    "dance_dancing": False,
                    "qualities": [],
                    "cdns": [],
                    "manual_force": False,
                    "manual_paused": False,
                }
            data["folder"] = str(
                make_room_directory(
                    root,
                    room_id=room.room_id,
                    streamer=data.get("streamer") or room.streamer,
                    template=settings.folder_template,
                )
            )
            data_rooms.append(data)
        ffmpeg = self._ffmpeg_path
        counts = {
            "monitor": len(data_rooms),
            "live": sum(1 for room in data_rooms if room.get("is_live")),
            "recording": sum(1 for room in data_rooms if room.get("is_recording")),
            "error": sum(1 for room in data_rooms if room.get("status") == "error"),
        }
        return {
            "version": __version__,
            "config_path": str(self.config_path),
            "record_root": str(root),
            "ffmpeg_path": str(ffmpeg) if ffmpeg is not None else "",
            "ffmpeg_ready": ffmpeg is not None,
            "settings": asdict(settings),
            "stats": stats,
            "rooms": data_rooms,
            "counts": counts,
            "shutting_down": shutting_down,
        }

    # ----------------------------------------------------------------- shutdown
    def shutdown(self, timeout: float = 12.0) -> None:
        with self._lock:
            if self._shutting_down:
                workers = list(self._workers.values())
            else:
                self._shutting_down = True
                workers = list(self._workers.values())
        for worker in workers:
            worker.stop("app_exit")
        deadline = time.monotonic() + max(0.1, timeout)
        for worker in workers:
            worker.join_all(timeout=max(0.05, deadline - time.monotonic()))
        with self._lock:
            self._workers.clear()
        self._persist()
        log.info("所有录制任务已停止，配置已保存")
