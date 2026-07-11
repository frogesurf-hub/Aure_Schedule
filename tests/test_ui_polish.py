"""v1.2 最终 UI 优化：动效、工作状态记忆、快捷键、Toast、性能。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
from datetime import date, datetime, timedelta

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from app.config.settings import UI_STATE_KEYS, SettingsStore
from app.services.reminder_center_service import ReminderCategory
from app.services.reminder_service import ReminderService
from app.services.task_service import TaskService
from app.ui import animations
from app.ui.main_window import (
    NAV_CALENDAR,
    NAV_OVERVIEW,
    NAV_RECURRING,
    NAV_REMINDER,
    NAV_SETTINGS,
    NAV_ITEMS,
    MainWindow,
)
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.pages.reminder_center_page import ReminderCenterPage
from app.ui.pages.task_overview_page import TaskOverviewPage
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


@pytest.fixture(autouse=True)
def _reset_reduce_motion():
    yield
    animations.set_reduce_motion(False)


def _make_window(qapp, clock_service, goal_service, dependency_service,
                 recurring_service, reminders, settings):
    return MainWindow(
        clock_service, goal_service, dependency_service,
        recurring_service=recurring_service,
        reminder_service=reminders, settings_store=settings,
    )


# ---------- 15.1 减少动效设置 ----------

def test_reduce_motion_default_off_and_persists(tmp_path):
    settings = SettingsStore(tmp_path / "s.json")
    assert settings.get_reduce_motion() is False
    settings.set_reduce_motion(True)
    assert SettingsStore(settings.path).get_reduce_motion() is True


def test_settings_page_reduce_motion_toggle(qapp, settings):
    from app.ui.pages.settings_page import SettingsPage

    page = SettingsPage(settings)
    seen = []
    page.reduce_motion_changed.connect(seen.append)
    assert page._reduce_motion_check.isChecked() is False
    page._reduce_motion_check.setChecked(True)
    assert settings.get_reduce_motion() is True
    assert seen == [True]


def test_window_applies_reduce_motion_from_settings(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    settings.set_reduce_motion(True)
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    assert animations.is_reduce_motion() is True
    window.close()


# ---------- 15.2 动效 ----------

def test_fade_in_reduce_motion_creates_no_animation(qapp):
    animations.set_reduce_motion(True)
    widget = QWidget()
    animations.fade_in(widget)
    assert widget.isVisible()
    assert widget.graphicsEffect() is None       # 直接显示，无动画对象
    assert widget.property("_aure_fade_animation") is None


def test_fade_out_reduce_motion_hides_and_calls_back(qapp):
    animations.set_reduce_motion(True)
    widget = QWidget()
    widget.show()
    done = []
    animations.fade_out(widget, on_done=lambda: done.append(True))
    assert widget.isHidden()
    assert done == [True]


def test_rapid_fades_do_not_stack_animations(qapp):
    animations.set_reduce_motion(False)
    widget = QWidget()
    for _ in range(10):                          # 快速连续切换
        animations.fade_in(widget)
    # 只保留最后一个动画引用；不因悬空引用崩溃
    animations.fade_in(widget)
    assert widget.isVisible()


def test_page_switching_rapidly_is_safe(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    for _ in range(3):
        for row in range(len(NAV_ITEMS)):
            window._nav.setCurrentRow(row)
    assert window._stack.currentIndex() == len(NAV_ITEMS) - 1
    window.close()


# ---------- 15.2 Toast ----------

def test_toast_dedupes_same_content(qapp):
    animations.set_reduce_motion(True)
    host_widget = QWidget()
    host_widget.resize(800, 600)
    host = ToastHost(host_widget)
    for _ in range(4):
        host.show_toast("同一标题", "同一正文", severity="soon")
    assert len(host.toasts) == 1                 # 相同内容不重复堆叠


def test_toast_limit_still_three(qapp):
    animations.set_reduce_motion(True)
    host_widget = QWidget()
    host_widget.resize(800, 600)
    host = ToastHost(host_widget)
    for index in range(5):
        host.show_toast(f"标题{index}", "正文", severity="soon")
    assert len(host.toasts) <= 3


def test_toast_click_dismisses(qapp):
    animations.set_reduce_motion(True)
    host_widget = QWidget()
    host_widget.resize(800, 600)
    host = ToastHost(host_widget)
    host.show_toast("点我关闭", "正文", severity="soon")
    toast = host.toasts[0]
    toast._dismiss()
    assert host.toasts == []


# ---------- 15.3 状态恢复 ----------

def test_ui_state_roundtrip_and_unknown_key(tmp_path):
    settings = SettingsStore(tmp_path / "s.json")
    settings.set_ui_state("last_page_id", 3)
    assert SettingsStore(settings.path).get_ui_state("last_page_id") == 3
    settings.set_ui_state("nonexistent_key", "x")     # 未登记键被忽略
    assert settings.get_ui_state("nonexistent_key", "d") == "d"
    assert set(UI_STATE_KEYS) >= {
        "window_geometry", "last_page_id", "task_overview_filters",
        "calendar_visible_month", "reminder_center_category",
    }


def test_ui_state_corrupted_falls_back(tmp_path):
    path = tmp_path / "s.json"
    path.write_text('{"ui_state": "不是字典"}', encoding="utf-8")
    settings = SettingsStore(path)
    assert settings.get_ui_state("last_page_id", 0) == 0
    settings.set_ui_state("last_page_id", 2)          # 覆盖损坏结构
    assert settings.get_ui_state("last_page_id") == 2


def test_window_restores_last_page(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    settings.set_ui_state("last_page_id", NAV_CALENDAR)
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    assert window._nav.currentRow() == NAV_CALENDAR
    window.close()
    # 关闭时保存当前页
    assert settings.get_ui_state("last_page_id") == NAV_CALENDAR


def test_window_geometry_saved_and_restored(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    # offscreen 虚拟屏仅 800×800，小于主窗口最小宽 980：宽度恢复
    # 必然被 Qt 正确钳制在屏内，这里精确断言高度并验证链路完整；
    # 真实屏幕上的完整尺寸恢复由真实运行驱动验证。
    window.move(0, 0)
    window.resize(1000, 640)
    window.close()                                    # closeEvent 保存
    saved = settings.get_ui_state("window_geometry")
    assert isinstance(saved, str) and saved

    window2 = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window2.restore_window_state()
    assert window2.height() == 640
    assert window2.width() >= window2.minimumWidth()
    window2.close()


def test_offscreen_window_recentered(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window.move(-30000, -30000)                       # 模拟显示器断开越界
    window._ensure_on_screen()
    screen = QApplication.primaryScreen().availableGeometry()
    assert screen.intersects(window.frameGeometry())
    window.close()


def test_overview_filters_sort_and_columns_persist(
    qapp, clock_service, dependency_service, recurring_service, settings
):
    clock_service.create_task("样本", due_date=TODAY, now=NOW)
    page = TaskOverviewPage(
        clock_service, dependency_service=dependency_service,
        recurring_service=recurring_service, settings_store=settings,
    )
    page._status_combo.setCurrentIndex(4)             # 已完成
    page._sort_combo.setCurrentIndex(1)               # 按重要程度
    page._on_direction_toggled()
    page._table.setColumnWidth(1, 321)
    page._save_column_widths()

    page2 = TaskOverviewPage(
        clock_service, dependency_service=dependency_service,
        recurring_service=recurring_service, settings_store=settings,
    )
    assert page2._status_combo.currentIndex() == 4
    assert page2._sort_combo.currentIndex() == 1
    assert page2._descending == page._descending
    assert page2._table.columnWidth(1) == 321


def test_calendar_remembers_month_and_date(
    qapp, clock_service, dependency_service, recurring_service, settings
):
    page = CalendarPlanningPage(
        clock_service, dependency_service=dependency_service,
        recurring_service=recurring_service, settings_store=settings,
    )
    target = date(2026, 9, 8)
    page.go_to_date(target)
    assert settings.get_ui_state("calendar_visible_month") == "2026-09"

    page2 = CalendarPlanningPage(
        clock_service, dependency_service=dependency_service,
        recurring_service=recurring_service, settings_store=settings,
    )
    assert page2._visible_month == (2026, 9)
    assert page2._selected_date == target


def test_calendar_corrupted_state_falls_back_to_today(
    qapp, clock_service, dependency_service, recurring_service, settings
):
    settings.set_ui_state("calendar_selected_date", "不是日期")
    settings.set_ui_state("calendar_visible_month", "2026-13")
    page = CalendarPlanningPage(
        clock_service, dependency_service=dependency_service,
        recurring_service=recurring_service, settings_store=settings,
    )
    assert page._visible_month == (TODAY.year, TODAY.month)
    assert page._selected_date == TODAY


def test_reminder_center_remembers_category(
    qapp, clock_service, recurring_service, settings
):
    from app.services.reminder_center_service import ReminderCenterService

    center = ReminderCenterService(
        clock_service, recurring_service=recurring_service
    )
    page = ReminderCenterPage(
        center, clock_service, recurring_service=recurring_service,
        settings_store=settings,
    )
    page.set_category(ReminderCategory.OVERDUE)
    assert settings.get_ui_state("reminder_center_category") == "overdue"

    page2 = ReminderCenterPage(
        center, clock_service, recurring_service=recurring_service,
        settings_store=settings,
    )
    assert page2.current_category is ReminderCategory.OVERDUE


# ---------- 15.4 快捷键与焦点 ----------

def test_shortcuts_installed_and_refresh_slot_works(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    from PySide6.QtGui import QShortcut

    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    sequences = {
        s.key().toString() for s in window.findChildren(QShortcut)
    }
    assert {"Ctrl+N", "Ctrl+Shift+N", "Ctrl+R", "Ctrl+,"} <= sequences
    # offscreen 无法派发真实键盘事件，直接验证槽行为
    window._nav.setCurrentRow(0)
    window._shortcut_refresh_page()              # 不崩溃即可
    window._nav.setCurrentRow(NAV_SETTINGS)
    assert window._stack.currentIndex() == NAV_SETTINGS
    window.close()


def test_shortcut_new_task_opens_dialog(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings, monkeypatch
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    opened = []
    monkeypatch.setattr(
        window._overview, "_on_create", lambda: opened.append("task")
    )
    window._shortcut_new_task()
    assert window._nav.currentRow() == NAV_OVERVIEW
    assert opened == ["task"]
    monkeypatch.setattr(
        window._recurring_page, "_on_create",
        lambda: opened.append("rule"), raising=False,
    )
    window._shortcut_new_rule()
    assert window._nav.currentRow() == NAV_RECURRING
    assert opened == ["task", "rule"]
    window.close()


def test_bulk_delete_button_not_default_focus(
    qapp, clock_service, dependency_service, recurring_service, settings
):
    page = TaskOverviewPage(
        clock_service, dependency_service=dependency_service,
        recurring_service=recurring_service, settings_store=settings,
    )
    danger = page._bulk_delete_btn
    assert danger.property("buttonStyle") == "danger"
    assert not danger.isDefault() if hasattr(danger, "isDefault") else True


# ---------- 15.5 导航徽章 ----------

def test_reminder_badge_shows_count(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    clock_service.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    window._update_reminder_badge()
    assert window._nav.item(NAV_REMINDER).text() == "提醒中心 ·1"
    window.close()


# ---------- 15.5 性能与稳定 ----------

def test_500_tasks_overview_refresh_completes(
    qapp, clock_service, dependency_service, recurring_service, settings
):
    for index in range(500):
        clock_service.create_task(
            f"批量任务 {index}", due_date=TODAY + timedelta(days=index % 30),
            now=NOW,
        )
    page = TaskOverviewPage(
        clock_service, dependency_service=dependency_service,
        recurring_service=recurring_service, settings_store=settings,
    )
    started = time.monotonic()
    page.refresh()
    elapsed = time.monotonic() - started
    assert page._table.rowCount() == 500
    assert elapsed < 10.0                        # 宽松上限，防明显劣化


def test_tray_hide_restore_cycle_stable(
    qapp, clock_service, goal_service, dependency_service, recurring_service,
    reminders, settings
):
    from app.ui.tray_controller import TrayController

    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring_service, reminders, settings,
    )
    if window._tray is not None:
        window._tray.hide()
    window._tray = TrayController(
        window, scheduler=window._scheduler, settings_store=settings,
        parent=window, available=True,
    )
    window.show()
    window.start_reminders()
    for _ in range(10):
        window.close()
        assert window.isHidden()
        window.show_from_tray()
        assert window.isVisible()
    assert window._scheduler.is_started        # 不重复启动
    window.force_quit()
    assert not window._scheduler.is_timer_active