"""Shared category and tag models for tasks, goals, and recurrence rules."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

UNCATEGORIZED_LABEL = "未分类"


@dataclass(frozen=True)
class Category:
    id: int
    name: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Tag:
    id: int
    name: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class TaxonomyUsage:
    """Number of entities currently using one category or tag."""

    task_count: int = 0
    goal_count: int = 0
    recurrence_rule_count: int = 0

    @property
    def tasks(self) -> int:
        return self.task_count

    @property
    def goals(self) -> int:
        return self.goal_count

    @property
    def recurrence_rules(self) -> int:
        return self.recurrence_rule_count

    @property
    def total_count(self) -> int:
        return self.task_count + self.goal_count + self.recurrence_rule_count
