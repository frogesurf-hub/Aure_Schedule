"""Recurrence-rule taxonomy assignment and goal selector filtering."""
from __future__ import annotations

import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from app.models.goal import GoalType
from app.ui.dialogs.recurrence_rule_dialog import RecurrenceRuleDialog
from app.ui.widgets.taxonomy_controls import TagListWidget
from app.ui.scaling import spx
from app.models.task import TaskSource


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _goal(goal_service, title, category_id=None, tag_ids=()):
    today = date.today()
    return goal_service.create_goal(
        title=title,
        goal_type=GoalType.MONTH,
        start_date=today,
        end_date=today + timedelta(days=30),
        category_id=category_id,
        tag_ids=tag_ids,
    )


def _visible_goal_ids(dialog: RecurrenceRuleDialog) -> set[int]:
    return {
        int(dialog._goal_list.item(index).data(Qt.ItemDataRole.UserRole))
        for index in range(dialog._goal_list.count())
        if dialog._goal_list.item(index).data(Qt.ItemDataRole.UserRole)
        is not None
        and not dialog._goal_list.item(index).isHidden()
    }


def test_rule_taxonomy_is_saved_restored_and_copied_to_instances(
    qapp, service, recurring_service, taxonomy_service, repository
):
    category = taxonomy_service.create_category("学习")
    tag = taxonomy_service.create_tag("长期")
    dialog = RecurrenceRuleDialog(recurring_service, service)
    labels = {label.text() for label in dialog.findChildren(QLabel)}
    assert "主分类（单选）" in labels
    assert isinstance(dialog._tag_list, TagListWidget)
    assert dialog._category_combo.property("taxonomyRole") == "category"
    assert dialog._tag_list.property("taxonomyRole") == "tags"
    assert (
        dialog._category_combo.accessibleDescription()
        == "唯一主要归属，只能选择一个分类"
    )
    assert "background-color: #EEF0E7" in (
        dialog._category_combo.styleSheet()
    )
    assert "background-color: #FCF6E9" in dialog._tag_list.styleSheet()
    dialog._title_edit.setText("分类周期")
    dialog._category_combo.setCurrentIndex(
        dialog._category_combo.findData(category.id)
    )
    for index in range(dialog._tag_list.count()):
        item = dialog._tag_list.item(index)
        if item.data(Qt.ItemDataRole.UserRole) == tag.id:
            item.setCheckState(Qt.CheckState.Checked)
    dialog._on_save()

    rule = next(
        item for item in recurring_service.list_rules()
        if item.title == "分类周期"
    )
    assert rule.category_id == category.id
    assert rule.tag_ids == (tag.id,)
    reopened = RecurrenceRuleDialog(recurring_service, service, rule=rule)
    assert reopened.selected_category_id() == category.id
    assert reopened.selected_tag_ids() == (tag.id,)

    instances = [
        item for item in service.list_tasks(source=TaskSource.RECURRING_ALL)
        if item.recurrence_rule_id == rule.id
    ]
    assert instances
    assert all(item.category_id == category.id for item in instances)
    assert all(item.tag_ids == (tag.id,) for item in instances)


def test_rule_goal_selector_combines_keyword_category_and_any_tag(
    qapp, service, goal_service, recurring_service, taxonomy_service
):
    unity = taxonomy_service.create_category("Unity")
    life = taxonomy_service.create_category("生活")
    development = taxonomy_service.create_tag("开发")
    bug = taxonomy_service.create_tag("Bug")
    first = _goal(goal_service, "地图 Alpha", unity.id, [development.id])
    second = _goal(goal_service, "地图 Beta", unity.id, [bug.id])
    _goal(goal_service, "地图 Gamma", life.id, [development.id])
    _goal(goal_service, "文档", unity.id, [development.id])

    dialog = RecurrenceRuleDialog(recurring_service, service)
    assert dialog._goal_list.minimumHeight() == spx(168)
    filters = dialog._goal_filter
    filters._keyword_edit.setText("地图")
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(unity.id)
    )
    filters._tag_actions[development.id].trigger()
    filters._tag_actions[bug.id].trigger()
    assert _visible_goal_ids(dialog) == {first.id, second.id}

    filters._keyword_edit.setText("ALPHA")
    assert _visible_goal_ids(dialog) == {first.id}
    filters._keyword_edit.setText("不存在")
    assert _visible_goal_ids(dialog) == set()
    assert dialog._goal_empty_item.text() == "没有符合当前组合筛选的目标。"
    filters._clear_button.click()
    assert len(_visible_goal_ids(dialog)) == 4
def test_rule_dialog_refresh_clears_deleted_taxonomy_and_keeps_goal(
    qapp, service, goal_service, recurring_service, taxonomy_service
):
    category = taxonomy_service.create_category("待删除周期分类")
    tag = taxonomy_service.create_tag("待删除周期标签")
    goal = _goal(goal_service, "仍关联的目标", category.id, [tag.id])
    dialog = RecurrenceRuleDialog(recurring_service, service)
    dialog._category_combo.setCurrentIndex(
        dialog._category_combo.findData(category.id)
    )
    for index in range(dialog._tag_list.count()):
        item = dialog._tag_list.item(index)
        if item.data(Qt.ItemDataRole.UserRole) == tag.id:
            item.setCheckState(Qt.CheckState.Checked)
    dialog._goal_items[goal.id][1].setCheckState(Qt.CheckState.Checked)
    filters = dialog._goal_filter
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(category.id)
    )
    filters._tag_actions[tag.id].trigger()

    taxonomy_service.delete_category(category.id)
    taxonomy_service.delete_tag(tag.id)
    dialog.refresh_taxonomy()

    assert dialog.selected_category_id() is None
    assert dialog.selected_tag_ids() == ()
    assert filters.category_filter is None
    assert filters.selected_tag_ids == set()
    assert dialog.selected_goal_ids() == [goal.id]
