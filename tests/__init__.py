"""测试包。"""

import logging


def close_logging() -> None:
    """关闭并移除文件日志处理器，避免 Windows 上临时目录无法删除。"""
    logger = logging.getLogger("huya_recorder")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001
            pass
