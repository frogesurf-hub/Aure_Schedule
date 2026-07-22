"""任务依赖服务：依赖增删、批量替换、循环防护、等待状态与摘要。

UI 只与本层交互；循环依赖等校验失败抛出 TaskValidationError 子类，
message 为可直接展示的中文。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from app.database.repositories.task_dependency_repository import (
    CYCLE_ERROR_MESSAGE,
    TaskDependencyRepository,
)
from app.database.repositories.task_repository import TaskRepository
from app.models.task import Task, TaskSortKey
from app.models.task_dependency import (
    TaskDependencySummary,
    creates_cycle,
    waiting_hint_text,
)
from app.services.task_service import (
    TaskNotFoundError,
    TaskValidationError,
)
from app.utils.logger import get_logger

logger = get_logger("services.task_dependency_service")


class DependencyCycleError(TaskValidationError):
    """新增或替换依赖会形成循环。"""

    def __init__(self, message: str = CYCLE_ERROR_MESSAGE):
        super().__init__(message)


def _system_now() -> datetime:
    return datetime.now().replace(microsecond=0)


class TaskDependencyService:
    def __init__(
        self,
        repository: TaskDependencyRepository,
        task_repository: TaskRepository,
        clock: Callable[[], datetime] | None = None,
    ):
        self._repo = repository
        self._task_repo = task_repository
        self._clock = clock or _system_now

    def _must_get(self, task_id: int) -> Task:
        task = self._task_repo.get(task_id)
        if task is None:
            raise TaskNotFoundError()
        return task

    @staticmethod
    def _map_error(exc: ValueError) -> TaskValidationError:
        message = str(exc)
        if message == CYCLE_ERROR_MESSAGE:
            return DependencyCycleError()
        return TaskValidationError(message)

    # ---------- 增删与批量替换 ----------

    def add_dependency(
        self, predecessor_id: int, successor_id: int
    ) -> bool:
        """新增前置依赖；重复依赖安全忽略（返回 False）。"""
        self._must_get(predecessor_id)
        self._must_get(successor_id)
        try:
            created = self._repo.add_dependency(
                predecessor_id, successor_id, self._clock()
            )
        except ValueError as exc:
            raise self._map_error(exc) from None
        if created:
            logger.info(
                "新增依赖：任务 #%s → 任务 #%s", predecessor_id, successor_id
            )
        return created

    def remove_dependency(
        self, predecessor_id: int, successor_id: int
    ) -> bool:
        removed = self._repo.remove_dependency(predecessor_id, successor_id)
        if removed:
            logger.info(
                "移除依赖：任务 #%s → 任务 #%s", predecessor_id, successor_id
            )
        return removed

    def replace_predecessors(self, task_id: int, predecessor_ids) -> None:
        """整体替换某任务的前置任务集合（原子）。"""
        self._must_get(task_id)
        try:
            self._repo.replace_predecessors(
                task_id, predecessor_ids, self._clock()
            )
        except ValueError as exc:
            raise self._map_error(exc) from None
        logger.info("更新任务 #%s 的前置任务集合", task_id)

    def would_create_cycle(
        self, predecessor_id: int, successor_id: int
    ) -> bool:
        return creates_cycle(
            self._repo.list_all_edges(), predecessor_id, successor_id
        )

    # ---------- 查询 ----------
    def list_all_edges(self) -> list[tuple[int, int]]:
        return self._repo.list_all_edges()


    def list_predecessors(self, task_id: int) -> list[Task]:
        self._must_get(task_id)
        return self._repo.list_predecessors(task_id)

    def list_successors(self, task_id: int) -> list[Task]:
        self._must_get(task_id)
        return self._repo.list_successors(task_id)

    def list_candidate_predecessors(
        self, exclude_task_id: int | None = None
    ) -> list[Task]:
        """可选为前置的任务：全部任务（含已完成），排除自身，按截止日期升序。"""
        return [
            task
            for task in self._task_repo.list_tasks(sort=TaskSortKey.DUE_DATE)
            if task.id != exclude_task_id
        ]

    def pending_predecessor_count(self, task_id: int) -> int:
        return self._repo.count_pending_predecessors(task_id)

    def get_summary(self, task_id: int) -> TaskDependencySummary:
        return self._repo.get_summaries_for_tasks((task_id,)).get(
            task_id, TaskDependencySummary(task_id=task_id)
        )

    def get_summaries_for_tasks(
        self, task_ids
    ) -> dict[int, TaskDependencySummary]:
        return self._repo.get_summaries_for_tasks(task_ids)

    # ---------- 等待状态 ----------

    def is_waiting(self, task: Task) -> bool:
        """未完成且存在至少一个未完成前置任务。已完成任务永不等待。"""
        if task.is_completed or task.id is None:
            return False
        return self.pending_predecessor_count(task.id) > 0

    def waiting_hint(self, task: Task) -> str | None:
        """返回等待提示文本；无需提示时返回 None。"""
        if task.is_completed or task.id is None:
            return None
        pending = self.pending_predecessor_count(task.id)
        return waiting_hint_text(pending) if pending else None
