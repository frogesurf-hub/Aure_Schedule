"""任务新建 / 编辑对话框；编辑时展示只读历史信息。"""
from __future__ import annotations

from PySide6.QtCore import QDate, Qt, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import GOAL_STATUS_LABELS, GOAL_TYPE_LABELS
from app.models.task import (
    IMPORTANCE_LABELS,
    TASK_VIEW_STATUS_LABELS,
    Task,
    TaskViewStatus,
)
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import (
    TaskService,
    TaskServiceError,
    TaskValidationError,
)
from app.ui.scaling import spx
from app.ui.widgets.time_edit import OptionalTimeEdit


class TaskDialog(QDialog):
    """task 为 None 时新建，否则编辑。

    dependency_service 为 None 时隐藏“前置任务”区域（兼容旧调用方）。
    """

    def __init__(
        self,
        service: TaskService,
        task: Task | None = None,
        parent: QWidget | None = None,
        dependency_service: TaskDependencyService | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._dependency_service = dependency_service
        self._task = task
        self.setWindowTitle("编辑任务" if task else "新建任务")
        self.setModal(True)
        self.setMinimumWidth(spx(500))
        self._build_ui()
        self._load_goal_options(task)
        self._load_predecessor_options(task)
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
        self._desc_edit.setFixedHeight(spx(88))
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

        goals_group = QGroupBox("关联目标")
        goals_layout = QVBoxLayout(goals_group)
        goals_layout.setContentsMargins(10, 14, 10, 10)
        hint = QLabel("可多选；已完成或已归档目标仍可用于历史关联。")
        hint.setObjectName("mutedLabel")
        goals_layout.addWidget(hint)
        self._goal_list = QListWidget()
        self._goal_list.setObjectName("taskGoalList")
        self._goal_list.setMaximumHeight(spx(138))
        self._goal_list.setAlternatingRowColors(True)
        goals_layout.addWidget(self._goal_list)
        layout.addWidget(goals_group)

        self._predecessor_group = QGroupBox("前置任务")
        predecessor_layout = QVBoxLayout(self._predecessor_group)
        predecessor_layout.setContentsMargins(10, 14, 10, 10)
        predecessor_hint = QLabel(
            "可多选；不能选择当前任务自身，也不允许形成循环依赖。"
        )
        predecessor_hint.setObjectName("mutedLabel")
        predecessor_layout.addWidget(predecessor_hint)
        self._predecessor_list = QListWidget()
        self._predecessor_list.setObjectName("taskPredecessorList")
        self._predecessor_list.setMaximumHeight(spx(138))
        self._predecessor_list.setAlternatingRowColors(True)
        predecessor_layout.addWidget(self._predecessor_list)
        self._predecessor_group.setVisible(self._dependency_service is not None)
        layout.addWidget(self._predecessor_group)

        self._history_group = QGroupBox("历史信息")
        history_form = QFormLayout(self._history_group)
        self._original_date = QLabel("—")
        self._original_time = QLabel("—")
        self._current_date = QLabel("—")
        self._current_time = QLabel("—")
        self._delay_count = QLabel("0")
        self._history_text = QTextEdit()
        self._history_text.setReadOnly(True)
        self._history_text.setFixedHeight(spx(92))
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

    def _load_goal_options(self, task: Task | None) -> None:
        selected = (
            {goal.id for goal in self._service.get_linked_goals(task.id)}
            if task is not None else set()
        )
        goals = self._service.list_linkable_goals()
        if not goals:
            item = QListWidgetItem("暂无目标（可先到目标中心创建）")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._goal_list.addItem(item)
            return
        for goal in goals:
            text = (
                f"{GOAL_TYPE_LABELS[goal.goal_type]} · {goal.title}  "
                f"[{GOAL_STATUS_LABELS[goal.status]} · {goal.progress}%]"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, goal.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if goal.id in selected
                else Qt.CheckState.Unchecked
            )
            self._goal_list.addItem(item)

    def selected_goal_ids(self) -> list[int]:
        return [
            int(self._goal_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self._goal_list.count())
            if self._goal_list.item(index).data(Qt.ItemDataRole.UserRole) is not None
            and self._goal_list.item(index).checkState() is Qt.CheckState.Checked
        ]

    def _load_predecessor_options(self, task: Task | None) -> None:
        if self._dependency_service is None:
            return
        selected = (
            {item.id for item in self._dependency_service.list_predecessors(task.id)}
            if task is not None else set()
        )
        candidates = self._dependency_service.list_candidate_predecessors(
            exclude_task_id=task.id if task is not None else None
        )
        if not candidates:
            item = QListWidgetItem("暂无其他任务可作为前置任务。")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._predecessor_list.addItem(item)
            return
        now = self._service.current_time()
        for candidate in candidates:
            status = candidate.view_status(now)
            due_text = candidate.due_date.isoformat()
            if candidate.due_time is not None:
                due_text += f" {candidate.due_time:%H:%M}"
            extra = (
                " · 曾延期"
                if candidate.has_been_delayed
                and status is not TaskViewStatus.DELAYED
                else ""
            )
            text = (
                f"{candidate.title}  "
                f"[{TASK_VIEW_STATUS_LABELS[status]} · 截止 {due_text}{extra}]"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, candidate.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if candidate.id in selected
                else Qt.CheckState.Unchecked
            )
            self._predecessor_list.addItem(item)

    def selected_predecessor_ids(self) -> list[int]:
        if self._dependency_service is None:
            return []
        return [
            int(self._predecessor_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self._predecessor_list.count())
            if self._predecessor_list.item(index).data(Qt.ItemDataRole.UserRole)
            is not None
            and self._predecessor_list.item(index).checkState()
            is Qt.CheckState.Checked
        ]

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
        goal_ids = self.selected_goal_ids()
        predecessor_ids = (
            self.selected_predecessor_ids()
            if self._dependency_service is not None else None
        )
        try:
            if self._task is None:
                self._service.create_task(
                    title=title,
                    due_date=due_date,
                    description=description,
                    goal_ids=goal_ids,
                    due_time=due_time,
                    importance=importance,
                    predecessor_ids=predecessor_ids,
                )
            else:
                self._service.update_task(
                    self._task.id,
                    title=title,
                    due_date=due_date,
                    description=description,
                    goal_ids=goal_ids,
                    due_time=due_time,
                    importance=importance,
                    predecessor_ids=predecessor_ids,
                )
        except TaskValidationError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.accept()