"""任务与目标关联的轻量数据模型。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class TaskGoalLink:
    task_id: int
    goal_id: int
    created_at: datetime


@dataclass(frozen=True)
class GoalTaskStats:
    """互斥的关联任务统计：完成 > 逾期 > 延期 > 普通未完成。"""

    goal_id: int
    total: int = 0
    completed: int = 0
    overdue: int = 0
    delayed: int = 0
    pending: int = 0

    @property
    def categorized_total(self) -> int:
        return self.completed + self.overdue + self.delayed + self.pending
