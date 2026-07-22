"""数据库迁移框架。

版本记录在 schema_migrations 表中。新增结构只通过版本迁移补齐，
保留已有 tasks 数据，且 apply_migrations() 可安全重复调用。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.config.paths import get_backups_dir, get_database_path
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

# v0.6：周期任务。规则（模板）与任务实例分离；实例仍是普通任务。
_CREATE_RECURRENCE_RULES_TABLE = """
CREATE TABLE IF NOT EXISTS recurrence_rules (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    title            TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    importance       INTEGER NOT NULL DEFAULT 3
                     CHECK (importance BETWEEN 1 AND 5),
    recurrence_type  TEXT NOT NULL
                     CHECK (recurrence_type IN ('daily', 'weekly', 'monthly')),
    start_date       TEXT NOT NULL,
    end_date         TEXT,
    weekly_days_json TEXT,
    monthly_day      INTEGER
                     CHECK (monthly_day IS NULL
                            OR monthly_day BETWEEN 1 AND 31),
    planned_time     TEXT,
    due_offset_days  INTEGER NOT NULL DEFAULT 0
                     CHECK (due_offset_days >= 0),
    due_time         TEXT,
    status           TEXT NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active', 'paused', 'archived')),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    paused_at        TEXT,
    archived_at      TEXT,
    CHECK (end_date IS NULL OR start_date <= end_date)
)
"""

_CREATE_RECURRENCE_RULES_STATUS_INDEX = """
CREATE INDEX IF NOT EXISTS idx_recurrence_rules_status
ON recurrence_rules(status)
"""

_CREATE_RECURRENCE_RULES_DATES_INDEX = """
CREATE INDEX IF NOT EXISTS idx_recurrence_rules_dates
ON recurrence_rules(start_date, end_date)
"""

_CREATE_RECURRENCE_RULE_GOAL_LINKS_TABLE = """
CREATE TABLE IF NOT EXISTS recurrence_rule_goal_links (
    rule_id    INTEGER NOT NULL,
    goal_id    INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (rule_id, goal_id),
    FOREIGN KEY (rule_id) REFERENCES recurrence_rules(id) ON DELETE CASCADE,
    FOREIGN KEY (goal_id) REFERENCES goals(id) ON DELETE CASCADE
)
"""

_CREATE_RECURRENCE_RULE_GOAL_LINKS_GOAL_INDEX = """
CREATE INDEX IF NOT EXISTS idx_recurrence_rule_goal_links_goal
ON recurrence_rule_goal_links(goal_id)
"""

# “跳过本次”：删除实例前登记例外，生成器绝不重生成该日期
_CREATE_RECURRENCE_EXCEPTIONS_TABLE = """
CREATE TABLE IF NOT EXISTS recurrence_exceptions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id         INTEGER NOT NULL,
    occurrence_date TEXT NOT NULL,
    exception_type  TEXT NOT NULL DEFAULT 'skip'
                    CHECK (exception_type IN ('skip')),
    created_at      TEXT NOT NULL,
    note            TEXT,
    UNIQUE (rule_id, occurrence_date),
    FOREIGN KEY (rule_id) REFERENCES recurrence_rules(id) ON DELETE CASCADE
)
"""

_ADD_TASK_RECURRENCE_RULE_ID = (
    "ALTER TABLE tasks ADD COLUMN recurrence_rule_id INTEGER"
)
_ADD_TASK_RECURRENCE_OCCURRENCE = (
    "ALTER TABLE tasks ADD COLUMN recurrence_occurrence_date TEXT"
)
_ADD_TASK_RECURRENCE_OVERRIDE = (
    "ALTER TABLE tasks ADD COLUMN is_recurrence_override"
    " INTEGER NOT NULL DEFAULT 0"
)

# 部分唯一索引：同一规则同一天最多一个实例（普通任务不受影响）
_CREATE_TASKS_RECURRENCE_UNIQUE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_recurrence_occurrence
ON tasks(recurrence_rule_id, recurrence_occurrence_date)
WHERE recurrence_rule_id IS NOT NULL
"""

