import unittest
from pathlib import Path

from huya_recorder.recorder import build_ffmpeg_command


class RecorderCommandTests(unittest.TestCase):
    def test_flv_command(self) -> None:
        cmd = build_ffmpeg_command("ffmpeg", "https://example.com/stream.flv?x=1", Path("out.flv"), "flv", 30)
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-c", cmd)
        self.assertEqual(cmd[cmd.index("-c") + 1], "copy")
        self.assertEqual(cmd[cmd.index("-f") + 1], "flv")
        self.assertEqual(cmd[cmd.index("-rw_timeout") + 1], "30000000")
        self.assertEqual(cmd[cmd.index("-map") + 1], "0:v?")
        self.assertIn("0:a?", cmd)
        self.assertEqual(cmd[-1], "out.flv")
        self.assertIn("https://example.com/stream.flv?x=1", cmd)

    def test_formats(self) -> None:
        self.assertEqual(
            build_ffmpeg_command("ffmpeg", "u", Path("o.ts"), "ts")[
                build_ffmpeg_command("ffmpeg", "u", Path("o.ts"), "ts").index("-f") + 1
            ],
            "mpegts",
        )
        cmd = build_ffmpeg_command("ffmpeg", "u", Path("o.mkv"), "mkv")
        self.assertEqual(cmd[cmd.index("-f") + 1], "matroska")

    def test_proxy_is_passed_to_ffmpeg(self) -> None:
        cmd = build_ffmpeg_command(
            "ffmpeg", "u", Path("o.flv"), "flv", 30, "http://127.0.0.1:7890"
        )
        self.assertEqual(cmd[cmd.index("-http_proxy") + 1], "http://127.0.0.1:7890")
        self.assertLess(cmd.index("-http_proxy"), cmd.index("-i"))

    def test_no_proxy_option_by_default(self) -> None:
        cmd = build_ffmpeg_command("ffmpeg", "u", Path("o.flv"))
        self.assertNotIn("-http_proxy", cmd)


if __name__ == "__main__":
    unittest.main()
