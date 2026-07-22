"""Targeted workflow candidate tests for real recurrence task instances."""
from __future__ import annotations

import os
from datetime import timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from app.database.repositories.workflow_repository import WorkflowRepository
from app.services.workflow_service import WorkflowService
from app.ui.pages.workflow_page import WorkflowPage


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def cleanup_workflow_pages(qapp):
    yield
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, WorkflowPage):
            widget.close()
            widget.deleteLater()
    qapp.processEvents()


@pytest.fixture
def workflow(db, service, dependency_service):
    return WorkflowService(
        service, dependency_service, WorkflowRepository(db)
    )


def _page(qapp, workflow, service, dependency_service, recurring_service):
    page = WorkflowPage(
        workflow,
        service,
        dependency_service,
        recurring_service=recurring_service,
    )
    qapp.processEvents()
    return page


def _candidate_ids(page) -> list[int]:
    return [
        int(page._candidate_list.item(row).data(Qt.ItemDataRole.UserRole))
        for row in range(page._candidate_list.count())
    ]


def _candidate_item(page, task_id: int):
    for row in range(page._candidate_list.count()):
        item = page._candidate_list.item(row)
        if int(item.data(Qt.ItemDataRole.UserRole)) == int(task_id):
            return row, item
    raise AssertionError(f"候选列表中未找到任务 #{task_id}")


def test_toggle_immediately_shows_real_instances_and_keeps_regular_tasks(
    qapp,
    workflow,
    service,
    dependency_service,
    recurring_service,
    repository,
):
    today = service.current_time().date()
    regular = service.create_task("普通候选", due_date=today + timedelta(days=2))
    rule = recurring_service.create_rule(
        "每日学习", "daily", today, now=service.current_time()
    )
    instances = repository.list_by_rule(rule.id)
    instance_ids = {int(task.id) for task in instances}
    page = _page(
        qapp, workflow, service, dependency_service, recurring_service
    )

    assert not page._show_recurrence.isChecked()
    assert _candidate_ids(page) == [regular.id]
    assert f"{len(instances)}" in page._show_recurrence.text()
    assert f"已隐藏 {len(instances)} 个周期实例" in page._status_label.text()

    page._show_recurrence.setChecked(True)

    visible_ids = set(_candidate_ids(page))
    assert regular.id in visible_ids
    assert instance_ids.issubset(visible_ids)
    assert visible_ids == {regular.id, *instance_ids}
    assert set(page._info_by_id) == {regular.id, *instance_ids}
    assert all(service.get_task(task_id) is not None for task_id in visible_ids)
    first = instances[0]
    _, item = _candidate_item(page, first.id)
    assert "周期实例" in item.text()
    assert f"实例日期 {first.recurrence_occurrence_date.isoformat()}" in item.text()
    assert "所属规则：每日学习" in item.text()
    assert item.text().count("\n") == 2


def test_same_rule_instances_are_deduplicated_only_by_real_task_id(
    qapp,
    workflow,
    service,
    dependency_service,
    recurring_service,
    repository,
    monkeypatch,
):
    today = service.current_time().date()
    rule = recurring_service.create_rule(
        "同名实例", "daily", today, now=service.current_time()
    )
    instances = repository.list_by_rule(rule.id)
    assert len(instances) >= 3
    positioned = instances[0]
    remaining_ids = {int(task.id) for task in instances[1:]}
    workflow.add_task_to_canvas(positioned.id, 10.0, 20.0)
    page = _page(
        qapp, workflow, service, dependency_service, recurring_service
    )
    page._show_recurrence.setChecked(True)

    candidate_ids = _candidate_ids(page)
    assert positioned.id not in candidate_ids
    assert set(candidate_ids) == remaining_ids
    assert len(candidate_ids) == len(set(candidate_ids))

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    page._remove_node(positioned.id)

    assert positioned.id in _candidate_ids(page)
    assert repository.get(positioned.id) is not None


