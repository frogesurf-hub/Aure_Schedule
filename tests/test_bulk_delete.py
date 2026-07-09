"""v1.0.1 批量删除：preview 统计、普通任务 / 周期实例 / 混合删除与 UI。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.config.settings import SettingsStore
from app.models.goal import GoalType
from app.models.task import TaskSource, TaskStatus
from app.models.task_reflection import ReflectionType
from app.services.recurring_task_service import RecurringTaskService
from app.services.reflection_service import ReflectionService
from app.services.task_service import TaskService
from app.ui.pages.task_overview_page import TaskOverviewPage
from app.ui.scaling import UiScaleManager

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
def recurring(rule_repository, repository):
    return RecurringTaskService(rule_repository, repository, clock=lambda: NOW)


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(SettingsStore(tmp_path / "scale.json"), qapp)
    yield manager
    manager.set_percent(110)


# ---------- preview_bulk_delete ----------

def test_preview_counts_all_categories(
    svc, recurring, goal_service, dependency_service, repository
):
    goal = goal_service.create_goal(
        title="目标", goal_type=GoalType.MONTH,
        start_date=TODAY, end_date=TODAY + timedelta(days=20),
    )
    plain = svc.create_task("普通", due_date=TODAY + timedelta(days=1), now=NOW)
    done = svc.create_task("已完成", due_date=TODAY, now=NOW)
    svc.complete_task(done.id, now=NOW)
    overdue = svc.create_task(
        "逾期", due_date=TODAY - timedelta(days=1), now=NOW
    )
    linked = svc.create_task(
        "有目标", due_date=TODAY, goal_ids=[goal.id], now=NOW
    )
    dependent = svc.create_task(
        "有依赖", due_date=TODAY + timedelta(days=2),
        predecessor_ids=[plain.id], now=NOW,
    )
    rule = recurring.create_rule("每日", "daily", TODAY)
    instance = next(
        t for t in repository.list_by_rule(rule.id)
        if t.recurrence_occurrence_date == TODAY
    )
    ids = [plain.id, done.id, overdue.id, linked.id, dependent.id, instance.id]
    preview = svc.preview_bulk_delete(
        ids, dependency_service=dependency_service, now=NOW
    )
    assert preview.total == 6
    assert preview.regular_count == 5
    assert preview.recurring_count == 1
    assert preview.completed_count == 1
    assert preview.pending_count == 5
    assert preview.overdue_count == 1
    assert preview.goal_linked_count == 1
    # plain 是 dependent 的前置、dependent 有前置 -> 两条都算有依赖
    assert preview.dependency_count == 2
    assert set(preview.deletable_ids) == set(ids)
    assert preview.missing_ids == ()


def test_preview_dedupes_and_reports_missing(svc):
    task = svc.create_task("去重", due_date=TODAY, now=NOW)
    preview = svc.preview_bulk_delete([task.id, task.id, 99999, 99999])
    assert preview.total == 1
    assert preview.deletable_ids == (task.id,)
    assert preview.missing_ids == (99999,)


# ---------- 普通任务批量删除 ----------

def test_bulk_delete_regular_tasks_cleans_relations(
    svc, recurring, goal_service, dependency_service, reflection_repository,
    reminder_repository, repository, db
):
    goal = goal_service.create_goal(
        title="保留目标", goal_type=GoalType.MONTH,
        start_date=TODAY, end_date=TODAY + timedelta(days=20),
    )
    a = svc.create_task(
        "任务A", due_date=TODAY, goal_ids=[goal.id], now=NOW
    )
    b = svc.create_task(
        "任务B", due_date=TODAY + timedelta(days=1),
        predecessor_ids=[a.id], now=NOW,
    )
    survivor = svc.create_task(
        "幸存者", due_date=TODAY + timedelta(days=2),
        predecessor_ids=[a.id], now=NOW,
    )
    # 造复盘与提醒记录，验证级联清理
    reflections = ReflectionService(
        svc, repository, reflection_repository, clock=lambda: NOW
    )
    reflections.save_reflection(
        a.id, ReflectionType.MANUAL, reason_text="将被清理"
    )
    reminder_repository.mark_delivered(
        a.id, "startup_due_today", TODAY, "", a.due_date, a.due_time, NOW
    )

    result = svc.bulk_delete_tasks([a.id, b.id], recurring_service=recurring)
    assert result.deleted == 2 and result.failed == 0
    assert svc.get_task(a.id) is None
    assert svc.get_task(b.id) is None
    # 其他任务与目标本体保留
    assert svc.get_task(survivor.id) is not None
    assert goal_service.get_goal(goal.id) is not None
    # 目标关联、依赖、提醒、复盘均被清理
    assert db.query_one(
        "SELECT COUNT(*) AS n FROM task_goal_links WHERE task_id = ?", (a.id,)
    )["n"] == 0
    assert db.query_one(
        "SELECT COUNT(*) AS n FROM task_dependencies"
        " WHERE predecessor_task_id = ? OR successor_task_id = ?",
        (a.id, a.id),
    )["n"] == 0
    assert reminder_repository.count_for_task(a.id) == 0
    assert reflection_repository.list_for_task(a.id) == []
    # 幸存者的等待前置状态刷新为无依赖
    summary = dependency_service.get_summary(survivor.id)
    assert summary.predecessor_total == 0


# ---------- 周期实例批量删除 ----------

def test_bulk_delete_recurring_equals_skip(
    svc, recurring, repository, rule_repository
):
    rule = recurring.create_rule("每日", "daily", TODAY)
    instances = repository.list_by_rule(rule.id)
    first, second = instances[0], instances[1]
    others = {
        t.recurrence_occurrence_date for t in instances
        if t.id not in (first.id, second.id)
    }
    result = svc.bulk_delete_tasks(
        [first.id, second.id], recurring_service=recurring
    )
    assert result.deleted == 2 and result.failed == 0
    # 写入 skip 例外；规则本体与状态不变
    skipped = rule_repository.skipped_dates(rule.id)
    assert first.recurrence_occurrence_date in skipped
    assert second.recurrence_occurrence_date in skipped
    assert recurring.get_rule(rule.id) is not None
    assert recurring.get_rule(rule.id).is_active
    # 其他日期实例不受影响；再次生成不会重建被跳过日期
    assert {
        t.recurrence_occurrence_date for t in repository.list_by_rule(rule.id)
    } == others
    assert recurring.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30), now=NOW
    ) == 0


def test_bulk_delete_recurring_without_service_fails_clearly(
    svc, recurring, repository
):
    rule = recurring.create_rule("每日", "daily", TODAY)
    instance = repository.list_by_rule(rule.id)[0]
    result = svc.bulk_delete_tasks([instance.id])   # 未提供周期服务
    assert result.deleted == 0 and result.failed == 1
    assert svc.get_task(instance.id) is not None    # 未被误删


# ---------- 混合与容错 ----------

def test_bulk_delete_mixed_with_missing_ids(svc, recurring, repository):
    plain = svc.create_task("普通", due_date=TODAY, now=NOW)
    rule = recurring.create_rule("每日", "daily", TODAY)
    instance = repository.list_by_rule(rule.id)[0]
    result = svc.bulk_delete_tasks(
        [plain.id, instance.id, 88888, plain.id],   # 含重复与不存在
        recurring_service=recurring,
    )
    assert result.requested == 3                     # 去重后
    assert result.deleted == 2
    assert result.failed == 0
    assert result.missing_ids == (88888,)
    assert svc.get_task(plain.id) is None
    assert recurring.get_rule(rule.id) is not None


# ---------- UI：选择状态 ----------

def _page(svc, **kwargs):
    return TaskOverviewPage(svc, **kwargs)


def _check_row(page, row: int, checked: bool = True) -> None:
    page._table.item(row, 0).setCheckState(
        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
    )


def test_selection_default_empty_and_toggle(qapp, svc, recurring):
    a = svc.create_task("甲", due_date=TODAY, now=NOW)
    svc.create_task("乙", due_date=TODAY + timedelta(days=1), now=NOW)
    page = _page(svc, recurring_service=recurring)
    assert page.selected_task_ids() == []
    assert not page._bulk_delete_btn.isEnabled()
    _check_row(page, 0)
    assert len(page.selected_task_ids()) == 1
    assert page._bulk_delete_btn.isEnabled()
    assert page._selected_count_label.text() == "已选择 1 项"
    _check_row(page, 1)
    assert len(page.selected_task_ids()) == 2
    _check_row(page, 0, checked=False)
    assert len(page.selected_task_ids()) == 1
    assert a.id is not None


def test_select_all_and_clear(qapp, svc, recurring):
    for index in range(3):
        svc.create_task(f"任务{index}", due_date=TODAY, now=NOW)
    page = _page(svc, recurring_service=recurring)
    page._select_all_btn.click()
    assert len(page.selected_task_ids()) == 3
    assert page._selected_count_label.text() == "已选择 3 项"
    page._clear_selection_btn.click()
    assert page.selected_task_ids() == []
    assert not page._bulk_delete_btn.isEnabled()


def test_selection_survives_sort_by_task_id(qapp, svc, recurring):
    low = svc.create_task("低重要", due_date=TODAY, importance=1, now=NOW)
    high = svc.create_task(
        "高重要", due_date=TODAY + timedelta(days=1), importance=5, now=NOW
    )
    page = _page(svc, recurring_service=recurring)
    # 默认按截止日期升序：低重要在第 0 行
    assert page._row_tasks[0].id == low.id
    _check_row(page, 0)
    # 切换为按重要程度降序：高重要跑到第 0 行，选择仍跟随 task_id
    page._sort_combo.setCurrentIndex(1)
    assert page._row_tasks[0].id == high.id
    assert page.selected_task_ids() == [low.id]
    checked_row = next(
        r for r, t in enumerate(page._row_tasks) if t.id == low.id
    )
    assert (
        page._table.item(checked_row, 0).checkState()
        is Qt.CheckState.Checked
    )
    assert page._table.item(0, 0).checkState() is Qt.CheckState.Unchecked


def test_selection_pruned_by_filter(qapp, svc, recurring):
    pending = svc.create_task("未完成", due_date=TODAY, now=NOW)
    done = svc.create_task("已完成", due_date=TODAY, now=NOW)
    svc.complete_task(done.id, now=NOW)
    page = _page(svc, recurring_service=recurring)
    page._select_all_btn.click()
    assert len(page.selected_task_ids()) == 2
    # 切到“未完成”筛选：被筛掉的已完成任务自动移出选择
    page._status_combo.setCurrentIndex(1)
    assert page.selected_task_ids() == [pending.id]
    # 全选当前可见只选筛选结果
    page._clear_selection_btn.click()
    page._select_all_btn.click()
    assert page.selected_task_ids() == [pending.id]


def test_selection_removed_after_task_deleted(qapp, svc, recurring):
    task = svc.create_task("将消失", due_date=TODAY, now=NOW)
    page = _page(svc, recurring_service=recurring)
    _check_row(page, 0)
    assert page.selected_task_ids() == [task.id]
    svc.delete_task(task.id)
    page.refresh()
    assert page.selected_task_ids() == []


# ---------- UI：批量删除流程 ----------

def test_bulk_delete_flow_confirm_and_cancel(
    qapp, svc, recurring, repository, monkeypatch
):
    plain = svc.create_task("普通任务", due_date=TODAY, now=NOW)
    rule = recurring.create_rule("每日", "daily", TODAY)
    page = _page(svc, recurring_service=recurring)
    # 默认来源筛选只显示常规任务：切到“所有任务”让周期实例可见可选
    page._source_combo.setCurrentIndex(
        page._source_combo.findData(TaskSource.ALL.value)
    )
    page._select_all_btn.click()
    total_visible = len(page._row_tasks)
    assert total_visible == 32   # 1 普通 + 31 周期实例

    # 取消：不删除任何任务
    previews: list = []
    monkeypatch.setattr(
        page, "_confirm_bulk_delete",
        lambda preview: previews.append(preview) or False,
    )
    page._on_bulk_delete()
    assert len(previews) == 1
    assert previews[0].total == total_visible
    assert previews[0].regular_count == 1
    assert previews[0].recurring_count == total_visible - 1
    assert svc.get_task(plain.id) is not None

    # 确认：删除并清空选择、刷新
    changed: list = []
    page.tasks_changed.connect(lambda: changed.append(1))
    page._select_all_btn.click()
    monkeypatch.setattr(page, "_confirm_bulk_delete", lambda preview: True)
    page._on_bulk_delete()
    assert svc.get_task(plain.id) is None
    assert page.selected_task_ids() == []
    assert changed == [1]
    # 周期规则未被删除，全部实例日期已被跳过
    assert recurring.get_rule(rule.id) is not None
    assert repository.list_by_rule(rule.id) == []
    assert recurring.ensure_instances_for_range(
        TODAY, TODAY + timedelta(days=30), now=NOW
    ) == 0


def test_bulk_delete_respects_source_filter(qapp, svc, recurring, monkeypatch):
    svc.create_task("普通留下", due_date=TODAY, now=NOW)
    recurring.create_rule("每日", "daily", TODAY)
    page = _page(svc, recurring_service=recurring)
    # 只看周期实例并全选删除：普通任务不受影响
    page._source_combo.setCurrentIndex(
        page._source_combo.findData(TaskSource.RECURRING_ALL.value)
    )
    page._select_all_btn.click()
    monkeypatch.setattr(page, "_confirm_bulk_delete", lambda preview: True)
    page._on_bulk_delete()
    page._source_combo.setCurrentIndex(
        page._source_combo.findData(TaskSource.REGULAR.value)
    )
    assert [t.title for t in page._row_tasks] == ["普通留下"]


@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_bulk_ui_builds_at_all_scales(qapp, svc, recurring, scale_manager,
                                      percent):
    svc.create_task("缩放", due_date=TODAY, now=NOW)
    scale_manager.set_percent(percent)
    page = _page(svc, recurring_service=recurring,
                 scale_manager=scale_manager)
    assert page._table.item(0, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert not page._bulk_delete_btn.isEnabled()
    _check_row(page, 0)
    assert page._bulk_delete_btn.isEnabled()
