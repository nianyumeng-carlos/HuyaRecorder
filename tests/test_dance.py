import math
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from huya_recorder.config import (
    GlobalSettings,
    RoomConfig,
    normalize_dance_sensitivity,
    normalize_record_mode,
)
from huya_recorder.dance import (
    DANCE_THRESHOLDS,
    DanceGate,
    pick_dance_quality,
)
from huya_recorder.huya import parse_room_html
from huya_recorder.logging_setup import setup_logging
from huya_recorder.manager import RecorderManager
from tests import close_logging
from tests.test_manager import FIXTURES, FakeClient, FakeSession, wait_until

try:
    import numpy as np
except ImportError:  # pragma: no cover - 仅用于缺少依赖的环境
    np = None


class FakeWatcher:
    def __init__(self, manager, room_id, info, on_update):
        self.manager = manager
        self.room_id = room_id
        self.info = info
        self.on_update = on_update
        self.alive = False
        self.stop_reasons = []
        self.received = []
        self.reading = {
            "state": "watching",
            "dancing": False,
            "score": 0.0,
            "reason": "等待检测",
            "progress": 0.0,
            "running": True,
        }

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive

    def stop(self, reason="stopped"):
        self.stop_reasons.append(reason)
        self.alive = False

    def snapshot(self):
        data = dict(self.reading)
        data["running"] = self.alive
        return data

    def on_info(self, info):
        self.received.append(info)
        self.info = info

    def publish(self, **changes):
        self.reading.update(changes)
        self.on_update(dict(self.reading))


