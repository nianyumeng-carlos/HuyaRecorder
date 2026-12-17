import base64
import hashlib
import re
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from huya_recorder.errors import InvalidRoomRefError, RoomNotFoundError, StreamUrlError
from huya_recorder.huya import (
    build_candidates,
    build_stream_url,
    normalize_room_ref,
    order_lines,
    parse_room_html,
    pick_quality,
)
from huya_recorder.models import QualityOption

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name: str, token: str = ""):
    html = (FIXTURES / name).read_text(encoding="utf-8-sig")
    return parse_room_html(html, input_ref=token)


class HuyaParserTests(unittest.TestCase):
    def test_live_room_fixture(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        self.assertEqual(info.room_id, "660000")
        self.assertEqual(info.status, "live")
        self.assertIn("英雄联盟赛事", info.streamer)
        self.assertIn("S16", info.title)
        self.assertEqual(len(info.lines), 6)
        self.assertTrue(info.recordable)
        self.assertEqual([q.name for q in info.qualities][:3], ["2K HDR", "2K", "蓝光10M"])
        self.assertEqual(info.qualities[0].codec_type, 1)
        self.assertEqual(info.channel_uid, "1346609715")
        self.assertEqual(info.live_id, "7701271652581421263")

    def test_offline_room_fixture(self) -> None:
        info = load_fixture("huya_660282_offline.html", "660282")
        self.assertEqual(info.room_id, "660282")
        self.assertEqual(info.status, "offline")
        self.assertEqual(info.lines, [])
        self.assertEqual(info.qualities, [])
        self.assertFalse(info.recordable)
        self.assertEqual(info.streamer, "2026王者荣耀主播联赛")
        self.assertIn("主播联赛总决赛", info.title)

    def test_replay_room_fixture(self) -> None:
        info = load_fixture("huya_572329_replay.html", "572329")
        self.assertEqual(info.room_id, "572329")
        self.assertEqual(info.status, "replay")
        self.assertFalse(info.recordable)

    def test_invalid_page_raises(self) -> None:
        with self.assertRaises(RoomNotFoundError):
            parse_room_html(
                '<html><title>官方直播间--虎牙直播</title><body class="liveStatus-off"></body></html>',
                input_ref="999999999",
            )

    def test_quality_pick_auto_prefers_h264(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        quality, warning = pick_quality(info, "auto")
        self.assertIsNone(warning)
        self.assertEqual(quality.name, "蓝光10M")
        self.assertEqual(quality.codec_type, 0)
        self.assertEqual(quality.bitrate, 10000)

    def test_quality_pick_explicit_and_fallback(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        quality, warning = pick_quality(info, "2K HDR")
        self.assertIsNone(warning)
        self.assertEqual(quality.codec_type, 1)
        self.assertEqual(quality.bitrate, 14100)
        quality, warning = pick_quality(info, "不存在的画质")
        self.assertEqual(quality.name, "蓝光10M")
        self.assertIsNotNone(warning)

    def test_offline_pick_quality_returns_none(self) -> None:
        info = load_fixture("huya_660282_offline.html", "660282")
        quality, warning = pick_quality(info, "auto")
        self.assertIsNone(quality)
        self.assertIsNone(warning)

    def test_line_ordering_and_preference(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        ordered = order_lines(info.lines)
        self.assertEqual(ordered[0].cdn, "AL")
        self.assertEqual(ordered[0].priority, 8)
        self.assertEqual(ordered[-1].cdn, "AL13")  # 优先级 -1 的线路排最后
        preferred = order_lines(info.lines, "TX")
        self.assertEqual([line.cdn for line in preferred[:2]], ["TX", "AL"])
        # 指定不存在的线路代码时保持原有优先级顺序
        self.assertEqual(order_lines(info.lines, "NOPE"), ordered)

    def test_signed_url_matches_documented_algorithm(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        # 该 fixture 是 liveSourceType=12 的轮播源，不会走重新签名分支；
        # 这里显式改成需要重新签名的普通直播源。
        info.screen_type = 0
        info.live_source_type = 0
        line = info.lines[0]
        quality, _ = pick_quality(info, "流畅")
        with mock.patch("huya_recorder.huya._random.random", return_value=0.5):
            url = build_stream_url(info, line, quality)
        parts = urlsplit(url)
        self.assertEqual(parts.scheme, "https")
        self.assertEqual(parts.netloc, "al-game.flv.huya.com")
        self.assertEqual(parts.path, f"/src/{line.stream_name}.flv")
        params = {key: values[0] for key, values in parse_qs(parts.query).items()}
        self.assertEqual(params["wsTime"], "6b23ec42")
        self.assertEqual(params["ratio"], "500")
        self.assertEqual(params["u"], "1134703440")
        self.assertEqual(params["seqid"], "1798862964215")
        self.assertEqual(params["uuid"], "161733750")
        self.assertEqual(params["wsSecret"], "4b610c3545e97d5d193c2fdf937a2a94")
        # 独立复算一次 yt-dlp 文档中的公式
        fm = base64.b64decode(params["fm"]).decode().split("_")[0]
        ct = int("6b23ec42", 16) + 0.5
        uid = line.presenter_uid
        seqid = str(int(ct * 1000) + uid)
        ss = hashlib.md5(f"{seqid}|huya_live|100".encode()).hexdigest()
        expected_secret = hashlib.md5(
            f"{fm}_{params['u']}_{line.stream_name}_{ss}_6b23ec42".encode()
        ).hexdigest()
        self.assertEqual(params["wsSecret"], expected_secret)

    def test_passthrough_signature_uses_page_anti_code(self) -> None:
        # 当前虎牙普通直播间（screenType=1）页面返回的 wsSecret 可直接使用。
        info = load_fixture("huya_660000_live.html", "660000")
        info.screen_type = 1
        info.live_source_type = 0
        line = info.lines[0]
        expected = {key: values[0] for key, values in parse_qs(line.anti_code).items()}
        url = build_stream_url(info, line, pick_quality(info, "流畅")[0])
        params = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        self.assertEqual(params["wsSecret"], expected["wsSecret"])
        self.assertEqual(params["wsTime"], expected["wsTime"])
        self.assertNotIn("u", params)
        self.assertNotIn("seqid", params)
        self.assertEqual(params["ratio"], "500")

    def test_no_ratio_for_50m_quality_without_server_bitrate(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        quality = QualityOption("蓝光50M", 50000, 0, ratio=0)
        url = build_stream_url(info, info.lines[0], quality)
        self.assertNotIn("ratio=", url)

    def test_signed_url_without_ratio(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        url = build_stream_url(info, info.lines[0], None)
        self.assertNotIn("ratio=", url)

    def test_missing_signature_fields_raise(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        line = info.lines[0]
        line.anti_code = "wsTime=6b23ec42"
        with self.assertRaises(StreamUrlError):
            build_stream_url(info, line, None)

    def test_candidates_failover_order_preserves_lines(self) -> None:
        info = load_fixture("huya_660000_live.html", "660000")
        candidates = build_candidates(info, None, "auto")
        self.assertEqual(len(candidates), len(info.lines) * 2)
        ordered = order_lines(info.lines)
        https = candidates[: len(ordered)]
        http = candidates[len(ordered) :]
        self.assertEqual(candidates[0].line.cdn, "AL")
        self.assertTrue(all(item.scheme == "https" for item in https))
        self.assertTrue(all(item.scheme == "http" for item in http))
        self.assertEqual([item.line.cdn for item in https], [line.cdn for line in ordered])
        self.assertEqual([item.line.cdn for item in http], [line.cdn for line in ordered])


class RoomRefTests(unittest.TestCase):
    def test_numeric_and_alias(self) -> None:
        self.assertEqual(normalize_room_ref("660000"), "660000")
        self.assertEqual(normalize_room_ref(" 660000 "), "660000")
        self.assertEqual(normalize_room_ref("lpl"), "lpl")

    def test_links(self) -> None:
        self.assertEqual(normalize_room_ref("https://www.huya.com/660000"), "660000")
        self.assertEqual(normalize_room_ref("https://www.huya.com/lpl?x=1"), "lpl")
        self.assertEqual(normalize_room_ref("www.huya.com/572329/"), "572329")
        self.assertEqual(normalize_room_ref("https://m.huya.com/660000"), "660000")

    def test_invalid(self) -> None:
        for value in ["", "  ", "abc def", "https://example.com/660000", "https://www.huya.com/", "a" * 80]:
            with self.subTest(value=value):
                with self.assertRaises(InvalidRoomRefError):
                    normalize_room_ref(value)


if __name__ == "__main__":
    unittest.main()
