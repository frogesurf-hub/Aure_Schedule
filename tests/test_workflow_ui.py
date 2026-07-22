"""Targeted workflow page, filtering, synchronization and navigation tests."""
from __future__ import annotations

import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QMessageBox

from app.database.repositories.workflow_repository import WorkflowRepository
from app.config.settings import SettingsStore
from app.ui.dialogs.task_dialog import TaskDialog
from app.services.workflow_service import WorkflowService
from app.ui.main_window import MainWindow, NAV_ITEMS, NAV_SETTINGS, NAV_WORKFLOW
from app.ui.pages.workflow_page import WorkflowPage


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _make(service, title: str, days: int = 1):
    return service.create_task(
        title, due_date=date.today() + timedelta(days=days)
    )


@pytest.fixture
def workflow(db, service, dependency_service):
    return WorkflowService(
        service, dependency_service, WorkflowRepository(db)
    )


def _page(qapp, workflow, service, dependency_service, recurring_service=None):
    page = WorkflowPage(
        workflow,
        service,
        dependency_service,
        recurring_service=recurring_service,
    )
    qapp.processEvents()
    return page


def test_page_loads_dependency_nodes_and_keeps_isolated_candidate(
    qapp, workflow, service, dependency_service
):
    predecessor = _make(service, "准备资料")
    successor = _make(service, "撰写报告", 2)
    candidate = _make(service, "独立候选", 3)
    dependency_service.add_dependency(predecessor.id, successor.id)

    page = _page(qapp, workflow, service, dependency_service)
    assert set(page._scene.node_items) == {predecessor.id, successor.id}
    assert set(page._scene.edge_items) == {(predecessor.id, successor.id)}
    candidate_ids = {
        page._candidate_list.item(row).data(Qt.ItemDataRole.UserRole)
        for row in range(page._candidate_list.count())
    }
    assert candidate_ids == {candidate.id}


def test_candidate_add_and_node_remove_do_not_delete_task(
    qapp, workflow, service, dependency_service, monkeypatch
):
    task = _make(service, "加入画布")
    page = _page(qapp, workflow, service, dependency_service)
    page._candidate_list.setCurrentRow(0)
    page._add_selected_candidate()
    assert task.id in workflow.load_snapshot().positions
    assert task.id in page._scene.node_items

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    page._remove_node(task.id)
    assert task.id not in workflow.load_snapshot().positions
    assert service.get_task(task.id) is not None


def test_filtering_hides_nodes_and_edges_without_database_queries(
    qapp, workflow, service, dependency_service, db
):
    a = _make(service, "Alpha")
    b = _make(service, "Beta", 2)
    dependency_service.add_dependency(a.id, b.id)
    page = _page(qapp, workflow, service, dependency_service)
    traced = []
    db._conn.set_trace_callback(traced.append)
    try:
        page._taxonomy_filter._keyword_edit.setText("Alpha")
        qapp.processEvents()
    finally:
        db._conn.set_trace_callback(None)
    assert page._scene.node_items[a.id].isVisible()
    assert not page._scene.node_items[b.id].isVisible()
    assert not page._scene.edge_items[(a.id, b.id)].isVisible()
    assert "隐藏了 1 个节点" in page._status_label.text()
    assert traced == []

    page._clear_filters()
    assert all(item.isVisible() for item in page._scene.node_items.values())


def test_dependency_delete_confirmation_only_removes_edge(
    qapp, workflow, service, dependency_service, monkeypatch
):
    a = _make(service, "A")
    b = _make(service, "B", 2)
    workflow.add_dependency(a.id, b.id)
    page = _page(qapp, workflow, service, dependency_service)
    changed = QSignalSpy(page.dependencies_changed)

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    page._confirm_remove_edge(a.id, b.id)
    assert workflow.load_snapshot().edges == ()
    assert service.get_task(a.id) is not None
    assert service.get_task(b.id) is not None
    assert changed.count() == 1


def test_recurrence_instances_hidden_by_default_and_switchable(
    qapp, workflow, service, dependency_service, recurring_service, repository
):
    today = service.current_time().date()
    rule = recurring_service.create_rule("每日实例", "daily", today)
    instance = repository.list_by_rule(rule.id)[0]
    workflow.add_task_to_canvas(instance.id, 10.0, 20.0)
    page = _page(
        qapp, workflow, service, dependency_service, recurring_service
    )
    assert not page._scene.node_items[instance.id].isVisible()
    assert "隐藏了 1 个节点" in page._status_label.text()
    page._show_recurrence.setChecked(True)
    assert page._scene.node_items[instance.id].isVisible()
    assert page._scene.node_items[instance.id].info.task.is_recurrence_instance


def test_main_window_has_independent_workflow_navigation(
    qapp,
    workflow,
    service,
    dependency_service,
    goal_service,
):
    window = MainWindow(
        service,
        goal_service,
        dependency_service,
        workflow_service=workflow,
    )
    try:
        assert NAV_ITEMS[NAV_WORKFLOW] == "任务工作流"
        assert window._stack.count() == len(NAV_ITEMS)
        assert isinstance(window._stack.widget(NAV_WORKFLOW), WorkflowPage)
        window._nav.setCurrentRow(NAV_WORKFLOW)
        assert window._stack.currentIndex() == NAV_WORKFLOW
    finally:
        window.close()


