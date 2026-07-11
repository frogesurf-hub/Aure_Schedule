"""v0.8 ReminderService：候选分类、标签、去重与重算（固定时钟）。"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models.reminder import ReminderKind, ReminderSeverity
from app.services.recurring_task_service import RecurringTaskService
from app.services.reminder_service import ReminderService
from app.services.task_service import TaskService

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture
def svc(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def recurring(rule_repository, repository):
    return RecurringTaskService(rule_repository, repository, clock=lambda: NOW)


@pytest.fixture
def reminders(svc, reminder_repository, dependency_service):
    return ReminderService(
        svc, reminder_repository, clock=lambda: NOW,
        dependency_service=dependency_service,
    )


def _by_severity(batches):
    return {b.severity: b for b in batches}


def _ids(batch):
    return {item.task_id for item in batch.items}


# ---------- 分类 ----------

def test_overdue_only_in_startup_overdue_batch(svc, reminders):
    t = svc.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    batches = _by_severity(reminders.startup_batches(NOW))
    assert ReminderSeverity.OVERDUE in batches
    assert t.id in _ids(batches[ReminderSeverity.OVERDUE])
    # 不进入今天 / 近期
    for sev in (ReminderSeverity.TODAY, ReminderSeverity.SOON):
        if sev in batches:
            assert t.id not in _ids(batches[sev])


def test_today_not_in_soon_batch(svc, reminders):
    t = svc.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    batches = _by_severity(reminders.startup_batches(NOW))
    assert t.id in _ids(batches[ReminderSeverity.TODAY])
    assert ReminderSeverity.SOON not in batches


def test_soon_1_to_15_days_in_soon(svc, reminders):
    t = svc.create_task("近期", due_date=TODAY + timedelta(days=5), now=NOW)
    batches = _by_severity(reminders.startup_batches(NOW))
    assert t.id in _ids(batches[ReminderSeverity.SOON])


def test_beyond_15_days_not_reminded(svc, reminders):
    svc.create_task("很远", due_date=TODAY + timedelta(days=16), now=NOW)
    batches = reminders.startup_batches(NOW)
    assert batches == []


def test_soon_labels_15_7_3_1(svc, reminders):
    d15 = svc.create_task("d15", due_date=TODAY + timedelta(days=15), now=NOW)
    d7 = svc.create_task("d7", due_date=TODAY + timedelta(days=7), now=NOW)
    d3 = svc.create_task("d3", due_date=TODAY + timedelta(days=3), now=NOW)
    d1 = svc.create_task("d1", due_date=TODAY + timedelta(days=1), now=NOW)
    soon = _by_severity(reminders.startup_batches(NOW))[ReminderSeverity.SOON]
    labels = {item.task_id: item.label for item in soon.items}
    assert labels[d15.id] == "距截止 15 天"
    assert labels[d7.id] == "距截止 7 天"
    assert labels[d3.id] == "距截止 3 天"
    assert labels[d1.id] == "明天截止"


def test_completed_and_skipped_and_none_not_reminded(svc, reminders, recurring):
    done = svc.create_task("完成", due_date=TODAY, now=NOW)
    svc.complete_task(done.id, now=NOW)
    rule = recurring.create_rule("每日", "daily", TODAY)
    inst = next(
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    recurring.skip_occurrence(inst)  # 跳过 -> 实例删除
    batches = reminders.startup_batches(NOW)
    all_ids = {i.task_id for b in batches for i in b.items}
    assert done.id not in all_ids
    assert inst.id not in all_ids


def test_recurring_instance_is_eligible(svc, reminders, recurring):
    rule = recurring.create_rule("每日", "daily", TODAY, due_time="23:00")
    inst = next(
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    batches = _by_severity(reminders.startup_batches(NOW))
    assert inst.id in _ids(batches[ReminderSeverity.TODAY])


def test_waiting_predecessor_still_reminded(svc, reminders):
    pred = svc.create_task("前置", due_date=TODAY + timedelta(days=1), now=NOW)
    succ = svc.create_task(
        "等待中", due_date=TODAY, due_time="23:00",
        predecessor_ids=[pred.id], now=NOW,
    )
    batches = _by_severity(reminders.startup_batches(NOW))
    assert succ.id in _ids(batches[ReminderSeverity.TODAY])


def test_delayed_task_uses_new_due_date(svc, reminders):
    t = svc.create_task("延期", due_date=TODAY + timedelta(days=2), now=NOW)
    svc.postpone_task(t.id, TODAY + timedelta(days=8), now=NOW)
    soon = _by_severity(reminders.startup_batches(NOW))[ReminderSeverity.SOON]
    label = {i.task_id: i.label for i in soon.items}[t.id]
    assert label == "距截止 8 天"


def test_planned_date_change_does_not_change_eligibility(svc, reminders):
    t = svc.create_task(
        "改计划", due_date=TODAY + timedelta(days=5), planned_date=TODAY,
        now=NOW,
    )
    svc.move_task_plan_date(t.id, TODAY + timedelta(days=3), now=NOW)
    soon = _by_severity(reminders.startup_batches(NOW))[ReminderSeverity.SOON]
    label = {i.task_id: i.label for i in soon.items}[t.id]
    assert label == "距截止 5 天"   # 仍按截止日期，不受计划日期影响


# ---------- 去重 ----------

def test_startup_soon_dedup_same_day(svc, reminders):
    svc.create_task("近期", due_date=TODAY + timedelta(days=5), now=NOW)
    first = _by_severity(reminders.startup_batches(NOW))
    assert ReminderSeverity.SOON in first
    second = _by_severity(reminders.startup_batches(NOW))
    assert ReminderSeverity.SOON not in second   # 同日重复启动不再提醒


def test_startup_today_dedup_but_overdue_repeats(svc, reminders):
    svc.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    svc.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    first = _by_severity(reminders.startup_batches(NOW))
    assert ReminderSeverity.TODAY in first
    assert ReminderSeverity.OVERDUE in first
    second = _by_severity(reminders.startup_batches(NOW))
    assert ReminderSeverity.TODAY not in second     # 今天截止去重
    assert ReminderSeverity.OVERDUE in second        # 逾期每次启动都出现


def test_nightly_dedup_same_day_but_after_startup(svc, reminders):
    svc.create_task("近期", due_date=TODAY + timedelta(days=5), now=NOW)
    reminders.startup_batches(NOW)   # 启动近期已递送
    night = datetime(2026, 7, 15, 23, 0, 0)
    first = reminders.nightly_batch(night)
    assert first is not None          # 仍允许 23:00 晚间一次
    assert reminders.nightly_batch(night) is None   # 同晚重复 tick 不再提醒


def test_due_day_slot_dedup_per_slot(svc, reminders):
    svc.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    nine = datetime(2026, 7, 15, 9, 0, 0)
    assert reminders.due_day_slot_batch("09:00", nine) is not None
    assert reminders.due_day_slot_batch("09:00", nine) is None   # 同时段去重
    twelve = datetime(2026, 7, 15, 12, 0, 0)
    assert reminders.due_day_slot_batch("12:00", twelve) is not None  # 新时段


def test_new_due_snapshot_re_eligible(svc, reminders):
    t = svc.create_task("重算", due_date=TODAY + timedelta(days=5), now=NOW)
    reminders.startup_batches(NOW)   # 递送 snapshot=+5
    assert ReminderSeverity.SOON not in _by_severity(
        reminders.startup_batches(NOW)
    )
    # 延期改变截止快照 -> 重新获得资格
    svc.postpone_task(t.id, TODAY + timedelta(days=8), now=NOW)
    again = _by_severity(reminders.startup_batches(NOW))
    assert ReminderSeverity.SOON in again
    assert t.id in _ids(again[ReminderSeverity.SOON])


def test_body_truncates_to_three_with_more(svc, reminders):
    for i in range(5):
        svc.create_task(f"任务{i}", due_date=TODAY, due_time="23:00", now=NOW)
    today = _by_severity(reminders.startup_batches(NOW))[ReminderSeverity.TODAY]
    assert today.total == 5
    body = today.body(max_lines=3)
    assert body.count("•") == 3
    assert "另有 2 个任务/周期规则" in body


# ---------- 首页“需要关注” ----------

def test_attention_items_priority_and_cap(svc, reminders):
    for i in range(4):
        svc.create_task(f"逾期{i}", due_date=TODAY - timedelta(days=i + 1), now=NOW)
    for i in range(4):
        svc.create_task(f"今天{i}", due_date=TODAY, due_time="23:00", now=NOW)
    items, total = reminders.attention_items(NOW)
    assert total == 8
    # 每类最多 3，逾期排在前
    assert items[0].severity is ReminderSeverity.OVERDUE
    overdue_shown = [i for i in items if i.severity is ReminderSeverity.OVERDUE]
    assert len(overdue_shown) == 3


def test_attention_empty_when_no_risk(svc, reminders):
    svc.create_task("很远", due_date=TODAY + timedelta(days=40), now=NOW)
    items, total = reminders.attention_items(NOW)
    assert items == [] and total == 0