class DanceHarness:
    def __init__(self, info, auto_record=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        setup_logging(self.root / "logs")
        self.client = FakeClient(info)
        self.sessions = []
        self.watchers = []
        self.events = []

        def session_factory(manager, room_id, initial_info):
            session = FakeSession(manager, room_id, initial_info)
            self.sessions.append(session)
            return session

        def watcher_factory(manager, room_id, initial_info, on_update):
            watcher = FakeWatcher(manager, room_id, initial_info, on_update)
            self.watchers.append(watcher)
            return watcher

        self.manager = RecorderManager(
            self.root / "config.json",
            client_factory=lambda proxy: self.client,
            session_factory=session_factory,
            watcher_factory=watcher_factory,
            event_hook=lambda kind, payload: self.events.append((kind, payload)),
            ffmpeg_finder=lambda preferred: Path(__import__("sys").executable),
        )
        self.manager.add_room(
            info,
            auto_record=auto_record,
            record_mode="dance",
        )

    def room(self):
        return self.manager.snapshot()["rooms"][0]

    def close(self):
        self.manager.shutdown(timeout=2.0)
        close_logging()
        self.tmp.cleanup()


class ConfigModeTests(unittest.TestCase):
    def test_record_mode_normalization_and_persistence(self):
        self.assertEqual(normalize_record_mode("仅跳舞时录制"), "dance")
        self.assertEqual(normalize_record_mode("dance"), "dance")
        self.assertEqual(normalize_record_mode("其它"), "always")
        room = RoomConfig.from_dict({"room_id": "660000", "record_mode": "仅跳舞"})
        self.assertIsNotNone(room)
        self.assertEqual(room.record_mode, "dance")

        settings = GlobalSettings.from_dict(
            {
                "dance_sensitivity": "高（更灵敏）",
                "dance_start_seconds": 1,
                "dance_stop_seconds": 999,
            }
        )
        self.assertEqual(settings.dance_sensitivity, "high")
        self.assertEqual(settings.dance_start_seconds, 2)
        self.assertEqual(settings.dance_stop_seconds, 300)
        self.assertEqual(normalize_dance_sensitivity("防误报"), "low")

    def test_detection_quality_is_lowest(self):
        info = parse_room_html(
            (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig"),
            input_ref="660000",
        )
        quality = pick_dance_quality(info)
        self.assertIsNotNone(quality)
        positive = [item for item in info.qualities if item.bitrate > 0]
        pool = positive or list(info.qualities)
        self.assertEqual(
            quality.bitrate, min(item.bitrate for item in pool)
        )


class DanceGateTests(unittest.TestCase):
    def test_hysteresis_start_and_stop(self):
        gate = DanceGate("normal", start_seconds=5, stop_seconds=25)
        high = DANCE_THRESHOLDS["normal"][0] + 0.1
        low = DANCE_THRESHOLDS["normal"][1] - 0.1
        self.assertEqual(gate.update(high, 0.0), "starting")
        self.assertEqual(gate.update(high, 4.0), "starting")
        self.assertAlmostEqual(gate.progress, 0.8, places=2)
        self.assertEqual(gate.update(high, 5.0), "dancing")
        self.assertTrue(gate.dancing)

        self.assertEqual(gate.update(low, 10.0), "dancing")
        self.assertEqual(gate.update(high, 20.0), "dancing")
        self.assertEqual(gate.update(low, 30.0), "dancing")
        self.assertEqual(gate.update(low, 55.0), "watching")
        self.assertFalse(gate.dancing)

    def test_interrupt_resets_starting_timer(self):
        gate = DanceGate("normal", start_seconds=5, stop_seconds=25)
        high = DANCE_THRESHOLDS["normal"][0] + 0.1
        gate.update(high, 0.0)
        gate.update(high, 3.0)
        gate.interrupt()
        self.assertEqual(gate.state, "watching")
        self.assertEqual(gate.update(high, 4.0), "starting")


def _beat_audio_bytes():
    sample_rate = 16000
    duration = 4.0
    total = int(sample_rate * duration)
    t = np.arange(total) / sample_rate
    rng = np.random.default_rng(7)
    data = rng.normal(0, 0.03, total)
    for index in range(8):
        start = int(index * 0.5 * sample_rate)
        length = int(0.08 * sample_rate)
        envelope = np.exp(-np.linspace(0, 6, length))
        data[start : start + length] += rng.normal(0, 1, length) * envelope * 0.35
    data = np.clip(data, -1, 1)
    return (data * 32767).astype("<i2").tobytes()


def _upper_body(phase, *, animate, with_hips=False):
    points = {index: (0.5, 0.5, 0.0) for index in range(33)}
    points[0] = (0.5, 0.25, 1.0)
    points[11] = (0.4, 0.42, 1.0)
    points[12] = (0.6, 0.42, 1.0)
    points[13] = (0.34, 0.55, 0.9)
    points[14] = (0.66, 0.55, 0.9)
    points[15] = (0.28, 0.40, 0.9)
    points[16] = (0.72, 0.40, 0.9)
    if animate:
        sine = math.sin(phase)
        cosine = math.cos(phase)
        points[13] = (0.34 + 0.03 * sine, 0.55, 0.9)
        points[14] = (0.66 - 0.03 * sine, 0.55, 0.9)
        points[15] = (0.28 + 0.22 * sine, 0.38 + 0.18 * cosine, 0.9)
        points[16] = (0.72 - 0.22 * sine, 0.38 - 0.18 * cosine, 0.9)
        points[0] = (0.5 + 0.06 * sine, 0.25, 1.0)
    if with_hips:
        sway = 0.08 * math.sin(phase) if animate else 0.0
        points[23] = (0.43 + sway, 0.68, 0.8)
        points[24] = (0.57 + sway, 0.68, 0.8)
    return points


@unittest.skipUnless(np is not None, "需要 numpy 才能运行跳舞检测测试")
class DetectorTests(unittest.TestCase):
    def _run_detector(self, animate, with_hips=False):
        from huya_recorder.dance import DanceDetector

        detector = DanceDetector(enable_pose=False)
        detector.ingest_audio(_beat_audio_bytes())
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            detector.ingest_pose(
                _upper_body(phase, animate=animate, with_hips=with_hips),
                now - (23 - index) * 0.25,
            )
        reading = None
        for _ in range(4):
            reading = detector.reading(now + 0.01)
        detector.close()
        return reading

    def test_periodic_upper_body_with_beats_scores_high(self):
        reading = self._run_detector(True, with_hips=True)
        self.assertGreater(reading.score, 0.6)
        self.assertGreater(reading.pose_score, 0.7)
        self.assertEqual(round(reading.bpm), 120)
        self.assertTrue(reading.pose_visible)

    def test_closeup_without_hips_does_not_trigger(self):
        reading = self._run_detector(True, with_hips=False)
        self.assertLess(reading.score, 0.2)
        self.assertLess(reading.pose_score, 0.2)
        self.assertTrue(reading.pose_visible)

    def test_static_person_with_music_does_not_score(self):
        reading = self._run_detector(False, with_hips=True)
        self.assertLess(reading.score, 0.2)
        self.assertLess(reading.pose_score, 0.2)


class ManagerDanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live_info = parse_room_html(
            (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig"),
            input_ref="660000",
        )

    def test_waits_for_dance_then_records_and_stops(self):
        harness = DanceHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.watchers))
            watcher = harness.watchers[0]
            self.assertTrue(watcher.is_alive())
            self.assertFalse(harness.room()["is_recording"])
            room = harness.room()
            self.assertTrue(room["dance_mode"])
            self.assertEqual(room["record_mode"], "dance")
            self.assertEqual(room["dance"]["state"], "watching")
            time.sleep(0.4)
            self.assertEqual(harness.sessions, [])

            watcher.publish(
                state="dancing",
                dancing=True,
                score=0.8,
                reason="检测到跳舞",
            )
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            self.assertTrue(harness.room()["dance_dancing"])

            watcher.publish(
                state="watching",
                dancing=False,
                score=0.1,
                reason="等待检测",
            )
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(harness.sessions[0].stop_reasons, ["dance_stopped"])

            # 停止跳舞后继续观察，但不应自动重新录制
            time.sleep(0.3)
            self.assertEqual(len(harness.sessions), 1)
            self.assertTrue(watcher.is_alive())

            # 再次检测到跳舞后自动重新开始
            watcher.publish(
                state="dancing",
                dancing=True,
                score=0.9,
                reason="检测到跳舞",
            )
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 2))
        finally:
            harness.close()

    def test_manual_start_overrides_dance_observation(self):
        harness = DanceHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.watchers))
            watcher = harness.watchers[0]
            harness.manager.start_recording("660000")
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            self.assertTrue(wait_until(lambda: not watcher.is_alive()))
            self.assertEqual(watcher.stop_reasons, ["paused"])

            harness.manager.stop_recording("660000")
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(harness.sessions[0].stop_reasons, ["manual"])
            self.assertFalse(harness.room()["manual_force"])
            time.sleep(0.3)
            self.assertEqual(len(harness.sessions), 1)
        finally:
            harness.close()

    def test_switch_to_always_starts_recording(self):
        harness = DanceHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.watchers))
            watcher = harness.watchers[0]
            time.sleep(0.3)
            self.assertEqual(harness.sessions, [])

            harness.manager.update_room("660000", record_mode="always")
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            self.assertTrue(wait_until(lambda: not watcher.is_alive()))
            self.assertFalse(harness.room()["dance_mode"])
        finally:
            harness.close()

    def test_offline_room_does_not_start_watcher(self):
        offline = replace(
            self.live_info,
            status="offline",
            lines=[],
            qualities=[],
            live_id="",
        )
        harness = DanceHarness(offline)
        try:
            self.assertTrue(wait_until(lambda: harness.room()["status"] == "offline"))
            time.sleep(0.4)
            self.assertEqual(harness.watchers, [])
            self.assertEqual(harness.sessions, [])
        finally:
            harness.close()


if __name__ == "__main__":
    unittest.main()
