"""周总结数据模型（v0.9）。

WeeklyReview 保存用户手写复盘与保存时的统计快照；
WeeklyMetrics 是按周实时计算的统计结果（live metrics），不落库，
仅在保存周总结时序列化为 snapshot_json。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from app.models.goal import Goal
from app.models.task import Task, TaskDelayHistory


@dataclass
class WeeklyReview:
    id: int | None
    week_start: date
    week_end: date
    summary_text: str = ""
    wins_text: str = ""
    problems_text: str = ""
    next_week_text: str = ""
    snapshot_json: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class GoalWeekProgress:
    """某个目标在本周的推进参考信息（只读统计，不改目标）。"""

    goal: Goal
    completed_count: int
    risk_count: int          # 本周延期 / 逾期任务数（去重后）


@dataclass
class WeeklyMetrics:
    """一周的实时统计。列表按各自区块排序，计数与列表一致。"""

    week_start: date
    week_end: date

    # 完成情况（completed_at 在本周内）
    completed_tasks: list[Task] = field(default_factory=list)
    completed_five_star: int = 0
    completed_regular: int = 0
    completed_recurring: int = 0

    # 计划执行（planned_date 在本周内）
    planned_total: int = 0
    planned_completed: int = 0
    planned_pending: int = 0
    planned_recurring: int = 0

    # 截止与逾期
    due_in_week: int = 0
    overdue_new: int = 0          # 本周内检测到逾期事件的任务数
    overdue_resolved: int = 0     # 本周内收口的逾期事件任务数
    current_overdue: int = 0      # 当前仍逾期
    overdue_tasks: list[Task] = field(default_factory=list)
    unfinished_tasks: list[Task] = field(default_factory=list)

    # 延期
    delay_events: int = 0         # 本周延期次数（延期历史条数）
    delayed_task_count: int = 0   # 本周被延期的任务数
    multi_delay_task_count: int = 0
    delayed_tasks: list[Task] = field(default_factory=list)
    week_delays: list[TaskDelayHistory] = field(default_factory=list)
    reflection_count: int = 0     # 本周复盘记录数

    # 周期实例（recurrence_occurrence_date 在本周内）
    recur_total: int = 0
    recur_completed: int = 0
    recur_pending: int = 0
    recur_skipped: int = 0
    recur_override: int = 0

    # 目标推进
    goal_progress: list[GoalWeekProgress] = field(default_factory=list)

    @property
    def completed_total(self) -> int:
        return len(self.completed_tasks)

    @property
    def plan_completion_rate(self) -> int | None:
        if self.planned_total == 0:
            return None
        return round(self.planned_completed * 100 / self.planned_total)

    @property
    def recur_completion_rate(self) -> int | None:
        countable = self.recur_completed + self.recur_pending
        if countable == 0:
            return None
        return round(self.recur_completed * 100 / countable)

    def snapshot(self) -> dict:
        """保存周总结时随记录落库的统计摘要（仅标量，便于历史回看）。"""
        return {
            "week_start": self.week_start.isoformat(),
            "week_end": self.week_end.isoformat(),
            "completed_total": self.completed_total,
            "completed_five_star": self.completed_five_star,
            "completed_regular": self.completed_regular,
            "completed_recurring": self.completed_recurring,
            "planned_total": self.planned_total,
            "planned_completed": self.planned_completed,
            "planned_pending": self.planned_pending,
            "plan_completion_rate": self.plan_completion_rate,
            "due_in_week": self.due_in_week,
            "overdue_new": self.overdue_new,
            "overdue_resolved": self.overdue_resolved,
            "current_overdue": self.current_overdue,
            "delay_events": self.delay_events,
            "delayed_task_count": self.delayed_task_count,
            "recur_total": self.recur_total,
            "recur_completed": self.recur_completed,
            "recur_skipped": self.recur_skipped,
            "recur_override": self.recur_override,
            "recur_completion_rate": self.recur_completion_rate,
        }
