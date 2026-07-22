"""Persistence for workflow canvas positions and its single view state."""
from __future__ import annotations

from datetime import datetime
import math

from app.database.connection import Database
from app.models.workflow import WorkflowNodePosition, WorkflowViewState

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _timestamp(value: datetime | None) -> str:
    return (value or datetime.now()).replace(microsecond=0).strftime(
        _DATETIME_FORMAT
    )


def _position_values(position: WorkflowNodePosition):
    task_id = int(position.task_id)
    x = float(position.x)
    y = float(position.y)
    if task_id <= 0:
        raise ValueError("任务 ID 必须是正整数。")
    if not math.isfinite(x) or not math.isfinite(y):
        raise ValueError("工作流节点坐标必须是有限数值。")
    return task_id, x, y, _timestamp(position.updated_at)


class WorkflowRepository:
    def __init__(self, db: Database):
        self._db = db

    def list_positions(self, task_ids=None) -> list[WorkflowNodePosition]:
        params = ()
        where = ""
        if task_ids is not None:
            ids = tuple(dict.fromkeys(int(value) for value in task_ids))
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            where = f" WHERE task_id IN ({placeholders})"
            params = ids
        rows = self._db.query_all(
            "SELECT task_id, x, y, updated_at FROM workflow_node_positions"
            + where + " ORDER BY task_id",
            params,
        )
        return [
            WorkflowNodePosition(
                task_id=int(row["task_id"]),
                x=float(row["x"]),
                y=float(row["y"]),
                updated_at=datetime.strptime(
                    row["updated_at"], _DATETIME_FORMAT
                ),
            )
            for row in rows
        ]

    def get_position(self, task_id: int) -> WorkflowNodePosition | None:
        rows = self.list_positions((int(task_id),))
        return rows[0] if rows else None

    def save_position(self, position: WorkflowNodePosition) -> None:
        self.save_positions((position,))

    def save_positions(self, positions) -> None:
        """Upsert a complete batch in one transaction."""
        values = [_position_values(position) for position in positions]
        if not values:
            return
        with self._db.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO workflow_node_positions
                    (task_id, x, y, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    x = excluded.x,
                    y = excluded.y,
                    updated_at = excluded.updated_at
                """,
                values,
            )

    # Naming alias useful to callers that treat automatic layout as a batch.
    save_many = save_positions

    def delete_position(self, task_id: int) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM workflow_node_positions WHERE task_id = ?",
                (int(task_id),),
            )
            return cursor.rowcount > 0

    def get_view_state(self) -> WorkflowViewState | None:
        row = self._db.query_one(
            "SELECT zoom, center_x, center_y, updated_at "
            "FROM workflow_view_state WHERE id = 1"
        )
        if row is None:
            return None
        return WorkflowViewState(
            zoom=float(row["zoom"]),
            center_x=float(row["center_x"]),
            center_y=float(row["center_y"]),
            updated_at=datetime.strptime(row["updated_at"], _DATETIME_FORMAT),
        )

    def save_view_state(self, state: WorkflowViewState) -> None:
        zoom = float(state.zoom)
        center_x = float(state.center_x)
        center_y = float(state.center_y)
        if not all(math.isfinite(value) for value in (zoom, center_x, center_y)):
            raise ValueError("工作流视图状态必须是有限数值。")
        if not 0.4 <= zoom <= 2.0:
            raise ValueError("工作流缩放比例必须在 40% 到 200% 之间。")
        with self._db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO workflow_view_state
                    (id, zoom, center_x, center_y, updated_at)
                VALUES (1, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    zoom = excluded.zoom,
                    center_x = excluded.center_x,
                    center_y = excluded.center_y,
                    updated_at = excluded.updated_at
                """,
                (
                    zoom,
                    center_x,
                    center_y,
                    _timestamp(state.updated_at),
                ),
            )

