"""历史版本迁移与幂等性测试（v0.1 起逐版升级）。"""
from __future__ import annotations

from app.database.connection import Database
from app.database.migrations import MIGRATIONS, apply_migrations, get_current_version


def test_migrations_applied(db):
    assert get_current_version(db) == max(item.version for item in MIGRATIONS)
    table_names = {
        row["name"] for row in db.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {
        "tasks", "task_delay_history", "task_overdue_events", "goals",
        "task_goal_links", "task_dependencies",
    } <= table_names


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
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)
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
    ) ] == [item.version for item in MIGRATIONS]
    assert database.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1
    database.close()


def test_migrations_are_idempotent(db):
    apply_migrations(db)
    apply_migrations(db)
    assert get_current_version(db) == max(item.version for item in MIGRATIONS)
    rows = db.query_all("SELECT version FROM schema_migrations ORDER BY version")
    assert [row["version"] for row in rows ] == [item.version for item in MIGRATIONS]


def test_v2_indexes_and_foreign_keys_exist(db):
    indexes = {
        row["name"] for row in db.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    assert "idx_task_delay_history_task_time" in indexes
    assert "uq_task_overdue_due_version" in indexes
    assert "idx_task_overdue_open" in indexes
    assert "idx_goals_type" in indexes
    assert "idx_goals_status" in indexes
    assert "idx_goals_end_date" in indexes
    assert "idx_task_goal_links_task_id" in indexes
    assert "idx_task_goal_links_goal_id" in indexes
    fk_history = db.query_all("PRAGMA foreign_key_list(task_delay_history)")
    fk_overdue = db.query_all("PRAGMA foreign_key_list(task_overdue_events)")
    assert fk_history[0]["table"] == "tasks"
    assert fk_history[0]["on_delete"] == "CASCADE"
    assert fk_overdue[0]["table"] == "tasks"

    fk_links = db.query_all("PRAGMA foreign_key_list(task_goal_links)")
    assert {(row["table"], row["on_delete"]) for row in fk_links} == {
        ("tasks", "CASCADE"),
        ("goals", "CASCADE"),
    }
    pk = db.query_all("PRAGMA table_info(task_goal_links)")
    assert [row["name"] for row in pk if row["pk"]] == ["task_id", "goal_id"]


def test_v4_dependency_indexes_and_constraints(db):
    indexes = {
        row["name"] for row in db.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    assert "idx_task_dependencies_predecessor" in indexes
    assert "idx_task_dependencies_successor" in indexes

    fk_rows = db.query_all("PRAGMA foreign_key_list(task_dependencies)")
    assert {(row["table"], row["on_delete"]) for row in fk_rows} == {
        ("tasks", "CASCADE"),
    }
    pk = db.query_all("PRAGMA table_info(task_dependencies)")
    assert [row["name"] for row in pk if row["pk"]] == [
        "predecessor_task_id", "successor_task_id",
    ]


def test_migration_records_metadata(db):
    rows = db.query_all(
        "SELECT version, description, applied_at FROM schema_migrations ORDER BY version"
    )
    assert [row["version"] for row in rows ] == [item.version for item in MIGRATIONS]
    assert all(row["description"] and row["applied_at"] for row in rows)

def test_v02_schema_upgrades_to_v03_without_data_loss(tmp_path):
    database = Database(tmp_path / "upgrade_v02.db")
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
        for migration in MIGRATIONS:
            if migration.version > 2:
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
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count
            ) VALUES ('v0.2 任务', '', '2026-07-03', '09:00', 3, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      '2026-07-02', '09:00', 1)
            """
        )
        task_id = conn.execute("SELECT id FROM tasks").fetchone()[0]
        conn.execute(
            """
            INSERT INTO task_delay_history (
                task_id, old_due_date, old_due_time, new_due_date,
                new_due_time, delayed_at, delay_reason
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-03', '09:00',
                      '2026-07-01 08:00:00', NULL)
            """,
            (task_id,),
        )
        conn.execute(
            """
            INSERT INTO task_overdue_events (
                task_id, due_date_snapshot, due_time_snapshot, detected_at,
                resolved_at, resolution_type, created_at
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-02 10:00:00',
                      '2026-07-02 11:00:00', 'postponed', '2026-07-02 10:00:00')
            """,
            (task_id,),
        )

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)
    assert database.query_one("SELECT title FROM tasks")["title"] == "v0.2 任务"
    assert database.query_one("SELECT COUNT(*) AS n FROM task_delay_history")["n"] == 1
    assert database.query_one("SELECT COUNT(*) AS n FROM task_overdue_events")["n"] == 1
    assert database.query_one(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='goals'"
    ) is not None
    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [item.version for item in MIGRATIONS]
    database.close()

def test_v03_schema_upgrades_to_v031_without_data_loss(tmp_path):
    database = Database(tmp_path / "upgrade_v03.db")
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
        for migration in MIGRATIONS:
            if migration.version > 3:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-01-01 00:00:00"),
            )
        task_id = conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count
            ) VALUES ('原任务', '', '2026-07-03', '09:00', 3, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      '2026-07-02', '09:00', 1)
            """
        ).lastrowid
        goal_id = conn.execute(
            """
            INSERT INTO goals (
                title, description, goal_type, start_date, end_date, progress,
                status, completion_note, created_at, updated_at,
                completed_at, archived_at
            ) VALUES ('原目标', '', 'month', '2026-07-01', '2026-07-31', 20,
                      'active', '', '2026-07-01 08:00:00',
                      '2026-07-01 08:00:00', NULL, NULL)
            """
        ).lastrowid
        conn.execute(
            """
            INSERT INTO task_delay_history (
                task_id, old_due_date, old_due_time, new_due_date,
                new_due_time, delayed_at, delay_reason
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-03', '09:00',
                      '2026-07-01 08:00:00', NULL)
            """,
            (task_id,),
        )
        conn.execute(
            """
            INSERT INTO task_overdue_events (
                task_id, due_date_snapshot, due_time_snapshot, detected_at,
                resolved_at, resolution_type, created_at
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-02 10:00:00',
                      '2026-07-02 11:00:00', 'postponed',
                      '2026-07-02 10:00:00')
            """,
            (task_id,),
        )

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)
    assert database.query_one("SELECT title FROM tasks WHERE id = ?", (task_id,))[
        "title"
    ] == "原任务"
    assert database.query_one("SELECT title FROM goals WHERE id = ?", (goal_id,))[
        "title"
    ] == "原目标"
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_delay_history"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_overdue_events"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_goal_links"
    )["n"] == 0

    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [item.version for item in MIGRATIONS]
    assert database.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1
    assert database.query_one("SELECT COUNT(*) AS n FROM goals")["n"] == 1
    database.close()


