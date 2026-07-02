"""迁移框架测试。"""
from __future__ import annotations

from app.database.migrations import apply_migrations, get_current_version


def test_migrations_applied(db):
    assert get_current_version(db) == 1
    row = db.query_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'tasks'"
    )
    assert row is not None


def test_migrations_are_idempotent(db):
    apply_migrations(db)
    apply_migrations(db)
    assert get_current_version(db) == 1
    rows = db.query_all("SELECT version FROM schema_migrations")
    assert [r["version"] for r in rows] == [1]


def test_migration_records_metadata(db):
    row = db.query_one(
        "SELECT description, applied_at FROM schema_migrations WHERE version = 1"
    )
    assert row["description"]
    assert row["applied_at"]
