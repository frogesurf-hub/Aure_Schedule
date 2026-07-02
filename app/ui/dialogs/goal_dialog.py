"""目标创建 / 编辑对话框。"""
from __future__ import annotations

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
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
from app.ui.scaling import spx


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
        self.setWindowTitle("编辑目标" if goal else "新建目标")
        self.setModal(True)
        self.setMinimumWidth(spx(500))
        self._build_ui()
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

    def _on_save(self) -> None:
        values = {
            "title": self._title_edit.text(),
            "description": self._description_edit.toPlainText(),
            "goal_type": self._type_combo.currentData(),
            "start_date": self._start_edit.date().toPython(),
            "end_date": self._end_edit.date().toPython(),
            "progress": self._progress_spin.value(),
            "completion_note": self._note_edit.toPlainText(),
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