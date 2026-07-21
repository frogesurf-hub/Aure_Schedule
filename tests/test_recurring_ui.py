"""v0.6 周期任务 UI 冒烟测试（离屏）。

覆盖：规则对话框表单与校验、管理窗口生命周期按钮、任务总览来源
标记与“跳过本次”确认、日历标记与自动补充生成、实例编辑提示、
多档缩放构建。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton

from app.config.settings import SettingsStore
from app.models.recurrence import RecurrenceStatus
from app.models.task import TaskSource
from app.ui.dialogs.recent_instances_dialog import RecentInstancesDialog
from app.ui.dialogs.recurrence_rule_dialog import RecurrenceRuleDialog
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.pages.recurring_tasks_page import RecurringTasksPage
from app.ui.pages.task_overview_page import TaskOverviewPage
from app.ui.scaling import UiScaleManager


def _set_source(page, source: TaskSource) -> None:
    """把任务总览来源筛选切到指定来源。"""
    index = page._source_combo.findData(source.value)
    page._source_combo.setCurrentIndex(index)

TODAY = date.today()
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


def _silence_warnings(monkeypatch, sink: list):
    monkeypatch.setattr(
        QMessageBox, "warning",
        lambda *args, **kwargs: sink.append(args[2] if len(args) > 2 else ""),
    )


# ---------- 规则对话框 ----------

def test_rule_dialog_type_switching(qapp, recurring_service, service):
    dialog = RecurrenceRuleDialog(recurring_service, service)
    assert dialog.windowTitle() == "新建周期任务"
    assert dialog._repeat_stack.currentIndex() == 0  # 每日
    dialog._type_combo.setCurrentIndex(1)
    assert dialog._repeat_stack.currentIndex() == 1  # 每周多选
    dialog._type_combo.setCurrentIndex(2)
    assert dialog._repeat_stack.currentIndex() == 2  # 每月日期


def test_rule_dialog_weekly_requires_day(
    qapp, recurring_service, service, monkeypatch
):
    warnings: list = []
    _silence_warnings(monkeypatch, warnings)
    dialog = RecurrenceRuleDialog(recurring_service, service)
    dialog._title_edit.setText("每周规则")
    dialog._type_combo.setCurrentIndex(1)  # weekly，未选任何星期
    dialog._on_save()
    assert warnings, "weekly 未选星期应提示校验错误"
    assert recurring_service.list_rules() == []


def test_rule_dialog_weekly_shortcuts(
    qapp, recurring_service, service
):
    dialog = RecurrenceRuleDialog(recurring_service, service)
    dialog._type_combo.setCurrentIndex(1)

    dialog.findChild(QPushButton, "weeklyWeekdaysButton").click()
    assert dialog.selected_weekly_days() == [0, 1, 2, 3, 4]

    dialog.findChild(QPushButton, "weeklyWeekendButton").click()
    assert dialog.selected_weekly_days() == [5, 6]

    dialog.findChild(QPushButton, "weeklyAllButton").click()
    assert dialog.selected_weekly_days() == list(range(7))

    dialog.findChild(QPushButton, "weeklyClearButton").click()
    assert dialog.selected_weekly_days() == []

    dialog.set_weekly_days((2, 4))
    assert dialog.selected_weekly_days() == [2, 4]



def test_rule_dialog_creates_daily_rule_with_instances(
    qapp, recurring_service, service, repository
):
    dialog = RecurrenceRuleDialog(recurring_service, service)
    dialog._title_edit.setText("每日晨读")
    dialog._planned_time_check.setChecked(True)
    dialog._on_save()
    rules = recurring_service.list_rules()
    assert len(rules) == 1
    assert rules[0].title == "每日晨读"
    instances = repository.list_by_rule(rules[0].id)
    assert len(instances) == 31
    assert instances[0].planned_time is not None


def test_rule_dialog_edit_shows_confirmation(
    qapp, recurring_service, service, monkeypatch
):
    rule = recurring_service.create_rule("确认编辑", "daily", TODAY)
    dialog = RecurrenceRuleDialog(recurring_service, service, rule=rule)
    assert dialog.windowTitle() == "编辑周期任务"
    assert dialog._title_edit.text() == "确认编辑"
    prompts: list = []
    monkeypatch.setattr(
        dialog, "_confirm_rule_update",
        lambda: prompts.append(True) or False,
    )
    dialog._title_edit.setText("改名")
    dialog._on_save()
    assert prompts == [True]  # 弹出确认；用户取消后不保存
    assert recurring_service.get_rule(rule.id).title == "确认编辑"
    monkeypatch.setattr(dialog, "_confirm_rule_update", lambda: True)
    dialog._on_save()
    assert recurring_service.get_rule(rule.id).title == "改名"


def test_rule_dialog_default_start_date(qapp, recurring_service, service):
    day = TODAY + timedelta(days=9)
    dialog = RecurrenceRuleDialog(
        recurring_service, service, default_start_date=day
    )
    assert dialog._start_edit.date().toPython() == day


# ---------- 周期任务页面 ----------

def _status_index(page, key: str) -> int:
    return page._status_combo.findData(key)


def test_recurring_page_default_shows_rules_not_instances(
    qapp, recurring_service, service
):
    """一条一年每日规则，页面只显示 1 条规则记录（而非 365 条）。"""
    recurring_service.create_rule(
        "每日一年", "daily", TODAY, end_date=TODAY + timedelta(days=365)
    )
    page = RecurringTasksPage(recurring_service, service)
    assert page._table.rowCount() == 1
    assert page._count_label.text() == "共 1 条"


def test_recurring_page_lifecycle_buttons(qapp, recurring_service, service):
    rule = recurring_service.create_rule("生命周期", "daily", TODAY)
    page = RecurringTasksPage(recurring_service, service)
    assert page._table.rowCount() == 1
    page._table.selectRow(0)
    assert page._edit_btn.isEnabled()
    assert page._pause_btn.isEnabled()
    assert not page._resume_btn.isEnabled()
    assert page._archive_btn.isEnabled()
    assert not page._restore_btn.isEnabled()
    assert page._instances_btn.isEnabled()

    page._pause_btn.click()
    assert recurring_service.get_rule(rule.id).status is RecurrenceStatus.PAUSED
    page._table.selectRow(0)
    assert page._resume_btn.isEnabled()
    assert not page._pause_btn.isEnabled()

    page._resume_btn.click()
    assert recurring_service.get_rule(rule.id).status is RecurrenceStatus.ACTIVE

    page._table.selectRow(0)
    page._archive_btn.click()
    assert (
        recurring_service.get_rule(rule.id).status is RecurrenceStatus.ARCHIVED
    )
    # 归档规则在“进行中”筛选下隐藏，在“已归档”筛选下可见
    page._status_combo.setCurrentIndex(_status_index(page, "active"))
    assert page._table.rowCount() == 0
    page._status_combo.setCurrentIndex(_status_index(page, "archived"))
    assert page._table.rowCount() == 1
    page._table.selectRow(0)
    assert page._restore_btn.isEnabled()
    assert not page._edit_btn.isEnabled()
    page._restore_btn.click()
    assert (
        recurring_service.get_rule(rule.id).status is RecurrenceStatus.ACTIVE
    )


def test_recurring_page_summary_and_select_rule(qapp, recurring_service, service):
    rule = recurring_service.create_rule(
        "每周规则", "weekly", TODAY, weekly_days=(0, 2, 4)
    )
    page = RecurringTasksPage(recurring_service, service)
    row_texts = [
        page._table.item(0, col).text()
        for col in range(page._table.columnCount())
    ]
    assert "每周规则" in row_texts
    assert "每周：周一、周三、周五" in row_texts

    # select_rule 按 id 定位并选中
    page._table.clearSelection()
    page.select_rule(rule.id)
    assert page._selected_rule().id == rule.id


def test_recurring_page_sort_by_title(qapp, recurring_service, service):
    recurring_service.create_rule("乙规则", "daily", TODAY)
    recurring_service.create_rule("甲规则", "daily", TODAY)
    page = RecurringTasksPage(recurring_service, service)
    page._sort_combo.setCurrentIndex(2)  # 标题
    titles = [page._table.item(r, 1).text() for r in range(page._table.rowCount())]
    assert titles == sorted(titles)
    page._direction_btn.click()  # 降序
    titles_desc = [
        page._table.item(r, 1).text() for r in range(page._table.rowCount())
    ]
    assert titles_desc == sorted(titles_desc, reverse=True)


def test_recent_instances_dialog_limited_range(qapp, recurring_service, service):
    """默认近期范围有限，不铺开全年实例。"""
    rule = recurring_service.create_rule(
        "每日一年", "daily", TODAY, end_date=TODAY + timedelta(days=365)
    )
    dialog = RecentInstancesDialog(service, recurring_service, rule)
    # 默认“最近”范围（过去 7 ~ 未来 14 天），远少于全年 366 条
    assert 0 < dialog._table.rowCount() <= 22
    # 切到“未来”仍是有限范围
    dialog._range_combo.setCurrentIndex(3)
    assert dialog._table.rowCount() <= 31


def test_overview_has_recurring_entries(qapp, service, recurring_service):
    from PySide6.QtWidgets import QPushButton

    page = TaskOverviewPage(service, recurring_service=recurring_service)
    labels = {btn.text() for btn in page.findChildren(QPushButton)}
    assert "新建周期任务" in labels
    assert "周期任务管理" in labels
    # 不注入周期服务时（旧调用方）不显示入口
    plain = TaskOverviewPage(service)
    plain_labels = {btn.text() for btn in plain.findChildren(QPushButton)}
    assert "新建周期任务" not in plain_labels


def test_overview_defaults_to_regular_source(qapp, service, recurring_service):
    """默认进入任务总览时来源为“常规任务”，不显示未来周期实例。"""
    service.create_task("普通任务", due_date=TODAY + timedelta(days=1))
    recurring_service.create_rule("每日打卡", "daily", TODAY)
    page = TaskOverviewPage(service, recurring_service=recurring_service)
    # 默认来源 = 常规任务
    assert page._source_combo.currentData() == TaskSource.REGULAR.value
    titles = {
        page._table.item(r, 1).text() for r in range(page._table.rowCount())
    }
    assert titles == {"普通任务"}
    assert all(not t.is_recurrence_instance for t in page._row_tasks)


def test_overview_view_rule_emits_signal(
    qapp, service, recurring_service, monkeypatch
):
    """“查看所属规则”按钮对周期实例可用，并发出带 rule_id 的信号。"""
    rule = recurring_service.create_rule("规则跳转", "daily", TODAY)
    page = TaskOverviewPage(service, recurring_service=recurring_service)
    _set_source(page, TaskSource.RECURRING_ALL)
    row = next(
        r for r, t in enumerate(page._row_tasks)
        if t.recurrence_rule_id == rule.id
    )
    page._table.selectRow(row)
    assert page._rule_btn.isEnabled()
    seen: list[int] = []
    page.view_rule_requested.connect(seen.append)
    page._on_view_rule()
    assert seen == [rule.id]

    # 普通任务不启用“查看所属规则”
    service.create_task("普通", due_date=TODAY)
    _set_source(page, TaskSource.ALL)
    plain_row = next(
        r for r, t in enumerate(page._row_tasks)
        if not t.is_recurrence_instance
    )
    page._table.selectRow(plain_row)
    assert not page._rule_btn.isEnabled()


# ---------- 任务总览 ----------

def test_overview_recurrence_source_in_plan_column(
    qapp, service, recurring_service
):
    service.create_task("普通任务", due_date=TODAY + timedelta(days=1))
    recurring_service.create_rule("每日打卡", "daily", TODAY)
    page = TaskOverviewPage(service, recurring_service=recurring_service)
    _set_source(page, TaskSource.ALL)  # 需同时看到普通任务与周期实例
    plans = {
        page._table.item(row, 1).text(): page._table.item(row, _PLAN_COL).text()
        for row in range(page._table.rowCount())
    }
    assert "↻每日" in plans["每日打卡"]
    assert "↻" not in plans["普通任务"]


def test_overview_delete_recurring_instance_skips(
    qapp, service, recurring_service, repository, rule_repository, monkeypatch
):
    rule = recurring_service.create_rule("跳过入口", "daily", TODAY)
    page = TaskOverviewPage(service, recurring_service=recurring_service)
    _set_source(page, TaskSource.RECURRING_ALL)  # 显示周期实例
    target_row = next(
        row for row, task in enumerate(page._row_tasks)
        if task.recurrence_rule_id == rule.id
    )
    target = page._row_tasks[target_row]
    prompts: list = []
    monkeypatch.setattr(
        page, "_confirm_skip_occurrence",
        lambda task: prompts.append(task.id) or True,
    )
    page._table.selectRow(target_row)
    page._on_delete()
    assert prompts == [target.id]  # 弹出“跳过本次”确认而非普通删除
    assert service.get_task(target.id) is None
    assert (
        target.recurrence_occurrence_date
        in rule_repository.skipped_dates(rule.id)
    )
    # 规则不受影响，且不会重生成
    assert recurring_service.get_rule(rule.id).status is RecurrenceStatus.ACTIVE
    recurring_service.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30)
    )
    assert target.recurrence_occurrence_date not in {
        t.recurrence_occurrence_date for t in repository.list_by_rule(rule.id)
    }


# ---------- 日历 ----------

def test_calendar_marks_and_panel_tags(qapp, service, recurring_service):
    recurring_service.create_rule(
        "日历周期", "daily", TODAY, planned_time="08:00"
    )
    page = CalendarPlanningPage(service, recurring_service=recurring_service)
    tags = [
        label.text() for label in page.findChildren(QLabel)
        if label.objectName() == "recurrenceTag"
    ]
    assert any("每日" in text for text in tags)  # 单日面板来源标记
    cell_lines = [
        label.text() for label in page.findChildren(QLabel)
        if label.objectName().startswith("cellTask")
    ]
    assert any("↻" in text for text in cell_lines)  # 月格摘要循环标记


def test_calendar_refresh_extends_generation(
    qapp, service, recurring_service, repository
):
    rule = recurring_service.create_rule("翻月生成", "daily", TODAY)
    assert len(repository.list_by_rule(rule.id)) == 31
    page = CalendarPlanningPage(service, recurring_service=recurring_service)
    page._next_btn.click()
    page._next_btn.click()  # 翻到未来第二个月，超出 30 天窗口
    assert len(repository.list_by_rule(rule.id)) > 31
    # 翻回过去月份不补历史
    before = len(repository.list_by_rule(rule.id))
    for _ in range(4):
        page._prev_btn.click()
    assert len(repository.list_by_rule(rule.id)) == before


# ---------- 实例编辑对话框 ----------

def test_task_dialog_shows_recurrence_banner(
    qapp, service, recurring_service, repository
):
    rule = recurring_service.create_rule(
        "横幅规则", "weekly", TODAY, weekly_days=(0, 2, 4)
    )
    instances = repository.list_by_rule(rule.id)
    assert instances
    dialog = TaskDialog(
        service, task=instances[0], recurring_service=recurring_service
    )
    assert dialog._rule_banner is not None
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert any(
        "此任务来自周期规则：每周：周一、周三、周五" in text for text in texts
    )
    assert any("仅修改本次实例" in text for text in texts)
    # 普通任务无横幅
    plain = service.create_task("普通", due_date=TODAY)
    plain_dialog = TaskDialog(
        service, task=plain, recurring_service=recurring_service
    )
    assert plain_dialog._rule_banner is None


# ---------- 主窗口导航 ----------

def _make_window(qapp, service, goal_service, dependency_service,
                 recurring_service):
    from app.ui.main_window import MainWindow, NAV_ITEMS, NAV_RECURRING

    window = MainWindow(
        service, goal_service, dependency_service,
        recurring_service=recurring_service,
    )
    return window, NAV_ITEMS, NAV_RECURRING


def test_mainwindow_has_recurring_nav_page(
    qapp, service, goal_service, dependency_service, recurring_service
):
    from app.ui.pages.recurring_tasks_page import RecurringTasksPage

    window, nav_items, nav_recurring = _make_window(
        qapp, service, goal_service, dependency_service, recurring_service
    )
    assert "周期任务" in nav_items
    assert window._stack.count() == len(nav_items)
    window._nav.setCurrentRow(nav_recurring)
    assert isinstance(window._stack.currentWidget(), RecurringTasksPage)
    window.close()


def test_overview_manage_button_navigates_to_recurring_page(
    qapp, service, goal_service, dependency_service, recurring_service
):
    from app.ui.pages.recurring_tasks_page import RecurringTasksPage

    window, _items, _nav = _make_window(
        qapp, service, goal_service, dependency_service, recurring_service
    )
    from app.ui.main_window import NAV_OVERVIEW

    window._nav.setCurrentRow(NAV_OVERVIEW)  # 任务总览
    window._overview.manage_recurring_requested.emit()
    assert isinstance(window._stack.currentWidget(), RecurringTasksPage)
    window.close()


def test_view_rule_navigates_and_selects(
    qapp, service, goal_service, dependency_service, recurring_service
):
    rule = recurring_service.create_rule("被定位", "daily", TODAY)
    window, _items, _nav = _make_window(
        qapp, service, goal_service, dependency_service, recurring_service
    )
    window._overview.view_rule_requested.emit(rule.id)
    assert window._stack.currentWidget() is window._recurring_page
    assert window._recurring_page._selected_rule().id == rule.id
    window.close()


def test_rules_changed_refreshes_overview(
    qapp, service, goal_service, dependency_service, recurring_service
):
    window, _items, _nav = _make_window(
        qapp, service, goal_service, dependency_service, recurring_service
    )
    calls: list[int] = []
    window._overview.refresh = lambda: calls.append(1)
    window._recurring_page.rules_changed.emit()
    assert calls  # 规则变化后任务总览被刷新
    window.close()


# ---------- 缩放 ----------

@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_recurring_ui_builds_at_all_scales(
    qapp, service, recurring_service, scale_manager, percent
):
    recurring_service.create_rule(
        "缩放规则", "weekly", TODAY, weekly_days=(0, 2, 4)
    )
    scale_manager.set_percent(percent)
    dialog = RecurrenceRuleDialog(recurring_service, service)
    assert dialog._repeat_stack.count() == 3
    recurring_page = RecurringTasksPage(
        recurring_service, service, scale_manager=scale_manager
    )
    assert recurring_page._table.rowCount() == 1
    page = TaskOverviewPage(
        service, recurring_service=recurring_service,
        scale_manager=scale_manager,
    )
    assert page._table.rowCount() >= 0
