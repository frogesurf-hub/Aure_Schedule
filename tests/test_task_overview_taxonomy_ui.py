"""Task overview metadata display and combined taxonomy filtering."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from app.ui.pages.task_overview_page import TaskOverviewPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _titles(page: TaskOverviewPage) -> set[str]:
    return {
        page._table.item(row, 1).text()
        for row in range(page._table.rowCount())
    }


def _row(page: TaskOverviewPage, title: str) -> int:
    return next(
        row
        for row in range(page._table.rowCount())
        if page._table.item(row, 1).text() == title
    )


def test_task_overview_combines_keyword_category_and_any_tag(
    qapp, service, taxonomy_service
):
    unity = taxonomy_service.create_category("Unity")
    life = taxonomy_service.create_category("生活")
    development = taxonomy_service.create_tag("开发")
    bug = taxonomy_service.create_tag("Bug")
    today = service.current_time().date()

    service.create_task(
        "地图 Alpha", today, category_id=unity.id, tag_ids=[development.id]
    )
    service.create_task(
        "地图 Beta", today, category_id=unity.id, tag_ids=[bug.id]
    )
    service.create_task(
        "地图 Gamma", today, category_id=life.id, tag_ids=[development.id]
    )
    service.create_task(
        "文档", today, category_id=unity.id, tag_ids=[development.id]
    )
    service.create_task("无分类任务", today)

    page = TaskOverviewPage(service)
    assert page._table.columnCount() == 14
    alpha_row = _row(page, "地图 Alpha")
    assert page._table.item(alpha_row, 12).text() == "分类：Unity"
    assert page._table.item(alpha_row, 13).text() == "#开发"
    empty_row = _row(page, "无分类任务")
    assert page._table.item(empty_row, 12).text() == "分类：未分类"
    assert page._table.item(empty_row, 13).text() == "—"

    filters = page._taxonomy_filter
    filters._keyword_edit.setText("地图")
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(unity.id)
    )
    filters._tag_actions[development.id].trigger()
    filters._tag_actions[bug.id].trigger()
    assert _titles(page) == {"地图 Alpha", "地图 Beta"}

    filters._clear_button.click()
    assert _titles(page) == {
        "地图 Alpha", "地图 Beta", "地图 Gamma", "文档", "无分类任务"
    }
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(0)
    )
    assert _titles(page) == {"无分类任务"}


def test_task_overview_no_result_and_quick_clear(
    qapp, service, taxonomy_service
):
    service.create_task("恢复显示", service.current_time().date())
    page = TaskOverviewPage(service)
    page._taxonomy_filter._keyword_edit.setText("完全不存在的关键词")
    assert page._stack.currentIndex() == 1
    page._clear_filters_btn.click()
    assert page._taxonomy_filter.keyword == ""
    assert page._stack.currentIndex() == 0
    assert "恢复显示" in _titles(page)
def test_refresh_taxonomy_clears_deleted_filters_and_keeps_task(
    qapp, service, taxonomy_service
):
    category = taxonomy_service.create_category("待删除分类")
    tag = taxonomy_service.create_tag("待删除标签")
    service.create_task(
        "删除后仍存在",
        service.current_time().date(),
        category_id=category.id,
        tag_ids=[tag.id],
    )
    page = TaskOverviewPage(service)
    filters = page._taxonomy_filter
    filters._category_combo.setCurrentIndex(
        filters._category_combo.findData(category.id)
    )
    filters._tag_actions[tag.id].trigger()
    assert filters.category_filter == category.id
    assert filters.selected_tag_ids == {tag.id}

    taxonomy_service.delete_category(category.id)
    taxonomy_service.delete_tag(tag.id)
    page.refresh_taxonomy()

    assert filters.category_filter is None
    assert filters.selected_tag_ids == set()
    assert _titles(page) == {"删除后仍存在"}
    row = _row(page, "删除后仍存在")
    assert page._table.item(row, 12).text() == "分类：未分类"
    assert page._table.item(row, 13).text() == "—"
