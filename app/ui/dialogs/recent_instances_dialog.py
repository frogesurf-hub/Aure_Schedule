"""按需查看某条周期规则的“近期实例”（v0.6 展示优化）。

不默认铺开全年实例：默认只显示有限的近期范围，用户可切换范围。
每条实例可编辑本次、跳过本次或前往日历。
"""
from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.recurrence import RecurrenceRule, recurrence_summary
from app.models.task import TASK_VIEW_STATUS_LABELS, Task
from app.services.recurring_task_service import RecurringTaskService
from app.services.task_service import TaskService, TaskServiceError
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import spx
from app.utils.dates import clamp_day

_COLUMNS = ("发生日期", "计划", "截止", "状态", "标记")

# 范围键 -> (标签, 计算 (start, end) 的函数)
_RANGES = ("recent", "month", "history", "future")
_RANGE_LABELS = {
    "recent": "最近",
    "month": "本月",
    "history": "历史",
    "future": "未来",
}


def _range_bounds(key: str, today: date, rule: RecurrenceRule) -> tuple[date, date]:
    if key == "month":
        first = today.replace(day=1)
        return first, clamp_day(today.year, today.month, 31)
    if key == "history":
        return min(rule.start_date, today - timedelta(days=365)), today
    if key == "future":
        return today, today + timedelta(days=30)
    # recent（默认）：过去 7 天 ~ 未来 14 天
    return today - timedelta(days=7), today + timedelta(days=14)


def _flags_text(task: Task) -> str:
    marks = []
    if task.is_recurrence_override:
        marks.append("单独编辑")
    if task.has_been_delayed:
        marks.append(f"延期{task.delay_count}")
    return " · ".join(marks) if marks else "—"


class RecentInstancesDialog(QDialog):
    """某规则的近期实例列表，支持切换范围与逐条操作。"""

    go_to_calendar = Signal(object)   # date
    instances_changed = Signal()

    def __init__(
        self,
        task_service: TaskService,
        recurring_service: RecurringTaskService,
        rule: RecurrenceRule,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._service = task_service
        self._recurring = recurring_service
        self._rule = rule
        self._rows: list[Task] = []
        self.setWindowTitle(f"近期实例 · {rule.title}")
        self.setModal(True)
        self.setMinimumSize(spx(560), spx(400))
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        summary = QLabel(f"↻ {recurrence_summary(self._rule)}")
        summary.setObjectName("recurrenceTag")
        header.addWidget(summary)
        header.addStretch(1)
        header.addWidget(QLabel("范围"))
        self._range_combo = QComboBox()
        for key in _RANGES:
            self._range_combo.addItem(_RANGE_LABELS[key], key)
        self._range_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        header.addWidget(self._range_combo)
        layout.addLayout(header)

        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self._table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self._table.itemSelectionChanged.connect(self._update_buttons)
        self._table.doubleClicked.connect(lambda _i: self._on_edit())
        layout.addWidget(self._table, 1)

        self._empty_label = QLabel("该范围内暂无实例。")
        self._empty_label.setObjectName("emptyLabel")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty_label)

        actions = QHBoxLayout()
        actions.setSpacing(7)
        self._edit_btn = QPushButton("编辑本次")
        self._edit_btn.clicked.connect(self._on_edit)
        self._skip_btn = QPushButton("跳过本次")
        self._skip_btn.clicked.connect(self._on_skip)
        self._calendar_btn = QPushButton("前往日历")
        self._calendar_btn.clicked.connect(self._on_go_calendar)
        actions.addWidget(self._edit_btn)
        actions.addWidget(self._skip_btn)
        actions.addWidget(self._calendar_btn)
        actions.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        actions.addWidget(close_btn)
        layout.addLayout(actions)

    # ---------- 数据 ----------

    def refresh(self) -> None:
        today = self._service.current_time().date()
        start, end = _range_bounds(
            self._range_combo.currentData(), today, self._rule
        )
        now = self._service.current_time()
        self._rows = [
            task for task in self._recurring.list_instances(self._rule.id)
            if task.recurrence_occurrence_date is not None
            and start <= task.recurrence_occurrence_date <= end
        ]
        self._table.setRowCount(len(self._rows))
        for row, task in enumerate(self._rows):
            plan = (
                f"{task.planned_time:%H:%M}" if task.planned_time else "未定时"
            )
            due = task.due_date.isoformat()
            if task.due_time is not None:
                due += f" {task.due_time:%H:%M}"
            values = (
                task.recurrence_occurrence_date.isoformat(),
                plan,
                due,
                TASK_VIEW_STATUS_LABELS[task.view_status(now)],
                _flags_text(task),
            )
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setFlags(
                    Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                )
                self._table.setItem(row, col, item)
        has_rows = bool(self._rows)
        self._table.setVisible(has_rows)
        self._empty_label.setVisible(not has_rows)
        self._table.clearSelection()
        self._update_buttons()

    def _selected(self) -> Task | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        index = rows[0].row()
        return self._rows[index] if 0 <= index < len(self._rows) else None

    def _update_buttons(self) -> None:
        task = self._selected()
        self._edit_btn.setEnabled(task is not None)
        self._calendar_btn.setEnabled(task is not None)
        # 跳过本次只对未完成实例可用
        self._skip_btn.setEnabled(task is not None and not task.is_completed)

    # ---------- 操作 ----------

    def _on_edit(self) -> None:
        task = self._selected()
        if task is None:
            return
        dialog = TaskDialog(
            self._service, task=task, parent=self,
            recurring_service=self._recurring,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()
            self.instances_changed.emit()

    def _on_skip(self) -> None:
        task = self._selected()
        if task is None or task.is_completed:
            return
        box = QMessageBox(self)
        box.setWindowTitle("跳过本次")
        box.setText(
            "这是一条周期任务的单次实例。\n"
            "跳过将删除本次，不影响周期规则和其他日期。"
        )
        skip_btn = box.addButton("跳过本次", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not skip_btn:
            return
        try:
            self._recurring.skip_occurrence(task)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "操作失败", str(exc))
        self.refresh()
        self.instances_changed.emit()

    def _on_go_calendar(self) -> None:
        task = self._selected()
        if task is None:
            return
        self.go_to_calendar.emit(task.planned_date or task.due_date)
        self.accept()