_CREATE_TASKS_RECURRENCE_RULE_INDEX = """
CREATE INDEX IF NOT EXISTS idx_tasks_recurrence_rule
ON tasks(recurrence_rule_id)
WHERE recurrence_rule_id IS NOT NULL
"""

# v0.8：提醒递送去重表。快照 due_date/due_time，使任务延期或改截止后
# 能获得新的提醒资格，旧记录不会永久抑制新提醒。
_CREATE_REMINDER_DELIVERIES_TABLE = """
CREATE TABLE IF NOT EXISTS task_reminder_deliveries (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id            INTEGER NOT NULL,
    reminder_kind      TEXT NOT NULL
                       CHECK (reminder_kind IN (
                           'startup_due_today', 'startup_due_soon',
                           'nightly_due_soon', 'due_day_slot')),
    reminder_date      TEXT NOT NULL,
    reminder_slot      TEXT NOT NULL DEFAULT '',
    due_date_snapshot  TEXT NOT NULL,
    due_time_snapshot  TEXT NOT NULL DEFAULT '',
    delivered_at       TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
)
"""

_CREATE_REMINDER_DELIVERIES_UNIQUE_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_reminder_delivery
ON task_reminder_deliveries(
    task_id, reminder_kind, reminder_date, reminder_slot,
    due_date_snapshot, due_time_snapshot
)
"""

# v0.9：周总结与任务复盘。只记录统计快照与手写文字，
# 绝不反向修改任务、目标、周期或提醒数据。
_CREATE_WEEKLY_REVIEWS_TABLE = """
CREATE TABLE IF NOT EXISTS weekly_reviews (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start     TEXT NOT NULL,
    week_end       TEXT NOT NULL,
    summary_text   TEXT NOT NULL DEFAULT '',
    wins_text      TEXT NOT NULL DEFAULT '',
    problems_text  TEXT NOT NULL DEFAULT '',
    next_week_text TEXT NOT NULL DEFAULT '',
    snapshot_json  TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (week_start, week_end)
)
"""

_CREATE_WEEKLY_REVIEWS_WEEK_INDEX = """
CREATE INDEX IF NOT EXISTS idx_weekly_reviews_week
ON weekly_reviews(week_start)
"""

_CREATE_TASK_REFLECTIONS_TABLE = """
CREATE TABLE IF NOT EXISTS task_reflections (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id          INTEGER NOT NULL,
    reflection_type  TEXT NOT NULL
                     CHECK (reflection_type IN (
                         'overdue', 'postponed', 'skipped',
                         'unfinished', 'manual')),
    week_start       TEXT,
    week_end         TEXT,
    reason_text      TEXT NOT NULL DEFAULT '',
    lesson_text      TEXT NOT NULL DEFAULT '',
    next_action_text TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
)
"""

_CREATE_TASK_REFLECTIONS_TASK_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_reflections_task
ON task_reflections(task_id)
"""

