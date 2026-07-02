"""延期、当前逾期派生状态与逾期事件测试。"""
from __future__ import annotations

from datetime import date, datetime, time

import pytest

from app.models.task import OverdueResolution, TaskViewStatus
from app.services.task_service import TaskValidationError


def test_first_and_second_postpone_preserve_origin_and_history(service):
    task = service.create_task(
        "两次延期",
        due_date=date(2026, 7, 2),
        due_time="18:30",
        now=datetime(2026, 7, 1, 9, 0),
    )
    first = service.postpone_task(
        task.id, date(2026, 7, 4), now=datetime(2026, 7, 1, 10, 0)
    )
    assert first.original_due_date == date(2026, 7, 2)
    assert first.original_due_time == time(18, 30)
    assert first.due_date == date(2026, 7, 4)
    assert first.due_time == time(18, 30)
    assert first.delay_count == 1

    second = service.postpone_task(
        task.id, date(2026, 7, 8), now=datetime(2026, 7, 3, 9, 0)
    )
    assert second.original_due_date == date(2026, 7, 2)
    assert second.original_due_time == time(18, 30)
    assert second.due_date == date(2026, 7, 8)
    assert second.delay_count == 2
    history = service.get_delay_history(task.id)
    assert [(item.old_due_date, item.new_due_date) for item in history] == [
        (date(2026, 7, 2), date(2026, 7, 4)),
        (date(2026, 7, 4), date(2026, 7, 8)),
    ]


def test_no_time_postpone_stays_without_time(service):
    task = service.create_task("无时间", date(2026, 7, 2))
    delayed = service.postpone_task(task.id, date(2026, 7, 3))
    assert delayed.due_time is None
    assert delayed.original_due_time is None
    assert service.get_delay_history(task.id)[0].new_due_time is None


def test_completed_or_non_later_postpone_rejected(service):
    task = service.create_task("不可延期", date(2026, 7, 5))
    with pytest.raises(TaskValidationError):
        service.postpone_task(task.id, date(2026, 7, 5))
    with pytest.raises(TaskValidationError):
        service.postpone_task(task.id, date(2026, 7, 4))
    service.complete_task(task.id)
    with pytest.raises(TaskValidationError):
        service.postpone_task(task.id, date(2026, 7, 6))


def test_date_only_overdue_boundary(service):
    task = service.create_task("日期边界", date(2026, 7, 2))
    before = datetime(2026, 7, 2, 23, 59, 59)
    after = datetime(2026, 7, 3, 0, 0, 0)
    assert not service.get_task(task.id).is_overdue(before)
    assert service.get_task(task.id).is_overdue(after)
    assert service.list_tasks(TaskViewStatus.OVERDUE, now=before) == []
    assert [item.id for item in service.list_tasks(
        TaskViewStatus.OVERDUE, now=after
    )] == [task.id]


def test_timed_overdue_boundary(service):
    task = service.create_task("时间边界", date(2026, 7, 2), due_time="14:30")
    exact = datetime(2026, 7, 2, 14, 30)
    after = datetime(2026, 7, 2, 14, 30, 1)
    assert not service.get_task(task.id).is_overdue(exact)
    assert service.get_task(task.id).is_overdue(after)


def test_completed_task_never_current_overdue(service):
    task = service.create_task("已完成", date(2026, 7, 1), due_time="09:00")
    service.complete_task(task.id, now=datetime(2026, 7, 2, 10, 0))
    completed = service.get_task(task.id)
    assert not completed.is_overdue(datetime(2026, 7, 3, 10, 0))
    assert service.list_tasks(
        TaskViewStatus.OVERDUE, now=datetime(2026, 7, 3, 10, 0)
    ) == []


def test_early_postpone_uses_new_deadline_for_overdue(service):
    task = service.create_task("提前延期", date(2026, 7, 2))
    service.postpone_task(
        task.id, date(2026, 7, 5), now=datetime(2026, 7, 1, 12, 0)
    )
    current = service.get_task(task.id)
    assert not current.is_overdue(datetime(2026, 7, 3, 0, 0))
    assert current.view_status(datetime(2026, 7, 3, 0, 0)) is TaskViewStatus.DELAYED


def test_reconciliation_deduplicates_same_due_version(service):
    task = service.create_task("去重", date(2026, 7, 1), due_time="09:00")
    now = datetime(2026, 7, 1, 10, 0)
    service.reconcile_overdue_events(now)
    service.reconcile_overdue_events(now)
    events = service.get_overdue_events(task.id)
    assert len(events) == 1
    assert events[0].resolved_at is None


def test_overdue_completion_resolves_event(service):
    task = service.create_task("逾期后完成", date(2026, 7, 1), due_time="09:00")
    service.complete_task(task.id, now=datetime(2026, 7, 1, 10, 0))
    event = service.get_overdue_events(task.id)[0]
    assert event.resolution_type is OverdueResolution.COMPLETED
    assert event.resolved_at == datetime(2026, 7, 1, 10, 0)


def test_overdue_postpone_resolves_old_and_later_creates_new_event(service):
    task = service.create_task("再次逾期", date(2026, 7, 1), due_time="09:00")
    service.reconcile_overdue_events(datetime(2026, 7, 1, 10, 0))
    delayed = service.postpone_task(
        task.id, date(2026, 7, 3), now=datetime(2026, 7, 1, 11, 0)
    )
    assert not delayed.is_overdue(datetime(2026, 7, 1, 11, 0))
    first = service.get_overdue_events(task.id)[0]
    assert first.resolution_type is OverdueResolution.POSTPONED
    assert first.resolved_at == datetime(2026, 7, 1, 11, 0)

    service.reconcile_overdue_events(datetime(2026, 7, 3, 9, 0, 1))
    events = service.get_overdue_events(task.id)
    assert len(events) == 2
    assert events[1].due_date_snapshot == date(2026, 7, 3)
    assert events[1].resolved_at is None


def test_dashboard_separates_overdue_and_upcoming(service):
    overdue = service.create_task("逾期", date(2026, 7, 1))
    upcoming = service.create_task("未来", date(2026, 7, 4))
    summary = service.get_dashboard_summary(now=datetime(2026, 7, 2, 12, 0))
    assert [task.id for task in summary.overdue] == [overdue.id]
    assert [task.id for task in summary.upcoming] == [upcoming.id]