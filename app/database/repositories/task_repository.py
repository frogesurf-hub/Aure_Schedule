"""任务表仓储：全部 SQL 集中在此，全部参数化。"""
from __future__ import annotations

from datetime import date, datetime, time

from app.database.connection import Database
from app.models.task import (
    DEFAULT_SORT_DESCENDING,
    Task,
    TaskSortKey,
    TaskStatus,
)

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"

# 键为 (排序字段, 是否降序)。主排序字段随方向翻转；
# 重要程度、id 等次级平局字段保持稳定，不随方向翻转。
_ORDER_BY: dict[tuple[TaskSortKey, bool], str] = {
    (TaskSortKey.DUE_DATE, False): (
        "due_date ASC,"
        " CASE WHEN due_time IS NULL THEN 1 ELSE 0 END ASC,"
        " due_time ASC, importance DESC, id ASC"
    ),
    (TaskSortKey.DUE_DATE, True): (
        "due_date DESC,"
        " CASE WHEN due_time IS NULL THEN 1 ELSE 0 END DESC,"
        " due_time DESC, importance DESC, id ASC"
    ),
    (TaskSortKey.IMPORTANCE, True): "importance DESC, due_date ASC, id ASC",
    (TaskSortKey.IMPORTANCE, False): "importance ASC, due_date ASC, id ASC",
    (TaskSortKey.CREATED_AT, True): "created_at DESC, id DESC",
    (TaskSortKey.CREATED_AT, False): "created_at ASC, id ASC",
}


def _normalize_status(status) -> TaskStatus | None:
    """接受 TaskStatus 枚举或合法字符串；非法值明确报错，绝不静默放行。

    UI 控件（QComboBox userData）会把 str 子类枚举退化成普通字符串，
    因此查询入口必须能安全接受两种形式。
    """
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

_INSERT_SQL = """
INSERT INTO tasks (
    title, description, due_date, due_time, importance,
    status, created_at, updated_at, completed_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_UPDATE_SQL = """
UPDATE tasks SET
    title = ?, description = ?, due_date = ?, due_time = ?, importance = ?,
    status = ?, created_at = ?, updated_at = ?, completed_at = ?
WHERE id = ?
"""


def _dt_to_str(value: datetime | None) -> str | None:
    return value.strftime(_DATETIME_FORMAT) if value is not None else None


def _str_to_dt(value: str | None) -> datetime | None:
    return (
        datetime.strptime(value, _DATETIME_FORMAT) if value is not None else None
    )


def _time_to_str(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


def _str_to_time(value: str | None) -> time | None:
    return time.fromisoformat(value) if value else None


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
    )


class TaskRepository:
    def __init__(self, db: Database):
        self._db = db

    def insert(self, task: Task) -> Task:
        params = (
            task.title,
            task.description,
            task.due_date.isoformat(),
            _time_to_str(task.due_time),
            task.importance,
            task.status.value,
            _dt_to_str(task.created_at),
            _dt_to_str(task.updated_at),
            _dt_to_str(task.completed_at),
        )
        with self._db.transaction() as conn:
            cursor = conn.execute(_INSERT_SQL, params)
            task.id = cursor.lastrowid
        return task

    def update(self, task: Task) -> None:
        params = (
            task.title,
            task.description,
            task.due_date.isoformat(),
            _time_to_str(task.due_time),
            task.importance,
            task.status.value,
            _dt_to_str(task.created_at),
            _dt_to_str(task.updated_at),
            _dt_to_str(task.completed_at),
            task.id,
        )
        with self._db.transaction() as conn:
            conn.execute(_UPDATE_SQL, params)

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
        """descending 为 None 时使用该排序字段的默认方向。"""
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
        """闭区间 [start, end] 内按截止日期升序的未完成任务。"""
        sql = (
            "SELECT * FROM tasks WHERE status = ? AND due_date BETWEEN ? AND ?"
            " ORDER BY " + _ORDER_BY[(TaskSortKey.DUE_DATE, False)]
        )
        rows = self._db.query_all(
            sql, (TaskStatus.PENDING.value, start.isoformat(), end.isoformat())
        )
        return [_row_to_task(row) for row in rows]
