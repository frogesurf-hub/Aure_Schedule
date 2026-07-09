"""任务复盘仓储（v0.9）：task_reflections 表的读写。

复盘记录只是文字：不动任务本体，删除任务时经外键级联清理。
"""
from __future__ import annotations

from datetime import date, datetime

from app.database.connection import Database
from app.models.task_reflection import ReflectionType, TaskReflection

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _dt_to_str(value: datetime | None) -> str | None:
    return value.strftime(_DATETIME_FORMAT) if value is not None else None


def _str_to_dt(value: str | None) -> datetime | None:
    return datetime.strptime(value, _DATETIME_FORMAT) if value else None


def _row_to_reflection(row) -> TaskReflection:
    return TaskReflection(
        id=int(row["id"]),
        task_id=int(row["task_id"]),
        reflection_type=ReflectionType(row["reflection_type"]),
        week_start=(
            date.fromisoformat(row["week_start"]) if row["week_start"] else None
        ),
        week_end=(
            date.fromisoformat(row["week_end"]) if row["week_end"] else None
        ),
        reason_text=row["reason_text"] or "",
        lesson_text=row["lesson_text"] or "",
        next_action_text=row["next_action_text"] or "",
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
    )


class TaskReflectionRepository:
    def __init__(self, db: Database):
        self._db = db

    def insert(self, reflection: TaskReflection, now: datetime) -> TaskReflection:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO task_reflections (
                    task_id, reflection_type, week_start, week_end,
                    reason_text, lesson_text, next_action_text,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reflection.task_id,
                    reflection.reflection_type.value,
                    reflection.week_start.isoformat()
                    if reflection.week_start else None,
                    reflection.week_end.isoformat()
                    if reflection.week_end else None,
                    reflection.reason_text,
                    reflection.lesson_text,
                    reflection.next_action_text,
                    _dt_to_str(now),
                    _dt_to_str(now),
                ),
            )
            reflection.id = cursor.lastrowid
        reflection.created_at = now
        reflection.updated_at = now
        return reflection

    def update_texts(
        self,
        reflection_id: int,
        reason_text: str,
        lesson_text: str,
        next_action_text: str,
        now: datetime,
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """
                UPDATE task_reflections SET
                    reason_text = ?, lesson_text = ?, next_action_text = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    reason_text, lesson_text, next_action_text,
                    _dt_to_str(now), reflection_id,
                ),
            )

    def get(self, reflection_id: int) -> TaskReflection | None:
        row = self._db.query_one(
            "SELECT * FROM task_reflections WHERE id = ?", (reflection_id,)
        )
        return _row_to_reflection(row) if row is not None else None

    def list_for_task(self, task_id: int) -> list[TaskReflection]:
        """某任务的全部复盘记录，最新在前。"""
        rows = self._db.query_all(
            "SELECT * FROM task_reflections WHERE task_id = ?"
            " ORDER BY created_at DESC, id DESC",
            (task_id,),
        )
        return [_row_to_reflection(row) for row in rows]

    def latest_for_task(self, task_id: int) -> TaskReflection | None:
        rows = self.list_for_task(task_id)
        return rows[0] if rows else None

    def list_between(self, start: date, end: date) -> list[TaskReflection]:
        """按周范围筛选（week_start/week_end 落在范围内的记录）。"""
        rows = self._db.query_all(
            "SELECT * FROM task_reflections"
            " WHERE week_start IS NOT NULL"
            " AND week_start >= ? AND week_start <= ?"
            " ORDER BY created_at DESC, id DESC",
            (start.isoformat(), end.isoformat()),
        )
        return [_row_to_reflection(row) for row in rows]

    def counts_for_tasks(self, task_ids) -> dict[int, int]:
        """批量返回 task_id -> 复盘条数（避免 N+1）。"""
        ids = tuple(int(task_id) for task_id in task_ids)
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        rows = self._db.query_all(
            f"SELECT task_id, COUNT(*) AS n FROM task_reflections"
            f" WHERE task_id IN ({placeholders}) GROUP BY task_id",
            ids,
        )
        counts = {int(row["task_id"]): int(row["n"]) for row in rows}
        return {task_id: counts.get(task_id, 0) for task_id in ids}

    def task_ids_with_reflections(self) -> set[int]:
        rows = self._db.query_all(
            "SELECT DISTINCT task_id FROM task_reflections"
        )
        return {int(row["task_id"]) for row in rows}
