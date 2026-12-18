import json
import unittest

from huya_recorder.errors import InvalidRoomRefError, RoomFetchError
from huya_recorder.platforms import (
    MultiPlatformClient,
    _kuaishou_quality_and_lines,
    _parse_xiaohongshu_h5,
    _fetch_tiktok_room,
    normalize_input_ref,
)


class PlatformRefTests(unittest.TestCase):
    def test_normalize_platform_urls(self) -> None:
        cases = [
            ("https://www.huya.com/660000", ("huya", "660000", "660000")),
            ("https://www.douyu.com/9999", ("douyu", "9999", "douyu:9999")),
            ("https://live.bilibili.com/6", ("bilibili", "6", "bilibili:6")),
            ("https://live.douyin.com/73596365817", ("douyin", "73596365817", "douyin:73596365817")),
            ("https://www.tiktok.com/@someone/live", ("tiktok", "someone", "tiktok:someone")),
            ("https://www.tiktok.com/@laras.sterni/live", ("tiktok", "laras.sterni", "tiktok:laras.sterni")),
            (
                "https://m.tiktok.com/share/live/7720578257279634209",
                ("tiktok", "7720578257279634209", "tiktok:7720578257279634209"),
            ),
            ("https://www.youtube.com/@SkyNews/live", ("youtube", "@SkyNews", "youtube:@SkyNews")),
            ("https://live.kuaishou.com/u/pubg98k416", ("kuaishou", "pubg98k416", "kuaishou:pubg98k416")),
            ("https://live.kuaishou.com/profile/pubg98k416", ("kuaishou", "pubg98k416", "kuaishou:pubg98k416")),
            ("https://livev.m.chenzhongtech.com/fw/live/pubg98k416", ("kuaishou", "pubg98k416", "kuaishou:pubg98k416")),
            (
                "https://www.xiaohongshu.com/livestream/570590564302381345",
                ("xiaohongshu", "570590564302381345", "xiaohongshu:570590564302381345"),
            ),
            ("https://www.panda.tv/10000", ("pandatv", "10000", "pandatv:10000")),
        ]
        for ref, expected in cases:
            with self.subTest(ref=ref):
                self.assertEqual(normalize_input_ref(ref), expected)

    def test_platform_short_forms(self) -> None:
        self.assertEqual(
            normalize_input_ref("douyu:9999"), ("douyu", "9999", "douyu:9999")
        )
        self.assertEqual(
            normalize_input_ref("小红书:570590564302381345"),
            ("xiaohongshu", "570590564302381345", "xiaohongshu:570590564302381345"),
        )
        self.assertEqual(
            normalize_input_ref("快手:pubg98k416"),
            ("kuaishou", "pubg98k416", "kuaishou:pubg98k416"),
        )
        self.assertEqual(
            normalize_input_ref("tiktok:laras.sterni"),
            ("tiktok", "laras.sterni", "tiktok:laras.sterni"),
        )
        self.assertEqual(
            normalize_input_ref("tiktok:7720578257279634209"),
            ("tiktok", "7720578257279634209", "tiktok:7720578257279634209"),
        )

    def test_invalid_refs(self) -> None:
        with self.assertRaises(InvalidRoomRefError):
            normalize_input_ref("https://live.kuaishou.com/u/author/video-product")
        with self.assertRaises(InvalidRoomRefError):
            normalize_input_ref("https://example.com/live/1")


