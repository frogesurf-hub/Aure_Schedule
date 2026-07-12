"""v1.2.1 周期规则永久删除：预览、备份、事务与 UI 强确认。"""
from __future__ import annotations

import json
import os
import zipfile
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from app.config.settings import SettingsStore
from app.database.connection import DatabaseError
from app.models.recurrence import RecurrenceStatus
from app.models.task_reflection import ReflectionType, TaskReflection
from app.services.backup_service import BackupError, BackupService
from app.services.recurring_task_service import (
    RecurringDeleteError,
    RecurringTaskService,
)
from app.ui.dialogs.recurring_delete_dialog import RecurringDeleteDialog
from app.ui.pages.recurring_tasks_page import RecurringTasksPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture
def safe_backups(db, tmp_path):
    settings = SettingsStore(tmp_path / "settings" / "settings.json")
    return BackupService(
        db,
        settings,
        manual_dir=tmp_path / "backups" / "manual",
        auto_dir=tmp_path / "backups" / "auto",
        clock=lambda: NOW,
    )


@pytest.fixture
def recurring_delete(rule_repository, repository, safe_backups):
    return RecurringTaskService(
        rule_repository,
        repository,
        clock=lambda: NOW,
        backup_service=safe_backups,
    )


def _count(db, table: str, where: str = "", params=()) -> int:
    row = db.query_one(
        f"SELECT COUNT(*) AS n FROM {table} {where}",
        params,
    )
    return int(row["n"])


@pytest.mark.parametrize(
    ("change_status", "expected"),
    (
        (None, RecurrenceStatus.ACTIVE),
        ("pause_rule", RecurrenceStatus.PAUSED),
        ("archive_rule", RecurrenceStatus.ARCHIVED),
    ),
)
def test_delete_preview_supports_every_rule_status(
    recurring_delete, change_status, expected
):
    rule = recurring_delete.create_rule(
        "状态预览", "daily", TODAY, end_date=TODAY
    )
    if change_status is not None:
        getattr(recurring_delete, change_status)(rule.id, now=NOW)
    preview = recurring_delete.preview_delete_rule(rule.id, now=NOW)
    assert preview.status is expected
    assert preview.total_instances == 1
    assert recurring_delete.get_rule(rule.id) is not None


def test_delete_preview_reports_full_impact(
    db,
    recurring_delete,
    service,
    goal_service,
    dependency_service,
    reflection_repository,
    repository,
    rule_repository,
):
    goal = goal_service.create_goal(
        "保留目标", "month", TODAY, TODAY + timedelta(days=30), now=NOW
    )
    rule = recurring_delete.create_rule(
        "完整预览",
        "daily",
        TODAY,
        end_date=TODAY + timedelta(days=4),
        goal_ids=(goal.id,),
        now=NOW,
    )
    instances = repository.list_by_rule(rule.id)

    service.complete_task(instances[0].id, now=NOW)
    service.postpone_task(
        instances[1].id, instances[1].due_date + timedelta(days=3), now=NOW
    )
    with db.transaction() as conn:
        conn.execute(
            "UPDATE tasks SET is_recurrence_override = 1 WHERE id = ?",
            (instances[2].id,),
        )
        conn.execute(
            "UPDATE tasks SET due_date = ? WHERE id = ?",
            ((TODAY - timedelta(days=1)).isoformat(), instances[3].id),
        )
    plain = service.create_task("外部任务", TODAY + timedelta(days=10), now=NOW)
    dependency_service.add_dependency(instances[2].id, plain.id)
    reflection_repository.insert(
        TaskReflection(
            id=None,
            task_id=instances[3].id,
            reflection_type=ReflectionType.OVERDUE,
            week_start=None,
            week_end=None,
            reason_text="测试原因",
            lesson_text="",
            next_action_text="",
        ),
        NOW,
    )
    recurring_delete.skip_occurrence(instances[4], now=NOW)

    preview = recurring_delete.preview_delete_rule(rule.id, now=NOW)
    assert preview.total_instances == 4
    assert preview.completed_instances == 1
    assert preview.incomplete_instances == 3
    assert preview.overdue_instances == 1
    assert preview.delayed_instances == 1
    assert preview.override_instances == 2
    assert preview.skip_exceptions == 1
    assert preview.linked_goals == 1
    assert preview.dependency_instances == 1
    assert preview.reflection_instances == 1


