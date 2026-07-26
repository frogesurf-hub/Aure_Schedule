"""日历任务的快速完成按钮。

按钮只表达“希望任务进入哪个完成状态”，不直接修改任务数据。页面层
收到信号后必须调用 TaskService 的正式完成 / 恢复入口。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QToolButton, QWidget

from app.ui.scaling import spx
from app.ui.theme import (
    COLOR_ACCENT,
    COLOR_BRANCH_GREEN,
    COLOR_BRANCH_GREEN_DEEP,
    COLOR_DIVIDER,
    COLOR_TEXT_COMPLETED,
)

_HIT_EXTENT = 24
_MIN_HIT_EXTENT = 24
_INDICATOR_DIAMETER = 18
_MIN_INDICATOR_DIAMETER = 16


def _with_alpha(color: str, alpha: int) -> QColor:
    value = QColor(color)
    value.setAlpha(alpha)
    return value


class CalendarQuickCompleteButton(QToolButton):
    """小型状态图标与透明命中区分离的日历完成按钮。"""

    completion_requested = Signal(int, bool)  # task_id, desired_completed

    def __init__(
        self,
        task_id: int,
        *,
        completed: bool,
        always_visible: bool,
        compact: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._task_id = int(task_id)
        self._desired_completed = not bool(completed)
        self._completed = bool(completed)
        self._always_visible = bool(always_visible) or self._completed
        self._container_hovered = False
        self._pointer_hovered = False
        self._busy = False
        self._indicator_diameter = _MIN_INDICATOR_DIAMETER

        self.setObjectName("calendarQuickComplete")
        self.setProperty("taskId", self._task_id)
        self.setProperty("completed", self._completed)
        # 保留上下文属性供诊断；两处视觉和命中尺寸现在刻意保持一致。
        self.setProperty("compact", bool(compact))
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAttribute(
            Qt.WidgetAttribute.WA_NoMousePropagation, True
        )
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)
        self.clicked.connect(self._request_completion)
        self.apply_ui_scale()
        self._sync_text()
        self._sync_visibility()

    @property
    def task_id(self) -> int:
        return self._task_id

    @property
    def desired_completed(self) -> bool:
        return self._desired_completed

    @property
    def is_quick_visible(self) -> bool:
        return (
            self._always_visible
            or self._container_hovered
            or self._pointer_hovered
        )

    @property
    def is_busy(self) -> bool:
        return self._busy

    @property
    def indicator_diameter(self) -> int:
        """最大可见反馈圆直径；实际命中区比它更大。"""
        return self._indicator_diameter

    def indicator_rect(self) -> QRectF:
        diameter = min(
            float(self._indicator_diameter),
            float(max(0, min(self.width(), self.height()) - 2)),
        )
        return QRectF(
            (self.width() - diameter) / 2,
            (self.height() - diameter) / 2,
            diameter,
            diameter,
        )

    def apply_ui_scale(self) -> None:
        """同步透明命中区和小型状态图标，不依赖 QSS 圆角取整。"""
        extent = max(_MIN_HIT_EXTENT, spx(_HIT_EXTENT))
        self._indicator_diameter = max(
            _MIN_INDICATOR_DIAMETER, spx(_INDICATOR_DIAMETER)
        )
        self.setFixedSize(extent, extent)
        self.updateGeometry()
        self.update()

    def set_hovered(self, hovered: bool) -> None:
        hovered = bool(hovered)
        if hovered == self._container_hovered:
            return
        self._container_hovered = hovered
        self._sync_visibility()

    def finish_operation(self) -> None:
        """失败、取消或 no-op 后恢复按钮原有状态。"""
        self._busy = False
        self.setProperty("busy", False)
        self._sync_text()
        self._sync_visibility()

    def _request_completion(self) -> None:
        if self._busy or not self.is_quick_visible:
            return
        self._busy = True
        self.setProperty("busy", True)
        self.setText("…")
        self.setEnabled(False)
        self.update()
        self.completion_requested.emit(
            self._task_id, self._desired_completed
        )

    def _sync_text(self) -> None:
        self.setText("✓" if self._completed else "○")
        action = "恢复为未完成" if self._completed else "标记为完成"
        self.setToolTip(f"{action}（不会打开任务详情）")
        self.setAccessibleName(action)
        self.setAccessibleDescription(
            "日历快速状态按钮；操作当前真实任务实例。"
        )

    def _sync_visibility(self) -> None:
        visible = self.is_quick_visible
        self.setProperty("quickVisible", visible)
        self.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, not visible
        )
        self.setFocusPolicy(
            Qt.FocusPolicy.StrongFocus
            if visible else Qt.FocusPolicy.NoFocus
        )
        self.setEnabled(visible and not self._busy)
        self.update()

    def _state_colors(self) -> tuple[QColor, QColor]:
        if self._busy or not self.isEnabled():
            return (
                _with_alpha(COLOR_DIVIDER, 150),
                _with_alpha(COLOR_TEXT_COMPLETED, 150),
            )
        if self._completed:
            return (
                _with_alpha(COLOR_BRANCH_GREEN, 155),
                QColor(COLOR_BRANCH_GREEN_DEEP),
            )
        return (
            _with_alpha(COLOR_BRANCH_GREEN, 145),
            QColor(COLOR_BRANCH_GREEN_DEEP),
        )

    def _paint_hover_feedback(
        self, painter: QPainter, rect: QRectF
    ) -> None:
        if not (
            self._container_hovered
            or self._pointer_hovered
            or self.hasFocus()
            or self.isDown()
        ):
            return
        fill_alpha = 34 if self.isDown() else 22
        painter.setPen(QPen(_with_alpha(COLOR_ACCENT, 150), 1.0))
        painter.setBrush(_with_alpha(COLOR_ACCENT, fill_alpha))
        painter.drawEllipse(rect)

    @staticmethod
    def _paint_check(
        painter: QPainter, rect: QRectF, color: QColor
    ) -> None:
        center = rect.center()
        diameter = rect.width()
        pen = QPen(color, max(1.25, diameter * 0.085))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(
            QPolygonF(
                [
                    QPointF(
                        center.x() - diameter * 0.23,
                        center.y() + diameter * 0.01,
                    ),
                    QPointF(
                        center.x() - diameter * 0.06,
                        center.y() + diameter * 0.19,
                    ),
                    QPointF(
                        center.x() + diameter * 0.25,
                        center.y() - diameter * 0.21,
                    ),
                ]
            )
        )

    @staticmethod
    def _paint_pending(
        painter: QPainter, rect: QRectF, color: QColor
    ) -> None:
        diameter = rect.width() * 0.58
        circle = QRectF(
            rect.center().x() - diameter / 2,
            rect.center().y() - diameter / 2,
            diameter,
            diameter,
        )
        painter.setPen(QPen(color, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(circle)

    @staticmethod
    def _paint_busy(
        painter: QPainter, rect: QRectF, color: QColor
    ) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        dot = max(1.2, rect.width() * 0.075)
        for offset in (-0.18, 0.0, 0.18):
            painter.drawEllipse(
                QPointF(
                    rect.center().x() + rect.width() * offset,
                    rect.center().y(),
                ),
                dot,
                dot,
            )

    def paintEvent(self, event) -> None:
        if not self.is_quick_visible:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.indicator_rect()
        border, glyph = self._state_colors()
        self._paint_hover_feedback(painter, rect)
        if self._busy:
            self._paint_busy(painter, rect, glyph)
        elif self._completed:
            self._paint_check(painter, rect, glyph)
        else:
            self._paint_pending(painter, rect, border)

    def enterEvent(self, event) -> None:
        self._pointer_hovered = True
        self._sync_visibility()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._pointer_hovered = False
        self._sync_visibility()
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self.update()
        super().focusOutEvent(event)

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        # 第一次 click 已发出明确目标状态；吞掉第二击，避免完成后反向恢复。
        event.accept()
