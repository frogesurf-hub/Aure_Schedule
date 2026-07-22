"""任务依赖仓储：依赖表 SQL、事务内差量替换与循环防护。

所有写操作在保存前基于“替换后的最终边集”做完整依赖链循环检测，
校验失败抛 ValueError（中文信息），由服务层转换为可展示错误。
"""
from __future__ import annotations

from datetime import datetime
from sqlite3 import Connection

from app.database.connection import Database
from app.database.repositories.task_repository import _row_to_task
from app.models.task import Task, TaskStatus
from app.models.task_dependency import TaskDependencySummary, creates_cycle

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"

CYCLE_ERROR_MESSAGE = "无法保存：该操作会形成循环依赖。"
SELF_DEPENDENCY_MESSAGE = "任务不能依赖自身。"

_TASK_ORDER = (
    " ORDER BY t.due_date ASC,"
    " CASE WHEN t.due_time IS NULL THEN 1 ELSE 0 END ASC,"
    " t.due_time ASC, t.id ASC"
)


def _unique_task_ids(values) -> tuple[int, ...]:
    if values is None:
        return ()
    result: list[int] = []
    seen: set[int] = set()
    for value in values:
        if isinstance(value, bool):
            raise ValueError("任务 ID 必须是正整数。")
        try:
            task_id = int(value)
        except (TypeError, ValueError):
            raise ValueError("任务 ID 必须是正整数。") from None
        if task_id <= 0:
            raise ValueError("任务 ID 必须是正整数。")
        if task_id not in seen:
            seen.add(task_id)
            result.append(task_id)
    return tuple(result)


