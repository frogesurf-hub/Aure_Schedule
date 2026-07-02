"""服务层测试：校验规则、状态变更、首页统计。"""
from __future__ import annotations

import time as time_module
from datetime import date, time, timedelta

import pytest

from app.models.task import TaskStatus
from app.services.task_service import (
    TaskNotFoundError,
    TaskValidationError,
)


# ---------- 校验 ----------

def test_empty_title_rejected(service):
    with pytest.raises(TaskValidationError):
        service.create_task("", due_date=date.today())


def test_whitespace_title_rejected(service):
    with pytest.raises(TaskValidationError):
        service.create_task("   ", due_date=date.today())


def test_missing_due_date_rejected(service):
    with pytest.raises(TaskValidationError):
        service.create_task("任务", due_date=None)


def test_invalid_due_date_rejected(service):
    with pytest.raises(TaskValidationError):
        service.create_task("任务", due_date="2026-13-40")
    with pytest.raises(TaskValidationError):
        service.create_task("任务", due_date="不是日期")


def test_invalid_due_time_rejected(service):
    with pytest.raises(TaskValidationError):
        service.create_task("任务", due_date=date.today(), due_time="25:00")
    with pytest.raises(TaskValidationError):
        service.create_task("任务", due_date=date.today(), due_time="哈哈")


@pytest.mark.parametrize("importance", [0, 6, -1, "abc"])
def test_invalid_importance_rejected(service, importance):
    with pytest.raises(TaskValidationError):
        service.create_task(
            "任务", due_date=date.today(), importance=importance
        )


def test_defaults(service):
    task = service.create_task("默认值任务", due_date=date.today())
    assert task.importance == 3
    assert task.description == ""
    assert task.due_time is None
    assert task.status is TaskStatus.PENDING


def test_string_inputs_accepted(service):
    task = service.create_task(
        "  字符串输入  ", due_date="2026-09-01", due_time="08:05"
    )
    assert task.title == "字符串输入"
    assert task.due_date == date(2026, 9, 1)
    assert task.due_time == time(8, 5)


# ---------- 状态变更 ----------

def test_complete_sets_completed_at(service):
    task = service.create_task("要完成", due_date=date.today())
    completed = service.complete_task(task.id)
    assert completed.status is TaskStatus.COMPLETED
    assert completed.completed_at is not None


def test_reopen_clears_completed_at(service):
    task = service.create_task("反复横跳", due_date=date.today())
    service.complete_task(task.id)
    reopened = service.reopen_task(task.id)
    assert reopened.status is TaskStatus.PENDING
    assert reopened.completed_at is None


def test_complete_is_idempotent(service):
    task = service.create_task("重复完成", due_date=date.today())
    first = service.complete_task(task.id)
    second = service.complete_task(task.id)
    assert first.completed_at == second.completed_at


def test_update_changes_fields_and_updated_at(service):
    task = service.create_task("原标题", due_date=date.today())
    time_module.sleep(1.05)  # 时间戳精确到秒，确保 updated_at 变化
    updated = service.update_task(
        task.id,
        title="新标题",
        due_date=date.today() + timedelta(days=1),
        description="新描述",
        due_time="20:00",
        importance=5,
    )
    assert updated.title == "新标题"
    assert updated.importance == 5
    assert updated.updated_at > task.created_at
    assert updated.created_at == task.created_at


def test_update_keeps_completion_state(service):
    task = service.create_task("已完成后编辑", due_date=date.today())
    service.complete_task(task.id)
    updated = service.update_task(
        task.id, title="编辑后", due_date=date.today()
    )
    assert updated.status is TaskStatus.COMPLETED
    assert updated.completed_at is not None


def test_complete_and_reopen_move_between_filter_lists(service):
    task = service.create_task("流转任务", due_date=date.today())

    service.complete_task(task.id)
    pending_ids = {t.id for t in service.list_tasks(status=TaskStatus.PENDING)}
    completed_ids = {
        t.id for t in service.list_tasks(status=TaskStatus.COMPLETED)
    }
    assert task.id not in pending_ids
    assert task.id in completed_ids

    service.reopen_task(task.id)
    pending_ids = {t.id for t in service.list_tasks(status=TaskStatus.PENDING)}
    completed_ids = {
        t.id for t in service.list_tasks(status=TaskStatus.COMPLETED)
    }
    assert task.id in pending_ids
    assert task.id not in completed_ids


def test_service_accepts_string_status(service):
    task = service.create_task("字符串筛选", due_date=date.today())
    assert [t.id for t in service.list_tasks(status="pending")] == [task.id]
    assert service.list_tasks(status="completed") == []


def test_operations_on_missing_task(service):
    with pytest.raises(TaskNotFoundError):
        service.complete_task(9999)
    with pytest.raises(TaskNotFoundError):
        service.update_task(9999, title="x", due_date=date.today())
    with pytest.raises(TaskNotFoundError):
        service.delete_task(9999)


# ---------- 首页统计 ----------

def test_dashboard_summary(service):
    today = date.today()
    service.create_task("今日未完成", due_date=today)
    done = service.create_task("今日已完成", due_date=today)
    service.complete_task(done.id)

    in_window_near = service.create_task(
        "明天", due_date=today + timedelta(days=1)
    )
    in_window_far = service.create_task(
        "第七天", due_date=today + timedelta(days=7)
    )
    service.create_task("第八天·窗口外", due_date=today + timedelta(days=8))
    future_done = service.create_task(
        "窗口内但已完成", due_date=today + timedelta(days=3)
    )
    service.complete_task(future_done.id)

    summary = service.get_dashboard_summary()
    assert summary.today_pending == 1
    assert summary.today_completed == 1
    assert summary.today_total == 2
    assert summary.progress_percent == 50
    assert [t.id for t in summary.upcoming] == [
        in_window_near.id,
        in_window_far.id,
    ]


def test_dashboard_summary_empty_day(service):
    summary = service.get_dashboard_summary()
    assert summary.today_total == 0
    assert summary.progress_percent is None
    assert summary.upcoming == []
