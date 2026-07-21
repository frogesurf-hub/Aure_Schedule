"""目标中心数据模型与枚举。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum


class GoalType(str, Enum):
    YEAR = "year"
    SEMESTER = "semester"
    MONTH = "month"
    WEEK = "week"


GOAL_TYPE_LABELS: dict[GoalType, str] = {
    GoalType.YEAR: "年目标",
    GoalType.SEMESTER: "学期 / 半年目标",
    GoalType.MONTH: "月目标",
    GoalType.WEEK: "周目标",
}


class GoalStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"


GOAL_STATUS_LABELS: dict[GoalStatus, str] = {
    GoalStatus.ACTIVE: "进行中",
    GoalStatus.COMPLETED: "已完成",
    GoalStatus.ARCHIVED: "已归档",
}


class GoalSortKey(str, Enum):
    END_DATE = "end_date"
    CREATED_AT = "created_at"
    PROGRESS = "progress"
    GOAL_TYPE = "goal_type"


DEFAULT_GOAL_SORT_DESCENDING: dict[GoalSortKey, bool] = {
    GoalSortKey.END_DATE: False,
    GoalSortKey.CREATED_AT: True,
    GoalSortKey.PROGRESS: True,
    GoalSortKey.GOAL_TYPE: False,
}


@dataclass
class Goal:
    id: int | None
    title: str
    description: str
    goal_type: GoalType
    start_date: date
    end_date: date
    progress: int
    status: GoalStatus
    completion_note: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    archived_at: datetime | None
    category_id: int | None = None
    tag_ids: tuple[int, ...] = ()

    @property
    def is_active(self) -> bool:
        return self.status is GoalStatus.ACTIVE

    @property
    def is_completed(self) -> bool:
        return self.status is GoalStatus.COMPLETED

    @property
    def is_archived(self) -> bool:
        return self.status is GoalStatus.ARCHIVED

    def timeline_text(self, today: date) -> str:
        remaining = (self.end_date - today).days
        if remaining < 0:
            return f"已结束 {abs(remaining)} 天"
        if remaining == 0:
            return "今天结束"
        return f"剩余 {remaining} 天"