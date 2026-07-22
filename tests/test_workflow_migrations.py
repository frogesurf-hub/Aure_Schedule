"""Schema v11 workflow migration safety tests."""
from __future__ import annotations

import sqlite3

import pytest

from app.database.connection import Database, DatabaseError
from app.database import migrations
from app.database.migrations import (
    MIGRATIONS,
    Migration,
    apply_migrations,
    get_current_version,
)


def _apply_through(db: Database, version: int) -> None:
    with db.transaction() as conn:
        conn.execute(migrations._CREATE_MIGRATIONS_TABLE)
    for migration in MIGRATIONS:
        if migration.version > version:
            break
        with db.transaction() as conn:
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-07-22 09:00:00"),
            )


def _legacy_v10(tmp_path) -> Database:
    db = Database(tmp_path / "workflow_legacy_v10.sqlite3")
    db.connect()
    _apply_through(db, 10)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO categories (id, name, created_at, updated_at) "
            "VALUES (7, '开发', '2026-07-22 09:00:00', '2026-07-22 09:00:00')"
        )
        for task_id, title in ((41, "前置"), (52, "后续")):
            conn.execute(
                """
                INSERT INTO tasks
                    (id, title, description, due_date, importance, status,
                     created_at, updated_at, category_id)
                VALUES (?, ?, '', '2026-08-01', 3, 'pending',
                        '2026-07-22 09:00:00', '2026-07-22 09:00:00', 7)
                """,
                (task_id, title),
            )
        conn.execute(
            "INSERT INTO task_dependencies VALUES (41, 52, '2026-07-22 09:00:00')"
        )
    return db


def test_v10_upgrade_creates_workflow_tables_and_preserves_data(tmp_path):
    db = _legacy_v10(tmp_path)
    try:
        apply_migrations(db)
        assert get_current_version(db) == 11
        tables = {
            row["name"]
            for row in db.query_all(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"workflow_node_positions", "workflow_view_state"} <= tables
        assert [row["id"] for row in db.query_all("SELECT id FROM tasks ORDER BY id")] == [
            41, 52
        ]
        edge = db.query_one(
            "SELECT predecessor_task_id, successor_task_id FROM task_dependencies"
        )
        assert tuple(edge) == (41, 52)
        assert db.query_one("SELECT name FROM categories WHERE id=7")["name"] == "开发"

        columns = {
            row["name"]
            for row in db.query_all("PRAGMA table_info(workflow_node_positions)")
        }
        assert columns == {"task_id", "x", "y", "updated_at"}
        foreign_keys = db.query_all(
            "PRAGMA foreign_key_list(workflow_node_positions)"
        )
        assert {(row["table"], row["from"], row["on_delete"]) for row in foreign_keys} == {
            ("tasks", "task_id", "CASCADE")
        }
        assert db.query_all("PRAGMA foreign_key_check") == []
    finally:
        db.close()


def test_upgrade_creates_readable_v10_backup_and_is_idempotent(tmp_path):
    db = _legacy_v10(tmp_path)
    try:
        apply_migrations(db)
        backups = list((tmp_path / "migration_backups").glob("*.sqlite3"))
        assert len(backups) == 1
        backup = sqlite3.connect(backups[0])
        try:
            assert backup.execute(
                "SELECT MAX(version) FROM schema_migrations"
            ).fetchone()[0] == 10
            assert backup.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 2
        finally:
            backup.close()

        apply_migrations(db)
        assert db.query_one(
            "SELECT COUNT(*) AS n FROM schema_migrations WHERE version = 11"
        )["n"] == 1
        assert len(list((tmp_path / "migration_backups").glob("*.sqlite3"))) == 1
    finally:
        db.close()


def test_failed_v11_rolls_back_every_statement(tmp_path, monkeypatch):
    db = _legacy_v10(tmp_path)
    original_v11 = next(item for item in MIGRATIONS if item.version == 11)
    broken_v11 = Migration(
        version=11,
        description="broken workflow migration",
        statements=(original_v11.statements[0], "THIS IS NOT VALID SQL"),
    )
    monkeypatch.setattr(
        migrations,
        "MIGRATIONS",
        tuple(item for item in MIGRATIONS if item.version < 11) + (broken_v11,),
    )
    try:
        with pytest.raises(DatabaseError):
            apply_migrations(db)
        assert get_current_version(db) == 10
        assert db.query_one(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='workflow_node_positions'"
        ) is None
        assert db.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 2
        assert db.query_one("SELECT COUNT(*) AS n FROM task_dependencies")["n"] == 1
    finally:
        db.close()

