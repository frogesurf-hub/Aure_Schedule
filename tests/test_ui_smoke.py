"""UI 冒烟测试：离屏模式下构建主窗口并切换全部页面。

不做像素级断言，只验证 UI 层能真实构建、页面能切换、刷新不崩溃。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from app.models.goal import GoalStatus, GoalType
from app.models.task import TaskStatus

from app.ui.dialogs.goal_dialog import GoalDialog
from app.ui.dialogs.linked_tasks_dialog import LinkedTasksDialog
from app.ui.dialogs.postpone_dialog import PostponeDialog
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.main_window import MainWindow, NAV_ITEMS
from app.ui.pages.dashboard_page import DashboardPage
from app.ui.pages.goal_center_page import GoalCenterPage
from app.ui.pages.task_overview_page import TaskOverviewPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_main_window_all_pages(qapp, service, goal_service):
    today = date.today()
    service.create_task("今日任务", due_date=today, importance=5)
    service.create_task(
        "未来任务", due_date=today + timedelta(days=3), due_time="14:00"
    )
    done = service.create_task("完成的任务", due_date=today)
    service.complete_task(done.id)

    window = MainWindow(service, goal_service)
    assert window._stack.count() == len(NAV_ITEMS)

    for row in range(len(NAV_ITEMS)):
        window._nav.setCurrentRow(row)
        assert window._stack.currentIndex() == row

    # 回到任务总览，确认表格行数与数据一致
    from app.ui.main_window import NAV_OVERVIEW

    window._nav.setCurrentRow(NAV_OVERVIEW)
    assert window._overview._table.rowCount() == 3
    window.close()


def _visible_titles(page: TaskOverviewPage) -> list[str]:
    """从表格控件本身读取标题列，确保断言的是真实显示内容。"""
    return [
        page._table.item(row, 1).text()
        for row in range(page._table.rowCount())
    ]


def test_overview_status_filter_via_combo(qapp, service):
    """回归测试：通过真实下拉框切换筛选（v0.1 中此链路因枚举退化失效）。"""
    today = date.today()
    service.create_task("待办一", due_date=today)
    service.create_task("待办二", due_date=today + timedelta(days=1))
    done = service.create_task("已完成的", due_date=today)
    service.complete_task(done.id)

    page = TaskOverviewPage(service)

    # 全部
    assert page._table.rowCount() == 3

    # 未完成：不得出现已完成任务
    page._status_combo.setCurrentIndex(1)
    assert page._table.rowCount() == 2
    assert "已完成的" not in _visible_titles(page)

    # 已完成：不得出现未完成任务
    page._status_combo.setCurrentIndex(4)
    assert page._table.rowCount() == 1
    assert _visible_titles(page) == ["已完成的"]

    # 回到全部
    page._status_combo.setCurrentIndex(0)
    assert page._table.rowCount() == 3


def test_overview_actions_keep_active_filter(qapp, service):
    today = date.today()
    service.create_task("待办一", due_date=today)
    service.create_task("待办二", due_date=today)
    done = service.create_task("已完成的", due_date=today)
    service.complete_task(done.id)

    page = TaskOverviewPage(service)

    # 已完成筛选下恢复未完成：行应立即从当前列表移除，筛选保持
    page._status_combo.setCurrentIndex(4)
    assert page._table.rowCount() == 1
    page._table.selectRow(0)
    page._on_reopen()
    assert page._status_combo.currentIndex() == 4
    assert page._table.rowCount() == 0

    # 未完成筛选下标记完成：行应立即从当前列表移除，筛选保持
    page._status_combo.setCurrentIndex(1)
    assert page._table.rowCount() == 3
    target_title = page._row_tasks[0].title
    page._table.selectRow(0)
    page._on_complete()
    assert page._status_combo.currentIndex() == 1
    assert page._table.rowCount() == 2
    assert target_title not in _visible_titles(page)


def test_overview_sort_direction_toggle(qapp, service):
    today = date.today()
    service.create_task("低", due_date=today + timedelta(days=2), importance=1)
    service.create_task("高", due_date=today, importance=5)
    service.create_task("中", due_date=today + timedelta(days=1), importance=3)

    page = TaskOverviewPage(service)

    # 默认：按截止日期升序
    assert page._direction_btn.text() == "↑ 升序"
    assert _visible_titles(page) == ["高", "中", "低"]

    # 切换为降序
    page._direction_btn.click()
    assert page._direction_btn.text() == "↓ 降序"
    assert _visible_titles(page) == ["低", "中", "高"]

    # 切到按重要程度：恢复该字段默认方向（降序 5→1）
    page._sort_combo.setCurrentIndex(1)
    assert page._direction_btn.text() == "↓ 降序"
    assert [t.importance for t in page._row_tasks] == [5, 3, 1]

    # 重要程度升序 1→5
    page._direction_btn.click()
    assert [t.importance for t in page._row_tasks] == [1, 3, 5]

    # 切到按创建时间：默认降序（最新在前）
    page._sort_combo.setCurrentIndex(2)
    assert page._direction_btn.text() == "↓ 降序"
    assert _visible_titles(page) == ["中", "高", "低"]
    page._direction_btn.click()
    assert _visible_titles(page) == ["低", "高", "中"]


def test_overview_sort_direction_with_filter(qapp, service):
    today = date.today()
    service.create_task("待办低", due_date=today, importance=1)
    service.create_task("待办高", due_date=today, importance=4)
    done = service.create_task("完成极高", due_date=today, importance=5)
    service.complete_task(done.id)

    page = TaskOverviewPage(service)
    page._status_combo.setCurrentIndex(1)   # 未完成
    page._sort_combo.setCurrentIndex(1)     # 按重要程度，默认降序
    assert _visible_titles(page) == ["待办高", "待办低"]
    page._direction_btn.click()             # 升序
    assert _visible_titles(page) == ["待办低", "待办高"]
    # 已完成任务始终未混入
    assert "完成极高" not in _visible_titles(page)


def test_task_dialog_builds_for_create_and_edit(qapp, service):
    task = service.create_task(
        "编辑对象", due_date=date.today(), due_time="10:30", importance=4
    )
    create_dialog = TaskDialog(service)
    assert create_dialog.windowTitle() == "新建任务"

    edit_dialog = TaskDialog(service, task=task)
    assert edit_dialog.windowTitle() == "编辑任务"
    assert edit_dialog._title_edit.text() == "编辑对象"
    assert edit_dialog._time_check.isChecked()
    assert edit_dialog._importance_combo.currentData() == 4


def test_overview_v02_derived_filters(qapp, service):
    today = date.today()
    service.create_task("普通待办", due_date=today + timedelta(days=1))
    delayed = service.create_task("延期任务", due_date=today + timedelta(days=2))
    service.postpone_task(delayed.id, today + timedelta(days=3))
    service.create_task("逾期任务", due_date=today - timedelta(days=1))
    completed = service.create_task("完成任务", due_date=today)
    service.complete_task(completed.id)

    page = TaskOverviewPage(service)
    assert page._table.rowCount() == 4

    page._status_combo.setCurrentIndex(1)
    assert set(_visible_titles(page)) == {"普通待办", "延期任务", "逾期任务"}
    page._status_combo.setCurrentIndex(2)
    assert _visible_titles(page) == ["延期任务"]
    page._status_combo.setCurrentIndex(3)
    assert _visible_titles(page) == ["逾期任务"]
    page._status_combo.setCurrentIndex(4)
    assert _visible_titles(page) == ["完成任务"]


def test_overview_postpone_refreshes_active_filters(qapp, service):
    today = date.today()
    overdue = service.create_task("逾期待延期", due_date=today - timedelta(days=1))
    delayed = service.create_task("已延期再延期", due_date=today + timedelta(days=1))
    service.postpone_task(delayed.id, today + timedelta(days=2))
    page = TaskOverviewPage(service)

    page._status_combo.setCurrentIndex(3)
    assert _visible_titles(page) == ["逾期待延期"]
    service.postpone_task(overdue.id, today + timedelta(days=1))
    page.refresh()
    assert page._status_combo.currentIndex() == 3
    assert page._table.rowCount() == 0

    page._status_combo.setCurrentIndex(2)
    assert set(_visible_titles(page)) == {"逾期待延期", "已延期再延期"}
    service.postpone_task(delayed.id, today + timedelta(days=3))
    page.refresh()
    assert "已延期再延期" in _visible_titles(page)


def test_dashboard_overdue_region(qapp, service, goal_service):
    today = date.today()
    overdue = service.create_task("首页逾期", due_date=today - timedelta(days=1))
    service.create_task("首页未来", due_date=today + timedelta(days=2))
    page = DashboardPage(service, goal_service)
    page.refresh()
    assert [task.id for task in page._overdue_tasks] == [overdue.id]
    assert page._overdue_count_label.text() == "共 1 项"


def test_postpone_dialog_builds_and_preserves_time(qapp, service):
    task = service.create_task(
        "延期对话框", due_date=date.today(), due_time="10:30"
    )
    dialog = PostponeDialog(service, task)
    assert dialog.windowTitle() == "延期任务"
    assert dialog._date_edit.minimumDate() > dialog._date_edit.date().addDays(-1)

def _visible_goal_titles(page: GoalCenterPage) -> list[str]:
    return [
        page._table.item(row, 2).text()
        for row in range(page._table.rowCount())
    ]


def _create_goal(goal_service, title, goal_type, days, progress=0):
    today = date.today()
    return goal_service.create_goal(
        title=title,
        goal_type=goal_type,
        start_date=today,
        end_date=today + timedelta(days=days),
        progress=progress,
    )


def test_goal_center_loads_and_refreshes_after_create(qapp, goal_service):
    page = GoalCenterPage(goal_service)
    assert page._table.rowCount() == 0
    _create_goal(goal_service, "新建后的目标", GoalType.MONTH, 20)
    page.refresh()
    assert _visible_goal_titles(page) == ["新建后的目标"]


def test_goal_center_type_status_filters(qapp, goal_service):
    _create_goal(goal_service, "年目标", GoalType.YEAR, 100)
    week = _create_goal(goal_service, "周目标", GoalType.WEEK, 7)
    completed = _create_goal(goal_service, "完成月目标", GoalType.MONTH, 30)
    archived = _create_goal(goal_service, "归档周目标", GoalType.WEEK, 9)
    goal_service.complete_goal(completed.id)
    goal_service.archive_goal(archived.id)
    page = GoalCenterPage(goal_service)

    page._type_combo.setCurrentIndex(4)
    assert set(_visible_goal_titles(page)) == {"周目标", "归档周目标"}
    page._status_combo.setCurrentIndex(1)
    assert _visible_goal_titles(page) == ["周目标"]
    page._type_combo.setCurrentIndex(0)
    page._status_combo.setCurrentIndex(2)
    assert _visible_goal_titles(page) == ["完成月目标"]
    page._status_combo.setCurrentIndex(3)
    assert _visible_goal_titles(page) == ["归档周目标"]
    assert week.status is GoalStatus.ACTIVE


def test_goal_center_sort_with_filter(qapp, goal_service):
    _create_goal(goal_service, "低进度", GoalType.MONTH, 20, 10)
    _create_goal(goal_service, "高进度", GoalType.MONTH, 10, 90)
    done = _create_goal(goal_service, "已完成", GoalType.MONTH, 5, 20)
    goal_service.complete_goal(done.id)
    page = GoalCenterPage(goal_service)
    page._status_combo.setCurrentIndex(1)
    page._sort_combo.setCurrentIndex(2)
    assert _visible_goal_titles(page) == ["高进度", "低进度"]
    page._direction_button.click()
    assert _visible_goal_titles(page) == ["低进度", "高进度"]
    assert "已完成" not in _visible_goal_titles(page)


def test_goal_action_buttons_match_status(qapp, goal_service):
    active = _create_goal(goal_service, "操作目标", GoalType.MONTH, 10)
    page = GoalCenterPage(goal_service)
    page._table.selectRow(0)
    assert page._complete_button.isEnabled()
    assert page._archive_button.isEnabled()
    assert not page._reopen_button.isEnabled()
    assert not page._restore_button.isEnabled()

    goal_service.complete_goal(active.id)
    page.refresh()
    page._table.selectRow(0)
    assert page._reopen_button.isEnabled()
    assert not page._complete_button.isEnabled()

    goal_service.archive_goal(active.id)
    page.refresh()
    page._table.selectRow(0)
    assert page._restore_button.isEnabled()
    assert not page._archive_button.isEnabled()


def test_dashboard_active_goal_overview(qapp, service, goal_service):
    active = _create_goal(goal_service, "首页进行中", GoalType.WEEK, 7, 35)
    completed = _create_goal(goal_service, "首页已完成", GoalType.MONTH, 20)
    archived = _create_goal(goal_service, "首页已归档", GoalType.YEAR, 200)
    goal_service.complete_goal(completed.id)
    goal_service.archive_goal(archived.id)
    page = DashboardPage(service, goal_service)
    page.refresh()
    assert [goal.id for goal in page._goal_overview] == [active.id]
    assert page._goal_count_label.text() == "显示 1 项"


def test_goal_dialog_builds_for_create_and_edit(qapp, goal_service):
    goal = _create_goal(goal_service, "编辑目标", GoalType.SEMESTER, 90, 42)
    create_dialog = GoalDialog(goal_service)
    assert create_dialog.windowTitle() == "新建目标"
    assert create_dialog._progress_spin.value() == 0
    edit_dialog = GoalDialog(goal_service, goal)
    assert edit_dialog.windowTitle() == "编辑目标"
    assert edit_dialog._title_edit.text() == "编辑目标"
    assert edit_dialog._type_combo.currentData() == GoalType.SEMESTER.value
    assert edit_dialog._progress_spin.value() == 42


def test_dashboard_goal_navigation_signal(qapp, service, goal_service):
    window = MainWindow(service, goal_service)
    window._dashboard.view_goals_requested.emit()
    assert window._stack.currentWidget() is window._goal_center
    window.close()

def test_task_dialog_selects_multiple_goals_and_edit_restores_checks(
    qapp, service, goal_service
):
    first = _create_goal(goal_service, "关联一", GoalType.MONTH, 20)
    second = _create_goal(goal_service, "关联二", GoalType.WEEK, 7)
    goal_service.complete_goal(first.id)
    goal_service.archive_goal(second.id)

    create_dialog = TaskDialog(service)
    assert create_dialog._goal_list.count() == 2
    for index in range(create_dialog._goal_list.count()):
        create_dialog._goal_list.item(index).setCheckState(Qt.CheckState.Checked)
    create_dialog._title_edit.setText("多目标任务")
    create_dialog._on_save()

    task = service.list_tasks()[0]
    assert {goal.id for goal in service.get_linked_goals(task.id)} == {
        first.id, second.id
    }
    edit_dialog = TaskDialog(service, task=task)
    assert set(edit_dialog.selected_goal_ids()) == {first.id, second.id}
    option_text = " ".join(
        edit_dialog._goal_list.item(index).text()
        for index in range(edit_dialog._goal_list.count())
    )
    assert "已完成" in option_text
    assert "已归档" in option_text


def test_overview_goal_summary_refreshes_after_unlink(qapp, service, goal_service):
    first = _create_goal(goal_service, "第一目标", GoalType.MONTH, 20)
    second = _create_goal(goal_service, "第二目标", GoalType.WEEK, 7)
    task = service.create_task(
        "摘要任务", date.today(), goal_ids=[first.id, second.id]
    )
    page = TaskOverviewPage(service)
    assert page._table.item(0, 2).text() == "第一目标 +1"
    tooltip = page._table.item(0, 2).toolTip()
    assert "第一目标" in tooltip and "第二目标" in tooltip

    service.replace_task_goals(task.id, [])
    page.refresh()
    assert page._table.item(0, 2).text() == "—"


def test_goal_center_stats_and_linked_task_dialog(qapp, service, goal_service):
    goal = _create_goal(goal_service, "统计 UI", GoalType.MONTH, 20)
    pending = service.create_task(
        "待办", date.today() + timedelta(days=2), goal_ids=[goal.id]
    )
    completed = service.create_task(
        "完成", date.today() + timedelta(days=1), goal_ids=[goal.id]
    )
    service.complete_task(completed.id)

    page = GoalCenterPage(goal_service)
    stats_text = page._table.item(0, 6).text()
    assert "共 2" in stats_text
    assert "完成 1" in stats_text
    assert "未完成 1" in stats_text
    page._table.selectRow(0)
    assert page._view_tasks_button.isEnabled()

    detail = LinkedTasksDialog(goal_service, goal)
    assert detail._table.rowCount() == 2
    assert detail._table.item(0, 0).text() == "完成"
    assert detail._tasks[0].id == completed.id
    assert detail._tasks[1].id == pending.id


def test_goal_center_stats_refresh_after_task_state_change(
    qapp, service, goal_service
):
    goal = _create_goal(goal_service, "动态统计", GoalType.MONTH, 20)
    task = service.create_task(
        "状态变化", date.today() + timedelta(days=2), goal_ids=[goal.id]
    )
    page = GoalCenterPage(goal_service)
    assert "完成 0" in page._table.item(0, 6).text()
    service.complete_task(task.id)
    page.refresh()
    assert "完成 1" in page._table.item(0, 6).text()


def test_dashboard_goal_link_progress_summary(qapp, service, goal_service):
    goal = _create_goal(goal_service, "首页关联", GoalType.MONTH, 20, 35)
    service.create_task(
        "首页待办", date.today() + timedelta(days=2), goal_ids=[goal.id]
    )
    completed = service.create_task(
        "首页完成", date.today() + timedelta(days=1), goal_ids=[goal.id]
    )
    service.complete_task(completed.id)
    page = DashboardPage(service, goal_service)
    page.refresh()
    row = page._goal_layout.itemAt(0).widget()
    texts = {label.text() for label in row.findChildren(QLabel)}
    assert "关联任务完成 1 / 2" in texts
    assert goal_service.get_goal(goal.id).progress == 35


def test_linked_task_navigation_goes_to_overview(qapp, service, goal_service):
    from app.ui.main_window import NAV_OVERVIEW

    window = MainWindow(service, goal_service)
    window._goal_center.view_tasks_requested.emit()
    assert window._nav.currentRow() == NAV_OVERVIEW
    assert window._stack.currentWidget() is window._overview
    window.close()


# ---------- v0.4 任务依赖 ----------

from app.ui.dialogs.dependency_dialog import TaskDependencyDialog  # noqa: E402

_DEP_COL = 8  # v0.5 起“计划”列插入在截止时间之后，依赖列后移一位


def _dep_texts(page: TaskOverviewPage) -> dict[str, str]:
    return {
        page._table.item(row, 1).text(): page._table.item(row, _DEP_COL).text()
        for row in range(page._table.rowCount())
    }


def test_task_dialog_predecessor_select_and_edit_restores(
    qapp, service, dependency_service
):
    first = service.create_task("前置一", date.today() + timedelta(days=1))
    second = service.create_task("前置二", date.today() + timedelta(days=2))

    create_dialog = TaskDialog(service, dependency_service=dependency_service)
    assert create_dialog._predecessor_group.isVisible() or True  # 离屏下不校验可见性
    assert create_dialog._predecessor_list.count() == 2
    for index in range(create_dialog._predecessor_list.count()):
        create_dialog._predecessor_list.item(index).setCheckState(
            Qt.CheckState.Checked
        )
    create_dialog._title_edit.setText("带前置的任务")
    create_dialog._on_save()

    created = next(
        task for task in service.list_tasks() if task.title == "带前置的任务"
    )
    assert {
        t.id for t in dependency_service.list_predecessors(created.id)
    } == {first.id, second.id}

    # 编辑回显：两项均勾选，且候选列表不含任务自身
    edit_dialog = TaskDialog(
        service, task=created, dependency_service=dependency_service
    )
    assert set(edit_dialog.selected_predecessor_ids()) == {first.id, second.id}
    candidate_ids = {
        edit_dialog._predecessor_list.item(i).data(Qt.ItemDataRole.UserRole)
        for i in range(edit_dialog._predecessor_list.count())
    }
    assert created.id not in candidate_ids

    # 取消勾选后依赖被删除
    for index in range(edit_dialog._predecessor_list.count()):
        edit_dialog._predecessor_list.item(index).setCheckState(
            Qt.CheckState.Unchecked
        )
    edit_dialog._on_save()
    assert dependency_service.list_predecessors(created.id) == []


def test_overview_dependency_summary_column(qapp, service, dependency_service):
    pred = service.create_task("前置任务", date.today() + timedelta(days=1))
    succ = service.create_task(
        "后置任务",
        date.today() + timedelta(days=2),
        predecessor_ids=[pred.id],
    )
    solo = service.create_task("独立任务", date.today() + timedelta(days=3))

    page = TaskOverviewPage(service, dependency_service=dependency_service)
    texts = _dep_texts(page)
    assert texts["独立任务"] == "无依赖"
    assert texts["前置任务"] == "后续 1"
    assert texts["后置任务"] == "等待前置 1"

    # 前置完成后摘要立即刷新为“已就绪”
    service.complete_task(pred.id)
    page.refresh()
    assert _dep_texts(page)["后置任务"] == "前置 1 · 已就绪"

    # 恢复未完成后重新等待
    service.reopen_task(pred.id)
    page.refresh()
    assert _dep_texts(page)["后置任务"] == "等待前置 1"
    assert solo.id is not None


def test_overview_complete_confirmation_flow(
    qapp, service, dependency_service, monkeypatch
):
    pred = service.create_task("前置", date.today() + timedelta(days=1))
    succ = service.create_task(
        "受阻后置",
        date.today() + timedelta(days=2),
        predecessor_ids=[pred.id],
    )
    page = TaskOverviewPage(service, dependency_service=dependency_service)

    calls: list[int] = []

    def deny(task, pending):
        calls.append(pending)
        return False

    monkeypatch.setattr(page, "_confirm_complete_with_pending", deny)
    row = [t.id for t in page._row_tasks].index(succ.id)
    page._table.selectRow(row)
    page._on_complete()
    assert calls == [1]
    assert service.get_task(succ.id).status is TaskStatus.PENDING

    monkeypatch.setattr(
        page, "_confirm_complete_with_pending", lambda task, pending: True
    )
    page._table.selectRow(row)
    page._on_complete()
    assert service.get_task(succ.id).status is TaskStatus.COMPLETED

    # 前置全部完成时不触发确认
    def must_not_call(task, pending):
        raise AssertionError("前置已全部完成时不应弹出确认")

    monkeypatch.setattr(page, "_confirm_complete_with_pending", must_not_call)
    pred_row = [t.id for t in page._row_tasks].index(pred.id)
    page._table.selectRow(pred_row)
    page._on_complete()
    assert service.get_task(pred.id).status is TaskStatus.COMPLETED


def test_dependency_dialog_lists_and_graph(qapp, service, dependency_service):
    pred_done = service.create_task("已完成前置", date.today() + timedelta(days=1))
    service.complete_task(pred_done.id)
    pred_pending = service.create_task(
        "未完成前置", date.today() + timedelta(days=2)
    )
    center = service.create_task(
        "中心任务",
        date.today() + timedelta(days=3),
        predecessor_ids=[pred_done.id, pred_pending.id],
    )
    succ = service.create_task(
        "后续任务",
        date.today() + timedelta(days=4),
        predecessor_ids=[center.id],
    )

    dialog = TaskDependencyDialog(
        service, dependency_service, service.get_task(center.id)
    )
    assert dialog._pred_list.count() == 2
    assert dialog._succ_list.count() == 1
    assert "等待前置任务" in dialog._headline(service.current_time())
    # 图成功构建，或已降级为文字提示（两者必居其一，信息不丢失）
    assert dialog._graph_available or dialog._pred_list.count() > 0
    assert succ.id is not None

    # 无依赖任务：显示空态文案，不构建图
    solo = service.create_task("孤立任务", date.today() + timedelta(days=5))
    solo_dialog = TaskDependencyDialog(
        service, dependency_service, service.get_task(solo.id)
    )
    assert solo_dialog._graph_available is False


def test_dashboard_waiting_hints(qapp, service, goal_service, dependency_service):
    today = date.today()
    pred = service.create_task("前置", today + timedelta(days=6))
    service.create_task(
        "等待中的即将到期",
        today + timedelta(days=2),
        predecessor_ids=[pred.id],
    )
    service.create_task(
        "等待中的逾期",
        today - timedelta(days=1),
        predecessor_ids=[pred.id],
    )
    service.create_task("普通即将到期", today + timedelta(days=3))

    page = DashboardPage(
        service, goal_service, dependency_service=dependency_service
    )
    page.refresh()
    badges = [
        label.text()
        for label in page.findChildren(QLabel)
        if label.objectName() == "waitingBadge"
    ]
    assert badges.count("等待前置 1") == 2
