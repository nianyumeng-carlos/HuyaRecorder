import base64
import hashlib
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from huya_recorder.huya import HuyaClient, build_stream_url
from huya_recorder.huya_wup import (
    build_anticode,
    decode_get_cdn_token_ex,
    encode_get_cdn_token_ex,
    random_hyapp_ua,
)

STREAM_NAME = "294636272-294636272-1265453152455360512-589396000-10057-A-0-1-imgplus"
WUP_TOKEN = (
    "wsSecret=b3c60f7798efc3d823136eb50a70acae&wsTime=6b23f6ef"
    "&fm=RFdxOEJjSjNoNkRKdDZUWV8kMF8kMV8kMl8kMw%3D%3D"
    "&ctype=huya_adr&fs=gctex"
)
WUP_RESPONSE_HEX = (
    "000000cc10032c3c400156066c6976657569661167657443646e546f6b656e496e666f45787d0001009d"
    "08000206001d0000010c0604745273701d000100880a068177735365637265743d6233633630663737"
    "39386566633364383233313336656235306137306163616526777354696d653d366232336636656626"
    "666d3d524664784f454a6a536a4e6f4e6b524b64445a555756386b4d46386b4d56386b4d6c386b4d"
    "772533442533442663747970653d687579615f6164722666733d676374657811012c0b8c980ca80c"
)
GOLDEN_REQ_HEX = (
    "000000a210032c3c400156066c6976657569661167657443646e546f6b656e496e666f45787d000074"
    "0800010604745265711d0000670a06001633313233343536372d313233343536372d35323939313630"
    "2d323436393033382d31303035372d412d302d312d696d67706c75732c3a0c16002600361b61647226"
    "31332e312e302e34333231266f6666696369616c26333046005c660076000b40420b8c980ca80c"
)
FIXTURES = Path(__file__).resolve().parent / "fixtures"


class WupCodecTests(unittest.TestCase):
    def test_request_encoding_matches_golden_vector(self) -> None:
        payload = encode_get_cdn_token_ex(
            "1234567-1234567-5299160-2469038-10057-A-0-1-imgplus",
            "adr&13.1.0.4321&official&30",
        )
        self.assertEqual(payload, bytes.fromhex(GOLDEN_REQ_HEX))

    def test_response_decoding_extracts_flv_token(self) -> None:
        self.assertEqual(
            decode_get_cdn_token_ex(bytes.fromhex(WUP_RESPONSE_HEX)),
            WUP_TOKEN,
        )

    def test_malformed_response_returns_none(self) -> None:
        for raw in (b"", b"\x00\x00\x00\x04", b"\x00\x00\x00\x10garbage", b"\xff" * 32):
            with self.subTest(raw=raw):
                self.assertIsNone(decode_get_cdn_token_ex(raw))

    def test_random_hyapp_ua_shape(self) -> None:
        for _ in range(50):
            self.assertRegex(
                random_hyapp_ua(),
                r"^(adr&13\.1\.0\.\d+&official&\d+|ios&13\.1\.0&official|"
                r"huya_nftv&2\.6\.10\.\d+&official&\d+|pc_exe&7000000&official)$",
            )


