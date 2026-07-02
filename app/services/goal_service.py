"""目标业务规则：校验、手动进度和显式状态转换。"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime

from app.database.repositories.goal_repository import GoalRepository
from app.database.repositories.task_goal_link_repository import (
    TaskGoalLinkRepository,
)
from app.models.goal import Goal, GoalSortKey, GoalStatus, GoalType
from app.models.task import Task, TaskViewStatus
from app.models.task_goal_link import GoalTaskStats
from app.utils.logger import get_logger

logger = get_logger("services.goal_service")


class GoalServiceError(Exception):
    """目标服务错误基类，message 可直接展示。"""


class GoalValidationError(GoalServiceError):
    pass


class GoalNotFoundError(GoalServiceError):
    def __init__(self, message: str = "目标不存在，可能已被删除。"):
        super().__init__(message)


def _system_now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _normalize_title(value) -> str:
    title = str(value).strip() if value is not None else ""
    if not title:
        raise GoalValidationError("目标标题不能为空。")
    return title


def _normalize_text(value) -> str:
    return str(value).strip() if value is not None else ""


def _normalize_date(value, field_name: str) -> date:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise GoalValidationError(f"{field_name}不能为空。")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise GoalValidationError(f"{field_name}无效，请使用 YYYY-MM-DD 格式。")


def _normalize_progress(value) -> int:
    if isinstance(value, bool):
        raise GoalValidationError("目标进度必须是 0 到 100 的整数。")
    if isinstance(value, float) and not value.is_integer():
        raise GoalValidationError("目标进度必须是 0 到 100 的整数。")
    try:
        progress = int(value)
    except (TypeError, ValueError):
        raise GoalValidationError("目标进度必须是 0 到 100 的整数。") from None
    if not 0 <= progress <= 100:
        raise GoalValidationError("目标进度必须在 0 到 100 之间。")
    return progress


def _normalize_type(value) -> GoalType:
    try:
        return GoalType(value)
    except (TypeError, ValueError):
        raise GoalValidationError("请选择有效的目标类型。") from None


def _validated_fields(title, description, goal_type, start_date, end_date, progress, completion_note):
    start = _normalize_date(start_date, "开始日期")
    end = _normalize_date(end_date, "结束日期")
    if start > end:
        raise GoalValidationError("开始日期不能晚于结束日期。")
    return {
        "title": _normalize_title(title),
        "description": _normalize_text(description),
        "goal_type": _normalize_type(goal_type),
        "start_date": start,
        "end_date": end,
        "progress": _normalize_progress(progress),
        "completion_note": _normalize_text(completion_note),
    }


class GoalService:
    def __init__(
        self,
        repository: GoalRepository,
        clock: Callable[[], datetime] | None = None,
        link_repository: TaskGoalLinkRepository | None = None,
    ):
        self._repo = repository
        self._clock = clock or _system_now
        self._link_repo = link_repository

    def _now(self, supplied: datetime | None = None) -> datetime:
        return (supplied or self._clock()).replace(microsecond=0)

    def current_time(self) -> datetime:
        return self._now()

    def create_goal(
        self,
        title,
        goal_type,
        start_date,
        end_date,
        description=None,
        progress=0,
        completion_note=None,
        now: datetime | None = None,
    ) -> Goal:
        fields = _validated_fields(
            title, description, goal_type, start_date, end_date,
            progress, completion_note,
        )
        current = self._now(now)
        goal = Goal(
            id=None,
            **fields,
            status=GoalStatus.ACTIVE,
            created_at=current,
            updated_at=current,
            completed_at=None,
            archived_at=None,
        )
        self._repo.insert(goal)
        logger.info("创建目标 #%s: %s", goal.id, goal.title)
        return goal

    def update_goal(
        self,
        goal_id: int,
        title,
        goal_type,
        start_date,
        end_date,
        description=None,
        progress=0,
        completion_note=None,
        now: datetime | None = None,
    ) -> Goal:
        goal = self._must_get(goal_id)
        fields = _validated_fields(
            title, description, goal_type, start_date, end_date,
            progress, completion_note,
        )
        for name, value in fields.items():
            setattr(goal, name, value)
        goal.updated_at = self._now(now)
        self._repo.update(goal)
        logger.info("更新目标 #%s: %s", goal.id, goal.title)
        return goal

    def complete_goal(
        self, goal_id: int, now: datetime | None = None
    ) -> Goal:
        goal = self._must_get(goal_id)
        if goal.is_archived:
            raise GoalValidationError("已归档目标不能直接标记完成，请先恢复归档。")
        if goal.is_completed:
            return goal
        current = self._now(now)
        goal.status = GoalStatus.COMPLETED
        goal.progress = 100
        goal.completed_at = current
        goal.updated_at = current
        self._repo.update(goal)
        return goal

    def reopen_goal(
        self, goal_id: int, now: datetime | None = None
    ) -> Goal:
        goal = self._must_get(goal_id)
        if goal.is_archived:
            raise GoalValidationError("请使用“恢复归档”操作。")
        if goal.is_active:
            return goal
        current = self._now(now)
        goal.status = GoalStatus.ACTIVE
        goal.completed_at = None
        goal.updated_at = current
        self._repo.update(goal)
        return goal

    def archive_goal(
        self, goal_id: int, now: datetime | None = None
    ) -> Goal:
        goal = self._must_get(goal_id)
        if goal.is_archived:
            return goal
        current = self._now(now)
        goal.status = GoalStatus.ARCHIVED
        goal.archived_at = current
        goal.updated_at = current
        self._repo.update(goal)
        return goal

    def restore_archived_goal(
        self, goal_id: int, now: datetime | None = None
    ) -> Goal:
        goal = self._must_get(goal_id)
        if not goal.is_archived:
            raise GoalValidationError("该目标当前未归档。")
        current = self._now(now)
        goal.status = GoalStatus.ACTIVE
        goal.archived_at = None
        goal.completed_at = None
        goal.updated_at = current
        self._repo.update(goal)
        return goal

    def delete_goal(self, goal_id: int) -> None:
        if not self._repo.delete(goal_id):
            raise GoalNotFoundError()
        logger.info("删除目标 #%s", goal_id)

    def get_goal(self, goal_id: int) -> Goal | None:
        return self._repo.get(goal_id)

    def get_linked_tasks(self, goal_id: int) -> list[Task]:
        self._must_get(goal_id)
        if self._link_repo is None:
            return []
        return self._link_repo.list_tasks_for_goal(goal_id)

    def get_task_stats(
        self, goal_id: int, now: datetime | None = None
    ) -> GoalTaskStats:
        self._must_get(goal_id)
        tasks = (
            self._link_repo.list_tasks_for_goal(goal_id)
            if self._link_repo is not None else []
        )
        return self._build_task_stats(goal_id, tasks, self._now(now))

    def get_task_stats_for_goals(
        self, goal_ids, now: datetime | None = None
    ) -> dict[int, GoalTaskStats]:
        ids = tuple(dict.fromkeys(int(goal_id) for goal_id in goal_ids))
        task_map = (
            self._link_repo.list_tasks_for_goals(ids)
            if self._link_repo is not None else {goal_id: [] for goal_id in ids}
        )
        current = self._now(now)
        return {
            goal_id: self._build_task_stats(
                goal_id, task_map.get(goal_id, []), current
            )
            for goal_id in ids
        }

    @staticmethod
    def _build_task_stats(
        goal_id: int, tasks: list[Task], now: datetime
    ) -> GoalTaskStats:
        counts = {
            TaskViewStatus.COMPLETED: 0,
            TaskViewStatus.OVERDUE: 0,
            TaskViewStatus.DELAYED: 0,
            TaskViewStatus.INCOMPLETE: 0,
        }
        for task in tasks:
            counts[task.view_status(now)] += 1
        return GoalTaskStats(
            goal_id=goal_id,
            total=len(tasks),
            completed=counts[TaskViewStatus.COMPLETED],
            overdue=counts[TaskViewStatus.OVERDUE],
            delayed=counts[TaskViewStatus.DELAYED],
            pending=counts[TaskViewStatus.INCOMPLETE],
        )

    def list_goals(
        self,
        goal_type: GoalType | str | None = None,
        status: GoalStatus | str | None = None,
        sort: GoalSortKey | str = GoalSortKey.END_DATE,
        descending: bool | None = None,
    ) -> list[Goal]:
        return self._repo.list_goals(goal_type, status, sort, descending)

    def get_active_overview(self, limit: int = 3) -> list[Goal]:
        return self._repo.list_active_overview(limit)

    def _must_get(self, goal_id: int) -> Goal:
        goal = self._repo.get(goal_id)
        if goal is None:
            raise GoalNotFoundError()
        return goal