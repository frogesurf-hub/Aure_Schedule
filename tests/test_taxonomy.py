"""Schema v10 and taxonomy repository/service behavior."""
from __future__ import annotations

from datetime import date, datetime

import pytest

from app.database.connection import Database, DatabaseError
from app.database.migrations import MIGRATIONS, apply_migrations, get_current_version
from app.services.taxonomy_service import (
    TaxonomyNotFoundError,
    TaxonomyValidationError,
)

NOW = datetime(2026, 7, 21, 12, 0, 0)
TODAY = NOW.date()


def _create_scoped_object(
    scope,
    service,
    goal_service,
    recurring_service,
    *,
    category_id=None,
    tag_ids=(),
):
    if scope == "task":
        return "tasks", service.create_task(
            "分类测试任务",
            due_date=TODAY,
            now=NOW,
            category_id=category_id,
            tag_ids=tag_ids,
        )
    if scope == "goal":
        return "goals", goal_service.create_goal(
            "分类测试目标",
            "month",
            TODAY,
            date(2026, 7, 31),
            now=NOW,
            category_id=category_id,
            tag_ids=tag_ids,
        )
    if scope == "recurrence":
        return "recurrence_rules", recurring_service.create_rule(
            "分类测试周期",
            "weekly",
            date(2027, 1, 1),
            weekly_days=(1,),
            now=NOW,
            category_id=category_id,
            tag_ids=tag_ids,
        )
    raise AssertionError(f"unexpected scope: {scope}")


