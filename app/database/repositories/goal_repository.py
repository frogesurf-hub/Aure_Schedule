"""目标仓储：参数化 CRUD、筛选、排序与首页概览查询。"""
from __future__ import annotations

from datetime import date, datetime

from app.database.connection import Database
from app.models.goal import (
    DEFAULT_GOAL_SORT_DESCENDING,
    Goal,
    GoalSortKey,
    GoalStatus,
    GoalType,
)

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_TYPE_ORDER = "CASE goal_type WHEN 'year' THEN 1 WHEN 'semester' THEN 2 WHEN 'month' THEN 3 WHEN 'week' THEN 4 END"
_ORDER_BY: dict[tuple[GoalSortKey, bool], str] = {
    (GoalSortKey.END_DATE, False): "end_date ASC, progress ASC, id ASC",
    (GoalSortKey.END_DATE, True): "end_date DESC, progress ASC, id ASC",
    (GoalSortKey.CREATED_AT, False): "created_at ASC, id ASC",
    (GoalSortKey.CREATED_AT, True): "created_at DESC, id DESC",
    (GoalSortKey.PROGRESS, False): "progress ASC, end_date ASC, id ASC",
    (GoalSortKey.PROGRESS, True): "progress DESC, end_date ASC, id ASC",
    (GoalSortKey.GOAL_TYPE, False): f"{_TYPE_ORDER} ASC, end_date ASC, id ASC",
    (GoalSortKey.GOAL_TYPE, True): f"{_TYPE_ORDER} DESC, end_date ASC, id ASC",
}

_INSERT_SQL = """
INSERT INTO goals (
    title, description, goal_type, start_date, end_date, progress, status,
    completion_note, created_at, updated_at, completed_at, archived_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_UPDATE_SQL = """
UPDATE goals SET
    title = ?, description = ?, goal_type = ?, start_date = ?, end_date = ?,
    progress = ?, status = ?, completion_note = ?, created_at = ?,
    updated_at = ?, completed_at = ?, archived_at = ?
WHERE id = ?
"""


def _dt_to_str(value: datetime | None) -> str | None:
    return value.strftime(_DATETIME_FORMAT) if value is not None else None


def _str_to_dt(value: str | None) -> datetime | None:
    return datetime.strptime(value, _DATETIME_FORMAT) if value else None


def _goal_params(goal: Goal) -> tuple:
    return (
        goal.title,
        goal.description,
        goal.goal_type.value,
        goal.start_date.isoformat(),
        goal.end_date.isoformat(),
        goal.progress,
        goal.status.value,
        goal.completion_note,
        _dt_to_str(goal.created_at),
        _dt_to_str(goal.updated_at),
        _dt_to_str(goal.completed_at),
        _dt_to_str(goal.archived_at),
    )


def _row_to_goal(row) -> Goal:
    return Goal(
        id=int(row["id"]),
        title=row["title"],
        description=row["description"],
        goal_type=GoalType(row["goal_type"]),
        start_date=date.fromisoformat(row["start_date"]),
        end_date=date.fromisoformat(row["end_date"]),
        progress=int(row["progress"]),
        status=GoalStatus(row["status"]),
        completion_note=row["completion_note"],
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
        completed_at=_str_to_dt(row["completed_at"]),
        archived_at=_str_to_dt(row["archived_at"]),
    )


def _normalize_type(value) -> GoalType | None:
    if value is None:
        return None
    try:
        return GoalType(value)
    except ValueError:
        raise ValueError(f"非法的目标类型: {value!r}") from None


def _normalize_status(value) -> GoalStatus | None:
    if value is None:
        return None
    try:
        return GoalStatus(value)
    except ValueError:
        raise ValueError(f"非法的目标状态: {value!r}") from None


def _normalize_sort(value) -> GoalSortKey:
    try:
        return GoalSortKey(value)
    except ValueError:
        raise ValueError(f"非法的目标排序方式: {value!r}") from None


class GoalRepository:
    def __init__(self, db: Database):
        self._db = db

    def insert(self, goal: Goal) -> Goal:
        with self._db.transaction() as conn:
            cursor = conn.execute(_INSERT_SQL, _goal_params(goal))
            goal.id = cursor.lastrowid
        return goal

    def update(self, goal: Goal) -> None:
        with self._db.transaction() as conn:
            conn.execute(_UPDATE_SQL, _goal_params(goal) + (goal.id,))

    def delete(self, goal_id: int) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
            return cursor.rowcount > 0

    def get(self, goal_id: int) -> Goal | None:
        row = self._db.query_one("SELECT * FROM goals WHERE id = ?", (goal_id,))
        return _row_to_goal(row) if row is not None else None

    def list_goals(
        self,
        goal_type: GoalType | str | None = None,
        status: GoalStatus | str | None = None,
        sort: GoalSortKey | str = GoalSortKey.END_DATE,
        descending: bool | None = None,
    ) -> list[Goal]:
        goal_type = _normalize_type(goal_type)
        status = _normalize_status(status)
        sort = _normalize_sort(sort)
        if descending is None:
            descending = DEFAULT_GOAL_SORT_DESCENDING[sort]

        clauses: list[str] = []
        params: list[str] = []
        if goal_type is not None:
            clauses.append("goal_type = ?")
            params.append(goal_type.value)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        sql = "SELECT * FROM goals"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY " + _ORDER_BY[(sort, bool(descending))]
        return [
            _row_to_goal(row)
            for row in self._db.query_all(sql, tuple(params))
        ]

    def list_active_overview(self, limit: int = 3) -> list[Goal]:
        rows = self._db.query_all(
            """
            SELECT * FROM goals
            WHERE status = ?
            ORDER BY end_date ASC, progress ASC, id ASC
            LIMIT ?
            """,
            (GoalStatus.ACTIVE.value, max(0, int(limit))),
        )
        return [_row_to_goal(row) for row in rows]