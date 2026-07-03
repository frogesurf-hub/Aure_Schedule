"""任务仓储：集中管理任务、延期历史与逾期事件 SQL。"""
from __future__ import annotations

from datetime import date, datetime, time
from sqlite3 import Connection
from typing import TYPE_CHECKING

from app.database.connection import Database
from app.models.task import (
    DEFAULT_SORT_DESCENDING,
    OverdueResolution,
    Task,
    TaskDelayHistory,
    TaskOverdueEvent,
    TaskSortKey,
    TaskStatus,
)

if TYPE_CHECKING:
    from app.database.repositories.task_dependency_repository import (
        TaskDependencyRepository,
    )
    from app.database.repositories.task_goal_link_repository import (
        TaskGoalLinkRepository,
    )


_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"

_ORDER_BY: dict[tuple[TaskSortKey, bool], str] = {
    (TaskSortKey.DUE_DATE, False): (
        "due_date ASC, CASE WHEN due_time IS NULL THEN 1 ELSE 0 END ASC,"
        " due_time ASC, importance DESC, id ASC"
    ),
    (TaskSortKey.DUE_DATE, True): (
        "due_date DESC, CASE WHEN due_time IS NULL THEN 1 ELSE 0 END DESC,"
        " due_time DESC, importance DESC, id ASC"
    ),
    (TaskSortKey.IMPORTANCE, True): "importance DESC, due_date ASC, id ASC",
    (TaskSortKey.IMPORTANCE, False): "importance ASC, due_date ASC, id ASC",
    (TaskSortKey.CREATED_AT, True): "created_at DESC, id DESC",
    (TaskSortKey.CREATED_AT, False): "created_at ASC, id ASC",
}

_INSERT_SQL = """
INSERT INTO tasks (
    title, description, due_date, due_time, importance,
    status, created_at, updated_at, completed_at,
    original_due_date, original_due_time, delay_count,
    planned_date, planned_time
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_UPDATE_SQL = """
UPDATE tasks SET
    title = ?, description = ?, due_date = ?, due_time = ?, importance = ?,
    status = ?, created_at = ?, updated_at = ?, completed_at = ?,
    original_due_date = ?, original_due_time = ?, delay_count = ?,
    planned_date = ?, planned_time = ?
