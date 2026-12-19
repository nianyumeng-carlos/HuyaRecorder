"""应用异常类型。"""


class HuyaError(Exception):
    """所有虎牙相关错误的基类。"""


class InvalidRoomRefError(HuyaError):
    """无法从输入中解析出房间号或链接。"""


class RoomFetchError(HuyaError):
    """获取直播间页面失败。"""


class RoomNotFoundError(HuyaError):
    """直播间不存在。"""


class StreamUrlError(HuyaError):
    """无法生成可用的直播流地址。"""
