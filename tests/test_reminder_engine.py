"""v0.8 通知服务与运行期调度器。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta

import pytest
from PySide6.QtWidgets import QApplication

from app.config.settings import SettingsStore
from app.models.reminder import ReminderSeverity
from app.services.notification_service import (
    FakeNotifier,
    FallbackNotifier,
    InAppToastNotifier,
    notify_batch,
)
from app.services.reminder_scheduler import ReminderScheduler
from app.services.reminder_service import ReminderService
from app.services.task_service import TaskService

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def svc(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def reminders(svc, reminder_repository):
    return ReminderService(svc, reminder_repository, clock=lambda: NOW)


@pytest.fixture
def settings(tmp_path):
    return SettingsStore(tmp_path / "settings.json")


class _RaisingNotifier:
    def send(self, *args, **kwargs):
        raise RuntimeError("native failure")


class _RecordingToastHost:
    def __init__(self):
        self.calls = []

    def show_toast(self, title, body, severity="soon"):
        self.calls.append((title, body, severity))


# ---------- 通知服务 ----------

def test_fake_notifier_records_fields():
    fake = FakeNotifier()
    fake.send("标题", "正文", severity="overdue", payload={"k": 1})
    assert len(fake.messages) == 1
    msg = fake.messages[0]
    assert msg.title == "标题"
    assert msg.body == "正文"
    assert msg.severity == "overdue"
    assert msg.payload == {"k": 1}


def test_fallback_uses_primary_on_success():
    primary = FakeNotifier()
    fallback = FakeNotifier()
    FallbackNotifier(primary, fallback).send("t", "b", severity="soon")
    assert len(primary.messages) == 1
    assert fallback.messages == []


def test_fallback_falls_back_on_failure():
    fallback = FakeNotifier()
    notifier = FallbackNotifier(_RaisingNotifier(), fallback)
    notifier.send("t", "b", severity="today")   # 不抛出
    assert len(fallback.messages) == 1
    assert fallback.messages[0].severity == "today"


def test_fallback_with_no_primary_uses_fallback():
    fallback = FakeNotifier()
    FallbackNotifier(None, fallback).send("t", "b")
    assert len(fallback.messages) == 1


def test_inapp_toast_notifier_calls_host(qapp):
    host = _RecordingToastHost()
    InAppToastNotifier(host).send("标题", "正文", severity="overdue")
    assert host.calls == [("标题", "正文", "overdue")]


def test_notify_batch_maps_title_body_severity(svc, reminders):
    svc.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    batch = next(
        b for b in reminders.startup_batches(NOW)
        if b.severity is ReminderSeverity.TODAY
    )
    fake = FakeNotifier()
    notify_batch(fake, batch)
    assert fake.messages[0].title == batch.title
    assert fake.messages[0].severity == "today"


def test_notification_failure_keeps_delivery_record(
    svc, reminders, reminder_repository
):
    """原生通知异常不影响去重记录一致性：记录在服务层已写入。"""
    task = svc.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    batches = reminders.startup_batches(NOW)   # 已原子记录递送
    notifier = FallbackNotifier(_RaisingNotifier(), FakeNotifier())
    for batch in batches:
        notify_batch(notifier, batch)          # 即使原生失败也不抛出
    # 递送记录仍在：再次启动不重复今天截止
    assert reminder_repository.count_for_task(task.id) >= 1
    again = reminders.startup_batches(NOW)
    assert all(b.severity is not ReminderSeverity.TODAY for b in again)


# ---------- 调度器 ----------

def test_scheduler_disabled_produces_nothing(qapp, reminders, settings, svc):
    svc.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    settings.set_reminder_enabled(False)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    assert scheduler.run_startup(NOW) == []
    assert scheduler.run_slot("12:00", NOW) == []
    scheduler.start()
    assert fake.messages == []


def test_scheduler_startup_runs_once_per_session(qapp, reminders, settings, svc):
    svc.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    scheduler.start()
    count = len(fake.messages)
    assert count >= 1
    scheduler.start()   # 同一会话再次调用不重放启动检查
    assert len(fake.messages) == count
    scheduler.stop()


def test_scheduler_slot_delivers_today(qapp, reminders, settings, svc):
    svc.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    batches = scheduler.run_slot("12:00", NOW)
    assert len(batches) == 1
    assert batches[0].severity is ReminderSeverity.TODAY


def test_scheduler_current_slot_picks_latest_passed():
    at = datetime(2026, 7, 15, 20, 30, 0)
    assert ReminderScheduler._current_slot(at) == "20:00"
    assert ReminderScheduler._current_slot(
        datetime(2026, 7, 15, 8, 0, 0)
    ) is None
    assert ReminderScheduler._current_slot(
        datetime(2026, 7, 15, 23, 30, 0)
    ) == "23:00"


def test_scheduler_missed_slots_merge_to_one(qapp, reminders, settings, svc):
    """休眠恢复到 20:30：只运行 20:00 一个时段（一条今日截止），不连弹历史。"""
    svc.create_task("今天", due_date=TODAY, now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    at = datetime(2026, 7, 15, 20, 30, 0)
    batches = scheduler.run_slot(ReminderScheduler._current_slot(at), at)
    assert len(batches) == 1   # 只有一条当前时段的今日截止摘要


def test_scheduler_2300_adds_nightly(qapp, reminders, settings, svc):
    svc.create_task("今天", due_date=TODAY, due_time="23:30", now=NOW)
    svc.create_task("近期", due_date=TODAY + timedelta(days=5), now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    night = datetime(2026, 7, 15, 23, 0, 0)
    batches = scheduler.run_slot("23:00", night)
    severities = {b.severity for b in batches}
    assert ReminderSeverity.TODAY in severities   # 当天截止时段
    assert ReminderSeverity.SOON in severities    # 23:00 近期截止


def test_next_slot_datetime():
    nxt = ReminderScheduler.next_slot_datetime(datetime(2026, 7, 15, 10, 0))
    assert nxt == datetime(2026, 7, 15, 12, 0)
    # 当天时段都过了 -> 次日第一个时段
    nxt2 = ReminderScheduler.next_slot_datetime(datetime(2026, 7, 15, 23, 30))
    assert nxt2 == datetime(2026, 7, 16, 9, 0)
