"""全局 UI 缩放管理。

- 缩放倍率全局唯一，所有页面共享；
- 每次调整都基于基准尺寸 × 当前倍率重新计算（build_stylesheet 从
  基准 QSS 重新生成），不存在累乘问题；
- 代码内设置的固定像素尺寸统一通过 spx() 换算。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from app.config.settings import (
    SettingsStore,
    UI_SCALE_DEFAULT,
    UI_SCALE_MAX,
    UI_SCALE_MIN,
    UI_SCALE_STEP,
    clamp_ui_scale,
    parse_ui_scale,
)
from app.utils.logger import get_logger

logger = get_logger("ui.scaling")

# 模块级当前倍率：页面与对话框在构建时通过 spx() 读取，
# 避免把管理器实例穿透到每一个构造函数。
_current_factor: float = UI_SCALE_DEFAULT / 100


def current_scale_factor() -> float:
    return _current_factor


def spx(base: int | float) -> int:
    """把 100% 基准像素值换算为当前缩放下的像素值。"""
    if base == 0:
        return 0
    return max(1, round(base * _current_factor))


def _set_factor(percent: int) -> None:
    global _current_factor
    _current_factor = percent / 100


class UiScaleManager(QObject):
    """持有全局缩放百分比：负责持久化、重建样式表并通知界面。"""

    scale_changed = Signal(int)

    def __init__(
        self,
        settings: SettingsStore,
        app: QApplication | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._settings = settings
        self._app = app
        self._percent = settings.get_ui_scale_percent()
        _set_factor(self._percent)

    @property
    def percent(self) -> int:
        return self._percent

    @property
    def factor(self) -> float:
        return self._percent / 100

    def apply(self) -> None:
        """按当前倍率从基准 QSS 重新生成并应用全局样式表。"""
        if self._app is not None:
            from app.ui.theme import build_stylesheet

            self._app.setStyleSheet(build_stylesheet(self.factor))

    def set_percent(self, value) -> int:
        """设置缩放百分比；非法输入保持原值，越界值收敛到边界。

        返回实际生效的百分比。
        """
        parsed = parse_ui_scale(value)
        if parsed is None:
            logger.info("忽略非法缩放输入: %r", value)
            return self._percent
        clamped = clamp_ui_scale(parsed)
        if clamped == self._percent:
            return self._percent
        self._percent = clamped
        _set_factor(clamped)
        self._settings.set_ui_scale_percent(clamped)
        self.apply()
        logger.info("UI 缩放调整为 %s%%", clamped)
        self.scale_changed.emit(clamped)
        return clamped

    def step_up(self) -> int:
        return self.set_percent(self._percent + UI_SCALE_STEP)

    def step_down(self) -> int:
        return self.set_percent(self._percent - UI_SCALE_STEP)
