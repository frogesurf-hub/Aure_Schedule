"""提醒递送去重仓储（v0.8）。

以 (task_id, kind, reminder_date, slot, due 快照) 为唯一键，
用 INSERT OR IGNORE 原子去重；任务删除时经外键级联清理。
"""
from __future__ import annotations

from datetime import date, datetime, time

from app.database.connection import Database
from app.models.reminder import ReminderKind

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _kind_value(kind) -> str:
    return kind.value if isinstance(kind, ReminderKind) else str(kind)


def _time_snapshot(due_time: time | None) -> str:
    return f"{due_time:%H:%M}" if due_time is not None else ""


class ReminderRepository:
    def __init__(self, db: Database):
        self._db = db

    def mark_delivered(
        self,
        task_id: int,
        kind,
        reminder_date: date,
        slot: str,
        due_date_snapshot: date,
        due_time_snapshot: time | None,
        delivered_at: datetime,
    ) -> bool:
        """原子登记一次递送；返回 True 表示本次为新递送（应提醒），
        False 表示同一去重键已递送过（跳过）。"""
        with self._db.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO task_reminder_deliveries (
                    task_id, reminder_kind, reminder_date, reminder_slot,
                    due_date_snapshot, due_time_snapshot, delivered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    _kind_value(kind),
                    reminder_date.isoformat(),
                    slot or "",
                    due_date_snapshot.isoformat(),
                    _time_snapshot(due_time_snapshot),
                    delivered_at.strftime(_DATETIME_FORMAT),
                ),
            )
            return cursor.rowcount > 0

    def was_delivered(
        self,
        task_id: int,
        kind,
        reminder_date: date,
        slot: str,
        due_date_snapshot: date,
        due_time_snapshot: time | None,
    ) -> bool:
        row = self._db.query_one(
            """
            SELECT 1 FROM task_reminder_deliveries
            WHERE task_id = ? AND reminder_kind = ? AND reminder_date = ?
              AND reminder_slot = ? AND due_date_snapshot = ?
              AND due_time_snapshot = ?
            """,
            (
                task_id,
                _kind_value(kind),
                reminder_date.isoformat(),
                slot or "",
                due_date_snapshot.isoformat(),
                _time_snapshot(due_time_snapshot),
            ),
        )
        return row is not None

    def count_for_task(self, task_id: int) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM task_reminder_deliveries WHERE task_id = ?",
            (task_id,),
        )
        return int(row["n"]) if row is not None else 0
