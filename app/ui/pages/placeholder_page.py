"""统一风格的占位页面：用于尚未开发的模块。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app.ui.scaling import UiScaleManager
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

        header = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("pageTitle")
        header.addWidget(title_label)
        header.addStretch(1)
        if scale_manager is not None:
            header.addWidget(UiScaleControl(scale_manager))
        layout.addLayout(header)

        layout.addStretch(1)

        glyph = QLabel("✧")
        glyph.setObjectName("placeholderGlyph")
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(glyph)

        hint = QLabel("该模块将在后续版本开发。")
        hint.setObjectName("emptyLabel")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

        layout.addStretch(2)