def test_recurrence_candidate_can_join_canvas_and_use_real_dependency_ids(
    qapp,
    workflow,
    service,
    dependency_service,
    recurring_service,
    repository,
):
    today = service.current_time().date()
    regular = service.create_task("真实后续", due_date=today + timedelta(days=40))
    rule = recurring_service.create_rule(
        "真实周期前置", "daily", today, now=service.current_time()
    )
    instance = repository.list_by_rule(rule.id)[0]
    page = _page(
        qapp, workflow, service, dependency_service, recurring_service
    )
    page._show_recurrence.setChecked(True)
    row, _ = _candidate_item(page, instance.id)
    page._candidate_list.setCurrentRow(row)

    page._add_selected_candidate()

    assert instance.id in page._scene.node_items
    assert page._scene.node_items[instance.id].info.task.is_recurrence_instance
    assert instance.id not in _candidate_ids(page)
    assert instance.id in workflow.load_snapshot().positions

    workflow.add_dependency(instance.id, regular.id)
    snapshot = workflow.load_snapshot()
    assert (instance.id, regular.id) in snapshot.edges
    assert dependency_service.list_successors(instance.id)[0].id == regular.id


def test_recurrence_candidates_keep_all_other_filters_as_and_conditions(
    qapp,
    workflow,
    service,
    dependency_service,
    recurring_service,
    repository,
    taxonomy_service,
    goal_service,
):
    today = service.current_time().date()
    category = taxonomy_service.create_category("周期分类")
    other_category = taxonomy_service.create_category("其他分类")
    tag = taxonomy_service.create_tag("周期标签")
    other_tag = taxonomy_service.create_tag("其他标签")
    goal = goal_service.create_goal(
        "周期目标", "month", today, today + timedelta(days=60)
    )
    other_goal = goal_service.create_goal(
        "其他目标", "month", today, today + timedelta(days=60)
    )
    service.create_task(
        "其他目标占位任务",
        due_date=today + timedelta(days=3),
        goal_ids=(other_goal.id,),
    )
    rule = recurring_service.create_rule(
        "筛选周期实例",
        "daily",
        today,
        now=service.current_time(),
        category_id=category.id,
        tag_ids=(tag.id,),
        goal_ids=(goal.id,),
    )
    expected_ids = {
        int(task.id) for task in repository.list_by_rule(rule.id)
    }
    page = _page(
        qapp, workflow, service, dependency_service, recurring_service
    )
    page._show_recurrence.setChecked(True)
    assert expected_ids.issubset(set(_candidate_ids(page)))

    page._taxonomy_filter._keyword_edit.setText("不存在的关键词")
    assert expected_ids.isdisjoint(_candidate_ids(page))
    assert "被其他筛选隐藏" in page._status_label.text()
    page._taxonomy_filter._keyword_edit.setText("筛选周期实例")
    assert expected_ids.issubset(set(_candidate_ids(page)))

    category_combo = page._taxonomy_filter._category_combo
    category_combo.setCurrentIndex(category_combo.findData(other_category.id))
    assert expected_ids.isdisjoint(_candidate_ids(page))
    category_combo.setCurrentIndex(category_combo.findData(category.id))
    assert expected_ids.issubset(set(_candidate_ids(page)))

    page._taxonomy_filter._tag_actions[other_tag.id].setChecked(True)
    assert expected_ids.isdisjoint(_candidate_ids(page))
    page._taxonomy_filter._tag_actions[other_tag.id].setChecked(False)
    page._taxonomy_filter._tag_actions[tag.id].setChecked(True)
    assert expected_ids.issubset(set(_candidate_ids(page)))

    page._goal_combo.setCurrentIndex(page._goal_combo.findData(other_goal.id))
    assert expected_ids.isdisjoint(_candidate_ids(page))
    page._goal_combo.setCurrentIndex(page._goal_combo.findData(goal.id))
    assert expected_ids.issubset(set(_candidate_ids(page)))

    page._status_combo.setCurrentIndex(
        page._status_combo.findData("completed")
    )
    assert expected_ids.isdisjoint(_candidate_ids(page))
    assert "被其他筛选隐藏" in page._status_label.text()
    page._status_combo.setCurrentIndex(
        page._status_combo.findData("incomplete")
    )
    assert expected_ids.issubset(set(_candidate_ids(page)))

    page._overdue_combo.setCurrentIndex(
        page._overdue_combo.findData(True)
    )
    assert expected_ids.isdisjoint(_candidate_ids(page))
    page._overdue_combo.setCurrentIndex(
        page._overdue_combo.findData(False)
    )
    assert expected_ids.issubset(set(_candidate_ids(page)))
