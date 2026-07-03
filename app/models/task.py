"""任务数据模型、基础状态与 v0.2 派生状态。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum


class TaskStatus(str, Enum):
    """持久化状态；数据库始终只保存这两种值。"""

    PENDING = "pending"
    COMPLETED = "completed"


class TaskViewStatus(str, Enum):
    """展示/筛选状态，不写入 tasks.status。"""

    ALL = "all"
    INCOMPLETE = "incomplete"
    DELAYED = "delayed"
    OVERDUE = "overdue"
    COMPLETED = "completed"


TASK_VIEW_STATUS_LABELS: dict[TaskViewStatus, str] = {
    TaskViewStatus.INCOMPLETE: "未完成",
    TaskViewStatus.DELAYED: "已延期",
    TaskViewStatus.OVERDUE: "已逾期",
    TaskViewStatus.COMPLETED: "已完成",
}


class OverdueResolution(str, Enum):
    COMPLETED = "completed"
    POSTPONED = "postponed"


class TaskSortKey(Enum):
    """任务列表支持的排序方式。"""

    DUE_DATE = "due_date"
    IMPORTANCE = "importance"
    CREATED_AT = "created_at"


DEFAULT_SORT_DESCENDING: dict[TaskSortKey, bool] = {
    TaskSortKey.DUE_DATE: False,
    TaskSortKey.IMPORTANCE: True,
    TaskSortKey.CREATED_AT: True,
}

IMPORTANCE_MIN = 1
IMPORTANCE_MAX = 5
IMPORTANCE_DEFAULT = 3

IMPORTANCE_LABELS: dict[int, str] = {
    1: "很低",
    2: "较低",
    3: "普通",
    4: "较高",
    5: "极高",
}


def importance_label(value: int) -> str:
    return IMPORTANCE_LABELS.get(value, str(value))


def importance_stars(value: int) -> str:
    value = max(IMPORTANCE_MIN, min(IMPORTANCE_MAX, value))
    return "★" * value + "☆" * (IMPORTANCE_MAX - value)


@dataclass
class Task:
    id: int | None
    title: str
    description: str
    due_date: date
    due_time: time | None
    importance: int
    status: TaskStatus
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    original_due_date: date | None = None
    original_due_time: time | None = None
    delay_count: int = 0
    # v0.5 计划安排：准备在哪天、什么时间处理；与截止安排严格分离，
    # 不参与逾期 / 延期判定，也不影响任务状态。
    planned_date: date | None = None
    planned_time: time | None = None

    @property
    def is_completed(self) -> bool:
        return self.status is TaskStatus.COMPLETED

    @property
    def has_been_delayed(self) -> bool:
        return self.delay_count > 0

    def deadline(self) -> datetime:
        """当前截止时刻；仅日期任务在当天 23:59:59 截止。"""
        return datetime.combine(
            self.due_date, self.due_time or time(23, 59, 59)
        )

    def is_overdue(self, now: datetime) -> bool:
        return not self.is_completed and now > self.deadline()

    def view_status(self, now: datetime) -> TaskViewStatus:
        # 固定优先级：completed > overdue > delayed > pending。
        if self.is_completed:
            return TaskViewStatus.COMPLETED
        if self.is_overdue(now):
            return TaskViewStatus.OVERDUE
        if self.has_been_delayed:
            return TaskViewStatus.DELAYED
        return TaskViewStatus.INCOMPLETE


@dataclass(frozen=True)
class TaskDelayHistory:
    id: int
    task_id: int
    old_due_date: date
    old_due_time: time | None
    new_due_date: date
    new_due_time: time | None
    delayed_at: datetime
    delay_reason: str | None = None


@dataclass(frozen=True)
class TaskOverdueEvent:
    id: int
    task_id: int
    due_date_snapshot: date
    due_time_snapshot: time | None
    detected_at: datetime
    resolved_at: datetime | None
    resolution_type: OverdueResolution | None
    created_at: datetime