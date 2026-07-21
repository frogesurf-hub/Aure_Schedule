"""Goal taxonomy editing and combined-filter UI tests."""
from __future__ import annotations

import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from app.models.goal import GoalType
from app.ui.dialogs.goal_dialog import GoalDialog
from app.ui.widgets.taxonomy_controls import TagListWidget
from app.ui.pages.goal_center_page import GoalCenterPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _create_goal(
    goal_service,
    title: str,
    *,
    days: int = 30,
    category_id: int | None = None,
    tag_ids=(),
):
    today = date.today()
    return goal_service.create_goal(
        title=title,
        goal_type=GoalType.MONTH,
        start_date=today,
        end_date=today + timedelta(days=days),
        category_id=category_id,
        tag_ids=tag_ids,
    )


def _visible_titles(page: GoalCenterPage) -> set[str]:
    return {
        page._table.item(row, 2).text()
        for row in range(page._table.rowCount())
    }


def _row_for_title(page: GoalCenterPage, title: str) -> int:
    return next(
        row
        for row in range(page._table.rowCount())
        if page._table.item(row, 2).text() == title
    )


def test_goal_dialog_assigns_and_restores_category_and_tags(
    qapp, goal_service, taxonomy_service
):
    category = taxonomy_service.create_category("Unity")
    development = taxonomy_service.create_tag("开发")
    long_term = taxonomy_service.create_tag("长期")

    create_dialog = GoalDialog(goal_service)
    labels = {label.text() for label in create_dialog.findChildren(QLabel)}
    assert "主分类（单选）" in labels
    assert isinstance(create_dialog._tag_list, TagListWidget)
    assert create_dialog._category_combo.property("taxonomyRole") == "category"
    assert create_dialog._tag_list.property("taxonomyRole") == "tags"
    assert (
        create_dialog._category_combo.accessibleDescription()
        == "唯一主要归属，只能选择一个分类"
    )
    assert "background-color: #EEF0E7" in (
        create_dialog._category_combo.styleSheet()
    )
    assert "background-color: #FCF6E9" in create_dialog._tag_list.styleSheet()
    assert create_dialog._category_combo.itemText(0) == "未分类"
    create_dialog._category_combo.setCurrentIndex(
        create_dialog._category_combo.findData(category.id)
    )
    create_dialog._tag_items[development.id].setCheckState(
        Qt.CheckState.Checked
    )
    create_dialog._tag_items[long_term.id].setCheckState(
        Qt.CheckState.Checked
    )
    create_dialog._title_edit.setText("分类目标")
    create_dialog._on_save()

    created = next(
        goal for goal in goal_service.list_goals() if goal.title == "分类目标"
    )
    assert created.category_id == category.id
    assert set(created.tag_ids) == {development.id, long_term.id}

    edit_dialog = GoalDialog(goal_service, created)
    assert edit_dialog.selected_category_id() == category.id
    assert set(edit_dialog.selected_tag_ids()) == {
        development.id,
        long_term.id,
    }
    edit_dialog._category_combo.setCurrentIndex(0)
    edit_dialog._tag_items[development.id].setCheckState(
        Qt.CheckState.Unchecked
    )
    edit_dialog._title_edit.setText("修改后的分类目标")
    edit_dialog._on_save()

    updated = goal_service.get_goal(created.id)
    assert updated.category_id is None
    assert updated.tag_ids == (long_term.id,)


def test_goal_center_combines_keyword_category_and_any_tag_filters(
    qapp, goal_service, taxonomy_service
):
    unity = taxonomy_service.create_category("Unity")
    life = taxonomy_service.create_category("生活")
    long_term = taxonomy_service.create_tag("长期")
    bug = taxonomy_service.create_tag("Bug")

    _create_goal(
        goal_service,
        "地图 A",
        days=10,
        category_id=unity.id,
        tag_ids=[long_term.id],
    )
    _create_goal(
        goal_service,
        "地图 B",
        days=11,
        category_id=unity.id,
        tag_ids=[bug.id],
    )
    _create_goal(
        goal_service,
        "地图 C",
        days=12,
        category_id=life.id,
        tag_ids=[long_term.id],
    )
    _create_goal(
        goal_service,
        "文档整理",
        days=13,
        category_id=unity.id,
        tag_ids=[long_term.id],
    )
    _create_goal(goal_service, "无分类目标", days=14)

    page = GoalCenterPage(goal_service)
    assert page._table.columnCount() == 12
    row = _row_for_title(page, "地图 A")
    assert page._table.item(row, 10).text() == "分类：Unity"
    assert page._table.item(row, 11).text() == "#长期"
    empty_row = _row_for_title(page, "无分类目标")
    assert page._table.item(empty_row, 10).text() == "分类：未分类"
    assert page._table.item(empty_row, 11).text() == "—"

    filters = page._taxonomy_filters
    filters._keyword_edit.setText("地图")
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(unity.id)
    )
    filters._tag_actions[long_term.id].trigger()
    filters._tag_actions[bug.id].trigger()

    assert filters.selected_tag_ids == {long_term.id, bug.id}
    assert "满足任一" in filters._tag_button.text()
    assert _visible_titles(page) == {"地图 A", "地图 B"}
    assert page._count_label.text() == "共 2 项"


def test_goal_center_quick_clear_and_uncategorized_filter(
    qapp, goal_service, taxonomy_service
):
    category = taxonomy_service.create_category("学习")
    tag = taxonomy_service.create_tag("重点")
    _create_goal(
        goal_service,
        "分类项",
        category_id=category.id,
        tag_ids=[tag.id],
    )
    _create_goal(goal_service, "未分类项", days=31)

    page = GoalCenterPage(goal_service)
    filters = page._taxonomy_filters
    filters._keyword_edit.setText("分类")
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(category.id)
    )
    filters._tag_actions[tag.id].trigger()
    assert _visible_titles(page) == {"分类项"}

    filters._clear_button.click()
    assert filters.keyword == ""
    assert filters.category_filter is None
    assert filters.selected_tag_ids == set()
    assert _visible_titles(page) == {"分类项", "未分类项"}

    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(0)
    )
    assert _visible_titles(page) == {"未分类项"}
def test_goal_ui_refreshes_after_active_taxonomy_is_deleted(
    qapp, goal_service, taxonomy_service
):
    category = taxonomy_service.create_category("待删除主分类")
    tag = taxonomy_service.create_tag("待删除附加标签")
    goal = _create_goal(
        goal_service,
        "删除分类标签后保留",
        category_id=category.id,
        tag_ids=[tag.id],
    )
    page = GoalCenterPage(goal_service)
    dialog = GoalDialog(goal_service, goal)
    filters = page._taxonomy_filters
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(category.id)
    )
    filters._tag_actions[tag.id].trigger()

    taxonomy_service.delete_category(category.id)
    taxonomy_service.delete_tag(tag.id)
    page.refresh()
    dialog.refresh_taxonomy()

    assert filters.category_filter is None
    assert filters.selected_tag_ids == set()
    assert _visible_titles(page) == {"删除分类标签后保留"}
    row = _row_for_title(page, "删除分类标签后保留")
    assert page._table.item(row, 10).text() == "分类：未分类"
    assert page._table.item(row, 11).text() == "—"
    assert dialog.selected_category_id() is None
    assert dialog.selected_tag_ids() == ()
    assert goal_service.get_goal(goal.id) is not None
