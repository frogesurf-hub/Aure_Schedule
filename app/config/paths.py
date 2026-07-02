"""统一的路径服务。

所有用户数据（数据库、日志）都保存在 %APPDATA%\\Space_Schedule\\ 下，
禁止散落在项目目录或安装目录。其他模块一律通过本模块获取路径。
"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "Space_Schedule"
DATABASE_FILE_NAME = "space_schedule.db"
SETTINGS_FILE_NAME = "settings.json"


def get_appdata_root() -> Path:
    """返回 %APPDATA% 目录；环境变量缺失时回退到用户主目录下的标准位置。"""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata)
    return Path.home() / "AppData" / "Roaming"


def get_user_data_dir() -> Path:
    """应用用户数据根目录：%APPDATA%\\Space_Schedule"""
    return get_appdata_root() / APP_DIR_NAME


def get_data_dir() -> Path:
    return get_user_data_dir() / "data"


def get_logs_dir() -> Path:
    return get_user_data_dir() / "logs"


def get_database_path() -> Path:
    return get_data_dir() / DATABASE_FILE_NAME


def get_settings_dir() -> Path:
    return get_user_data_dir() / "settings"


def get_settings_file_path() -> Path:
    return get_settings_dir() / SETTINGS_FILE_NAME


def ensure_directories() -> None:
    """创建全部用户数据目录，可重复调用。"""
    for directory in (
        get_user_data_dir(), get_data_dir(), get_logs_dir(), get_settings_dir()
    ):
        directory.mkdir(parents=True, exist_ok=True)
