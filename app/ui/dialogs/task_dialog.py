"""任务新建 / 编辑对话框；编辑时展示只读历史信息。"""
from __future__ import annotations

from PySide6.QtCore import QDate, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.task import IMPORTANCE_LABELS, Task
from app.services.task_service import (
    TaskService,
    TaskServiceError,
    TaskValidationError,
)
from app.ui.widgets.time_edit import OptionalTimeEdit


class TaskDialog(QDialog):
    """task 为 None 时新建，否则编辑。"""

    def __init__(
        self,
        service: TaskService,
        task: Task | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._task = task
        self.setWindowTitle("编辑任务" if task else "新建任务")
        self.setModal(True)
        self.setMinimumWidth(500)
        self._build_ui()
        if task is not None:
            self._load_task(task)
            self._load_history(task)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        form = QFormLayout()
        form.setSpacing(12)
        self._title_edit = QLineEdit()
        self._title_edit.setMaxLength(200)
        self._title_edit.setPlaceholderText("输入任务标题（必填）")
        form.addRow("标题", self._title_edit)

        self._desc_edit = QTextEdit()
        self._desc_edit.setPlaceholderText("任务描述（可选）")
        self._desc_edit.setFixedHeight(88)
        form.addRow("描述", self._desc_edit)

        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        self._date_edit.setDate(QDate.currentDate())
        form.addRow("截止日期", self._date_edit)

        time_row = QHBoxLayout()
        self._time_check = QCheckBox("指定具体时间")
        self._time_edit = OptionalTimeEdit()
        self._time_edit.setTime(QTime(9, 0))
        self._time_edit.setEnabled(False)
        self._time_check.toggled.connect(self._time_edit.setEnabled)
        time_row.addWidget(self._time_check)
        time_row.addWidget(self._time_edit)
        time_row.addStretch(1)
        form.addRow("截止时间", time_row)

        self._importance_combo = QComboBox()
        for value in sorted(IMPORTANCE_LABELS):
            self._importance_combo.addItem(
                f"{value} · {IMPORTANCE_LABELS[value]}", value
            )
        self._importance_combo.setCurrentIndex(2)
        form.addRow("重要程度", self._importance_combo)
        layout.addLayout(form)

        self._history_group = QGroupBox("历史信息")
        history_form = QFormLayout(self._history_group)
        self._original_date = QLabel("—")
        self._original_time = QLabel("—")
        self._current_date = QLabel("—")
        self._current_time = QLabel("—")
        self._delay_count = QLabel("0")
        self._history_text = QTextEdit()
        self._history_text.setReadOnly(True)
        self._history_text.setFixedHeight(92)
        history_form.addRow("原始截止日期", self._original_date)
        history_form.addRow("原始截止时间", self._original_time)
        history_form.addRow("当前截止日期", self._current_date)
        history_form.addRow("当前截止时间", self._current_time)
        history_form.addRow("延期次数", self._delay_count)
        history_form.addRow("延期历史", self._history_text)
        self._history_group.setVisible(self._task is not None)
        layout.addWidget(self._history_group)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存")
        save_btn.setProperty("buttonStyle", "primary")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(save_btn)
        layout.addLayout(buttons)

    def _load_task(self, task: Task) -> None:
        self._title_edit.setText(task.title)
        self._desc_edit.setPlainText(task.description)
        self._date_edit.setDate(
            QDate(task.due_date.year, task.due_date.month, task.due_date.day)
        )
        if task.due_time is not None:
            self._time_check.setChecked(True)
            self._time_edit.setTime(QTime(task.due_time.hour, task.due_time.minute))
        index = self._importance_combo.findData(task.importance)
        if index >= 0:
            self._importance_combo.setCurrentIndex(index)

    def _load_history(self, task: Task) -> None:
        self._original_date.setText(
            task.original_due_date.isoformat() if task.original_due_date else "—"
        )
        self._original_time.setText(
            task.original_due_time.strftime("%H:%M")
            if task.original_due_time else "—"
        )
        self._current_date.setText(task.due_date.isoformat())
        self._current_time.setText(
            task.due_time.strftime("%H:%M") if task.due_time else "—"
        )
        self._delay_count.setText(str(task.delay_count))
        history = self._service.get_delay_history(task.id)
        if not history:
            self._history_text.setPlainText("暂无延期记录")
            return
        lines = []
        for item in history:
            old_time = f" {item.old_due_time.strftime('%H:%M')}" if item.old_due_time else ""
            new_time = f" {item.new_due_time.strftime('%H:%M')}" if item.new_due_time else ""
            lines.append(
                f"{item.old_due_date}{old_time} → {item.new_due_date}{new_time}"
                f"  ·  {item.delayed_at:%Y-%m-%d %H:%M}"
            )
        self._history_text.setPlainText("\n".join(lines))

    def _on_save(self) -> None:
        title = self._title_edit.text()
        description = self._desc_edit.toPlainText()
        due_date = self._date_edit.date().toPython()
        due_time = (
            self._time_edit.time().toPython()
            if self._time_check.isChecked() else None
        )
        importance = self._importance_combo.currentData()
        try:
            if self._task is None:
                self._service.create_task(
                    title=title,
                    due_date=due_date,
                    description=description,
                    due_time=due_time,
                    importance=importance,
                )
            else:
                self._service.update_task(
                    self._task.id,
                    title=title,
                    due_date=due_date,
                    description=description,
                    due_time=due_time,
                    importance=importance,
                )
        except TaskValidationError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.accept()