def test_v042_schema_upgrades_to_v05_with_planned_fields(tmp_path):
    """v5 schema（v0.4.2 数据）原地升级到 v6：计划字段补齐且数据完整。"""
    database = Database(tmp_path / "upgrade_v042.db")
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
        for migration in MIGRATIONS:
            if migration.version > 5:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-01-01 00:00:00"),
            )
        task_id = conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count
            ) VALUES ('v0.4.2 任务', '', '2026-07-03', '09:00', 4, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      '2026-07-02', '09:00', 1)
            """
        ).lastrowid
        other_id = conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count
            ) VALUES ('前置任务', '', '2026-07-02', NULL, 3, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      NULL, NULL, 0)
            """
        ).lastrowid
        goal_id = conn.execute(
            """
            INSERT INTO goals (
                title, description, goal_type, start_date, end_date, progress,
                status, completion_note, created_at, updated_at,
                completed_at, archived_at
            ) VALUES ('v0.4.2 目标', '', 'month', '2026-07-01', '2026-07-31',
                      40, 'active', '', '2026-07-01 08:00:00',
                      '2026-07-01 08:00:00', NULL, NULL)
            """
        ).lastrowid
        conn.execute(
            "INSERT INTO task_goal_links VALUES (?, ?, '2026-07-01 08:00:00')",
            (task_id, goal_id),
        )
        conn.execute(
            "INSERT INTO task_dependencies VALUES (?, ?, '2026-07-01 08:00:00')",
            (other_id, task_id),
        )
        conn.execute(
            """
            INSERT INTO task_delay_history (
                task_id, old_due_date, old_due_time, new_due_date,
                new_due_time, delayed_at, delay_reason
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-03', '09:00',
                      '2026-07-01 08:00:00', NULL)
            """,
            (task_id,),
        )
        conn.execute(
            """
            INSERT INTO task_overdue_events (
                task_id, due_date_snapshot, due_time_snapshot, detected_at,
                resolved_at, resolution_type, created_at
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-02 10:00:00',
                      '2026-07-02 11:00:00', 'postponed', '2026-07-02 10:00:00')
            """,
            (task_id,),
        )

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)

    # 计划字段已补齐，旧任务默认 NULL，不复制截止日期
    columns = {
        row["name"] for row in database.query_all("PRAGMA table_info(tasks)")
    }
    assert {"planned_date", "planned_time"} <= columns
    row = database.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
    assert row["title"] == "v0.4.2 任务"
    assert row["planned_date"] is None
    assert row["planned_time"] is None

    # 计划日期索引创建成功
    indexes = {
        item["name"] for item in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    assert "idx_tasks_planned_date" in indexes
    assert "idx_tasks_planned_date_time" in indexes

    # 历史数据完整保留
    assert database.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 2
    assert database.query_one("SELECT COUNT(*) AS n FROM goals")["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_goal_links"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_dependencies"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_delay_history"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_overdue_events"
    )["n"] == 1

    # 幂等：重复执行不重跑、不重建
    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [item.version for item in MIGRATIONS]
    assert database.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 2
    database.close()


def test_v05_schema_upgrades_to_v06_with_recurrence(tmp_path):
    """v6 schema（v0.5 数据）原地升级到 v7：周期表与任务字段补齐。"""
    database = Database(tmp_path / "upgrade_v05.db")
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
        for migration in MIGRATIONS:
            if migration.version > 6:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-01-01 00:00:00"),
            )
        task_id = conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count,
                planned_date, planned_time
            ) VALUES ('v0.5 任务', '', '2026-07-05', '23:00', 4, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      '2026-07-04', '09:00', 1, '2026-07-03', '19:00')
            """
        ).lastrowid
        goal_id = conn.execute(
            """
            INSERT INTO goals (
                title, description, goal_type, start_date, end_date, progress,
                status, completion_note, created_at, updated_at,
                completed_at, archived_at
            ) VALUES ('v0.5 目标', '', 'month', '2026-07-01', '2026-07-31',
                      30, 'active', '', '2026-07-01 08:00:00',
                      '2026-07-01 08:00:00', NULL, NULL)
            """
        ).lastrowid
        conn.execute(
            "INSERT INTO task_goal_links VALUES (?, ?, '2026-07-01 08:00:00')",
            (task_id, goal_id),
        )
        conn.execute(
            """
            INSERT INTO task_delay_history (
                task_id, old_due_date, old_due_time, new_due_date,
                new_due_time, delayed_at, delay_reason
            ) VALUES (?, '2026-07-04', '09:00', '2026-07-05', '23:00',
                      '2026-07-01 08:00:00', NULL)
            """,
            (task_id,),
        )

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)

    # 新表创建成功
    tables = {
        row["name"] for row in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {
        "recurrence_rules", "recurrence_rule_goal_links",
        "recurrence_exceptions",
    } <= tables

    # tasks 周期字段补齐；旧任务默认不是周期实例、计划字段保留
    columns = {
        row["name"] for row in database.query_all("PRAGMA table_info(tasks)")
    }
    assert {
        "recurrence_rule_id", "recurrence_occurrence_date",
        "is_recurrence_override",
    } <= columns
    row = database.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
    assert row["recurrence_rule_id"] is None
    assert row["recurrence_occurrence_date"] is None
    assert row["is_recurrence_override"] == 0
    assert row["planned_date"] == "2026-07-03"
    assert row["delay_count"] == 1

    # 唯一索引与常规索引
    indexes = {
        item["name"] for item in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    assert "uq_tasks_recurrence_occurrence" in indexes
    assert "idx_tasks_recurrence_rule" in indexes
    assert "idx_recurrence_rules_status" in indexes
    assert "idx_recurrence_rules_dates" in indexes

    # 数据保留 + 幂等
    assert database.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_goal_links"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_delay_history"
    )["n"] == 1
    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [item.version for item in MIGRATIONS]
    database.close()


def test_v07_schema_upgrades_to_v08_with_reminders(tmp_path):
    """v7 schema（v0.7 数据）原地升级到 v8：提醒递送表 + 外键级联清理。"""
    database = Database(tmp_path / "upgrade_v07.db")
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
        for migration in MIGRATIONS:
            if migration.version > 7:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-01-01 00:00:00"),
            )
        task_id = conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count,
                planned_date, planned_time,
                recurrence_rule_id, recurrence_occurrence_date,
                is_recurrence_override
            ) VALUES ('v0.7 任务', '', '2026-07-05', '23:00', 4, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      NULL, NULL, 0, '2026-07-03', '19:00', NULL, NULL, 0)
            """
        ).lastrowid

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)

    tables = {
        row["name"] for row in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert "task_reminder_deliveries" in tables
    indexes = {
        item["name"] for item in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    assert "uq_task_reminder_delivery" in indexes
    # 外键指向 tasks 且级联删除
    fk_rows = database.query_all(
        "PRAGMA foreign_key_list(task_reminder_deliveries)"
    )
    assert {(row["table"], row["on_delete"]) for row in fk_rows} == {
        ("tasks", "CASCADE"),
    }
    # 旧任务与计划字段完整保留
    row = database.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
    assert row["title"] == "v0.7 任务"
    assert row["planned_date"] == "2026-07-03"

    # 删除任务后提醒递送记录级联清理
    with database.transaction() as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO task_reminder_deliveries (task_id, reminder_kind,"
            " reminder_date, reminder_slot, due_date_snapshot,"
            " due_time_snapshot, delivered_at) VALUES"
            " (?, 'startup_due_today', '2026-07-05', '', '2026-07-05',"
            " '23:00', '2026-07-05 09:00:00')",
            (task_id,),
        )
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_reminder_deliveries"
    )["n"] == 1
    with database.transaction() as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_reminder_deliveries"
    )["n"] == 0

    # 幂等
    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [item.version for item in MIGRATIONS]
    database.close()