_CREATE_TASK_REFLECTIONS_WEEK_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_reflections_week
ON task_reflections(week_start, week_end)
"""

# v1.3: shared categories and tags for tasks, goals, and recurrence templates.
# Deleting a category falls back to uncategorized; deleting a tag only removes
# associations and never deletes a business entity.
_CREATE_CATEGORIES_TABLE = """
CREATE TABLE IF NOT EXISTS categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL COLLATE NOCASE UNIQUE
               CHECK (length(trim(name)) > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_CREATE_TAGS_TABLE = """
CREATE TABLE IF NOT EXISTS tags (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL COLLATE NOCASE UNIQUE
               CHECK (length(trim(name)) > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_ADD_TASK_CATEGORY_ID = (
    "ALTER TABLE tasks ADD COLUMN category_id INTEGER "
    "REFERENCES categories(id) ON DELETE SET NULL"
)
_ADD_GOAL_CATEGORY_ID = (
    "ALTER TABLE goals ADD COLUMN category_id INTEGER "
    "REFERENCES categories(id) ON DELETE SET NULL"
)
_ADD_RECURRENCE_RULE_CATEGORY_ID = (
    "ALTER TABLE recurrence_rules ADD COLUMN category_id INTEGER "
    "REFERENCES categories(id) ON DELETE SET NULL"
)

_CREATE_TASKS_CATEGORY_INDEX = """
CREATE INDEX IF NOT EXISTS idx_tasks_category_id ON tasks(category_id)
"""
_CREATE_GOALS_CATEGORY_INDEX = """
CREATE INDEX IF NOT EXISTS idx_goals_category_id ON goals(category_id)
"""
_CREATE_RECURRENCE_RULES_CATEGORY_INDEX = """
CREATE INDEX IF NOT EXISTS idx_recurrence_rules_category_id
ON recurrence_rules(category_id)
"""

_CREATE_TASK_TAG_LINKS_TABLE = """
CREATE TABLE IF NOT EXISTS task_tag_links (
    task_id    INTEGER NOT NULL,
    tag_id     INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, tag_id),
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
)
"""

_CREATE_GOAL_TAG_LINKS_TABLE = """
CREATE TABLE IF NOT EXISTS goal_tag_links (
    goal_id    INTEGER NOT NULL,
    tag_id     INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (goal_id, tag_id),
    FOREIGN KEY (goal_id) REFERENCES goals(id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
)
"""

_CREATE_RECURRENCE_RULE_TAG_LINKS_TABLE = """
CREATE TABLE IF NOT EXISTS recurrence_rule_tag_links (
    rule_id    INTEGER NOT NULL,
    tag_id     INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (rule_id, tag_id),
    FOREIGN KEY (rule_id) REFERENCES recurrence_rules(id) ON DELETE CASCADE,
    FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
)
"""

_CREATE_TASK_TAG_LINKS_TAG_INDEX = """
CREATE INDEX IF NOT EXISTS idx_task_tag_links_tag_id ON task_tag_links(tag_id)
"""
_CREATE_GOAL_TAG_LINKS_TAG_INDEX = """
CREATE INDEX IF NOT EXISTS idx_goal_tag_links_tag_id ON goal_tag_links(tag_id)
"""
_CREATE_RECURRENCE_RULE_TAG_LINKS_TAG_INDEX = """
CREATE INDEX IF NOT EXISTS idx_recurrence_rule_tag_links_tag_id
ON recurrence_rule_tag_links(tag_id)
"""

_CREATE_WORKFLOW_NODE_POSITIONS_TABLE = """
CREATE TABLE IF NOT EXISTS workflow_node_positions (
    task_id    INTEGER PRIMARY KEY,
    x          REAL NOT NULL,
    y          REAL NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
)
"""

_CREATE_WORKFLOW_VIEW_STATE_TABLE = """
CREATE TABLE IF NOT EXISTS workflow_view_state (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    zoom       REAL NOT NULL DEFAULT 1.0
                    CHECK (zoom >= 0.4 AND zoom <= 2.0),
    center_x   REAL NOT NULL DEFAULT 0.0,
    center_y   REAL NOT NULL DEFAULT 0.0,
    updated_at TEXT NOT NULL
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
    Migration(
        version=7,
        description="创建周期任务规则、目标关联、例外表与任务周期字段",
        statements=(
            _CREATE_RECURRENCE_RULES_TABLE,
            _CREATE_RECURRENCE_RULES_STATUS_INDEX,
            _CREATE_RECURRENCE_RULES_DATES_INDEX,
            _CREATE_RECURRENCE_RULE_GOAL_LINKS_TABLE,
            _CREATE_RECURRENCE_RULE_GOAL_LINKS_GOAL_INDEX,
            _CREATE_RECURRENCE_EXCEPTIONS_TABLE,
            _ADD_TASK_RECURRENCE_RULE_ID,
            _ADD_TASK_RECURRENCE_OCCURRENCE,
            _ADD_TASK_RECURRENCE_OVERRIDE,
            _CREATE_TASKS_RECURRENCE_UNIQUE_INDEX,
            _CREATE_TASKS_RECURRENCE_RULE_INDEX,
        ),
    ),
    Migration(
        version=8,
        description="创建提醒递送去重表",
        statements=(
            _CREATE_REMINDER_DELIVERIES_TABLE,
            _CREATE_REMINDER_DELIVERIES_UNIQUE_INDEX,
        ),
    ),
    Migration(
        version=9,
        description="创建周总结与任务复盘表",
        statements=(
            _CREATE_WEEKLY_REVIEWS_TABLE,
            _CREATE_WEEKLY_REVIEWS_WEEK_INDEX,
            _CREATE_TASK_REFLECTIONS_TABLE,
            _CREATE_TASK_REFLECTIONS_TASK_INDEX,
            _CREATE_TASK_REFLECTIONS_WEEK_INDEX,
        ),
    ),
    Migration(
        version=10,
        description="增加任务、目标与周期模板的分类和标签",
        statements=(
            _CREATE_CATEGORIES_TABLE,
            _CREATE_TAGS_TABLE,
            _ADD_TASK_CATEGORY_ID,
            _ADD_GOAL_CATEGORY_ID,
            _ADD_RECURRENCE_RULE_CATEGORY_ID,
            _CREATE_TASKS_CATEGORY_INDEX,
            _CREATE_GOALS_CATEGORY_INDEX,
            _CREATE_RECURRENCE_RULES_CATEGORY_INDEX,
            _CREATE_TASK_TAG_LINKS_TABLE,
            _CREATE_GOAL_TAG_LINKS_TABLE,
            _CREATE_RECURRENCE_RULE_TAG_LINKS_TABLE,
            _CREATE_TASK_TAG_LINKS_TAG_INDEX,
            _CREATE_GOAL_TAG_LINKS_TAG_INDEX,
            _CREATE_RECURRENCE_RULE_TAG_LINKS_TAG_INDEX,
        ),
    ),
    Migration(
        version=11,
        description="Add workflow canvas positions and view state",
        statements=(
            _CREATE_WORKFLOW_NODE_POSITIONS_TABLE,
            _CREATE_WORKFLOW_VIEW_STATE_TABLE,
        ),
    ),
)


def get_current_version(db: Database) -> int:
    row = db.query_one("SELECT MAX(version) AS version FROM schema_migrations")
    if row is None or row["version"] is None:
        return 0
    return int(row["version"])


def _migration_backup_directory(db: Database) -> Path:
    """Use the normal backup root for the user DB and a local path for tests."""
    try:
        is_user_database = db.path.resolve() == get_database_path().resolve()
    except OSError:
        is_user_database = False
    if is_user_database:
        return get_backups_dir() / "migration"
    return db.path.parent / "migration_backups"


def _has_existing_schema(db: Database) -> bool:
    return db.query_one(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite_%' LIMIT 1"
    ) is not None


def _schema_migrations_exists(db: Database) -> bool:
    return db.query_one(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' "
        "AND name = 'schema_migrations'"
    ) is not None


def _backup_before_migration(db: Database, current: int, target: int) -> Path:
    directory = _migration_backup_directory(db)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destination = directory / (
        f"{db.path.stem}_schema_v{current}_before_v{target}_{stamp}.sqlite3"
    )
    db.backup_to(destination)
    logger.info("迁移前数据库备份已创建: %s", destination)
    return destination


def apply_migrations(db: Database) -> None:
    """应用所有未执行的迁移；每个版本均在独立事务中原子执行。"""
    latest = max((migration.version for migration in MIGRATIONS), default=0)
    had_schema = _has_existing_schema(db)
    current = get_current_version(db) if _schema_migrations_exists(db) else 0
    if had_schema and current < latest:
        # A failed backup blocks migration so the original remains authoritative.
        _backup_before_migration(db, current, latest)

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