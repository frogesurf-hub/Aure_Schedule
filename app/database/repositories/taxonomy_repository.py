"""Category/tag persistence and batched entity metadata hydration."""
from __future__ import annotations

from datetime import datetime
from sqlite3 import Connection

from app.database.connection import Database
from app.models.taxonomy import Category, Tag, TaxonomyUsage

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_SCOPE_SPECS = {
    "task": ("tasks", "task_tag_links", "task_id"),
    "tasks": ("tasks", "task_tag_links", "task_id"),
    "goal": ("goals", "goal_tag_links", "goal_id"),
    "goals": ("goals", "goal_tag_links", "goal_id"),
    "recurrence": (
        "recurrence_rules", "recurrence_rule_tag_links", "rule_id"
    ),
    "recurrence_rule": (
        "recurrence_rules", "recurrence_rule_tag_links", "rule_id"
    ),
    "recurrence_rules": (
        "recurrence_rules", "recurrence_rule_tag_links", "rule_id"
    ),
}


def _dt_to_str(value: datetime) -> str:
    return value.strftime(_DATETIME_FORMAT)


def _str_to_dt(value: str) -> datetime:
    return datetime.strptime(value, _DATETIME_FORMAT)


def _row_to_category(row) -> Category:
    return Category(
        id=int(row["id"]),
        name=str(row["name"]),
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
    )


def _row_to_tag(row) -> Tag:
    return Tag(
        id=int(row["id"]),
        name=str(row["name"]),
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
    )


def _unique_positive_ids(values) -> tuple[int, ...]:
    result: list[int] = []
    seen: set[int] = set()
    for value in values or ():
        if isinstance(value, bool):
            raise ValueError("ID 必须是正整数。")
        try:
            item_id = int(value)
        except (TypeError, ValueError):
            raise ValueError("ID 必须是正整数。") from None
        if item_id <= 0:
            raise ValueError("ID 必须是正整数。")
        if item_id not in seen:
            seen.add(item_id)
            result.append(item_id)
    return tuple(result)


def _scope_spec(scope: str) -> tuple[str, str, str]:
    try:
        return _SCOPE_SPECS[str(scope)]
    except KeyError:
        raise ValueError(f"不支持的分类标签实体类型: {scope!r}") from None


