"""数据模型。"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field


@dataclass
class QualityOption:
    """直播画质选项。codec_type: 0=H.264/AVC, 1=H.265/HEVC。"""

    name: str
    bitrate: int
    codec_type: int = 0
    # ratio 参数：None 表示使用 bitrate，0 表示不传 ratio，正数表示显式值。
    ratio: int | None = None

    @property
    def codec_label(self) -> str:
        return "H.265" if self.codec_type == 1 else "H.264"

    @property
    def bitrate_label(self) -> str:
        if self.bitrate >= 1000:
            value = self.bitrate / 1000
            return f"{value:g}M"
        if self.bitrate > 0:
            return f"{self.bitrate}k"
        return "未知码率"

    @property
    def label(self) -> str:
        return f"{self.name}（{self.codec_label}，{self.bitrate_label}）"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StreamLine:
    """一条 CDN 线路。"""

    cdn: str
    line_index: int
    priority: int
    stream_name: str
    flv_url: str
    flv_suffix: str
    anti_code: str
    presenter_uid: int = 0
    stream_type: str = "flv"
    # 通过 WUP token 新生成的防盗链参数；为空时回退到页面 anti_code。
    signed_anti_code: str = ""

    @property
    def key(self) -> str:
        return f"{self.cdn}:{self.line_index}:{self.stream_name}"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RoomInfo:
    """一次直播间查询的结果。"""

    room_id: str
    status: str = "offline"  # live | replay | offline
    title: str = ""
    streamer: str = ""
    qualities: list[QualityOption] = field(default_factory=list)
    lines: list[StreamLine] = field(default_factory=list)
    cover_url: str = ""
    live_id: str = ""
    channel_uid: str = ""
    default_bitrate: int = 0
    live_source_type: int = 0
    screen_type: int = 0
    input_ref: str = ""
    fetched_at: float = field(default_factory=time.time)

    @property
    def recordable(self) -> bool:
        return self.status in ("live", "replay") and bool(self.lines)

    @property
    def status_label(self) -> str:
        return {
            "live": "直播中",
            "replay": "轮播中",
            "offline": "未开播",
        }.get(self.status, self.status)

    def to_dict(self) -> dict:
        data = asdict(self)
        return data


@dataclass
class SegmentResult:
    """一个已完成分段的记录。"""

    path: str
    room_id: str
    part: int
    title: str
    started_at: float
    ended_at: float
    size: int
    quality: str
    cdn: str
    scheme: str
    reason: str
