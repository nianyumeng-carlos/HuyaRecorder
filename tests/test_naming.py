import unittest
from datetime import datetime
from pathlib import Path

from huya_recorder.naming import (
    format_duration,
    human_size,
    make_room_directory,
    make_segment_path,
    sanitize_component,
    unique_path,
)


class NamingTests(unittest.TestCase):
    def test_sanitize_replaces_invalid_windows_chars(self) -> None:
        self.assertEqual(sanitize_component('a<b>c:d"e/f\\g|h?i*j'), "a＜b＞c：d＂e／f＼g｜h？i＊j")

    def test_sanitize_removes_trailing_dots_and_reserved_names(self) -> None:
        self.assertEqual(sanitize_component("name... "), "name")
        self.assertEqual(sanitize_component("CON"), "_CON")

    def test_segment_path_uses_template_and_sanitizes_title(self) -> None:
        path = make_segment_path(
            Path("D:/recordings/660000"),
            room_id="660000",
            streamer="主播",
            title="标题: / 测试? * ",
            start=datetime(2026, 12, 17, 22, 0, 0),
            part=1,
            template="录制-{room_id}-{start_time}-{part}-{title}",
        )
        self.assertEqual(path.name, "录制-660000-20261217-220000-001-标题： ／ 测试？ ＊.flv")

    def test_long_filename_is_truncated_with_extension(self) -> None:
        path = make_segment_path(
            Path("D:/recordings/1"),
            room_id="1",
            streamer="x",
            title="长" * 500,
            start=datetime(2026, 1, 2, 3, 4, 5),
            part=12,
            ext="mkv",
            max_len=60,
        )
        self.assertLessEqual(len(path.name), 60)
        self.assertTrue(path.name.endswith(".mkv"))

    def test_room_directory(self) -> None:
        directory = make_room_directory(
            Path("D:/recordings"), room_id="660000", streamer="虎牙:赛事"
        )
        self.assertEqual(directory, Path("D:/recordings/660000-虎牙：赛事"))

    def test_human_helpers(self) -> None:
        self.assertEqual(format_duration(65), "01:05")
        self.assertEqual(format_duration(3725), "01:02:05")
        self.assertEqual(human_size(1024), "1.0 KB")

    def test_unique_path(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "a.jpg"
            target.write_bytes(b"1")
            second = unique_path(target)
            self.assertEqual(second.name, "a_2.jpg")


if __name__ == "__main__":
    unittest.main()
