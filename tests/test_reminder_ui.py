"""v0.8 提醒 UI 冒烟测试（离屏）：设置页、首页需要关注、通知 Toast、缩放。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta

import pytest
from PySide6.QtWidgets import QApplication

from app.config.settings import SettingsStore
from app.database.repositories.reminder_repository import ReminderRepository
from app.services.notification_service import FakeNotifier
from app.services.reminder_service import ReminderService
from app.services.task_service import TaskService
from app.ui.main_window import MainWindow
from app.ui.pages.dashboard_page import DashboardPage, _ClickableFrame
from app.ui.pages.settings_page import SettingsPage
from app.ui.scaling import UiScaleManager
from app.ui.widgets.in_app_toast import ToastHost

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def clock_service(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def reminders(clock_service, reminder_repository, dependency_service):
    return ReminderService(
        clock_service, reminder_repository, clock=lambda: NOW,
        dependency_service=dependency_service,
    )


@pytest.fixture
def settings(tmp_path):
    return SettingsStore(tmp_path / "settings.json")


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(SettingsStore(tmp_path / "scale.json"), qapp)
    yield manager
    manager.set_percent(110)


# ---------- 设置页 ----------

def test_settings_page_loads_reminder_section(qapp, settings):
    page = SettingsPage(settings)
    assert page._reminder_check.isChecked() is True   # 默认开启
    assert page._test_btn.isEnabled()
    labels = " ".join(
        lb.text() for lb in page.findChildren(type(page._reminder_check))
    )
    assert "启用截止提醒" in labels


def test_settings_toggle_persists_and_reloads(qapp, settings):
    page = SettingsPage(settings)
    seen = []
    page.reminder_enabled_changed.connect(seen.append)
    page._reminder_check.setChecked(False)
    assert seen == [False]
    assert settings.get_reminder_enabled() is False
    # 重新读取（模拟重启）仍为关闭
    assert SettingsStore(settings.path).get_reminder_enabled() is False
    # 关闭时测试按钮禁用
    assert not page._test_btn.isEnabled()
    page._reminder_check.setChecked(True)
    assert settings.get_reminder_enabled() is True
    assert page._test_btn.isEnabled()


# ---------- 首页“需要关注” ----------

def test_dashboard_attention_shows_items(qapp, clock_service, goal_service,
                                         reminders):
    clock_service.create_task("逾期任务", due_date=TODAY - timedelta(days=1),
                              now=NOW)
    clock_service.create_task("今天任务", due_date=TODAY, due_time="23:00",
                              now=NOW)
    clock_service.create_task("近期任务", due_date=TODAY + timedelta(days=3),
                              now=NOW)
    page = DashboardPage(clock_service, goal_service, reminder_service=reminders)
    page.refresh()
    rows = [
        f for f in page.findChildren(_ClickableFrame)
        if f.objectName() == "attentionRow"
    ]
    assert len(rows) == 3
    severities = {r.property("severity") for r in rows}
    assert severities == {"overdue", "today", "soon"}


def test_dashboard_attention_empty_state(qapp, clock_service, goal_service,
                                         reminders):
    clock_service.create_task("很远", due_date=TODAY + timedelta(days=40),
                              now=NOW)
    page = DashboardPage(clock_service, goal_service, reminder_service=reminders)
    page.refresh()
    from PySide6.QtWidgets import QLabel

    empties = [
        lb.text() for lb in page.findChildren(QLabel)
        if lb.text() == "当前没有需要关注的截止任务。"
    ]
    assert empties


def test_dashboard_attention_click_opens_editor(
    qapp, clock_service, goal_service, reminders, monkeypatch
):
    task = clock_service.create_task("今天任务", due_date=TODAY, now=NOW)
    page = DashboardPage(clock_service, goal_service, reminder_service=reminders)
    page.refresh()
    opened: list[int] = []
    monkeypatch.setattr(page, "_open_task_editor", lambda tid: opened.append(tid))
    row = next(
        f for f in page.findChildren(_ClickableFrame)
        if f.objectName() == "attentionRow"
    )
    row.clicked.emit(task.id)
    assert opened == [task.id]


def test_dashboard_without_reminder_service_has_no_attention(
    qapp, clock_service, goal_service
):
    page = DashboardPage(clock_service, goal_service)
    assert page._attention_section is None
    page.refresh()   # 不报错


# ---------- 主窗口集成 ----------

def _make_window(qapp, service, goal_service, dependency_service,
                 recurring_service, reminders, settings):
    return MainWindow(
        service, goal_service, dependency_service,
        recurring_service=recurring_service,
        reminder_service=reminders, settings_store=settings,
    )


def test_test_reminder_triggers_notifier_without_dedup(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings, reminder_repository
):
    task = clock_service.create_task("今天", due_date=TODAY, now=NOW)
    window = _make_window(qapp, clock_service, goal_service, dependency_service,
                          recurring_service, reminders, settings)
    fake = FakeNotifier()
    window._notifier = fake
    window._settings_page.test_reminder_requested.emit()
    assert len(fake.messages) == 1
    assert "测试提醒" in fake.messages[0].title
    # 测试提醒不写去重记录
    assert reminder_repository.count_for_task(task.id) == 0
    window.close()


def test_disabled_startup_no_notifications(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    clock_service.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    settings.set_reminder_enabled(False)
    window = _make_window(qapp, clock_service, goal_service, dependency_service,
                          recurring_service, reminders, settings)
    fake = FakeNotifier()
    window._notifier = fake
    # 重新用替换后的 notifier 构造调度器，模拟关闭开关下启动
    window.start_reminders()
    assert fake.messages == []
    window.close()


def test_settings_page_is_last_nav_page(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    from app.ui.main_window import NAV_ITEMS

    window = _make_window(qapp, clock_service, goal_service, dependency_service,
                          recurring_service, reminders, settings)
    window._nav.setCurrentRow(len(NAV_ITEMS) - 1)   # 设置
    assert isinstance(window._stack.currentWidget(), SettingsPage)
    window.close()


# ---------- Toast 与缩放 ----------

def test_toast_host_shows_and_limits(qapp):
    from PySide6.QtWidgets import QWidget

    host_widget = QWidget()
    host_widget.resize(800, 600)
    host = ToastHost(host_widget)
    for i in range(5):
        host.show_toast(f"标题{i}", "正文", severity="soon")
    assert len(host.toasts) <= 3   # 限制并发，不弹大量窗口


@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_reminder_ui_builds_at_all_scales(
    qapp, clock_service, goal_service, reminders, settings, scale_manager,
    percent
):
    from PySide6.QtWidgets import QWidget

    clock_service.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    scale_manager.set_percent(percent)
    settings_page = SettingsPage(settings, scale_manager=scale_manager)
    assert settings_page._reminder_check is not None
    dashboard = DashboardPage(
        clock_service, goal_service, reminder_service=reminders,
        scale_manager=scale_manager,
    )
    dashboard.refresh()
    assert dashboard._attention_section is not None
    host_widget = QWidget()
    host_widget.resize(900, 700)
    ToastHost(host_widget).show_toast("提醒", "正文", severity="overdue")
