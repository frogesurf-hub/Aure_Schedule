"""目标的关联任务只读详情窗口。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.goal import Goal
from app.models.task import Task, TaskViewStatus, importance_label, importance_stars
from app.services.goal_service import GoalService
from app.ui.theme import (
    COLOR_OVERDUE_TEXT,
    COLOR_TEXT_COMPLETED,
    COLOR_TEXT_MUTED,
)

_COLUMNS = (
    "任务标题", "当前状态", "截止日期", "截止时间",
    "重要程度", "延期次数", "当前逾期",
)
_OVERDUE = QColor(COLOR_OVERDUE_TEXT)
_OVERDUE_BG = QColor(156, 72, 56, 60)


class LinkedTasksDialog(QDialog):
    view_tasks_requested = Signal()

    def __init__(
        self,
        service: GoalService,
        goal: Goal,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._goal = goal
        self._tasks: list[Task] = []
        self.setWindowTitle(f"关联任务 · {goal.title}")
        self.setModal(True)
        self.resize(920, 460)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        title = QLabel(self._goal.title)
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        self._summary = QLabel()
        self._summary.setObjectName("mutedLabel")
        layout.addWidget(self._summary)

        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._table, 1)

        buttons = QHBoxLayout()
        view_tasks = QPushButton("前往任务总览")
        view_tasks.setProperty("buttonStyle", "primary")
        view_tasks.clicked.connect(self._request_task_overview)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        buttons.addStretch(1)
        buttons.addWidget(view_tasks)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def refresh(self) -> None:
        self._tasks = self._service.get_linked_tasks(self._goal.id)
        now = self._service.current_time()
        self._table.setRowCount(len(self._tasks))
        self._summary.setText(
            f"共 {len(self._tasks)} 项 · 默认按当前截止日期升序"
            if self._tasks else "暂无关联任务"
        )
        for row, task in enumerate(self._tasks):
            self._fill_row(row, task, now)

    def _fill_row(self, row: int, task: Task, now) -> None:
        view_status = task.view_status(now)
        status = {
            TaskViewStatus.INCOMPLETE: "未完成",
            TaskViewStatus.DELAYED: "已延期",
            TaskViewStatus.OVERDUE: "已逾期",
            TaskViewStatus.COMPLETED: "已完成",
        }[view_status]
        values = (
            task.title,
            status,
            task.due_date.isoformat(),
            task.due_time.strftime("%H:%M") if task.due_time else "—",
            f"{importance_stars(task.importance)} {importance_label(task.importance)}",
            str(task.delay_count),
            "是" if task.is_overdue(now) else "否",
        )
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            if view_status is TaskViewStatus.OVERDUE:
                item.setBackground(_OVERDUE_BG)
                item.setForeground(_OVERDUE)
            elif view_status is TaskViewStatus.COMPLETED:
                item.setForeground(QColor(COLOR_TEXT_COMPLETED))
            elif column in (3, 5, 6):
                item.setForeground(QColor(COLOR_TEXT_MUTED))
            self._table.setItem(row, column, item)

    def _request_task_overview(self) -> None:
        self.view_tasks_requested.emit()
        self.accept()
