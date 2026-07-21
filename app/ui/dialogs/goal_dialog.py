"""目标创建 / 编辑对话框。"""
from __future__ import annotations

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import GOAL_TYPE_LABELS, Goal, GoalType
from app.services.goal_service import (
    GoalService,
    GoalServiceError,
    GoalValidationError,
)
from app.services.taxonomy_service import TaxonomyError
from app.ui.scaling import spx
from app.ui.widgets.taxonomy_controls import (
    TagListWidget,
    configure_category_combo,
)


class GoalDialog(QDialog):
    def __init__(
        self,
        service: GoalService,
        goal: Goal | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._goal = goal
        self._original_category_id = getattr(goal, "category_id", None)
        self._original_tag_ids = tuple(getattr(goal, "tag_ids", ()) or ())
        self._taxonomy_available = False
        self._tag_items: dict[int, QListWidgetItem] = {}
        self.setWindowTitle("编辑目标" if goal else "新建目标")
        self.setModal(True)
        self.setMinimumWidth(spx(500))
        self._build_ui()
        self._load_taxonomy_options()
        if goal is not None:
            self._load_goal(goal)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        form = QFormLayout()
        form.setSpacing(12)

        self._title_edit = QLineEdit()
        self._title_edit.setMaxLength(200)
        self._title_edit.setPlaceholderText("输入目标标题（必填）")
        form.addRow("目标标题", self._title_edit)

        self._description_edit = QTextEdit()
        self._description_edit.setPlaceholderText("目标描述（可选）")
        self._description_edit.setFixedHeight(spx(80))
        form.addRow("描述", self._description_edit)

        self._type_combo = QComboBox()
        for goal_type in GoalType:
            self._type_combo.addItem(GOAL_TYPE_LABELS[goal_type], goal_type.value)
        form.addRow("目标类型", self._type_combo)

        self._category_combo = QComboBox()
        self._category_combo.setObjectName("goalCategoryCombo")
        configure_category_combo(self._category_combo)
        self._category_combo.addItem("未分类", None)
        form.addRow("主分类（单选）", self._category_combo)

        self._tag_list = TagListWidget()
        self._tag_list.setObjectName("goalTagList")
        self._tag_list.setMinimumHeight(spx(96))
        self._tag_list.setToolTip("可勾选多个标签；标签可在设置中统一管理。")
        form.addRow("标签（可多选）", self._tag_list)

        self._taxonomy_status = QLabel()
        self._taxonomy_status.setObjectName("faintLabel")
        self._taxonomy_status.setWordWrap(True)
        self._taxonomy_status.hide()
        form.addRow("", self._taxonomy_status)
        self._start_edit = QDateEdit()
        self._start_edit.setCalendarPopup(True)
        self._start_edit.setDisplayFormat("yyyy-MM-dd")
        self._start_edit.setDate(QDate.currentDate())
        form.addRow("开始日期", self._start_edit)

        self._end_edit = QDateEdit()
        self._end_edit.setCalendarPopup(True)
        self._end_edit.setDisplayFormat("yyyy-MM-dd")
        self._end_edit.setDate(QDate.currentDate().addMonths(1))
        form.addRow("结束日期", self._end_edit)

        self._progress_spin = QSpinBox()
        self._progress_spin.setRange(0, 100)
        self._progress_spin.setSuffix(" %")
        self._progress_spin.setToolTip("进度达到 100% 也不会自动标记完成")
        form.addRow("当前进度", self._progress_spin)

        self._note_edit = QTextEdit()
        self._note_edit.setPlaceholderText("完成备注（可选）")
        self._note_edit.setFixedHeight(spx(70))
        form.addRow("完成备注", self._note_edit)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setProperty("buttonStyle", "primary")
        save.setDefault(True)
        save.clicked.connect(self._on_save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)


    def _load_taxonomy_options(self) -> None:
        self._taxonomy_available = False
        self._category_combo.setEnabled(True)
        self._tag_list.setEnabled(True)
        self._category_combo.clear()
        self._category_combo.addItem("未分类", None)
        self._tag_list.clear()
        self._tag_items.clear()
        self._taxonomy_status.clear()
        self._taxonomy_status.hide()

        taxonomy = getattr(self._service, "taxonomy", None)
        if taxonomy is None:
            self._show_taxonomy_status("分类与标签功能当前不可用。")
            self._category_combo.setEnabled(False)
            self._tag_list.setEnabled(False)
            return
        try:
            categories = taxonomy.list_categories()
            tags = taxonomy.list_tags()
        except (TaxonomyError, DatabaseError) as exc:
            self._show_taxonomy_status(f"分类与标签加载失败：{exc}")
            self._category_combo.setEnabled(False)
            self._tag_list.setEnabled(False)
            return

        self._taxonomy_available = True
        for category in categories:
            self._category_combo.addItem(category.name, category.id)
        for tag in tags:
            item = QListWidgetItem(tag.name)
            item.setData(Qt.ItemDataRole.UserRole, tag.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self._tag_list.addItem(item)
            self._tag_items[tag.id] = item
        if not tags:
            self._show_taxonomy_status("暂无可选标签，可在设置中创建。")

    def refresh_taxonomy(self) -> None:
        """Reload choices and clear assignments that were deleted."""
        selected_category = self.selected_category_id()
        selected_tags = self.selected_tag_ids()
        self._original_category_id = selected_category
        self._original_tag_ids = selected_tags
        self._load_taxonomy_options()
        if not self._taxonomy_available:
            return
        category_index = self._category_combo.findData(selected_category)
        self._category_combo.setCurrentIndex(
            category_index if category_index >= 0 else 0
        )
        for tag_id in selected_tags:
            item = self._tag_items.get(tag_id)
            if item is not None:
                item.setCheckState(Qt.CheckState.Checked)
        self._original_category_id = self.selected_category_id()
        self._original_tag_ids = self.selected_tag_ids()
    def _show_taxonomy_status(self, text: str) -> None:
        self._taxonomy_status.setText(text)
        self._taxonomy_status.show()

    def selected_category_id(self) -> int | None:
        """Return the selected category without losing data on load failure."""
        if not self._taxonomy_available:
            return self._original_category_id
        value = self._category_combo.currentData()
        return None if value is None else int(value)

    def selected_tag_ids(self) -> tuple[int, ...]:
        """Return checked tag IDs in their visible order."""
        if not self._taxonomy_available:
            return self._original_tag_ids
        return tuple(
            int(self._tag_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self._tag_list.count())
            if self._tag_list.item(index).checkState()
            == Qt.CheckState.Checked
        )

    def _restore_taxonomy_selection(self, goal: Goal) -> None:
        if not self._taxonomy_available:
            return
        category_id = getattr(goal, "category_id", None)
        category_index = self._category_combo.findData(category_id)
        self._category_combo.setCurrentIndex(
            category_index if category_index >= 0 else 0
        )
        for tag_id in getattr(goal, "tag_ids", ()) or ():
            item = self._tag_items.get(tag_id)
            if item is not None:
                item.setCheckState(Qt.CheckState.Checked)
    def _load_goal(self, goal: Goal) -> None:
        self._title_edit.setText(goal.title)
        self._description_edit.setPlainText(goal.description)
        type_index = self._type_combo.findData(goal.goal_type.value)
        if type_index >= 0:
            self._type_combo.setCurrentIndex(type_index)
        self._start_edit.setDate(
            QDate(goal.start_date.year, goal.start_date.month, goal.start_date.day)
        )
        self._end_edit.setDate(
            QDate(goal.end_date.year, goal.end_date.month, goal.end_date.day)
        )
        self._progress_spin.setValue(goal.progress)
        self._note_edit.setPlainText(goal.completion_note)
        self._restore_taxonomy_selection(goal)

    def _on_save(self) -> None:
        values = {
            "title": self._title_edit.text(),
            "description": self._description_edit.toPlainText(),
            "goal_type": self._type_combo.currentData(),
            "start_date": self._start_edit.date().toPython(),
            "end_date": self._end_edit.date().toPython(),
            "progress": self._progress_spin.value(),
            "completion_note": self._note_edit.toPlainText(),
            "category_id": self.selected_category_id(),
            "tag_ids": self.selected_tag_ids(),
        }
        try:
            if self._goal is None:
                self._service.create_goal(**values)
            else:
                self._service.update_goal(self._goal.id, **values)
        except GoalValidationError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        except (GoalServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.accept()