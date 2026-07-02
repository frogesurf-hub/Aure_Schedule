"""任务服务层：输入校验、状态变更规则、首页统计。

UI 只与本层交互，不直接触碰仓储和 SQL。
所有校验失败抛出 TaskValidationError，message 为可直接展示的中文。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from app.database.repositories.task_repository import TaskRepository
from app.models.task import (
    IMPORTANCE_DEFAULT,
    IMPORTANCE_MAX,
    IMPORTANCE_MIN,
    Task,
    TaskSortKey,
    TaskStatus,
)
from app.utils.logger import get_logger

logger = get_logger("services.task_service")

UPCOMING_DAYS = 7


class TaskServiceError(Exception):
    """服务层错误基类，message 为简洁中文。"""


class TaskValidationError(TaskServiceError):
    """输入校验失败。"""


class TaskNotFoundError(TaskServiceError):
    """目标任务不存在。"""

    def __init__(self, message: str = "任务不存在，可能已被删除。"):
        super().__init__(message)


@dataclass
class DashboardSummary:
    today: date
    today_pending: int
    today_completed: int
    upcoming: list[Task] = field(default_factory=list)

    @property
    def today_total(self) -> int:
        return self.today_pending + self.today_completed

    @property
    def progress_percent(self) -> int | None:
        """今日完成进度百分比；今天没有任务时返回 None。"""
        if self.today_total == 0:
            return None
        return round(self.today_completed * 100 / self.today_total)


def _now() -> datetime:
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


class TaskService:
    def __init__(self, repository: TaskRepository):
        self._repo = repository

    # ---------- 增删改 ----------

    def create_task(
        self,
        title,
        due_date,
        description=None,
        due_time=None,
        importance=None,
    ) -> Task:
        now = _now()
        task = Task(
            id=None,
            title=_normalize_title(title),
            description=_normalize_description(description),
            due_date=_normalize_due_date(due_date),
            due_time=_normalize_due_time(due_time),
            importance=_normalize_importance(importance),
            status=TaskStatus.PENDING,
            created_at=now,
            updated_at=now,
            completed_at=None,
        )
        task = self._repo.insert(task)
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
    ) -> Task:
        task = self._must_get(task_id)
        task.title = _normalize_title(title)
        task.description = _normalize_description(description)
        task.due_date = _normalize_due_date(due_date)
        task.due_time = _normalize_due_time(due_time)
        task.importance = _normalize_importance(importance)
        task.updated_at = _now()
        self._repo.update(task)
        logger.info("更新任务 #%s: %s", task.id, task.title)
        return task

    def delete_task(self, task_id: int) -> None:
        if not self._repo.delete(task_id):
            raise TaskNotFoundError()
        logger.info("删除任务 #%s", task_id)

    # ---------- 状态变更 ----------

    def complete_task(self, task_id: int) -> Task:
        task = self._must_get(task_id)
        if task.status is TaskStatus.COMPLETED:
            return task
        now = _now()
        task.status = TaskStatus.COMPLETED
        task.completed_at = now
        task.updated_at = now
        self._repo.update(task)
        logger.info("任务 #%s 标记完成", task.id)
        return task

    def reopen_task(self, task_id: int) -> Task:
        task = self._must_get(task_id)
        if task.status is TaskStatus.PENDING:
            return task
        task.status = TaskStatus.PENDING
        task.completed_at = None
        task.updated_at = _now()
        self._repo.update(task)
        logger.info("任务 #%s 恢复为未完成", task.id)
        return task

    # ---------- 查询 ----------

    def get_task(self, task_id: int) -> Task | None:
        return self._repo.get(task_id)

    def list_tasks(
        self,
        status: TaskStatus | str | None = None,
        sort: TaskSortKey | str = TaskSortKey.DUE_DATE,
        descending: bool | None = None,
    ) -> list[Task]:
        return self._repo.list_tasks(
            status=status, sort=sort, descending=descending
        )

    def get_dashboard_summary(self) -> DashboardSummary:
        """首页总览：今日计数 + 未来 7 天（明天起）未完成任务。"""
        today = date.today()
        return DashboardSummary(
            today=today,
            today_pending=self._repo.count_due_on(today, TaskStatus.PENDING),
            today_completed=self._repo.count_due_on(
                today, TaskStatus.COMPLETED
            ),
            upcoming=self._repo.list_pending_between(
                today + timedelta(days=1), today + timedelta(days=UPCOMING_DAYS)
            ),
        )

    # ---------- 内部 ----------

    def _must_get(self, task_id: int) -> Task:
        task = self._repo.get(task_id)
        if task is None:
            raise TaskNotFoundError()
        return task
