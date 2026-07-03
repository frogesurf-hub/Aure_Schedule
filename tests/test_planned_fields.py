"""v0.5 计划安排字段：校验、持久化与“计划 ≠ 截止”的隔离规则。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest

from app.models.task import TaskStatus, TaskViewStatus
from app.services.task_service import TaskValidationError

TODAY = date(2026, 7, 9)
NOW = datetime(2026, 7, 9, 12, 0, 0)


def test_create_task_with_planned_date_only(service):
    task = service.create_task(
        "只有计划日期", due_date=TODAY + timedelta(days=3),
        planned_date=TODAY, now=NOW,
    )
    loaded = service.get_task(task.id)
    assert loaded.planned_date == TODAY
    assert loaded.planned_time is None


def test_create_task_with_planned_date_and_time(service):
    task = service.create_task(
        "计划日期加时间", due_date=TODAY + timedelta(days=3),
        planned_date="2026-07-09", planned_time="19:00", now=NOW,
    )
    loaded = service.get_task(task.id)
    assert loaded.planned_date == date(2026, 7, 9)
    assert loaded.planned_time == time(19, 0)


def test_update_task_changes_planned_date(service):
    task = service.create_task(
        "改计划", due_date=TODAY + timedelta(days=5),
        planned_date=TODAY, planned_time="09:00", now=NOW,
    )
    service.update_task(
        task.id, title="改计划", due_date=TODAY + timedelta(days=5),
        planned_date=TODAY + timedelta(days=2), planned_time="20:30", now=NOW,
    )
    loaded = service.get_task(task.id)
    assert loaded.planned_date == TODAY + timedelta(days=2)
    assert loaded.planned_time == time(20, 30)


def test_clearing_planned_date_clears_planned_time(service):
    task = service.create_task(
        "清空计划", due_date=TODAY + timedelta(days=5),
        planned_date=TODAY, planned_time="19:00", now=NOW,
    )
    service.update_task(
        task.id, title="清空计划", due_date=TODAY + timedelta(days=5),
        planned_date=None, planned_time=None, now=NOW,
    )
    loaded = service.get_task(task.id)
    assert loaded.planned_date is None
    assert loaded.planned_time is None


def test_planned_time_without_date_is_rejected(service):
    with pytest.raises(TaskValidationError):
        service.create_task(
            "非法", due_date=TODAY, planned_time="19:00", now=NOW,
        )
    task = service.create_task("合法", due_date=TODAY, now=NOW)
    with pytest.raises(TaskValidationError):
        service.update_task(
            task.id, title="合法", due_date=TODAY,
            planned_date=None, planned_time="19:00", now=NOW,
        )


@pytest.mark.parametrize("bad_date", ["2026-13-99", "不是日期", "07/09/2026", 123])
def test_invalid_planned_date_rejected(service, bad_date):
    with pytest.raises(TaskValidationError):
        service.create_task(
            "非法日期", due_date=TODAY, planned_date=bad_date, now=NOW,
        )


@pytest.mark.parametrize("bad_time", ["25:00", "很晚", "7点", 19])
def test_invalid_planned_time_rejected(service, bad_time):
    with pytest.raises(TaskValidationError):
        service.create_task(
            "非法时间", due_date=TODAY, planned_date=TODAY,
            planned_time=bad_time, now=NOW,
        )


def test_planned_fields_do_not_affect_overdue(service):
    """逾期只看截止安排：计划已过期不算逾期，截止已过必然逾期。"""
    plan_passed = service.create_task(
        "计划已过", due_date=TODAY + timedelta(days=3),
        planned_date=TODAY - timedelta(days=2), planned_time="08:00", now=NOW,
    )
    assert plan_passed.view_status(NOW) is TaskViewStatus.INCOMPLETE
    assert not plan_passed.is_overdue(NOW)

    due_passed = service.create_task(
        "截止已过", due_date=TODAY - timedelta(days=1),
        planned_date=TODAY + timedelta(days=1), now=NOW,
    )
    assert due_passed.view_status(NOW) is TaskViewStatus.OVERDUE
    assert service.get_overdue_events(due_passed.id) == []
    service.reconcile_overdue_events(NOW)
    assert len(service.get_overdue_events(due_passed.id)) == 1
    # 计划已过但截止未到的任务不产生逾期事件
    assert service.get_overdue_events(plan_passed.id) == []


def test_postpone_keeps_planned_fields_and_delay_logic(service):
    task = service.create_task(
        "延期保留计划", due_date=TODAY + timedelta(days=1),
        planned_date=TODAY, planned_time="19:00", now=NOW,
    )
    service.postpone_task(task.id, TODAY + timedelta(days=4), now=NOW)
    loaded = service.get_task(task.id)
    assert loaded.delay_count == 1
    assert loaded.due_date == TODAY + timedelta(days=4)
    # 延期不得自动修改计划安排
    assert loaded.planned_date == TODAY
    assert loaded.planned_time == time(19, 0)
    assert loaded.view_status(NOW) is TaskViewStatus.DELAYED


def test_complete_and_reopen_keep_planned_fields(service):
    task = service.create_task(
        "完成保留计划", due_date=TODAY + timedelta(days=1),
        planned_date=TODAY, planned_time="19:00", now=NOW,
    )
    service.complete_task(task.id, now=NOW)
    loaded = service.get_task(task.id)
    assert loaded.status is TaskStatus.COMPLETED
    assert loaded.planned_date == TODAY
    assert loaded.planned_time == time(19, 0)
    service.reopen_task(task.id, now=NOW)
    loaded = service.get_task(task.id)
    assert loaded.status is TaskStatus.PENDING
    assert loaded.planned_date == TODAY
    assert loaded.planned_time == time(19, 0)


def test_list_planned_between_range_and_order(repository, service):
    service.create_task(
        "范围外", due_date=TODAY + timedelta(days=9),
        planned_date=TODAY + timedelta(days=8), now=NOW,
    )
    untimed_low = service.create_task(
        "未定时低", due_date=TODAY + timedelta(days=3),
        planned_date=TODAY, importance=2, now=NOW,
    )
    untimed_high = service.create_task(
        "未定时高", due_date=TODAY + timedelta(days=3),
        planned_date=TODAY, importance=5, now=NOW,
    )
    late = service.create_task(
        "晚间", due_date=TODAY + timedelta(days=3),
        planned_date=TODAY, planned_time="21:00", now=NOW,
    )
    early = service.create_task(
        "清晨", due_date=TODAY + timedelta(days=3),
        planned_date=TODAY, planned_time="07:30", now=NOW,
    )
    service.create_task("无计划", due_date=TODAY, now=NOW)

    tasks = repository.list_planned_between(TODAY, TODAY + timedelta(days=7))
    assert [task.id for task in tasks] == [
        early.id, late.id, untimed_high.id, untimed_low.id
    ]


def test_list_due_between_range_and_order(repository, service):
    service.create_task("范围外", due_date=TODAY + timedelta(days=9), now=NOW)
    untimed = service.create_task(
        "全天", due_date=TODAY, importance=1, now=NOW
    )
    late = service.create_task(
        "晚截止", due_date=TODAY, due_time="23:00", now=NOW
    )
    early = service.create_task(
        "早截止", due_date=TODAY, due_time="09:00", now=NOW
    )
    tasks = repository.list_due_between(TODAY, TODAY)
    assert [task.id for task in tasks] == [early.id, late.id, untimed.id]


def test_plan_warning_when_planned_date_after_due(service):
    message = service.plan_schedule_warning(
        TODAY + timedelta(days=3), None, TODAY, None
    )
    assert message == "计划日期晚于截止日期，请确认安排是否合理。"
    # 警告不阻止保存
    task = service.create_task(
        "计划晚于截止", due_date=TODAY,
        planned_date=TODAY + timedelta(days=3), now=NOW,
    )
    assert task.planned_date == TODAY + timedelta(days=3)


def test_plan_warning_when_planned_time_after_due_time(service):
    message = service.plan_schedule_warning(
        TODAY, "23:30", TODAY, "23:00"
    )
    assert message == "计划时间晚于截止时间，请确认安排是否合理。"


@pytest.mark.parametrize("planned_date, planned_time, due_time", [
    (None, None, "09:00"),                    # 未安排计划
    (TODAY - timedelta(days=1), None, None),  # 计划早于截止
    (TODAY, "08:00", "09:00"),                # 同日计划早于截止时间
    (TODAY, "10:00", None),                   # 截止无时间：仅日期比较
    (TODAY, None, "09:00"),                   # 计划无时间：仅日期比较
])
def test_plan_warning_absent_for_reasonable_plans(
    service, planned_date, planned_time, due_time
):
    assert service.plan_schedule_warning(
        planned_date, planned_time, TODAY, due_time
    ) is None


def test_planned_fields_roundtrip_via_repository(repository, service):
    """参数化写入 / 读取：字符串输入落库后按类型读出。"""
    task = service.create_task(
        "回读", due_date="2026-08-03", planned_date="2026-08-01",
        planned_time="06:05", now=NOW,
    )
    raw = repository._db.query_one(
        "SELECT planned_date, planned_time FROM tasks WHERE id = ?",
        (task.id,),
    )
    assert raw["planned_date"] == "2026-08-01"
    assert raw["planned_time"] == "06:05"
    loaded = repository.get(task.id)
    assert loaded.planned_date == date(2026, 8, 1)
    assert loaded.planned_time == time(6, 5)