class XiaohongshuParsingTests(unittest.TestCase):
    def _payload(self, status: int = 2, pull: dict | None = None) -> dict:
        data = {
            "host_info": {"nick_name": "菜园小琦", "avatar": "https://img/avatar.jpg"},
            "room_info": {
                "room_id": "570590564302381345",
                "status": status,
                "room_title": "拯救失眠夜",
                "room_cover": "https://img/cover.jpg",
            },
        }
        if pull is not None:
            data["room_info"]["pull_config"] = json.dumps(pull)
        return data

    def test_live_with_h264_and_hls(self) -> None:
        pull = {
            "h265": [{"master_url": "https://cdn/live/x.h265.flv", "quality_type_name": "原画"}],
            "h264": [
                {"master_url": "https://cdn/live/x.m3u8", "quality_type_name": "原画"},
                {"master_url": "https://cdn/live/x.flv", "quality_type_name": "原画"},
            ],
        }
        info = _parse_xiaohongshu_h5(
            self._payload(2, pull),
            "570590564302381345",
            "xiaohongshu:570590564302381345",
            "https://www.xiaohongshu.com/livestream/570590564302381345",
        )
        self.assertEqual(info.platform, "xiaohongshu")
        self.assertEqual(info.room_id, "xiaohongshu:570590564302381345")
        self.assertEqual(info.native_id, "570590564302381345")
        self.assertEqual(info.status, "live")
        self.assertEqual(info.streamer, "菜园小琦")
        self.assertEqual(info.title, "拯救失眠夜")
        self.assertEqual([q.name for q in info.qualities], ["原画"])
        self.assertEqual(len(info.lines), 2)
        self.assertTrue(info.lines[0].url.endswith(".m3u8"))
        self.assertTrue(info.lines[1].url.endswith(".flv"))
        self.assertEqual(info.lines[0].quality, "原画")
        self.assertIn("Referer", info.lines[0].headers)

    def test_ended_room_is_offline(self) -> None:
        info = _parse_xiaohongshu_h5(
            self._payload(3, None),
            "570590564302381345",
            "xiaohongshu:570590564302381345",
            "https://www.xiaohongshu.com/livestream/570590564302381345",
        )
        self.assertEqual(info.status, "offline")
        self.assertEqual(info.streamer, "菜园小琦")
        self.assertEqual(info.lines, [])

    def test_missing_pull_config_falls_back_to_direct_cdn(self) -> None:
        info = _parse_xiaohongshu_h5(
            self._payload(2, None),
            "570590564302381345",
            "xiaohongshu:570590564302381345",
            "https://www.xiaohongshu.com/livestream/570590564302381345",
        )
        self.assertEqual(info.status, "live")
        self.assertEqual(len(info.lines), 2)
        self.assertIn("570590564302381345.m3u8", info.lines[0].url)


class KuaishouParsingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = MultiPlatformClient(proxy="")

    def test_home_list_shape(self) -> None:
        play_urls = [
            {
                "adaptationSet": {
                    "representation": [
                        {
                            "url": "https://tx-origin.pull.yximgs.com/gifshow/a.flv?token=1",
                            "bitrate": 2000,
                            "name": "超清",
                            "qualityType": "HIGH",
                        },
                        {
                            "url": "https://ali-origin.pull.yximgs.com/gifshow/a.flv?token=2",
                            "bitrate": 8000,
                            "name": "蓝光Plus",
                            "qualityType": "BLUE_RAY",
                        },
                    ]
                }
            }
        ]
        qualities, lines = _kuaishou_quality_and_lines(self.client, play_urls)
        self.assertEqual([q.name for q in qualities], ["蓝光 质臻", "超清"])
        self.assertEqual(len(lines), 2)
        self.assertEqual({line.cdn for line in lines}, {"tx", "ali"})
        self.assertEqual({line.quality for line in lines}, {"蓝光 质臻", "超清"})

    def test_reco_dict_shape_skips_hevc(self) -> None:
        play_urls = {
            "h264": {
                "adaptationSet": {
                    "representation": [
                        {
                            "url": "https://tx-origin.pull.yximgs.com/gifshow/b.flv",
                            "bitrate": 4000,
                            "name": "蓝光",
                            "qualityType": "SUPER",
                        }
                    ]
                }
            },
            "hevc": {
                "adaptationSet": {
                    "representation": [
                        {
                            "url": "https://tx-origin.pull.yximgs.com/gifshow/b.hevc.flv",
                            "bitrate": 4000,
                            "name": "蓝光",
                        }
                    ]
                }
            },
        }
        qualities, lines = _kuaishou_quality_and_lines(self.client, play_urls)
        self.assertEqual([q.name for q in qualities], ["蓝光"])
        self.assertEqual(len(lines), 1)
        self.assertNotIn("hevc", lines[0].url)


