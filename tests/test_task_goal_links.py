"""v0.3.1 任务—目标关联、事务一致性与互斥统计测试。"""
from __future__ import annotations

from datetime import date, datetime

import pytest

from app.services.task_service import TaskValidationError
from app.models.goal import GoalType


def _goal(goal_service, title="目标"):
    return goal_service.create_goal(
        title=title,
        goal_type=GoalType.MONTH,
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 31),
        now=datetime(2026, 7, 1, 8, 0),
    )


def _task(service, title, due=date(2026, 7, 20), goal_ids=()):
    return service.create_task(
        title=title,
        due_date=due,
        goal_ids=goal_ids,
        now=datetime(2026, 7, 1, 9, 0),
    )


def test_one_task_links_one_and_many_goals_without_duplicates(
    service, goal_service, db
):
    first = _goal(goal_service, "月目标")
    second = _goal(goal_service, "周目标")
    task = _task(service, "关联任务", goal_ids=[first.id, first.id])

    assert [goal.id for goal in service.get_linked_goals(task.id)] == [first.id]
    service.replace_task_goals(task.id, [first.id, second.id, second.id])
    assert {goal.id for goal in service.get_linked_goals(task.id)} == {
        first.id, second.id
    }
    assert db.query_one(
        "SELECT COUNT(*) AS n FROM task_goal_links WHERE task_id = ?", (task.id,)
    )["n"] == 2


def test_one_goal_links_many_tasks_and_edit_replaces_links(service, goal_service):
    first = _goal(goal_service, "第一目标")
    second = _goal(goal_service, "第二目标")
    task_a = _task(service, "任务 A", goal_ids=[first.id])
    task_b = _task(service, "任务 B", goal_ids=[first.id])

    assert {task.id for task in goal_service.get_linked_tasks(first.id)} == {
        task_a.id, task_b.id
    }
    service.update_task(
        task_a.id,
        title="任务 A 已编辑",
        due_date=task_a.due_date,
        goal_ids=[second.id],
        now=datetime(2026, 7, 2, 9, 0),
    )
    assert service.get_linked_goals(task_a.id)[0].id == second.id
    assert [task.id for task in goal_service.get_linked_tasks(first.id)] == [task_b.id]

    service.replace_task_goals(task_a.id, [])
    assert service.get_linked_goals(task_a.id) == []


def test_delete_task_or_goal_cascades_only_links(service, goal_service, db):
    goal = _goal(goal_service)
    task = _task(service, "待删除任务", goal_ids=[goal.id])
    service.delete_task(task.id)
    assert goal_service.get_goal(goal.id) is not None
    assert db.query_one("SELECT COUNT(*) AS n FROM task_goal_links")["n"] == 0

    kept_task = _task(service, "保留任务", goal_ids=[goal.id])
    goal_service.delete_goal(goal.id)
    assert service.get_task(kept_task.id) is not None
    assert db.query_one("SELECT COUNT(*) AS n FROM task_goal_links")["n"] == 0


def test_completed_and_archived_goals_remain_linkable(service, goal_service):
    completed = _goal(goal_service, "已完成目标")
    archived = _goal(goal_service, "已归档目标")
    goal_service.complete_goal(completed.id)
    goal_service.archive_goal(archived.id)

    task = _task(service, "历史任务", goal_ids=[completed.id, archived.id])
    assert {goal.id for goal in service.get_linked_goals(task.id)} == {
        completed.id, archived.id
    }


def test_task_and_goal_state_changes_preserve_links(service, goal_service):
    goal = _goal(goal_service)
    task = _task(service, "状态流转", due=date(2026, 7, 5), goal_ids=[goal.id])
    service.complete_task(task.id, now=datetime(2026, 7, 6, 9, 0))
    service.reopen_task(task.id, now=datetime(2026, 7, 6, 10, 0))
    service.postpone_task(task.id, date(2026, 7, 10), now=datetime(2026, 7, 6, 11, 0))
    goal_service.complete_goal(goal.id)
    goal_service.archive_goal(goal.id)
    goal_service.restore_archived_goal(goal.id)
    assert [linked.id for linked in service.get_linked_goals(task.id)] == [goal.id]


def test_create_rolls_back_task_and_partial_links_on_failure(
    service, goal_service, link_repository, db, monkeypatch
):
    goal = _goal(goal_service)

    def fail_after_partial_insert(conn, task_id, goal_ids, created_at):
        conn.execute(
            "INSERT INTO task_goal_links (task_id, goal_id, created_at) "
            "VALUES (?, ?, ?)",
            (task_id, goal.id, "2026-07-01 09:00:00"),
        )
        raise RuntimeError("模拟关联写入失败")

    monkeypatch.setattr(
        link_repository, "replace_for_task_in_transaction", fail_after_partial_insert
    )
    with pytest.raises(RuntimeError, match="模拟关联写入失败"):
        _task(service, "不应残留", goal_ids=[goal.id])
    assert db.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 0
    assert db.query_one("SELECT COUNT(*) AS n FROM task_goal_links")["n"] == 0
    assert goal_service.get_goal(goal.id) is not None


def test_invalid_goal_rolls_back_new_task(service, db):
    with pytest.raises(TaskValidationError, match="所选目标不存在"):
        _task(service, "非法关联", goal_ids=[9999])
    assert db.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == 0


def test_goal_task_stats_are_mutually_exclusive_and_dynamic(service, goal_service):
    goal = _goal(goal_service, "统计目标")
    completed = _task(
        service, "已完成", due=date(2026, 7, 1), goal_ids=[goal.id]
    )
    normal = _task(
        service, "普通未完成", due=date(2026, 7, 20), goal_ids=[goal.id]
    )
    delayed = _task(
        service, "已延期", due=date(2026, 7, 10), goal_ids=[goal.id]
    )
    overdue = _task(
        service, "已逾期", due=date(2026, 7, 2), goal_ids=[goal.id]
    )
    service.complete_task(completed.id, now=datetime(2026, 7, 3, 9, 0))
    service.postpone_task(
        delayed.id, date(2026, 7, 15), now=datetime(2026, 7, 2, 9, 0)
    )
    now = datetime(2026, 7, 5, 12, 0)

    stats = goal_service.get_task_stats(goal.id, now=now)
    assert (
        stats.total,
        stats.completed,
        stats.overdue,
        stats.delayed,
        stats.pending,
    ) == (4, 1, 1, 1, 1)
    assert stats.categorized_total == stats.total

    service.complete_task(normal.id, now=now)
    stats = goal_service.get_task_stats(goal.id, now=now)
    assert (stats.completed, stats.pending) == (2, 0)

    service.reopen_task(completed.id, now=now)
    stats = goal_service.get_task_stats(goal.id, now=now)
    assert (stats.completed, stats.overdue) == (1, 2)

    service.postpone_task(overdue.id, date(2026, 7, 30), now=now)
    stats = goal_service.get_task_stats(goal.id, now=now)
    assert (stats.overdue, stats.delayed) == (1, 2)
    assert stats.categorized_total == stats.total == 4


def test_linked_tasks_are_sorted_by_current_deadline(service, goal_service):
    goal = _goal(goal_service)
    later = _task(service, "稍后", date(2026, 7, 20), [goal.id])
    earlier = _task(service, "较早", date(2026, 7, 5), [goal.id])
    assert [task.id for task in goal_service.get_linked_tasks(goal.id)] == [
        earlier.id, later.id
    ]
