"""单日计划面板的任务条目。

kind = "planned"（计划任务区块）或 "due"（当天截止区块）。
状态优先级沿用全局规则：已完成降噪 > 已逾期砖红 > 已延期琥珀 > 未完成；
重要性底色只在未完成 / 已延期时叠加。
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from app.models.goal import Goal
from app.models.task import (
    TASK_VIEW_STATUS_LABELS,
    Task,
    TaskViewStatus,
    importance_label,
    importance_stars,
)
from app.models.task_dependency import TaskDependencySummary
from app.ui.scaling import spx
from app.utils.dates import format_plan_text

_STATUS_PREFIX = {
    TaskViewStatus.INCOMPLETE: "○ ",
    TaskViewStatus.DELAYED: "↷ ",
    TaskViewStatus.OVERDUE: "! ",
    TaskViewStatus.COMPLETED: "✓ ",
}

_STATE_NAMES = {
    TaskViewStatus.INCOMPLETE: "normal",
    TaskViewStatus.DELAYED: "delayed",
    TaskViewStatus.OVERDUE: "overdue",
    TaskViewStatus.COMPLETED: "completed",
}


def _time_text(task: Task, kind: str, day: date) -> str:
    if kind == "planned":
        plan_part = (
            f"{task.planned_time:%H:%M}" if task.planned_time else "未定时"
        )
        if task.due_date == day:
            # 同时计划且当天截止：只在计划区块出现，截止摘要必须显眼
            due_part = f"{task.due_time:%H:%M}" if task.due_time else "全天"
            return f"计划 {plan_part} · 截止 {due_part}"
        return plan_part
    return f"{task.due_time:%H:%M}" if task.due_time else "全天"


def _goal_text(goals: list[Goal]) -> str | None:
    if not goals:
        return None
    if len(goals) == 1:
        return f"目标：{goals[0].title}"
    return f"目标：{goals[0].title} +{len(goals) - 1}"


class CalendarTaskItem(QFrame):
    """可点击进入编辑的任务条目。"""

    clicked = Signal(int)

    def __init__(
        self,
        task: Task,
        kind: str,
        day: date,
        now: datetime,
        goals: list[Goal] | None = None,
        dependency_summary: TaskDependencySummary | None = None,
        recurrence_label: str | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._task_id = task.id
        view = task.view_status(now)
        self.setObjectName("calendarTaskItem")
        self.setProperty("taskState", _STATE_NAMES[view])
        # 状态优先于重要性：已完成 / 已逾期不叠加重要性底色
        if view in (TaskViewStatus.INCOMPLETE, TaskViewStatus.DELAYED):
            self.setProperty("importanceLevel", str(task.importance))
        else:
            self.setProperty("importanceLevel", "0")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        box = QVBoxLayout(self)
        box.setContentsMargins(spx(8), spx(6), spx(6), spx(6))
        box.setSpacing(spx(2))

        top = QHBoxLayout()
        top.setSpacing(spx(8))
        time_label = QLabel(_time_text(task, kind, day))
        time_label.setObjectName("itemTime")
        title_label = QLabel(task.title)
        title_label.setObjectName("itemTitle")
        title_label.setWordWrap(True)
        if view is TaskViewStatus.COMPLETED:
            font = title_label.font()
            font.setStrikeOut(True)
            title_label.setFont(font)
        status_label = QLabel(
            _STATUS_PREFIX[view] + TASK_VIEW_STATUS_LABELS[view]
        )
        status_label.setObjectName("itemStatus")
        top.addWidget(time_label)
        top.addWidget(title_label, 1)
        top.addWidget(status_label)
        box.addLayout(top)

        meta = QHBoxLayout()
        meta.setSpacing(spx(10))
        stars = QLabel(
            f"{importance_stars(task.importance)} "
            f"{importance_label(task.importance)}"
        )
        stars.setObjectName(
            "importanceTop"
            if task.importance == 5 and not task.is_completed
            else "itemMeta"
        )
        meta.addWidget(stars)

        # 周期实例的轻量来源标记，不盖过状态与截止信息
        if recurrence_label is not None:
            recurrence = QLabel(f"↻ {recurrence_label}")
            recurrence.setObjectName("recurrenceTag")
            meta.addWidget(recurrence)

        if kind == "planned" and task.due_date != day:
            due_text = f"截止 {task.due_date:%m-%d}"
            if task.due_time is not None:
                due_text += f" {task.due_time:%H:%M}"
            due_label = QLabel(due_text)
            due_label.setObjectName("itemMeta")
            meta.addWidget(due_label)
        elif kind == "due" and task.planned_date is not None:
            plan_label = QLabel(
                "计划 "
                + format_plan_text(
                    task.planned_date, task.planned_time, now.date()
                )
            )
            plan_label.setObjectName("itemMeta")
            meta.addWidget(plan_label)

        if (
            not task.is_completed
            and dependency_summary is not None
            and dependency_summary.has_pending_predecessors
        ):
            badge = QLabel(
                f"等待前置 {dependency_summary.predecessor_pending}"
            )
            badge.setObjectName("waitingBadge")
            meta.addWidget(badge)

        goal_text = _goal_text(goals or [])
        if goal_text is not None:
            goal_label = QLabel(goal_text)
            goal_label.setObjectName("itemMeta")
            meta.addWidget(goal_label)
        meta.addStretch(1)
        box.addLayout(meta)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._task_id)
        super().mouseReleaseEvent(event)