class TaskDependencyRepository:
    def __init__(self, db: Database):
        self._db = db

    def normalize_task_ids(self, values) -> tuple[int, ...]:
        return _unique_task_ids(values)

    # ---------- 事务内核心 ----------

    @staticmethod
    def _edges_in_transaction(conn: Connection) -> list[tuple[int, int]]:
        rows = conn.execute(
            "SELECT predecessor_task_id, successor_task_id"
            " FROM task_dependencies"
        ).fetchall()
        return [(int(row[0]), int(row[1])) for row in rows]

    @staticmethod
    def _require_tasks_exist(conn: Connection, task_ids) -> None:
        ids = tuple(task_ids)
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT id FROM tasks WHERE id IN ({placeholders})", ids
        ).fetchall()
        if set(ids) - {int(row[0]) for row in rows}:
            raise ValueError("所选前置任务不存在，可能已被删除。")

    def replace_predecessors_in_transaction(
        self,
        conn: Connection,
        task_id: int,
        predecessor_ids,
        created_at: datetime,
    ) -> None:
        """差量替换 task_id 的前置任务集合；未变化关联保留原 created_at。

        校验顺序：ID 合法 → 非自依赖 → 前置任务存在 → 最终边集无环。
        任一失败即抛错，由事务回滚保证不留半完成状态。
        """
        requested = _unique_task_ids(predecessor_ids)
        if task_id in requested:
            raise ValueError(SELF_DEPENDENCY_MESSAGE)
        self._require_tasks_exist(conn, requested)

        current = {
            int(row[0])
            for row in conn.execute(
                "SELECT predecessor_task_id FROM task_dependencies"
                " WHERE successor_task_id = ?",
                (task_id,),
            ).fetchall()
        }
        requested_set = set(requested)
        added = requested_set - current
        removed = current - requested_set

        if added:
            # 用“替换后”的最终边集做循环检测：剔除将被移除的入边，
            # 再把新增边逐条纳入检查。
            edges = [
                edge
                for edge in self._edges_in_transaction(conn)
                if edge[1] != task_id or edge[0] in requested_set
            ]
            for predecessor_id in sorted(added):
                if creates_cycle(edges, predecessor_id, task_id):
                    raise ValueError(CYCLE_ERROR_MESSAGE)
                edges.append((predecessor_id, task_id))

        if removed:
            placeholders = ",".join("?" for _ in removed)
            conn.execute(
                f"DELETE FROM task_dependencies WHERE successor_task_id = ?"
                f" AND predecessor_task_id IN ({placeholders})",
                (task_id, *sorted(removed)),
            )
        timestamp = created_at.strftime(_DATETIME_FORMAT)
        conn.executemany(
            "INSERT INTO task_dependencies"
            " (predecessor_task_id, successor_task_id, created_at)"
            " VALUES (?, ?, ?)",
            [
                (predecessor_id, task_id, timestamp)
                for predecessor_id in sorted(added)
            ],
        )

    # ---------- 单条增删与批量替换 ----------

    def add_dependency(
        self, predecessor_id: int, successor_id: int, created_at: datetime
    ) -> bool:
        """新增一条依赖；已存在时安全忽略并返回 False。"""
        if predecessor_id == successor_id:
            raise ValueError(SELF_DEPENDENCY_MESSAGE)
        with self._db.transaction() as conn:
            self._require_tasks_exist(conn, (predecessor_id, successor_id))
            exists = conn.execute(
                "SELECT 1 FROM task_dependencies"
                " WHERE predecessor_task_id = ? AND successor_task_id = ?",
                (predecessor_id, successor_id),
            ).fetchone()
            if exists:
                return False
            if creates_cycle(
                self._edges_in_transaction(conn), predecessor_id, successor_id
            ):
                raise ValueError(CYCLE_ERROR_MESSAGE)
            conn.execute(
                "INSERT INTO task_dependencies"
                " (predecessor_task_id, successor_task_id, created_at)"
                " VALUES (?, ?, ?)",
                (
                    predecessor_id,
                    successor_id,
                    created_at.strftime(_DATETIME_FORMAT),
                ),
            )
            return True

    def remove_dependency(self, predecessor_id: int, successor_id: int) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM task_dependencies"
                " WHERE predecessor_task_id = ? AND successor_task_id = ?",
                (predecessor_id, successor_id),
            )
            return cursor.rowcount > 0

    def replace_predecessors(
        self, task_id: int, predecessor_ids, created_at: datetime | None = None
    ) -> None:
        with self._db.transaction() as conn:
            self.replace_predecessors_in_transaction(
                conn, task_id, predecessor_ids, created_at or datetime.now()
            )

    # ---------- 查询 ----------

    def list_predecessors(self, task_id: int) -> list[Task]:
        rows = self._db.query_all(
            "SELECT t.* FROM tasks AS t"
            " JOIN task_dependencies AS d ON d.predecessor_task_id = t.id"
            " WHERE d.successor_task_id = ?" + _TASK_ORDER,
            (task_id,),
        )
        return [_row_to_task(row) for row in rows]

    def list_successors(self, task_id: int) -> list[Task]:
        rows = self._db.query_all(
            "SELECT t.* FROM tasks AS t"
            " JOIN task_dependencies AS d ON d.successor_task_id = t.id"
            " WHERE d.predecessor_task_id = ?" + _TASK_ORDER,
            (task_id,),
        )
        return [_row_to_task(row) for row in rows]

    def list_all_edges(self) -> list[tuple[int, int]]:
        rows = self._db.query_all(
            "SELECT predecessor_task_id, successor_task_id"
            " FROM task_dependencies"
            " ORDER BY predecessor_task_id, successor_task_id"
        )
        return [
            (int(row["predecessor_task_id"]), int(row["successor_task_id"]))
            for row in rows
        ]

    def count_pending_predecessors(self, task_id: int) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM task_dependencies AS d"
            " JOIN tasks AS p ON p.id = d.predecessor_task_id"
            " WHERE d.successor_task_id = ? AND p.status = ?",
            (task_id, TaskStatus.PENDING.value),
        )
        return int(row["n"]) if row is not None else 0

    def get_summaries_for_tasks(
        self, task_ids
    ) -> dict[int, TaskDependencySummary]:
        ids = tuple(dict.fromkeys(int(value) for value in task_ids))
        if not ids:
            return {}
        pred_totals: dict[int, int] = {}
        pred_pendings: dict[int, int] = {}
        succ_totals: dict[int, int] = {}
        placeholders = ",".join("?" for _ in ids)
        for row in self._db.query_all(
            f"""
            SELECT d.successor_task_id AS tid, COUNT(*) AS total,
                   SUM(CASE WHEN p.status = ? THEN 1 ELSE 0 END) AS pending
            FROM task_dependencies AS d
            JOIN tasks AS p ON p.id = d.predecessor_task_id
            WHERE d.successor_task_id IN ({placeholders})
            GROUP BY d.successor_task_id
            """,
            (TaskStatus.PENDING.value, *ids),
        ):
            pred_totals[int(row["tid"])] = int(row["total"])
            pred_pendings[int(row["tid"])] = int(row["pending"] or 0)
        for row in self._db.query_all(
            f"""
            SELECT predecessor_task_id AS tid, COUNT(*) AS total
            FROM task_dependencies
            WHERE predecessor_task_id IN ({placeholders})
            GROUP BY predecessor_task_id
            """,
            ids,
        ):
            succ_totals[int(row["tid"])] = int(row["total"])
        return {
            task_id: TaskDependencySummary(
                task_id=task_id,
                predecessor_total=pred_totals.get(task_id, 0),
                predecessor_pending=pred_pendings.get(task_id, 0),
                successor_total=succ_totals.get(task_id, 0),
            )
            for task_id in ids
        }