def test_schema_v10_tables_columns_indexes_and_foreign_keys(db):
    assert get_current_version(db) == max(item.version for item in MIGRATIONS)
    tables = {
        row["name"]
        for row in db.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {
        "categories", "tags", "task_tag_links", "goal_tag_links",
        "recurrence_rule_tag_links",
    } <= tables
    for table in ("tasks", "goals", "recurrence_rules"):
        columns = {
            row["name"] for row in db.query_all(f"PRAGMA table_info({table})")
        }
        assert "category_id" in columns
        foreign_keys = db.query_all(f"PRAGMA foreign_key_list({table})")
        assert any(
            row["table"] == "categories" and row["on_delete"] == "SET NULL"
            for row in foreign_keys
        )
    for table, parent in (
        ("task_tag_links", "tasks"),
        ("goal_tag_links", "goals"),
        ("recurrence_rule_tag_links", "recurrence_rules"),
    ):
        foreign_keys = db.query_all(f"PRAGMA foreign_key_list({table})")
        assert {(row["table"], row["on_delete"]) for row in foreign_keys} == {
            (parent, "CASCADE"), ("tags", "CASCADE")
        }
    assert db.query_all("PRAGMA foreign_key_check") == []


def test_category_and_tag_crud_validation(taxonomy_service):
    category = taxonomy_service.create_category("  Unity  ")
    tag = taxonomy_service.create_tag("开发")
    assert category.name == "Unity"
    assert tag.name == "开发"
    assert [item.name for item in taxonomy_service.list_categories()] == ["Unity"]
    assert [item.name for item in taxonomy_service.list_tags()] == ["开发"]

    with pytest.raises(TaxonomyValidationError):
        taxonomy_service.create_category("unity")
    with pytest.raises(TaxonomyValidationError):
        taxonomy_service.create_tag("  ")

    assert taxonomy_service.rename_category(category.id, "编程").name == "编程"
    assert taxonomy_service.rename_tag(tag.id, "Bug").name == "Bug"
    assert taxonomy_service.normalize_category_id("0") is None
    assert taxonomy_service.normalize_category_id(category.id) == category.id
    assert taxonomy_service.normalize_tag_ids([tag.id, str(tag.id)]) == (tag.id,)
    with pytest.raises(TaxonomyValidationError):
        taxonomy_service.normalize_category_id(9999)
    with pytest.raises(TaxonomyValidationError):
        taxonomy_service.normalize_tag_ids([9999])


def test_delete_category_sets_null_and_delete_tag_only_unlinks(
    db,
    service,
    goal_service,
    recurring_service,
    taxonomy_service,
    taxonomy_repository,
):
    category = taxonomy_service.create_category("学习")
    tag = taxonomy_service.create_tag("长期")
    task = service.create_task("普通任务", due_date=TODAY, now=NOW)
    goal = goal_service.create_goal(
        "目标", "month", TODAY, date(2026, 7, 31), now=NOW
    )
    rule = recurring_service.create_rule(
        "周期", "weekly", TODAY, weekly_days=(1,), now=NOW
    )
    with db.transaction() as conn:
        conn.execute(
            "UPDATE tasks SET category_id = ? WHERE id = ?",
            (category.id, task.id),
        )
        conn.execute(
            "UPDATE goals SET category_id = ? WHERE id = ?",
            (category.id, goal.id),
        )
        conn.execute(
            "UPDATE recurrence_rules SET category_id = ? WHERE id = ?",
            (category.id, rule.id),
        )
    taxonomy_repository.replace_tags("task", task.id, [tag.id], NOW)
    taxonomy_repository.replace_tags("goal", goal.id, [tag.id], NOW)
    taxonomy_repository.replace_tags("recurrence", rule.id, [tag.id], NOW)

    usage = taxonomy_service.category_usage(category.id)
    assert (usage.tasks, usage.goals, usage.recurrence_rules) == (1, 1, 1)
    assert taxonomy_service.tag_usage(tag.id).total_count == 3
    assert taxonomy_service.category_map("task", [task.id])[task.id].id == category.id
    assert [item.id for item in taxonomy_service.tag_map("goal", [goal.id])[goal.id]] == [tag.id]

    taxonomy_service.delete_category(category.id)
    assert db.query_one(
        "SELECT category_id FROM tasks WHERE id = ?", (task.id,)
    )["category_id"] is None
    assert db.query_one(
        "SELECT category_id FROM goals WHERE id = ?", (goal.id,)
    )["category_id"] is None
    assert db.query_one(
        "SELECT category_id FROM recurrence_rules WHERE id = ?", (rule.id,)
    )["category_id"] is None

    taxonomy_service.delete_tag(tag.id)
    assert db.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] > 0
    for table in (
        "task_tag_links", "goal_tag_links", "recurrence_rule_tag_links"
    ):
        assert db.query_one(f"SELECT COUNT(*) AS n FROM {table}")["n"] == 0
    with pytest.raises(TaxonomyNotFoundError):
        taxonomy_service.tag_usage(tag.id)


def test_delete_unused_category(taxonomy_service, taxonomy_repository):
    category = taxonomy_service.create_category("未使用分类")

    usage = taxonomy_service.delete_category(category.id)

    assert usage.total_count == 0
    assert taxonomy_repository.get_category(category.id) is None


@pytest.mark.parametrize(
    ("scope", "expected_usage"),
    [
        ("task", (1, 0, 0)),
        ("goal", (0, 1, 0)),
        ("recurrence", (0, 0, 1)),
    ],
)
def test_delete_category_nulls_each_reference_and_preserves_object(
    scope,
    expected_usage,
    db,
    service,
    goal_service,
    recurring_service,
    taxonomy_service,
    taxonomy_repository,
):
    category = taxonomy_service.create_category(f"{scope} 分类")
    table, entity = _create_scoped_object(
        scope,
        service,
        goal_service,
        recurring_service,
        category_id=category.id,
    )

    usage = taxonomy_service.delete_category(category.id)

    assert (usage.tasks, usage.goals, usage.recurrence_rules) == expected_usage
    row = db.query_one(
        f"SELECT category_id FROM {table} WHERE id = ?", (entity.id,)
    )
    assert row is not None
    assert row["category_id"] is None
    assert taxonomy_repository.get_category(category.id) is None
    assert db.query_all("PRAGMA foreign_key_check") == []


