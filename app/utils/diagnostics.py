"""诊断信息（v1.0，v1.2 加入最近错误摘要）。

仅环境、路径与错误统计信息，绝不包含任务 / 目标等用户内容。
"""
from __future__ import annotations

import platform
import re
import sys

from app import __version__
from app.config.paths import (
    get_backups_dir,
    get_logs_dir,
    get_settings_dir,
    get_user_data_dir,
)
from app.utils.logger import LOG_FILE_NAME

# 只提取时间戳、级别与 logger 名，绝不携带日志正文（防止业务信息外带）
_ERROR_LINE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(ERROR|CRITICAL)\] (\S+):"
)


def recent_error_summary(max_items: int = 5) -> str:
    """最近日志中的错误摘要（时间 + 级别 + 模块，不含消息正文）。"""
    log_path = get_logs_dir() / LOG_FILE_NAME
    try:
        with open(log_path, encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()[-2000:]
    except OSError:
        return "无（日志不可读）"
    found = []
    for line in lines:
        match = _ERROR_LINE.match(line)
        if match:
            found.append(f"{match.group(1)} {match.group(2)} {match.group(3)}")
    if not found:
        return "无"
    return "; ".join(found[-max_items:])


def build_diagnostics(schema_version: int | None = None) -> dict[str, str]:
    """构建诊断信息字典；只含版本、路径与平台，不含任何业务数据。"""
    try:
        from PySide6 import __version__ as pyside_version
    except ImportError:
        pyside_version = "未安装"
    return {
        "app_version": __version__,
        "schema_version": (
            str(schema_version) if schema_version is not None else "?"
        ),
        "user_data_dir": str(get_user_data_dir()),
        "settings_dir": str(get_settings_dir()),
        "log_dir": str(get_logs_dir()),
        "backup_dir": str(get_backups_dir()),
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "pyside6_version": pyside_version,
        "recent_errors": recent_error_summary(),
    }


def format_diagnostics(schema_version: int | None = None) -> str:
    """诊断信息的可复制文本形式。"""
    info = build_diagnostics(schema_version)
    return "\n".join(f"{key}: {value}" for key, value in info.items())
