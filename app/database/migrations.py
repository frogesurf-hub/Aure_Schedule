"""数据库迁移框架。

版本记录在 schema_migrations 表中。新增结构只通过版本迁移补齐，
保留已有 tasks 数据，且 apply_migrations() 可安全重复调用。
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

_ADD_ORIGINAL_DUE_DATE = "ALTER TABLE tasks ADD COLUMN original_due_date TEXT"
_ADD_ORIGINAL_DUE_TIME = "ALTER TABLE tasks ADD COLUMN original_due_time TEXT"
_ADD_DELAY_COUNT = (
    "ALTER TABLE tasks ADD COLUMN delay_count INTEGER NOT NULL DEFAULT 0"
)

_CREATE_DELAY_HISTORY_TABLE = """
CREATE TABLE IF NOT EXISTS task_delay_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id       INTEGER NOT NULL,
    old_due_date  TEXT NOT NULL,
    old_due_time  TEXT,
    new_due_date  TEXT NOT NULL,
    new_due_time  TEXT,
    delayed_at    TEXT NOT NULL,
    delay_reason  TEXT,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
)
"""

_CREATE_DELAY_HISTORY_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_delay_history_task_time
ON task_delay_history(task_id, delayed_at DESC)
"""

_CREATE_OVERDUE_EVENTS_TABLE = """
CREATE TABLE IF NOT EXISTS task_overdue_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id             INTEGER NOT NULL,
    due_date_snapshot   TEXT NOT NULL,
    due_time_snapshot   TEXT,
    detected_at         TEXT NOT NULL,
    resolved_at         TEXT,
    resolution_type     TEXT
                        CHECK (resolution_type IN ('completed', 'postponed')),
    created_at          TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
)
"""

# 普通 UNIQUE 约束会把多个 NULL 视为不同值；COALESCE 确保无截止时间的
# 同一任务、同一截止日期版本也只能生成一条逾期事件。
_CREATE_OVERDUE_UNIQUE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_overdue_due_version
ON task_overdue_events(
    task_id, due_date_snapshot, COALESCE(due_time_snapshot, '')
)
"""

_CREATE_OVERDUE_OPEN_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_overdue_open
ON task_overdue_events(task_id, resolved_at)
"""

_CREATE_GOALS_TABLE = """
CREATE TABLE IF NOT EXISTS goals (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    goal_type       TEXT NOT NULL
                    CHECK (goal_type IN ('year', 'semester', 'month', 'week')),
    start_date      TEXT NOT NULL,
    end_date        TEXT NOT NULL,
    progress        INTEGER NOT NULL DEFAULT 0
                    CHECK (progress BETWEEN 0 AND 100),
    status          TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'completed', 'archived')),
    completion_note TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    completed_at    TEXT,
    archived_at     TEXT,
    CHECK (start_date <= end_date)
)
"""

_CREATE_GOALS_TYPE_INDEX = """
CREATE INDEX IF NOT EXISTS idx_goals_type ON goals(goal_type)
"""

_CREATE_GOALS_STATUS_INDEX = """
CREATE INDEX IF NOT EXISTS idx_goals_status ON goals(status)
"""

_CREATE_GOALS_END_DATE_INDEX = """
CREATE INDEX IF NOT EXISTS idx_goals_end_date ON goals(end_date)
"""

_CREATE_TASK_GOAL_LINKS_TABLE = """
CREATE TABLE IF NOT EXISTS task_goal_links (
    task_id INTEGER NOT NULL,
    goal_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, goal_id),
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE,
    FOREIGN KEY (goal_id) REFERENCES goals(id) ON DELETE CASCADE
)
"""

_CREATE_TASK_GOAL_LINKS_TASK_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_goal_links_task_id
ON task_goal_links(task_id)
"""

_CREATE_TASK_GOAL_LINKS_GOAL_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_goal_links_goal_id
ON task_goal_links(goal_id)
"""

