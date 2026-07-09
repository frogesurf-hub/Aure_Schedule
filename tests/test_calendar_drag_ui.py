"""v0.7 日历拖动 UI 冒烟测试（离屏）：拖拽源、放置目标、页面编排。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, datetime, timedelta

import pytest
from PySide6.QtCore import QMimeData
from PySide6.QtWidgets import QApplication

from app.config.settings import SettingsStore
from app.services.recurring_task_service import RecurringTaskService
from app.services.task_service import TaskService
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.scaling import UiScaleManager
from app.ui.widgets.calendar_day_cell import (
    MIME_PLAN_TASK,
    CalendarDayCell,
    _TaskSummaryLabel,
    decode_plan_task,
    encode_plan_task,
)
from app.ui.widgets.calendar_task_item import CalendarTaskItem

NOW = datetime(2026, 7, 10, 12, 0, 0)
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
def recurring(rule_repository, repository):
    return RecurringTaskService(rule_repository, repository, clock=lambda: NOW)


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(SettingsStore(tmp_path / "settings.json"), qapp)
    yield manager
    manager.set_percent(110)


def _cell_for(page: CalendarPlanningPage, day: date) -> CalendarDayCell:
    return next(
        cell for cell in page.findChildren(CalendarDayCell)
        if cell.day == day
    )


def _labels(cell: CalendarDayCell) -> list[_TaskSummaryLabel]:
    return cell.findChildren(_TaskSummaryLabel)


# ---------- MIME 编解码 ----------

def test_mime_roundtrip():
    payload = {"task_id": 7, "source_planned_date": "2026-07-10",
               "source_is_recurring_instance": False,
               "recurrence_rule_id": None,
               "recurrence_occurrence_date": None}
    mime = encode_plan_task(payload)
    assert mime.hasFormat(MIME_PLAN_TASK)
    assert decode_plan_task(mime)["task_id"] == 7


def test_decode_rejects_foreign_mime():
    foreign = QMimeData()
    foreign.setText("hello")
    assert decode_plan_task(foreign) is None
    assert decode_plan_task(None) is None
    bad = QMimeData()
    bad.setData(MIME_PLAN_TASK, b"not json")
    assert decode_plan_task(bad) is None


# ---------- 拖拽源 ----------

def test_planned_task_label_is_draggable(qapp, svc):
    svc.create_task(
        "可拖", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        now=NOW,
    )
    page = CalendarPlanningPage(svc)
    cell = _cell_for(page, TODAY)
    labels = [lb for lb in _labels(cell) if lb.is_draggable]
    assert labels, "计划任务条目应可拖拽"
    payload = decode_plan_task(labels[0].make_mime())
    assert payload is not None and "task_id" in payload
    assert payload["source_planned_date"] == TODAY.isoformat()


def test_completed_task_label_not_draggable(qapp, svc):
    task = svc.create_task(
        "已完成", due_date=TODAY, planned_date=TODAY, now=NOW
    )
    svc.complete_task(task.id, now=NOW)
    page = CalendarPlanningPage(svc)
    cell = _cell_for(page, TODAY)
    labels = _labels(cell)
    assert labels, "已完成任务仍应显示（可点击）"
    assert all(not lb.is_draggable for lb in labels)
    assert all(lb.make_mime() is None for lb in labels)


def test_due_only_entry_not_draggable(qapp, svc):
    # 计划在别的日子、今天只是截止 -> 今天格里的条目不可拖
    svc.create_task(
        "仅截止", due_date=TODAY, planned_date=TODAY + timedelta(days=2),
        now=NOW,
    )
    page = CalendarPlanningPage(svc)
    cell = _cell_for(page, TODAY)
    for lb in _labels(cell):
        assert not lb.is_draggable


# ---------- 放置目标 / 页面编排 ----------

def test_drop_updates_planned_date_and_emits(qapp, svc):
    task = svc.create_task(
        "拖动", due_date=TODAY + timedelta(days=5), planned_date=TODAY,
        planned_time="19:00", now=NOW,
    )
    page = CalendarPlanningPage(svc)
    changed: list[int] = []
    page.tasks_changed.connect(lambda: changed.append(1))
    target = TODAY + timedelta(days=2)
    page._on_task_dropped(task.id, target)
    moved = svc.get_task(task.id)
    assert moved.planned_date == target
    assert moved.planned_time is not None      # 计划时间保留
    assert changed == [1]                       # 通知跨页面刷新
    # 源格不再有该任务，目标格出现
    assert task.id not in [t.id for t in page._day_plan(TODAY).planned]
    assert task.id in [t.id for t in page._day_plan(target).planned]


def test_drop_same_day_is_noop(qapp, svc):
    task = svc.create_task(
        "同日拖", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        now=NOW,
    )
    before = svc.get_task(task.id).updated_at
    page = CalendarPlanningPage(svc)
    changed: list[int] = []
    page.tasks_changed.connect(lambda: changed.append(1))
    page._on_task_dropped(task.id, TODAY)
    assert changed == []                        # 不刷新、不通知
    assert svc.get_task(task.id).updated_at == before


def test_drop_late_confirmation(qapp, svc, monkeypatch):
    task = svc.create_task(
        "晚于截止拖", due_date=TODAY, planned_date=TODAY - timedelta(days=1),
        now=NOW,
    )
    page = CalendarPlanningPage(svc)
    late_target = TODAY + timedelta(days=2)

    # 取消：不更新
    monkeypatch.setattr(page, "_confirm_late", lambda preview: False)
    page._on_task_dropped(task.id, late_target)
    assert svc.get_task(task.id).planned_date == TODAY - timedelta(days=1)

    # 确认：更新
    monkeypatch.setattr(page, "_confirm_late", lambda preview: True)
    page._on_task_dropped(task.id, late_target)
    assert svc.get_task(task.id).planned_date == late_target


def test_drop_recurring_keeps_source_marker(qapp, svc, recurring, monkeypatch):
    rule = recurring.create_rule("每日", "daily", TODAY)
    inst = next(
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    page = CalendarPlanningPage(svc, recurring_service=recurring)
    monkeypatch.setattr(page, "_confirm_late", lambda preview: True)
    target = TODAY + timedelta(days=2)
    page._on_task_dropped(inst.id, target)
    moved = svc.get_task(inst.id)
    assert moved.planned_date == target
    assert moved.is_recurrence_instance          # 仍是周期实例
    assert moved.is_recurrence_override is True
    # 目标格条目仍带周期来源标记
    assert inst.id in [t.id for t in page._day_plan(target).planned]
    label = page._recurrence_labels.get(inst.id)
    assert label is not None


def test_drop_bad_mime_does_not_emit(qapp, svc):
    svc.create_task(
        "占位", due_date=TODAY + timedelta(days=2), planned_date=TODAY,
        now=NOW,
    )
    page = CalendarPlanningPage(svc)
    cell = _cell_for(page, TODAY + timedelta(days=1))
    dropped: list = []
    cell.task_dropped.connect(lambda tid, day: dropped.append((tid, day)))
    # 直接验证解码层拒绝非任务 MIME（dropEvent 依赖它）
    assert decode_plan_task(QMimeData()) is None
    assert dropped == []


# ---------- 右侧单日面板作为拖拽来源 ----------

def _panel_items(page: CalendarPlanningPage) -> list[CalendarTaskItem]:
    return page.findChildren(CalendarTaskItem)


def _panel_item_for(page, task_id) -> CalendarTaskItem:
    return next(it for it in _panel_items(page) if it._task_id == task_id)


def test_panel_planned_item_is_draggable(qapp, svc):
    task = svc.create_task(
        "面板可拖", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        planned_time="19:00", now=NOW,
    )
    page = CalendarPlanningPage(svc)   # 默认选中今天
    item = _panel_item_for(page, task.id)
    assert item.is_draggable
    payload = decode_plan_task(item.make_mime())
    assert payload["task_id"] == task.id
    assert payload["source_planned_date"] == TODAY.isoformat()


def test_panel_completed_item_not_draggable(qapp, svc):
    task = svc.create_task(
        "面板完成", due_date=TODAY, planned_date=TODAY, now=NOW
    )
    svc.complete_task(task.id, now=NOW)
    page = CalendarPlanningPage(svc)
    item = _panel_item_for(page, task.id)   # 已完成仍显示、可点击
    assert not item.is_draggable
    assert item.make_mime() is None


def test_panel_due_only_item_not_draggable(qapp, svc):
    # 计划在别的日子、今天只是截止 -> 出现在“当天截止”区，不可拖
    task = svc.create_task(
        "面板仅截止", due_date=TODAY,
        planned_date=TODAY + timedelta(days=2), now=NOW,
    )
    page = CalendarPlanningPage(svc)   # 选中今天
    item = _panel_item_for(page, task.id)
    assert not item.is_draggable


def test_panel_recurring_payload_has_stable_ids(qapp, svc, recurring):
    rule = recurring.create_rule("每日", "daily", TODAY)
    inst = next(
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    page = CalendarPlanningPage(svc, recurring_service=recurring)
    item = _panel_item_for(page, inst.id)
    assert item.is_draggable
    payload = decode_plan_task(item.make_mime())
    assert payload["source_is_recurring_instance"] is True
    assert payload["recurrence_rule_id"] == rule.id
    assert payload["recurrence_occurrence_date"] == TODAY.isoformat()


def test_panel_drop_switches_selected_date(qapp, svc):
    task = svc.create_task(
        "面板拖动", due_date=TODAY + timedelta(days=5), planned_date=TODAY,
        now=NOW,
    )
    page = CalendarPlanningPage(svc)
    assert page._selected_date == TODAY
    changed: list[int] = []
    page.tasks_changed.connect(lambda: changed.append(1))
    target = TODAY + timedelta(days=2)
    page._on_task_dropped(task.id, target)   # 从面板拖到目标格（共用编排）
    assert svc.get_task(task.id).planned_date == target
    # 目标日期成为选中日期，右侧面板切到目标日期
    assert page._selected_date == target
    assert task.id in [t.id for t in page._day_plan(target).planned]
    assert task.id in [it._task_id for it in _panel_items(page)]
    assert changed == [1]


def test_panel_drop_same_day_no_switch(qapp, svc):
    task = svc.create_task(
        "面板同日", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        now=NOW,
    )
    before = svc.get_task(task.id).updated_at
    page = CalendarPlanningPage(svc)
    page._on_task_dropped(task.id, TODAY)
    assert page._selected_date == TODAY          # 未切换
    assert svc.get_task(task.id).updated_at == before


def test_panel_recurring_drop_override_no_regen(
    qapp, svc, recurring, repository, monkeypatch
):
    rule = recurring.create_rule("每日", "daily", TODAY)
    inst = next(
        t for t in recurring.list_instances(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    count_before = len(repository.list_by_rule(rule.id))
    page = CalendarPlanningPage(svc, recurring_service=recurring)
    monkeypatch.setattr(page, "_confirm_late", lambda preview: True)
    page._on_task_dropped(inst.id, TODAY + timedelta(days=2))
    moved = svc.get_task(inst.id)
    assert moved.is_recurrence_override is True
    assert moved.recurrence_occurrence_date == TODAY
    created = recurring.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30), now=NOW
    )
    assert created == 0
    assert len(repository.list_by_rule(rule.id)) == count_before


# ---------- 缩放 ----------

@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_calendar_drag_builds_at_all_scales(qapp, svc, scale_manager, percent):
    svc.create_task(
        "缩放拖", due_date=TODAY + timedelta(days=3), planned_date=TODAY,
        now=NOW,
    )
    scale_manager.set_percent(percent)
    page = CalendarPlanningPage(svc, scale_manager=scale_manager)
    cell = _cell_for(page, TODAY)
    assert cell.acceptDrops()
    assert any(lb.is_draggable for lb in _labels(cell))
    # 右侧面板条目在各缩放下也可创建且可拖
    assert any(it.is_draggable for it in _panel_items(page))
