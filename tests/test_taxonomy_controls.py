"""Offscreen tests for taxonomy filtering controls."""
from __future__ import annotations

import os
from dataclasses import dataclass

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidgetItem

from app.ui.widgets.taxonomy_controls import TagListWidget, TaxonomyFilterBar


@dataclass(frozen=True)
class Option:
    id: int
    name: str


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def bar(qapp):
    widget = TaxonomyFilterBar()
    widget.set_options(
        [Option(1, "Unity"), Option(2, "生活")],
        [Option(10, "开发"), Option(11, "长期"), Option(12, "Bug")],
    )
    return widget


def test_initial_options_and_public_filter_values(bar):
    assert bar.keyword == ""
    assert bar.category_filter is None
    assert bar.selected_tag_ids == set()
    assert [
        bar._category_combo.itemText(index)
        for index in range(bar._category_combo.count())
    ] == ["全部分类", "未分类", "Unity", "生活"]
    assert "满足任一" in bar._tag_button.text()
    assert not bar._clear_button.isEnabled()


def test_keyword_and_category_changes_emit_immediately(bar):
    events: list[None] = []
    bar.filters_changed.connect(lambda: events.append(None))

    bar._keyword_edit.setText("  地图  ")
    assert bar.keyword == "地图"
    assert len(events) == 1

    bar._category_combo.setCurrentIndex(
        bar._category_combo.findData(0)
    )
    assert bar.category_filter == 0
    bar._category_combo.setCurrentIndex(
        bar._category_combo.findData(2)
    )
    assert bar.category_filter == 2
    assert len(events) == 3
    assert bar._clear_button.isEnabled()


def test_tag_menu_is_multi_select_with_any_match_wording(bar):
    events: list[None] = []
    bar.filters_changed.connect(lambda: events.append(None))

    bar._tag_actions[10].trigger()
    assert bar.selected_tag_ids == {10}
    assert "开发" in bar._tag_button.text()

    bar._tag_actions[12].trigger()
    assert bar.selected_tag_ids == {10, 12}
    assert "已选 2 项" in bar._tag_button.text()
    assert "满足任一" in bar._tag_button.text()

    bar._tag_actions[10].trigger()
    assert bar.selected_tag_ids == {12}
    assert len(events) == 3


def test_clear_filters_resets_everything_and_emits_once(bar):
    bar._keyword_edit.setText("搜索")
    bar._category_combo.setCurrentIndex(bar._category_combo.findData(1))
    bar._tag_actions[11].trigger()
    events: list[None] = []
    bar.filters_changed.connect(lambda: events.append(None))

    bar.clear_filters()

    assert bar.keyword == ""
    assert bar.category_filter is None
    assert bar.selected_tag_ids == set()
    assert len(events) == 1
    assert "全部" in bar._tag_button.text()
    assert not bar._clear_button.isEnabled()

    bar.clear_filters()
    assert len(events) == 1


def test_set_options_preserves_valid_filters_and_drops_removed_tags(bar):
    bar._category_combo.setCurrentIndex(bar._category_combo.findData(2))
    bar._tag_actions[10].trigger()
    bar._tag_actions[11].trigger()
    events: list[None] = []
    bar.filters_changed.connect(lambda: events.append(None))

    bar.set_options(
        [Option(2, "生活（新名称）"), Option(3, "AI")],
        [Option(11, "长期（新名称）"), Option(13, "学习")],
    )

    assert bar.category_filter == 2
    assert bar.selected_tag_ids == {11}
    assert "长期（新名称）" in bar._tag_button.text()
    assert len(events) == 1


def test_empty_tag_options_are_explicit_and_safe(qapp):
    bar = TaxonomyFilterBar()
    assert not bar._tag_button.isEnabled()
    assert "暂无标签" in bar._tag_button.text()
    assert bar.selected_tag_ids == set()

def test_set_options_clears_deleted_active_filters(bar):
    bar._category_combo.setCurrentIndex(bar._category_combo.findData(1))
    bar._tag_actions[10].trigger()
    events: list[None] = []
    bar.filters_changed.connect(lambda: events.append(None))

    bar.set_options(
        [Option(2, "生活")],
        [Option(11, "长期")],
    )

    assert bar.category_filter is None
    assert bar.selected_tag_ids == set()
    assert 10 not in bar._tag_actions
    assert len(events) == 1
def test_tag_pills_render_checked_state_and_toggle_on_row_click(qapp):
    widget = TagListWidget()
    checked_item = QListWidgetItem("已选标签")
    checked_item.setFlags(
        checked_item.flags() | Qt.ItemFlag.ItemIsUserCheckable
    )
    checked_item.setCheckState(Qt.CheckState.Checked)
    unchecked_item = QListWidgetItem("未选标签")
    unchecked_item.setFlags(
        unchecked_item.flags() | Qt.ItemFlag.ItemIsUserCheckable
    )
    unchecked_item.setCheckState(Qt.CheckState.Unchecked)
    widget.addItem(checked_item)
    widget.addItem(unchecked_item)
    widget.resize(260, 110)
    widget.show()
    qapp.processEvents()

    image = widget.viewport().grab().toImage()
    checked_rect = widget.visualItemRect(checked_item)
    unchecked_rect = widget.visualItemRect(unchecked_item)
    checked_pixel = image.pixelColor(
        checked_rect.right() - 20, checked_rect.center().y()
    )
    unchecked_pixel = image.pixelColor(
        unchecked_rect.right() - 20, unchecked_rect.center().y()
    )
    assert checked_pixel.red() + 80 < unchecked_pixel.red()
    assert checked_pixel.green() + 80 < unchecked_pixel.green()

    QTest.mouseClick(
        widget.viewport(),
        Qt.MouseButton.LeftButton,
        pos=unchecked_rect.center(),
    )
    assert unchecked_item.checkState() == Qt.CheckState.Checked
    QTest.mouseClick(
        widget.viewport(),
        Qt.MouseButton.LeftButton,
        pos=unchecked_rect.center(),
    )
    assert unchecked_item.checkState() == Qt.CheckState.Unchecked
    widget.close()
