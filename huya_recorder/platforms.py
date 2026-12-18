"""多平台直播间解析与统一客户端。

虎牙沿用原有 HuyaClient（WUP 签名）；其他平台统一输出 RoomInfo，
其中 room_id 使用 ``<platform>:<native_id>`` 形式（虎牙保持原房间号）。
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .errors import InvalidRoomRefError, RoomFetchError, RoomNotFoundError
from .huya import DEFAULT_UA, HuyaClient, normalize_room_ref
from .models import QualityOption, RoomInfo, StreamLine

log = logging.getLogger("huya_recorder.platforms")


@dataclass(frozen=True)
class PlatformInfo:
    code: str
    name: str
    short: str
    glyph: str
    home: str
    aliases: tuple[str, ...] = ()
    requires_cookie: bool = False
    note: str = ""


PLATFORM_ORDER = (
    "huya",
    "douyu",
    "bilibili",
    "douyin",
    "tiktok",
    "youtube",
    "kuaishou",
    "xiaohongshu",
    "pandatv",
)

PLATFORMS: dict[str, PlatformInfo] = {
    "huya": PlatformInfo(
        "huya", "虎牙直播", "虎牙", "虎", "https://www.huya.com/", ("huya", "虎牙")
    ),
    "douyu": PlatformInfo(
        "douyu", "斗鱼直播", "斗鱼", "斗", "https://www.douyu.com/", ("douyu", "斗鱼")
    ),
    "bilibili": PlatformInfo(
        "bilibili",
        "哔哩哔哩直播",
        "B站",
        "B",
        "https://live.bilibili.com/",
        ("bilibili", "bili", "b站", "哔哩哔哩"),
    ),
    "douyin": PlatformInfo(
        "douyin",
        "抖音直播",
        "抖音",
        "抖",
        "https://live.douyin.com/",
        ("douyin", "抖音"),
    ),
    "tiktok": PlatformInfo(
        "tiktok",
        "TikTok 直播",
        "TikTok",
        "T",
        "https://www.tiktok.com/",
        ("tiktok",),
        True,
        "部分账号或地区需要 cookies",
    ),
    "youtube": PlatformInfo(
        "youtube",
        "YouTube 直播",
        "YouTube",
        "Y",
        "https://www.youtube.com/",
        ("youtube", "yt"),
        True,
        "经常需要 cookies 才能通过登录校验",
    ),
    "kuaishou": PlatformInfo(
        "kuaishou",
        "快手直播",
        "快手",
        "快",
        "https://live.kuaishou.com/",
        ("kuaishou", "快手", "ks"),
    ),
    "xiaohongshu": PlatformInfo(
        "xiaohongshu",
        "小红书直播",
        "小红书",
        "红",
        "https://www.xiaohongshu.com/",
        ("xiaohongshu", "小红书", "xhs", "rednote"),
        True,
        "可能需要登录 cookies",
    ),
    "pandatv": PlatformInfo(
        "pandatv",
        "PandaTV",
        "熊猫",
        "熊",
        "https://www.panda.tv/",
        ("pandatv", "panda", "熊猫"),
        False,
        "已于 2019 年停止服务，仅保留识别与提示",
    ),
}

_ALIASES: dict[str, str] = {}
for _code, _info in PLATFORMS.items():
    _ALIASES[_code] = _code
    for _alias in _info.aliases:
        _ALIASES[_alias.lower()] = _code

_DOMAINS: tuple[tuple[str, str], ...] = (
    ("huya.com", "huya"),
    ("douyu.com", "douyu"),
    ("douyucdn.cn", "douyu"),
    ("bilibili.com", "bilibili"),
    ("b23.tv", "bilibili"),
    ("douyin.com", "douyin"),
    ("iesdouyin.com", "douyin"),
    ("tiktok.com", "tiktok"),
    ("youtube.com", "youtube"),
    ("youtu.be", "youtube"),
    ("kuaishou.com", "kuaishou"),
    ("chenzhongtech.com", "kuaishou"),
    ("gifshow.com", "kuaishou"),
    ("xiaohongshu.com", "xiaohongshu"),
    ("xhslink.com", "xiaohongshu"),
    ("panda.tv", "pandatv"),
)

_COOKIE_BROWSERS = {
    "chrome",
    "chromium",
    "firefox",
    "edge",
    "opera",
    "safari",
    "vivaldi",
    "brave",
    "whale",
    "waterfox",
}


def normalize_platform(value: Any, default: str | None = None) -> str | None:
    text = str(value or "").strip().lower()
    return _ALIASES.get(text, default)


def platform_info(code: str) -> PlatformInfo:
    return PLATFORMS.get(normalize_platform(code) or "huya", PLATFORMS["huya"])


def supported_platform_text() -> str:
    return "、".join(PLATFORMS[code].short for code in PLATFORM_ORDER)


def canonical_room_id(platform: str, native_id: str) -> str:
    code = normalize_platform(platform) or "huya"
    native = str(native_id or "").strip()
    return native if code == "huya" else f"{code}:{native}"


def split_room_key(room_id: Any, platform: str | None = None) -> tuple[str, str]:
    text = str(room_id or "").strip()
    if platform:
        code = normalize_platform(platform) or "huya"
        prefix, rest = _split_prefix(text)
        if prefix:
            return prefix, rest
        return code, text
    prefix, rest = _split_prefix(text)
    if prefix:
        return prefix, rest
    return "huya", text


def room_native_id(room_id: Any, platform: str | None = None) -> str:
    return split_room_key(room_id, platform)[1]


def room_platform(room_id: Any, platform: str | None = None) -> str:
    return split_room_key(room_id, platform)[0]


def _split_prefix(text: str) -> tuple[str | None, str]:
    if ":" not in text or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        return None, text
    prefix, rest = text.split(":", 1)
    code = normalize_platform(prefix)
    if code and rest.strip():
        return code, rest.strip()
    return None, text


def _urlsplit_if_url(text: str):
    raw = str(text or "").strip()
    if not raw:
        return None
    candidate = raw
    if candidate.startswith("//"):
        candidate = "https:" + candidate
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", candidate):
        host_part = candidate.split("/", 1)[0]
        # 只有带路径的域名才按 URL 处理；像 laras.sterni 这样的用户名
        # 含有英文句点，不应被误判成域名。
        if "." not in host_part or "/" not in candidate:
            return None
        candidate = "https://" + candidate
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    return parsed if parsed.netloc else None


def _host_platform(host: str) -> str | None:
    value = (host or "").split(":", 1)[0].lower()
    for domain, code in _DOMAINS:
        if value == domain or value.endswith("." + domain):
            return code
    return None


def _segments(parsed) -> list[str]:
    return [unquote(part) for part in parsed.path.split("/") if part]


def _query_values(parsed, *names: str) -> list[str]:
    query = parse_qs(parsed.query, keep_blank_values=False)
    values: list[str] = []
    for name in names:
        values.extend(query.get(name) or [])
    return values


def normalize_input_ref(ref: Any) -> tuple[str, str, str]:
    """把用户输入（链接、平台前缀或虎牙房间号）归一化为 (platform, native_id, room_key)。"""
    text = str(ref or "").strip().strip('"').strip("'")
    if not text:
        raise InvalidRoomRefError("请输入直播间链接或房间号")

    if ":" in text and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        prefix, rest = text.split(":", 1)
        code = normalize_platform(prefix)
        if code and rest.strip():
            rest = rest.strip()
            parsed = _urlsplit_if_url(rest)
            if parsed is not None:
                host_code = _host_platform(parsed.hostname or "")
                if host_code and host_code != code:
                    raise InvalidRoomRefError(
                        f"平台前缀 {prefix} 与链接域名不一致：{rest}"
                    )
                native = _native_from_url(code, rest, parsed)
            else:
                native = _normalize_native(code, rest)
            return code, native, canonical_room_id(code, native)

    parsed = _urlsplit_if_url(text)
    if parsed is not None:
        host = parsed.hostname or ""
        code = _host_platform(host)
        if code is None:
            raise InvalidRoomRefError(
                f"暂不支持该链接的域名：{host or text}。"
                f"支持平台：{supported_platform_text()}；"
                "也可以使用 平台:房间号 的形式，例如 douyu:9999、bilibili:6。"
            )
        native = _native_from_url(code, text, parsed)
        return code, native, canonical_room_id(code, native)

    # 纯房间号或主播名沿用虎牙兼容规则。
    native = _normalize_native("huya", text)
    return "huya", native, canonical_room_id("huya", native)


def _native_from_url(platform: str, text: str, parsed=None) -> str:
    if platform == "huya":
        return normalize_room_ref(text)
    if parsed is None:
        parsed = _urlsplit_if_url(text)
    if parsed is None:
        raise InvalidRoomRefError(f"无效的直播间链接：{text}")
    host = (parsed.hostname or "").lower()
    segs = _segments(parsed)

    if platform == "douyu":
        for value in segs:
            if value.isdigit():
                return str(int(value))
        for value in _query_values(parsed, "rid", "room_id"):
            if value.isdigit():
                return str(int(value))
        raise InvalidRoomRefError(
            "未在链接中找到斗鱼房间号，例如 https://www.douyu.com/9999"
        )

    if platform == "bilibili":
        if not (host == "live.bilibili.com" or host.endswith(".live.bilibili.com")):
            raise InvalidRoomRefError(
                "B站请使用直播间链接，例如 https://live.bilibili.com/6"
            )
        for value in segs:
            if value.isdigit():
                return str(int(value))
        for value in _query_values(parsed, "room_id"):
            if value.isdigit():
                return str(int(value))
        raise InvalidRoomRefError(
            "未在链接中找到B站直播间号，例如 https://live.bilibili.com/6"
        )

    if platform == "douyin":
        if host == "live.douyin.com" or host.endswith(".live.douyin.com"):
            for value in segs:
                if value.isdigit():
                    return value
        if host == "www.douyin.com" or host == "douyin.com" or host.endswith(".douyin.com"):
            for index, value in enumerate(segs):
                if value == "live" and index + 1 < len(segs):
                    candidate = segs[index + 1]
                    if candidate.isdigit():
                        return candidate
            # /root/live/<id> 等路径
            for value in segs:
                if value.isdigit() and len(value) >= 6:
                    return value
        raise InvalidRoomRefError(
            "抖音请使用直播间链接，例如 https://live.douyin.com/444120643759"
        )

    if platform == "tiktok":
        if host.endswith("vm.tiktok.com") or host.endswith("vt.tiktok.com"):
            raise InvalidRoomRefError(
                "暂不支持 TikTok 短链接，请先复制完整的 https://www.tiktok.com/@用户名/live 链接"
            )
        for index, value in enumerate(segs):
            if (
                value == "live"
                and index > 0
                and segs[index - 1] == "share"
                and index + 1 < len(segs)
                and segs[index + 1].isdigit()
            ):
                return segs[index + 1]
        for value in segs:
            if value.startswith("@"):
                return value[1:].strip()
        if segs and segs[0] == "live" and len(segs) >= 2:
            return segs[1]
        raise InvalidRoomRefError(
            "TikTok 请使用 https://www.tiktok.com/@用户名/live 形式的链接"
        )

    if platform == "youtube":
        query = parse_qs(parsed.query)
        if host == "youtu.be":
            if segs:
                return f"video/{segs[0]}"
            raise InvalidRoomRefError("无效的 YouTube 短链接")
        if host.endswith("youtube.com"):
            if segs and segs[0] == "watch":
                video_id = (query.get("v") or [""])[0]
                if video_id:
                    return f"video/{video_id}"
            if segs and segs[0] in ("live", "shorts", "embed") and len(segs) >= 2:
                return f"video/{segs[1]}"
            if segs and segs[0].startswith("@"):
                return segs[0]
            if segs and segs[0] in ("channel", "c", "user") and len(segs) >= 2:
                return f"{segs[0]}/{segs[1]}"
        raise InvalidRoomRefError(
            "YouTube 请使用频道直播链接，例如 https://www.youtube.com/@SkyNews/live"
        )

    if platform == "kuaishou":
        if host.endswith("v.kuaishou.com"):
            raise InvalidRoomRefError(
                "快手短链未能展开为直播间链接，请使用 https://live.kuaishou.com/u/主播ID"
            )
        if segs and segs[0] == "u" and len(segs) == 2:
            author = segs[1]
            if re.fullmatch(r"[A-Za-z0-9_.-]+", author):
                return author
        if segs and segs[0] in ("profile",):
            author = segs[1] if len(segs) >= 2 else ""
            if re.fullmatch(r"[A-Za-z0-9_.-]+", author):
                return author
        if len(segs) >= 3 and segs[0] == "fw" and segs[1] == "live":
            author = segs[2]
            if re.fullmatch(r"[A-Za-z0-9_.-]+", author):
                return author
        raise InvalidRoomRefError(
            "快手请使用直播间链接，例如 https://live.kuaishou.com/u/主播ID"
            "（/u/主播ID/回放 属于点播，不支持直播录制）"
        )

    if platform == "xiaohongshu":
        if host.endswith("xhslink.com"):
            raise InvalidRoomRefError(
                "暂不支持小红书短链接，请先在浏览器中打开短链接，再复制完整直播间地址"
            )
        for index, value in enumerate(segs):
            if value in ("livestream", "live") and index + 1 < len(segs):
                room = segs[index + 1].split("?", 1)[0]
                if re.fullmatch(r"[A-Za-z0-9_-]+", room):
                    return room
        for value in _query_values(parsed, "room_id"):
            if re.fullmatch(r"[A-Za-z0-9_-]+", value):
                return value
        raise InvalidRoomRefError(
            "小红书请使用直播间链接，例如 https://www.xiaohongshu.com/livestream/房间号"
        )

    if platform == "pandatv":
        for value in segs:
            if value.isdigit():
                return value
        for value in _query_values(parsed, "room_id"):
            if value.isdigit():
                return value
        raise InvalidRoomRefError(
            "未找到 PandaTV 房间号，例如 https://www.panda.tv/10000"
        )

    raise InvalidRoomRefError(f"暂不支持该平台：{platform}")


def _normalize_native(platform: str, text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        raise InvalidRoomRefError("请输入直播间链接或房间号")
    if platform == "huya":
        return normalize_room_ref(raw)
    parsed = _urlsplit_if_url(raw)
    if parsed is not None:
        return _native_from_url(platform, raw, parsed)

    if platform in ("douyu", "bilibili", "douyin", "pandatv"):
        if not raw.isdigit():
            raise InvalidRoomRefError(
                f"{platform_info(platform).short}房间号应为数字，或请粘贴直播间链接"
            )
        return str(int(raw))

    if platform == "tiktok":
        if re.fullmatch(r"\d{15,22}", raw):
            return raw
        token = raw.strip().lstrip("@")
        if re.fullmatch(r"[A-Za-z0-9_.]+", token):
            return token
        raise InvalidRoomRefError(
            "TikTok 请输入用户名（tiktok:用户名）、房间号（tiktok:数字）"
            " 或 https://www.tiktok.com/@用户名/live 链接"
        )

    if platform == "youtube":
        token = raw.strip()
        if token.startswith("@"):
            token = token[1:]
        if token.startswith("@") or re.fullmatch(r"[A-Za-z0-9_.-]+", token):
            token = token.lstrip("@")
            if not token:
                raise InvalidRoomRefError("请输入 YouTube 频道用户名")
            return f"@{token}"
        if raw.startswith(("channel/", "c/", "user/", "video/")):
            return raw
        if raw.startswith("UC") and len(raw) >= 20:
            return f"channel/{raw}"
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
            return f"video/{raw}"
        raise InvalidRoomRefError(
            "YouTube 请输入 youtube:@频道名、youtube:channel/频道ID 或直播链接"
        )

    if platform == "kuaishou":
        token = raw.strip().lstrip("@")
        if re.fullmatch(r"[A-Za-z0-9_.-]+", token):
            return token
        raise InvalidRoomRefError(
            "快手请输入 kuaishou:主播ID 或 https://live.kuaishou.com/u/主播ID 链接"
        )

    if platform == "xiaohongshu":
        if re.fullmatch(r"[A-Za-z0-9_-]+", raw):
            return raw
        raise InvalidRoomRefError(
            "小红书请输入小红书直播间的完整链接，或 xiaohongshu:房间号"
        )

    raise InvalidRoomRefError(f"暂不支持该平台：{platform}")


def _platform_url(platform: str, native_id: str) -> str:
    code = normalize_platform(platform) or "huya"
    native = str(native_id or "").strip()
    if code == "huya":
        return f"https://www.huya.com/{native}"
    if code == "douyu":
        return f"https://www.douyu.com/{native}"
    if code == "bilibili":
        return f"https://live.bilibili.com/{native}"
    if code == "douyin":
        return f"https://live.douyin.com/{native}"
    if code == "tiktok":
        if native.isdigit():
            return f"https://m.tiktok.com/share/live/{native}"
        return f"https://www.tiktok.com/@{native}/live"
    if code == "youtube":
        if native.startswith("video/"):
            return f"https://www.youtube.com/watch?v={native.split('/', 1)[1]}"
        return f"https://www.youtube.com/{native}/live"
    if code == "kuaishou":
        return f"https://live.kuaishou.com/u/{native}"
    if code == "xiaohongshu":
        return f"https://www.xiaohongshu.com/livestream/{native}"
    if code == "pandatv":
        return f"https://www.panda.tv/{native}"
    return f"https://www.huya.com/{native}"


def _fallback_streamer(platform: str, native_id: str) -> str:
    code = normalize_platform(platform) or "huya"
    if code == "youtube":
        return native_id if native_id.startswith("@") else platform_info(code).short
    if code == "tiktok":
        return "@" + native_id if not native_id.startswith("live/") else "TikTok 主播"
    return f"{platform_info(code).short}主播"


def _offline_info(
    platform: str,
    native_id: str,
    key: str,
    *,
    title: str = "",
    streamer: str = "",
    cover: str = "",
    live_id: str = "",
    channel_uid: str = "",
    input_ref: str = "",
) -> RoomInfo:
    return RoomInfo(
        room_id=key,
        platform=platform,
        native_id=native_id,
        status="offline",
        title=title,
        streamer=streamer or _fallback_streamer(platform, native_id),
        cover_url=cover,
        live_id=live_id,
        channel_uid=channel_uid,
        input_ref=input_ref or key,
        fetched_at=time.time(),
    )


def _load_cookie_jar(cookies_file: str) -> MozillaCookieJar | None:
    path = Path(str(cookies_file or "")).expanduser()
    if not str(cookies_file or "").strip() or not path.is_file():
        return None
    jar = MozillaCookieJar(str(path))
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("读取 cookies 文件失败：%s", exc)
        return None
    return jar


def _make_requests_session(
    proxy: str,
    cookies_file: str,
    user_agent: str,
    extra_headers: dict[str, str] | None = None,
):
    import requests

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": user_agent or DEFAULT_UA,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
    )
    if extra_headers:
        session.headers.update(extra_headers)
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    jar = _load_cookie_jar(cookies_file)
    if jar is not None:
        for cookie in jar:
            session.cookies.set(cookie.name, cookie.value, domain=cookie.domain, path=cookie.path)
    return session


def _cookie_header_for_url(cookies_file: str, url: str) -> str:
    jar = _load_cookie_jar(cookies_file)
    if jar is None:
        return ""
    host = (urlsplit(url).hostname or "").lower()
    pairs: list[str] = []
    for cookie in jar:
        domain = (cookie.domain or "").lstrip(".").lower()
        if not domain or not host:
            continue
        if host == domain or host.endswith("." + domain):
            pairs.append(f"{cookie.name}={cookie.value}")
    return "; ".join(pairs)


def _clean_header_value(value: Any) -> str:
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def _safe_text_call(fn: Any) -> str:
    try:
        value = fn()
    except Exception:  # noqa: BLE001
        return ""
    if value is None:
        return ""
    return str(value).strip()


class MultiPlatformClient:
    """统一封装虎牙及其他平台的直播间解析。"""

    def __init__(
        self,
        proxy: str = "",
        *,
        timeout: float = 12.0,
        cookies_file: str = "",
        cookies_from_browser: str = "",
        user_agent: str = "",
        huya_client: HuyaClient | None = None,
    ) -> None:
        self.proxy = str(proxy or "").strip()
        self.timeout = max(3.0, float(timeout or 12.0))
        self.cookies_file = str(cookies_file or "").strip()
        self.cookies_from_browser = str(cookies_from_browser or "").strip()
        self.user_agent = user_agent or DEFAULT_UA
        self._huya = huya_client or HuyaClient(
            proxy=self.proxy, timeout=self.timeout, user_agent=self.user_agent
        )
        self._http = _make_requests_session(
            self.proxy, self.cookies_file, self.user_agent
        )

    # ------------------------------------------------------------- utilities
    @property
    def http(self):
        return self._http

    def headers_for(
        self, platform: str, url: str, extra: dict[str, Any] | None = None
    ) -> dict[str, str]:
        info = platform_info(platform)
        headers: dict[str, str] = {
            "User-Agent": self.user_agent,
            "Referer": info.home,
        }
        for key, value in (extra or {}).items():
            if not key or value is None:
                continue
            name = str(key).strip()
            lower = name.lower()
            if lower == "user-agent":
                name = "User-Agent"
            elif lower == "referer":
                name = "Referer"
            headers[name] = _clean_header_value(value)
        if not any(name.lower() == "cookie" for name in headers):
            cookie = _cookie_header_for_url(self.cookies_file, url)
            if cookie:
                headers["Cookie"] = cookie
        return headers

    # ------------------------------------------------------------- main API
    def fetch_room(self, ref: str) -> RoomInfo:
        # 短链需要在规范化前先跟随重定向，拿到最终直播间地址。
        raw = str(ref or "").strip()
        if re.search(
            r"https?://(?:v\.kuaishou\.com|xhslink\.com|vm\.tiktok\.com|vt\.tiktok\.com)/",
            raw,
            re.I,
        ):
            try:
                response = self._http.get(
                    raw, timeout=self.timeout, allow_redirects=True
                )
                if response.url:
                    raw = response.url
            except Exception as exc:  # noqa: BLE001
                raise RoomFetchError(f"短链接展开失败：{exc}") from exc
        ref = raw
        platform, native, key = normalize_input_ref(ref)
        if platform == "huya":
            info = self._huya.fetch_room(native)
            info.platform = "huya"
            info.native_id = str(info.room_id)
            return info
        if platform == "pandatv":
            raise RoomFetchError(
                "熊猫直播（panda.tv）已于 2019 年停止服务；当前域名跳转到"
                "域名出售页并返回 403，暂不支持解析。"
            )

        if platform in ("douyu", "bilibili", "douyin"):
            info = _fetch_streamlink_room(self, platform, native, key)
        elif platform == "tiktok":
            info = _fetch_tiktok_room(self, native, key)
        elif platform in ("youtube", "pandatv"):
            info = _fetch_ytdlp_room(self, platform, native, key)
        elif platform == "kuaishou":
            info = _fetch_kuaishou_room(self, native, key)
        elif platform == "xiaohongshu":
            info = _fetch_xiaohongshu_room(self, native, key)
        else:
            raise RoomFetchError(f"暂不支持该平台：{platform}")
        info.platform = platform
        info.native_id = native
        info.room_id = key
        info.input_ref = info.input_ref or key
        return info

    def fetch_bytes(self, url: str, referer: str | None = None) -> bytes:
        headers = {"User-Agent": self.user_agent}
        if referer:
            headers["Referer"] = referer
        else:
            host = (urlsplit(url).hostname or "").lower()
            platform = _host_platform(host)
            if platform:
                headers["Referer"] = PLATFORMS[platform].home
        try:
            response = self._http.get(
                url, headers=headers, timeout=self.timeout, allow_redirects=True
            )
            response.raise_for_status()
            return response.content
        except Exception as exc:  # noqa: BLE001
            log.debug("通用封面请求失败，回退到虎牙客户端：%s", exc)
            return self._huya.fetch_bytes(url, referer)


# ---------------------------------------------------------------------------
# Streamlink 平台（斗鱼 / B站 / 抖音）
# ---------------------------------------------------------------------------


def _new_streamlink(client: MultiPlatformClient):
    from streamlink import Streamlink

    session = Streamlink()
    try:
        session.set_option("http-timeout", float(client.timeout))
        if client.proxy:
            session.set_option("http-proxy", client.proxy)
        if client.cookies_file and Path(client.cookies_file).expanduser().is_file():
            session.set_option("cookies-file", str(Path(client.cookies_file).expanduser()))
    except Exception as exc:  # noqa: BLE001
        log.debug("设置 Streamlink 选项失败：%s", exc)
    return session


def _stream_url(stream: Any) -> str:
    if stream is None:
        return ""
    try:
        value = stream.to_url()
        if value:
            return str(value)
    except Exception:  # noqa: BLE001
        pass
    value = getattr(stream, "url", "")
    return str(value or "")


def _offline_error(message: str) -> bool:
    low = (message or "").lower()
    phrases = (
        "not currently live",
        "is not currently live",
        "not currently broadcasting",
        "channel is offline",
        "channel is not live",
        "is offline",
        "user is not live",
        "live has ended",
        "live event has ended",
        "not live now",
        "currently offline",
    )
    return any(phrase in low for phrase in phrases)


def _cookie_error(message: str) -> bool:
    low = (message or "").lower()
    phrases = (
        "sign in to confirm you're not a bot",
        "sign in to confirm you’re not a bot",
        "sign in to confirm your age",
        "use --cookies",
        "cookies-from-browser",
        "login required",
        "please log in",
        "requires authentication",
        "not a bot",
    )
    return any(phrase in low for phrase in phrases)


def _fetch_streamlink_room(
    client: MultiPlatformClient, platform: str, native: str, key: str
) -> RoomInfo:
    if platform == "bilibili":
        return _fetch_bilibili_room(client, native, key)

    url = _platform_url(platform, native)
    session = _new_streamlink(client)
    plugin = None
    streams: dict[str, Any] = {}
    error: Exception | None = None
    try:
        _name, plugin_class, resolved_url = session.resolve_url(url)
        plugin = plugin_class(session, resolved_url)
        streams = plugin.streams() or {}
    except Exception as exc:  # noqa: BLE001
        error = exc

    title = _safe_text_call(getattr(plugin, "get_title", lambda: "")) if plugin else ""
    author = _safe_text_call(getattr(plugin, "get_author", lambda: "")) if plugin else ""
    live_id = _safe_text_call(getattr(plugin, "get_id", lambda: "")) if plugin else ""
    if not streams:
        if error is not None:
            message = str(error) or type(error).__name__
            if _offline_error(message):
                return _offline_info(
                    platform,
                    native,
                    key,
                    title=title,
                    streamer=author,
                    live_id=live_id,
                    input_ref=url,
                )
            raise RoomFetchError(
                f"{platform_info(platform).name}解析失败：{message}"
            ) from error
        return _offline_info(
            platform,
            native,
            key,
            title=title,
            streamer=author,
            live_id=live_id,
            input_ref=url,
        )

    qualities: list[QualityOption] = []
    lines: list[StreamLine] = []
    seen_urls: set[str] = set()
    for index, (stream_name, stream) in enumerate(streams.items()):
        if str(stream_name).lower() in ("best", "worst"):
            continue
        stream_url = _stream_url(stream)
        if not stream_url or stream_url in seen_urls:
            continue
        seen_urls.add(stream_url)
        if platform == "douyu":
            match = re.fullmatch(r"(\d+)k", str(stream_name).lower())
            bitrate = int(match.group(1)) if match else 0
            quality_name = str(stream_name)
            quality_label = f"斗鱼 {quality_name}"
            cdn = "斗鱼"
        elif platform == "douyin":
            key_lower = str(stream_name).lower()
            mapping = {
                "full_hd1": ("超清", 6000),
                "hd1": ("高清", 3000),
                "sd2": ("标清", 1500),
                "sd1": ("流畅", 1000),
            }
            if key_lower in mapping:
                quality_name, bitrate = mapping[key_lower]
                quality_label = f"抖音 {quality_name}"
            else:
                quality_name = str(stream_name)
                bitrate = 0
                quality_label = f"抖音 {quality_name}"
            cdn = "抖音"
        else:
            quality_name = str(stream_name)
            bitrate = 0
            quality_label = quality_name
            cdn = quality_name

        if quality_name not in {item.name for item in qualities}:
            qualities.append(
                QualityOption(
                    name=quality_name,
                    bitrate=bitrate,
                    codec_type=0,
                    display_label=quality_label,
                )
            )
        headers = client.headers_for(platform, stream_url)
        lines.append(
            StreamLine(
                cdn=cdn,
                line_index=index,
                priority=index,
                stream_name=quality_name,
                flv_url="",
                flv_suffix="",
                anti_code="",
                url=stream_url,
                quality=quality_name,
                headers=headers,
            )
        )

    if not lines:
        raise RoomFetchError(f"{platform_info(platform).name}未返回可用直播流")
    qualities.sort(key=lambda item: item.bitrate, reverse=True)
    return _live_info(
        platform,
        native,
        key,
        title=title,
        streamer=author,
        qualities=qualities,
        lines=lines,
        live_id=live_id,
        input_ref=url,
    )


def _fetch_bilibili_room(
    client: MultiPlatformClient, native: str, key: str
) -> RoomInfo:
    api = "https://api.live.bilibili.com/room/v1/Room/get_info"
    data: dict[str, Any] = {}
    message = ""
    try:
        response = client.http.get(
            api,
            params={"room_id": native},
            headers=client.headers_for("bilibili", api),
            timeout=client.timeout,
        )
        payload = response.json()
        data = payload.get("data") or {}
        message = str(payload.get("message") or "")
    except Exception as exc:  # noqa: BLE001
        message = str(exc)

    if not data:
        # 有些 IP 首次请求会被临时风控，先访问首页再重试一次。
        try:
            client.http.get(
                "https://live.bilibili.com/",
                headers=client.headers_for("bilibili", "https://live.bilibili.com/"),
                timeout=client.timeout,
            )
            response = client.http.get(
                api,
                params={"room_id": native},
                headers=client.headers_for("bilibili", api),
                timeout=client.timeout,
            )
            payload = response.json()
            data = payload.get("data") or {}
            message = str(payload.get("message") or "")
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
    if not data:
        if "room" in message.lower() and "not" in message.lower():
            raise RoomNotFoundError(f"未找到B站直播间：{native}")
        raise RoomFetchError(f"B站直播间 {native} 查询失败：{message or '无数据'}")

    title = str(data.get("title") or "").strip()
    cover = str(data.get("user_cover") or "")
    uid = str(data.get("uid") or "")
    live_status = int(data.get("live_status") or 0)
    short_id = str(data.get("short_id") or "")
    real_room_id = str(data.get("room_id") or native)
    streamer = ""
    if uid:
        try:
            info_response = client.http.get(
                "https://api.live.bilibili.com/live_user/v1/Master/info",
                params={"uid": uid},
                headers=client.headers_for("bilibili", api),
                timeout=client.timeout,
            )
            info_payload = info_response.json()
            streamer = str(
                ((info_payload.get("data") or {}).get("info") or {}).get("uname") or ""
            ).strip()
        except Exception as exc:  # noqa: BLE001
            log.debug("B站主播信息查询失败：%s", exc)
    if live_status != 1:
        return _offline_info(
            "bilibili",
            native,
            key,
            title=title,
            streamer=streamer,
            cover=cover,
            live_id=short_id or real_room_id,
            channel_uid=uid,
            input_ref=f"https://live.bilibili.com/{native}",
        )

    session = _new_streamlink(client)
    plugin = None
    streams: dict[str, Any] = {}
    stream_error: Exception | None = None
    try:
        _name, plugin_class, resolved_url = session.resolve_url(
            f"https://live.bilibili.com/{native}"
        )
        plugin = plugin_class(session, resolved_url)
        streams = plugin.streams() or {}
    except Exception as exc:  # noqa: BLE001
        stream_error = exc
    if not streams:
        detail = str(stream_error or "未获取到可用流")
        raise RoomFetchError(f"B站直播间 {native} 正在直播，但解析失败：{detail}")

    qualities: list[QualityOption] = []
    lines: list[StreamLine] = []
    seen_urls: set[str] = set()
    quality_name = "最高画质"
    bitrate = 0
    for index, (stream_name, stream) in enumerate(streams.items()):
        if str(stream_name).lower() in ("best", "worst"):
            continue
        stream_url = _stream_url(stream)
        if not stream_url or stream_url in seen_urls:
            continue
        seen_urls.add(stream_url)
        if bitrate <= 0:
            match = re.search(r"(?:suffix|qn)=(\d+)", stream_url)
            if match:
                bitrate = int(match.group(1))
        headers = client.headers_for("bilibili", stream_url)
        lines.append(
            StreamLine(
                cdn=str(stream_name),
                line_index=index,
                priority=index,
                stream_name=quality_name,
                flv_url="",
                flv_suffix="",
                anti_code="",
                url=stream_url,
                quality=quality_name,
                headers=headers,
            )
        )
    if not lines:
        raise RoomFetchError(f"B站直播间 {native} 未返回可用直播流")
    qualities.append(
        QualityOption(
            name=quality_name,
            bitrate=bitrate or 1,
            codec_type=0,
            display_label=quality_name,
        )
    )
    return _live_info(
        "bilibili",
        native,
        key,
        title=title,
        streamer=streamer,
        qualities=qualities,
        lines=lines,
        cover_url=cover,
        live_id=short_id or real_room_id,
        channel_uid=uid,
        input_ref=f"https://live.bilibili.com/{native}",
    )


# ---------------------------------------------------------------------------
# yt-dlp 平台（YouTube / TikTok / PandaTV）
# ---------------------------------------------------------------------------


class _QuietYdlLogger:
    def debug(self, msg: str) -> None:
        return None

    def info(self, msg: str) -> None:
        return None

    def warning(self, msg: str) -> None:
        return None

    def error(self, msg: str) -> None:
        return None


def _ydl_options(client: MultiPlatformClient) -> dict[str, Any]:
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "noprogress": True,
        "socket_timeout": max(5.0, float(client.timeout)),
        "logger": _QuietYdlLogger(),
    }
    if client.proxy:
        options["proxy"] = client.proxy
    cookie_file = str(client.cookies_file or "").strip()
    if cookie_file:
        path = Path(cookie_file).expanduser()
        if path.is_file():
            options["cookiefile"] = str(path)
        else:
            log.warning("cookies 文件不存在：%s", cookie_file)
    browser = str(client.cookies_from_browser or "").strip().lower()
    if browser:
        browser = re.split(r"[,:]", browser, maxsplit=1)[0].strip()
        if browser not in _COOKIE_BROWSERS:
            raise RoomFetchError(
                f"cookies_from_browser 配置无效：{client.cookies_from_browser}，"
                "可使用 chrome、edge、firefox 等浏览器名称"
            )
        options["cookiesfrombrowser"] = (browser,)
    return options


def _ydl_extract(client: MultiPlatformClient, url: str) -> dict[str, Any]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise RoomFetchError(
            "缺少 yt-dlp 依赖，请执行 pip install -r requirements.txt"
        ) from exc
    with yt_dlp.YoutubeDL(_ydl_options(client)) as ydl:
        info = ydl.extract_info(url, download=False)
    return info or {}


def _pick_live_entry(info: dict[str, Any], client: MultiPlatformClient) -> dict[str, Any]:
    entries = info.get("entries")
    if info.get("_type") != "playlist" and entries is None:
        return info
    entry_list = [item for item in (entries or []) if item]
    if not entry_list:
        return info
    for entry in entry_list:
        if entry.get("is_live") or str(entry.get("live_status") or "") == "is_live":
            return entry
    first = entry_list[0]
    if not first.get("formats") and first.get("url", "").startswith("http"):
        try:
            return _ydl_extract(client, str(first["url"]))
        except Exception:  # noqa: BLE001
            return first
    return first


def _fetch_ytdlp_room(
    client: MultiPlatformClient, platform: str, native: str, key: str
) -> RoomInfo:
    url = _platform_url(platform, native)
    info_name = platform_info(platform)
    try:
        info = _pick_live_entry(_ydl_extract(client, url), client)
    except RoomFetchError:
        raise
    except Exception as exc:  # noqa: BLE001
        message = str(exc) or type(exc).__name__
        low = message.lower()
        if _offline_error(message):
            return _offline_info(platform, native, key, input_ref=url)
        if _cookie_error(message):
            raise RoomFetchError(
                f"{info_name.name} 要求登录/校验：请在设置中配置 cookies 文件"
                "（Netscape 格式 cookies.txt）或 cookies_from_browser（浏览器名称）。"
                f"原始错误：{message[:260]}"
            ) from exc
        if platform == "pandatv":
            raise RoomFetchError(
                "PandaTV（panda.tv）当前无法访问，可能已停止运营或链接已失效。"
                f"原始错误：{message[:260]}"
            ) from exc
        if (
            "not found" in low
            or "does not exist" in low
            or "unavailable" in low
            or "invalid url" in low
            or "unsupported url" in low
        ):
            raise RoomNotFoundError(
                f"未找到{info_name.short}直播间/账号：{native}（{message[:160]}）"
            ) from exc
        raise RoomFetchError(f"{info_name.name}解析失败：{message[:300]}") from exc

    title = str(info.get("title") or "").strip()
    streamer = str(
        info.get("uploader")
        or info.get("channel")
        or info.get("creator")
        or info.get("nickname")
        or ""
    ).strip()
    cover = str(info.get("thumbnail") or "").strip()
    if not cover:
        thumbnails = info.get("thumbnails") or []
        for thumb in reversed(thumbnails):
            if isinstance(thumb, dict) and thumb.get("url"):
                cover = str(thumb["url"])
                break
    live_id = str(info.get("id") or info.get("display_id") or "")
    channel_uid = str(info.get("channel_id") or info.get("uploader_id") or "")
    is_live = bool(info.get("is_live")) or str(
        info.get("live_status") or ""
    ).lower() == "is_live"
    if not is_live:
        return _offline_info(
            platform,
            native,
            key,
            title=title,
            streamer=streamer,
            cover=cover,
            live_id=live_id,
            channel_uid=channel_uid,
            input_ref=url,
        )

    qualities: list[QualityOption] = []
    quality_seen: dict[str, QualityOption] = {}
    lines: list[StreamLine] = []
    formats = info.get("formats") or []
    combined: list[dict[str, Any]] = []
    for fmt in formats:
        if not isinstance(fmt, dict) or not fmt.get("url"):
            continue
        if fmt.get("vcodec") in (None, "none") or fmt.get("acodec") in (None, "none"):
            continue
        combined.append(fmt)
    if not combined and info.get("url") and info.get("vcodec") not in (None, "none") and info.get("acodec") not in (None, "none"):
        combined.append(info)

    def sort_key(fmt: dict[str, Any]) -> tuple[int, int, float]:
        protocol = str(fmt.get("protocol") or "").lower()
        hls_first = 0 if "m3u8" in protocol else 1
        height = int(fmt.get("height") or 0)
        tbr = float(fmt.get("tbr") or 0.0)
        return (hls_first, -height, -tbr)

    combined.sort(key=sort_key)
    for index, fmt in enumerate(combined):
        fmt_url = str(fmt.get("url") or "")
        if not fmt_url:
            continue
        height = int(fmt.get("height") or 0)
        quality_name = (
            f"{height}p"
            if height > 0
            else str(fmt.get("format_note") or fmt.get("format_id") or "默认")
        )
        if quality_name not in quality_seen:
            bitrate = int(round(float(fmt.get("tbr") or 0.0))) or max(1, height * 100)
            codec_type = 1 if str(fmt.get("vcodec") or "").lower().startswith(("hev", "h265")) else 0
            option = QualityOption(
                name=quality_name,
                bitrate=bitrate,
                codec_type=codec_type,
                display_label=quality_name,
            )
            quality_seen[quality_name] = option
            qualities.append(option)
        extra_headers: dict[str, Any] = {}
        info_headers = info.get("http_headers")
        fmt_headers = fmt.get("http_headers")
        if isinstance(info_headers, dict):
            extra_headers.update(info_headers)
        if isinstance(fmt_headers, dict):
            extra_headers.update(fmt_headers)
        headers = client.headers_for(platform, fmt_url, extra_headers)
        fmt_id = str(fmt.get("format_id") or index)
        protocol = str(fmt.get("protocol") or "")
        cdn = f"{platform_info(platform).short}-{fmt_id}"
        if "m3u8" in protocol.lower():
            cdn += "-hls"
        lines.append(
            StreamLine(
                cdn=cdn,
                line_index=index,
                priority=index,
                stream_name=f"{quality_name}-{fmt_id}",
                flv_url="",
                flv_suffix="",
                anti_code="",
                url=fmt_url,
                quality=quality_name,
                headers=headers,
            )
        )

    if not lines:
        log.warning("%s 直播中但未找到包含音视频的合并格式", info_name.name)
    return _live_info(
        platform,
        native,
        key,
        title=title,
        streamer=streamer,
        qualities=qualities,
        lines=lines,
        cover_url=cover,
        live_id=live_id,
        channel_uid=channel_uid,
        input_ref=url,
    )


# ---------------------------------------------------------------------------
# TikTok（原生 webcast 接口，FLV 优先）
# ---------------------------------------------------------------------------


def _tiktok_url_list(value: Any) -> list[str]:
    urls: list[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, str):
            text = item.strip()
            if text.startswith(("http://", "https://")) and text not in urls:
                urls.append(text)
        elif isinstance(item, list):
            for sub in item:
                walk(sub)
        elif isinstance(item, dict):
            pref = item.get("url_list") or item.get("urlList") or item.get("UrlList")
            if pref is not None:
                walk(pref)

    walk(value)
    return urls


def _tiktok_stream_urls(data: dict[str, Any]) -> tuple[str, str]:
    """返回 (FLV, HLS)。优先 live_core_sdk_data 中的主线路，其次回退旧字段。"""
    flv = ""
    hls = ""
    stream_url = data.get("stream_url")
    if isinstance(stream_url, dict):
        core = stream_url.get("live_core_sdk_data")
        if isinstance(core, dict):
            pull = core.get("pull_data")
            if isinstance(pull, dict):
                raw = pull.get("stream_data")
                parsed: Any = raw
                if isinstance(raw, str):
                    try:
                        parsed = json.loads(raw)
                    except ValueError:
                        parsed = None
                if isinstance(parsed, dict):
                    root = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
                    hd = root.get("hd") if isinstance(root.get("hd"), dict) else {}
                    main = (
                        hd.get("main")
                        if isinstance(hd.get("main"), dict)
                        else root.get("main")
                    )
                    if isinstance(main, dict):
                        flv_list = _tiktok_url_list(main.get("flv"))
                        hls_list = _tiktok_url_list(main.get("hls"))
                        flv = flv_list[0] if flv_list else ""
                        hls = hls_list[0] if hls_list else ""
        if not flv:
            candidates = _tiktok_url_list(stream_url.get("flv_pull_url"))
            flv = candidates[0] if candidates else ""
        if not hls:
            candidates = _tiktok_url_list(stream_url.get("hls_pull_url"))
            hls = candidates[0] if candidates else ""
    return flv, hls


def _fetch_tiktok_room(
    client: MultiPlatformClient, native: str, key: str
) -> RoomInfo:
    info_name = platform_info("tiktok")
    url = _platform_url("tiktok", native)
    is_room = native.isdigit()
    api = (
        "https://webcast.tiktok.com/webcast/room/info/"
        if is_room
        else "https://webcast.tiktok.com/webcast/room/info_by_user/"
    )
    params = {"aid": "1988"}
    if is_room:
        params["room_id"] = native
    else:
        params["unique_id"] = native
    headers = client.headers_for(
        "tiktok",
        "https://www.tiktok.com/",
        {
            "Accept": "application/json",
            "Origin": "https://www.tiktok.com",
            "Referer": "https://www.tiktok.com/",
        },
    )
    try:
        response = client.http.get(
            api, params=params, headers=headers, timeout=client.timeout
        )
    except Exception as exc:  # noqa: BLE001
        hint = "" if client.proxy else "（TikTok 在部分地区需要配置代理后访问）"
        raise RoomFetchError(
            f"{info_name.name} 无法访问 webcast 接口{hint}：{exc}"
        ) from exc
    if response.status_code != 200:
        raise RoomFetchError(
            f"{info_name.name} webcast 接口返回 HTTP {response.status_code}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RoomFetchError(
            f"{info_name.name} webcast 接口返回的不是 JSON，可能被地区风控或代理拦截"
        ) from exc
    if not isinstance(payload, dict):
        raise RoomFetchError(f"{info_name.name} webcast 接口响应格式异常")
    code = int(payload.get("status_code") or 0)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    owner = data.get("owner") if isinstance(data.get("owner"), dict) else {}

    def offline_info() -> RoomInfo:
        cover = ""
        cover_urls = _tiktok_url_list(data.get("cover"))
        if not cover_urls:
            cover_urls = _tiktok_url_list(owner.get("avatar_thumb"))
        if cover_urls:
            cover = cover_urls[0]
        return _offline_info(
            "tiktok",
            native,
            key,
            title=str(data.get("title") or "").strip(),
            streamer=str(owner.get("nickname") or "").strip() or native,
            cover=cover,
            live_id=str(data.get("id") or ""),
            channel_uid=str(owner.get("id") or ""),
            input_ref=url,
        )

    if code == 10011:
        raise RoomNotFoundError(f"未找到 TikTok 直播间：{native}")
    if code in (30003,):
        return offline_info()
    if code != 0:
        message = str(
            data.get("message") or data.get("prompts") or payload.get("message") or ""
        )
        raise RoomFetchError(
            f"{info_name.name} 接口错误（status_code={code}）：{message[:200]}"
        )
    if not data or int(data.get("status") or 0) != 2:
        return offline_info()

    flv, hls = _tiktok_stream_urls(data)
    lines: list[StreamLine] = []
    seen: set[str] = set()
    for stream_url, label in ((flv, "TikTok FLV"), (hls, "TikTok HLS")):
        if not stream_url or stream_url in seen:
            continue
        seen.add(stream_url)
        stream_headers = client.headers_for(
            "tiktok",
            stream_url,
            {
                "Referer": "https://www.tiktok.com/",
                "Accept": "*/*",
            },
        )
        lines.append(
            StreamLine(
                cdn=label,
                line_index=len(lines),
                priority=len(lines),
                stream_name="原画",
                flv_url="",
                flv_suffix="",
                anti_code="",
                url=stream_url,
                quality="原画",
                headers=stream_headers,
            )
        )
    if not lines:
        raise RoomFetchError(f"{info_name.name} 直播中但没有解析到可用的 FLV/HLS 地址")

    cover_urls = _tiktok_url_list(data.get("cover"))
    if not cover_urls:
        cover_urls = _tiktok_url_list(owner.get("avatar_thumb"))
    cover = cover_urls[0] if cover_urls else ""
    title = str(data.get("title") or "").strip()
    streamer = str(owner.get("nickname") or owner.get("unique_id") or "").strip() or native
    return _live_info(
        "tiktok",
        native,
        key,
        title=title,
        streamer=streamer,
        qualities=[
            QualityOption(
                name="原画",
                bitrate=0,
                codec_type=0,
                display_label="TikTok 原画",
            )
        ],
        lines=lines,
        cover_url=cover,
        live_id=str(data.get("id") or ""),
        channel_uid=str(owner.get("id") or ""),
        input_ref=url,
    )


# ---------------------------------------------------------------------------
# 快手 / 小红书
# ---------------------------------------------------------------------------


def _extract_initial_state(text: str) -> dict[str, Any] | None:
    marker = "window.__INITIAL_STATE__="
    index = text.find(marker)
    if index < 0:
        return None
    start = text.find("{", index + len(marker))
    if start < 0:
        return None
    decoder = json.JSONDecoder()
    try:
        value, _end = decoder.raw_decode(text[start:])
    except Exception:  # noqa: BLE001
        return None
    return value if isinstance(value, dict) else None


def _kuaishou_quality_and_lines(
    client: MultiPlatformClient, play_urls: list[Any]
) -> tuple[list[QualityOption], list[StreamLine]]:
    qualities: dict[str, QualityOption] = {}
    lines: list[StreamLine] = []
    seen: set[str] = set()
    line_index = 0
    blocks: list[tuple[str, dict[str, Any]]] = []
    if isinstance(play_urls, list):
        blocks = [("h264", item) for item in play_urls if isinstance(item, dict)]
    elif isinstance(play_urls, dict):
        for codec, value in play_urls.items():
            codec_name = str(codec).lower()
            # 只保留 H.264，HEVC 在多数录制/播放链路中兼容性较差。
            if codec_name not in ("h264", "avc"):
                continue
            if isinstance(value, dict):
                if "adaptationSet" in value:
                    blocks.append((codec_name, value))
                else:
                    blocks.append((codec_name, {"adaptationSet": value}))
    for _codec, item in blocks:
        adaptation = item.get("adaptationSet") or {}
        if not isinstance(adaptation, dict):
            continue
        representations = adaptation.get("representation") or []
        if isinstance(representations, dict):
            representations = [representations]
        for rep in representations:
            if not isinstance(rep, dict):
                continue
            url = str(rep.get("url") or "").strip()
            if not url or url in seen or rep.get("hidden"):
                continue
            seen.add(url)
            bitrate = int(rep.get("bitrate") or 0)
            quality_type = str(rep.get("qualityType") or "").upper()
            default_name = {
                "STANDARD": "高清",
                "HIGH": "超清",
                "SUPER": "蓝光",
                "BLUE_RAY": "蓝光 质臻",
            }.get(quality_type, "")
            quality_name = str(
                default_name
                or rep.get("name")
                or rep.get("shortName")
                or f"{bitrate}k"
            ).strip()
            if quality_name not in qualities:
                qualities[quality_name] = QualityOption(
                    name=quality_name,
                    bitrate=bitrate,
                    codec_type=0,
                    display_label=f"快手 {quality_name}",
                )
            host = (urlsplit(url).hostname or "").lower()
            prefix = host.split(".", 1)[0]
            cdn = prefix.replace("-origin", "") if prefix else "快手"
            headers = client.headers_for("kuaishou", url)
            lines.append(
                StreamLine(
                    cdn=cdn,
                    line_index=line_index,
                    priority=line_index,
                    stream_name=quality_name,
                    flv_url="",
                    flv_suffix="",
                    anti_code="",
                    url=url,
                    quality=quality_name,
                    headers=headers,
                )
            )
            line_index += 1
    ordered = sorted(qualities.values(), key=lambda item: item.bitrate, reverse=True)
    return ordered, lines


def _fetch_kuaishou_room(
    client: MultiPlatformClient, native: str, key: str
) -> RoomInfo:
    url = _platform_url("kuaishou", native)
    try:
        response = client.http.get(
            url,
            headers=client.headers_for("kuaishou", url),
            timeout=client.timeout,
        )
    except Exception as exc:  # noqa: BLE001
        raise RoomFetchError(f"快手直播间 {native} 请求失败：{exc}") from exc
    if response.status_code != 200:
        raise RoomFetchError(
            f"快手直播间 {native} 请求失败：HTTP {response.status_code}"
        )
    state = _extract_initial_state(response.text)
    if not state:
        raise RoomFetchError(
            f"快手直播间 {native} 页面结构无法解析（可能需要更新解析规则或配置 cookies）"
        )
    liveroom = state.get("liveroom") or {}
    play_list = liveroom.get("playList") or []
    entry: dict[str, Any] = {}
    live_stream: dict[str, Any] = {}
    author: dict[str, Any] = {}
    error_type: dict[str, Any] = {}
    for candidate in play_list:
        if isinstance(candidate, dict) and candidate:
            entry = candidate
            if (
                candidate.get("isLiving")
                or candidate.get("liveStream")
                or candidate.get("playUrls")
            ):
                break
    live_stream = (entry.get("liveStream") if isinstance(entry, dict) else {}) or {}
    live_stream = live_stream if isinstance(live_stream, dict) else {}
    author = (entry.get("author") if isinstance(entry, dict) else {}) or {}
    author = author if isinstance(author, dict) else {}
    error_type = (entry.get("errorType") if isinstance(entry, dict) else {}) or {}
    error_type = error_type if isinstance(error_type, dict) else {}
    play_urls = live_stream.get("playUrls") or entry.get("playUrls") or []

    # 直播间页面经常被快手限流（errorType=请求过快），但首页会列出当前热门
    # 直播间的完整 playUrls；如果目标主播正好在首页，可直接用首页数据。
    if not play_urls:
        home_entry = _kuaishou_home_entry(client, native)
        if home_entry:
            entry = home_entry
            live_stream = home_entry
            author = home_entry.get("author") if isinstance(home_entry.get("author"), dict) else {}
            play_urls = home_entry.get("playUrls") or []
            error_type = {}
    if not play_urls:
        reco_entry = _kuaishou_reco_entry(client, native)
        if reco_entry:
            entry = reco_entry
            live_stream = reco_entry.get("liveStream") if isinstance(reco_entry.get("liveStream"), dict) else {}
            author = reco_entry.get("author") if isinstance(reco_entry.get("author"), dict) else {}
            play_urls = live_stream.get("playUrls") or {}
            error_type = {}

    if error_type and not live_stream:
        message = " ".join(
            str(error_type.get(part) or "")
            for part in ("title", "content")
            if error_type.get(part)
        ).strip()
        if message and ("过快" in message or "稍后" in message or "频繁" in message):
            raise RoomFetchError(
                f"快手页面暂时限制访问：{message}。请稍后重试，或在设置中配置快手 cookies"
            )

    title = str(
        live_stream.get("caption")
        or live_stream.get("title")
        or live_stream.get("liveName")
        or (entry.get("config") or {}).get("caption")
        or (entry.get("config") or {}).get("title")
        or ""
    ).strip()
    streamer = str(
        author.get("name")
        or author.get("nickname")
        or live_stream.get("authorName")
        or ""
    ).strip()
    cover = str(
        live_stream.get("poster")
        or live_stream.get("cover")
        or (entry.get("config") or {}).get("coverUrl")
        or author.get("avatar")
        or ""
    ).strip()
    live_id = str(
        live_stream.get("id")
        or live_stream.get("liveStreamId")
        or live_stream.get("liveId")
        or entry.get("id")
        or ""
    )
    is_living = bool(play_urls) or bool(entry.get("isLiving")) or bool(
        live_stream.get("living") or live_stream.get("isLiving")
    )
    qualities, lines = _kuaishou_quality_and_lines(client, play_urls)
    if not is_living or not lines:
        return _offline_info(
            "kuaishou",
            native,
            key,
            title=title,
            streamer=streamer,
            cover=cover,
            live_id=live_id,
            input_ref=url,
        )
    return _live_info(
        "kuaishou",
        native,
        key,
        title=title,
        streamer=streamer,
        qualities=qualities,
        lines=lines,
        cover_url=cover,
        live_id=live_id,
        input_ref=url,
    )


def _kuaishou_home_entry(
    client: MultiPlatformClient, native: str
) -> dict[str, Any] | None:
    """在快手直播首页状态中查找指定主播的直播间（限流时的兜底）。"""
    try:
        response = client.http.get(
            "https://live.kuaishou.com/",
            headers=client.headers_for("kuaishou", "https://live.kuaishou.com/"),
            timeout=client.timeout,
        )
    except Exception:  # noqa: BLE001
        return None
    if response.status_code != 200:
        return None
    state = _extract_initial_state(response.text)
    if not state:
        return None
    streams: list[Any] = []
    home = state.get("home")
    if isinstance(home, dict):
        candidate = home.get("homeLiveStream")
        if isinstance(candidate, list):
            streams = candidate
    if not streams:
        return None
    for item in streams:
        if not isinstance(item, dict):
            continue
        owner = item.get("author") if isinstance(item.get("author"), dict) else {}
        owner_id = str(owner.get("id") or "").strip()
        if owner_id.casefold() == native.casefold() and item.get("playUrls"):
            return item
    return None


def _kuaishou_reco_entry(
    client: MultiPlatformClient, native: str
) -> dict[str, Any] | None:
    """在快手推荐直播列表中查找指定主播（直播间页被限流时的第二兜底）。"""
    try:
        response = client.http.post(
            "https://live.kuaishou.com/live_api/liveroom/reco",
            headers=client.headers_for("kuaishou", "https://live.kuaishou.com/"),
            json={},
            timeout=client.timeout,
        )
    except Exception:  # noqa: BLE001
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    items = data.get("list") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    for entry in items:
        if not isinstance(entry, dict):
            continue
        owner = entry.get("author") if isinstance(entry.get("author"), dict) else {}
        if str(owner.get("id") or "").strip().casefold() != native.casefold():
            continue
        live_stream = entry.get("liveStream") if isinstance(entry.get("liveStream"), dict) else {}
        if live_stream.get("playUrls") or live_stream.get("hlsPlayUrl"):
            return entry
    return None


XHS_CURRENT_ROOM_API = (
    "https://live-room.xiaohongshu.com/api/sns/red/live/h5/v1/room/current_room_info"
)


def _fetch_xiaohongshu_room(
    client: MultiPlatformClient, native: str, key: str
) -> RoomInfo:
    """通过小红书 H5 直播间接口获取状态与流地址。

    接口需要 xhshow 生成的匿名 a1 与请求签名；无需登录 Cookie。
    页面 SSR 里只有占位数据，因此不再依赖 HTML 抓取。
    """
    url = _platform_url("xiaohongshu", native)
    try:
        from xhshow import Xhshow
    except ImportError as exc:
        raise RoomFetchError(
            "小红书解析需要 xhshow 依赖，请运行 pip install xhshow 后重试"
        ) from exc

    signer = Xhshow()
    cookies = {"a1": signer.generate_a1()}
    params = {"room_id": str(native), "source": "share_out_of_app"}
    try:
        headers = signer.sign_headers_get(
            XHS_CURRENT_ROOM_API,
            cookies=cookies,
            params=params,
            sign_format="xyw",
        )
    except Exception as exc:  # noqa: BLE001
        raise RoomFetchError(f"小红书请求签名生成失败：{exc}") from exc
    headers.update(
        {
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://www.xiaohongshu.com/",
            "Accept": "application/json, text/plain, */*",
        }
    )
    try:
        response = client.http.get(
            XHS_CURRENT_ROOM_API,
            params=params,
            cookies=cookies,
            headers=headers,
            timeout=client.timeout,
        )
    except Exception as exc:  # noqa: BLE001
        raise RoomFetchError(f"小红书直播间 {native} 请求失败：{exc}") from exc
    if response.status_code == 406:
        raise RoomFetchError(
            f"小红书直播间 {native} 请求被风控拦截（HTTP 406），请稍后重试或更新 xhshow"
        )
    if response.status_code != 200:
        raise RoomFetchError(
            f"小红书直播间 {native} 请求失败：HTTP {response.status_code}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RoomFetchError(f"小红书直播间 {native} 返回了无法解析的数据") from exc
    if not isinstance(payload, dict):
        raise RoomFetchError(f"小红书直播间 {native} 返回了未知的数据格式")
    if payload.get("code") != 0 or payload.get("success") is not True:
        message = str(payload.get("msg") or "未知错误")
        if payload.get("code") == -20011:
            raise RoomFetchError(f"小红书直播间 {native} 不存在：{message}")
        raise RoomFetchError(
            f"小红书直播间 {native} 查询失败（code={payload.get('code')}）：{message}"
        )
    data = payload.get("data")
    if not isinstance(data, dict):
        data = {}
    return _parse_xiaohongshu_h5(data, native, key, url)


def _parse_xiaohongshu_h5(
    data: dict[str, Any], native: str, key: str, url: str
) -> RoomInfo:
    room = data.get("room_info")
    if not isinstance(room, dict):
        room = {}
    host = data.get("host_info")
    if not isinstance(host, dict):
        host = {}
    title = str(room.get("room_title") or "").strip()
    streamer = str(host.get("nick_name") or "").strip()
    cover = str(room.get("room_cover") or host.get("avatar") or "").strip()
    room_id = str(room.get("room_id") or native).strip() or native
    status = room.get("status")
    is_live = status == 2 and "回放" not in title
    if not is_live:
        return _offline_info(
            "xiaohongshu",
            native,
            key,
            title=title,
            streamer=streamer,
            cover=cover,
            live_id=room_id,
            input_ref=url,
        )

    raw_pull = room.get("pull_config")
    if isinstance(raw_pull, str):
        try:
            pull = json.loads(raw_pull)
        except ValueError:
            pull = {}
    elif isinstance(raw_pull, dict):
        pull = raw_pull
    else:
        pull = {}
    if not isinstance(pull, dict):
        pull = {}

    entries: list[tuple[str, str, str]] = []
    fallback_entries: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for codec in ("h264", "h265"):
        items = pull.get(codec)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            stream_url = str(item.get("master_url") or "").strip()
            if not stream_url or stream_url in seen:
                continue
            seen.add(stream_url)
            quality_name = str(item.get("quality_type_name") or "原画").strip() or "原画"
            target = entries if codec == "h264" else fallback_entries
            target.append((stream_url, quality_name, codec))
    if not entries:
        entries = fallback_entries
    if not entries:
        # 兜底：H5 接口偶尔不返回 pull_config，但 CDN 地址可按房间号构造。
        entries = [
            (
                f"https://live-source-play.xhscdn.com/live/{room_id}.m3u8",
                "原画",
                "h264",
            ),
            (
                f"https://live-source-play.xhscdn.com/live/{room_id}.flv",
                "原画",
                "h264",
            ),
        ]

    # HLS 与 FLV 一起作为「原画」候选，优先 HLS，再回退各 FLV 节点。
    entries.sort(
        key=lambda entry: (
            0 if entry[2] == "h264" else 1,
            0 if ".m3u8" in entry[0].lower() else 1,
        )
    )
    qualities: list[QualityOption] = []
    quality_names: list[str] = []
    for _stream_url, quality_name, codec in entries:
        if quality_name in quality_names:
            continue
        quality_names.append(quality_name)
        qualities.append(
            QualityOption(
                name=quality_name,
                bitrate=0,
                codec_type=0 if codec == "h264" else 1,
                display_label=f"小红书 {quality_name}",
            )
        )
    lines: list[StreamLine] = []
    for index, (stream_url, quality_name, _codec) in enumerate(entries):
        lower = stream_url.lower().split("?", 1)[0]
        if lower.endswith(".m3u8"):
            cdn = "小红书HLS"
        elif "bak" in lower:
            cdn = "小红书FLV备用"
        elif "-hw" in lower:
            cdn = "小红书FLV华为"
        else:
            cdn = "小红书FLV"
        lines.append(
            StreamLine(
                cdn=cdn,
                line_index=index,
                priority=index,
                stream_name=quality_name,
                flv_url="",
                flv_suffix="",
                anti_code="",
                url=stream_url,
                quality=quality_name,
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://www.xiaohongshu.com/",
                },
            )
        )
    return _live_info(
        "xiaohongshu",
        native,
        key,
        title=title,
        streamer=streamer,
        qualities=qualities,
        lines=lines,
        cover_url=cover,
        live_id=room_id,
        input_ref=url,
    )


def _collect_strings(value: Any, limit: int = 8) -> list[str]:
    found: list[str] = []
    stack = [value]
    while stack and len(found) < limit:
        current = stack.pop()
        if isinstance(current, dict):
            for key, item in current.items():
                if isinstance(item, str) and key in ("url", "flvUrl", "flv_url", "hlsUrl", "hls_url", "playUrl", "play_url", "streamUrl", "stream_url"):
                    if item.startswith("http") and item not in found:
                        found.append(item)
                elif isinstance(item, (dict, list)):
                    stack.append(item)
        elif isinstance(current, list):
            stack.extend(reversed(current))
    return found


def _parse_xiaohongshu_state(
    client: MultiPlatformClient,
    state: dict[str, Any],
    native: str,
    key: str,
    url: str,
) -> RoomInfo:
    """小红书页面状态没有公开稳定协议，这里按常见字段做宽松定位。"""
    candidates: list[dict[str, Any]] = []
    stack: list[Any] = [state]
    keyword_re = re.compile(r"(live|room|stream)", re.I)
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            keys = " ".join(str(k) for k in current.keys())
            if keyword_re.search(keys) and any(
                isinstance(current.get(k), str)
                for k in ("title", "roomId", "room_id", "liveStatus", "status", "streamUrl", "flvUrl", "playUrl")
            ):
                candidates.append(current)
                if len(candidates) >= 60:
                    break
            stack.extend(v for v in current.values() if isinstance(v, (dict, list)))
        elif isinstance(current, list):
            stack.extend(v for v in current if isinstance(v, (dict, list)))

    live_data: dict[str, Any] = {}
    for candidate in candidates:
        text = str(candidate.get("roomId") or candidate.get("room_id") or candidate.get("id") or "")
        if native and native in text:
            live_data = candidate
            break
    if not live_data:
        for candidate in candidates:
            if any(k in candidate for k in ("streamUrl", "flvUrl", "flv_url", "playUrl", "hlsUrl", "liveStatus", "status")):
                live_data = candidate
                break

    title = ""
    streamer = ""
    cover = ""
    if live_data:
        title = str(
            live_data.get("title") or live_data.get("roomTitle") or live_data.get("liveTitle") or ""
        ).strip()
        streamer = str(
            live_data.get("nickname")
            or live_data.get("nickName")
            or live_data.get("userName")
            or live_data.get("hostName")
            or (live_data.get("author") or {}).get("nickname")
            if isinstance(live_data.get("author"), dict)
            else live_data.get("nickname") or ""
        ).strip()
        cover = str(
            live_data.get("cover")
            or live_data.get("coverUrl")
            or live_data.get("avatar")
            or ""
        ).strip()
    urls = _collect_strings(live_data) if live_data else []
    status_text = str(live_data.get("status") or live_data.get("liveStatus") or "").lower()
    live_hint = bool(urls) or status_text in ("live", "living", "1", "true", "on")
    if not live_hint:
        return _offline_info(
            "xiaohongshu",
            native,
            key,
            title=title,
            streamer=streamer,
            cover=cover,
            input_ref=url,
        )
    qualities: list[QualityOption] = []
    lines: list[StreamLine] = []
    for index, stream_url in enumerate(urls):
        if stream_url.endswith(".flv") or "flv" in stream_url.lower() or "m3u8" in stream_url.lower():
            quality_name = "默认画质"
            if quality_name not in {item.name for item in qualities}:
                qualities.append(
                    QualityOption(
                        name=quality_name,
                        bitrate=1,
                        codec_type=0,
                        display_label="小红书 默认画质",
                    )
                )
            headers = client.headers_for("xiaohongshu", stream_url)
            lines.append(
                StreamLine(
                    cdn="小红书",
                    line_index=index,
                    priority=index,
                    stream_name=quality_name,
                    flv_url="",
                    flv_suffix="",
                    anti_code="",
                    url=stream_url,
                    quality=quality_name,
                    headers=headers,
                )
            )
    if not lines:
        return _offline_info(
            "xiaohongshu",
            native,
            key,
            title=title,
            streamer=streamer,
            cover=cover,
            input_ref=url,
        )
    return _live_info(
        "xiaohongshu",
        native,
        key,
        title=title,
        streamer=streamer,
        qualities=qualities,
        lines=lines,
        cover_url=cover,
        input_ref=url,
    )


def _live_info(
    platform: str,
    native: str,
    key: str,
    *,
    title: str,
    streamer: str,
    qualities: list[QualityOption],
    lines: list[StreamLine],
    cover_url: str = "",
    live_id: str = "",
    channel_uid: str = "",
    input_ref: str = "",
) -> RoomInfo:
    return RoomInfo(
        room_id=key,
        platform=platform,
        native_id=native,
        status="live",
        title=title,
        streamer=streamer or _fallback_streamer(platform, native),
        qualities=qualities,
        lines=lines,
        cover_url=cover_url,
        live_id=live_id,
        channel_uid=channel_uid,
        input_ref=input_ref or key,
        fetched_at=time.time(),
    )


def prepare_platform_client(
    proxy: str = "",
    cookies_file: str = "",
    cookies_from_browser: str = "",
    timeout: float = 12.0,
) -> MultiPlatformClient:
    return MultiPlatformClient(
        proxy,
        timeout=timeout,
        cookies_file=cookies_file,
        cookies_from_browser=cookies_from_browser,
    )
