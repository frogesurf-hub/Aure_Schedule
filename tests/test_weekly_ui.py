"""v0.9 周总结 / 忏悔页 UI 冒烟测试（离屏）。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta

import pytest
from PySide6.QtWidgets import QApplication

from app.config.settings import SettingsStore
from app.models.task_reflection import ReflectionType
from app.services.reflection_service import ReflectionService
from app.services.task_service import TaskService
from app.services.weekly_review_service import WeeklyReviewService
from app.ui.main_window import (
    MainWindow,
    NAV_REPENTANCE,
    NAV_WEEKLY,
)
from app.ui.pages.repentance_page import RepentancePage
from app.ui.pages.weekly_review_page import WeeklyReviewPage, _TaskRow
from app.ui.scaling import UiScaleManager
from app.utils.dates import week_bounds

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()
WEEK_START, WEEK_END = week_bounds(TODAY)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def svc(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def weekly(svc, repository, rule_repository, review_repository,
           reflection_repository):
    return WeeklyReviewService(
        svc, repository,
        recurrence_repository=rule_repository,
        review_repository=review_repository,
        reflection_repository=reflection_repository,
        clock=lambda: NOW,
    )


@pytest.fixture
def reflections(svc, repository, reflection_repository):
    return ReflectionService(
        svc, repository, reflection_repository, clock=lambda: NOW
    )


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(SettingsStore(tmp_path / "scale.json"), qapp)
    yield manager
    manager.set_percent(110)


def _seed(svc):
    done = svc.create_task("完成任务", due_date=TODAY, importance=5, now=NOW)
    svc.complete_task(done.id, now=NOW)
    overdue = svc.create_task(
        "逾期任务", due_date=TODAY - timedelta(days=2), now=NOW
    )
    delayed = svc.create_task(
        "延期任务", due_date=TODAY + timedelta(days=1),
        planned_date=TODAY, now=NOW,
    )
    svc.postpone_task(delayed.id, TODAY + timedelta(days=3), now=NOW)
    return done, overdue, delayed


# ---------- 周总结页 ----------

def test_weekly_page_loads_and_navigates(qapp, weekly, svc, reflections):
    _seed(svc)
    page = WeeklyReviewPage(weekly, svc, reflection_service=reflections)
    assert page._week_label.text() == (
        f"{WEEK_START.isoformat()} ～ {WEEK_END.isoformat()}"
    )
    assert page._card_completed.text() == "1"
    page._prev_btn.click()
    assert page._week_label.text().startswith(
        (WEEK_START - timedelta(days=7)).isoformat()
    )
    page._next_btn.click()
    page._next_btn.click()
    page._this_week_btn.click()
    assert page._week_start == WEEK_START


def test_weekly_save_and_reload_texts(qapp, weekly, svc, reflections):
    page = WeeklyReviewPage(weekly, svc, reflection_service=reflections)
    page._summary_edit.setPlainText("本周总述内容")
    page._wins_edit.setPlainText("做得好的")
    page._on_save()
    assert "已保存" in page._save_hint.text()
    # 重新打开（模拟重启页面）：自动加载已保存记录
    reopened = WeeklyReviewPage(weekly, svc, reflection_service=reflections)
    assert reopened._summary_edit.toPlainText() == "本周总述内容"
    assert reopened._wins_edit.toPlainText() == "做得好的"


def test_weekly_refresh_stats_keeps_unsaved_text(qapp, weekly, svc,
                                                 reflections):
    page = WeeklyReviewPage(weekly, svc, reflection_service=reflections)
    page._summary_edit.setPlainText("尚未保存的草稿")
    page._refresh_btn.click()
    assert page._summary_edit.toPlainText() == "尚未保存的草稿"


def test_weekly_task_row_click_opens_editor(qapp, weekly, svc, reflections,
                                            monkeypatch):
    done, _overdue, _delayed = _seed(svc)
    page = WeeklyReviewPage(weekly, svc, reflection_service=reflections)
    opened: list[int] = []
    monkeypatch.setattr(page, "_open_task", lambda tid: opened.append(tid))
    rows = page.findChildren(_TaskRow)
    assert rows
    rows[0].clicked.emit(done.id)
    assert opened == [done.id]


# ---------- 忏悔页 ----------

def test_repentance_page_loads_current_overdue(qapp, reflections, svc):
    _done, overdue, _delayed = _seed(svc)
    page = RepentancePage(reflections, svc)
    assert page._scope_combo.currentData() == "current_overdue"
    assert page._table.rowCount() == 1
    assert page._table.item(0, 0).text() == "逾期任务"
    assert overdue.id == page._rows[0].id


def test_repentance_scope_filters_switch(qapp, reflections, svc):
    _done, overdue, delayed = _seed(svc)
    svc.reconcile_overdue_events(NOW)
    reflections.save_reflection(
        delayed.id, ReflectionType.POSTPONED, reason_text="排期太满",
    )
    page = RepentancePage(reflections, svc)

    def _select(key: str) -> list[str]:
        page._scope_combo.setCurrentIndex(page._scope_combo.findData(key))
        return [
            page._table.item(r, 0).text()
            for r in range(page._table.rowCount())
        ]

    assert _select("week_overdue") == ["逾期任务"]
    assert _select("week_delayed") == ["延期任务"]
    assert _select("reflected") == ["延期任务"]
    assert _select("current_overdue") == ["逾期任务"]
    # 类型筛选：周期任务（当前无） -> 空
    page._kind_combo.setCurrentIndex(page._kind_combo.findData("recurring"))
    assert page._table.rowCount() == 0


def test_repentance_save_reflection_updates_list(qapp, reflections, svc):
    _seed(svc)
    page = RepentancePage(reflections, svc)
    page._table.selectRow(0)
    assert page._edit_mode_label.text() == "新建复盘"
    page._reason_edit.setPlainText("低估了工作量")
    page._on_save_reflection()
    # 保存后立即显示“已复盘”，并切换为编辑最近一条
    assert page._table.item(0, 7).text() == "已复盘"
    assert "编辑最近一条复盘" in page._edit_mode_label.text()
    task = page._rows[0]
    history = reflections.list_reflections(task.id)
    assert len(history) == 1
    assert history[0].reason_text == "低估了工作量"
    # “新建复盘”按钮切换到新增模式并再存一条
    page._new_btn.click()
    page._lesson_edit.setPlainText("下次先拆分")
    page._on_save_reflection()
    assert len(reflections.list_reflections(task.id)) == 2


def test_repentance_complete_uses_existing_logic(qapp, reflections, svc):
    _done, overdue, _delayed = _seed(svc)
    page = RepentancePage(reflections, svc)
    page._table.selectRow(0)
    page._on_complete()
    assert svc.get_task(overdue.id).is_completed
    assert page._table.rowCount() == 0   # 完成后离开当前逾期视图


def test_repentance_detail_history_and_rule_button(qapp, reflections, svc,
                                                   recurring_service):
    rule = recurring_service.create_rule("每日", "daily", TODAY,
                                         due_time="08:00", now=NOW)
    page = RepentancePage(reflections, svc,
                          recurring_service=recurring_service)
    # 今天 08:00 截止的实例此刻已逾期，出现在当前逾期中
    recurring_rows = [
        r for r, t in enumerate(page._rows) if t.recurrence_rule_id == rule.id
    ]
    assert recurring_rows
    page._table.selectRow(recurring_rows[0])
    assert page._rule_btn.isEnabled()
    seen: list[int] = []
    page.view_rule_requested.connect(seen.append)
    page._on_view_rule()
    assert seen == [rule.id]


# ---------- 主窗口联动 ----------

def test_main_window_wires_weekly_and_repentance(
    qapp, svc, goal_service, dependency_service, recurring_service,
    weekly, reflections,
):
    window = MainWindow(
        svc, goal_service, dependency_service,
        recurring_service=recurring_service,
        weekly_review_service=weekly,
        reflection_service=reflections,
    )
    window._nav.setCurrentRow(NAV_WEEKLY)
    assert isinstance(window._stack.currentWidget(), WeeklyReviewPage)
    window._nav.setCurrentRow(NAV_REPENTANCE)
    assert isinstance(window._stack.currentWidget(), RepentancePage)
    # 首页联动跳转
    window._dashboard.view_weekly_requested.emit()
    assert window._stack.currentWidget() is window._weekly_page
    window._dashboard.view_repentance_requested.emit()
    assert window._stack.currentWidget() is window._repentance_page
    window.close()


def test_dashboard_week_stats_line(qapp, svc, goal_service, weekly):
    from app.ui.pages.dashboard_page import DashboardPage

    _seed(svc)
    page = DashboardPage(svc, goal_service, weekly_review_service=weekly)
    page.refresh()
    assert "本周完成 1 项" in page._week_stats_label.text()
    assert "延期 1 次" in page._week_stats_label.text()
    assert "当前逾期 1 项" in page._week_stats_label.text()


# ---------- 缩放 ----------

@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_weekly_pages_build_at_all_scales(
    qapp, svc, weekly, reflections, scale_manager, percent
):
    _seed(svc)
    scale_manager.set_percent(percent)
    weekly_page = WeeklyReviewPage(
        weekly, svc, reflection_service=reflections,
        scale_manager=scale_manager,
    )
    assert weekly_page._card_completed.text() == "1"
    repentance = RepentancePage(
        reflections, svc, scale_manager=scale_manager
    )
    assert repentance._table.rowCount() >= 1
