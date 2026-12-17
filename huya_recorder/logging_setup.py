"""日志配置。"""

from __future__ import annotations

import logging
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Callable

LOGGER_NAME = "huya_recorder"
FILE_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
CONSOLE_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
UI_FORMAT = "%(asctime)s %(message)s"


class UiLogHandler(logging.Handler):
    def __init__(self, sink: Callable[[int, str], None], level: int = logging.INFO) -> None:
        super().__init__(level)
        self.sink = sink
        self.setFormatter(logging.Formatter(UI_FORMAT, "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.sink(record.levelno, self.format(record))
        except Exception:  # noqa: BLE001 - 日志回调不能影响录制线程
            self.handleError(record)


def setup_logging(
    log_dir: Path,
    console: bool = False,
    ui_sink: Callable[[int, str], None] | None = None,
    level: int = logging.INFO,
) -> logging.Logger:
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001
            pass

    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = TimedRotatingFileHandler(
        log_dir / "huya-recorder.log",
        when="midnight",
        interval=1,
        backupCount=14,
        encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter(FILE_FORMAT, "%Y-%m-%d %H:%M:%S"))
    file_handler.setLevel(level)
    logger.addHandler(file_handler)

    if console:
        # CLI 的结果输出在 stdout，日志输出到 stderr，便于脚本/JSON 使用
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setFormatter(logging.Formatter(CONSOLE_FORMAT, "%H:%M:%S"))
        console_handler.setLevel(level)
        logger.addHandler(console_handler)

    if ui_sink is not None:
        logger.addHandler(UiLogHandler(ui_sink))

    return logger