class TaxonomyRepository:
    def __init__(self, db: Database):
        self._db = db

    # ---------- category CRUD ----------

    def insert_category(self, name: str, now: datetime) -> Category:
        stamp = _dt_to_str(now)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO categories (name, created_at, updated_at) "
                "VALUES (?, ?, ?)",
                (name, stamp, stamp),
            )
            category_id = int(cursor.lastrowid)
        return self.get_category(category_id)

    def update_category(self, category_id: int, name: str, now: datetime) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE categories SET name = ?, updated_at = ? WHERE id = ?",
                (name, _dt_to_str(now), category_id),
            )
            return cursor.rowcount > 0

    def delete_category(self, category_id: int | None) -> bool:
        # None/0 are the virtual "未分类" choice, not persisted categories.
        if category_id is None or isinstance(category_id, bool) or category_id <= 0:
            return False
        with self._db.transaction() as conn:
            for table in ("tasks", "goals", "recurrence_rules"):
                conn.execute(
                    f"UPDATE {table} SET category_id = NULL WHERE category_id = ?",
                    (category_id,),
                )
            cursor = conn.execute(
                "DELETE FROM categories WHERE id = ?", (category_id,)
            )
            return cursor.rowcount > 0

    def get_category(self, category_id: int) -> Category | None:
        row = self._db.query_one(
            "SELECT * FROM categories WHERE id = ?", (category_id,)
        )
        return _row_to_category(row) if row is not None else None

    def find_category_by_name(self, name: str) -> Category | None:
        row = self._db.query_one(
            "SELECT * FROM categories WHERE name = ? COLLATE NOCASE", (name,)
        )
        return _row_to_category(row) if row is not None else None

    def list_categories(self) -> list[Category]:
        return [
            _row_to_category(row)
            for row in self._db.query_all(
                "SELECT * FROM categories ORDER BY name COLLATE NOCASE, id"
            )
        ]

    def category_usage(self, category_id: int) -> TaxonomyUsage:
        row = self._db.query_one(
            """
            SELECT
                (SELECT COUNT(*) FROM tasks WHERE category_id = ?) AS tasks,
                (SELECT COUNT(*) FROM goals WHERE category_id = ?) AS goals,
                (SELECT COUNT(*) FROM recurrence_rules
                 WHERE category_id = ?) AS rules
            """,
            (category_id, category_id, category_id),
        )
        return TaxonomyUsage(
            task_count=int(row["tasks"]),
            goal_count=int(row["goals"]),
            recurrence_rule_count=int(row["rules"]),
        )

    # ---------- tag CRUD ----------

    def insert_tag(self, name: str, now: datetime) -> Tag:
        stamp = _dt_to_str(now)
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO tags (name, created_at, updated_at) VALUES (?, ?, ?)",
                (name, stamp, stamp),
            )
            tag_id = int(cursor.lastrowid)
        return self.get_tag(tag_id)

    def update_tag(self, tag_id: int, name: str, now: datetime) -> bool:
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE tags SET name = ?, updated_at = ? WHERE id = ?",
                (name, _dt_to_str(now), tag_id),
            )
            return cursor.rowcount > 0

    def delete_tag(self, tag_id: int | None) -> bool:
        if tag_id is None or isinstance(tag_id, bool) or tag_id <= 0:
            return False
        with self._db.transaction() as conn:
            for table in (
                "task_tag_links",
                "goal_tag_links",
                "recurrence_rule_tag_links",
            ):
                conn.execute(f"DELETE FROM {table} WHERE tag_id = ?", (tag_id,))
            cursor = conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
            return cursor.rowcount > 0

    def get_tag(self, tag_id: int) -> Tag | None:
        row = self._db.query_one("SELECT * FROM tags WHERE id = ?", (tag_id,))
        return _row_to_tag(row) if row is not None else None

    def find_tag_by_name(self, name: str) -> Tag | None:
        row = self._db.query_one(
            "SELECT * FROM tags WHERE name = ? COLLATE NOCASE", (name,)
        )
        return _row_to_tag(row) if row is not None else None

    def list_tags(self) -> list[Tag]:
        return [
            _row_to_tag(row)
            for row in self._db.query_all(
                "SELECT * FROM tags ORDER BY name COLLATE NOCASE, id"
            )
        ]

    def tag_usage(self, tag_id: int) -> TaxonomyUsage:
        row = self._db.query_one(
            """
            SELECT
                (SELECT COUNT(*) FROM task_tag_links
                 WHERE tag_id = ?) AS tasks,
                (SELECT COUNT(*) FROM goal_tag_links
                 WHERE tag_id = ?) AS goals,
                (SELECT COUNT(*) FROM recurrence_rule_tag_links
                 WHERE tag_id = ?) AS rules
            """,
            (tag_id, tag_id, tag_id),
        )
        return TaxonomyUsage(
            task_count=int(row["tasks"]),
            goal_count=int(row["goals"]),
            recurrence_rule_count=int(row["rules"]),
        )

    # ---------- association writes ----------

    def replace_tags_in_transaction(
        self,
        conn: Connection,
        scope: str,
        entity_id: int,
        tag_ids,
        timestamp: datetime,
    ) -> None:
        entity_table, link_table, entity_column = _scope_spec(scope)
        requested = _unique_positive_ids(tag_ids)
        entity = conn.execute(
            f"SELECT 1 FROM {entity_table} WHERE id = ?", (entity_id,)
        ).fetchone()
        if entity is None:
            raise ValueError("关联对象不存在，可能已被删除。")
        if requested:
            placeholders = ",".join("?" for _ in requested)
            rows = conn.execute(
                f"SELECT id FROM tags WHERE id IN ({placeholders})", requested
            ).fetchall()
            if set(requested) - {int(row[0]) for row in rows}:
                raise ValueError("所选标签不存在，可能已被删除。")
        current = {
            int(row[0])
            for row in conn.execute(
                f"SELECT tag_id FROM {link_table} WHERE {entity_column} = ?",
                (entity_id,),
            ).fetchall()
        }
        requested_set = set(requested)
        removed = current - requested_set
        added = requested_set - current
        if removed:
            placeholders = ",".join("?" for _ in removed)
            conn.execute(
                f"DELETE FROM {link_table} WHERE {entity_column} = ? "
                f"AND tag_id IN ({placeholders})",
                (entity_id, *sorted(removed)),
            )
        stamp = _dt_to_str(timestamp)
        conn.executemany(
            f"INSERT INTO {link_table} ({entity_column}, tag_id, created_at) "
            "VALUES (?, ?, ?)",
            [(entity_id, tag_id, stamp) for tag_id in sorted(added)],
        )

    def replace_tags(
        self, scope: str, entity_id: int, tag_ids, timestamp: datetime
    ) -> None:
        with self._db.transaction() as conn:
            self.replace_tags_in_transaction(
                conn, scope, entity_id, tag_ids, timestamp
            )

    def replace_task_tags_in_transaction(
        self, conn: Connection, task_id: int, tag_ids, timestamp: datetime
    ) -> None:
        self.replace_tags_in_transaction(
            conn, "task", task_id, tag_ids, timestamp
        )

    def replace_goal_tags_in_transaction(
        self, conn: Connection, goal_id: int, tag_ids, timestamp: datetime
    ) -> None:
        self.replace_tags_in_transaction(
            conn, "goal", goal_id, tag_ids, timestamp
        )

    def replace_recurrence_rule_tags_in_transaction(
        self, conn: Connection, rule_id: int, tag_ids, timestamp: datetime
    ) -> None:
        self.replace_tags_in_transaction(
            conn, "recurrence", rule_id, tag_ids, timestamp
        )

    # ---------- batched hydration ----------

    def category_map(self, scope: str, entity_ids) -> dict[int, Category | None]:
        entity_table, _link_table, _entity_column = _scope_spec(scope)
        ids = _unique_positive_ids(entity_ids)
        result: dict[int, Category | None] = {entity_id: None for entity_id in ids}
        if not ids:
            return result
        placeholders = ",".join("?" for _ in ids)
        rows = self._db.query_all(
            f"""
            SELECT e.id AS entity_id, c.id, c.name, c.created_at, c.updated_at
            FROM {entity_table} AS e
            LEFT JOIN categories AS c ON c.id = e.category_id
            WHERE e.id IN ({placeholders})
            """,
            ids,
        )
        for row in rows:
            if row["id"] is not None:
                result[int(row["entity_id"])] = _row_to_category(row)
        return result

    def tag_map(self, scope: str, entity_ids) -> dict[int, list[Tag]]:
        _entity_table, link_table, entity_column = _scope_spec(scope)
        ids = _unique_positive_ids(entity_ids)
        result: dict[int, list[Tag]] = {entity_id: [] for entity_id in ids}
        if not ids:
            return result
        placeholders = ",".join("?" for _ in ids)
        rows = self._db.query_all(
            f"""
            SELECT l.{entity_column} AS entity_id,
                   t.id, t.name, t.created_at, t.updated_at
            FROM {link_table} AS l
            JOIN tags AS t ON t.id = l.tag_id
            WHERE l.{entity_column} IN ({placeholders})
            ORDER BY l.{entity_column}, t.name COLLATE NOCASE, t.id
            """,
            ids,
        )
        for row in rows:
            result[int(row["entity_id"])].append(_row_to_tag(row))
        return result

    def tag_ids_for(self, scope: str, entity_id: int) -> list[int]:
        _entity_table, link_table, entity_column = _scope_spec(scope)
        rows = self._db.query_all(
            f"SELECT tag_id FROM {link_table} WHERE {entity_column} = ? "
            "ORDER BY tag_id",
            (entity_id,),
        )
        return [int(row["tag_id"]) for row in rows]
