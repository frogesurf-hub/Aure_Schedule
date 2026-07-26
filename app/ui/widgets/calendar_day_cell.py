"""月视图日期格：日期数字、轻量标记与最多两条任务摘要。

状态优先级与全局一致：已逾期 / 当天截止的砖红提示优先，
5 星计划只以古金星标与摘要顺序体现，不覆盖风险提示。

v0.7：日期格内“计划任务摘要条目”可拖拽到另一日期格改计划日期；
日期格本身作为放置目标。轻点仍打开任务编辑。
"""
from __future__ import annotations

import json
from datetime import date, datetime

from PySide6.QtCore import QByteArray, QMimeData, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
)

from app.models.task import Task
from app.services.task_service import DayPlan, calendar_cell_entries
from app.ui.scaling import spx
from app.ui.widgets.calendar_quick_complete_button import (
    CalendarQuickCompleteButton,
)

_SUMMARY_LIMIT = 2
_TITLE_MAX_CHARS = 12

# 自定义 MIME：只在月视图内部传递计划任务，稳定 ID，不依赖标题文本
MIME_PLAN_TASK = "application/x-aure-plan-task"


def encode_plan_task(payload: dict) -> QMimeData:
    mime = QMimeData()
    mime.setData(
        MIME_PLAN_TASK, QByteArray(json.dumps(payload).encode("utf-8"))
    )
    return mime


def decode_plan_task(mime: QMimeData) -> dict | None:
    """从 QMimeData 解析计划任务 payload；格式不符返回 None。"""
    if mime is None or not mime.hasFormat(MIME_PLAN_TASK):
        return None
    try:
        data = bytes(mime.data(MIME_PLAN_TASK).data()).decode("utf-8")
        payload = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict) or "task_id" not in payload:
        return None
    return payload


def plan_task_payload(task: Task, day: date) -> dict | None:
    """可拖条件：未完成 + 当天正是它的计划日期（“计划任务”条目）。

    月格与右侧单日面板共用此构造；仅作截止标记的条目
    （planned_date != day）与已完成任务返回 None。
    """
    if task.is_completed or task.planned_date != day:
        return None
    return {
        "task_id": task.id,
        "source_planned_date": task.planned_date.isoformat(),
        "source_is_recurring_instance": task.is_recurrence_instance,
        "recurrence_rule_id": task.recurrence_rule_id,
        "recurrence_occurrence_date": (
            task.recurrence_occurrence_date.isoformat()
            if task.recurrence_occurrence_date else None
        ),
    }


def start_plan_task_drag(widget, payload: dict) -> None:
    """从任意控件发起计划任务拖拽（月格摘要与单日面板条目共用）。"""
    drag = QDrag(widget)
    drag.setMimeData(encode_plan_task(payload))
    drag.setPixmap(widget.grab())
    drag.exec(Qt.DropAction.MoveAction)


