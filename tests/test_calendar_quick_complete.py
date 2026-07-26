"""v1.4.1 日历快速完成的业务链、事件隔离与刷新回归。"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QEnterEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from app.ui import scaling
from app.models.recurrence import RecurrenceStatus
from app.models.task import TaskStatus
from app.services.recurring_task_service import RecurringTaskService
from app.services.reminder_service import ReminderService
from app.services.task_service import DayPlan, TaskService, TaskServiceError
from app.ui.main_window import MainWindow
from app.ui.theme import build_stylesheet
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.widgets.calendar_day_cell import (
    CalendarDayCell,
    _TaskSummaryLabel,
    plan_task_payload,
)
from app.ui.widgets.calendar_quick_complete_button import (
    CalendarQuickCompleteButton,
)
from app.ui.widgets.calendar_task_item import CalendarTaskItem


NOW = datetime(2026, 7, 26, 10, 30, 0)
TODAY = NOW.date()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def svc(repository, link_repository, taxonomy_service):
    return TaskService(
        repository,
        clock=lambda: NOW,
        link_repository=link_repository,
        taxonomy_service=taxonomy_service,
    )


@pytest.fixture
def recurring(rule_repository, repository, taxonomy_service):
    return RecurringTaskService(
        rule_repository,
        repository,
        clock=lambda: NOW,
        taxonomy_service=taxonomy_service,
    )


@pytest.fixture
def reminders(svc, reminder_repository, dependency_service):
    return ReminderService(
        svc,
        reminder_repository,
        clock=lambda: NOW,
        dependency_service=dependency_service,
    )


def _panel_item(
    page: CalendarPlanningPage, task_id: int
) -> CalendarTaskItem:
    return next(
        item
        for item in page.findChildren(CalendarTaskItem)
        if item._task_id == task_id
    )


def _quick_button(widget) -> CalendarQuickCompleteButton:
    return widget.findChild(CalendarQuickCompleteButton)


def test_panel_quick_complete_persists_and_reopens(
    qapp, db, svc, repository, dependency_service
):
    task = svc.create_task(
        "普通快速完成",
        due_date=TODAY,
        planned_date=TODAY,
        now=NOW,
    )
    page = CalendarPlanningPage(
        svc, dependency_service=dependency_service
    )
    changes: list[str] = []
    page.tasks_changed.connect(lambda: changes.append("changed"))

    button = _quick_button(_panel_item(page, task.id))
    assert button.text() == "○"
    assert button.width() == button.height() >= 24
    assert button.indicator_diameter < button.width()
    assert button.width() - button.indicator_diameter >= 6
    button.click()

    # 模拟应用重启时的连接关闭 / 重连，再从 SQLite 回读完成状态。
    db.close()
    db.connect()

    completed = repository.get(task.id)
    assert completed.status is TaskStatus.COMPLETED
    assert completed.completed_at == NOW
    assert changes == ["changed"]
    completed_item = _panel_item(page, task.id)
    completed_button = _quick_button(completed_item)
    assert completed_button.text() == "✓"
    title = next(
        label
        for label in completed_item.findChildren(QLabel)
        if label.objectName() == "itemTitle"
    )
    assert title.font().strikeOut()

    # 刷新后反向按钮收到快速第二击时仍保持完成，不会立刻 reopen。
    completed_button.click()
    assert repository.get(task.id).status is TaskStatus.COMPLETED
    assert changes == ["changed"]
    assert not completed_button.is_busy

    QTest.qWait(qapp.doubleClickInterval() + 60)
    completed_button.click()
    reopened = repository.get(task.id)
    assert reopened.status is TaskStatus.PENDING
    assert reopened.completed_at is None
    assert changes == ["changed", "changed"]


def test_repeated_desired_complete_is_idempotent(qapp, svc, monkeypatch):
    task = svc.create_task(
        "连续点击", due_date=TODAY, planned_date=TODAY, now=NOW
    )
    page = CalendarPlanningPage(svc)
    original = svc.complete_task
    calls: list[int] = []

    def counted(task_id, now=None):
        calls.append(task_id)
        return original(task_id, now=now)

    monkeypatch.setattr(svc, "complete_task", counted)
    changes: list[int] = []
    page.tasks_changed.connect(lambda: changes.append(1))

    page._on_quick_completion_requested(task.id, True)
    page._on_quick_completion_requested(task.id, True)

    assert calls == [task.id]
    assert changes == [1]
    assert svc.get_task(task.id).is_completed


def test_quick_button_does_not_emit_parent_click_or_start_drag(
    qapp, svc, monkeypatch
):
    task = svc.create_task(
        "事件隔离",
        due_date=TODAY + timedelta(days=2),
        planned_date=TODAY,
        now=NOW,
    )
    drag_calls: list[int] = []
    monkeypatch.setattr(
        "app.ui.widgets.calendar_task_item.start_plan_task_drag",
        lambda *_args: drag_calls.append(1),
    )
    panel_item = CalendarTaskItem(
        task,
        "planned",
        TODAY,
        NOW,
        drag_payload=plan_task_payload(task, TODAY),
    )
    panel_clicks: list[int] = []
    requests: list[tuple[int, bool]] = []
    panel_item.clicked.connect(panel_clicks.append)
    panel_item.completion_requested.connect(
        lambda task_id, desired: requests.append((task_id, desired))
    )
    panel_item.resize(420, 90)
    panel_item.show()
    qapp.processEvents()
    button = _quick_button(panel_item)

    # 可见图标之外仍属于透明命中区，点击不会落到父任务条目。
    QTest.mouseClick(
        button, Qt.MouseButton.LeftButton,
        pos=QPoint(1, button.height() // 2),
    )
    QTest.mouseMove(button, QPoint(button.width() + 80, button.height() // 2))
    qapp.processEvents()

    assert requests == [(task.id, True)]
    assert panel_clicks == []
    assert drag_calls == []
    assert panel_item._press_pos is None
    panel_item.close()

    monkeypatch.setattr(
        "app.ui.widgets.calendar_day_cell.start_plan_task_drag",
        lambda *_args: drag_calls.append(1),
    )
    summary = _TaskSummaryLabel(
        task.id,
        task.title,
        "cellTask",
        drag_payload=plan_task_payload(task, TODAY),
        completed=False,
        always_show_quick=True,
    )
    summary_clicks: list[int] = []
    summary_requests: list[tuple[int, bool]] = []
    summary.clicked.connect(summary_clicks.append)
    summary.completion_requested.connect(
        lambda task_id, desired: summary_requests.append((task_id, desired))
    )
    summary.resize(180, 32)
    summary.show()
    qapp.processEvents()

    QTest.mouseClick(_quick_button(summary), Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert summary_requests == [(task.id, True)]
    assert summary_clicks == []
    assert drag_calls == []
    assert summary._press_pos is None
    summary.close()


def test_month_summary_visibility_policy(qapp, svc):
    today_task = svc.create_task(
        "今天", due_date=TODAY + timedelta(days=2),
        planned_date=TODAY, now=NOW,
    )
    today_cell = CalendarDayCell(
        DayPlan(TODAY, planned=[today_task]),
        NOW, True, True, True,
    )
    today_button = _quick_button(
        today_cell.findChild(_TaskSummaryLabel)
    )
    assert today_button.is_quick_visible

    future_day = TODAY + timedelta(days=3)
    future_task = svc.create_task(
        "未来", due_date=future_day + timedelta(days=2),
        planned_date=future_day, now=NOW,
    )
    future_cell = CalendarDayCell(
        DayPlan(future_day, planned=[future_task]),
        NOW, True, False, False,
    )
    future_label = future_cell.findChild(_TaskSummaryLabel)
    future_button = _quick_button(future_label)
    assert not future_button.is_quick_visible
    assert future_label.contentsMargins().right() == 0
    future_label.enterEvent(
        QEnterEvent(QPointF(), QPointF(), QPointF())
    )
    assert future_button.is_quick_visible
    assert future_label.contentsMargins().right() > 0
    future_label.leaveEvent(QEvent(QEvent.Type.Leave))
    assert not future_button.is_quick_visible
    assert future_label.contentsMargins().right() == 0

    overdue = svc.create_task(
        "逾期", due_date=TODAY - timedelta(days=1),
        planned_date=future_day, now=NOW,
    )
    overdue_cell = CalendarDayCell(
        DayPlan(future_day, planned=[overdue]),
        NOW, True, False, False,
    )
    assert _quick_button(
        overdue_cell.findChild(_TaskSummaryLabel)
    ).is_quick_visible

    svc.complete_task(future_task.id, now=NOW)
    completed = svc.get_task(future_task.id)
    completed_cell = CalendarDayCell(
        DayPlan(future_day, planned=[completed]),
        NOW, True, False, False,
    )
    completed_label = completed_cell.findChild(_TaskSummaryLabel)
    completed_button = _quick_button(completed_label)
    assert completed_button.is_quick_visible
    assert completed_button.text() == "✓"
    assert not completed_label.text().startswith("✓")


@pytest.mark.parametrize("percent", [80, 110, 125, 140, 160])
def test_quick_indicator_is_small_round_and_equal_in_both_contexts(
    qapp, svc, monkeypatch, percent
):
    old_stylesheet = qapp.styleSheet()
    monkeypatch.setattr(scaling, "_current_factor", percent / 100)
    qapp.setStyleSheet(build_stylesheet(percent / 100))
    summary = None
    panel_item = None
    try:
        task = svc.create_task(
            f"尺寸一致 {percent}",
            due_date=TODAY,
            planned_date=TODAY,
            now=NOW,
        )
        summary = _TaskSummaryLabel(
            task.id,
            task.title,
            "cellTask",
            completed=False,
            always_show_quick=True,
        )
        panel_item = CalendarTaskItem(task, "planned", TODAY, NOW)
        summary.resize(180, summary.minimumHeight())
        panel_item.resize(420, 80)
        summary.show()
        panel_item.show()
        qapp.processEvents()

        compact_button = _quick_button(summary)
        panel_button = _quick_button(panel_item)
        assert compact_button.size() == panel_button.size()
        assert (
            compact_button.indicator_diameter
            == panel_button.indicator_diameter
        )

        for button in (compact_button, panel_button):
            rect = button.indicator_rect()
            assert button.width() == button.height()
            assert rect.width() == rect.height()
            assert button.width() - rect.width() >= 6
            assert abs(rect.center().x() - button.rect().center().x()) <= 1
            assert abs(rect.center().y() - button.rect().center().y()) <= 1

        # 实际渲染验证：hover 圆的四角保持背景色，轴向顶部有圆边。
        compact_button.set_hovered(True)
        image = QImage(
            compact_button.size(),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        image.fill(QColor("#FFFFFF"))
        compact_button.render(image)
        rect = compact_button.indicator_rect()
        background = image.pixelColor(0, 0)
        corner = image.pixelColor(
            round(rect.left() + 1), round(rect.top() + 1)
        )
        top = image.pixelColor(
            round(rect.center().x()), round(rect.top())
        )

        def distance(left: QColor, right: QColor) -> int:
            return sum(
                abs(a - b)
                for a, b in zip(left.getRgb()[:3], right.getRgb()[:3])
            )

        assert distance(corner, background) < 8
        assert distance(top, background) > 20
    finally:
        if summary is not None:
            summary.close()
        if panel_item is not None:
            panel_item.close()
        qapp.setStyleSheet(old_stylesheet)


def test_runtime_scale_updates_both_quick_button_contexts(
    qapp, svc, monkeypatch
):
    monkeypatch.setattr(scaling, "_current_factor", 1.0)
    task = svc.create_task(
        "运行时缩放",
        due_date=TODAY,
        planned_date=TODAY,
        now=NOW,
    )
    page = CalendarPlanningPage(svc)
    before = page.findChildren(CalendarQuickCompleteButton)
    assert before
    assert {button.width() for button in before} == {24}

    monkeypatch.setattr(scaling, "_current_factor", 1.6)
    page.apply_ui_scale()
    after = page.findChildren(CalendarQuickCompleteButton)
    assert {button.width() for button in after} == {38}
    assert {button.indicator_diameter for button in after} == {29}
    assert all(
        label.minimumHeight() == 38
        for label in page.findChildren(_TaskSummaryLabel)
    )
    page.close()

def test_failure_restores_button_without_success_signal(
    qapp, svc, monkeypatch
):
    task = svc.create_task(
        "失败恢复", due_date=TODAY, planned_date=TODAY, now=NOW
    )
    page = CalendarPlanningPage(svc)
    button = _quick_button(_panel_item(page, task.id))
    warnings: list[str] = []
    changes: list[int] = []
    page.tasks_changed.connect(lambda: changes.append(1))
    monkeypatch.setattr(
        svc,
        "complete_task",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            TaskServiceError("模拟写入失败")
        ),
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, _title, message: warnings.append(message),
    )

    button.click()

    assert svc.get_task(task.id).status is TaskStatus.PENDING
    assert changes == []
    assert warnings == ["模拟写入失败"]
    assert not button.is_busy
    assert button.text() == "○"
    assert button.isEnabled()


def test_pending_predecessor_confirmation_and_dependency_refresh(
    qapp, svc, dependency_service, monkeypatch
):
    predecessor = svc.create_task(
        "前置", due_date=TODAY, planned_date=TODAY, now=NOW
    )
    successor = svc.create_task(
        "后续",
        due_date=TODAY,
        planned_date=TODAY,
        predecessor_ids=[predecessor.id],
        now=NOW,
    )
    page = CalendarPlanningPage(
        svc, dependency_service=dependency_service
    )

    monkeypatch.setattr(
        page, "_confirm_complete_with_pending", lambda *_args: False
    )
    page._on_quick_completion_requested(successor.id, True)
    assert not svc.get_task(successor.id).is_completed

    page._on_quick_completion_requested(predecessor.id, True)
    assert dependency_service.pending_predecessor_count(successor.id) == 0
    assert not page._dependency_summaries[
        successor.id
    ].has_pending_predecessors
    successor_item = _panel_item(page, successor.id)
    assert not successor_item.findChildren(
        QLabel, "waitingBadge"
    )


def test_quick_complete_stops_new_reminders_without_duplicates(
    qapp, svc, reminders
):
    task = svc.create_task(
        "提醒停止",
        due_date=TODAY,
        due_time="23:00",
        planned_date=TODAY,
        now=NOW,
    )
    before, _total = reminders.attention_items(now=NOW)
    assert task.id in {item.task_id for item in before}

    page = CalendarPlanningPage(svc)
    page._on_quick_completion_requested(task.id, True)

    after, _total = reminders.attention_items(now=NOW)
    assert task.id not in {item.task_id for item in after}
    for _ in range(2):
        batch = reminders.due_day_slot_batch("12:00", now=NOW)
        assert batch is None or task.id not in {
            item.task_id for item in batch.items
        }


def test_recurring_quick_complete_only_changes_real_instance(
    qapp, svc, recurring, repository
):
    rule = recurring.create_rule(
        "每日实例",
        "daily",
        TODAY,
        due_time="23:00",
        planned_time="08:00",
    )
    instances = recurring.list_instances(rule.id)
    target = next(
        task
        for task in instances
        if task.recurrence_occurrence_date == TODAY
    )
    sibling = next(task for task in instances if task.id != target.id)
    before_ids = {task.id for task in instances}

    page = CalendarPlanningPage(svc, recurring_service=recurring)
    _quick_button(_panel_item(page, target.id)).click()

    assert repository.get(target.id).is_completed
    assert not repository.get(sibling.id).is_completed
    assert recurring.get_rule(rule.id).status is RecurrenceStatus.ACTIVE
    created = recurring.ensure_instances_for_range(
        TODAY + timedelta(days=31), TODAY + timedelta(days=35), NOW
    )
    after = recurring.list_instances(rule.id)
    assert created == 5
    assert len(after) == len(instances) + 5
    assert before_ids <= {task.id for task in after}
    assert sum(task.id == target.id for task in after) == 1


def test_calendar_signal_refreshes_all_task_consumers(
    qapp, svc, goal_service, dependency_service, monkeypatch
):
    window = MainWindow(svc, goal_service, dependency_service)
    seen: list[str] = []
    pages = {
        "dashboard": window._dashboard,
        "overview": window._overview,
        "recurring": window._recurring_page,
        "reminder": window._reminder_center,
        "goals": window._goal_center,
        "weekly": window._weekly_page,
        "repentance": window._repentance_page,
        "workflow": window._workflow_page,
    }
    for name, page in pages.items():
        monkeypatch.setattr(
            page, "refresh", lambda value=name: seen.append(value)
        )
    monkeypatch.setattr(
        window, "_update_reminder_badge", lambda: seen.append("badge")
    )

    window._on_calendar_tasks_changed()

    assert set(seen) == set(pages) | {"badge"}
    assert len(seen) == len(pages) + 1
    window.close()