_CREATE_TASK_DEPENDENCIES_TABLE = """
CREATE TABLE IF NOT EXISTS task_dependencies (
    predecessor_task_id INTEGER NOT NULL,
    successor_task_id   INTEGER NOT NULL,
    created_at          TEXT NOT NULL,
    PRIMARY KEY (predecessor_task_id, successor_task_id),
    CHECK (predecessor_task_id <> successor_task_id),
    FOREIGN KEY (predecessor_task_id) REFERENCES tasks(id) ON DELETE CASCADE,
    FOREIGN KEY (successor_task_id) REFERENCES tasks(id) ON DELETE CASCADE
)
"""

_CREATE_TASK_DEPENDENCIES_PRED_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_dependencies_predecessor
ON task_dependencies(predecessor_task_id)
"""

_CREATE_TASK_DEPENDENCIES_SUCC_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_dependencies_successor
ON task_dependencies(successor_task_id)
"""

# v0.5：计划安排字段。planned_date / planned_time 与截止字段严格分离，
# 只服务于日历计划，绝不参与逾期、延期判定；旧任务默认 NULL。
_ADD_PLANNED_DATE = "ALTER TABLE tasks ADD COLUMN planned_date TEXT"
_ADD_PLANNED_TIME = "ALTER TABLE tasks ADD COLUMN planned_time TEXT"

_CREATE_TASKS_PLANNED_DATE_INDEX = """
CREATE INDEX IF NOT EXISTS idx_tasks_planned_date
ON tasks(planned_date)
"""

_CREATE_TASKS_PLANNED_DATE_TIME_INDEX = """
CREATE INDEX IF NOT EXISTS idx_tasks_planned_date_time
ON tasks(planned_date, planned_time)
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
    Migration(
        version=2,
        description="增加任务延期历史与逾期事件记录",
        statements=(
            _ADD_ORIGINAL_DUE_DATE,
            _ADD_ORIGINAL_DUE_TIME,
            _ADD_DELAY_COUNT,
            _CREATE_DELAY_HISTORY_TABLE,
            _CREATE_DELAY_HISTORY_INDEX,
            _CREATE_OVERDUE_EVENTS_TABLE,
            _CREATE_OVERDUE_UNIQUE_INDEX,
            _CREATE_OVERDUE_OPEN_INDEX,
        ),
    ),
    Migration(
        version=3,
        description="创建目标中心数据表",
        statements=(
            _CREATE_GOALS_TABLE,
            _CREATE_GOALS_TYPE_INDEX,
            _CREATE_GOALS_STATUS_INDEX,
            _CREATE_GOALS_END_DATE_INDEX,
        ),
    ),
    Migration(
        version=4,
        description="增加任务与目标多对多关联",
        statements=(
            _CREATE_TASK_GOAL_LINKS_TABLE,
            _CREATE_TASK_GOAL_LINKS_TASK_INDEX,
            _CREATE_TASK_GOAL_LINKS_GOAL_INDEX,
        ),
    ),
    Migration(
        version=5,
        description="创建任务依赖关系表",
        statements=(
            _CREATE_TASK_DEPENDENCIES_TABLE,
            _CREATE_TASK_DEPENDENCIES_PRED_INDEX,
            _CREATE_TASK_DEPENDENCIES_SUCC_INDEX,
        ),
    ),
    Migration(
        version=6,
        description="任务增加计划日期与计划时间",
        statements=(
            _ADD_PLANNED_DATE,
            _ADD_PLANNED_TIME,
            _CREATE_TASKS_PLANNED_DATE_INDEX,
            _CREATE_TASKS_PLANNED_DATE_TIME_INDEX,
        ),
    ),
)


def get_current_version(db: Database) -> int:
    row = db.query_one("SELECT MAX(version) AS version FROM schema_migrations")
    if row is None or row["version"] is None:
        return 0
    return int(row["version"])


def apply_migrations(db: Database) -> None:
    """应用所有未执行的迁移；每个版本均在独立事务中原子执行。"""
    with db.transaction() as conn:
        conn.execute(_CREATE_MIGRATIONS_TABLE)

    current = get_current_version(db)
    for migration in sorted(MIGRATIONS, key=lambda item: item.version):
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
        current = migration.version
        logger.info(
            "已应用迁移 v%s: %s", migration.version, migration.description
        )