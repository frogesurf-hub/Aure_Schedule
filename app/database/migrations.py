"""数据库迁移框架。

版本记录在 schema_migrations 表中。未来加字段、加表时，
只需向 MIGRATIONS 追加新的 Migration（版本号递增），启动时自动补齐。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.database.connection import Database
from app.utils.logger import get_logger

logger = get_logger("database.migrations")

_CREATE_MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at  TEXT NOT NULL
)
"""

_CREATE_TASKS_TABLE = """
CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    due_date     TEXT NOT NULL,
    due_time     TEXT,
    importance   INTEGER NOT NULL DEFAULT 3
                 CHECK (importance BETWEEN 1 AND 5),
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'completed')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    completed_at TEXT
)
"""


@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        description="创建任务表",
        statements=(_CREATE_TASKS_TABLE,),
    ),
)


def get_current_version(db: Database) -> int:
    row = db.query_one("SELECT MAX(version) AS version FROM schema_migrations")
    if row is None or row["version"] is None:
        return 0
    return int(row["version"])


def apply_migrations(db: Database) -> None:
    """应用所有未执行的迁移，可重复调用（幂等）。"""
    with db.transaction() as conn:
        conn.execute(_CREATE_MIGRATIONS_TABLE)

    current = get_current_version(db)
    for migration in sorted(MIGRATIONS, key=lambda m: m.version):
        if migration.version <= current:
            continue
        with db.transaction() as conn:
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version, description, applied_at)"
                " VALUES (?, ?, ?)",
                (
                    migration.version,
                    migration.description,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
        logger.info(
            "已应用迁移 v%s: %s", migration.version, migration.description
        )
