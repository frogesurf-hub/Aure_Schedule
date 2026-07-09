"""统一的路径服务。

所有用户数据（数据库、日志、设置）都保存在 %APPDATA%\\Aure_Schedule\\ 下，
禁止散落在项目目录或安装目录。其他模块一律通过本模块获取路径。

旧项目 Space_Schedule 的数据目录（%APPDATA%\\Space_Schedule\\）不由本项目
读取、写入、迁移或删除；如未来需要导入旧数据，将作为独立的用户确认功能。

主题装饰资源（枝条 SVG 等）位于项目内 assets/theme/aure/，同样从这里定位。
"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "Aure_Schedule"
DATABASE_FILE_NAME = "aure_schedule.db"
SETTINGS_FILE_NAME = "settings.json"

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def get_appdata_root() -> Path:
    """返回 %APPDATA% 目录；环境变量缺失时回退到用户主目录下的标准位置。"""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata)
    return Path.home() / "AppData" / "Roaming"


def get_user_data_dir() -> Path:
    """应用用户数据根目录：%APPDATA%\\Aure_Schedule"""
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


def get_backups_dir() -> Path:
    """备份根目录：%APPDATA%\\Aure_Schedule\\backups"""
    return get_user_data_dir() / "backups"


def get_manual_backup_dir() -> Path:
    return get_backups_dir() / "manual"


def get_auto_backup_dir() -> Path:
    return get_backups_dir() / "auto"


def get_theme_assets_dir() -> Path:
    """Aure Journal 主题装饰资源目录（项目内只读资源，非用户数据）。"""
    return _PROJECT_ROOT / "assets" / "theme" / "aure"


def get_theme_asset_path(name: str) -> Path:
    return get_theme_assets_dir() / name


def ensure_directories() -> None:
    """创建全部用户数据目录，可重复调用。

    创建失败时抛出 OSError（不吞异常也不崩溃进程）：
    应用入口捕获后向用户展示日志位置提示并安全退出。
    """
    for directory in (
        get_user_data_dir(), get_data_dir(), get_logs_dir(),
        get_settings_dir(), get_backups_dir(),
        get_manual_backup_dir(), get_auto_backup_dir(),
    ):
        directory.mkdir(parents=True, exist_ok=True)
