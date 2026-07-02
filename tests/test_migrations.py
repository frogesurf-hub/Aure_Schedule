"""v0.1 -> v0.2 迁移与幂等性测试。"""
from __future__ import annotations

from app.database.connection import Database
from app.database.migrations import apply_migrations, get_current_version


def test_migrations_applied(db):
    assert get_current_version(db) == 2
    table_names = {
        row["name"] for row in db.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {"tasks", "task_delay_history", "task_overdue_events"} <= table_names


def test_v01_schema_upgrades_without_losing_tasks(tmp_path):
    database = Database(tmp_path / "upgrade.db")
    database.connect()
    with database.transaction() as conn:
        conn.execute(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                due_date TEXT NOT NULL,
                due_time TEXT,
                importance INTEGER NOT NULL DEFAULT 3,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO schema_migrations VALUES (1, '创建任务表', '2026-01-01 00:00:00')"
        )
        conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance,
                status, created_at, updated_at, completed_at
            ) VALUES ('旧任务', '', '2026-07-03', NULL, 3, 'pending',
                      '2026-07-01 10:00:00', '2026-07-01 10:00:00', NULL)
            """
        )

    apply_migrations(database)
    assert get_current_version(database) == 2
    row = database.query_one("SELECT * FROM tasks WHERE title = '旧任务'")
    assert row is not None
    assert row["original_due_date"] is None
    assert row["original_due_time"] is None
    assert row["delay_count"] == 0
    tables = {
        item["name"] for item in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert "task_delay_history" in tables
    assert "task_overdue_events" in tables

    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [1, 2]
    assert database.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1
    database.close()


def test_migrations_are_idempotent(db):
    apply_migrations(db)
    apply_migrations(db)
    assert get_current_version(db) == 2
    rows = db.query_all("SELECT version FROM schema_migrations ORDER BY version")
    assert [row["version"] for row in rows] == [1, 2]


def test_v2_indexes_and_foreign_keys_exist(db):
    indexes = {
        row["name"] for row in db.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    assert "idx_task_delay_history_task_time" in indexes
    assert "uq_task_overdue_due_version" in indexes
    assert "idx_task_overdue_open" in indexes
    fk_history = db.query_all("PRAGMA foreign_key_list(task_delay_history)")
    fk_overdue = db.query_all("PRAGMA foreign_key_list(task_overdue_events)")
    assert fk_history[0]["table"] == "tasks"
    assert fk_history[0]["on_delete"] == "CASCADE"
    assert fk_overdue[0]["table"] == "tasks"


def test_migration_records_metadata(db):
    rows = db.query_all(
        "SELECT version, description, applied_at FROM schema_migrations ORDER BY version"
    )
    assert [row["version"] for row in rows] == [1, 2]
    assert all(row["description"] and row["applied_at"] for row in rows)