WHERE id = ?
"""


def _normalize_status(status) -> TaskStatus | None:
    if status is None:
        return None
    try:
        return TaskStatus(status)
    except ValueError:
        raise ValueError(f"非法的任务状态: {status!r}") from None


def _normalize_sort(sort) -> TaskSortKey:
    try:
        return TaskSortKey(sort)
    except ValueError:
        raise ValueError(f"非法的排序方式: {sort!r}") from None


def _dt_to_str(value: datetime | None) -> str | None:
    return value.strftime(_DATETIME_FORMAT) if value is not None else None


def _str_to_dt(value: str | None) -> datetime | None:
    return datetime.strptime(value, _DATETIME_FORMAT) if value else None


def _time_to_str(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


def _str_to_time(value: str | None) -> time | None:
    return time.fromisoformat(value) if value else None


def _task_params(task: Task) -> tuple:
    return (
        task.title,
        task.description,
        task.due_date.isoformat(),
        _time_to_str(task.due_time),
        task.importance,
        task.status.value,
        _dt_to_str(task.created_at),
        _dt_to_str(task.updated_at),
        _dt_to_str(task.completed_at),
        task.original_due_date.isoformat() if task.original_due_date else None,
        _time_to_str(task.original_due_time),
        task.delay_count,
        task.planned_date.isoformat() if task.planned_date else None,
        _time_to_str(task.planned_time),
    )


def _row_to_task(row) -> Task:
    return Task(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        due_date=date.fromisoformat(row["due_date"]),
        due_time=_str_to_time(row["due_time"]),
        importance=int(row["importance"]),
        status=TaskStatus(row["status"]),
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
        completed_at=_str_to_dt(row["completed_at"]),
        original_due_date=(
            date.fromisoformat(row["original_due_date"])
            if row["original_due_date"] else None
        ),
        original_due_time=_str_to_time(row["original_due_time"]),
        delay_count=int(row["delay_count"]),
        planned_date=(
            date.fromisoformat(row["planned_date"])
            if row["planned_date"] else None
        ),
        planned_time=_str_to_time(row["planned_time"]),
    )


def _row_to_delay_history(row) -> TaskDelayHistory:
    return TaskDelayHistory(
        id=int(row["id"]),
        task_id=int(row["task_id"]),
        old_due_date=date.fromisoformat(row["old_due_date"]),
        old_due_time=_str_to_time(row["old_due_time"]),
        new_due_date=date.fromisoformat(row["new_due_date"]),
        new_due_time=_str_to_time(row["new_due_time"]),
        delayed_at=_str_to_dt(row["delayed_at"]),
        delay_reason=row["delay_reason"],
    )


def _row_to_overdue_event(row) -> TaskOverdueEvent:
    resolution = row["resolution_type"]
    return TaskOverdueEvent(
        id=int(row["id"]),
        task_id=int(row["task_id"]),
        due_date_snapshot=date.fromisoformat(row["due_date_snapshot"]),
        due_time_snapshot=_str_to_time(row["due_time_snapshot"]),
        detected_at=_str_to_dt(row["detected_at"]),
        resolved_at=_str_to_dt(row["resolved_at"]),
        resolution_type=(OverdueResolution(resolution) if resolution else None),
        created_at=_str_to_dt(row["created_at"]),
    )


def _insert_overdue_event(
    conn: Connection,
    task_id: int,
    due_date: date,
    due_time: time | None,
    now: datetime,
) -> None:
    timestamp = _dt_to_str(now)
    conn.execute(
        """
        INSERT OR IGNORE INTO task_overdue_events (
            task_id, due_date_snapshot, due_time_snapshot,
            detected_at, resolved_at, resolution_type, created_at
        ) VALUES (?, ?, ?, ?, NULL, NULL, ?)
        """,
        (task_id, due_date.isoformat(), _time_to_str(due_time), timestamp, timestamp),
    )


class TaskRepository:
    def __init__(
        self,
        db: Database,
        link_repository: "TaskGoalLinkRepository | None" = None,
        dependency_repository: "TaskDependencyRepository | None" = None,
    ):
        self._db = db
        self._link_repo = link_repository
        self._dependency_repo = dependency_repository

    def _replace_dependencies_in_transaction(
        self, conn: Connection, task_id: int, predecessor_ids, timestamp: datetime
    ) -> None:
        if self._dependency_repo is None:
            raise ValueError("任务依赖仓储尚未配置。")
        self._dependency_repo.replace_predecessors_in_transaction(
            conn, task_id, predecessor_ids, timestamp
        )

    def insert(self, task: Task, goal_ids=(), predecessor_ids=None) -> Task:
        with self._db.transaction() as conn:
            cursor = conn.execute(_INSERT_SQL, _task_params(task))
            task.id = cursor.lastrowid
            if self._link_repo is not None:
                self._link_repo.replace_for_task_in_transaction(
                    conn, task.id, goal_ids, task.created_at
                )
            elif goal_ids:
                raise ValueError("任务关联仓储尚未配置。")
            if predecessor_ids is not None:
                self._replace_dependencies_in_transaction(
                    conn, task.id, predecessor_ids, task.created_at
                )
        return task

    def update(self, task: Task, goal_ids=None, predecessor_ids=None) -> None:
        with self._db.transaction() as conn:
            conn.execute(_UPDATE_SQL, _task_params(task) + (task.id,))
            if goal_ids is not None:
                if self._link_repo is None:
                    raise ValueError("任务关联仓储尚未配置。")
                self._link_repo.replace_for_task_in_transaction(
                    conn, task.id, goal_ids, task.updated_at
                )
            if predecessor_ids is not None:
                self._replace_dependencies_in_transaction(
                    conn, task.id, predecessor_ids, task.updated_at
                )

    def complete(self, task: Task, now: datetime, was_overdue: bool) -> None:
        """原子更新任务，并收口其尚未解决的逾期事件。"""
        with self._db.transaction() as conn:
            if was_overdue:
                _insert_overdue_event(
                    conn, task.id, task.due_date, task.due_time, now
                )
            conn.execute(_UPDATE_SQL, _task_params(task) + (task.id,))
            conn.execute(
                """
                UPDATE task_overdue_events
                SET resolved_at = ?, resolution_type = ?
                WHERE task_id = ? AND resolved_at IS NULL
                """,
                (_dt_to_str(now), OverdueResolution.COMPLETED.value, task.id),
            )

    def postpone(
        self,
        task: Task,
        old_due_date: date,
        old_due_time: time | None,
        now: datetime,
        was_overdue: bool,
    ) -> None:
        """原子更新截止日期、追加延期历史并收口旧逾期事件。"""
        with self._db.transaction() as conn:
            if was_overdue:
                _insert_overdue_event(
                    conn, task.id, old_due_date, old_due_time, now
                )
            conn.execute(_UPDATE_SQL, _task_params(task) + (task.id,))
            conn.execute(
                """
                INSERT INTO task_delay_history (
                    task_id, old_due_date, old_due_time,
                    new_due_date, new_due_time, delayed_at, delay_reason
                ) VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    task.id,
                    old_due_date.isoformat(),
                    _time_to_str(old_due_time),
                    task.due_date.isoformat(),
                    _time_to_str(task.due_time),
                    _dt_to_str(now),
                ),
            )
            if was_overdue:
                conn.execute(
                    """
                    UPDATE task_overdue_events
                    SET resolved_at = ?, resolution_type = ?
                    WHERE task_id = ? AND due_date_snapshot = ?
                      AND COALESCE(due_time_snapshot, '') = COALESCE(?, '')
                      AND resolved_at IS NULL
                    """,
                    (
                        _dt_to_str(now),
                        OverdueResolution.POSTPONED.value,
                        task.id,
                        old_due_date.isoformat(),
                        _time_to_str(old_due_time),
                    ),
                )

    def ensure_overdue_event(self, task: Task, now: datetime) -> None:
        with self._db.transaction() as conn:
            _insert_overdue_event(
                conn, task.id, task.due_date, task.due_time, now
            )

    def delete(self, task_id: int) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cursor.rowcount > 0

    def get(self, task_id: int) -> Task | None:
        row = self._db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return _row_to_task(row) if row is not None else None

    def list_tasks(
        self,
        status: TaskStatus | str | None = None,
        sort: TaskSortKey | str = TaskSortKey.DUE_DATE,
        descending: bool | None = None,
    ) -> list[Task]:
        status = _normalize_status(status)
        sort = _normalize_sort(sort)
        if descending is None:
            descending = DEFAULT_SORT_DESCENDING[sort]
        sql = "SELECT * FROM tasks"
        params: tuple = ()
        if status is not None:
            sql += " WHERE status = ?"
            params = (status.value,)
        sql += " ORDER BY " + _ORDER_BY[(sort, bool(descending))]
        return [_row_to_task(row) for row in self._db.query_all(sql, params)]

    def count_due_on(self, day: date, status: TaskStatus) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM tasks WHERE due_date = ? AND status = ?",
            (day.isoformat(), status.value),
        )
        return int(row["n"]) if row is not None else 0

    def list_pending_between(self, start: date, end: date) -> list[Task]:
        sql = (
            "SELECT * FROM tasks WHERE status = ? AND due_date BETWEEN ? AND ?"
            " ORDER BY " + _ORDER_BY[(TaskSortKey.DUE_DATE, False)]
        )
        rows = self._db.query_all(
            sql, (TaskStatus.PENDING.value, start.isoformat(), end.isoformat())
        )
        return [_row_to_task(row) for row in rows]

    def list_planned_between(self, start: date, end: date) -> list[Task]:
        """按计划日期范围查询（含已完成）。

        排序即单日面板规则：有计划时间的在前并按时间升序，
        无计划时间的按重要程度降序，最后按 id 稳定排序。
        """
        sql = (
            "SELECT * FROM tasks WHERE planned_date IS NOT NULL"
            " AND planned_date BETWEEN ? AND ?"
            " ORDER BY planned_date ASC,"
            " CASE WHEN planned_time IS NULL THEN 1 ELSE 0 END ASC,"
            " planned_time ASC, importance DESC, id ASC"
        )
        rows = self._db.query_all(sql, (start.isoformat(), end.isoformat()))
        return [_row_to_task(row) for row in rows]

    def list_due_between(self, start: date, end: date) -> list[Task]:
        """按截止日期范围查询（含已完成），排序同“当天截止”区块规则。"""
        sql = (
            "SELECT * FROM tasks WHERE due_date BETWEEN ? AND ?"
            " ORDER BY due_date ASC,"
            " CASE WHEN due_time IS NULL THEN 1 ELSE 0 END ASC,"
            " due_time ASC, importance DESC, id ASC"
        )
        rows = self._db.query_all(sql, (start.isoformat(), end.isoformat()))
        return [_row_to_task(row) for row in rows]

    def list_delay_history(self, task_id: int) -> list[TaskDelayHistory]:
        rows = self._db.query_all(
            """
            SELECT * FROM task_delay_history
            WHERE task_id = ? ORDER BY delayed_at ASC, id ASC
            """,
            (task_id,),
        )
        return [_row_to_delay_history(row) for row in rows]

    def list_overdue_events(self, task_id: int | None = None) -> list[TaskOverdueEvent]:
        sql = "SELECT * FROM task_overdue_events"
        params: tuple = ()
        if task_id is not None:
            sql += " WHERE task_id = ?"
            params = (task_id,)
        sql += " ORDER BY detected_at ASC, id ASC"
        return [_row_to_overdue_event(row) for row in self._db.query_all(sql, params)]