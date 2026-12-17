"""虎牙 WUP（getCdnTokenInfoEx）请求与防盗链参数签名。

这里只实现该接口用到的最小 TARS 子集：TarsV3 uni-packet 的
``map<string, bytes>`` 载荷、``HUYA.GetCdnTokenExReq`` 编码与
``HUYA.GetCdnTokenExRsp`` 解码，以及根据 token 重新生成可长期使用的
anti-code。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import random as _random
import struct
import time
import urllib.parse

WUP_MAIN_URL = "https://wup.huya.com"
WUP_YST_URL = "https://snmhuya.yst.aisee.tv/liveui/getCdnTokenInfoEx"

_TYPE_INT8 = 0
_TYPE_INT16 = 1
_TYPE_INT32 = 2
_TYPE_INT64 = 3
_TYPE_STRING1 = 6
_TYPE_STRING4 = 7
_TYPE_MAP = 8
_TYPE_LIST = 9
_TYPE_STRUCT_BEGIN = 10
_TYPE_STRUCT_END = 11
_TYPE_ZERO = 12
_TYPE_BYTES = 13


class _TarsWriter:
    def __init__(self) -> None:
        self.buf = bytearray()

    def _head(self, tag: int, ty: int) -> None:
        if tag < 15:
            self.buf.append((tag << 4) | ty)
        else:
            self.buf.append(0xF0 | ty)
            self.buf.append(tag)

    def int8(self, tag: int, value: int) -> None:
        if value == 0:
            self._head(tag, _TYPE_ZERO)
        else:
            self._head(tag, _TYPE_INT8)
            self.buf.append(value & 0xFF)

    def int16(self, tag: int, value: int) -> None:
        if -128 <= value <= 127:
            self.int8(tag, value)
        else:
            self._head(tag, _TYPE_INT16)
            self.buf.extend(struct.pack(">h", value))

    def int32(self, tag: int, value: int) -> None:
        if -32768 <= value <= 32767:
            self.int16(tag, value)
        else:
            self._head(tag, _TYPE_INT32)
            self.buf.extend(struct.pack(">i", value))

    def int64(self, tag: int, value: int) -> None:
        if -(2**31) <= value <= 2**31 - 1:
            self.int32(tag, value)
        else:
            self._head(tag, _TYPE_INT64)
            self.buf.extend(struct.pack(">q", value))

    def string(self, tag: int, value: str) -> None:
        data = value.encode("utf-8")
        if len(data) <= 255:
            self._head(tag, _TYPE_STRING1)
            self.buf.append(len(data))
        else:
            self._head(tag, _TYPE_STRING4)
            self.buf.extend(struct.pack(">I", len(data)))
        self.buf.extend(data)

    def bytes_(self, tag: int, value: bytes) -> None:
        self._head(tag, _TYPE_BYTES)
        self._head(0, _TYPE_INT8)
        self.int32(0, len(value))
        self.buf.extend(value)

    def map_str_bytes(self, tag: int, entries: list[tuple[str, bytes]]) -> None:
        self._head(tag, _TYPE_MAP)
        self.int32(0, len(entries))
        for key, value in entries:
            self.string(0, key)
            self.bytes_(1, value)

    def empty_str_map(self, tag: int) -> None:
        self._head(tag, _TYPE_MAP)
        self.int32(0, 0)

    def struct_begin(self, tag: int) -> None:
        self._head(tag, _TYPE_STRUCT_BEGIN)

    def struct_end(self) -> None:
        self._head(0, _TYPE_STRUCT_END)


class _TarsReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def _take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.data):
            raise ValueError("truncated TARS data")
        chunk = self.data[self.pos : self.pos + count]
        self.pos += count
        return chunk

    def _byte(self) -> int:
        return self._take(1)[0]

    def _read_head(self) -> tuple[int, int]:
        byte = self._byte()
        tag = (byte >> 4) & 0x0F
        ty = byte & 0x0F
        if tag >= 15:
            tag = self._byte()
        return tag, ty

    def skip_to_tag(self, target: int) -> bool:
        while self.pos < len(self.data):
            start = self.pos
            tag, ty = self._read_head()
            if ty == _TYPE_STRUCT_END or tag > target:
                self.pos = start
                return False
            if tag == target:
                self.pos = start
                return True
            self._skip_field(ty)
        return False

    def _int_body(self, ty: int) -> int:
        if ty == _TYPE_ZERO:
            return 0
        if ty == _TYPE_INT8:
            return struct.unpack(">b", self._take(1))[0]
        if ty == _TYPE_INT16:
            return struct.unpack(">h", self._take(2))[0]
        if ty == _TYPE_INT32:
            return struct.unpack(">i", self._take(4))[0]
        if ty == _TYPE_INT64:
            return struct.unpack(">q", self._take(8))[0]
        raise ValueError("not an integer")

    def _int_value(self) -> int:
        _, ty = self._read_head()
        return self._int_body(ty)

    def _skip_field(self, ty: int) -> None:
        if ty == _TYPE_INT8:
            self._take(1)
        elif ty == _TYPE_INT16:
            self._take(2)
        elif ty == _TYPE_INT32:
            self._take(4)
        elif ty == _TYPE_INT64:
            self._take(8)
        elif ty == _TYPE_STRING1:
            self._take(self._byte())
        elif ty == _TYPE_STRING4:
            self._take(struct.unpack(">I", self._take(4))[0])
        elif ty == _TYPE_MAP:
            size = self._int_value()
            if size < 0:
                raise ValueError("invalid map size")
            for _ in range(size * 2):
                _, item_ty = self._read_head()
                self._skip_field(item_ty)
        elif ty == _TYPE_LIST:
            size = self._int_value()
            if size < 0:
                raise ValueError("invalid list size")
            for _ in range(size):
                _, item_ty = self._read_head()
                self._skip_field(item_ty)
        elif ty == _TYPE_BYTES:
            self._read_head()
            size = self._int_value()
            self._take(size)
        elif ty == _TYPE_STRUCT_BEGIN:
            while True:
                _, item_ty = self._read_head()
                if item_ty == _TYPE_STRUCT_END:
                    break
                self._skip_field(item_ty)
        elif ty in (_TYPE_ZERO, _TYPE_STRUCT_END):
            pass
        else:
            raise ValueError(f"unsupported TARS type {ty}")

    def _string_body(self, ty: int) -> str:
        if ty == _TYPE_STRING1:
            size = self._byte()
        elif ty == _TYPE_STRING4:
            size = struct.unpack(">I", self._take(4))[0]
        else:
            raise ValueError("not a string")
        return self._take(size).decode("utf-8", "replace")

    def _bytes_body(self) -> bytes:
        self._read_head()
        size = self._int_value()
        return self._take(size)

    def read_string(self, tag: int) -> str | None:
        if not self.skip_to_tag(tag):
            return None
        _, ty = self._read_head()
        if ty not in (_TYPE_STRING1, _TYPE_STRING4):
            return None
        return self._string_body(ty)

    def read_bytes(self, tag: int) -> bytes | None:
        if not self.skip_to_tag(tag):
            return None
        _, ty = self._read_head()
        if ty != _TYPE_BYTES:
            return None
        return self._bytes_body()


def random_hyapp_ua(rng: _random.Random | None = None) -> str:
    """生成虎牙客户端请求使用的 sHuYaUA。"""
    rng = rng or _random
    platform, version, android = rng.choice(
        [
            ("adr", "13.1.0", True),
            ("ios", "13.1.0", False),
            ("huya_nftv", "2.6.10", True),
            ("pc_exe", "7000000", False),
        ]
    )
    if android:
        return (
            f"{platform}&{version}.{rng.randrange(3000, 5001)}"
            f"&official&{rng.randrange(28, 37)}"
        )
    return f"{platform}&{version}&official"


def encode_get_cdn_token_ex(stream_name: str, huya_ua: str) -> bytes:
    """编码 getCdnTokenInfoEx 的 TARS uni-packet 请求体。"""
    req = _TarsWriter()
    req.struct_begin(0)
    req.string(0, "")
    req.string(1, stream_name)
    req.int32(2, 0)
    req.struct_begin(3)  # HUYA.UserId
    req.int64(0, 0)
    req.string(1, "")
    req.string(2, "")
    req.string(3, huya_ua)
    req.string(4, "")
    req.int32(5, 0)
    req.string(6, "")
    req.string(7, "")
    req.struct_end()
    req.int32(4, 66)
    req.struct_end()

    payload = _TarsWriter()
    payload.map_str_bytes(0, [("tReq", bytes(req.buf))])

    packet = _TarsWriter()
    packet.int16(1, 3)
    packet.int8(2, 0)
    packet.int32(3, 0)
    packet.int32(4, 1)
    packet.string(5, "liveui")
    packet.string(6, "getCdnTokenInfoEx")
    packet.bytes_(7, bytes(payload.buf))
    packet.int32(8, 0)
    packet.empty_str_map(9)
    packet.empty_str_map(10)

    body = bytes(packet.buf)
    return struct.pack(">I", 4 + len(body)) + body


def decode_get_cdn_token_ex(raw: bytes) -> str | None:
    """从 getCdnTokenInfoEx 响应里取出 sFlvToken。"""
    if not raw or len(raw) < 4:
        return None
    try:
        packet = _TarsReader(raw[4:])
        payload = packet.read_bytes(7)
        if payload is None:
            return None
        mp = _TarsReader(payload)
        tag, ty = mp._read_head()
        if tag != 0 or ty != _TYPE_MAP:
            return None
        size = mp._int_value()
        if size < 0:
            return None
        for _ in range(size):
            _, key_ty = mp._read_head()
            key = mp._string_body(key_ty)
            _, value_ty = mp._read_head()
            if value_ty != _TYPE_BYTES:
                mp._skip_field(value_ty)
                continue
            value = mp._bytes_body()
            if key == "tRsp":
                rsp = _TarsReader(value)
                _, rsp_ty = rsp._read_head()
                if rsp_ty != _TYPE_STRUCT_BEGIN:
                    return None
                return rsp.read_string(0)
        return None
    except (ValueError, struct.error, IndexError):
        return None


def _rotl64(value: int) -> int:
    low = value & 0xFFFFFFFF
    return ((((low << 8) & 0xFFFFFFFF) | (low >> 24)) & 0xFFFFFFFF) | (value & ~0xFFFFFFFF)


def _random_uid() -> int:
    if _random.random() < 0.5:
        return 1234 * 10000 + _random.randrange(0, 10000)
    return 140000 * 10_000_000 + _random.randrange(0, 10_000_000)


def build_anticode(
    stream_name: str,
    token: str,
    presenter_uid: int = 0,
    now: float | None = None,
) -> str:
    """根据 WUP token 或页面 anti-code 生成新的防盗链参数。"""
    query = dict(urllib.parse.parse_qsl(token or "", keep_blank_values=True))
    if "fm" not in query:
        return token or ""
    ctype = query.get("ctype") or "huya_live"
    platform_id = query.get("t") or "100"
    try:
        is_wap = int(platform_id) == 103
    except ValueError:
        is_wap = False
    uid = int(presenter_uid or 0) or _random_uid()
    current = time.time() if now is None else now
    now_secs = int(current)
    seq_id = uid + int(current * 1000)
    secret_hash = hashlib.md5(f"{seq_id}|{ctype}|{platform_id}".encode("utf-8")).hexdigest()
    convert_uid = _rotl64(uid)
    try:
        fm_decoded = urllib.parse.unquote(query["fm"])
        secret_prefix = base64.b64decode(fm_decoded).decode("utf-8").split("_", 1)[0]
    except (ValueError, UnicodeDecodeError, binascii.Error) as exc:
        raise ValueError("虎牙防盗链参数 fm 非法") from exc
    ws_time = query.get("wsTime") or ""
    if not ws_time:
        raise ValueError("虎牙防盗链参数缺少 wsTime")
    try:
        ws_time_int = int(ws_time, 16)
    except ValueError:
        ws_time_int = 0
    if ws_time_int < now_secs + 20 * 60:
        ws_time = format(now_secs + 24 * 60 * 60, "x")
    calc_uid = uid if is_wap else convert_uid
    secret_str = f"{secret_prefix}_{calc_uid}_{stream_name}_{secret_hash}_{ws_time}"
    ws_secret = hashlib.md5(secret_str.encode("utf-8")).hexdigest()
    fs = query.get("fs") or "bgct"
    fm_encoded = urllib.parse.quote(query["fm"], safe="")
    base = (
        f"wsSecret={ws_secret}&wsTime={ws_time}&seqid={seq_id}&ctype={ctype}"
        f"&ver=1&fs={fs}&fm={fm_encoded}&t={platform_id}"
    )
    if is_wap:
        ws_time_secs = int(ws_time, 16) if ws_time else 0
        ct = int((ws_time_secs + _random.random()) * 1000.0)
        uuid = int((((ct % 10_000_000_000) + _random.random()) * 1000.0) % 0xFFFFFFFF)
        return f"{base}&uid={uid}&uuid={uuid}"
    return f"{base}&u={convert_uid}"