def test_v08_schema_upgrades_to_v09_with_review_tables(tmp_path):
    """v8 schema（v0.8 数据）原地升级到 v9：周总结与复盘表补齐。"""
    database = Database(tmp_path / "upgrade_v08.db")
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
        for migration in MIGRATIONS:
            if migration.version > 8:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-01-01 00:00:00"),
            )
        task_id = conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count,
                planned_date, planned_time,
                recurrence_rule_id, recurrence_occurrence_date,
                is_recurrence_override
            ) VALUES ('v0.8 任务', '', '2026-07-05', '23:00', 4, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      NULL, NULL, 0, '2026-07-03', '19:00', NULL, NULL, 0)
            """
        ).lastrowid
        conn.execute(
            "INSERT INTO task_reminder_deliveries (task_id, reminder_kind,"
            " reminder_date, reminder_slot, due_date_snapshot,"
            " due_time_snapshot, delivered_at) VALUES"
            " (?, 'startup_due_today', '2026-07-05', '', '2026-07-05',"
            " '23:00', '2026-07-05 09:00:00')",
            (task_id,),
        )

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)

    tables = {
        row["name"] for row in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {"weekly_reviews", "task_reflections"} <= tables
    indexes = {
        item["name"] for item in database.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }
    assert "idx_weekly_reviews_week" in indexes
    assert "idx_task_reflections_task" in indexes
    assert "idx_task_reflections_week" in indexes
    # 外键指向 tasks 且级联删除
    fk_rows = database.query_all(
        "PRAGMA foreign_key_list(task_reflections)"
    )
    assert {(row["table"], row["on_delete"]) for row in fk_rows} == {
        ("tasks", "CASCADE"),
    }
    # 旧任务、提醒记录完整保留
    assert database.query_one(
        "SELECT title FROM tasks WHERE id = ?", (task_id,)
    )["title"] == "v0.8 任务"
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_reminder_deliveries"
    )["n"] == 1

    # 删除任务后复盘记录级联清理
    with database.transaction() as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO task_reflections (task_id, reflection_type,"
            " week_start, week_end, reason_text, lesson_text,"
            " next_action_text, created_at, updated_at) VALUES"
            " (?, 'overdue', '2026-07-06', '2026-07-12', '原因', '', '',"
            " '2026-07-07 10:00:00', '2026-07-07 10:00:00')",
            (task_id,),
        )
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_reflections"
    )["n"] == 1
    with database.transaction() as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_reflections"
    )["n"] == 0

    # 幂等
    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [item.version for item in MIGRATIONS]
    database.close()


def test_v031_schema_upgrades_to_v04_without_data_loss(tmp_path):
    database = Database(tmp_path / "upgrade_v031.db")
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
        for migration in MIGRATIONS:
            if migration.version > 4:
                continue
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (migration.version, migration.description, "2026-01-01 00:00:00"),
            )
        task_id = conn.execute(
            """
            INSERT INTO tasks (
                title, description, due_date, due_time, importance, status,
                created_at, updated_at, completed_at,
                original_due_date, original_due_time, delay_count
            ) VALUES ('v0.3.1 任务', '', '2026-07-03', '09:00', 3, 'pending',
                      '2026-07-01 08:00:00', '2026-07-01 08:00:00', NULL,
                      '2026-07-02', '09:00', 1)
            """
        ).lastrowid
        goal_id = conn.execute(
            """
            INSERT INTO goals (
                title, description, goal_type, start_date, end_date, progress,
                status, completion_note, created_at, updated_at,
                completed_at, archived_at
            ) VALUES ('v0.3.1 目标', '', 'month', '2026-07-01', '2026-07-31', 40,
                      'active', '', '2026-07-01 08:00:00',
                      '2026-07-01 08:00:00', NULL, NULL)
            """
        ).lastrowid
        conn.execute(
            "INSERT INTO task_goal_links VALUES (?, ?, '2026-07-01 08:00:00')",
            (task_id, goal_id),
        )
        conn.execute(
            """
            INSERT INTO task_delay_history (
                task_id, old_due_date, old_due_time, new_due_date,
                new_due_time, delayed_at, delay_reason
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-03', '09:00',
                      '2026-07-01 08:00:00', NULL)
            """,
            (task_id,),
        )
        conn.execute(
            """
            INSERT INTO task_overdue_events (
                task_id, due_date_snapshot, due_time_snapshot, detected_at,
                resolved_at, resolution_type, created_at
            ) VALUES (?, '2026-07-02', '09:00', '2026-07-02 10:00:00',
                      '2026-07-02 11:00:00', 'postponed', '2026-07-02 10:00:00')
            """,
            (task_id,),
        )

    apply_migrations(database)
    assert get_current_version(database) == max(item.version for item in MIGRATIONS)
    assert database.query_one(
        "SELECT name FROM sqlite_master WHERE type='table'"
        " AND name='task_dependencies'"
    ) is not None
    assert database.query_one(
        "SELECT title FROM tasks WHERE id = ?", (task_id,)
    )["title"] == "v0.3.1 任务"
    assert database.query_one(
        "SELECT title FROM goals WHERE id = ?", (goal_id,)
    )["title"] == "v0.3.1 目标"
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_goal_links"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_delay_history"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_overdue_events"
    )["n"] == 1
    assert database.query_one(
        "SELECT COUNT(*) AS n FROM task_dependencies"
    )["n"] == 0

    apply_migrations(database)
    assert [row["version"] for row in database.query_all(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] == [item.version for item in MIGRATIONS]
    assert database.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1
    database.close()
