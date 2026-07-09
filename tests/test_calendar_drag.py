"""v0.7 日历拖动改计划日期：服务层 / 仓储语义。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest

from app.models.task import TaskStatus, TaskViewStatus
from app.services.recurring_task_service import RecurringTaskService
from app.services.task_service import (
    PlanLateConfirmationError,
    TaskService,
    TaskServiceError,
    TaskValidationError,
)

NOW = datetime(2026, 7, 10, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture
def svc(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def recurring(rule_repository, repository):
    return RecurringTaskService(rule_repository, repository, clock=lambda: NOW)


# ---------- 普通任务 ----------

def test_move_normal_task_updates_only_planned_date(svc, goal_service):
    from app.models.goal import GoalType

    goal = goal_service.create_goal(
        title="目标", goal_type=GoalType.MONTH,
        start_date=TODAY, end_date=TODAY + timedelta(days=30),
    )
    task = svc.create_task(
        "普通", due_date=TODAY + timedelta(days=5), due_time="23:00",
        planned_date=TODAY, planned_time="19:00", importance=4,
        goal_ids=[goal.id], now=NOW,
    )
    target = TODAY + timedelta(days=2)
    moved = svc.move_task_plan_date(task.id, target, now=NOW)
    assert moved.planned_date == target
    # 全部其它字段保留
    assert moved.planned_time == time(19, 0)
    assert moved.due_date == TODAY + timedelta(days=5)
    assert moved.due_time == time(23, 0)
    assert moved.importance == 4
    assert moved.status is TaskStatus.PENDING
    assert moved.delay_count == 0
    assert not moved.is_recurrence_instance
    assert [g.id for g in svc.get_linked_goals(task.id)] == [goal.id]


def test_move_to_same_date_is_noop(svc):
    task = svc.create_task(
        "同日", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        now=NOW,
    )
    before = svc.get_task(task.id)
    result = svc.move_task_plan_date(task.id, TODAY, now=NOW)
    after = svc.get_task(task.id)
    # 不写库：updated_at 与 planned_date 均不变
    assert result.planned_date == TODAY
    assert after.updated_at == before.updated_at
    assert after.planned_date == before.planned_date


def test_completed_task_move_rejected(svc):
    task = svc.create_task(
        "完成", due_date=TODAY, planned_date=TODAY, now=NOW
    )
    svc.complete_task(task.id, now=NOW)
    with pytest.raises(TaskValidationError):
        svc.move_task_plan_date(task.id, TODAY + timedelta(days=2), now=NOW)
    assert svc.get_task(task.id).planned_date == TODAY  # 未改


def test_missing_task_rejected(svc):
    with pytest.raises(TaskServiceError):
        svc.move_task_plan_date(999999, TODAY, now=NOW)


@pytest.mark.parametrize("bad", ["not-a-date", "2026-13-40", ""])
def test_invalid_target_date_rejected(svc, bad):
    task = svc.create_task(
        "非法目标", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        now=NOW,
    )
    with pytest.raises(TaskValidationError):
        svc.move_task_plan_date(task.id, bad, now=NOW)
    assert svc.get_task(task.id).planned_date == TODAY


def test_task_without_planned_date_rejected(svc):
    task = svc.create_task("无计划", due_date=TODAY, now=NOW)
    with pytest.raises(TaskValidationError):
        svc.move_task_plan_date(task.id, TODAY + timedelta(days=1), now=NOW)
    with pytest.raises(TaskValidationError):
        svc.preview_plan_date_move(task.id, TODAY + timedelta(days=1))


# ---------- preview 与晚于截止确认 ----------

def test_preview_noop_and_late_flags(svc):
    task = svc.create_task(
        "预检查", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        now=NOW,
    )
    # 同日 -> noop
    noop = svc.preview_plan_date_move(task.id, TODAY)
    assert noop.is_noop and not noop.requires_late_confirm
    # 早于/等于截止 -> 不需确认
    ok = svc.preview_plan_date_move(task.id, TODAY + timedelta(days=3))
    assert not ok.is_noop and not ok.requires_late_confirm
    # 晚于截止 -> 需确认
    late = svc.preview_plan_date_move(task.id, TODAY + timedelta(days=4))
    assert late.requires_late_confirm
    assert late.due_date == TODAY + timedelta(days=3)


def test_late_move_requires_confirmation(svc):
    task = svc.create_task(
        "晚于截止", due_date=TODAY, planned_date=TODAY - timedelta(days=1),
        now=NOW,
    )
    late_target = TODAY + timedelta(days=2)
    # 未确认：抛错、不写库
    with pytest.raises(PlanLateConfirmationError):
        svc.move_task_plan_date(task.id, late_target, now=NOW)
    assert svc.get_task(task.id).planned_date == TODAY - timedelta(days=1)
    # 确认后：写入，且不产生延期历史、不改截止
    moved = svc.move_task_plan_date(
        task.id, late_target, confirmed_late=True, now=NOW
    )
    assert moved.planned_date == late_target
    assert moved.due_date == TODAY
    assert moved.delay_count == 0
    assert svc.get_delay_history(task.id) == []


def test_target_equal_due_date_no_confirmation(svc):
    """本版本拖动不改计划时间：目标日期==截止日期不因时间弹确认。"""
    task = svc.create_task(
        "等于截止", due_date=TODAY + timedelta(days=2), due_time="09:00",
        planned_date=TODAY, planned_time="20:00", now=NOW,
    )
    preview = svc.preview_plan_date_move(task.id, TODAY + timedelta(days=2))
    assert not preview.requires_late_confirm
    moved = svc.move_task_plan_date(task.id, TODAY + timedelta(days=2), now=NOW)
    assert moved.planned_date == TODAY + timedelta(days=2)


# ---------- 周期实例 ----------

def _instance_on(recurring, rule_id, day):
    return next(
        t for t in recurring.list_instances(rule_id)
        if t.recurrence_occurrence_date == day
    )


def test_move_recurring_instance_sets_override_keeps_identity(svc, recurring):
    rule = recurring.create_rule("每日", "daily", TODAY)
    inst = _instance_on(recurring, rule.id, TODAY)
    assert inst.planned_date == TODAY and not inst.is_recurrence_override
    target = TODAY + timedelta(days=2)
    # 每日实例 due_date==发生日期，移到更晚需确认
    moved = svc.move_task_plan_date(
        inst.id, target, confirmed_late=True, now=NOW
    )
    assert moved.planned_date == target
    assert moved.is_recurrence_override is True
    # 身份不变
    assert moved.recurrence_rule_id == rule.id
    assert moved.recurrence_occurrence_date == TODAY


def test_move_recurring_instance_does_not_touch_siblings(svc, recurring):
    rule = recurring.create_rule("每日", "daily", TODAY)
    inst = _instance_on(recurring, rule.id, TODAY)
    others_before = {
        t.id: (t.planned_date, t.is_recurrence_override)
        for t in recurring.list_instances(rule.id) if t.id != inst.id
    }
    svc.move_task_plan_date(
        inst.id, TODAY + timedelta(days=3), confirmed_late=True, now=NOW
    )
    others_after = {
        t.id: (t.planned_date, t.is_recurrence_override)
        for t in recurring.list_instances(rule.id) if t.id != inst.id
    }
    assert others_before == others_after


def test_moved_instance_not_regenerated(svc, recurring, repository):
    rule = recurring.create_rule("每日", "daily", TODAY)
    inst = _instance_on(recurring, rule.id, TODAY)
    count_before = len(repository.list_by_rule(rule.id))
    svc.move_task_plan_date(
        inst.id, TODAY + timedelta(days=2), confirmed_late=True, now=NOW
    )
    # 再次执行生成器：原发生日期仍被该实例占用，不得重复生成
    created = recurring.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30), now=NOW
    )
    assert created == 0
    assert len(repository.list_by_rule(rule.id)) == count_before
    # 同规则同 occurrence_date 只有一条
    at_origin = [
        t for t in repository.list_by_rule(rule.id)
        if t.recurrence_occurrence_date == TODAY
    ]
    assert len(at_origin) == 1
    assert at_origin[0].id == inst.id


def test_move_overdue_instance_keeps_status(svc, recurring):
    # 起始于昨天、截止时间已过 -> 今天实例逾期；仍可拖动
    rule = recurring.create_rule(
        "每日", "daily", TODAY - timedelta(days=1), due_time="08:00"
    )
    inst = _instance_on(recurring, rule.id, TODAY)
    assert inst.view_status(NOW) is TaskViewStatus.OVERDUE
    moved = svc.move_task_plan_date(
        inst.id, TODAY + timedelta(days=1), confirmed_late=True, now=NOW
    )
    assert moved.planned_date == TODAY + timedelta(days=1)
    # 逾期仍按 due 判定（due_date 未变，仍逾期）
    assert moved.view_status(NOW) is TaskViewStatus.OVERDUE
    assert moved.is_recurrence_override is True


def test_move_delayed_task_keeps_delay_history(svc):
    task = svc.create_task(
        "延期任务", due_date=TODAY + timedelta(days=1),
        planned_date=TODAY, now=NOW,
    )
    svc.postpone_task(task.id, TODAY + timedelta(days=4), now=NOW)
    assert svc.get_task(task.id).delay_count == 1
    moved = svc.move_task_plan_date(task.id, TODAY + timedelta(days=2), now=NOW)
    assert moved.planned_date == TODAY + timedelta(days=2)
    assert moved.delay_count == 1
    assert len(svc.get_delay_history(task.id)) == 1
    assert moved.view_status(NOW) is TaskViewStatus.DELAYED
