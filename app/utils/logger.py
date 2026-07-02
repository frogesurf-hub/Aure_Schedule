"""集中式日志配置。

日志文件写入 %APPDATA%\\Space_Schedule\\logs\\，滚动保留，UTF-8 编码。
业务模块通过 get_logger(名称) 获取日志器；只有应用入口调用 setup_logging()，
因此 pytest 环境下不会向用户日志目录写入文件。
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.config.paths import get_logs_dir

LOGGER_NAME = "space_schedule"
LOG_FILE_NAME = "space_schedule.log"

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(level: int = logging.INFO) -> None:
    """初始化应用日志，可重复调用（重复调用不会叠加 handler）。"""
    root = logging.getLogger(LOGGER_NAME)
    root.setLevel(level)
    if root.handlers:
        return
    log_path = get_logs_dir() / LOG_FILE_NAME
    handler = RotatingFileHandler(
        log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter(_LOG_FORMAT, _DATE_FORMAT))
    root.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """获取 space_schedule 命名空间下的子日志器。"""
    short = name.removeprefix("app.")
    return logging.getLogger(f"{LOGGER_NAME}.{short}")
