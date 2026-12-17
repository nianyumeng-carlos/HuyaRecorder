import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path

from huya_recorder.config import load_config
from huya_recorder.huya import parse_room_html
from huya_recorder.logging_setup import setup_logging
from huya_recorder.manager import RecorderManager
from tests import close_logging

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def wait_until(predicate, timeout: float = 3.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class FakeClient:
    def __init__(self, info):
        self.info = info
        self.requests = []
        self.lock = threading.Lock()

    def fetch_room(self, ref):
        with self.lock:
            self.requests.append(ref)
            return replace(self.info)

    def set_info(self, info):
        with self.lock:
            self.info = info


class FakeSession:
    def __init__(self, manager, room_id, info):
        self.manager = manager
        self.room_id = room_id
        self.info = info
        self.alive = False
        self.stop_reasons = []
        self.received = []
        self.started = False

    def start(self):
        self.started = True
        self.alive = True

    def is_alive(self):
        return self.alive

    def request_stop(self, reason="stopped"):
        self.stop_reasons.append(reason)
        self.alive = False

    def on_info(self, info):
        self.received.append(info)
        self.info = info

    def snapshot(self):
        return {
            "active": self.alive,
            "recording": True,
            "duration": 1.0,
            "size": 1024,
            "path": "recordings/test.flv",
            "part": 1,
            "quality": "auto",
            "cdn": "AL",
            "scheme": "https",
            "segment_title": self.info.title,
        }

    def join(self, timeout=None):
        return None


class ManagerHarness:
    def __init__(self, info, auto_record=True, record_replay=False):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        setup_logging(self.root / "logs")
        self.client = FakeClient(info)
        self.sessions = []
        self.events = []
        self.flags = {}

        def session_factory(manager, room_id, initial_info):
            flags = self.flags
            session = FakeSession(manager, room_id, initial_info)

            def request_stop(reason="stopped"):
                if flags.get("hold_stop"):
                    session.stop_reasons.append(reason)
                    return
                session.stop_reasons.append(reason)
                session.alive = False

            session.request_stop = request_stop
            self.sessions.append(session)
            return session

        self.manager = RecorderManager(
            self.root / "config.json",
            client_factory=lambda proxy: self.client,
            session_factory=session_factory,
            event_hook=lambda kind, payload: self.events.append((kind, payload)),
            ffmpeg_finder=lambda preferred: Path(__import__("sys").executable),
        )
        self.manager.add_room(info, auto_record=auto_record, record_replay=record_replay)

    def room(self):
        return self.manager.snapshot()["rooms"][0]

    def close(self):
        self.manager.shutdown(timeout=2.0)
        close_logging()
        self.tmp.cleanup()


class ManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live_info = parse_room_html(
            (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig"),
            input_ref="660000",
        )
        cls.offline_info = parse_room_html(
            (FIXTURES / "huya_660282_offline.html").read_text(encoding="utf-8-sig"),
            input_ref="660282",
        )

    def test_auto_record_starts_and_manual_stop_pauses(self):
        harness = ManagerHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.sessions))
            session = harness.sessions[0]
            self.assertTrue(session.started)
            self.assertTrue(wait_until(lambda: harness.room()["is_recording"]))
            self.assertTrue(harness.room()["is_live"])
            self.assertEqual(harness.manager.snapshot()["counts"]["recording"], 1)

            harness.manager.stop_recording("660000")
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(session.stop_reasons, ["manual"])
            self.assertTrue(harness.room()["manual_paused"])
            # 直播状态未变化时，不应自动重新开始
            time.sleep(0.5)
            self.assertEqual(len(harness.sessions), 1)

            # 下播再开播：暂停标记清除，自动录制重新开始
            offline = replace(self.live_info, status="offline", lines=[], qualities=[], live_id="")
            harness.client.set_info(offline)
            harness.manager.refresh("660000")
            self.assertTrue(wait_until(lambda: harness.room()["live_status"] == "offline"))
            harness.client.set_info(replace(self.live_info, live_id="new-live-id"))
            harness.manager.refresh("660000")
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 2, timeout=3.0))
            self.assertFalse(harness.room()["manual_paused"])
        finally:
            harness.close()

    def test_add_room_without_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            setup_logging(root / "logs")
            client = FakeClient(self.live_info)
            manager = RecorderManager(
                root / "config.json",
                client_factory=lambda proxy: client,
                ffmpeg_finder=lambda preferred: Path(__import__("sys").executable),
            )
            try:
                manager.add_room(self.live_info, start_worker=False)
                snapshot = manager.snapshot()
                self.assertEqual(snapshot["counts"]["monitor"], 1)
                self.assertEqual(snapshot["counts"]["recording"], 0)
                self.assertTrue(snapshot["rooms"][0]["auto_record"])
                saved = load_config(root / "config.json")
                self.assertEqual(len(saved.rooms), 1)
                self.assertTrue(saved.rooms[0].auto_record)
                self.assertFalse(manager._workers)
            finally:
                manager.shutdown(timeout=2.0)
                close_logging()

    def test_offline_add_and_manual_start(self):
        harness = ManagerHarness(self.offline_info, auto_record=False)
        try:
            self.assertTrue(wait_until(lambda: harness.room()["status"] == "offline"))
            harness.manager.start_recording("660282")
            time.sleep(0.3)
            self.assertEqual(harness.sessions, [])
            self.assertFalse(harness.room()["can_start"])

            harness.client.set_info(replace(self.live_info, room_id="660282", streamer="赛事"))
            harness.manager.refresh("660282")
            self.assertTrue(wait_until(lambda: harness.room()["live_status"] == "live"))
            time.sleep(0.3)
            self.assertEqual(harness.sessions, [])  # auto_record 关闭

            harness.manager.start_recording("660282")
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
        finally:
            harness.close()

    def test_disabling_auto_stops_only_auto_session(self):
        harness = ManagerHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.sessions))
            harness.manager.update_room("660000", auto_record=False)
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(harness.sessions[0].stop_reasons, ["auto_disabled"])
            time.sleep(0.3)
            self.assertEqual(len(harness.sessions), 1)

            harness.manager.start_recording("660000")
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 2))
            harness.manager.update_room("660000", auto_record=True)
            harness.manager.update_room("660000", auto_record=False)
            time.sleep(0.3)
            self.assertTrue(harness.room()["is_recording"])  # 手动发起的录制不受自动开关影响
            self.assertTrue(harness.sessions[1].alive)
        finally:
            harness.close()

    def test_replay_requires_flag(self):
        replay_info = replace(self.live_info, status="replay")
        harness = ManagerHarness(replay_info, auto_record=True, record_replay=False)
        try:
            self.assertTrue(wait_until(lambda: harness.room()["live_status"] == "replay"))
            time.sleep(0.3)
            self.assertEqual(harness.sessions, [])
            harness.manager.update_room("660000", record_replay=True)
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            harness.manager.update_room("660000", record_replay=False)
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(harness.sessions[0].stop_reasons, ["replay"])
        finally:
            harness.close()

    def test_title_change_pushed_to_session(self):
        harness = ManagerHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.sessions))
            new_info = replace(self.live_info, title="新的直播标题")
            harness.client.set_info(new_info)
            harness.manager.refresh("660000")
            self.assertTrue(
                wait_until(
                    lambda: any(item.title == "新的直播标题" for item in harness.sessions[0].received)
                )
            )
            self.assertTrue(wait_until(lambda: harness.room()["title"] == "新的直播标题"))
        finally:
            harness.close()

    def test_remove_room_stops_session_and_persists(self):
        harness = ManagerHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.sessions))
            harness.manager.remove_room("660000")
            self.assertEqual(harness.sessions[0].stop_reasons[0], "room_removed")
            self.assertEqual(harness.manager.snapshot()["rooms"], [])
            saved = load_config(harness.root / "config.json")
            self.assertEqual(saved.rooms, [])
        finally:
            harness.close()

    def test_manual_start_before_first_poll_is_kept(self):
        # 配置中已有房间，启动时尚未查询到信息；此时手动开始应等待首个结果。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            setup_logging(root / "logs")
            config = load_config(root / "config.json")
            config.rooms.append(__import__("huya_recorder.config", fromlist=["RoomConfig"]).RoomConfig(room_id="660000", auto_record=False))
            from huya_recorder.config import save_config

            save_config(root / "config.json", config)
            client = FakeClient(self.live_info)
            sessions = []

            def factory(manager, room_id, info):
                session = FakeSession(manager, room_id, info)
                sessions.append(session)
                return session

            manager = RecorderManager(
                root / "config.json",
                client_factory=lambda proxy: client,
                session_factory=factory,
                ffmpeg_finder=lambda preferred: Path(__import__("sys").executable),
            )
            try:
                manager.start_recording("660000")
                self.assertTrue(wait_until(lambda: len(sessions) == 1))
                self.assertTrue(sessions[0].alive)
            finally:
                manager.shutdown(timeout=2.0)
                close_logging()

    def test_settings_persist(self):
        harness = ManagerHarness(self.live_info)
        try:
            settings = harness.manager.get_settings()
            settings.poll_interval = 7
            harness.manager.update_settings(settings)
            saved = load_config(harness.root / "config.json")
            self.assertEqual(saved.settings.poll_interval, 7)
        finally:
            harness.close()


if __name__ == "__main__":
    unittest.main()
