"""v0.6 周期任务服务：幂等生成、实例内容、生命周期、规则编辑与跳过。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest

from app.models.goal import GoalType
from app.models.recurrence import RecurrenceStatus, RecurrenceType
from app.models.task import TaskStatus
from app.services.recurring_task_service import RecurringTaskService
from app.services.task_service import TaskService, TaskValidationError

NOW = datetime(2026, 7, 4, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture
def clock_service(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def recurring(rule_repository, repository):
    return RecurringTaskService(
        rule_repository, repository, clock=lambda: NOW
    )


def _goal(goal_service, title="周期目标"):
    return goal_service.create_goal(
        title=title, goal_type=GoalType.MONTH,
        start_date=TODAY, end_date=TODAY + timedelta(days=30),
    )


# ---------- 创建与生成窗口 ----------

def test_create_daily_rule_generates_30_day_window(recurring, repository):
    rule = recurring.create_rule("每日晨读", "daily", TODAY)
    instances = repository.list_by_rule(rule.id)
    assert len(instances) == 31  # 今天 ~ 今天后 30 天
    assert instances[0].recurrence_occurrence_date == TODAY
    assert instances[-1].recurrence_occurrence_date == TODAY + timedelta(days=30)


def test_past_start_date_does_not_backfill(recurring, repository):
    """start_date 早于今天也只从今天开始生成，不补历史欠账。"""
    rule = recurring.create_rule(
        "补历史测试", "daily", TODAY - timedelta(days=60)
    )
    instances = repository.list_by_rule(rule.id)
    assert min(t.recurrence_occurrence_date for t in instances) == TODAY


def test_end_date_limits_generation(recurring, repository):
    rule = recurring.create_rule(
        "有结束日期", "daily", TODAY, end_date=TODAY + timedelta(days=3)
    )
    instances = repository.list_by_rule(rule.id)
    assert len(instances) == 4
    assert max(t.recurrence_occurrence_date for t in instances) == (
        TODAY + timedelta(days=3)
    )


def test_ensure_range_is_idempotent(recurring, repository):
    rule = recurring.create_rule("幂等", "daily", TODAY)
    before = len(repository.list_by_rule(rule.id))
    assert recurring.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30)
    ) == 0
    assert recurring.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30)
    ) == 0
    assert len(repository.list_by_rule(rule.id)) == before


def test_calendar_range_extends_future_only(recurring, repository):
    rule = recurring.create_rule("向前生成", "daily", TODAY)
    # 浏览过去月份：不新增
    assert recurring.ensure_instances_for_range(
        TODAY - timedelta(days=40), TODAY - timedelta(days=10)
    ) == 0
    # 浏览更远的未来：补充新日期
    created = recurring.ensure_instances_for_range(
        TODAY + timedelta(days=31), TODAY + timedelta(days=35)
    )
    assert created == 5
    assert len(repository.list_by_rule(rule.id)) == 36


# ---------- 实例内容 ----------

def test_instance_fields_copy_from_rule(
    recurring, repository, clock_service, goal_service
):
    goal = _goal(goal_service)
    rule = recurring.create_rule(
        "复习数据结构", "weekly", TODAY,
        weekly_days=(0, 2, 4), description="链表与树",
        importance=5, planned_time="19:00",
        due_offset_days=2, due_time="23:00",
        goal_ids=[goal.id],
    )
    instances = repository.list_by_rule(rule.id)
    assert instances, "weekly 规则应生成实例"
    task = instances[0]
    occurrence = task.recurrence_occurrence_date
    assert occurrence.weekday() in (0, 2, 4)
    assert task.title == "复习数据结构"
    assert task.description == "链表与树"
    assert task.importance == 5
    assert task.planned_date == occurrence
    assert task.planned_time == time(19, 0)
    assert task.due_date == occurrence + timedelta(days=2)
    assert task.due_time == time(23, 0)
    assert task.status is TaskStatus.PENDING
    assert not task.is_recurrence_override
    # 目标关联复制；任务依赖不复制
    assert [g.id for g in clock_service.get_linked_goals(task.id)] == [goal.id]
    # 周期实例仍是普通任务，可按原服务读取
    assert clock_service.get_task(task.id).recurrence_rule_id == rule.id


# ---------- 生命周期 ----------

def test_pause_stops_generation_and_keeps_instances(recurring, repository):
    rule = recurring.create_rule("暂停测试", "daily", TODAY)
    before = len(repository.list_by_rule(rule.id))
    recurring.pause_rule(rule.id)
    assert recurring.ensure_instances_for_range(
        TODAY + timedelta(days=31), TODAY + timedelta(days=40)
    ) == 0
    assert len(repository.list_by_rule(rule.id)) == before  # 已有实例保留


def test_resume_regenerates_future(recurring, repository):
    rule = recurring.create_rule("恢复测试", "daily", TODAY)
    recurring.pause_rule(rule.id)
    # 暂停期间手动删掉一个未来实例（模拟时间流逝后缺口）
    victim = repository.list_by_rule(rule.id)[-1]
    repository.delete(victim.id)
    resumed = recurring.resume_rule(rule.id)
    assert resumed.status is RecurrenceStatus.ACTIVE
    assert len(repository.list_by_rule(rule.id)) == 31  # 缺口被补齐


def test_archive_stops_generation_and_restore_recovers(recurring, repository):
    rule = recurring.create_rule("归档测试", "daily", TODAY)
    recurring.archive_rule(rule.id)
    archived = recurring.get_rule(rule.id)
    assert archived.status is RecurrenceStatus.ARCHIVED
    assert archived.archived_at is not None
    assert recurring.ensure_instances_for_range(
        TODAY + timedelta(days=31), TODAY + timedelta(days=40)
    ) == 0
    # 归档规则默认不出现在列表；include_archived 可见
    assert rule.id not in [r.id for r in recurring.list_rules()]
    assert rule.id in [
        r.id for r in recurring.list_rules(include_archived=True)
    ]
    restored = recurring.restore_rule(rule.id)
    assert restored.status is RecurrenceStatus.ACTIVE


def test_complete_instance_does_not_touch_rule_or_siblings(
    recurring, repository, clock_service
):
    rule = recurring.create_rule("完成隔离", "daily", TODAY)
    instances = repository.list_by_rule(rule.id)
    clock_service.complete_task(instances[0].id, now=NOW)
    assert recurring.get_rule(rule.id).status is RecurrenceStatus.ACTIVE
    others = [
        t for t in repository.list_by_rule(rule.id) if t.id != instances[0].id
    ]
    assert all(t.status is TaskStatus.PENDING for t in others)
    # 恢复未完成同样只影响本次
    clock_service.reopen_task(instances[0].id, now=NOW)
    assert recurring.get_rule(rule.id).status is RecurrenceStatus.ACTIVE


# ---------- override 标记 ----------

def test_editing_instance_marks_override(recurring, repository, clock_service):
    rule = recurring.create_rule("编辑标记", "daily", TODAY)
    task = repository.list_by_rule(rule.id)[0]
    clock_service.update_task(
        task.id, title="单独改过的标题", due_date=task.due_date, now=NOW
    )
    assert repository.get(task.id).is_recurrence_override


def test_postponing_instance_marks_override(
    recurring, repository, clock_service
):
    rule = recurring.create_rule("延期标记", "daily", TODAY)
    task = repository.list_by_rule(rule.id)[0]
    clock_service.postpone_task(
        task.id, task.due_date + timedelta(days=3), now=NOW
    )
    updated = repository.get(task.id)
    assert updated.is_recurrence_override
    assert updated.delay_count == 1


def test_replacing_instance_goals_marks_override(
    recurring, repository, clock_service, goal_service
):
    goal = _goal(goal_service)
    rule = recurring.create_rule("目标标记", "daily", TODAY)
    task = repository.list_by_rule(rule.id)[0]
    clock_service.replace_task_goals(task.id, [goal.id])
    assert repository.get(task.id).is_recurrence_override


# ---------- 规则编辑与安全重建 ----------

def test_update_rule_rebuilds_only_safe_future_instances(
    recurring, repository, clock_service, goal_service
):
    goal_old = _goal(goal_service, "旧目标")
    goal_new = _goal(goal_service, "新目标")
    rule = recurring.create_rule(
        "旧标题", "daily", TODAY, importance=2, goal_ids=[goal_old.id]
    )
    instances = repository.list_by_rule(rule.id)
    done = instances[1]
    delayed = instances[2]
    edited = instances[3]
    skipped = instances[4]
    clock_service.complete_task(done.id, now=NOW)
    clock_service.postpone_task(
        delayed.id, delayed.due_date + timedelta(days=5), now=NOW
    )
    clock_service.update_task(
        edited.id, title="我单独改过", due_date=edited.due_date, now=NOW
    )
    recurring.skip_occurrence(repository.get(skipped.id))

    recurring.update_rule(
        rule.id, title="新标题", recurrence_type="daily",
        start_date=TODAY, importance=4, goal_ids=[goal_new.id],
    )
    after = {
        t.recurrence_occurrence_date: t
        for t in repository.list_by_rule(rule.id)
    }
    # 已完成 / 已延期 / 已单独编辑的实例保持原样
    assert after[done.recurrence_occurrence_date].title == "旧标题"
    assert after[done.recurrence_occurrence_date].status is TaskStatus.COMPLETED
    assert after[delayed.recurrence_occurrence_date].title == "旧标题"
    assert after[delayed.recurrence_occurrence_date].delay_count == 1
    assert after[edited.recurrence_occurrence_date].title == "我单独改过"
    # 已跳过的日期不被重建
    assert skipped.recurrence_occurrence_date not in after
    # 其余未来实例按新规则重建：新标题、新重要程度、新目标
    rebuilt = after[TODAY]
    assert rebuilt.title == "新标题"
    assert rebuilt.importance == 4
    assert [g.id for g in clock_service.get_linked_goals(rebuilt.id)] == [
        goal_new.id
    ]
    # 保持不变的实例仍关联旧目标
    assert [
        g.id for g in clock_service.get_linked_goals(
            after[done.recurrence_occurrence_date].id
        )
    ] == [goal_old.id]
    # 每个日期最多一个实例（无重复）
    assert len(after) == len(repository.list_by_rule(rule.id))


def test_update_rule_does_not_duplicate_instances(recurring, repository):
    rule = recurring.create_rule("防重复", "daily", TODAY)
    recurring.update_rule(
        rule.id, title="防重复改", recurrence_type="daily", start_date=TODAY
    )
    instances = repository.list_by_rule(rule.id)
    dates = [t.recurrence_occurrence_date for t in instances]
    assert len(dates) == len(set(dates)) == 31


# ---------- 跳过本次 ----------

def test_skip_occurrence_writes_exception_and_deletes(
    recurring, repository, rule_repository
):
    rule = recurring.create_rule("跳过", "daily", TODAY)
    target = repository.list_by_rule(rule.id)[2]
    day = target.recurrence_occurrence_date
    neighbors = {
        t.recurrence_occurrence_date
        for t in repository.list_by_rule(rule.id)
        if t.id != target.id
    }
    recurring.skip_occurrence(target)
    # 实例已删除、例外已登记
    assert repository.get(target.id) is None
    assert day in rule_repository.skipped_dates(rule.id)
    # 相邻日期不受影响；规则保持 active
    assert {
        t.recurrence_occurrence_date for t in repository.list_by_rule(rule.id)
    } == neighbors
    assert recurring.get_rule(rule.id).status is RecurrenceStatus.ACTIVE
    # 刷新 / 重启后也不会重生成这一天
    assert recurring.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30)
    ) == 0
    assert day not in {
        t.recurrence_occurrence_date for t in repository.list_by_rule(rule.id)
    }


def test_skip_rejects_non_recurring_task(recurring, clock_service):
    task = clock_service.create_task("普通任务", due_date=TODAY, now=NOW)
    with pytest.raises(TaskValidationError):
        recurring.skip_occurrence(task)
    # 非周期任务的正常删除行为不变
    clock_service.delete_task(task.id)
    assert clock_service.get_task(task.id) is None


# ---------- 校验 ----------

@pytest.mark.parametrize("kwargs, message_part", [
    (dict(title="  ", recurrence_type="daily"), "标题"),
    (dict(title="x", recurrence_type="hourly"), "重复方式"),
    (dict(title="x", recurrence_type="weekly", weekly_days=()), "星期"),
    (dict(title="x", recurrence_type="monthly", monthly_day=0), "1 到 31"),
    (dict(title="x", recurrence_type="monthly", monthly_day=32), "1 到 31"),
    (dict(title="x", recurrence_type="daily", due_offset_days=-1), "非负"),
    (dict(title="x", recurrence_type="daily", planned_time="25:00"), "计划时间"),
    (dict(title="x", recurrence_type="daily", due_time="很晚"), "截止时间"),
])
def test_create_rule_validation_errors(recurring, kwargs, message_part):
    with pytest.raises(TaskValidationError) as exc_info:
        recurring.create_rule(start_date=TODAY, **kwargs)
    assert message_part in str(exc_info.value)


def test_end_date_before_start_rejected(recurring):
    with pytest.raises(TaskValidationError):
        recurring.create_rule(
            "边界", "daily", TODAY, end_date=TODAY - timedelta(days=1)
        )


def test_next_occurrence_respects_skips(recurring, repository):
    rule = recurring.create_rule("下一次", "daily", TODAY)
    assert recurring.next_occurrence(rule, TODAY) == TODAY
    recurring.skip_occurrence(repository.list_by_rule(rule.id)[0])
    assert recurring.next_occurrence(rule, TODAY) == TODAY + timedelta(days=1)
