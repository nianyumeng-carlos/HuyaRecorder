"""虎牙直播页面解析、签名与 HTTP 客户端。"""

from __future__ import annotations

import base64
import hashlib
import html as html_lib
import json
import logging
import random as _random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .errors import InvalidRoomRefError, RoomFetchError, RoomNotFoundError, StreamUrlError
from .huya_wup import (
    WUP_MAIN_URL,
    WUP_YST_URL,
    build_anticode,
    decode_get_cdn_token_ex,
    encode_get_cdn_token_ex,
    random_hyapp_ua,
)
from .models import QualityOption, RoomInfo, StreamLine

log = logging.getLogger("huya_recorder")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HUYA_HOME = "https://www.huya.com/"

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_STATUS_RE = re.compile(r'<body[^>]*\bclass="[^"]*\bliveStatus-(on|off|replay)\b', re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_STREAM_KEY_RE = re.compile(r"""(?:["']stream["']|\bstream)\s*:\s*""")
_META_IMAGE_RE = re.compile(
    r'<meta[^>]+(?:property|name|itemProp)=["\'](?:og:image|image)["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)


def _clean_text(value: Any, max_len: int = 500) -> str:
    text = html_lib.unescape(str(value or ""))
    text = _TAG_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def normalize_room_ref(ref: str) -> str:
    """把房间号、房间别名或直播间链接统一成路径 token。"""
    if ref is None:
        raise InvalidRoomRefError("请输入房间号或直播间链接")
    text = str(ref).replace("\u3000", " ").strip()
    if not text:
        raise InvalidRoomRefError("请输入房间号或直播间链接")
    if any(ch.isspace() for ch in text):
        # 房间号/链接内部不应有空白；只容忍首尾空白。
        raise InvalidRoomRefError("房间号或链接格式不正确")
    if "huya.com" in text.lower() or "://" in text:
        candidate = text
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", candidate):
            candidate = "https://" + candidate
        parts = urllib.parse.urlsplit(candidate)
        host = (parts.hostname or "").lower()
        if host != "huya.com" and not host.endswith(".huya.com"):
            raise InvalidRoomRefError("请输入虎牙直播间链接或房间号")
        segment = next((part for part in parts.path.split("/") if part), "")
        token = urllib.parse.unquote(segment)
        if not token or not _TOKEN_RE.match(token):
            raise InvalidRoomRefError("无法从链接中识别房间号")
        if token.lower() in {"video", "v", "search", "i", "g", "index"}:
            raise InvalidRoomRefError("无法从链接中识别房间号")
        return token
    token = text.lstrip("$").strip()
    if not _TOKEN_RE.match(token):
        raise InvalidRoomRefError("房间号应为数字，或直播间链接（例如 https://www.huya.com/660000）")
    return token


def _extract_json_object(text: str, open_index: int) -> str | None:
    """从 text[open_index] == '{' 开始，做字符串感知的括号匹配。"""
    if open_index >= len(text) or text[open_index] != "{":
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(open_index, len(text)):
        ch = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_index : index + 1]
    return None


def _extract_assignment(html_text: str, name: str) -> dict | None:
    """提取 var NAME = {...}; 形式的 JSON。"""
    match = re.search(rf"\b{re.escape(name)}\s*=\s*", html_text)
    if not match:
        return None
    pos = match.end()
    while pos < len(html_text) and html_text[pos].isspace():
        pos += 1
    raw = _extract_json_object(html_text, pos)
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _extract_stream_object(html_text: str) -> dict | None:
    for match in _STREAM_KEY_RE.finditer(html_text):
        pos = match.end()
        if pos >= len(html_text) or html_text[pos] != "{":
            continue
        raw = _extract_json_object(html_text, pos)
        if not raw:
            continue
        try:
            value = json.loads(raw)
        except ValueError:
            continue
        if isinstance(value, dict) and ("data" in value or "vMultiStreamInfo" in value):
            return value
    return None


def _extract_status(html_text: str, room_data: dict) -> str:
    match = _STATUS_RE.search(html_text)
    if match:
        return {"on": "live", "off": "offline", "replay": "replay"}[match.group(1).lower()]
    if room_data.get("isReplay"):
        return "replay"
    if room_data.get("isOn"):
        return "live"
    return "offline"


def _extract_class_text(html_text: str, tag: str, class_name: str) -> str:
    # 优先取 title 属性（避免图标/子元素污染）
    attr_re = re.compile(
        rf'<{tag}\b[^>]*class="[^"]*\b{re.escape(class_name)}\b[^"]*"[^>]*title="([^"]*)"',
        re.IGNORECASE | re.DOTALL,
    )
    match = attr_re.search(html_text)
    if match:
        return _clean_text(match.group(1))
    body_re = re.compile(
        rf'<{tag}\b[^>]*class="[^"]*\b{re.escape(class_name)}\b[^"]*"[^>]*>(.*?)</{tag}>',
        re.IGNORECASE | re.DOTALL,
    )
    match = body_re.search(html_text)
    if match:
        return _clean_text(match.group(1))
    return ""


def _extract_page_title(html_text: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    title = _clean_text(match.group(1))
    title = re.sub(r"(?:_|\s*-\s*)?虎牙直播\s*$", "", title).strip(" _-")
    return title


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _quality_bitrate(item: dict, name: str) -> int:
    for key in ("iBitRate", "iHEVCBitRate", "bitRate"):
        value = _as_int(item.get(key), 0)
        if value > 0:
            return value
    match = re.search(r"(\d+(?:\.\d+)?)\s*[Mm]", name)
    if match:
        return int(float(match.group(1)) * 1000)
    return 0


def _parse_qualities(multi: Any) -> list[QualityOption]:
    if not isinstance(multi, list):
        return []
    result: list[QualityOption] = []
    seen: set[tuple[str, int, int]] = set()
    for item in multi:
        if not isinstance(item, dict):
            continue
        name = _clean_text(item.get("sDisplayName"), 80)
        if not name:
            continue
        codec_type = _as_int(item.get("iCodecType"), 0)
        bitrate = _quality_bitrate(item, name)
        server_bitrate = _as_int(item.get("iBitRate"), 0)
        # 蓝光50M 等画质的 iBitRate 为 0，此时虎牙要求不传 ratio，
        # 否则 CDN 会返回 403；bitrate 仅用于展示/排序。
        ratio = server_bitrate if server_bitrate > 0 else 0
        key = (name, bitrate, codec_type)
        if key in seen:
            continue
        seen.add(key)
        result.append(
            QualityOption(name=name, bitrate=bitrate, codec_type=codec_type, ratio=ratio)
        )
    result.sort(key=lambda q: (-q.bitrate, q.codec_type))
    return result


def _parse_lines(raw_lines: Any) -> list[StreamLine]:
    if not isinstance(raw_lines, list):
        return []
    result: list[StreamLine] = []
    seen: set[str] = set()
    for item in raw_lines:
        if not isinstance(item, dict):
            continue
        stream_name = str(item.get("sStreamName") or "").strip()
        flv_url = str(item.get("sFlvUrl") or "").strip()
        anti_code = html_lib.unescape(str(item.get("sFlvAntiCode") or "")).strip()
        if not stream_name or not flv_url:
            continue
        cdn = str(item.get("sCdnType") or "未知").strip() or "未知"
        suffix = str(item.get("sFlvUrlSuffix") or "flv").strip().lstrip(".") or "flv"
        line = StreamLine(
            cdn=cdn,
            line_index=_as_int(item.get("iLineIndex"), 0),
            priority=_as_int(item.get("iWebPriorityRate"), 0),
            stream_name=stream_name,
            flv_url=flv_url,
            flv_suffix=suffix,
            anti_code=anti_code,
            presenter_uid=_as_int(item.get("lPresenterUid"), 0),
            stream_type=str(item.get("sStreamType") or "flv"),
        )
        if line.key in seen:
            continue
        seen.add(line.key)
        result.append(line)
    return result


def parse_room_html(html_text: str, input_ref: str = "", fetched_at: float | None = None) -> RoomInfo:
    """解析直播间页面。"""
    token = input_ref
    if token and ("/" in token or ":" in token):
        try:
            token = normalize_room_ref(token)
        except InvalidRoomRefError:
            token = token.strip()
    html_text = html_text or ""
    stream_obj = _extract_stream_object(html_text) or {}
    room_data = _extract_assignment(html_text, "TT_ROOM_DATA") or {}
    profile_data = _extract_assignment(html_text, "TT_PROFILE_INFO") or {}

    data_list = stream_obj.get("data")
    entry = data_list[0] if isinstance(data_list, list) and data_list and isinstance(data_list[0], dict) else {}
    game_info = entry.get("gameLiveInfo") if isinstance(entry, dict) else None
    game_info = game_info if isinstance(game_info, dict) else {}
    raw_lines = entry.get("gameStreamInfoList") if isinstance(entry, dict) else None
    multi = stream_obj.get("vMultiStreamInfo")

    host_name = _extract_class_text(html_text, "h3", "host-name")
    host_title = _extract_class_text(html_text, "h2", "host-title")
    page_title = _extract_page_title(html_text)

    profile_room = _as_int(game_info.get("profileRoom") or room_data.get("profileRoom") or profile_data.get("profileRoom"), 0)
    room_id = str(profile_room) if profile_room > 0 else token

    has_room_identity = bool(
        game_info
        or profile_room > 0
        or host_name
        or host_title
        or profile_data.get("nick")
        or room_data.get("introduction")
    )
    if not has_room_identity:
        raise RoomNotFoundError("未找到该虎牙直播间")

    title = (
        _clean_text(game_info.get("roomName"))
        or _clean_text(room_data.get("introduction"))
        or host_title
        or _clean_text(profile_data.get("introduction"))
        or page_title
    )
    streamer = (
        _clean_text(game_info.get("nick"), 120)
        or _clean_text(profile_data.get("nick"), 120)
        or host_name
    )
    cover_url = str(
        game_info.get("screenshot")
        or room_data.get("screenshot")
        or ""
    ).strip()
    if not cover_url:
        meta = _META_IMAGE_RE.search(html_text)
        if meta:
            cover_url = html_lib.unescape(meta.group(1))

    channel_uid = str(
        game_info.get("channel")
        or room_data.get("channel")
        or game_info.get("uid")
        or profile_data.get("lp")
        or ""
    )
    info = RoomInfo(
        room_id=room_id,
        status=_extract_status(html_text, room_data),
        title=title,
        streamer=streamer,
        qualities=_parse_qualities(multi),
        lines=_parse_lines(raw_lines),
        cover_url=cover_url,
        live_id=str(game_info.get("liveId") or room_data.get("liveId") or ""),
        channel_uid=channel_uid,
        default_bitrate=_as_int(stream_obj.get("iWebDefaultBitRate"), 0),
        live_source_type=_as_int(game_info.get("liveSourceType") or room_data.get("liveSourceType"), 0),
        screen_type=_as_int(game_info.get("screenType") or room_data.get("screenType"), 0),
        input_ref=token,
        fetched_at=fetched_at if fetched_at is not None else time.time(),
    )
    return info


def order_lines(lines: list[StreamLine], prefer_cdn: str = "auto") -> list[StreamLine]:
    """按虎牙网页优先级排序；prefer_cdn 非 auto 时优先匹配线路（支持前缀）。"""
    ordered = sorted(
        lines,
        key=lambda line: (
            1 if line.priority < 0 else 0,
            line.priority if line.priority >= 0 else 0,
            line.line_index,
        ),
    )
    preferred = (prefer_cdn or "").strip()
    if not preferred or preferred.lower() == "auto":
        return ordered
    target = preferred.upper()
    first = [line for line in ordered if line.cdn.upper() == target]
    if not first:
        first = [line for line in ordered if line.cdn.upper().startswith(target)]
    first_keys = {line.key for line in first}
    return first + [line for line in ordered if line.key not in first_keys]


def pick_quality(info: RoomInfo, requested: str = "auto") -> tuple[QualityOption | None, str | None]:
    """选择画质。返回 (画质, 警告信息)。"""
    requested = (requested or "auto").strip()
    if requested and requested.lower() != "auto":
        matches = [q for q in info.qualities if q.name.casefold() == requested.casefold()]
        if matches:
            matches.sort(key=lambda q: (q.codec_type != 0, -q.bitrate))
            return matches[0], None
        warning = f"未找到画质“{requested}”，将自动选择最佳画质"
    else:
        warning = None
    if not info.qualities:
        return None, warning
    h264 = [q for q in info.qualities if q.codec_type == 0 and q.bitrate > 0]
    if h264:
        return max(h264, key=lambda q: (q.bitrate, q.name)), warning
    return max(info.qualities, key=lambda q: (q.bitrate, q.codec_type == 0)), warning


def build_stream_url(
    info: RoomInfo,
    line: StreamLine,
    quality: QualityOption | None,
    scheme: str = "https",
) -> str:
    """根据 anti-code 生成带签名的 FLV 地址。"""
    if line.url:
        # 非虎牙平台的直播流地址已经解析完成，不再套用虎牙签名逻辑。
        return line.url
    signed_code = (line.signed_anti_code or "").strip()
    anti_code = html_lib.unescape(signed_code or line.anti_code or "").lstrip("?")
    params = dict(urllib.parse.parse_qsl(anti_code, keep_blank_values=True))
    stream_name = line.stream_name
    # 正常流程已在 fetch_room 中用 WUP token 生成 signed_anti_code。
    # 这里保留 yt-dlp 的旧签名逻辑，作为直接调用 build_stream_url 或
    # WUP/页面签名都失败时的兜底。
    needs_resign = not signed_code and (
        (not info.screen_type and info.live_source_type in (0, 8, 13))
        or not params.get("wsSecret")
    )
    if needs_resign:
        ws_time = params.get("wsTime", "")
        fm_encoded = params.get("fm", "")
        if not ws_time or not fm_encoded:
            raise StreamUrlError("直播流参数缺少 wsTime/fm，无法签名")
        try:
            fm = base64.b64decode(fm_encoded).decode("utf-8", errors="ignore").split("_", 1)[0]
        except Exception as exc:
            raise StreamUrlError("直播流参数 fm 解码失败") from exc
        if not fm:
            raise StreamUrlError("直播流参数 fm 为空")
        try:
            ws_epoch = int(ws_time, 16)
        except ValueError as exc:
            raise StreamUrlError("直播流参数 wsTime 非法") from exc

        rand_value = _random.random()
        ct = ws_epoch + rand_value
        uid = line.presenter_uid
        if stream_name.startswith(str(uid)):
            uid = int(ct % 1e7 * 1e6 % 0xFFFFFFFF)
        if not uid:
            uid = int(ct % 1e7 * 1e6 % 0xFFFFFFFF)
        u_value = (
            (uid & 0xFFFFFFFF00000000)
            | ((uid & 0xFFFFFFFF) >> 24)
            | ((uid & 0xFFFFFF) << 8)
        )
        seq_id = str(int(ct * 1000) + uid)
        uuid_value = str(int(ct % 1e7 * 1e6 % 0xFFFFFFFF))
        ctype = params.get("ctype") or "huya_live"
        t_value = "100"
        params.update(
            {"u": str(u_value), "seqid": seq_id, "ver": "1", "uuid": uuid_value, "t": t_value}
        )
        ss = hashlib.md5("|".join([seq_id, ctype, t_value]).encode("utf-8")).hexdigest()
        params["wsSecret"] = hashlib.md5(
            "_".join([fm, str(u_value), stream_name, ss, ws_time]).encode("utf-8")
        ).hexdigest()

    if quality is not None:
        ratio = quality.ratio if quality.ratio is not None else quality.bitrate
    else:
        ratio = 0
    if ratio and ratio > 0:
        params["ratio"] = str(ratio)
    else:
        params.pop("ratio", None)

    base = line.flv_url.strip()
    if base.startswith("//"):
        base = f"{scheme}:{base}"
    elif not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", base):
        base = f"{scheme}://{base}"
    parts = urllib.parse.urlsplit(base)
    suffix = (line.flv_suffix or "flv").lstrip(".")
    path = f"{parts.path.rstrip('/')}/{stream_name}.{suffix}"
    query = urllib.parse.urlencode(params)
    return urllib.parse.urlunsplit((scheme, parts.netloc, path, query, ""))


@dataclass
class StreamCandidate:
    line: StreamLine
    scheme: str
    url: str


def build_candidates(
    info: RoomInfo,
    quality: QualityOption | None,
    prefer_cdn: str = "auto",
) -> list[StreamCandidate]:
    """按优先级生成候选列表；优先尝试所有线路的 HTTPS，再回退 HTTP。"""
    direct_lines = [line for line in info.lines if line.url]
    if direct_lines:
        if quality is not None:
            matching = [line for line in direct_lines if line.quality == quality.name]
            if matching:
                direct_lines = matching
        ordered = order_lines(direct_lines, prefer_cdn)
        return [
            StreamCandidate(
                line=line,
                scheme="https" if line.url.lower().startswith("https://") else "http",
                url=line.url,
            )
            for line in ordered
        ]
    candidates: list[StreamCandidate] = []
    ordered = order_lines(info.lines, prefer_cdn)
    for scheme in ("https", "http"):
        for line in ordered:
            try:
                url = build_stream_url(info, line, quality, scheme=scheme)
            except StreamUrlError as exc:
                log.debug("线路 %s 第 %s 条跳过：%s", line.cdn, line.line_index, exc)
                continue
            candidates.append(StreamCandidate(line=line, scheme=scheme, url=url))
    return candidates


def _decode_html(raw: bytes, content_type: str = "") -> str:
    charset_match = re.search(r"charset=([\w-]+)", content_type, re.IGNORECASE)
    charset = charset_match.group(1) if charset_match else "utf-8"
    if charset.lower() in ("gbk", "gb2312", "gb18030"):
        charset = "gb18030"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


class HuyaClient:
    """虎牙网页/资源下载客户端。"""

    def __init__(
        self,
        timeout: float = 12.0,
        proxy: str = "",
        retries: int = 2,
        retry_delay: float = 0.8,
        user_agent: str = DEFAULT_UA,
        opener: urllib.request.OpenerDirector | None = None,
    ) -> None:
        self.timeout = timeout
        self.proxy = proxy or ""
        self.retries = max(0, retries)
        self.retry_delay = retry_delay
        self.user_agent = user_agent
        if opener is not None:
            self.opener = opener
        elif self.proxy:
            self.opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy})
            )
        else:
            self.opener = urllib.request.build_opener()

    def _headers(self, referer: str | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        return headers

    def _open_bytes(self, url: str, referer: str | None = None) -> tuple[bytes, str]:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                request = urllib.request.Request(url, headers=self._headers(referer))
                with self.opener.open(request, timeout=self.timeout) as response:
                    raw = response.read()
                    content_type = response.headers.get("Content-Type", "")
                return raw, content_type
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code in (400, 403, 404, 410, 451):
                    raise RoomFetchError(f"HTTP {exc.code}：{url}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
            if attempt < self.retries:
                time.sleep(self.retry_delay * (attempt + 1))
        if isinstance(last_error, urllib.error.HTTPError):
            raise RoomFetchError(f"HTTP {last_error.code}：{url}") from last_error
        raise RoomFetchError(f"网络请求失败：{last_error}") from last_error

    def _post_bytes(self, url: str, data: bytes, headers: dict[str, str], timeout: float) -> bytes:
        request = urllib.request.Request(url, data=data, method="POST", headers=headers)
        with self.opener.open(request, timeout=timeout) as response:
            return response.read()

    def fetch_wup_token(self, stream_name: str) -> str:
        """向虎牙 WUP 请求一条可用于签名的 FLV token；失败返回空字符串。"""
        if not stream_name:
            return ""
        huya_ua = random_hyapp_ua()
        try:
            payload = encode_get_cdn_token_ex(stream_name, huya_ua)
        except Exception as exc:  # noqa: BLE001 - 签名失败要回退页面参数
            log.debug("生成 WUP 请求失败：%s", exc)
            return ""
        endpoints = [WUP_MAIN_URL, WUP_YST_URL]
        _random.shuffle(endpoints)
        headers = {"User-Agent": huya_ua, "Accept": "*/*"}
        timeout = max(1.0, min(float(self.timeout), 5.0))
        for url in endpoints:
            try:
                raw = self._post_bytes(url, payload, headers, timeout)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                log.debug("WUP 请求失败 %s：%s", url, exc)
                continue
            token = decode_get_cdn_token_ex(raw)
            if token:
                return token
            log.debug("WUP 响应解析失败：%s", url)
        return ""

    def _sign_room_lines(self, info: RoomInfo) -> None:
        """为直播间所有线路生成 WUP 新签名；WUP 不可用时回退页面防盗链参数。"""
        if not info.lines:
            return
        tokens: dict[str, str] = {}
        for line in info.lines:
            if line.stream_name in tokens:
                continue
            token = self.fetch_wup_token(line.stream_name)
            if not token:
                log.debug(
                    "房间 %s 的 WUP token 获取失败，回退页面防盗链参数",
                    info.room_id,
                )
                token = line.anti_code
            tokens[line.stream_name] = token
        for line in info.lines:
            token = tokens.get(line.stream_name) or line.anti_code
            signed = ""
            for candidate in (token, line.anti_code):
                if not candidate:
                    continue
                try:
                    signed = build_anticode(line.stream_name, candidate, line.presenter_uid)
                    break
                except ValueError as exc:
                    log.debug("线路 %s 签名失败：%s", line.cdn, exc)
            line.signed_anti_code = signed

    def fetch_text(self, url: str, referer: str | None = None) -> str:
        raw, content_type = self._open_bytes(url, referer=referer)
        return _decode_html(raw, content_type)

    def fetch_bytes(self, url: str, referer: str | None = HUYA_HOME) -> bytes:
        raw, _ = self._open_bytes(url, referer=referer)
        return raw

    def fetch_room(self, ref: str) -> RoomInfo:
        token = normalize_room_ref(ref)
        encoded = urllib.parse.quote(token, safe="")
        last_error: Exception | None = None
        html_text = ""
        for scheme in ("https", "http"):
            url = f"{scheme}://www.huya.com/{encoded}"
            try:
                html_text = self.fetch_text(url)
                break
            except RoomFetchError as exc:
                last_error = exc
                continue
        if not html_text:
            raise RoomFetchError(str(last_error) if last_error else "无法访问虎牙直播间页面")
        info = parse_room_html(html_text, input_ref=token, fetched_at=time.time())
        info.input_ref = str(ref)
        if info.recordable:
            self._sign_room_lines(info)
        return info


def fetch_room(ref: str, proxy: str = "", timeout: float = 12.0) -> RoomInfo:
    """便捷函数：查询一次直播间。"""
    return HuyaClient(timeout=timeout, proxy=proxy).fetch_room(ref)
