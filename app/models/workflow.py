"""Read models for the task dependency workflow canvas."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.models.goal import Goal
from app.models.task import Task
from app.models.task_dependency import TaskDependencySummary


@dataclass(frozen=True)
class WorkflowNodePosition:
    task_id: int
    x: float
    y: float
    updated_at: datetime


@dataclass(frozen=True)
class WorkflowViewState:
    zoom: float = 1.0
    center_x: float = 0.0
    center_y: float = 0.0
    updated_at: datetime | None = None


@dataclass(frozen=True)
class WorkflowTaskInfo:
    task: Task
    category_name: str | None = None
    tag_names: tuple[str, ...] = ()
    goals: tuple[Goal, ...] = ()
    dependency_summary: TaskDependencySummary | None = None

    @property
    def task_id(self) -> int:
        if self.task.id is None:
            raise ValueError("工作流节点必须引用已经保存的任务。")
        return int(self.task.id)

    @property
    def goal_names(self) -> tuple[str, ...]:
        return tuple(goal.title for goal in self.goals)


@dataclass(frozen=True)
class WorkflowSnapshot:
    tasks: tuple[WorkflowTaskInfo, ...] = ()
    edges: tuple[tuple[int, int], ...] = ()
    positions: dict[int, WorkflowNodePosition] = field(default_factory=dict)
    view_state: WorkflowViewState | None = None


@dataclass(frozen=True)
class WorkflowLayoutResult:
    positions: dict[int, tuple[float, float]] = field(default_factory=dict)
    cyclic_task_ids: tuple[int, ...] = ()