def test_task_dialog_and_workflow_share_dependency_source(
    qapp, workflow, service, dependency_service, monkeypatch
):
    predecessor = _make(service, "同步前置")
    successor = _make(service, "同步后续", 2)
    workflow.add_dependency(predecessor.id, successor.id)
    page = _page(qapp, workflow, service, dependency_service)

    dialog = TaskDialog(
        service,
        task=service.get_task(successor.id),
        dependency_service=dependency_service,
    )
    assert dialog.selected_predecessor_ids() == [predecessor.id]

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    page._confirm_remove_edge(predecessor.id, successor.id)
    reopened = TaskDialog(
        service,
        task=service.get_task(successor.id),
        dependency_service=dependency_service,
    )
    assert reopened.selected_predecessor_ids() == []

    for index in range(reopened._predecessor_list.count()):
        item = reopened._predecessor_list.item(index)
        if item.data(Qt.ItemDataRole.UserRole) == predecessor.id:
            item.setCheckState(Qt.CheckState.Checked)
    reopened._on_save()
    page.refresh()
    assert set(page._scene.edge_items) == {(predecessor.id, successor.id)}


def test_view_state_flushes_on_hide_and_new_page_restores_it(
    qapp, workflow, service, dependency_service, db
):
    task = _make(service, "恢复画布")
    workflow.add_task_to_canvas(task.id, 17.0, 23.0)
    page = _page(qapp, workflow, service, dependency_service)
    page.resize(1000, 700)
    page.show()
    qapp.processEvents()
    page._view.set_zoom(1.45)
    page._view.centerOn(75.0, 85.0)
    assert page._view_save_timer.isActive()

    page.hide()
    qapp.processEvents()
    state = WorkflowRepository(db).get_view_state()
    assert state is not None
    assert state.zoom == pytest.approx(1.45)

    restored = _page(qapp, workflow, service, dependency_service)
    assert restored._view.current_zoom == pytest.approx(1.45)
    node = restored._scene.node_items[task.id]
    assert node.pos().x() == pytest.approx(17.0)
    assert node.pos().y() == pytest.approx(23.0)


def test_page_warns_about_historical_cycle_without_mutating_it(
    qapp, workflow, service, dependency_service, db
):
    a = _make(service, "历史环 A")
    b = _make(service, "历史环 B", 2)
    workflow.add_task_to_canvas(a.id, 0.0, 0.0)
    workflow.add_task_to_canvas(b.id, 320.0, 0.0)
    with db.transaction() as conn:
        conn.executemany(
            """
            INSERT INTO task_dependencies
                (predecessor_task_id, successor_task_id, created_at)
            VALUES (?, ?, '2026-07-22 12:00:00')
            """,
            ((a.id, b.id), (b.id, a.id)),
        )

    page = _page(qapp, workflow, service, dependency_service)
    assert "历史异常循环关系" in page._status_label.text()
    assert set(page._scene.edge_items) == {(a.id, b.id), (b.id, a.id)}
    assert set(workflow.load_snapshot().edges) == {
        (a.id, b.id), (b.id, a.id)
    }


def test_category_tag_goal_status_overdue_combination_filter(
    qapp,
    workflow,
    service,
    dependency_service,
    taxonomy_service,
    goal_service,
):
    today = date.today()
    category = taxonomy_service.create_category("组合分类")
    tag = taxonomy_service.create_tag("组合标签")
    goal = goal_service.create_goal(
        "组合目标",
        "month",
        today - timedelta(days=10),
        today + timedelta(days=10),
    )
    matching = service.create_task(
        "组合匹配任务",
        due_date=today - timedelta(days=1),
        category_id=category.id,
        tag_ids=(tag.id,),
        goal_ids=(goal.id,),
    )
    other = service.create_task(
        "不匹配任务",
        due_date=today + timedelta(days=5),
    )
    workflow.add_task_to_canvas(matching.id, 0.0, 0.0)
    workflow.add_task_to_canvas(other.id, 320.0, 0.0)
    page = _page(qapp, workflow, service, dependency_service)

    page._taxonomy_filter._keyword_edit.setText("组合匹配")
    category_index = page._taxonomy_filter._category_combo.findData(
        category.id
    )
    page._taxonomy_filter._category_combo.setCurrentIndex(category_index)
    page._taxonomy_filter._tag_actions[tag.id].setChecked(True)
    page._goal_combo.setCurrentIndex(page._goal_combo.findData(goal.id))
    page._status_combo.setCurrentIndex(
        page._status_combo.findData("overdue")
    )
    page._overdue_combo.setCurrentIndex(
        page._overdue_combo.findData(True)
    )
    qapp.processEvents()

    assert page._scene.node_items[matching.id].isVisible()
    assert not page._scene.node_items[other.id].isVisible()
    page._clear_filters()
    assert all(node.isVisible() for node in page._scene.node_items.values())


def test_optional_workflow_assembly_keeps_placeholder_refresh_contract(
    qapp, workflow, service, goal_service
):
    window = MainWindow(
        service,
        goal_service,
        dependency_service=None,
        workflow_service=workflow,
    )
    try:
        window._on_rules_changed()
        window._on_calendar_tasks_changed()
        window._on_repentance_tasks_changed()
    finally:
        window.close()


def test_v13_saved_settings_index_still_opens_settings(
    qapp,
    workflow,
    service,
    dependency_service,
    goal_service,
    tmp_path,
):
    settings = SettingsStore(tmp_path / "settings.json")
    settings.set_ui_state("last_page_id", 8)
    window = MainWindow(
        service,
        goal_service,
        dependency_service,
        workflow_service=workflow,
        settings_store=settings,
    )
    try:
        assert window._nav.currentRow() == NAV_SETTINGS
        assert window._stack.currentIndex() == NAV_SETTINGS
    finally:
        window.close()

