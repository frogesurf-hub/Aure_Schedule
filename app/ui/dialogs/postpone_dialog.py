"""任务延期确认对话框。"""
from __future__ import annotations

from datetime import timedelta

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.task import Task
from app.services.task_service import TaskService, TaskServiceError
from app.ui.scaling import spx


class PostponeDialog(QDialog):
    def __init__(
        self,
        service: TaskService,
        task: Task,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._task = task
        self.setWindowTitle("延期任务")
        self.setModal(True)
        self.setMinimumWidth(spx(420))
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        heading = QLabel(f"延期「{self._task.title}」")
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)

        form = QFormLayout()
        current_time = (
            self._task.due_time.strftime("%H:%M")
            if self._task.due_time else "未指定（当日 23:59:59 截止）"
        )
        form.addRow("当前截止日期", QLabel(self._task.due_date.isoformat()))
        form.addRow("当前截止时间", QLabel(current_time))
        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        minimum = self._task.due_date + timedelta(days=1)
        minimum_qdate = QDate(minimum.year, minimum.month, minimum.day)
        self._date_edit.setMinimumDate(minimum_qdate)
        self._date_edit.setDate(minimum_qdate)
        form.addRow("延期至", self._date_edit)
        layout.addLayout(form)

        note = QLabel("延期只修改日期并保留当前截止时间；确认后会记录延期历史。")
        note.setObjectName("mutedLabel")
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        confirm = QPushButton("确认延期")
        confirm.setProperty("buttonStyle", "primary")
        confirm.setDefault(True)
        confirm.clicked.connect(self._on_confirm)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        layout.addLayout(buttons)

    def _on_confirm(self) -> None:
        new_date = self._date_edit.date().toPython()
        try:
            self._service.postpone_task(self._task.id, new_date)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "无法延期", str(exc))
            return
        self.accept()