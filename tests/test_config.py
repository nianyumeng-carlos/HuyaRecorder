import json
import tempfile
import unittest
from pathlib import Path

from huya_recorder.config import (
    AppConfig,
    GlobalSettings,
    RoomConfig,
    load_config,
    normalize_proxy,
    resolve_record_root,
    save_config,
)


class ConfigTests(unittest.TestCase):
    def test_defaults_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            config = AppConfig()
            config.rooms.append(RoomConfig(room_id="660000", streamer="赛事", title="t"))
            save_config(path, config)
            loaded = load_config(path)
            self.assertIsInstance(loaded.settings, GlobalSettings)
            self.assertEqual(loaded.rooms[0].room_id, "660000")
            self.assertEqual(loaded.settings.poll_interval, 10)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["version"], 1)

    def test_sanitizes_bad_values(self) -> None:
        settings = GlobalSettings.from_dict(
            {
                "poll_interval": "1",
                "segment_minutes": -5,
                "segment_size_mb": "abc",
                "split_on_title_change": "false",
                "file_format": "AVI",
                "notify": "0",
                "record_root": "  ",
                "folder_template": "",
            }
        )
        self.assertEqual(settings.poll_interval, 3)
        self.assertEqual(settings.segment_minutes, 0)
        self.assertEqual(settings.segment_size_mb, 0)
        self.assertFalse(settings.split_on_title_change)
        self.assertEqual(settings.file_format, "flv")
        self.assertFalse(settings.notify)
        self.assertEqual(settings.record_root, "recordings")
        self.assertEqual(settings.folder_template, "{room_id}-{streamer}")

    def test_duplicate_rooms_are_removed(self) -> None:
        config = AppConfig.from_dict(
            {
                "rooms": [
                    {"room_id": "660000", "streamer": "A"},
                    {"room_id": "660000", "streamer": "B"},
                    {"room_id": "  "},
                ]
            }
        )
        self.assertEqual(len(config.rooms), 1)
        self.assertEqual(config.rooms[0].streamer, "A")

    def test_corrupt_config_is_backed_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{not valid json", encoding="utf-8")
            loaded = load_config(path)
            self.assertEqual(loaded.rooms, [])
            backups = list(Path(tmp).glob("config.json.corrupt-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["rooms"], [])

    def test_resolve_record_root_relative_to_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            root = resolve_record_root(config_path, GlobalSettings(record_root="rec"))
            self.assertEqual(root, (Path(tmp) / "rec").resolve())

    def test_normalize_proxy(self) -> None:
        self.assertEqual(normalize_proxy(""), "")
        self.assertEqual(normalize_proxy("127.0.0.1:7890"), "http://127.0.0.1:7890")
        self.assertEqual(normalize_proxy("socks5://127.0.0.1:1080"), "socks5://127.0.0.1:1080")


if __name__ == "__main__":
    unittest.main()
