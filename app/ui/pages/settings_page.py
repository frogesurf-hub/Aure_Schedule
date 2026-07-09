"""设置页（v0.8）：提醒总开关、说明与测试提醒。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.config.settings import SettingsStore
from app.ui.scaling import UiScaleManager
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl

_RUNTIME_HINT = (
    "提醒仅在 Aure Schedule 正在运行时检查。\n"
    "关闭程序后不会后台提醒；系统托盘常驻将在后续版本提供。"
)
_RULE_HINT = (
    "近期截止：启动时与每日 23:00 检查距截止 15 天内任务。\n"
    "截止当天：09:00、12:00、16:00、20:00、23:00 提醒。\n"
    "已逾期任务：仅在应用启动时汇总提醒。"
)


class SettingsPage(QWidget):
    reminder_enabled_changed = Signal(bool)
    test_reminder_requested = Signal()

    def __init__(
        self,
        settings_store: SettingsStore,
        parent: QWidget | None = None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__(parent)
        self._settings = settings_store
        self._scale_manager = scale_manager
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("设置")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        if self._scale_manager is not None:
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(10)

        section_title = QLabel("提醒")
        section_title.setObjectName("sectionTitle")
        box.addWidget(section_title)

        self._reminder_check = QCheckBox("启用截止提醒")
        self._reminder_check.setChecked(self._settings.get_reminder_enabled())
        self._reminder_check.toggled.connect(self._on_toggle)
        box.addWidget(self._reminder_check)

        runtime_hint = QLabel(_RUNTIME_HINT)
        runtime_hint.setObjectName("mutedLabel")
        runtime_hint.setWordWrap(True)
        box.addWidget(runtime_hint)

        rule_hint = QLabel(_RULE_HINT)
        rule_hint.setObjectName("faintLabel")
        rule_hint.setWordWrap(True)
        box.addWidget(rule_hint)

        test_row = QHBoxLayout()
        self._test_btn = QPushButton("发送测试提醒")
        self._test_btn.clicked.connect(self.test_reminder_requested.emit)
        self._test_btn.setEnabled(self._reminder_check.isChecked())
        test_row.addWidget(self._test_btn)
        self._test_hint = QLabel()
        self._test_hint.setObjectName("faintLabel")
        self._update_test_hint(self._reminder_check.isChecked())
        test_row.addWidget(self._test_hint)
        test_row.addStretch(1)
        box.addLayout(test_row)

        layout.addWidget(card)
        layout.addStretch(1)

    def _on_toggle(self, checked: bool) -> None:
        self._settings.set_reminder_enabled(checked)
        self._test_btn.setEnabled(checked)
        self._update_test_hint(checked)
        self.reminder_enabled_changed.emit(checked)

    def _update_test_hint(self, checked: bool) -> None:
        self._test_hint.setText(
            "" if checked else "提醒已关闭，测试提醒不可用。"
        )

    def apply_ui_scale(self) -> None:
        self._title_rule.apply_ui_scale()
