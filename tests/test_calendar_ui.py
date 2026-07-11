"""v0.5 日历计划页 UI 冒烟测试（离屏）。

覆盖：页面加载、月份导航、今天按钮、选中日期与单日面板、
从日历新建任务预填计划日期、编辑后日历跳转、任务总览计划列、
对话框计划控件联动与多档缩放构建。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtCore import QDate

from app.config.settings import SettingsStore
from app.models.goal import GoalType
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.main_window import MainWindow
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.pages.task_overview_page import TaskOverviewPage
from app.ui.scaling import UiScaleManager
from app.ui.widgets.calendar_day_cell import CalendarDayCell
from app.ui.widgets.calendar_task_item import CalendarTaskItem
from PySide6.QtWidgets import QApplication, QLabel

_PLAN_COL = 6


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(SettingsStore(tmp_path / "settings.json"), qapp)
    yield manager
    manager.set_percent(110)


def _selected_cells(page: CalendarPlanningPage) -> list[CalendarDayCell]:
    return [
        cell for cell in page.findChildren(CalendarDayCell)
        if cell.property("selected") == "true"
    ]


def _panel_items(page: CalendarPlanningPage) -> list[CalendarTaskItem]:
    return page.findChildren(CalendarTaskItem)


def test_calendar_page_loads_with_today_selected(qapp, service):
    today = date.today()
    service.create_task("计划任务", due_date=today + timedelta(days=5),
                        planned_date=today, planned_time="19:00")
    service.create_task("当天截止", due_date=today)
    page = CalendarPlanningPage(service)
    assert page._selected_date == today
    assert page._visible_month == (today.year, today.month)
    assert page._month_label.text() == f"{today.year}年{today.month}月"
    assert f"{today.day}日" in page._panel_title.text()
    selected = _selected_cells(page)
    assert len(selected) == 1
    assert selected[0].day == today
    # 单日面板同时呈现计划与截止条目
    assert len(_panel_items(page)) == 2


def test_month_navigation_and_today_button(qapp, service):
    page = CalendarPlanningPage(service)
    today = date.today()
    page._next_btn.click()
    year, month = page._visible_month
    assert (year, month) != (today.year, today.month)
    assert page._month_label.text() == f"{year}年{month}月"
    page._prev_btn.click()
    assert page._visible_month == (today.year, today.month)
    # 切走后点“今天”回到当前月并选中当天
    page._prev_btn.click()
    page._today_btn.click()
    assert page._visible_month == (today.year, today.month)
    assert page._selected_date == today


def test_month_shift_keeps_day_or_falls_back_to_month_end(qapp, service):
    page = CalendarPlanningPage(service)
    page._selected_date = date(2026, 7, 31)
    page._visible_month = (2026, 7)
    page._shift_visible_month(-1)
    assert page._selected_date == date(2026, 6, 30)  # 6 月没有 31 日
    page._shift_visible_month(1)
    assert page._selected_date == date(2026, 7, 30)  # 同日保留


def test_click_day_updates_selection_and_panel(qapp, service):
    today = date.today()
    other_day = today + timedelta(days=1)
    if other_day.month != today.month:
        other_day = today - timedelta(days=1)
    service.create_task("明日计划", due_date=today + timedelta(days=9),
                        planned_date=other_day)
    page = CalendarPlanningPage(service)
    page._on_day_clicked(other_day)
    assert page._selected_date == other_day
    assert f"{other_day.day}日" in page._panel_title.text()
    selected = _selected_cells(page)
    assert len(selected) == 1 and selected[0].day == other_day
    titles = [item for item in _panel_items(page)]
    assert len(titles) == 1


def test_day_panel_empty_states_and_dedupe(qapp, service):
    today = date.today()
    page = CalendarPlanningPage(service)
    empty_texts = [
        label.text() for label in page.findChildren(QLabel)
        if label.objectName() == "emptyLabel"
    ]
    assert "这一天暂未安排任务。" in empty_texts
    assert "这一天没有任务截止。" in empty_texts

    # 同时计划且当天截止：只出现在“计划任务”，截止区显示空状态
    service.create_task("双重任务", due_date=today, due_time="23:00",
                        planned_date=today, planned_time="19:00")
    page.refresh()
    items = _panel_items(page)
    assert len(items) == 1
    time_labels = [
        label.text() for label in items[0].findChildren(QLabel)
        if label.objectName() == "itemTime"
    ]
    assert time_labels == ["计划 19:00 · 截止 23:00"]
    empty_texts = [
        label.text() for label in page.findChildren(QLabel)
        if label.objectName() == "emptyLabel"
    ]
    assert "这一天没有任务截止。" in empty_texts
    assert "这一天暂未安排任务。" not in empty_texts


def test_panel_shows_waiting_badge_and_goal_summary(
    qapp, service, goal_service, dependency_service
):
    today = date.today()
    goal = goal_service.create_goal(
        title="日历目标", goal_type=GoalType.MONTH,
        start_date=today, end_date=today + timedelta(days=20),
    )
    pred = service.create_task("前置", due_date=today + timedelta(days=2))
    service.create_task(
        "等待中的计划", due_date=today + timedelta(days=5),
        planned_date=today, predecessor_ids=[pred.id], goal_ids=[goal.id],
    )
    page = CalendarPlanningPage(service, dependency_service=dependency_service)
    badge_texts = [
        label.text() for label in page.findChildren(QLabel)
        if label.objectName() == "waitingBadge"
    ]
    assert "等待前置 1" in badge_texts
    meta_texts = [
        label.text() for label in page.findChildren(QLabel)
        if label.objectName() == "itemMeta"
    ]
    assert any("目标：日历目标" in text for text in meta_texts)


def test_new_task_dialog_prefills_planned_not_due(qapp, service):
    day = date.today() + timedelta(days=3)
    dialog = TaskDialog(service, default_planned_date=day)
    assert dialog._planned_date_check.isChecked()
    assert dialog._planned_date_edit.date().toPython() == day
    # 截止日期保持默认“今天”，不被选中日期覆盖
    assert dialog._date_edit.date() == QDate.currentDate()
    # 取消保存：不创建任务
    dialog.reject()
    assert service.list_tasks() == []


def test_create_from_calendar_refreshes_grid(qapp, service, monkeypatch):
    day = date.today() + timedelta(days=2)
    if day.month != date.today().month:
        day = date.today() - timedelta(days=2)
    page = CalendarPlanningPage(service)
    page._on_day_clicked(day)
    dialog = TaskDialog(service, default_planned_date=day)
    dialog._title_edit.setText("从日历创建")
    # 截止日期保持默认“今天”，计划晚于截止会触发确认框；测试中直接确认
    monkeypatch.setattr(dialog, "_confirm_plan_warning", lambda message: True)
    dialog._on_save()
    page.refresh()
    created = service.list_tasks()[0]
    assert created.planned_date == day
    assert created.due_date == date.today()  # 截止日期未被预填为计划日期
    assert [task.id for task in page._day_plan(day).planned] == [created.id]
    assert len(_panel_items(page)) == 1


def test_editing_planned_date_moves_calendar(qapp, service, monkeypatch):
    today = date.today()
    new_day = today + timedelta(days=40)
    task = service.create_task(
        "被移动", due_date=today + timedelta(days=60), planned_date=today,
    )
    page = CalendarPlanningPage(service)

    def fake_exec(dialog_self):
        service.update_task(
            task.id, title="被移动", due_date=today + timedelta(days=60),
            planned_date=new_day,
        )
        return TaskDialog.DialogCode.Accepted

    monkeypatch.setattr(TaskDialog, "exec", fake_exec)
    page._open_task_editor(task.id)
    # 日历立即移动到新计划日期
    assert page._visible_month == (new_day.year, new_day.month)
    assert page._selected_date == new_day
    assert [t.id for t in page._day_plan(new_day).planned] == [task.id]


def test_panel_item_click_opens_editor(qapp, service, monkeypatch):
    today = date.today()
    task = service.create_task(
        "点我编辑", due_date=today + timedelta(days=3), planned_date=today,
    )
    page = CalendarPlanningPage(service)
    opened: list[int] = []
    monkeypatch.setattr(
        page, "_open_task_editor", lambda task_id: opened.append(task_id)
    )
    items = _panel_items(page)
    assert len(items) == 1
    items[0].clicked.emit(task.id)  # 布局信号链路（点击由 mouseRelease 触发）
    assert opened == [task.id]


def test_planned_controls_enable_disable_logic(qapp, service):
    dialog = TaskDialog(service)
    assert not dialog._planned_date_edit.isEnabled()
    assert not dialog._planned_time_check.isEnabled()
    assert not dialog._planned_time_edit.isEnabled()
    assert dialog.planned_date_value() is None
    assert dialog.planned_time_value() is None

    dialog._planned_date_check.setChecked(True)
    assert dialog._planned_date_edit.isEnabled()
    assert dialog._planned_time_check.isEnabled()
    dialog._planned_time_check.setChecked(True)
    assert dialog._planned_time_edit.isEnabled()
    assert dialog.planned_time_value() is not None

    # 清空计划日期：计划时间自动清空并禁用
    dialog._planned_date_check.setChecked(False)
    assert not dialog._planned_time_check.isChecked()
    assert not dialog._planned_time_check.isEnabled()
    assert not dialog._planned_time_edit.isEnabled()
    assert dialog.planned_date_value() is None
    assert dialog.planned_time_value() is None


def test_edit_dialog_restores_planned_fields(qapp, service):
    today = date.today()
    task = service.create_task(
        "回显", due_date=today + timedelta(days=5),
        planned_date=today + timedelta(days=1), planned_time="19:00",
    )
    dialog = TaskDialog(service, task=task)
    assert dialog._planned_date_check.isChecked()
    assert dialog.planned_date_value() == today + timedelta(days=1)
    assert dialog._planned_time_check.isChecked()
    assert dialog.planned_time_value().strftime("%H:%M") == "19:00"


def test_plan_warning_confirmation_blocks_or_saves(qapp, service, monkeypatch):
    today = date.today()
    prompts: list[str] = []

    def build_dialog():
        dialog = TaskDialog(service)
        dialog._title_edit.setText("计划晚于截止")
        dialog._planned_date_check.setChecked(True)
        dialog._planned_date_edit.setDate(
            QDate.currentDate().addDays(3)
        )
        return dialog

    dialog = build_dialog()
    monkeypatch.setattr(
        dialog, "_confirm_plan_warning",
        lambda message: prompts.append(message) or False,
    )
    dialog._on_save()
    assert prompts == ["计划日期晚于截止日期，请确认安排是否合理。"]
    assert service.list_tasks() == []  # 返回修改：未保存

    dialog = build_dialog()
    monkeypatch.setattr(dialog, "_confirm_plan_warning", lambda message: True)
    dialog._on_save()
    tasks = service.list_tasks()
    assert len(tasks) == 1  # 仍要保存：允许通过
    assert tasks[0].planned_date == today + timedelta(days=3)
    assert tasks[0].due_date == today  # 不自动修改任何日期


def test_overview_plan_column_summaries(qapp, service):
    today = date.today()
    service.create_task("无计划", due_date=today + timedelta(days=1))
    service.create_task(
        "今天计划", due_date=today + timedelta(days=2),
        planned_date=today, planned_time="19:00",
    )
    service.create_task(
        "跨年计划", due_date=today + timedelta(days=3),
        planned_date=date(today.year + 1, 1, 3),
    )
    page = TaskOverviewPage(service)
    plans = {
        page._table.item(row, 1).text(): page._table.item(row, _PLAN_COL).text()
        for row in range(page._table.rowCount())
    }
    assert plans["无计划"] == "未安排"
    assert plans["今天计划"] == "今天 19:00"
    assert plans["跨年计划"] == f"{today.year + 1}-01-03"


def test_main_window_calendar_page_wired(qapp, service, goal_service,
                                         dependency_service):
    from app.ui.main_window import NAV_CALENDAR

    window = MainWindow(service, goal_service, dependency_service)
    window._nav.setCurrentRow(NAV_CALENDAR)
    assert window._stack.currentWidget() is window._calendar
    assert isinstance(window._stack.currentWidget(), CalendarPlanningPage)
    window.close()


@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_calendar_page_builds_at_all_scales(qapp, service, scale_manager,
                                            percent):
    today = date.today()
    service.create_task("缩放计划", due_date=today + timedelta(days=2),
                        planned_date=today, planned_time="09:00", importance=5)
    scale_manager.set_percent(percent)
    page = CalendarPlanningPage(service, scale_manager=scale_manager)
    assert page._grid.count() > 7  # 表头 + 日期格
    assert len(_selected_cells(page)) == 1
    dialog = TaskDialog(service, default_planned_date=today)
    assert dialog._planned_date_check.isChecked()