@pytest.mark.parametrize("category_id", [None, 0])
def test_virtual_uncategorized_cannot_be_deleted(
    category_id, taxonomy_service, taxonomy_repository
):
    category = taxonomy_service.create_category("真实分类")

    assert taxonomy_repository.delete_category(category_id) is False
    with pytest.raises(TaxonomyValidationError):
        taxonomy_service.delete_category(category_id)

    assert taxonomy_repository.get_category(category.id) == category


def test_category_delete_failure_rolls_back_all_reference_updates(
    db,
    service,
    goal_service,
    recurring_service,
    taxonomy_service,
    taxonomy_repository,
):
    category = taxonomy_service.create_category("回滚分类")
    targets = [
        _create_scoped_object(
            scope,
            service,
            goal_service,
            recurring_service,
            category_id=category.id,
        )
        for scope in ("task", "goal", "recurrence")
    ]
    with db.transaction() as conn:
        conn.execute(
            f"""
            CREATE TRIGGER force_category_delete_failure
            BEFORE DELETE ON categories
            WHEN OLD.id = {category.id}
            BEGIN
                SELECT RAISE(ABORT, 'forced category delete failure');
            END
            """
        )

    with pytest.raises(DatabaseError):
        taxonomy_service.delete_category(category.id)

    assert taxonomy_repository.get_category(category.id) == category
    for table, entity in targets:
        row = db.query_one(
            f"SELECT category_id FROM {table} WHERE id = ?", (entity.id,)
        )
        assert row is not None
        assert row["category_id"] == category.id
    assert db.query_all("PRAGMA foreign_key_check") == []


def test_delete_unused_tag(taxonomy_service, taxonomy_repository):
    tag = taxonomy_service.create_tag("未使用标签")

    usage = taxonomy_service.delete_tag(tag.id)

    assert usage.total_count == 0
    assert taxonomy_repository.get_tag(tag.id) is None


@pytest.mark.parametrize(
    ("scope", "expected_usage", "link_table"),
    [
        ("task", (1, 0, 0), "task_tag_links"),
        ("goal", (0, 1, 0), "goal_tag_links"),
        ("recurrence", (0, 0, 1), "recurrence_rule_tag_links"),
    ],
)
def test_delete_tag_unlinks_each_reference_and_preserves_object(
    scope,
    expected_usage,
    link_table,
    db,
    service,
    goal_service,
    recurring_service,
    taxonomy_service,
    taxonomy_repository,
):
    tag = taxonomy_service.create_tag(f"{scope} 标签")
    table, entity = _create_scoped_object(
        scope,
        service,
        goal_service,
        recurring_service,
        tag_ids=(tag.id,),
    )

    usage = taxonomy_service.delete_tag(tag.id)

    assert (usage.tasks, usage.goals, usage.recurrence_rules) == expected_usage
    assert db.query_one(
        f"SELECT id FROM {table} WHERE id = ?", (entity.id,)
    ) is not None
    assert db.query_one(
        f"SELECT COUNT(*) AS n FROM {link_table} WHERE tag_id = ?", (tag.id,)
    )["n"] == 0
    assert taxonomy_repository.get_tag(tag.id) is None
    assert db.query_all("PRAGMA foreign_key_check") == []


def test_tag_delete_failure_rolls_back_all_unlinks(
    db,
    service,
    goal_service,
    recurring_service,
    taxonomy_service,
    taxonomy_repository,
):
    tag = taxonomy_service.create_tag("回滚标签")
    targets = [
        _create_scoped_object(
            scope,
            service,
            goal_service,
            recurring_service,
            tag_ids=(tag.id,),
        )
        for scope in ("task", "goal", "recurrence")
    ]
    with db.transaction() as conn:
        conn.execute(
            f"""
            CREATE TRIGGER force_tag_delete_failure
            BEFORE DELETE ON tags
            WHEN OLD.id = {tag.id}
            BEGIN
                SELECT RAISE(ABORT, 'forced tag delete failure');
            END
            """
        )

    with pytest.raises(DatabaseError):
        taxonomy_service.delete_tag(tag.id)

    assert taxonomy_repository.get_tag(tag.id) == tag
    for scope, (table, entity) in zip(
        ("task", "goal", "recurrence"), targets, strict=True
    ):
        assert db.query_one(
            f"SELECT id FROM {table} WHERE id = ?", (entity.id,)
        ) is not None
        assert taxonomy_repository.tag_ids_for(scope, entity.id) == [tag.id]
    assert db.query_all("PRAGMA foreign_key_check") == []


