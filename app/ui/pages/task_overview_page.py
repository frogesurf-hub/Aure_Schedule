"""任务总览页：v0.1 管理能力加延期、逾期派生状态与筛选。"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import GOAL_STATUS_LABELS, GOAL_TYPE_LABELS, Goal
from app.models.task import (
    DEFAULT_SORT_DESCENDING,
    Task,
    TaskSortKey,
    TaskViewStatus,
    importance_label,
    importance_stars,
)
from app.services.task_service import TaskService, TaskServiceError
from app.ui.dialogs.postpone_dialog import PostponeDialog
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.theme import COLOR_ACCENT_SOFT, COLOR_TEXT_COMPLETED, COLOR_TEXT_MUTED

_COLUMNS = (
    "状态", "标题", "关联目标", "描述", "截止日期", "截止时间",
    "延期", "重要程度", "创建时间", "最后修改",
)
_DESC_SUMMARY_LEN = 24
_COLOR_DELAYED = "#929CDC"
_COLOR_OVERDUE = "#D08A97"
_COLOR_OVERDUE_BG = QColor(88, 31, 44, 72)


def _summarize(description: str) -> str:
    text = description.strip()
    if not text:
        return "—"
    first_line = text.splitlines()[0]
    if len(first_line) > _DESC_SUMMARY_LEN or "\n" in text:
        return first_line[:_DESC_SUMMARY_LEN] + "…"
    return first_line


def _goal_summary(goals: list[Goal]) -> str:
    if not goals:
        return "—"
    if len(goals) == 1:
        return goals[0].title
    return f"{goals[0].title} +{len(goals) - 1}"


def _goal_tooltip(goals: list[Goal]) -> str:
    return "\n".join(
        f"{GOAL_TYPE_LABELS[goal.goal_type]} · {goal.title} · "
        f"{GOAL_STATUS_LABELS[goal.status]} · {goal.progress}%"
        for goal in goals
    )


class TaskOverviewPage(QWidget):
    def __init__(self, service: TaskService, parent: QWidget | None = None):
        super().__init__(parent)
        self._service = service
        self._row_tasks: list[Task] = []
        self._task_goals: dict[int, list[Goal]] = {}
        self._display_now = service.current_time()
        self._descending = DEFAULT_SORT_DESCENDING[TaskSortKey.DUE_DATE]
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("任务总览")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        new_btn = QPushButton("新建任务")
        new_btn.setProperty("buttonStyle", "primary")
        new_btn.clicked.connect(self._on_create)
        header.addWidget(new_btn)
        layout.addLayout(header)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(7)
        toolbar.addWidget(QLabel("状态"))
        self._status_combo = QComboBox()
        self._status_combo.addItem("全部", TaskViewStatus.ALL.value)
        self._status_combo.addItem("未完成", TaskViewStatus.INCOMPLETE.value)
        self._status_combo.addItem("已延期", TaskViewStatus.DELAYED.value)
        self._status_combo.addItem("已逾期", TaskViewStatus.OVERDUE.value)
        self._status_combo.addItem("已完成", TaskViewStatus.COMPLETED.value)
        self._status_combo.currentIndexChanged.connect(
            lambda _index: self.refresh()
        )
        toolbar.addWidget(self._status_combo)

        toolbar.addSpacing(5)
        toolbar.addWidget(QLabel("排序"))
        self._sort_combo = QComboBox()
        self._sort_combo.addItem("按截止日期", TaskSortKey.DUE_DATE.value)
        self._sort_combo.addItem("按重要程度", TaskSortKey.IMPORTANCE.value)
        self._sort_combo.addItem("按创建时间", TaskSortKey.CREATED_AT.value)
        self._sort_combo.currentIndexChanged.connect(self._on_sort_key_changed)
        toolbar.addWidget(self._sort_combo)

        self._direction_btn = QPushButton()
        self._direction_btn.setToolTip("切换升序 / 降序")
        self._direction_btn.clicked.connect(self._on_direction_toggled)
        self._update_direction_button()
        toolbar.addWidget(self._direction_btn)

        self._count_label = QLabel()
        self._count_label.setObjectName("faintLabel")
        toolbar.addWidget(self._count_label)
        toolbar.addStretch(1)

        self._edit_btn = QPushButton("编辑")
        self._edit_btn.clicked.connect(self._on_edit)
        self._complete_btn = QPushButton("标记完成")
        self._complete_btn.clicked.connect(self._on_complete)
        self._reopen_btn = QPushButton("标记未完成")
        self._reopen_btn.clicked.connect(self._on_reopen)
        self._postpone_btn = QPushButton("延期至……")
        self._postpone_btn.clicked.connect(self._on_postpone)
        self._delete_btn = QPushButton("删除")
        self._delete_btn.setProperty("buttonStyle", "danger")
        self._delete_btn.clicked.connect(self._on_delete)
        for button in (
            self._edit_btn, self._complete_btn, self._reopen_btn,
            self._postpone_btn, self._delete_btn,
        ):
            button.setEnabled(False)
            toolbar.addWidget(button)
        layout.addLayout(toolbar)

        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.verticalHeader().setDefaultSectionSize(38)
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._table.itemSelectionChanged.connect(self._update_buttons)
        self._table.doubleClicked.connect(lambda _index: self._on_edit())

        empty_widget = QWidget()
        empty_layout = QVBoxLayout(empty_widget)
        empty_label = QLabel("当前筛选下暂无任务。")
        empty_label.setObjectName("emptyLabel")
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch(1)
        empty_layout.addWidget(empty_label)
        empty_layout.addStretch(1)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._table)
        self._stack.addWidget(empty_widget)
        layout.addWidget(self._stack, 1)

    def _current_status(self) -> TaskViewStatus:
        return TaskViewStatus(self._status_combo.currentData())

    def _current_sort(self) -> TaskSortKey:
        return TaskSortKey(self._sort_combo.currentData())

    def _on_sort_key_changed(self) -> None:
        self._descending = DEFAULT_SORT_DESCENDING[self._current_sort()]
        self._update_direction_button()
        self.refresh()

    def _on_direction_toggled(self) -> None:
        self._descending = not self._descending
        self._update_direction_button()
        self.refresh()

    def _update_direction_button(self) -> None:
        self._direction_btn.setText("↓ 降序" if self._descending else "↑ 升序")

    def refresh(self) -> None:
        now = self._service.current_time()
        try:
            tasks = self._service.list_tasks(
                status=self._current_status(),
                sort=self._current_sort(),
                descending=self._descending,
                now=now,
            )
        except (TaskServiceError, DatabaseError, ValueError) as exc:
            QMessageBox.warning(self, "加载失败", str(exc))
            return
        self._display_now = now
        self._row_tasks = tasks
        self._table.clearSelection()
        self._task_goals = self._service.get_linked_goals_for_tasks(
            task.id for task in tasks
        )
        self._table.setRowCount(len(tasks))
        for row, task in enumerate(tasks):
            self._fill_row(row, task, now)
        self._count_label.setText(f"共 {len(tasks)} 项")
        self._stack.setCurrentIndex(0 if tasks else 1)
        self._update_buttons()

    def _fill_row(self, row: int, task: Task, now: datetime) -> None:
        view_status = task.view_status(now)
        status_text = {
            TaskViewStatus.INCOMPLETE: "○ 未完成",
            TaskViewStatus.DELAYED: "↷ 已延期",
            TaskViewStatus.OVERDUE: "! 已逾期",
            TaskViewStatus.COMPLETED: "✓ 已完成",
        }[view_status]
        delay_text = (
            f"已延期 · {task.delay_count} 次"
            if task.has_been_delayed else "未延期"
        )
        values = (
            status_text,
            task.title,
            _goal_summary(self._task_goals.get(task.id, [])),
            _summarize(task.description),
            task.due_date.isoformat(),
            task.due_time.strftime("%H:%M") if task.due_time else "—",
            delay_text,
            f"{importance_stars(task.importance)} {importance_label(task.importance)}",
            task.created_at.strftime("%Y-%m-%d %H:%M"),
            task.updated_at.strftime("%Y-%m-%d %H:%M"),
        )
        for col, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            if col == 2:
                item.setToolTip(_goal_tooltip(self._task_goals.get(task.id, [])))
            if view_status is TaskViewStatus.COMPLETED:
                item.setForeground(QColor(COLOR_TEXT_COMPLETED))
                if col == 1:
                    font = item.font()
                    font.setStrikeOut(True)
                    item.setFont(font)
            elif view_status is TaskViewStatus.OVERDUE:
                item.setBackground(_COLOR_OVERDUE_BG)
                color = _COLOR_OVERDUE if col in (0, 4, 5) else "#D6B8C0"
                item.setForeground(QColor(color))
            elif view_status is TaskViewStatus.DELAYED:
                if col in (0, 6):
                    item.setForeground(QColor(_COLOR_DELAYED))
                elif col in (2, 3, 8, 9):
                    item.setForeground(QColor(COLOR_TEXT_MUTED))
            else:
                if col == 0:
                    item.setForeground(QColor(COLOR_ACCENT_SOFT))
                elif col in (2, 3, 6, 8, 9):
                    item.setForeground(QColor(COLOR_TEXT_MUTED))
            self._table.setItem(row, col, item)

    def _selected_task(self) -> Task | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        index = rows[0].row()
        return self._row_tasks[index] if 0 <= index < len(self._row_tasks) else None

    def _update_buttons(self) -> None:
        task = self._selected_task()
        if task is None:
            for button in (
                self._edit_btn, self._complete_btn, self._reopen_btn,
                self._postpone_btn, self._delete_btn,
            ):
                button.setEnabled(False)
            return
        self._edit_btn.setEnabled(True)
        self._delete_btn.setEnabled(True)
        self._complete_btn.setEnabled(not task.is_completed)
        self._reopen_btn.setEnabled(task.is_completed)
        self._postpone_btn.setEnabled(not task.is_completed)

    def _on_create(self) -> None:
        dialog = TaskDialog(self._service, parent=self)
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()

    def _on_edit(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        dialog = TaskDialog(self._service, task=task, parent=self)
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()

    def _on_complete(self) -> None:
        self._change_status(lambda task: self._service.complete_task(task.id))

    def _on_reopen(self) -> None:
        self._change_status(lambda task: self._service.reopen_task(task.id))

    def _change_status(self, action) -> None:
        task = self._selected_task()
        if task is None:
            return
        try:
            action(task)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "操作失败", str(exc))
        self.refresh()

    def _on_postpone(self) -> None:
        task = self._selected_task()
        if task is None or task.is_completed:
            return
        dialog = PostponeDialog(self._service, task, self)
        if dialog.exec() == PostponeDialog.DialogCode.Accepted:
            self.refresh()

    def _on_delete(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("删除任务")
        box.setText(f"确定要删除任务「{task.title}」吗？")
        box.setInformativeText("删除后无法恢复。")
        delete_btn = box.addButton("删除", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        if box.clickedButton() is not delete_btn:
            return
        try:
            self._service.delete_task(task.id)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
        self.refresh()