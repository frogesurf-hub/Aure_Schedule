"""复盘服务（v0.9）：逾期 / 延期视图与任务复盘记录。

复盘只是文字记录：不改任务状态、不自动延期 / 完成 / 归档，
不影响提醒去重；延期与完成继续走既有 TaskService 逻辑。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime

from app.database.repositories.task_reflection_repository import (
    TaskReflectionRepository,
)
from app.database.repositories.task_repository import TaskRepository
from app.models.task import Task, TaskDelayHistory, TaskViewStatus
from app.models.task_reflection import ReflectionType, TaskReflection
from app.services.task_service import TaskService, TaskValidationError
from app.utils.logger import get_logger

logger = get_logger("services.reflection_service")


def _normalize_type(value) -> ReflectionType:
    try:
        return ReflectionType(value)
    except (TypeError, ValueError):
        raise TaskValidationError("复盘类型无效。") from None


class ReflectionService:
    def __init__(
        self,
        task_service: TaskService,
        task_repository: TaskRepository,
        reflection_repository: TaskReflectionRepository,
        clock: Callable[[], datetime] | None = None,
    ):
        self._tasks = task_service
        self._task_repo = task_repository
        self._repo = reflection_repository
        self._clock = clock or task_service.current_time

    def _now(self, now: datetime | None) -> datetime:
        return now if now is not None else self._clock()

    def _must_get_task(self, task_id: int) -> Task:
        task = self._tasks.get_task(task_id)
        if task is None:
            raise TaskValidationError("任务不存在，可能已被删除。")
        return task

    # ---------- 列表视图 ----------

    def list_current_overdue(self, now: datetime | None = None) -> list[Task]:
        """当前全部未完成且已逾期任务：5 星优先，逾期越久越靠前。"""
        now = self._now(now)
        tasks = [
            t for t in self._tasks.list_tasks(
                status=TaskViewStatus.INCOMPLETE, now=now
            )
            if t.is_overdue(now)
        ]
        tasks.sort(
            key=lambda t: (t.importance != 5, t.deadline(), t.id)
        )
        return tasks

    def list_week_overdue_tasks(
        self, week_start: date, week_end: date
    ) -> list[Task]:
        """本周产生逾期事件的任务（复用 task_overdue_events）。"""
        events = self._task_repo.list_overdue_events_detected_between(
            week_start, week_end
        )
        task_ids = list(dict.fromkeys(e.task_id for e in events))
        return [
            task for task in (
                self._task_repo.get(task_id) for task_id in task_ids
            ) if task is not None
        ]

    def list_week_delayed_tasks(
        self, week_start: date, week_end: date
    ) -> list[Task]:
        """本周有延期历史的任务。"""
        history = self._task_repo.list_delay_history_between(
            week_start, week_end
        )
        task_ids = list(dict.fromkeys(e.task_id for e in history))
        return [
            task for task in (
                self._task_repo.get(task_id) for task_id in task_ids
            ) if task is not None
        ]

    def week_delay_history(
        self, week_start: date, week_end: date
    ) -> list[TaskDelayHistory]:
        return self._task_repo.list_delay_history_between(
            week_start, week_end
        )

    def list_tasks_with_reflections(self) -> list[Task]:
        """已有复盘记录的任务（“已有复盘”筛选）。"""
        task_ids = sorted(self._repo.task_ids_with_reflections())
        return [
            task for task in (
                self._task_repo.get(task_id) for task_id in task_ids
            ) if task is not None
        ]

    # ---------- 复盘记录 ----------

    def infer_type(
        self, task: Task, now: datetime | None = None
    ) -> ReflectionType:
        """按任务当前状态推断默认复盘类型（用户不必手动选择）。"""
        now = self._now(now)
        if not task.is_completed and task.is_overdue(now):
            return ReflectionType.OVERDUE
        if task.has_been_delayed:
            return ReflectionType.POSTPONED
        if not task.is_completed:
            return ReflectionType.UNFINISHED
        return ReflectionType.MANUAL

    def save_reflection(
        self,
        task_id: int,
        reflection_type,
        reason_text: str = "",
        lesson_text: str = "",
        next_action_text: str = "",
        week_start: date | None = None,
        week_end: date | None = None,
        now: datetime | None = None,
    ) -> TaskReflection:
        """新建复盘：至少一个字段有内容；不改任务状态。"""
        self._must_get_task(task_id)
        now = self._now(now)
        reflection = TaskReflection(
            id=None,
            task_id=task_id,
            reflection_type=_normalize_type(reflection_type),
            week_start=week_start,
            week_end=week_end,
            reason_text=str(reason_text or "").strip(),
            lesson_text=str(lesson_text or "").strip(),
            next_action_text=str(next_action_text or "").strip(),
        )
        if not reflection.has_content:
            raise TaskValidationError("请至少填写一项复盘内容。")
        saved = self._repo.insert(reflection, now)
        logger.info("任务 #%s 新增复盘记录 #%s", task_id, saved.id)
        return saved

    def update_latest_reflection(
        self,
        task_id: int,
        reason_text: str = "",
        lesson_text: str = "",
        next_action_text: str = "",
        now: datetime | None = None,
    ) -> TaskReflection:
        """编辑最近一条复盘；没有记录时报错（UI 应改走新建）。"""
        self._must_get_task(task_id)
        latest = self._repo.latest_for_task(task_id)
        if latest is None:
            raise TaskValidationError("该任务还没有复盘记录。")
        reason = str(reason_text or "").strip()
        lesson = str(lesson_text or "").strip()
        next_action = str(next_action_text or "").strip()
        if not (reason or lesson or next_action):
            raise TaskValidationError("请至少填写一项复盘内容。")
        self._repo.update_texts(
            latest.id, reason, lesson, next_action, self._now(now)
        )
        return self._repo.get(latest.id)

    def list_reflections(self, task_id: int) -> list[TaskReflection]:
        return self._repo.list_for_task(task_id)

    def latest_reflection(self, task_id: int) -> TaskReflection | None:
        return self._repo.latest_for_task(task_id)

    def reflection_counts(self, task_ids) -> dict[int, int]:
        return self._repo.counts_for_tasks(task_ids)
