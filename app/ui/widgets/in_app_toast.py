"""应用内 Toast（v0.8，v1.2 加入去重与淡入淡出）。

使用 Aure Journal 主题：逾期用克制砖红边框，近期/今天用古金。
不遮挡主要表单；系统托盘由 app/ui/tray_controller.py 负责（v1.1）。
点击即关闭；相同内容短时间内只刷新停留时间、不重复堆叠。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from app.ui import animations
from app.ui.scaling import spx

_MAX_CONCURRENT = 3
_AUTO_HIDE_MS = 6000


class _ToastWidget(QFrame):
    closed = Signal(object)

    def __init__(self, host: QWidget, title: str, body: str, severity: str):
        super().__init__(host)
        self.dedupe_key = (title, body, severity)
        self._closing = False
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._dismiss)
        self.setObjectName("reminderToast")
        self.setProperty("severity", severity)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击关闭")
        box = QVBoxLayout(self)
        box.setContentsMargins(spx(12), spx(10), spx(12), spx(10))
        box.setSpacing(spx(2))
        title_label = QLabel(title)
        title_label.setObjectName("reminderToastTitle")
        title_label.setWordWrap(True)
        box.addWidget(title_label)
        if body:
            body_label = QLabel(body)
            body_label.setObjectName("reminderToastBody")
            body_label.setWordWrap(True)
            box.addWidget(body_label)
        self.setFixedWidth(spx(300))
        self.adjustSize()

    def start_autohide(self, ms: int) -> None:
        self._hide_timer.start(ms)

    def _dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._hide_timer.stop()
        animations.fade_out(self, on_done=lambda: self.closed.emit(self))

    def mouseReleaseEvent(self, event) -> None:
        # 点击即关闭
        self._dismiss()
        super().mouseReleaseEvent(event)


class ToastHost:
    """在宿主控件（主窗口）右下角堆叠显示应用内 Toast。"""

    def __init__(self, host: QWidget):
        self._host = host
        self._toasts: list[_ToastWidget] = []

    @property
    def toasts(self) -> list[_ToastWidget]:
        return self._toasts

    def show_toast(self, title: str, body: str, severity: str = "soon") -> None:
        # 相同内容短时间内只刷新停留时间，不重复堆叠遮挡内容
        for existing in self._toasts:
            if existing.dedupe_key == (title, body, severity):
                existing.start_autohide(_AUTO_HIDE_MS)
                existing.raise_()
                return
        toast = _ToastWidget(self._host, title, body, severity)
        toast.closed.connect(self._remove)
        self._toasts.append(toast)
        # 限制并发数量，避免堆叠过多窗口
        while len(self._toasts) > _MAX_CONCURRENT:
            oldest = self._toasts[0]
            oldest.hide()
            self._remove(oldest)
        self._reposition()
        animations.fade_in(toast)
        toast.raise_()
        toast.start_autohide(_AUTO_HIDE_MS)

    def _remove(self, toast: _ToastWidget) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
            toast.deleteLater()
        self._reposition()

    def _reposition(self) -> None:
        margin = spx(16)
        gap = spx(8)
        y = self._host.height() - margin
        for toast in reversed(self._toasts):
            toast.adjustSize()
            x = self._host.width() - toast.width() - margin
            y -= toast.height()
            toast.move(max(margin, x), max(margin, y))
            y -= gap
