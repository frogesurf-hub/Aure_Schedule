"""UI tests for category/tag management and the settings entry point."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from app.config.settings import SettingsStore
from app.ui.dialogs.taxonomy_manager_dialog import TaxonomyManagerDialog
from app.ui.pages.settings_page import SettingsPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_settings_exposes_taxonomy_manager(qapp, tmp_path, taxonomy_service, monkeypatch):
    page = SettingsPage(
        SettingsStore(tmp_path / "settings.json"),
        taxonomy_service=taxonomy_service,
    )
    button = page.findChild(QPushButton, "manageTaxonomyButton")
    assert button is not None and button.isEnabled()
    opened = []
    monkeypatch.setattr(
        TaxonomyManagerDialog,
        "exec",
        lambda self: opened.append(True),
    )
    button.click()
    assert opened == [True]


def test_category_crud_confirms_uncategorized_fallback(
    qapp, taxonomy_service, monkeypatch
):
    dialog = TaxonomyManagerDialog(taxonomy_service)
    panel = dialog._categories
    changed = []
    dialog.taxonomy_changed.connect(lambda: changed.append(True))

    monkeypatch.setattr(panel, "_prompt_name", lambda *_args: "学习")
    panel._on_add()
    panel._list.setCurrentRow(0)
    monkeypatch.setattr(panel, "_prompt_name", lambda *_args: "编程")
    panel._on_rename()
    assert [item.name for item in taxonomy_service.list_categories()] == ["编程"]

    monkeypatch.setattr(
        taxonomy_service,
        "category_usage",
        lambda _category_id: {"tasks": 5, "goals": 2, "recurrence_rules": 1},
    )
    prompts = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: (
            prompts.append(args[2]) or int(QMessageBox.StandardButton.Yes)
        ),
    )
    panel._on_delete()

    assert taxonomy_service.list_categories() == []
    assert panel._list.count() == 1
    assert panel._list.item(0).text() == "暂无分类。"
    assert panel._list.item(0).data(Qt.ItemDataRole.UserRole) is None
    assert (
        "分类“编程”正在被 5 个任务、2 个目标和 1 个周期规则使用。"
        in prompts[0]
    )
    assert "将转为“未分类”" in prompts[0]
    assert prompts[0].endswith("是否继续？")
    assert len(changed) == 3


def test_tag_delete_confirmation_describes_unlink_only(
    qapp, taxonomy_service, monkeypatch
):
    tag = taxonomy_service.create_tag("长期")
    dialog = TaxonomyManagerDialog(taxonomy_service)
    panel = dialog._tags
    for row in range(panel._list.count()):
        if panel._list.item(row).data(Qt.ItemDataRole.UserRole) == tag.id:
            panel._list.setCurrentRow(row)
            break
    monkeypatch.setattr(
        taxonomy_service,
        "tag_usage",
        lambda _tag_id: {"tasks": 5, "goals": 2, "recurrence_rules": 1},
    )
    prompts = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: (
            prompts.append(args[2]) or int(QMessageBox.StandardButton.Yes)
        ),
    )
    panel._on_delete()

    assert taxonomy_service.list_tags() == []
    assert panel._list.count() == 1
    assert panel._list.item(0).text() == "暂无标签。"
    assert (
        "标签“长期”正在被 5 个任务、2 个目标和 1 个周期规则使用"
        in prompts[0]
    )
    assert "共 8 个内容" in prompts[0]
    assert "只会解除标签关联" in prompts[0]


def test_taxonomy_tabs_and_lists_have_distinct_readable_states(
    qapp, taxonomy_service
):
    taxonomy_service.create_category("Unity")
    taxonomy_service.create_tag("学习")
    dialog = TaxonomyManagerDialog(taxonomy_service)

    assert dialog._tabs.objectName() == "taxonomyTabs"
    assert dialog._tabs.tabText(0) == "分类（单选）"
    assert dialog._tabs.tabText(1) == "标签（可多选）"
    assert dialog._tabs.tabBar().expanding()
    assert not dialog._tabs.tabBar().usesScrollButtons()
    tab_style = dialog._tabs.styleSheet().lower()
    assert "qtabbar::tab:selected" in tab_style
    assert "background-color: #334a3b" in tab_style
    assert "color: #f8efd9" in tab_style
    assert "font-weight: 600" in tab_style
    assert "min-width: 150px" in tab_style
    dialog._tabs.setCurrentIndex(1)
    assert dialog._tabs.currentWidget() is dialog._tags

    category_list = dialog._categories._list
    tag_list = dialog._tags._list
    assert category_list.objectName() == "categoryTaxonomyList"
    assert tag_list.objectName() == "tagTaxonomyList"
    assert category_list.item(0).text() == "分类：Unity"
    assert tag_list.item(0).text() == "学习"
    assert "border-left: 4px solid #334a3b" in category_list.styleSheet().lower()
    tag_style = tag_list.styleSheet().lower()
    assert "border-radius: 12px" in tag_style
    assert "background-color: #526650" in tag_style
    assert "color: #fff5de" in tag_style
    assert "red" not in category_list.styleSheet().lower() + tag_style