class _TaskSummaryLabel(QLabel):
    """可点击的任务摘要行；点击打开对应任务编辑。

    drag_payload 非空时可拖拽（普通/周期实例、未完成、当天为其计划日期）。
    """

    clicked = Signal(int)
    completion_requested = Signal(int, bool)

    def __init__(
        self,
        task_id: int,
        text: str,
        object_name: str,
        drag_payload: dict | None = None,
        completed: bool = False,
        always_show_quick: bool = False,
    ):
        super().__init__(text)
        self._task_id = task_id
        self._drag_payload = drag_payload
        self._press_pos = None
        self.setObjectName(object_name)
        # 可拖拽条目给“抓手”光标；其余保持点击手型
        self.setCursor(
            Qt.CursorShape.OpenHandCursor
            if drag_payload is not None
            else Qt.CursorShape.PointingHandCursor
        )
        # 宽度不足时直接裁剪，绝不撑破格子或遮挡日期数字
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self._quick_complete_button = CalendarQuickCompleteButton(
            task_id,
            completed=completed,
            always_visible=always_show_quick,
            compact=True,
            parent=self,
        )
        self._quick_complete_button.pressed.connect(
            self._cancel_pending_click
        )
        self._quick_complete_button.completion_requested.connect(
            self.completion_requested
        )
        self.setMinimumHeight(self._quick_complete_button.height())
        self._sync_quick_button_margin()

    @property
    def is_draggable(self) -> bool:
        return self._drag_payload is not None

    def make_mime(self) -> QMimeData | None:
        if self._drag_payload is None:
            return None
        return encode_plan_task(self._drag_payload)

    def _sync_quick_button_margin(self) -> None:
        """隐藏按钮时把标题宽度完整还给未来日期任务。"""
        right = (
            self._quick_complete_button.width() + spx(2)
            if self._quick_complete_button.is_quick_visible
            else 0
        )
        self.setContentsMargins(0, 0, right, 0)

    def _cancel_pending_click(self) -> None:
        self._press_pos = None

    def apply_ui_scale(self) -> None:
        """同步按钮、摘要行高度与为标题预留的空间。"""
        self._quick_complete_button.apply_ui_scale()
        self.setMinimumHeight(self._quick_complete_button.height())
        self._sync_quick_button_margin()
        self._position_quick_button()

    def _position_quick_button(self) -> None:
        button = self._quick_complete_button
        button.move(
            max(0, self.width() - button.width()),
            max(0, (self.height() - button.height()) // 2),
        )

    def resizeEvent(self, event) -> None:
        self._position_quick_button()
        super().resizeEvent(event)

    def enterEvent(self, event) -> None:
        self._quick_complete_button.set_hovered(True)
        self._sync_quick_button_margin()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._quick_complete_button.set_hovered(False)
        self._sync_quick_button_margin()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        # 抓住鼠标（不下传父级）以便追踪移动，判断是点击还是拖拽
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._drag_payload is not None
            and self._press_pos is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            moved = (
                event.position().toPoint() - self._press_pos
            ).manhattanLength()
            if moved >= QApplication.startDragDistance():
                self._start_drag()
                return
        super().mouseMoveEvent(event)

    def _start_drag(self) -> None:
        self._press_pos = None  # 已进入拖拽，release 不再当作点击
        start_plan_task_drag(self, self._drag_payload)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            was_click = self._press_pos is not None
            self._press_pos = None
            if was_click:
                self.clicked.emit(self._task_id)
            event.accept()
            return
        super().mouseReleaseEvent(event)


def _entry_prefix(task: Task, day: date, now: datetime) -> tuple[str, str]:
    """返回摘要行 (前缀, objectName)：文字前缀保证不依赖颜色表达状态。

    周期实例附加“↻”来源标记，但状态前缀（✓ / ! / 止）始终在前，
    不被周期标记盖过。
    """
    if task.is_completed:
        prefix, name = "", "cellTaskCompleted"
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
    """单个日期格；属性 inMonth / isToday / selected 交由 QSS 渲染。

    v0.7：作为拖放目标，接受计划任务 MIME 并发出 task_dropped。
    """

    day_clicked = Signal(object)
    task_clicked = Signal(int)
    task_dropped = Signal(int, object)   # (task_id, target_date)
    task_completion_requested = Signal(int, bool)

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
        self.setProperty("dropHover", "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumSize(spx(52), spx(74))
        self.setAcceptDrops(True)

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
            always_show_quick = (
                task.is_completed
                or plan.day == now.date()
                or task.is_overdue(now)
            )
            label = _TaskSummaryLabel(
                task.id, prefix + _truncate(task.title), object_name,
                drag_payload=plan_task_payload(task, plan.day),
                completed=task.is_completed,
                always_show_quick=always_show_quick,
            )
            label.setToolTip(task.title)
            label.clicked.connect(self.task_clicked)
            label.completion_requested.connect(
                self.task_completion_requested
            )
            box.addWidget(label)
        if extra:
            more = QLabel(f"+{extra} 项")
            more.setObjectName("cellMore")
            box.addWidget(more)
        box.addStretch(1)

    @property
    def day(self) -> date:
        return self._day

    def apply_ui_scale(self) -> None:
        """同步日期格内所有任务摘要的快速按钮几何。"""
        for label in self.findChildren(_TaskSummaryLabel):
            label.apply_ui_scale()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.day_clicked.emit(self._day)
        super().mousePressEvent(event)

    # ---------- 拖放目标 ----------

    def _set_drop_hover(self, on: bool) -> None:
        if self.property("dropHover") == ("true" if on else "false"):
            return
        self.setProperty("dropHover", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event) -> None:
        if decode_plan_task(event.mimeData()) is not None:
            event.acceptProposedAction()
            self._set_drop_hover(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if decode_plan_task(event.mimeData()) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._set_drop_hover(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        payload = decode_plan_task(event.mimeData())
        self._set_drop_hover(False)
        if payload is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self.task_dropped.emit(int(payload["task_id"]), self._day)