def test_v9_upgrade_preserves_data_and_creates_pre_migration_backup(tmp_path):
    database = Database(tmp_path / "upgrade_v9.db")
    database.connect()
    with database.transaction() as conn:
        conn.execute(
            "CREATE TABLE schema_migrations ("
            "version INTEGER PRIMARY KEY, "
            "description TEXT NOT NULL, "
            "applied_at TEXT NOT NULL)"
        )

        for migration in MIGRATIONS:
            if migration.version > 9:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-01-01 00:00:00"),
            )
        conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at, original_due_date,
                original_due_time, delay_count, planned_date, planned_time,
                recurrence_rule_id, recurrence_occurrence_date,
                is_recurrence_override
            ) VALUES (
                '旧任务', '', '2026-07-21', NULL, 3, 'pending',
                '2026-07-20 10:00:00', '2026-07-20 10:00:00', NULL,
                NULL, NULL, 0, NULL, NULL, NULL, NULL, 0
            )
            """
        )
        rule_id = conn.execute(
            """
            INSERT INTO recurrence_rules (
                title, description, importance, recurrence_type,
                start_date, end_date, weekly_days_json, monthly_day,
                planned_time, due_offset_days, due_time, status,
                created_at, updated_at, paused_at, archived_at
            ) VALUES (
                '旧每周规则', '', 3, 'weekly',
                '2026-07-01', NULL, '[2, 4]', NULL,
                NULL, 0, NULL, 'active',
                '2026-07-01 00:00:00', '2026-07-01 00:00:00', NULL, NULL
            )
            """
        ).lastrowid
        conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at, original_due_date,
                original_due_time, delay_count, planned_date, planned_time,
                recurrence_rule_id, recurrence_occurrence_date,
                is_recurrence_override
            ) VALUES (
                '旧周期实例', '', '2026-07-22', NULL, 3, 'pending',
                '2026-07-01 00:00:00', '2026-07-01 00:00:00', NULL,
                NULL, NULL, 0, NULL, NULL, ?, '2026-07-22', 0
            )
            """,
            (rule_id,),
        )

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)
    row = database.query_one(
        "SELECT title, category_id FROM tasks WHERE title = '旧任务'"
    )
    assert row["title"] == "旧任务" and row["category_id"] is None
    rule = database.query_one(
        "SELECT weekly_days_json, category_id FROM recurrence_rules WHERE id = ?",
        (rule_id,),
    )
    assert rule["weekly_days_json"] == "[2, 4]"
    assert rule["category_id"] is None
    instance = database.query_one(
        "SELECT recurrence_rule_id, recurrence_occurrence_date, category_id "
        "FROM tasks WHERE title = '旧周期实例'"
    )
    assert instance["recurrence_rule_id"] == rule_id
    assert instance["recurrence_occurrence_date"] == "2026-07-22"
    assert instance["category_id"] is None
    backups = list((tmp_path / "migration_backups").glob("*.sqlite3"))
    assert len(backups) == 1
    backup = Database(backups[0])
    backup.connect()
    assert get_current_version(backup) == 9
    assert backup.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 2
    assert backup.query_one(
        "SELECT weekly_days_json FROM recurrence_rules WHERE id = ?", (rule_id,)
    )["weekly_days_json"] == "[2, 4]"
    backup.close()
    database.close()