class PlatformErrorTests(unittest.TestCase):
    def test_pandatv_reports_stopped_service(self) -> None:
        client = MultiPlatformClient(proxy="")
        with self.assertRaises(RoomFetchError) as caught:
            client.fetch_room("pandatv:10000")
        self.assertIn("2019", str(caught.exception))


class _FakeTikTokResponse:
    def __init__(self, payload, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class _FakeTikTokHTTP:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict] = []

    def get(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if self.error is not None:
            raise self.error
        return self.response


def _tiktok_live_payload() -> dict:
    stream_data = {
        "data": {
            "hd": {
                "main": {
                    "flv": "https://pull.example.com/live.flv?sign=1",
                    "hls": "https://pull.example.com/live.m3u8?sign=2",
                }
            }
        }
    }
    return {
        "status_code": 0,
        "data": {
            "id": "7720578257279634209",
            "status": 2,
            "title": "🦋🤍",
            "owner": {"id": "6886522644990411777", "nickname": "Lara 🌸"},
            "cover": {"url_list": ["https://img.example.com/cover.jpg"]},
            "stream_url": {
                "live_core_sdk_data": {
                    "pull_data": {"stream_data": json.dumps(stream_data)}
                }
            },
        },
    }


class TikTokAdapterTests(unittest.TestCase):
    def _client(self, response=None, error=None):
        client = MultiPlatformClient(proxy="", timeout=10.0)
        fake = _FakeTikTokHTTP(response=response, error=error)
        client._http = fake
        return client, fake

    def test_live_handle_prefers_flv(self) -> None:
        client, fake = self._client(response=_FakeTikTokResponse(_tiktok_live_payload()))
        info = _fetch_tiktok_room(client, "laras.sterni", "tiktok:laras.sterni")
        self.assertEqual(info.status, "live")
        self.assertEqual(info.streamer, "Lara 🌸")
        self.assertEqual(info.native_id, "laras.sterni")
        self.assertEqual(info.live_id, "7720578257279634209")
        self.assertEqual([line.cdn for line in info.lines], ["TikTok FLV", "TikTok HLS"])
        self.assertTrue(info.lines[0].url.endswith("live.flv?sign=1"))
        self.assertEqual(info.lines[0].quality, "原画")
        call = fake.calls[0]
        self.assertIn("info_by_user", call["url"])
        self.assertEqual(call["params"]["unique_id"], "laras.sterni")

    def test_numeric_room_uses_room_info_endpoint(self) -> None:
        client, fake = self._client(response=_FakeTikTokResponse(_tiktok_live_payload()))
        info = _fetch_tiktok_room(
            client, "7720578257279634209", "tiktok:7720578257279634209"
        )
        self.assertEqual(info.status, "live")
        call = fake.calls[0]
        self.assertIn("/webcast/room/info/", call["url"])
        self.assertEqual(call["params"]["room_id"], "7720578257279634209")

    def test_finished_room_is_offline(self) -> None:
        payload = {
            "status_code": 30003,
            "data": {"message": "room has finished", "prompts": "This LIVE has ended"},
        }
        client, _fake = self._client(response=_FakeTikTokResponse(payload))
        info = _fetch_tiktok_room(client, "laras.sterni", "tiktok:laras.sterni")
        self.assertEqual(info.status, "offline")
        self.assertEqual(info.streamer, "laras.sterni")
        self.assertEqual(info.lines, [])

    def test_network_error_without_proxy_hints_proxy(self) -> None:
        client, _fake = self._client(error=OSError("Connection reset"))
        with self.assertRaises(RoomFetchError) as caught:
            _fetch_tiktok_room(client, "laras.sterni", "tiktok:laras.sterni")
        self.assertIn("代理", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
