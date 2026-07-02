"""任务—目标关联仓储：原子关系更新、批量摘要与关联任务查询。"""
from __future__ import annotations

from datetime import datetime
from sqlite3 import Connection

from app.database.connection import Database
from app.database.repositories.goal_repository import _row_to_goal
from app.database.repositories.task_repository import _row_to_task
from app.models.goal import Goal
from app.models.task import Task

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _unique_ids(values) -> tuple[int, ...]:
    if values is None:
        return ()
    result: list[int] = []
    seen: set[int] = set()
    for value in values:
        if isinstance(value, bool):
            raise ValueError("目标 ID 必须是正整数。")
        try:
            goal_id = int(value)
        except (TypeError, ValueError):
            raise ValueError("目标 ID 必须是正整数。") from None
        if goal_id <= 0:
            raise ValueError("目标 ID 必须是正整数。")
        if goal_id not in seen:
            seen.add(goal_id)
            result.append(goal_id)
    return tuple(result)


class TaskGoalLinkRepository:
    def __init__(self, db: Database):
        self._db = db

    def normalize_goal_ids(self, goal_ids) -> tuple[int, ...]:
        return _unique_ids(goal_ids)

    def replace_for_task_in_transaction(
        self,
        conn: Connection,
        task_id: int,
        goal_ids,
        created_at: datetime,
    ) -> None:
        """在调用方事务内差量替换关联，未变化关联保留原 created_at。"""
        requested = self.normalize_goal_ids(goal_ids)
        if requested:
            placeholders = ",".join("?" for _ in requested)
            rows = conn.execute(
                f"SELECT id FROM goals WHERE id IN ({placeholders})", requested
            ).fetchall()
            existing_goals = {int(row[0]) for row in rows}
            if set(requested) - existing_goals:
                raise ValueError("所选目标不存在，可能已被删除。")

        current = {
            int(row[0])
            for row in conn.execute(
                "SELECT goal_id FROM task_goal_links WHERE task_id = ?", (task_id,)
            ).fetchall()
        }
        requested_set = set(requested)
        removed = current - requested_set
        added = requested_set - current
        if removed:
            placeholders = ",".join("?" for _ in removed)
            conn.execute(
                f"DELETE FROM task_goal_links WHERE task_id = ? "
                f"AND goal_id IN ({placeholders})",
                (task_id, *sorted(removed)),
            )
        timestamp = created_at.strftime(_DATETIME_FORMAT)
        conn.executemany(
            "INSERT INTO task_goal_links (task_id, goal_id, created_at) "
            "VALUES (?, ?, ?)",
            [(task_id, goal_id, timestamp) for goal_id in sorted(added)],
        )

    def replace_for_task(
        self, task_id: int, goal_ids, created_at: datetime | None = None
    ) -> None:
        with self._db.transaction() as conn:
            self.replace_for_task_in_transaction(
                conn, task_id, goal_ids, created_at or datetime.now()
            )

    def list_all_goals(self) -> list[Goal]:
        rows = self._db.query_all(
            """
            SELECT * FROM goals
            ORDER BY CASE status WHEN 'active' THEN 1 WHEN 'completed' THEN 2 ELSE 3 END,
                     CASE goal_type WHEN 'year' THEN 1 WHEN 'semester' THEN 2
                                    WHEN 'month' THEN 3 ELSE 4 END,
                     end_date ASC, id ASC
            """
        )
        return [_row_to_goal(row) for row in rows]

    def list_goals_for_task(self, task_id: int) -> list[Goal]:
        rows = self._db.query_all(
            """
            SELECT g.* FROM goals AS g
            JOIN task_goal_links AS l ON l.goal_id = g.id
            WHERE l.task_id = ?
            ORDER BY CASE g.goal_type WHEN 'year' THEN 1 WHEN 'semester' THEN 2
                                      WHEN 'month' THEN 3 ELSE 4 END,
                     g.end_date ASC, g.id ASC
            """,
            (task_id,),
        )
        return [_row_to_goal(row) for row in rows]

    def list_goals_for_tasks(self, task_ids) -> dict[int, list[Goal]]:
        ids = tuple(dict.fromkeys(int(value) for value in task_ids))
        result = {task_id: [] for task_id in ids}
        if not ids:
            return result
        placeholders = ",".join("?" for _ in ids)
        rows = self._db.query_all(
            f"""
            SELECT l.task_id AS linked_task_id, g.* FROM task_goal_links AS l
            JOIN goals AS g ON g.id = l.goal_id
            WHERE l.task_id IN ({placeholders})
            ORDER BY l.task_id ASC,
                     CASE g.goal_type WHEN 'year' THEN 1 WHEN 'semester' THEN 2
                                      WHEN 'month' THEN 3 ELSE 4 END,
                     g.end_date ASC, g.id ASC
            """,
            ids,
        )
        for row in rows:
            result[int(row["linked_task_id"])].append(_row_to_goal(row))
        return result

    def list_tasks_for_goal(self, goal_id: int) -> list[Task]:
        rows = self._db.query_all(
            """
            SELECT t.* FROM tasks AS t
            JOIN task_goal_links AS l ON l.task_id = t.id
            WHERE l.goal_id = ?
            ORDER BY t.due_date ASC,
                     CASE WHEN t.due_time IS NULL THEN 1 ELSE 0 END ASC,
                     t.due_time ASC, t.id ASC
            """,
            (goal_id,),
        )
        return [_row_to_task(row) for row in rows]

    def list_tasks_for_goals(self, goal_ids) -> dict[int, list[Task]]:
        ids = tuple(dict.fromkeys(int(value) for value in goal_ids))
        result = {goal_id: [] for goal_id in ids}
        if not ids:
            return result
        placeholders = ",".join("?" for _ in ids)
        rows = self._db.query_all(
            f"""
            SELECT l.goal_id AS linked_goal_id, t.* FROM task_goal_links AS l
            JOIN tasks AS t ON t.id = l.task_id
            WHERE l.goal_id IN ({placeholders})
            ORDER BY l.goal_id ASC, t.due_date ASC,
                     CASE WHEN t.due_time IS NULL THEN 1 ELSE 0 END ASC,
                     t.due_time ASC, t.id ASC
            """,
            ids,
        )
        for row in rows:
            result[int(row["linked_goal_id"])].append(_row_to_task(row))
        return result