def test_permanent_delete_cleans_dependents_and_preserves_unrelated_data(
    db,
    recurring_delete,
    safe_backups,
    service,
    goal_service,
    dependency_service,
    reflection_repository,
    repository,
):
    goal = goal_service.create_goal(
        "目标本体", "month", TODAY, TODAY + timedelta(days=30), now=NOW
    )
    rule = recurring_delete.create_rule(
        "待永久删除",
        "daily",
        TODAY,
        end_date=TODAY + timedelta(days=2),
        goal_ids=(goal.id,),
        now=NOW,
    )
    other_rule = recurring_delete.create_rule(
        "保留规则", "daily", TODAY, end_date=TODAY, now=NOW
    )
    instances = repository.list_by_rule(rule.id)
    task_ids = [task.id for task in instances]
    plain = service.create_task("保留普通任务", TODAY + timedelta(days=7), now=NOW)
    dependency_service.add_dependency(instances[0].id, plain.id)
    service.postpone_task(
        instances[1].id, instances[1].due_date + timedelta(days=2), now=NOW
    )
    reflection_repository.insert(
        TaskReflection(
            id=None,
            task_id=instances[0].id,
            reflection_type=ReflectionType.MANUAL,
            week_start=None,
            week_end=None,
            reason_text="会被级联清理",
            lesson_text="",
            next_action_text="",
        ),
        NOW,
    )
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO task_reminder_deliveries (
                task_id, reminder_kind, reminder_date, reminder_slot,
                due_date_snapshot, due_time_snapshot, delivered_at
            ) VALUES (?, 'startup_due_today', ?, '', ?, '', ?)
            """,
            (
                instances[0].id,
                TODAY.isoformat(),
                instances[0].due_date.isoformat(),
                NOW.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        conn.execute(
            """
            INSERT INTO task_overdue_events (
                task_id, due_date_snapshot, due_time_snapshot, detected_at,
                resolved_at, resolution_type, created_at
            ) VALUES (?, ?, NULL, ?, NULL, NULL, ?)
            """,
            (
                instances[0].id,
                instances[0].due_date.isoformat(),
                NOW.strftime("%Y-%m-%d %H:%M:%S"),
                NOW.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
    recurring_delete.skip_occurrence(instances[2], now=NOW)

    result = recurring_delete.delete_rule_permanently(rule.id)
    assert result.deleted_instances == 2
    assert result.backup_path.exists()
    assert safe_backups.manual_dir in result.backup_path.parents
    assert Path.cwd() not in result.backup_path.parents

    with zipfile.ZipFile(result.backup_path) as bundle:
        metadata = json.loads(bundle.read("metadata.json").decode("utf-8"))
    assert metadata["kind"] == "pre_recurring_rule_delete"

    assert recurring_delete.get_rule(rule.id) is None
    assert repository.list_by_rule(rule.id) == []
    assert recurring_delete.get_rule(other_rule.id) is not None
    assert service.get_task(plain.id) is not None
    assert goal_service.get_goal(goal.id) is not None
    assert recurring_delete.ensure_instances_for_range(TODAY, TODAY, now=NOW) == 0

    placeholders = ", ".join("?" for _ in task_ids)
    for table, predicate in (
        ("task_goal_links", f"WHERE task_id IN ({placeholders})"),
        ("task_reminder_deliveries", f"WHERE task_id IN ({placeholders})"),
        ("task_reflections", f"WHERE task_id IN ({placeholders})"),
        ("task_delay_history", f"WHERE task_id IN ({placeholders})"),
        ("task_overdue_events", f"WHERE task_id IN ({placeholders})"),
    ):
        assert _count(db, table, predicate, task_ids) == 0
    assert _count(
        db,
        "task_dependencies",
        (
            f"WHERE predecessor_task_id IN ({placeholders}) "
            f"OR successor_task_id IN ({placeholders})"
        ),
        task_ids + task_ids,
    ) == 0
    assert _count(
        db, "recurrence_exceptions", "WHERE rule_id = ?", (rule.id,)
    ) == 0
    assert _count(
        db, "recurrence_rule_goal_links", "WHERE rule_id = ?", (rule.id,)
    ) == 0


def test_backup_failure_blocks_delete(rule_repository, repository):
    class FailingBackup:
        def create_backup(self, kind="manual"):
            raise BackupError("模拟磁盘失败")

    recurring = RecurringTaskService(
        rule_repository,
        repository,
        clock=lambda: NOW,
        backup_service=FailingBackup(),
    )
    rule = recurring.create_rule("备份失败", "daily", TODAY, end_date=TODAY)
    with pytest.raises(RecurringDeleteError, match="未删除任何数据"):
        recurring.delete_rule_permanently(rule.id)
    assert recurring.get_rule(rule.id) is not None
    assert len(repository.list_by_rule(rule.id)) == 1


def test_delete_transaction_rolls_back_and_keeps_backup(
    db, recurring_delete, safe_backups, repository
):
    rule = recurring_delete.create_rule(
        "强制回滚", "daily", TODAY, end_date=TODAY + timedelta(days=1)
    )
    with db.transaction() as conn:
        conn.execute(
            f"""
            CREATE TRIGGER block_recurring_delete
            BEFORE DELETE ON tasks
            WHEN OLD.recurrence_rule_id = {rule.id}
            BEGIN
                SELECT RAISE(ABORT, 'forced rollback');
            END
            """
        )

    with pytest.raises(DatabaseError):
        recurring_delete.delete_rule_permanently(rule.id)

    assert recurring_delete.get_rule(rule.id) is not None
    assert len(repository.list_by_rule(rule.id)) == 2
    backups = list(safe_backups.manual_dir.glob("*.zip"))
    assert len(backups) == 1
    assert backups[0].exists()


def test_delete_dialog_danger_defaults_and_large_confirmation(
    qapp, recurring_delete
):
    rule = recurring_delete.create_rule(
        "对话框", "daily", TODAY, end_date=TODAY
    )
    preview = recurring_delete.preview_delete_rule(rule.id, now=NOW)
    dialog = RecurringDeleteDialog(preview)
    assert dialog._delete_btn.property("buttonStyle") == "danger"
    assert not dialog._delete_btn.isDefault()
    assert dialog._cancel_btn.isDefault()
    assert dialog._confirmation_box.isHidden()
    assert dialog._delete_btn.isEnabled()

    event = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier
    )
    dialog.keyPressEvent(event)
    assert dialog.result() == 0

    large = RecurringDeleteDialog(
        replace(preview, total_instances=30)
    )
    assert not large._confirmation_box.isHidden()
    assert not large._delete_btn.isEnabled()
    large._confirmation_box.setChecked(True)
    assert large._delete_btn.isEnabled()


def test_recurring_page_cancel_and_confirm_delete(
    qapp, recurring_delete, service, repository, monkeypatch
):
    rule = recurring_delete.create_rule(
        "页面删除", "daily", TODAY, end_date=TODAY
    )
    page = RecurringTasksPage(recurring_delete, service)
    page._table.selectRow(0)
    assert page._delete_btn.isEnabled()
    assert page._delete_btn.property("buttonStyle") == "danger"
    assert not page._delete_btn.isDefault()

    monkeypatch.setattr(
        RecurringDeleteDialog,
        "exec",
        lambda self: RecurringDeleteDialog.DialogCode.Rejected,
    )
    page._on_permanent_delete()
    assert recurring_delete.get_rule(rule.id) is not None

    messages = []
    page.delete_succeeded.connect(messages.append)
    monkeypatch.setattr(
        RecurringDeleteDialog,
        "exec",
        lambda self: RecurringDeleteDialog.DialogCode.Accepted,
    )
    page._on_permanent_delete()
    assert recurring_delete.get_rule(rule.id) is None
    assert repository.list_by_rule(rule.id) == []
    assert page._table.rowCount() == 0
    assert messages and "删除前备份已保存" in messages[0]

