"""任务服务层：校验、派生状态、延期和逾期事件协调。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from app.database.repositories.task_repository import TaskRepository
from app.database.repositories.task_goal_link_repository import (
    TaskGoalLinkRepository,
)
from app.models.goal import Goal
from app.models.task import (
    IMPORTANCE_DEFAULT,
    IMPORTANCE_MAX,
    IMPORTANCE_MIN,
    Task,
    TaskDelayHistory,
    TaskOverdueEvent,
    TaskSortKey,
    TaskStatus,
    TaskViewStatus,
)
from app.utils.logger import get_logger

logger = get_logger("services.task_service")
UPCOMING_DAYS = 7


class TaskServiceError(Exception):
    """服务层错误基类，message 可直接展示给用户。"""


class TaskValidationError(TaskServiceError):
    """输入或业务规则校验失败。"""


class TaskNotFoundError(TaskServiceError):
    def __init__(self, message: str = "任务不存在，可能已被删除。"):
        super().__init__(message)


@dataclass
class DashboardSummary:
    today: date
    today_pending: int
    today_completed: int
    overdue: list[Task] = field(default_factory=list)
    upcoming: list[Task] = field(default_factory=list)
    generated_at: datetime | None = None

    @property
    def today_total(self) -> int:
        return self.today_pending + self.today_completed

    @property
    def progress_percent(self) -> int | None:
        if self.today_total == 0:
            return None
        return round(self.today_completed * 100 / self.today_total)


def _system_now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _normalize_title(value) -> str:
    cleaned = str(value).strip() if value is not None else ""
    if not cleaned:
        raise TaskValidationError("任务标题不能为空。")
    return cleaned


def _normalize_description(value) -> str:
    return str(value).strip() if value is not None else ""


def _normalize_due_date(value) -> date:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise TaskValidationError("截止日期不能为空。")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise TaskValidationError(
                "截止日期无效，请使用 YYYY-MM-DD 格式。"
            ) from None
    raise TaskValidationError("截止日期无效，请使用 YYYY-MM-DD 格式。")


def _normalize_due_time(value) -> time | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if isinstance(value, str):
        try:
            parsed = time.fromisoformat(value.strip())
        except ValueError:
            raise TaskValidationError(
                "截止时间无效，请使用 HH:MM 格式。"
            ) from None
        return parsed.replace(second=0, microsecond=0)
    raise TaskValidationError("截止时间无效，请使用 HH:MM 格式。")


def _normalize_importance(value) -> int:
    if value is None:
        return IMPORTANCE_DEFAULT
    if isinstance(value, bool):
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。") from None
    if not IMPORTANCE_MIN <= number <= IMPORTANCE_MAX:
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。")
    return number


def _normalize_view_filter(value) -> TaskViewStatus | TaskStatus | None:
    if value is None or value == TaskViewStatus.ALL or value == "all":
        return None
    if isinstance(value, TaskStatus):
        return value
    if isinstance(value, TaskViewStatus):
        return value
    if value == TaskStatus.PENDING.value:
        return TaskStatus.PENDING
    if value == TaskStatus.COMPLETED.value:
        return TaskStatus.COMPLETED
    try:
        return TaskViewStatus(value)
    except (TypeError, ValueError):
        raise ValueError(f"非法的任务状态筛选: {value!r}") from None


class TaskService:
    def __init__(
        self,
        repository: TaskRepository,
        clock: Callable[[], datetime] | None = None,
        link_repository: TaskGoalLinkRepository | None = None,
    ):
        self._repo = repository
        self._clock = clock or _system_now
        self._link_repo = link_repository

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = supplied if supplied is not None else self._clock()
        return value.replace(microsecond=0)

    def current_time(self) -> datetime:
        """为 UI 提供与服务层同源的当前时间。"""
        return self._now()

    def _normalize_goal_ids(self, goal_ids, preserve_none: bool = False):
        if goal_ids is None and preserve_none:
            return None
        values = () if goal_ids is None else goal_ids
        if self._link_repo is None:
            values = tuple(values)
            if values:
                raise TaskValidationError("任务关联服务尚未配置。")
            return values
        try:
            return self._link_repo.normalize_goal_ids(values)
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None

    # ---------- 增删改 ----------

    def create_task(
        self,
        title,
        due_date,
        description=None,
        due_time=None,
        importance=None,
        now: datetime | None = None,
        goal_ids=(),
        predecessor_ids=None,
    ) -> Task:
        current = self._now(now)
        task = Task(
            id=None,
            title=_normalize_title(title),
            description=_normalize_description(description),
            due_date=_normalize_due_date(due_date),
            due_time=_normalize_due_time(due_time),
            importance=_normalize_importance(importance),
            status=TaskStatus.PENDING,
            created_at=current,
            updated_at=current,
            completed_at=None,
        )
        try:
            task = self._repo.insert(
                task,
                self._normalize_goal_ids(goal_ids),
                predecessor_ids=predecessor_ids,
            )
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None
        logger.info("创建任务 #%s: %s", task.id, task.title)
        return task

    def update_task(
        self,
        task_id: int,
        title,
        due_date,
        description=None,
        due_time=None,
        importance=None,
        now: datetime | None = None,
        goal_ids=None,
        predecessor_ids=None,
    ) -> Task:
        task = self._must_get(task_id)
        task.title = _normalize_title(title)
        task.description = _normalize_description(description)
        task.due_date = _normalize_due_date(due_date)
        task.due_time = _normalize_due_time(due_time)
        task.importance = _normalize_importance(importance)
        task.updated_at = self._now(now)
        try:
            self._repo.update(
                task,
                self._normalize_goal_ids(goal_ids, preserve_none=True),
                predecessor_ids=predecessor_ids,
            )
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None
        logger.info("更新任务 #%s: %s", task.id, task.title)
        return task

    def delete_task(self, task_id: int) -> None:
        if not self._repo.delete(task_id):
            raise TaskNotFoundError()
        logger.info("删除任务 #%s", task_id)

    # ---------- 状态与延期 ----------

    def complete_task(
        self, task_id: int, now: datetime | None = None
    ) -> Task:
        task = self._must_get(task_id)
        if task.status is TaskStatus.COMPLETED:
            return task
        current = self._now(now)
        was_overdue = task.is_overdue(current)
        task.status = TaskStatus.COMPLETED
        task.completed_at = current
        task.updated_at = current
        self._repo.complete(task, current, was_overdue)
        logger.info("任务 #%s 标记完成", task.id)
        return task

    def reopen_task(
        self, task_id: int, now: datetime | None = None
    ) -> Task:
        task = self._must_get(task_id)
        if task.status is TaskStatus.PENDING:
            return task
        task.status = TaskStatus.PENDING
        task.completed_at = None
        task.updated_at = self._now(now)
        self._repo.update(task)
        logger.info("任务 #%s 恢复为未完成", task.id)
        return task

    def postpone_task(
        self,
        task_id: int,
        new_due_date,
        now: datetime | None = None,
    ) -> Task:
        task = self._must_get(task_id)
        if task.is_completed:
            raise TaskValidationError("已完成任务不能延期。")
        new_date = _normalize_due_date(new_due_date)
        if new_date <= task.due_date:
            raise TaskValidationError("新截止日期必须晚于当前截止日期。")

        current = self._now(now)
        old_date, old_time = task.due_date, task.due_time
        was_overdue = task.is_overdue(current)
        if task.delay_count == 0:
            # original_due_time 允许为 NULL；delay_count 区分“原本无时间”与未初始化。
            task.original_due_date = old_date
            task.original_due_time = old_time
        task.due_date = new_date
        task.delay_count += 1
        task.updated_at = current
        self._repo.postpone(task, old_date, old_time, current, was_overdue)
        logger.info(
            "任务 #%s 延期：%s -> %s（第 %s 次）",
            task.id,
            old_date,
            new_date,
            task.delay_count,
        )
        return task

    # ---------- 查询与逾期协调 ----------

    def get_task(self, task_id: int) -> Task | None:
        return self._repo.get(task_id)

    def get_delay_history(self, task_id: int) -> list[TaskDelayHistory]:
        self._must_get(task_id)
        return self._repo.list_delay_history(task_id)

    def list_linkable_goals(self) -> list[Goal]:
        """返回全部目标，包括已完成和已归档目标。"""
        if self._link_repo is None:
            return []
        return self._link_repo.list_all_goals()

    def get_linked_goals(self, task_id: int) -> list[Goal]:
        self._must_get(task_id)
        if self._link_repo is None:
            return []
        return self._link_repo.list_goals_for_task(task_id)

    def get_linked_goals_for_tasks(
        self, task_ids
    ) -> dict[int, list[Goal]]:
        ids = tuple(int(task_id) for task_id in task_ids)
        if self._link_repo is None:
            return {task_id: [] for task_id in ids}
        return self._link_repo.list_goals_for_tasks(ids)

    def replace_task_goals(self, task_id: int, goal_ids) -> None:
        self._must_get(task_id)
        if self._link_repo is None:
            raise TaskServiceError("任务关联服务尚未配置。")
        try:
            self._link_repo.replace_for_task(
                task_id, self._normalize_goal_ids(goal_ids)
            )
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None

    def get_overdue_events(
        self, task_id: int | None = None
    ) -> list[TaskOverdueEvent]:
        if task_id is not None:
            self._must_get(task_id)
        return self._repo.list_overdue_events(task_id)

    def reconcile_overdue_events(
        self, now: datetime | None = None
    ) -> int:
        """为当前逾期任务补齐事件；唯一索引保证重复刷新不重复插入。"""
        current = self._now(now)
        created_or_existing = 0
        for task in self._repo.list_tasks(status=TaskStatus.PENDING):
            if task.is_overdue(current):
                self._repo.ensure_overdue_event(task, current)
                created_or_existing += 1
        return created_or_existing

    def list_tasks(
        self,
        status: TaskStatus | TaskViewStatus | str | None = None,
        sort: TaskSortKey | str = TaskSortKey.DUE_DATE,
        descending: bool | None = None,
        now: datetime | None = None,
    ) -> list[Task]:
        current = self._now(now)
        self.reconcile_overdue_events(current)
        selected = _normalize_view_filter(status)

        if selected in (TaskStatus.PENDING, TaskViewStatus.INCOMPLETE):
            return self._repo.list_tasks(
                status=TaskStatus.PENDING, sort=sort, descending=descending
            )
        if selected in (TaskStatus.COMPLETED, TaskViewStatus.COMPLETED):
            return self._repo.list_tasks(
                status=TaskStatus.COMPLETED, sort=sort, descending=descending
            )

        tasks = self._repo.list_tasks(sort=sort, descending=descending)
        if selected is TaskViewStatus.DELAYED:
            return [
                task for task in tasks
                if task.view_status(current) is TaskViewStatus.DELAYED
            ]
        if selected is TaskViewStatus.OVERDUE:
            return [
                task for task in tasks
                if task.view_status(current) is TaskViewStatus.OVERDUE
            ]
        return tasks

    def get_dashboard_summary(
        self, now: datetime | None = None
    ) -> DashboardSummary:
        current = self._now(now)
        today = current.date()
        self.reconcile_overdue_events(current)
        pending = self._repo.list_tasks(status=TaskStatus.PENDING)
        overdue = [task for task in pending if task.is_overdue(current)]
        upcoming = [
            task for task in self._repo.list_pending_between(
                today + timedelta(days=1),
                today + timedelta(days=UPCOMING_DAYS),
            )
            if not task.is_overdue(current)
        ]
        return DashboardSummary(
            today=today,
            today_pending=self._repo.count_due_on(today, TaskStatus.PENDING),
            today_completed=self._repo.count_due_on(today, TaskStatus.COMPLETED),
            overdue=overdue,
            upcoming=upcoming,
            generated_at=current,
        )

    def _must_get(self, task_id: int) -> Task:
        task = self._repo.get(task_id)
        if task is None:
            raise TaskNotFoundError()
        return task