class AntiCodeTests(unittest.TestCase):
    def test_build_anticode_matches_huya_formula(self) -> None:
        now = 1797520000.0
        uid = 294636272
        result = build_anticode(STREAM_NAME, WUP_TOKEN, uid, now=now)
        params = {key: values[0] for key, values in parse_qs(result).items()}
        self.assertEqual(params["wsTime"], "6b254c00")
        self.assertEqual(params["seqid"], "1797814636272")
        self.assertEqual(params["u"], "2412441617")
        self.assertEqual(params["ctype"], "huya_adr")
        self.assertEqual(params["ver"], "1")
        self.assertEqual(params["fs"], "gctex")
        self.assertEqual(params["t"], "100")
        self.assertEqual(params["wsSecret"], "0e2f15aa2219ba62555aa0d8baa1cf4b")
        self.assertIn("fm=RFdxOEJjSjNoNkRKdDZUWV8kMF8kMV8kMl8kMw%3D%3D", result)

    def test_ws_time_kept_when_still_fresh(self) -> None:
        now = 1797520000.0
        token = WUP_TOKEN.replace("wsTime=6b23f6ef", "wsTime=6b256000")
        params = parse_qs(build_anticode(STREAM_NAME, token, 294636272, now=now))
        self.assertEqual(params["wsTime"][0], "6b256000")

    def test_token_without_fm_returns_original(self) -> None:
        token = "wsSecret=abc&wsTime=6b23f6ef&ctype=huya_live"
        self.assertEqual(build_anticode(STREAM_NAME, token, 1), token)

    def test_wap_platform_uses_original_uid(self) -> None:
        now = 1797520000.0
        token = WUP_TOKEN.replace("&fs=gctex", "&fs=gctex&t=103")
        params = parse_qs(build_anticode(STREAM_NAME, token, 294636272, now=now))
        self.assertEqual(params["uid"][0], "294636272")
        self.assertNotIn("u", params)
        self.assertEqual(params["wsSecret"][0], self._wap_secret(params["wsTime"][0]))

    @staticmethod
    def _wap_secret(ws_time: str) -> str:
        seq_id = 294636272 + int(1797520000.0 * 1000)
        secret_hash = hashlib.md5(f"{seq_id}|huya_adr|103".encode()).hexdigest()
        prefix = base64.b64decode("RFdxOEJjSjNoNkRKdDZUWV8kMF8kMV8kMl8kMw==").decode().split("_")[0]
        return hashlib.md5(
            f"{prefix}_294636272_{STREAM_NAME}_{secret_hash}_{ws_time}".encode()
        ).hexdigest()


class FetchRoomSigningTests(unittest.TestCase):
    def _client(self) -> HuyaClient:
        return HuyaClient(retries=0)

    def test_fetch_room_uses_wup_token(self) -> None:
        html = (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig")
        client = self._client()
        now = 1797520000.0
        with (
            mock.patch.object(client, "fetch_text", return_value=html),
            mock.patch.object(client, "fetch_wup_token", return_value=WUP_TOKEN) as wup,
            mock.patch("huya_recorder.huya_wup.time.time", return_value=now),
        ):
            info = client.fetch_room("660000")
        unique_names = {line.stream_name for line in info.lines}
        self.assertEqual(wup.call_count, len(unique_names))
        for line in info.lines:
            self.assertEqual(
                line.signed_anti_code,
                build_anticode(line.stream_name, WUP_TOKEN, line.presenter_uid, now=now),
            )
            self.assertIn("u=", line.signed_anti_code)
        url = build_stream_url(info, info.lines[0], None)
        params = parse_qs(urlsplit(url).query)
        signed_params = parse_qs(info.lines[0].signed_anti_code)
        self.assertEqual(params["u"], signed_params["u"])
        self.assertEqual(params["wsSecret"], signed_params["wsSecret"])

    def test_fetch_room_falls_back_to_page_token(self) -> None:
        html = (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig")
        client = self._client()
        now = 1797520000.0
        with (
            mock.patch.object(client, "fetch_text", return_value=html),
            mock.patch.object(client, "fetch_wup_token", return_value=""),
            mock.patch("huya_recorder.huya_wup.time.time", return_value=now),
        ):
            info = client.fetch_room("660000")
        line = info.lines[0]
        expected = build_anticode(line.stream_name, line.anti_code, line.presenter_uid, now=now)
        # The page anti-code in the fixture has a timestamp older than +24h, so it is refreshed.
        self.assertEqual(line.signed_anti_code, expected)
        self.assertIn("seqid=", line.signed_anti_code)


if __name__ == "__main__":
    unittest.main()
