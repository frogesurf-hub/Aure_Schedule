"""GoalRepository CRUD、筛选、排序与参数化测试。"""
from __future__ import annotations

from datetime import date, datetime

import pytest

from app.models.goal import GoalSortKey, GoalStatus, GoalType


def _create(goal_service, title, goal_type=GoalType.MONTH, end_day=20, progress=0, now=None):
    return goal_service.create_goal(
        title=title,
        goal_type=goal_type,
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, end_day),
        progress=progress,
        now=now or datetime(2026, 7, 1, 9, 0),
    )


def test_goal_insert_and_get_roundtrip(goal_service):
    created = goal_service.create_goal(
        "完成年度作品集",
        GoalType.YEAR,
        date(2026, 1, 1),
        date(2026, 12, 31),
        description="整理代表作",
        progress=15,
        completion_note="完成后复盘",
        now=datetime(2026, 7, 1, 8, 0),
    )
    fetched = goal_service.get_goal(created.id)
    assert fetched.title == "完成年度作品集"
    assert fetched.goal_type is GoalType.YEAR
    assert fetched.progress == 15
    assert fetched.status is GoalStatus.ACTIVE
    assert fetched.completion_note == "完成后复盘"


def test_goal_update_and_delete(goal_service):
    goal = _create(goal_service, "原标题")
    updated = goal_service.update_goal(
        goal.id,
        title="新标题",
        goal_type=GoalType.WEEK,
        start_date=date(2026, 7, 2),
        end_date=date(2026, 7, 8),
        progress=45,
        description="新描述",
        completion_note="备注",
        now=datetime(2026, 7, 2, 10, 0),
    )
    assert updated.title == "新标题"
    assert updated.goal_type is GoalType.WEEK
    assert updated.progress == 45
    goal_service.delete_goal(goal.id)
    assert goal_service.get_goal(goal.id) is None


def test_goal_type_and_status_filters(goal_service):
    year = _create(goal_service, "年", GoalType.YEAR)
    week = _create(goal_service, "周", GoalType.WEEK)
    done = _create(goal_service, "完成月", GoalType.MONTH)
    goal_service.complete_goal(done.id, now=datetime(2026, 7, 2, 10, 0))
    archived = _create(goal_service, "归档周", GoalType.WEEK)
    goal_service.archive_goal(archived.id, now=datetime(2026, 7, 2, 10, 0))

    assert {goal.id for goal in goal_service.list_goals(goal_type="week")} == {
        week.id, archived.id
    }
    assert [goal.id for goal in goal_service.list_goals(status="completed")] == [done.id]
    assert {goal.id for goal in goal_service.list_goals(status=GoalStatus.ACTIVE)} == {
        year.id, week.id
    }


def test_goal_sort_directions_and_combined_filter(goal_service):
    low = _create(goal_service, "低", end_day=10, progress=10)
    high = _create(goal_service, "高", end_day=25, progress=90)
    mid = _create(goal_service, "中", end_day=18, progress=50)
    done = _create(goal_service, "完成", end_day=5, progress=5)
    goal_service.complete_goal(done.id)

    by_end = goal_service.list_goals(sort=GoalSortKey.END_DATE, descending=False)
    assert [goal.id for goal in by_end] == [done.id, low.id, mid.id, high.id]
    by_end_desc = goal_service.list_goals(sort="end_date", descending=True)
    assert [goal.id for goal in by_end_desc] == [high.id, mid.id, low.id, done.id]
    active_progress = goal_service.list_goals(
        status="active", sort=GoalSortKey.PROGRESS, descending=True
    )
    assert [goal.id for goal in active_progress] == [high.id, mid.id, low.id]


def test_goal_created_and_type_sort(goal_service):
    year = _create(
        goal_service, "年", GoalType.YEAR,
        now=datetime(2026, 7, 1, 8, 0),
    )
    week = _create(
        goal_service, "周", GoalType.WEEK,
        now=datetime(2026, 7, 1, 9, 0),
    )
    created_desc = goal_service.list_goals(
        sort=GoalSortKey.CREATED_AT, descending=True
    )
    assert [goal.id for goal in created_desc] == [week.id, year.id]
    type_asc = goal_service.list_goals(
        sort=GoalSortKey.GOAL_TYPE, descending=False
    )
    assert [goal.goal_type for goal in type_asc] == [GoalType.YEAR, GoalType.WEEK]


def test_goal_queries_are_parameterized(goal_service, goal_repository):
    suspicious = "' OR 1=1 --"
    goal = _create(goal_service, suspicious)
    assert goal_repository.get(goal.id).title == suspicious
    assert len(goal_repository.list_goals()) == 1
    with pytest.raises(ValueError):
        goal_repository.list_goals(goal_type="year' OR 1=1 --")
    with pytest.raises(ValueError):
        goal_repository.list_goals(status="active' OR 1=1 --")