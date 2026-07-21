"""周期规则仓储：规则、目标关联与“跳过本次”例外的 SQL。"""
from __future__ import annotations

import json
from datetime import date, datetime, time
from typing import TYPE_CHECKING

from app.database.connection import Database
from app.models.goal import Goal
from app.models.recurrence import (
    RecurrenceRule,
    RecurrenceStatus,
    RecurrenceType,
)
if TYPE_CHECKING:
    from app.database.repositories.taxonomy_repository import TaxonomyRepository



_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"

_INSERT_SQL = """
INSERT INTO recurrence_rules (
    title, description, importance, recurrence_type,
    start_date, end_date, weekly_days_json, monthly_day,
    planned_time, due_offset_days, due_time, status,
    created_at, updated_at, paused_at, archived_at, category_id
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_UPDATE_SQL = """
UPDATE recurrence_rules SET
    title = ?, description = ?, importance = ?, recurrence_type = ?,
    start_date = ?, end_date = ?, weekly_days_json = ?, monthly_day = ?,
    planned_time = ?, due_offset_days = ?, due_time = ?, status = ?,
    created_at = ?, updated_at = ?, paused_at = ?, archived_at = ?, category_id = ?
WHERE id = ?
"""


def _dt_to_str(value: datetime | None) -> str | None:
    return value.strftime(_DATETIME_FORMAT) if value is not None else None


def _str_to_dt(value: str | None) -> datetime | None:
    return datetime.strptime(value, _DATETIME_FORMAT) if value else None


def _time_to_str(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


def _str_to_time(value: str | None) -> time | None:
    return time.fromisoformat(value) if value else None


def _rule_params(rule: RecurrenceRule) -> tuple:
    return (
        rule.title,
        rule.description,
        rule.importance,
        rule.recurrence_type.value,
        rule.start_date.isoformat(),
        rule.end_date.isoformat() if rule.end_date else None,
        json.dumps(sorted(rule.weekly_days)) if rule.weekly_days else None,
        rule.monthly_day,
        _time_to_str(rule.planned_time),
        rule.due_offset_days,
        _time_to_str(rule.due_time),
        rule.status.value,
        _dt_to_str(rule.created_at),
        _dt_to_str(rule.updated_at),
        _dt_to_str(rule.paused_at),
        _dt_to_str(rule.archived_at),
        rule.category_id,
    )


def _row_to_rule(row) -> RecurrenceRule:
    weekly_raw = row["weekly_days_json"]
    return RecurrenceRule(
        id=int(row["id"]),
        title=row["title"],
        description=row["description"],
        importance=int(row["importance"]),
        recurrence_type=RecurrenceType(row["recurrence_type"]),
        start_date=date.fromisoformat(row["start_date"]),
        end_date=(
            date.fromisoformat(row["end_date"]) if row["end_date"] else None
        ),
        weekly_days=(
            tuple(int(day) for day in json.loads(weekly_raw))
            if weekly_raw else ()
        ),
        monthly_day=(
            int(row["monthly_day"]) if row["monthly_day"] is not None else None
        ),
        planned_time=_str_to_time(row["planned_time"]),
        due_offset_days=int(row["due_offset_days"]),
        due_time=_str_to_time(row["due_time"]),
        status=RecurrenceStatus(row["status"]),
        created_at=_str_to_dt(row["created_at"]),
        updated_at=_str_to_dt(row["updated_at"]),
        paused_at=_str_to_dt(row["paused_at"]),
        archived_at=_str_to_dt(row["archived_at"]),
        category_id=(
            int(row["category_id"]) if row["category_id"] is not None else None
        ),
    )


class RecurrenceRuleRepository:
    def __init__(
        self,
        db: Database,
        taxonomy_repository: "TaxonomyRepository | None" = None,
    ):
        self._db = db
        self._taxonomy_repo = taxonomy_repository

    def _hydrate_rules(
        self, rules: list[RecurrenceRule]
    ) -> list[RecurrenceRule]:
        if self._taxonomy_repo is None or not rules:
            return rules
        tag_map = self._taxonomy_repo.tag_map(
            "recurrence_rule", [rule.id for rule in rules]
        )
        for rule in rules:
            rule.tag_ids = tuple(tag.id for tag in tag_map.get(rule.id, ()))
        return rules

    # ---------- 规则 CRUD ----------

    def insert(self, rule: RecurrenceRule, goal_ids=(), tag_ids=()) -> RecurrenceRule:
        with self._db.transaction() as conn:
            cursor = conn.execute(_INSERT_SQL, _rule_params(rule))
            rule.id = cursor.lastrowid
            self._replace_goal_links(conn, rule.id, goal_ids, rule.created_at)
            if self._taxonomy_repo is not None:
                self._taxonomy_repo.replace_recurrence_rule_tags_in_transaction(
                    conn, rule.id, tag_ids, rule.created_at
                )
            elif tag_ids:
                raise ValueError("周期规则标签仓储尚未配置。")
            rule.tag_ids = tuple(tag_ids)
        return rule

    def update(self, rule: RecurrenceRule, goal_ids=None, tag_ids=None) -> None:
        with self._db.transaction() as conn:
            conn.execute(_UPDATE_SQL, _rule_params(rule) + (rule.id,))
            if goal_ids is not None:
                self._replace_goal_links(
                    conn, rule.id, goal_ids, rule.updated_at
                )
            if tag_ids is not None:
                if self._taxonomy_repo is None:
                    raise ValueError("周期规则标签仓储尚未配置。")
                self._taxonomy_repo.replace_recurrence_rule_tags_in_transaction(
                    conn, rule.id, tag_ids, rule.updated_at
                )
                rule.tag_ids = tuple(tag_ids)


    def get(self, rule_id: int) -> RecurrenceRule | None:
        row = self._db.query_one(
            "SELECT * FROM recurrence_rules WHERE id = ?", (rule_id,)
        )
        return self._hydrate_rules([_row_to_rule(row)])[0] if row is not None else None

    def list_rules(
        self, include_archived: bool = False
    ) -> list[RecurrenceRule]:
        sql = "SELECT * FROM recurrence_rules"
        if not include_archived:
            sql += " WHERE status != 'archived'"
        sql += " ORDER BY status ASC, start_date ASC, id ASC"
        return self._hydrate_rules([_row_to_rule(row) for row in self._db.query_all(sql)])

    def list_active_rules(self) -> list[RecurrenceRule]:
        rows = self._db.query_all(
            "SELECT * FROM recurrence_rules WHERE status = 'active'"
            " ORDER BY start_date ASC, id ASC"
        )
        return self._hydrate_rules([_row_to_rule(row) for row in rows])

    def get_rules_for_ids(self, rule_ids) -> dict[int, RecurrenceRule]:
        ids = tuple({int(rule_id) for rule_id in rule_ids})
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        rows = self._db.query_all(
            f"SELECT * FROM recurrence_rules WHERE id IN ({placeholders})",
            ids,
        )
        rules = self._hydrate_rules([_row_to_rule(row) for row in rows])
        return {rule.id: rule for rule in rules}

    # ---------- 目标关联 ----------

    def _replace_goal_links(
        self, conn, rule_id: int, goal_ids, timestamp: datetime
    ) -> None:
        conn.execute(
            "DELETE FROM recurrence_rule_goal_links WHERE rule_id = ?",
            (rule_id,),
        )
        stamp = _dt_to_str(timestamp)
        for goal_id in dict.fromkeys(int(g) for g in goal_ids or ()):
            conn.execute(
                "INSERT INTO recurrence_rule_goal_links"
                " (rule_id, goal_id, created_at) VALUES (?, ?, ?)",
                (rule_id, goal_id, stamp),
            )

    def list_goal_ids(self, rule_id: int) -> list[int]:
        rows = self._db.query_all(
            "SELECT goal_id FROM recurrence_rule_goal_links"
            " WHERE rule_id = ? ORDER BY goal_id ASC",
            (rule_id,),
        )
        return [int(row["goal_id"]) for row in rows]

    def list_goals_for_rules(self, rule_ids) -> dict[int, list[Goal]]:
        ids = tuple({int(rule_id) for rule_id in rule_ids})
        result: dict[int, list[Goal]] = {rule_id: [] for rule_id in ids}
        if not ids:
            return result
        placeholders = ", ".join("?" for _ in ids)
        rows = self._db.query_all(
            f"""
            SELECT links.rule_id AS rule_id, goals.*
            FROM recurrence_rule_goal_links AS links
            JOIN goals ON goals.id = links.goal_id
            WHERE links.rule_id IN ({placeholders})
            ORDER BY links.rule_id ASC, goals.id ASC
            """,
            ids,
        )
        from app.database.repositories.goal_repository import _row_to_goal

        for row in rows:
            result[int(row["rule_id"])].append(_row_to_goal(row))
        return result

    # ---------- 跳过例外 ----------

    def add_skip_exception(
        self,
        rule_id: int,
        occurrence_date: date,
        now: datetime,
        note: str | None = None,
    ) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO recurrence_exceptions"
                " (rule_id, occurrence_date, exception_type, created_at, note)"
                " VALUES (?, ?, 'skip', ?, ?)",
                (rule_id, occurrence_date.isoformat(), _dt_to_str(now), note),
            )

    def skipped_dates(self, rule_id: int) -> set[date]:
        rows = self._db.query_all(
            "SELECT occurrence_date AS d FROM recurrence_exceptions"
            " WHERE rule_id = ? AND exception_type = 'skip'",
            (rule_id,),
        )
        return {date.fromisoformat(row["d"]) for row in rows}

    def count_skips_between(self, start: date, end: date) -> int:
        """occurrence_date 落在 [start, end] 内的跳过例外数（周统计用）。"""
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM recurrence_exceptions"
            " WHERE exception_type = 'skip'"
            " AND occurrence_date BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        )
        return int(row["n"]) if row is not None else 0

    # ---------- 永久删除 ----------

    def delete_preview_related_counts(self, rule_id: int) -> dict[str, int]:
        """一次查询返回永久删除预览所需的关联统计，避免逐实例查询。"""
        row = self._db.query_one(
            """
            SELECT
                (
                    SELECT COUNT(*) FROM recurrence_exceptions
                    WHERE rule_id = ?
                ) AS skip_exceptions,
                (
                    SELECT COUNT(*) FROM recurrence_rule_goal_links
                    WHERE rule_id = ?
                ) AS linked_goals,
                (
                    SELECT COUNT(*) FROM tasks AS t
                    WHERE t.recurrence_rule_id = ?
                      AND EXISTS (
                          SELECT 1 FROM task_dependencies AS d
                          WHERE d.predecessor_task_id = t.id
                             OR d.successor_task_id = t.id
                      )
                ) AS dependency_instances,
                (
                    SELECT COUNT(*) FROM tasks AS t
                    WHERE t.recurrence_rule_id = ?
                      AND EXISTS (
                          SELECT 1 FROM task_reflections AS r
                          WHERE r.task_id = t.id
                      )
                ) AS reflection_instances
            """,
            (rule_id, rule_id, rule_id, rule_id),
        )
        if row is None:
            return {
                "skip_exceptions": 0,
                "linked_goals": 0,
                "dependency_instances": 0,
                "reflection_instances": 0,
            }
        return {
            key: int(row[key])
            for key in (
                "skip_exceptions",
                "linked_goals",
                "dependency_instances",
                "reflection_instances",
            )
        }

    def delete_permanently(self, rule_id: int) -> int | None:
        """原子删除规则与全部实例；返回实例数，规则不存在时返回 None。

        tasks.recurrence_rule_id 是 v0.6 通过 ALTER TABLE 增加的普通列，
        因此先显式删除实例。实例的目标、依赖、提醒、复盘、延期和逾期记录
        由既有 tasks 外键级联清理；随后删除规则，其例外与目标关联级联清理。
        """
        with self._db.transaction() as conn:
            exists = conn.execute(
                "SELECT 1 FROM recurrence_rules WHERE id = ?", (rule_id,)
            ).fetchone()
            if exists is None:
                return None
            instances = conn.execute(
                "DELETE FROM tasks WHERE recurrence_rule_id = ?", (rule_id,)
            ).rowcount
            conn.execute("DELETE FROM recurrence_rules WHERE id = ?", (rule_id,))
            return int(instances)
