"""时间输入小部件。"""
from __future__ import annotations

from PySide6.QtWidgets import QTimeEdit, QWidget


class OptionalTimeEdit(QTimeEdit):
    """用于"可选截止时间"的时间输入框，统一显示格式。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setDisplayFormat("HH:mm")
