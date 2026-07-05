"""v0.6 展示优化：任务总览“任务来源”筛选（服务层语义）。"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models.task import TaskSource, TaskViewStatus
from app.services.recurring_task_service import RecurringTaskService
from app.services.task_service import TaskService

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture
def clock_service(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def recurring(rule_repository, repository):
    return RecurringTaskService(rule_repository, repository, clock=lambda: NOW)


def _titles(tasks):
    return {t.title for t in tasks}


@pytest.fixture
def seeded(clock_service, recurring):
    """普通任务 + 一条每日规则（含过去/今天/未来实例）。"""
    clock_service.create_task("普通A", due_date=TODAY, now=NOW)
    clock_service.create_task("普通B", due_date=TODAY + timedelta(days=1), now=NOW)
    # 规则从 5 天前开始：会生成今天及以后（不补历史），故实例发生日>=今天
    recurring.create_rule("每日打卡", "daily", TODAY - timedelta(days=5))
    return clock_service


def test_default_regular_hides_recurring(seeded):
    """默认（常规任务）：只显示普通任务，不含任何周期实例。"""
    tasks = seeded.list_tasks(now=NOW, source=TaskSource.REGULAR)
    assert _titles(tasks) == {"普通A", "普通B"}
    assert all(not t.is_recurrence_instance for t in tasks)


def test_regular_shows_all_regular_tasks(seeded):
    regular = seeded.list_tasks(now=NOW, source=TaskSource.REGULAR)
    assert len([t for t in regular if not t.is_recurrence_instance]) == 2


def test_recurring_pending_only_today_or_earlier_unfinished(
    clock_service, recurring
):
    rule = recurring.create_rule("每日", "daily", TODAY - timedelta(days=1))
    # 造一个今天的实例已完成、一个今天未完成、未来若干
    today_instances = [
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    ]
    assert today_instances
    pending = clock_service.list_tasks(
        now=NOW, source=TaskSource.RECURRING_PENDING
    )
    # 全部为周期实例、未完成、发生日期 <= 今天
    assert pending
    for task in pending:
        assert task.is_recurrence_instance
        assert not task.is_completed
        assert task.recurrence_occurrence_date <= TODAY
    # 不含未来实例
    assert all(
        t.recurrence_occurrence_date <= TODAY for t in pending
    )
    future_titles = [
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date > TODAY
    ]
    assert future_titles  # 存在未来实例
    assert all(t.recurrence_occurrence_date <= TODAY for t in pending)


def test_recurring_pending_includes_overdue_and_delayed(clock_service, recurring):
    rule = recurring.create_rule(
        "每日", "daily", TODAY - timedelta(days=1), due_time="08:00"
    )
    # 今天的实例，截止 08:00 已过 -> 逾期；仍属待处理
    pending = clock_service.list_tasks(
        now=NOW, source=TaskSource.RECURRING_PENDING
    )
    statuses = {t.view_status(NOW) for t in pending}
    assert TaskViewStatus.OVERDUE in statuses
    # 延期一个今天的实例，仍在待处理中
    today_task = next(
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    clock_service.postpone_task(
        today_task.id, TODAY + timedelta(days=2), now=NOW
    )
    pending = clock_service.list_tasks(
        now=NOW, source=TaskSource.RECURRING_PENDING
    )
    assert today_task.id in {t.id for t in pending}


def test_recurring_pending_excludes_future_and_completed(
    clock_service, recurring
):
    rule = recurring.create_rule("每日", "daily", TODAY)
    today_task = next(
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    clock_service.complete_task(today_task.id, now=NOW)
    pending = clock_service.list_tasks(
        now=NOW, source=TaskSource.RECURRING_PENDING
    )
    # 已完成的今天实例不在待处理；未来实例也不在
    assert today_task.id not in {t.id for t in pending}
    assert all(
        t.recurrence_occurrence_date <= TODAY and not t.is_completed
        for t in pending
    )


def test_recurring_all_shows_future(seeded, recurring):
    tasks = seeded.list_tasks(now=NOW, source=TaskSource.RECURRING_ALL)
    assert tasks
    assert all(t.is_recurrence_instance for t in tasks)
    assert any(t.recurrence_occurrence_date > TODAY for t in tasks)


def test_all_source_shows_regular_and_recurring(seeded):
    tasks = seeded.list_tasks(now=NOW, source=TaskSource.ALL)
    assert any(not t.is_recurrence_instance for t in tasks)  # 普通
    assert any(t.is_recurrence_instance for t in tasks)      # 周期实例
    assert {"普通A", "普通B"} <= _titles(tasks)


def test_source_combines_with_status_filter(clock_service, recurring):
    recurring.create_rule("每日", "daily", TODAY)
    # 全部周期实例 + 未完成状态：仍只含周期实例且均未完成
    tasks = clock_service.list_tasks(
        status=TaskViewStatus.INCOMPLETE, now=NOW,
        source=TaskSource.RECURRING_ALL,
    )
    assert tasks
    assert all(t.is_recurrence_instance and not t.is_completed for t in tasks)


def test_no_source_returns_everything(seeded):
    """source=None（旧调用方）不过滤：普通 + 周期实例都在。"""
    tasks = seeded.list_tasks(now=NOW)
    assert any(not t.is_recurrence_instance for t in tasks)
    assert any(t.is_recurrence_instance for t in tasks)
