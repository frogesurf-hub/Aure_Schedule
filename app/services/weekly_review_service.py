"""周总结服务（v0.9）：周范围、实时统计、周记录读写。

统计只读现有任务 / 延期 / 逾期 / 周期 / 目标数据，绝不为统计修改任务；
可注入 clock，默认与 TaskService 同源。
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime

from app.database.repositories.recurrence_repository import (
    RecurrenceRuleRepository,
)
from app.database.repositories.task_reflection_repository import (
    TaskReflectionRepository,
)
from app.database.repositories.task_repository import TaskRepository
from app.database.repositories.weekly_review_repository import (
    WeeklyReviewRepository,
)
from app.models.task import Task, TaskViewStatus
from app.models.weekly_review import (
    GoalWeekProgress,
    WeeklyMetrics,
    WeeklyReview,
)
from app.services.task_service import TaskService
from app.utils.dates import shift_week, week_bounds
from app.utils.logger import get_logger

logger = get_logger("services.weekly_review_service")


class WeeklyReviewService:
    def __init__(
        self,
        task_service: TaskService,
        task_repository: TaskRepository,
        recurrence_repository: RecurrenceRuleRepository | None = None,
        review_repository: WeeklyReviewRepository | None = None,
        reflection_repository: TaskReflectionRepository | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self._tasks = task_service
        self._task_repo = task_repository
        self._recurrence_repo = recurrence_repository
        self._reviews = review_repository
        self._reflections = reflection_repository
        self._clock = clock or task_service.current_time

    def _now(self, now: datetime | None) -> datetime:
        return now if now is not None else self._clock()

    # ---------- 周导航 ----------

    def current_week(self, now: datetime | None = None) -> tuple[date, date]:
        return week_bounds(self._now(now).date())

    @staticmethod
    def shift_week(week_start: date, delta: int) -> tuple[date, date]:
        return shift_week(week_start, delta)

    # ---------- 实时统计 ----------

    def compute_metrics(
        self, week_start: date, now: datetime | None = None
    ) -> WeeklyMetrics:
        now = self._now(now)
        start, end = week_bounds(week_start)
        metrics = WeeklyMetrics(week_start=start, week_end=end)

        # 完成情况：completed_at 在本周内（数据库始终写入 completed_at）
        completed = self._task_repo.list_completed_between(start, end)
        metrics.completed_tasks = completed
        metrics.completed_five_star = sum(
            1 for t in completed if t.importance == 5
        )
        metrics.completed_recurring = sum(
            1 for t in completed if t.is_recurrence_instance
        )
        metrics.completed_regular = (
            len(completed) - metrics.completed_recurring
        )

        # 计划执行：planned_date 在本周内（含已完成；计划不参与逾期判定）
        planned = self._task_repo.list_planned_between(start, end)
        metrics.planned_total = len(planned)
        metrics.planned_completed = sum(1 for t in planned if t.is_completed)
        metrics.planned_pending = (
            metrics.planned_total - metrics.planned_completed
        )
        metrics.planned_recurring = sum(
            1 for t in planned if t.is_recurrence_instance
        )
        metrics.unfinished_tasks = [t for t in planned if not t.is_completed]

        # 截止与逾期：复用 task_overdue_events 与现有 is_overdue 派生
        metrics.due_in_week = len(self._task_repo.list_due_between(start, end))
        detected = self._task_repo.list_overdue_events_detected_between(
            start, end
        )
        metrics.overdue_new = len({e.task_id for e in detected})
        resolved = self._task_repo.list_overdue_events_resolved_between(
            start, end
        )
        metrics.overdue_resolved = len({e.task_id for e in resolved})
        overdue_tasks = [
            t for t in self._tasks.list_tasks(
                status=TaskViewStatus.INCOMPLETE, now=now
            )
            if t.is_overdue(now)
        ]
        overdue_tasks.sort(key=lambda t: (t.deadline(), -t.importance, t.id))
        metrics.overdue_tasks = overdue_tasks
        metrics.current_overdue = len(overdue_tasks)

        # 延期：只用本周 task_delay_history，不用 delay_count 反推
        week_delays = self._task_repo.list_delay_history_between(start, end)
        metrics.week_delays = week_delays
        metrics.delay_events = len(week_delays)
        delayed_ids = list(dict.fromkeys(e.task_id for e in week_delays))
        metrics.delayed_task_count = len(delayed_ids)
        delayed_tasks = [
            task for task in (
                self._task_repo.get(task_id) for task_id in delayed_ids
            ) if task is not None
        ]
        metrics.delayed_tasks = delayed_tasks
        metrics.multi_delay_task_count = sum(
            1 for t in delayed_tasks if t.delay_count >= 2
        )
        if self._reflections is not None:
            metrics.reflection_count = len(
                self._reflections.list_between(start, end)
            )

        # 周期实例：按发生日期统计；跳过数来自 recurrence_exceptions
        instances = self._task_repo.list_recurrence_instances_between(
            start, end
        )
        metrics.recur_total = len(instances)
        metrics.recur_completed = sum(1 for t in instances if t.is_completed)
        metrics.recur_pending = metrics.recur_total - metrics.recur_completed
        metrics.recur_override = sum(
            1 for t in instances if t.is_recurrence_override
        )
        if self._recurrence_repo is not None:
            metrics.recur_skipped = self._recurrence_repo.count_skips_between(
                start, end
            )

        metrics.goal_progress = self._goal_progress(
            completed, delayed_tasks, detected
        )
        return metrics

    def _goal_progress(
        self, completed, delayed_tasks, detected_events
    ) -> list[GoalWeekProgress]:
        """目标推进参考：本周完成 / 风险（延期或新逾期）任务按目标聚合。"""
        risk_ids = {t.id for t in delayed_tasks} | {
            e.task_id for e in detected_events
        }
        all_ids = [t.id for t in completed] + list(risk_ids)
        if not all_ids:
            return []
        goal_map = self._tasks.get_linked_goals_for_tasks(all_ids)
        completed_ids = {t.id for t in completed}
        by_goal: dict[int, dict] = {}
        for task_id, goals in goal_map.items():
            for goal in goals:
                entry = by_goal.setdefault(
                    goal.id, {"goal": goal, "completed": set(), "risk": set()}
                )
                if task_id in completed_ids:
                    entry["completed"].add(task_id)
                if task_id in risk_ids:
                    entry["risk"].add(task_id)
        rows = [
            GoalWeekProgress(
                goal=entry["goal"],
                completed_count=len(entry["completed"]),
                risk_count=len(entry["risk"]),
            )
            for entry in by_goal.values()
        ]
        rows.sort(key=lambda r: (-r.completed_count, r.goal.id))
        return rows

    def quick_week_stats(
        self, now: datetime | None = None
    ) -> tuple[int, int, int]:
        """首页轻量联动：本周完成数、本周延期次数、当前逾期数。"""
        now = self._now(now)
        start, end = week_bounds(now.date())
        completed = len(self._task_repo.list_completed_between(start, end))
        delays = len(self._task_repo.list_delay_history_between(start, end))
        overdue = sum(
            1 for t in self._tasks.list_tasks(
                status=TaskViewStatus.INCOMPLETE, now=now
            ) if t.is_overdue(now)
        )
        return completed, delays, overdue

    # ---------- 周记录读写 ----------

    def get_review(
        self, week_start: date, week_end: date
    ) -> WeeklyReview | None:
        if self._reviews is None:
            return None
        return self._reviews.get_by_week(week_start, week_end)

    def save_review(
        self,
        week_start: date,
        week_end: date,
        summary_text: str = "",
        wins_text: str = "",
        problems_text: str = "",
        next_week_text: str = "",
        metrics: WeeklyMetrics | None = None,
        now: datetime | None = None,
    ) -> WeeklyReview:
        """保存 / 更新同一周记录；快照随保存动作写入，不覆盖用户文本。"""
        if self._reviews is None:
            raise RuntimeError("周总结仓储尚未配置。")
        now = self._now(now)
        if metrics is None:
            metrics = self.compute_metrics(week_start, now)
        review = WeeklyReview(
            id=None,
            week_start=week_start,
            week_end=week_end,
            summary_text=str(summary_text or "").strip(),
            wins_text=str(wins_text or "").strip(),
            problems_text=str(problems_text or "").strip(),
            next_week_text=str(next_week_text or "").strip(),
            snapshot_json=json.dumps(metrics.snapshot(), ensure_ascii=False),
        )
        saved = self._reviews.save(review, now)
        logger.info(
            "保存周总结 %s ~ %s（#%s）",
            week_start, week_end, saved.id,
        )
        return saved
