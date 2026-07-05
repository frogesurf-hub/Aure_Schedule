"""月视图日期格：日期数字、轻量标记与最多两条任务摘要。

状态优先级与全局一致：已逾期 / 当天截止的砖红提示优先，
5 星计划只以古金星标与摘要顺序体现，不覆盖风险提示。
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
)

from app.models.task import Task
from app.services.task_service import DayPlan, calendar_cell_entries
from app.ui.scaling import spx

_SUMMARY_LIMIT = 2
_TITLE_MAX_CHARS = 12


class _TaskSummaryLabel(QLabel):
    """可点击的任务摘要行；点击打开对应任务编辑。"""

    clicked = Signal(int)

    def __init__(self, task_id: int, text: str, object_name: str):
        super().__init__(text)
        self._task_id = task_id
        self.setObjectName(object_name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # 宽度不足时直接裁剪，绝不撑破格子或遮挡日期数字
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._task_id)
        super().mouseReleaseEvent(event)


def _entry_prefix(task: Task, day: date, now: datetime) -> tuple[str, str]:
    """返回摘要行 (前缀, objectName)：文字前缀保证不依赖颜色表达状态。

    周期实例附加“↻”来源标记，但状态前缀（✓ / ! / 止）始终在前，
    不被周期标记盖过。
    """
    if task.is_completed:
        prefix, name = "✓ ", "cellTaskCompleted"
    elif task.is_overdue(now):
        prefix, name = "! ", "cellTaskOverdue"
    elif task.due_date == day:
        prefix, name = "止 ", "cellTaskDue"
    elif task.planned_date == day and task.planned_time is not None:
        prefix, name = f"{task.planned_time:%H:%M} ", "cellTask"
    else:
        prefix, name = "· ", "cellTask"
    if task.is_recurrence_instance:
        prefix += "↻"
    return prefix, name


def _truncate(text: str) -> str:
    if len(text) > _TITLE_MAX_CHARS:
        return text[:_TITLE_MAX_CHARS] + "…"
    return text


class CalendarDayCell(QFrame):
    """单个日期格；属性 inMonth / isToday / selected 交由 QSS 渲染。"""

    day_clicked = Signal(object)
    task_clicked = Signal(int)

    def __init__(
        self,
        plan: DayPlan,
        now: datetime,
        in_month: bool,
        is_today: bool,
        selected: bool,
        parent=None,
    ):
        super().__init__(parent)
        self._day = plan.day
        self.setObjectName("calendarDayCell")
        self.setProperty("inMonth", "true" if in_month else "false")
        self.setProperty("isToday", "true" if is_today else "false")
        self.setProperty("selected", "true" if selected else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(spx(52), spx(74))

        box = QVBoxLayout(self)
        box.setContentsMargins(spx(6), spx(4), spx(6), spx(4))
        box.setSpacing(spx(1))

        top = QHBoxLayout()
        top.setSpacing(spx(3))
        day_label = QLabel(str(plan.day.day))
        day_label.setObjectName("dayNumber")
        top.addWidget(day_label)
        top.addStretch(1)
        pending = [task for task in plan.all_tasks if not task.is_completed]
        if any(
            task.is_overdue(now) or task.due_date == plan.day
            for task in pending
        ):
            due_marker = QLabel("●")
            due_marker.setObjectName("dueMarker")
            due_marker.setToolTip("当天有截止或逾期任务")
            top.addWidget(due_marker)
        if any(
            task.importance == 5 and task.planned_date == plan.day
            for task in pending
        ):
            star_marker = QLabel("★")
            star_marker.setObjectName("starMarker")
            star_marker.setToolTip("当天有 5 星计划任务")
            top.addWidget(star_marker)
        box.addLayout(top)

        entries, extra = calendar_cell_entries(plan, now, _SUMMARY_LIMIT)
        for task in entries:
            prefix, object_name = _entry_prefix(task, plan.day, now)
            label = _TaskSummaryLabel(
                task.id, prefix + _truncate(task.title), object_name
            )
            label.setToolTip(task.title)
            label.clicked.connect(self.task_clicked)
            box.addWidget(label)
        if extra:
            more = QLabel(f"+{extra} 项")
            more.setObjectName("cellMore")
            box.addWidget(more)
        box.addStretch(1)

    @property
    def day(self) -> date:
        return self._day

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.day_clicked.emit(self._day)
        super().mousePressEvent(event)
