"""v1.1 系统托盘：设置项、TrayController、关闭到托盘、真正退出、调度器暂停。

offscreen 平台托盘自动探测恒为不可用，测试通过 available 参数显式注入
可用 / 不可用两种确定状态。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import logging
from datetime import datetime

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from app.config.settings import SettingsStore
from app.services.notification_service import (
    FakeNotifier,
    FallbackNotifier,
    InAppToastNotifier,
    Notifier,
)
from app.services.reminder_scheduler import ReminderScheduler
from app.services.reminder_service import ReminderService
from app.services.task_service import TaskService
from app.ui.main_window import NAV_CALENDAR, NAV_OVERVIEW, MainWindow
from app.ui.pages.settings_page import SettingsPage
from app.ui.scaling import UiScaleManager
from app.ui.tray_controller import (
    TrayController,
    build_tray_icon,
    build_tray_menu_qss,
)

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()

MENU_TEXTS = [
    "显示主窗口",
    "打开提醒中心",
    "打开今日计划",
    "打开任务总览",
    "暂停提醒",
    "发送测试提醒",
    "退出 Aure Schedule",
]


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


class _StubWindow:
    """TrayController 单元测试用的最小 window 协议实现。"""

    def __init__(self):
        self.shown = 0
        self.today = 0
        self.overview = 0
        self.quit = 0
        self.tests = 0

    def show_from_tray(self):
        self.shown += 1

    def open_today_plan(self):
        self.today += 1

    def open_overview(self):
        self.overview += 1

    def force_quit(self):
        self.quit += 1

    def _on_test_reminder(self):
        self.tests += 1


def _make_window(qapp, service, goal_service, dependency_service,
                 recurring_service, reminders, settings,
                 tray_available=True, real_notifier=False):
    """real_notifier=True 保留真实降级链（原生→托盘→Toast），
    否则替换为 FakeNotifier 便于计数。"""
    window = MainWindow(
        service, goal_service, dependency_service,
        recurring_service=recurring_service,
        reminder_service=reminders, settings_store=settings,
    )
    fake = FakeNotifier()
    if not real_notifier:
        window._notifier = fake
        if window._scheduler is not None:
            window._scheduler._notifier = fake
    # offscreen 自动探测恒为不可用，重建为确定状态的托盘
    if window._tray is not None:
        window._tray.hide()
    window._tray = TrayController(
        window, scheduler=window._scheduler, settings_store=settings,
        parent=window, available=tray_available,
    )
    window._settings_page.set_tray_available(window.tray_available)
    return window, fake


class _FailingNotifier(Notifier):
    """模拟原生通知发送失败（winotify 存在但 show() 抛异常）。"""

    def send(self, title, body, severity="soon", payload=None) -> None:
        raise RuntimeError("模拟原生通知失败")


class _StubToastHost:
    def __init__(self):
        self.toasts = []

    def show_toast(self, title, body, severity) -> None:
        self.toasts.append((title, body, severity))


# ---------- 12.1 设置项 ----------

def test_close_to_tray_default_true_and_persists(tmp_path):
    settings = SettingsStore(tmp_path / "s.json")
    assert settings.get_close_to_tray_enabled() is True
    settings.set_close_to_tray_enabled(False)
    assert SettingsStore(settings.path).get_close_to_tray_enabled() is False
    settings.set_close_to_tray_enabled(True)
    assert SettingsStore(settings.path).get_close_to_tray_enabled() is True


def test_tray_hint_flag_default_false_and_persists(tmp_path):
    settings = SettingsStore(tmp_path / "s.json")
    assert settings.get_tray_close_hint_shown() is False
    settings.set_tray_close_hint_shown(True)
    assert SettingsStore(settings.path).get_tray_close_hint_shown() is True


# ---------- 12.2 TrayController ----------

def test_tray_unavailable_degrades_without_crash(qapp):
    controller = TrayController(_StubWindow(), available=False)
    assert controller.is_available is False
    controller.show_message("标题", "正文")   # 不崩溃
    controller.hide()                         # 不崩溃


def test_tray_menu_has_all_items_in_order(qapp, settings):
    stub = _StubWindow()
    controller = TrayController(stub, settings_store=settings, available=True)
    assert controller.is_available is True
    texts = [
        action.text() for action in controller._menu.actions()
        if not action.isSeparator()
    ]
    assert texts == MENU_TEXTS
    # 无调度器时“暂停提醒”禁用
    assert not controller._pause_action.isEnabled()
    controller.hide()


def test_tray_actions_invoke_window_methods(qapp, settings, monkeypatch):
    stub = _StubWindow()
    controller = TrayController(stub, settings_store=settings, available=True)
    controller._show_action.trigger()
    controller._today_action.trigger()
    controller._overview_action.trigger()
    controller._test_action.trigger()
    assert (stub.shown, stub.today, stub.overview, stub.tests) == (1, 1, 1, 1)
    # 单击 / 双击托盘图标恢复窗口
    controller._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
    controller._on_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
    assert stub.shown == 3
    # 退出需确认：取消则不退出，确认则调用 force_quit
    monkeypatch.setattr(controller, "_confirm_quit", lambda: False)
    controller._quit_action.trigger()
    assert stub.quit == 0
    monkeypatch.setattr(controller, "_confirm_quit", lambda: True)
    controller._quit_action.trigger()
    assert stub.quit == 1
    controller.hide()


def test_tray_pause_resume_toggles_scheduler_and_test_action(
    qapp, reminders, settings
):
    stub = _StubWindow()
    scheduler = ReminderScheduler(
        reminders, FakeNotifier(), settings, clock=lambda: NOW
    )
    controller = TrayController(
        stub, scheduler=scheduler, settings_store=settings, available=True
    )
    assert controller._pause_action.text() == "暂停提醒"
    controller._pause_action.trigger()
    assert scheduler.is_session_paused is True
    assert controller._pause_action.text() == "恢复提醒"
    assert not controller._test_action.isEnabled()
    controller._test_action.trigger()   # 禁用动作不触发
    assert stub.tests == 0
    controller._pause_action.trigger()
    assert scheduler.is_session_paused is False
    assert controller._pause_action.text() == "暂停提醒"
    assert controller._test_action.isEnabled()
    controller.hide()


def test_tray_icon_is_programmatic_placeholder(qapp):
    icon = build_tray_icon()
    assert not icon.isNull()
    assert icon.pixmap(32, 32).width() > 0


# ---------- 12.3 closeEvent 分流 ----------

def test_close_hides_to_tray_hint_once_and_scheduler_keeps_running(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    clock_service.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    window, fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window.show()
    window.start_reminders()
    assert window._scheduler.is_timer_active
    hints = []
    window._tray.show_message = lambda title, body: hints.append((title, body))
    assert window.close() is False        # closeEvent ignore
    assert window.isHidden()
    assert window._scheduler.is_timer_active   # 提醒继续运行
    assert settings.get_tray_close_hint_shown() is True
    assert len(hints) == 1
    assert "已最小化到系统托盘" in hints[0][1]
    # 第二次关闭不再重复提示
    window.show_from_tray()
    assert window.isVisible()
    window.close()
    assert len(hints) == 1
    window.force_quit()


def test_show_from_tray_reuses_same_window(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window.show()
    before = [
        w for w in qapp.topLevelWidgets() if isinstance(w, MainWindow)
    ]
    window.close()
    window.show_from_tray()
    window.show_from_tray()
    after = [
        w for w in qapp.topLevelWidgets() if isinstance(w, MainWindow)
    ]
    assert window.isVisible()
    assert len(after) == len(before)    # 不新建第二个主窗口
    window.force_quit()


def test_close_without_tray_or_disabled_really_exits(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    # 情形 A：托盘不可用 -> 直接退出路径
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings, tray_available=False,
    )
    assert window.tray_available is False
    window.show()
    window.start_reminders()
    assert window.close() is True
    assert not window._scheduler.is_timer_active

    # 情形 B：托盘可用但设置关闭“关闭到托盘” -> 直接退出路径
    settings.set_close_to_tray_enabled(False)
    window2, _fake2 = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window2.show()
    window2.start_reminders()
    assert window2.close() is True
    assert not window2._scheduler.is_timer_active


def test_force_quit_bypasses_close_to_tray(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings, monkeypatch
):
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window.show()
    window.start_reminders()
    assert settings.get_close_to_tray_enabled() is True
    monkeypatch.setattr(window._tray, "_confirm_quit", lambda: True)
    window._tray._quit_action.trigger()
    assert window._force_quit is True
    assert window.isHidden()
    assert not window._scheduler.is_timer_active   # 退出时调度安全停止


def test_tray_menu_navigation_and_test_reminder_on_window(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    window, fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window.show()
    window.close()   # 先隐藏到托盘
    window._tray._today_action.trigger()
    assert window.isVisible()
    assert window._nav.currentRow() == NAV_CALENDAR
    window._tray._overview_action.trigger()
    assert window._nav.currentRow() == NAV_OVERVIEW
    window._tray._test_action.trigger()
    assert len(fake.messages) == 1
    assert "测试提醒" in fake.messages[0].title
    window.force_quit()


# ---------- 12.4 调度器暂停 / 恢复 ----------

def test_scheduler_pause_skips_resume_delivers(
    qapp, clock_service, reminders, settings
):
    clock_service.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    scheduler.set_session_paused(True)
    assert scheduler.run_slot("12:00", NOW) == []
    assert fake.messages == []          # 暂停期间不发送、不写去重
    scheduler.set_session_paused(False)
    batches = scheduler.run_slot("12:00", NOW)
    assert batches
    assert fake.messages                # 恢复后当前批次正常发送


def test_scheduler_start_is_idempotent(
    qapp, clock_service, reminders, settings
):
    clock_service.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    scheduler.start()
    assert scheduler.is_started
    sent = len(fake.messages)
    assert sent >= 1
    scheduler.start()                   # 显示窗口等场景不会重复启动
    assert len(fake.messages) == sent
    scheduler.stop()


def test_session_pause_does_not_override_master_switch(
    qapp, reminders, settings
):
    settings.set_reminder_enabled(False)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(
        reminders, fake, settings, clock=lambda: NOW
    )
    scheduler.start()
    scheduler.set_session_paused(True)
    scheduler.set_session_paused(False)   # 恢复不等于打开总开关
    assert scheduler.run_slot("12:00", NOW) == []
    assert not scheduler.is_timer_active
    assert fake.messages == []


# ---------- 12.5 设置页“后台与托盘” ----------

def test_settings_page_tray_section_toggle_and_reset(qapp, settings):
    page = SettingsPage(settings)
    assert page._close_to_tray_check.isChecked() is True
    page._close_to_tray_check.setChecked(False)
    assert settings.get_close_to_tray_enabled() is False
    assert SettingsStore(settings.path).get_close_to_tray_enabled() is False
    page._close_to_tray_check.setChecked(True)
    assert settings.get_close_to_tray_enabled() is True
    # 重新显示托盘提示
    settings.set_tray_close_hint_shown(True)
    page._reset_tray_hint_btn.click()
    assert settings.get_tray_close_hint_shown() is False
    assert "再次提示" in page._tray_hint_feedback.text()


def test_settings_page_tray_unavailable_note(qapp, settings):
    page = SettingsPage(settings)
    assert page._tray_unavailable_label.isHidden()      # 默认隐藏
    page.set_tray_available(False)
    assert not page._tray_unavailable_label.isHidden()
    assert not page._close_to_tray_check.isEnabled()
    assert not page._reset_tray_hint_btn.isEnabled()
    page.set_tray_available(True)
    assert page._tray_unavailable_label.isHidden()
    assert page._close_to_tray_check.isEnabled()


def test_window_unavailable_tray_updates_settings_page(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings, tray_available=False,
    )
    page = window._settings_page
    assert not page._tray_unavailable_label.isHidden()
    assert not page._close_to_tray_check.isEnabled()
    window.close()


@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_tray_settings_section_builds_at_all_scales(
    qapp, settings, scale_manager, percent
):
    scale_manager.set_percent(percent)
    page = SettingsPage(settings, scale_manager=scale_manager)
    assert page._close_to_tray_check is not None
    assert page._reset_tray_hint_btn is not None


# ---------- v1.1 修正：托盘菜单高对比 QSS ----------

def test_tray_menu_has_dedicated_high_contrast_qss(qapp, settings):
    controller = TrayController(
        _StubWindow(), settings_store=settings, available=True
    )
    qss = controller._menu.styleSheet()
    for selector in (
        "QMenu {",
        "QMenu::item {",
        "QMenu::item:selected",
        "QMenu::item:disabled",
        "QMenu::separator",
    ):
        assert selector in qss
    # Aure Journal 深墨绿菜单：墨绿底、米白字、古金悬停、灰棕禁用
    assert "#1D2B23" in qss
    assert "#F4E9D4" in qss
    assert "#B88624" in qss
    assert "#8C8172" in qss
    # 悬停项与普通项前景/背景都不同（不依赖系统自动配色）
    assert "background-color: #B88624" in qss
    assert "color: #1D2B23" in qss
    controller.hide()


@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_tray_menu_qss_valid_at_all_scales(qapp, scale_manager, percent):
    scale_manager.set_percent(percent)
    qss = build_tray_menu_qss()
    assert "QMenu::item:selected" in qss
    assert "QMenu::separator" in qss
    assert "px" in qss


# ---------- v1.1 修正：通知降级顺序 ----------

def test_fallback_native_success_stops_chain(qapp):
    native = FakeNotifier()
    host = _StubToastHost()
    tray_calls = []
    notifier = FallbackNotifier(
        native, InAppToastNotifier(host),
        tray_send=lambda t, b: (tray_calls.append((t, b)), True)[1],
        window_visible=lambda: True,
    )
    notifier.send("标题", "正文")
    assert len(native.messages) == 1
    assert tray_calls == []
    assert host.toasts == []


def test_fallback_native_failure_uses_tray_first(qapp):
    host = _StubToastHost()
    tray_calls = []
    notifier = FallbackNotifier(
        _FailingNotifier(), InAppToastNotifier(host),
        tray_send=lambda t, b: (tray_calls.append((t, b)), True)[1],
        window_visible=lambda: True,
    )
    notifier.send("标题", "正文")
    assert tray_calls == [("标题", "正文")]
    assert host.toasts == []            # 托盘已送达，不再弹 Toast


def test_fallback_tray_unavailable_visible_window_uses_toast(qapp):
    host = _StubToastHost()
    notifier = FallbackNotifier(
        _FailingNotifier(), InAppToastNotifier(host),
        tray_send=lambda t, b: False,   # 托盘不可用
        window_visible=lambda: True,
    )
    notifier.send("标题", "正文", severity="today")
    assert host.toasts == [("标题", "正文", "today")]


def test_fallback_hidden_window_skips_toast_and_warns(qapp, caplog):
    host = _StubToastHost()
    notifier = FallbackNotifier(
        _FailingNotifier(), InAppToastNotifier(host),
        tray_send=lambda t, b: False,
        window_visible=lambda: False,   # 窗口隐藏
    )
    with caplog.at_level(logging.WARNING):
        notifier.send("看不见的提醒", "正文")
    assert host.toasts == []            # 绝不弹用户看不见的 Toast
    assert "未能送达" in caplog.text


def test_fallback_legacy_two_arg_behavior_unchanged(qapp):
    host = _StubToastHost()
    notifier = FallbackNotifier(_FailingNotifier(), InAppToastNotifier(host))
    notifier.send("标题", "正文")
    assert len(host.toasts) == 1        # v0.8 两级行为保持


def test_fallback_never_raises_even_if_all_channels_fail(qapp):
    class _Boom:
        def show_toast(self, *args):
            raise RuntimeError("Toast 崩溃")

    notifier = FallbackNotifier(
        _FailingNotifier(), InAppToastNotifier(_Boom()),
        tray_send=lambda t, b: (_ for _ in ()).throw(RuntimeError("托盘崩溃")),
        window_visible=lambda: True,
    )
    notifier.send("标题", "正文")       # 不抛出即通过


# ---------- v1.1 修正：后台测试提醒的可见反馈 ----------

def test_hidden_window_test_reminder_shows_tray_message_not_toast(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings, reminder_repository, monkeypatch
):
    task = clock_service.create_task(
        "今天", due_date=TODAY, due_time="23:00", now=NOW
    )
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings, real_notifier=True,
    )
    window.show()
    window.close()                       # 隐藏到托盘
    assert window.isHidden()
    sent = []
    monkeypatch.setattr(
        window._tray, "show_actionable_message",
        lambda title, body, category: (
            sent.append((title, body, category)), True
        )[1],
    )
    window._tray._test_action.trigger()
    assert len(sent) == 1
    assert "测试提醒" in sent[0][0]
    assert sent[0][2] == "all"                  # 点击回到全部关注
    assert window._toast_host.toasts == []      # 不是只弹隐藏的 Toast
    assert reminder_repository.count_for_task(task.id) == 0   # 不写去重表
    window.force_quit()


def test_visible_window_test_reminder_reaches_user(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings, monkeypatch
):
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings, real_notifier=True,
    )
    window.show()
    sent = []
    monkeypatch.setattr(
        window._tray, "show_actionable_message",
        lambda title, body, category: (sent.append((title, body)), True)[1],
    )
    window._tray._test_action.trigger()
    # 原生不可用时按降级顺序落在可点击托盘通知；用户必有一种可见反馈
    assert len(sent) == 1 or len(window._toast_host.toasts) == 1
    window.force_quit()


def test_hidden_window_tray_unavailable_warns_without_crash(
    qapp, caplog
):
    host = _StubToastHost()
    notifier = FallbackNotifier(
        None, InAppToastNotifier(host),     # 原生后端不可用（None）
        tray_send=lambda t, b: False,       # 托盘不可用
        window_visible=lambda: False,       # 窗口隐藏
    )
    with caplog.at_level(logging.WARNING):
        notifier.send("后台提醒", "正文")
    assert host.toasts == []
    assert "未能送达" in caplog.text


def test_test_reminder_paused_then_resumed_with_real_chain(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings, monkeypatch
):
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings, real_notifier=True,
    )
    window.show()
    window.close()
    sent = []
    monkeypatch.setattr(
        window._tray, "show_actionable_message",
        lambda title, body, category: (sent.append((title, body)), True)[1],
    )
    window._tray._pause_action.trigger()        # 暂停：入口禁用，不发送
    assert not window._tray._test_action.isEnabled()
    window._tray._test_action.trigger()
    assert sent == []
    window._tray._pause_action.trigger()        # 恢复：测试提醒正常
    window._tray._test_action.trigger()
    assert len(sent) == 1
    window.force_quit()


# ---------- v1.1 修正：显示主窗口保持当前页面 ----------

def test_show_from_tray_keeps_current_page(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    window, _fake = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window.show()
    window._nav.setCurrentRow(NAV_CALENDAR)     # 用户停在日历计划
    window.close()                               # 隐藏到托盘
    window._tray._show_action.trigger()          # 显示主窗口
    assert window.isVisible()
    assert window._nav.currentRow() == NAV_CALENDAR   # 不强制跳首页
    window.force_quit()
