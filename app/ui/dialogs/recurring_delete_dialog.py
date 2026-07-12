"""周期规则永久删除预览与强确认对话框。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.models.recurrence import (
    RECURRENCE_STATUS_LABELS,
    RECURRENCE_TYPE_LABELS,
)
from app.services.recurring_task_service import RecurringDeletePreview
from app.ui.scaling import spx


class RecurringDeleteDialog(QDialog):
    """只负责展示影响与取得明确确认，不直接修改数据。"""

    LARGE_DELETE_THRESHOLD = 30

    def __init__(
        self,
        preview: RecurringDeletePreview,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.preview = preview
        self.setWindowTitle("永久删除周期任务")
        self.setModal(True)
        self.setMinimumWidth(spx(560))
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(spx(24), spx(22), spx(24), spx(20))
        layout.setSpacing(spx(14))

        title = QLabel("永久删除周期任务")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)

        warning = QLabel(
            "永久删除后，这条周期规则及其全部历史与未来实例都会被删除。\n"
            "如果你只是想停止继续生成任务并保留历史，请取消并使用“归档”。"
        )
        warning.setWordWrap(True)
        warning.setObjectName("warningText")
        layout.addWidget(warning)

        summary = QFrame()
        summary.setObjectName("cardFrame")
        form = QFormLayout(summary)
        form.setContentsMargins(spx(16), spx(14), spx(16), spx(14))
        form.setHorizontalSpacing(spx(18))
        form.setVerticalSpacing(spx(7))

        end = (
            self.preview.end_date.isoformat()
            if self.preview.end_date is not None
            else "无结束日期"
        )
        rows = (
            ("规则标题", self.preview.title),
            (
                "重复类型",
                RECURRENCE_TYPE_LABELS[self.preview.recurrence_type],
            ),
            ("当前状态", RECURRENCE_STATUS_LABELS[self.preview.status]),
            (
                "起止日期",
                f"{self.preview.start_date.isoformat()} ～ {end}",
            ),
            ("已生成实例", str(self.preview.total_instances)),
            ("已完成 / 未完成", (
                f"{self.preview.completed_instances} / "
                f"{self.preview.incomplete_instances}"
            )),
            ("当前逾期实例", str(self.preview.overdue_instances)),
            ("已延期实例", str(self.preview.delayed_instances)),
            ("单次 override 实例", str(self.preview.override_instances)),
            ("skip exception", str(self.preview.skip_exceptions)),
            ("关联目标", str(self.preview.linked_goals)),
            ("涉及依赖的实例", str(self.preview.dependency_instances)),
            ("涉及复盘的实例", str(self.preview.reflection_instances)),
        )
        for label, value in rows:
            value_label = QLabel(value)
            value_label.setWordWrap(True)
            form.addRow(f"{label}：", value_label)
        layout.addWidget(summary)

        backup_note = QLabel("删除前程序会先创建一份安全备份。")
        backup_note.setWordWrap(True)
        backup_note.setObjectName("faintLabel")
        layout.addWidget(backup_note)

        self._confirmation_box = QCheckBox(
            "我确认删除周期规则及其全部实例"
        )
        self._confirmation_box.setObjectName("largeDeleteConfirmation")
        self._confirmation_box.setVisible(
            self.preview.total_instances >= self.LARGE_DELETE_THRESHOLD
        )
        self._confirmation_box.toggled.connect(
            self._update_delete_enabled
        )
        layout.addWidget(self._confirmation_box)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setDefault(True)
        self._cancel_btn.setAutoDefault(True)
        self._cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self._cancel_btn)

        self._delete_btn = QPushButton("创建备份并永久删除")
        self._delete_btn.setObjectName("permanentDeleteConfirmButton")
        self._delete_btn.setProperty("buttonStyle", "danger")
        self._delete_btn.setDefault(False)
        self._delete_btn.setAutoDefault(False)
        self._delete_btn.clicked.connect(self.accept)
        buttons.addWidget(self._delete_btn)
        layout.addLayout(buttons)

        self._update_delete_enabled()
        self._cancel_btn.setFocus(Qt.FocusReason.OtherFocusReason)

    def _update_delete_enabled(self) -> None:
        needs_second_confirmation = (
            self.preview.total_instances >= self.LARGE_DELETE_THRESHOLD
        )
        self._delete_btn.setEnabled(
            not needs_second_confirmation
            or self._confirmation_box.isChecked()
        )

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)

