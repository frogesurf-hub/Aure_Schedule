"""任务数据模型与相关枚举。

v0.1 任务只包含基础字段，不含延期、逾期、提醒、目标关联等未来字段。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum


class TaskStatus(str, Enum):
    """用户可直接设置的任务状态。"已逾期"是未来版本的派生状态，不在此列。"""

    PENDING = "pending"
    COMPLETED = "completed"


class TaskSortKey(Enum):
    """任务列表支持的排序方式。"""

    DUE_DATE = "due_date"
    IMPORTANCE = "importance"
    CREATED_AT = "created_at"


# 各排序字段的默认方向（与 v0.1 行为一致）：
# 截止日期默认升序（越早越靠前），重要程度和创建时间默认降序。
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

    @property
    def is_completed(self) -> bool:
        return self.status is TaskStatus.COMPLETED
