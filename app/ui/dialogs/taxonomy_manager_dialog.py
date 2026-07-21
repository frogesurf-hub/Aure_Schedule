"""Category and tag management dialog."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.services.taxonomy_service import TaxonomyError
from app.database.connection import DatabaseError
from app.ui.scaling import spx


_TAB_STYLE = """
QTabWidget#taxonomyTabs::pane {
    border: 1px solid #CBB58F;
    border-radius: 7px;
    background-color: #F8EFD9;
    top: -1px;
}
QTabWidget#taxonomyTabs QTabBar::tab {
    min-width: 150px;
    min-height: 24px;
    margin-right: 4px;
    padding: 7px 14px;
    border: 1px solid #CBB58F;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    background-color: #EFE3CC;
    color: #493B2C;
    font-weight: 400;
}
QTabWidget#taxonomyTabs QTabBar::tab:selected {
    background-color: #334A3B;
    border-color: #334A3B;
    color: #F8EFD9;
    font-weight: 600;
}
QTabWidget#taxonomyTabs QTabBar::tab:!selected:hover {
    background-color: #E5D5B8;
    border-color: #A98D66;
}
"""

_CATEGORY_LIST_STYLE = """
QListWidget#categoryTaxonomyList {
    background-color: #F8EFD9;
    border: 1px solid #D2C09E;
    border-radius: 7px;
    outline: none;
    padding: 4px;
}
QListWidget#categoryTaxonomyList::item {
    margin: 3px 5px;
    padding: 7px 10px;
    border: 1px solid transparent;
    border-left: 4px solid #B89A5C;
    border-radius: 4px;
    background-color: #F3E7CF;
    color: #493B2C;
}
QListWidget#categoryTaxonomyList::item:selected {
    background-color: #DDE5D7;
    border-color: #71836F;
    border-left: 4px solid #334A3B;
    color: #26372D;
    font-weight: 600;
}
"""

_TAG_LIST_STYLE = """
QListWidget#tagTaxonomyList {
    background-color: #F1E5CE;
    border: 1px solid #D2C09E;
    border-radius: 7px;
    outline: none;
    padding: 5px;
}
QListWidget#tagTaxonomyList::item {
    margin: 4px 9px;
    padding: 6px 12px;
    border: 1px solid #A98D66;
    border-radius: 12px;
    background-color: #FFF6E3;
    color: #493B2C;
}
QListWidget#tagTaxonomyList::item:selected {
    background-color: #526650;
    border-color: #304435;
    color: #FFF5DE;
    font-weight: 600;
}
"""


def _usage_value(usage, key: str) -> int:
    if isinstance(usage, dict):
        return int(usage.get(key, 0))
    return int(getattr(usage, key, 0))


class _TaxonomyPanel(QWidget):
    changed = Signal()

    def __init__(self, service, kind: str, parent=None):
        super().__init__(parent)
        self._service = service
        self._kind = kind
        self._is_category = kind == "category"
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        explanation = QLabel(
            "分类是任务、目标和周期任务的主要归属；每项最多一个。"
            if self._is_category
            else "标签用于补充属性；任务、目标和周期任务均可拥有多个。"
        )
        explanation.setObjectName("mutedLabel")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)

        self._list = QListWidget()
        self._list.setObjectName(
            "categoryTaxonomyList" if self._is_category else "tagTaxonomyList"
        )
        self._list.setStyleSheet(
            _CATEGORY_LIST_STYLE if self._is_category else _TAG_LIST_STYLE
        )
        self._list.setAlternatingRowColors(True)
        self._list.itemSelectionChanged.connect(self._update_buttons)
        layout.addWidget(self._list, 1)

        buttons = QHBoxLayout()
        self._add_btn = QPushButton("新建分类" if self._is_category else "新建标签")
        self._add_btn.setProperty("buttonStyle", "primary")
        self._add_btn.clicked.connect(self._on_add)
        self._rename_btn = QPushButton("重命名")
        self._rename_btn.clicked.connect(self._on_rename)
        self._delete_btn = QPushButton("删除")
        self._delete_btn.setProperty("buttonStyle", "danger")
        self._delete_btn.clicked.connect(self._on_delete)
        buttons.addWidget(self._add_btn)
        buttons.addWidget(self._rename_btn)
        buttons.addWidget(self._delete_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self._update_buttons()

    def _items(self):
        return (
            self._service.list_categories()
            if self._is_category else self._service.list_tags()
        )

    def refresh(self) -> None:
        selected_id = self._selected_id()
        self._list.clear()
        entries = self._items()
        if not entries:
            empty = QListWidgetItem(
                "暂无分类。" if self._is_category else "暂无标签。"
            )
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self._list.addItem(empty)
        else:
            for entry in entries:
                item = QListWidgetItem(
                    f"分类：{entry.name}" if self._is_category else entry.name
                )
                item.setData(Qt.ItemDataRole.UserRole, int(entry.id))
                item.setData(Qt.ItemDataRole.UserRole + 1, entry.name)
                self._list.addItem(item)
                if entry.id == selected_id:
                    self._list.setCurrentItem(item)
        self._update_buttons()

    def _selected_id(self) -> int | None:
        item = self._list.currentItem()
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return int(value) if value is not None else None

    def _selected_name(self) -> str:
        item = self._list.currentItem()
        if item is None:
            return ""
        value = item.data(Qt.ItemDataRole.UserRole + 1)
        return str(value) if value is not None else item.text()

    def _update_buttons(self) -> None:
        enabled = self._selected_id() is not None
        self._rename_btn.setEnabled(enabled)
        self._delete_btn.setEnabled(enabled)

    def _prompt_name(self, title: str, value: str = "") -> str | None:
        name, accepted = QInputDialog.getText(
            self, title, "名称", text=value
        )
        return name if accepted else None

    def _run_change(self, operation, *args) -> bool:
        try:
            operation(*args)
        except (TaxonomyError, DatabaseError) as exc:
            QMessageBox.warning(self, "操作失败", str(exc))
            return False
        self.refresh()
        self.changed.emit()
        return True

    def _on_add(self) -> None:
        label = "分类" if self._is_category else "标签"
        name = self._prompt_name(f"新建{label}")
        if name is None:
            return
        operation = (
            self._service.create_category
            if self._is_category else self._service.create_tag
        )
        self._run_change(operation, name)

    def _on_rename(self) -> None:
        entry_id = self._selected_id()
        if entry_id is None:
            return
        label = "分类" if self._is_category else "标签"
        name = self._prompt_name(f"重命名{label}", self._selected_name())
        if name is None:
            return
        operation = (
            self._service.rename_category
            if self._is_category else self._service.rename_tag
        )
        self._run_change(operation, entry_id, name)

    def _on_delete(self) -> None:
        entry_id = self._selected_id()
        if entry_id is None:
            return
        name = self._selected_name()
        try:
            usage = (
                self._service.category_usage(entry_id)
                if self._is_category else self._service.tag_usage(entry_id)
            )
        except (TaxonomyError, DatabaseError) as exc:
            QMessageBox.warning(self, "加载失败", str(exc))
            return

        tasks = _usage_value(usage, "tasks")
        goals = _usage_value(usage, "goals")
        rules = _usage_value(usage, "recurrence_rules")
        if self._is_category:
            message = (
                f"分类“{name}”正在被 {tasks} 个任务、{goals} 个目标和 "
                f"{rules} 个周期规则使用。\n\n"
                "删除分类后，这些内容将转为“未分类”，内容本身不会被删除。"
                "是否继续？"
            )
            operation = self._service.delete_category
            title = "删除分类"
        else:
            total = tasks + goals + rules
            message = (
                f"标签“{name}”正在被 {tasks} 个任务、{goals} 个目标和 "
                f"{rules} 个周期规则使用（共 {total} 个内容）。\n\n"
                "删除后只会解除标签关联，不会删除这些任务、目标或周期规则。"
                "是否继续？"
            )
            operation = self._service.delete_tag
            title = "删除标签"

        answer = QMessageBox.question(
            self,
            title,
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._run_change(operation, entry_id)


class TaxonomyManagerDialog(QDialog):
    taxonomy_changed = Signal()

    def __init__(self, service, parent: QWidget | None = None):
        super().__init__(parent)
        self._service = service
        self.setWindowTitle("分类与标签管理")
        self.setModal(True)
        self.setMinimumSize(spx(620), spx(440))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        title = QLabel("分类与标签管理")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        tabs = QTabWidget()
        tabs.setObjectName("taxonomyTabs")
        tabs.setStyleSheet(_TAB_STYLE)
        tabs.tabBar().setExpanding(True)
        tabs.tabBar().setUsesScrollButtons(False)
        self._tabs = tabs
        self._categories = _TaxonomyPanel(service, "category")
        self._tags = _TaxonomyPanel(service, "tag")
        self._categories.changed.connect(self.taxonomy_changed.emit)
        self._tags.changed.connect(self.taxonomy_changed.emit)
        tabs.addTab(self._categories, "分类（单选）")
        tabs.addTab(self._tags, "标签（可多选）")
        layout.addWidget(tabs, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)
