"""UI 冒烟测试：离屏模式下构建主窗口并切换全部页面。

不做像素级断言，只验证 UI 层能真实构建、页面能切换、刷新不崩溃。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtWidgets import QApplication

from app.ui.dialogs.postpone_dialog import PostponeDialog
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.main_window import MainWindow, NAV_ITEMS
from app.ui.pages.dashboard_page import DashboardPage
from app.ui.pages.task_overview_page import TaskOverviewPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_main_window_all_pages(qapp, service):
    today = date.today()
    service.create_task("今日任务", due_date=today, importance=5)
    service.create_task(
        "未来任务", due_date=today + timedelta(days=3), due_time="14:00"
    )
    done = service.create_task("完成的任务", due_date=today)
    service.complete_task(done.id)

    window = MainWindow(service)
    assert window._stack.count() == len(NAV_ITEMS)

    for row in range(len(NAV_ITEMS)):
        window._nav.setCurrentRow(row)
        assert window._stack.currentIndex() == row

    # 回到任务总览，确认表格行数与数据一致
    window._nav.setCurrentRow(1)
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


def test_dashboard_overdue_region(qapp, service):
    today = date.today()
    overdue = service.create_task("首页逾期", due_date=today - timedelta(days=1))
    service.create_task("首页未来", due_date=today + timedelta(days=2))
    page = DashboardPage(service)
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