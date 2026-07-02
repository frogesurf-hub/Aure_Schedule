"""GoalService 校验、进度与状态转换测试。"""
from __future__ import annotations

from datetime import date, datetime

import pytest

from app.models.goal import GoalStatus, GoalType
from app.services.goal_service import (
    GoalNotFoundError,
    GoalValidationError,
)


def _create(goal_service, title="目标", progress=0, end=date(2026, 7, 31)):
    return goal_service.create_goal(
        title,
        GoalType.MONTH,
        date(2026, 7, 1),
        end,
        progress=progress,
        now=datetime(2026, 7, 1, 9, 0),
    )


@pytest.mark.parametrize("title", ["", "   ", None])
def test_empty_goal_title_rejected(goal_service, title):
    with pytest.raises(GoalValidationError):
        goal_service.create_goal(
            title, GoalType.MONTH, date(2026, 7, 1), date(2026, 7, 31)
        )


def test_goal_date_order_rejected(goal_service):
    with pytest.raises(GoalValidationError):
        goal_service.create_goal(
            "反向日期", GoalType.MONTH, date(2026, 8, 1), date(2026, 7, 1)
        )


@pytest.mark.parametrize("progress", [-1, 101, "abc", 12.5, True])
def test_invalid_goal_progress_rejected(goal_service, progress):
    with pytest.raises(GoalValidationError):
        goal_service.create_goal(
            "非法进度", GoalType.MONTH,
            date(2026, 7, 1), date(2026, 7, 31), progress=progress,
        )


def test_goal_creation_defaults(goal_service):
    goal = _create(goal_service)
    assert goal.progress == 0
    assert goal.status is GoalStatus.ACTIVE
    assert goal.completed_at is None
    assert goal.archived_at is None


def test_manual_progress_100_does_not_auto_complete(goal_service):
    goal = _create(goal_service)
    updated = goal_service.update_goal(
        goal.id,
        goal.title,
        goal.goal_type,
        goal.start_date,
        goal.end_date,
        progress=100,
    )
    assert updated.progress == 100
    assert updated.status is GoalStatus.ACTIVE
    assert updated.completed_at is None


def test_complete_sets_status_progress_and_timestamp(goal_service):
    goal = _create(goal_service, progress=35)
    completed = goal_service.complete_goal(
        goal.id, now=datetime(2026, 7, 20, 10, 30)
    )
    assert completed.status is GoalStatus.COMPLETED
    assert completed.progress == 100
    assert completed.completed_at == datetime(2026, 7, 20, 10, 30)


def test_reopen_clears_completion_but_keeps_progress(goal_service):
    goal = _create(goal_service, progress=25)
    goal_service.complete_goal(goal.id)
    reopened = goal_service.reopen_goal(
        goal.id, now=datetime(2026, 7, 21, 9, 0)
    )
    assert reopened.status is GoalStatus.ACTIVE
    assert reopened.progress == 100
    assert reopened.completed_at is None


def test_archive_and_restore(goal_service):
    goal = _create(goal_service, progress=55)
    archived = goal_service.archive_goal(
        goal.id, now=datetime(2026, 7, 22, 11, 0)
    )
    assert archived.status is GoalStatus.ARCHIVED
    assert archived.archived_at == datetime(2026, 7, 22, 11, 0)
    restored = goal_service.restore_archived_goal(
        goal.id, now=datetime(2026, 7, 23, 11, 0)
    )
    assert restored.status is GoalStatus.ACTIVE
    assert restored.progress == 55
    assert restored.archived_at is None


def test_completed_goal_can_be_archived_then_restored_active(goal_service):
    goal = _create(goal_service)
    goal_service.complete_goal(goal.id)
    goal_service.archive_goal(goal.id)
    restored = goal_service.restore_archived_goal(goal.id)
    assert restored.status is GoalStatus.ACTIVE
    assert restored.progress == 100
    assert restored.completed_at is None


def test_archived_goal_cannot_complete_directly(goal_service):
    goal = _create(goal_service)
    goal_service.archive_goal(goal.id)
    with pytest.raises(GoalValidationError):
        goal_service.complete_goal(goal.id)


def test_active_overview_only_active_nearest_low_progress_first(goal_service):
    later = _create(goal_service, "稍后", 10, date(2026, 7, 20))
    near_high = _create(goal_service, "近期高进度", 80, date(2026, 7, 10))
    near_low = _create(goal_service, "近期低进度", 20, date(2026, 7, 10))
    fourth = _create(goal_service, "第四项", 0, date(2026, 7, 25))
    done = _create(goal_service, "已完成", 30, date(2026, 7, 5))
    archived = _create(goal_service, "已归档", 30, date(2026, 7, 4))
    goal_service.complete_goal(done.id)
    goal_service.archive_goal(archived.id)

    overview = goal_service.get_active_overview(3)
    assert [goal.id for goal in overview] == [near_low.id, near_high.id, later.id]
    assert fourth.id not in {goal.id for goal in overview}


def test_missing_goal_operations_raise(goal_service):
    with pytest.raises(GoalNotFoundError):
        goal_service.complete_goal(9999)
    with pytest.raises(GoalNotFoundError):
        goal_service.delete_goal(9999)