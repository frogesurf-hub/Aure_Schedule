"""目标仓储：参数化 CRUD、筛选、排序与首页概览查询。"""
from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from app.database.connection import Database
from app.models.goal import (
    DEFAULT_GOAL_SORT_DESCENDING,
    Goal,
    GoalSortKey,
    GoalStatus,
    GoalType,
)

if TYPE_CHECKING:
    from app.database.repositories.taxonomy_repository import TaxonomyRepository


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
    completion_note, created_at, updated_at, completed_at, archived_at, category_id
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_UPDATE_SQL = """
UPDATE goals SET
    title = ?, description = ?, goal_type = ?, start_date = ?, end_date = ?,
    progress = ?, status = ?, completion_note = ?, created_at = ?,
    updated_at = ?, completed_at = ?, archived_at = ?, category_id = ?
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
        goal.category_id,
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
        category_id=(
            int(row["category_id"]) if row["category_id"] is not None else None
        ),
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
    def __init__(
        self,
        db: Database,
        taxonomy_repository: "TaxonomyRepository | None" = None,
    ):
        self._db = db
        self._taxonomy_repo = taxonomy_repository

    def _hydrate_goals(self, goals: list[Goal]) -> list[Goal]:
        if self._taxonomy_repo is None or not goals:
            return goals
        tag_map = self._taxonomy_repo.tag_map("goal", [goal.id for goal in goals])
        for goal in goals:
            goal.tag_ids = tuple(tag.id for tag in tag_map.get(goal.id, ()))
        return goals

    def insert(self, goal: Goal, tag_ids=()) -> Goal:
        with self._db.transaction() as conn:
            cursor = conn.execute(_INSERT_SQL, _goal_params(goal))
            goal.id = cursor.lastrowid
            if self._taxonomy_repo is not None:
                self._taxonomy_repo.replace_goal_tags_in_transaction(
                    conn, goal.id, tag_ids, goal.created_at
                )
            elif tag_ids:
                raise ValueError("目标标签仓储尚未配置。")
            goal.tag_ids = tuple(tag_ids)
        return goal

    def update(self, goal: Goal, tag_ids=None) -> None:
        with self._db.transaction() as conn:
            conn.execute(_UPDATE_SQL, _goal_params(goal) + (goal.id,))
            if tag_ids is not None:
                if self._taxonomy_repo is None:
                    raise ValueError("目标标签仓储尚未配置。")
                self._taxonomy_repo.replace_goal_tags_in_transaction(
                    conn, goal.id, tag_ids, goal.updated_at
                )
                goal.tag_ids = tuple(tag_ids)

    def delete(self, goal_id: int) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
            return cursor.rowcount > 0

    def get(self, goal_id: int) -> Goal | None:
        row = self._db.query_one("SELECT * FROM goals WHERE id = ?", (goal_id,))
        return self._hydrate_goals([_row_to_goal(row)])[0] if row is not None else None

    def list_goals(
        self,
        goal_type: GoalType | str | None = None,
        status: GoalStatus | str | None = None,
        sort: GoalSortKey | str = GoalSortKey.END_DATE,
        descending: bool | None = None,
        keyword=None,
        category_filter: int | None = None,
        tag_ids=(),
    ) -> list[Goal]:
        goal_type = _normalize_type(goal_type)
        status = _normalize_status(status)
        sort = _normalize_sort(sort)
        if descending is None:
            descending = DEFAULT_GOAL_SORT_DESCENDING[sort]

        keyword_text = str(keyword).strip() if keyword is not None else ""
        category_id: int | None = None
        uncategorized_only = False
        if category_filter is not None:
            if isinstance(category_filter, bool):
                raise ValueError("分类筛选必须是非负整数。")
            try:
                category_id = int(category_filter)
            except (TypeError, ValueError):
                raise ValueError("分类筛选必须是非负整数。") from None
            if category_id < 0:
                raise ValueError("分类筛选必须是非负整数。")
            uncategorized_only = category_id == 0

        normalized_tag_ids: list[int] = []
        seen_tag_ids: set[int] = set()
        for value in tag_ids or ():
            if isinstance(value, bool):
                raise ValueError("标签筛选必须使用正整数 ID。")
            try:
                tag_id = int(value)
            except (TypeError, ValueError):
                raise ValueError("标签筛选必须使用正整数 ID。") from None
            if tag_id <= 0:
                raise ValueError("标签筛选必须使用正整数 ID。")
            if tag_id not in seen_tag_ids:
                seen_tag_ids.add(tag_id)
                normalized_tag_ids.append(tag_id)

        clauses: list[str] = []
        params: list[object] = []
        if goal_type is not None:
            clauses.append("g.goal_type = ?")
            params.append(goal_type.value)
        if status is not None:
            clauses.append("g.status = ?")
            params.append(status.value)
        if keyword_text:
            escaped = (
                keyword_text.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            pattern = f"%{escaped}%"
            clauses.append(
                "(g.title LIKE ? ESCAPE '\\' COLLATE NOCASE"
                " OR g.description LIKE ? ESCAPE '\\' COLLATE NOCASE"
                " OR EXISTS (SELECT 1 FROM categories AS c"
                " WHERE c.id = g.category_id"
                " AND c.name LIKE ? ESCAPE '\\' COLLATE NOCASE)"
                " OR EXISTS (SELECT 1 FROM goal_tag_links AS gtl"
                " JOIN tags AS t ON t.id = gtl.tag_id"
                " WHERE gtl.goal_id = g.id"
                " AND t.name LIKE ? ESCAPE '\\' COLLATE NOCASE))"
            )
            params.extend((pattern, pattern, pattern, pattern))
        if uncategorized_only:
            clauses.append("g.category_id IS NULL")
        elif category_id is not None:
            clauses.append("g.category_id = ?")
            params.append(category_id)
        if normalized_tag_ids:
            placeholders = ", ".join("?" for _ in normalized_tag_ids)
            clauses.append(
                "EXISTS (SELECT 1 FROM goal_tag_links AS selected_tags"
                " WHERE selected_tags.goal_id = g.id"
                f" AND selected_tags.tag_id IN ({placeholders}))"
            )
            params.extend(normalized_tag_ids)

        sql = "SELECT g.* FROM goals AS g"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY " + _ORDER_BY[(sort, bool(descending))]
        return self._hydrate_goals([
            _row_to_goal(row)
            for row in self._db.query_all(sql, tuple(params))
        ])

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
        return self._hydrate_goals([_row_to_goal(row) for row in rows])
