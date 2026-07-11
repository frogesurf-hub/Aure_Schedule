"""用户级设置存储（JSON）。

设置文件位于 %APPDATA%\\Aure_Schedule\\settings\\settings.json，
绝不写入项目目录，也不触碰 SQLite 业务数据。
读取异常时安全回退到默认值，程序不会崩溃。
"""
from __future__ import annotations

import json
from pathlib import Path

from app.config.paths import get_settings_file_path
from app.utils.logger import get_logger

logger = get_logger("config.settings")

UI_SCALE_DEFAULT = 110
UI_SCALE_MIN = 80
UI_SCALE_MAX = 160
UI_SCALE_STEP = 5

_UI_SCALE_KEY = "ui_scale_percent"
_REMINDER_ENABLED_KEY = "reminder_enabled"
REMINDER_ENABLED_DEFAULT = True
# v1.0：自动备份与首次启动引导
_AUTO_BACKUP_ENABLED_KEY = "auto_backup_enabled"
AUTO_BACKUP_ENABLED_DEFAULT = True
_LAST_AUTO_BACKUP_KEY = "last_auto_backup_at"
_ONBOARDING_COMPLETED_KEY = "onboarding_completed"
# v1.1：系统托盘
_CLOSE_TO_TRAY_KEY = "close_to_tray_enabled"
CLOSE_TO_TRAY_DEFAULT = True
_TRAY_HINT_SHOWN_KEY = "tray_close_hint_shown"


def parse_ui_scale(value) -> int | None:
    """解析用户输入的缩放百分比；无法解析时返回 None。

    支持 110、"110"、"110%"、110.0 等形式。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    if isinstance(value, str):
        cleaned = value.strip().rstrip("%").strip()
        if not cleaned:
            return None
        try:
            return int(round(float(cleaned)))
        except ValueError:
            return None
    return None


def clamp_ui_scale(percent: int) -> int:
    return max(UI_SCALE_MIN, min(UI_SCALE_MAX, int(percent)))


class SettingsStore:
    """最小 JSON 设置存储；每个实例绑定一个设置文件。"""

    def __init__(self, file_path: Path | None = None):
        self._path = Path(file_path) if file_path else get_settings_file_path()

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> dict:
        try:
            with open(self._path, encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            logger.warning("设置文件读取失败，使用默认设置: %s", self._path)
            return {}

    def _save(self, data: dict) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
        except OSError:
            logger.exception("设置文件写入失败: %s", self._path)

    def get_ui_scale_percent(self) -> int:
        parsed = parse_ui_scale(self._load().get(_UI_SCALE_KEY))
        if parsed is None:
            return UI_SCALE_DEFAULT
        return clamp_ui_scale(parsed)

    def set_ui_scale_percent(self, percent: int) -> int:
        value = clamp_ui_scale(percent)
        data = self._load()
        data[_UI_SCALE_KEY] = value
        self._save(data)
        return value

    def get_reminder_enabled(self) -> bool:
        value = self._load().get(_REMINDER_ENABLED_KEY, REMINDER_ENABLED_DEFAULT)
        return bool(value) if isinstance(value, bool) else REMINDER_ENABLED_DEFAULT

    def set_reminder_enabled(self, enabled: bool) -> bool:
        value = bool(enabled)
        data = self._load()
        data[_REMINDER_ENABLED_KEY] = value
        self._save(data)
        return value

    # ---------- v1.0：自动备份 ----------

    def get_auto_backup_enabled(self) -> bool:
        value = self._load().get(
            _AUTO_BACKUP_ENABLED_KEY, AUTO_BACKUP_ENABLED_DEFAULT
        )
        return value if isinstance(value, bool) else AUTO_BACKUP_ENABLED_DEFAULT

    def set_auto_backup_enabled(self, enabled: bool) -> bool:
        value = bool(enabled)
        data = self._load()
        data[_AUTO_BACKUP_ENABLED_KEY] = value
        self._save(data)
        return value

    def get_last_auto_backup_at(self) -> str | None:
        value = self._load().get(_LAST_AUTO_BACKUP_KEY)
        return value if isinstance(value, str) and value else None

    def set_last_auto_backup_at(self, timestamp: str) -> None:
        data = self._load()
        data[_LAST_AUTO_BACKUP_KEY] = str(timestamp)
        self._save(data)

    # ---------- v1.1：系统托盘 ----------

    def get_close_to_tray_enabled(self) -> bool:
        value = self._load().get(_CLOSE_TO_TRAY_KEY, CLOSE_TO_TRAY_DEFAULT)
        return value if isinstance(value, bool) else CLOSE_TO_TRAY_DEFAULT

    def set_close_to_tray_enabled(self, enabled: bool) -> bool:
        value = bool(enabled)
        data = self._load()
        data[_CLOSE_TO_TRAY_KEY] = value
        self._save(data)
        return value

    def get_tray_close_hint_shown(self) -> bool:
        value = self._load().get(_TRAY_HINT_SHOWN_KEY, False)
        return value if isinstance(value, bool) else False

    def set_tray_close_hint_shown(self, shown: bool) -> bool:
        value = bool(shown)
        data = self._load()
        data[_TRAY_HINT_SHOWN_KEY] = value
        self._save(data)
        return value

    # ---------- v1.0：首次启动引导 ----------

    def get_onboarding_completed(self) -> bool:
        value = self._load().get(_ONBOARDING_COMPLETED_KEY, False)
        return value if isinstance(value, bool) else False

    def set_onboarding_completed(self, completed: bool) -> bool:
        value = bool(completed)
        data = self._load()
        data[_ONBOARDING_COMPLETED_KEY] = value
        self._save(data)
        return value
