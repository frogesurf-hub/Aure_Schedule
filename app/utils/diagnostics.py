"""诊断信息（v1.0）：仅环境与路径信息，绝不包含任务 / 目标等用户内容。"""
from __future__ import annotations

import platform
import sys

from app import __version__
from app.config.paths import (
    get_backups_dir,
    get_logs_dir,
    get_settings_dir,
    get_user_data_dir,
)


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
    }


def format_diagnostics(schema_version: int | None = None) -> str:
    """诊断信息的可复制文本形式。"""
    info = build_diagnostics(schema_version)
    return "\n".join(f"{key}: {value}" for key, value in info.items())
