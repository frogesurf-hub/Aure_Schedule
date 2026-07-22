"""统一风格的占位页面：用于尚未开发的模块。

Aure Journal 主题：标题下克制分隔线，空状态中央放一小段墨绿枝条
（无 SVG 支持时降级为花叶符号），不显示旧品牌或星空元素。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app.ui.scaling import UiScaleManager
from app.ui.widgets.decorations import (
    EMPTY_STATE_SVG,
    BotanicalOrnament,
    PageTitleRule,
)
from app.ui.widgets.scale_control import UiScaleControl


class PlaceholderPage(QWidget):
    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("pageTitle")
        header.addWidget(title_label)
        header.addStretch(1)
        if scale_manager is not None:
            header.addWidget(UiScaleControl(scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        layout.addStretch(1)

        self._ornament = BotanicalOrnament(EMPTY_STATE_SVG, 56, 56)
        if self._ornament.is_svg:
            ornament_row = QHBoxLayout()
            ornament_row.addStretch(1)
            ornament_row.addWidget(self._ornament)
            ornament_row.addStretch(1)
            layout.addLayout(ornament_row)
        else:
            self._ornament.deleteLater()
            self._ornament = None
            glyph = QLabel("❧")
            glyph.setObjectName("placeholderGlyph")
            glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(glyph)

        hint = QLabel("该模块将在后续版本开发。")
        hint.setObjectName("emptyLabel")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

        layout.addStretch(2)

    def refresh(self) -> None:
        """Keep the same refresh contract as implemented navigation pages."""
        return None

    def apply_ui_scale(self) -> None:
        self._title_rule.apply_ui_scale()
        if self._ornament is not None:
            self._ornament.apply_ui_scale()
