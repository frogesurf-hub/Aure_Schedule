"""忏悔页 / 逾期复盘（v0.9）。

文案保持中性：集中查看当前逾期、本周逾期、本周延期与已有复盘的任务，
为任务记录原因 / 教训 / 下一步，并提供打开任务、延期、完成等快速操作。
复盘不改变任务状态；延期与完成走既有 TaskService 逻辑。
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import Goal
from app.models.task import (
    TASK_VIEW_STATUS_LABELS,
    Task,
    importance_label,
    importance_stars,
)
from app.models.task_reflection import format_reflection_lines
from app.services.reflection_service import ReflectionService
from app.services.task_service import (
    TaskService,
    TaskServiceError,
    TaskValidationError,
)
from app.ui.dialogs.postpone_dialog import PostponeDialog
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl
from app.utils.dates import week_bounds

_COLUMNS = ("标题", "状态", "截止", "延期", "重要程度", "目标", "周期", "复盘")

_SCOPES = (
    ("current_overdue", "当前逾期"),
    ("week_overdue", "本周逾期"),
    ("week_delayed", "本周延期"),
    ("reflected", "已有复盘"),
)

_KINDS = (
    ("all", "全部"),
    ("five_star", "5 星"),
    ("recurring", "周期任务"),
    ("goal_linked", "目标相关"),
)


def _goal_summary(goals: list[Goal]) -> str:
    if not goals:
        return "—"
    if len(goals) == 1:
        return goals[0].title
    return f"{goals[0].title} +{len(goals) - 1}"


def _overdue_text(task: Task, now: datetime) -> str:
    if task.is_completed or not task.is_overdue(now):
        return "—"
    days = (now - task.deadline()).days
    return f"已逾期 {days} 天" if days >= 1 else "已逾期数小时"


class RepentancePage(QWidget):
    tasks_changed = Signal()
    view_goals_requested = Signal()
    view_rule_requested = Signal(int)

    def __init__(
        self,
        reflection_service: ReflectionService,
        task_service: TaskService,
        parent: QWidget | None = None,
        dependency_service=None,
        recurring_service=None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__(parent)
        self._reflections = reflection_service
        self._service = task_service
        self._dependency_service = dependency_service
        self._recurring_service = recurring_service
        self._scale_manager = scale_manager
        self._rows: list[Task] = []
        self._task_goals: dict[int, list[Goal]] = {}
        self._reflection_counts: dict[int, int] = {}
        self._editing_latest = False
        self._build_ui()
        self.refresh()

    # ---------- 构建 ----------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("忏悔页 · 逾期复盘")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        if self._scale_manager is not None:
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(7)
        toolbar.addWidget(QLabel("范围"))
        self._scope_combo = QComboBox()
        for key, label in _SCOPES:
            self._scope_combo.addItem(label, key)
        self._scope_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        toolbar.addWidget(self._scope_combo)
        toolbar.addSpacing(5)
        toolbar.addWidget(QLabel("类型"))
        self._kind_combo = QComboBox()
        for key, label in _KINDS:
            self._kind_combo.addItem(label, key)
        self._kind_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        toolbar.addWidget(self._kind_combo)
        self._count_label = QLabel()
        self._count_label.setObjectName("faintLabel")
        toolbar.addWidget(self._count_label)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)

        body = QHBoxLayout()
        body.setSpacing(14)

        # 左侧任务列表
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
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.itemSelectionChanged.connect(self._on_selection_changed)
        self._table.doubleClicked.connect(lambda _i: self._on_open_task())

        empty_widget = QWidget()
        empty_box = QVBoxLayout(empty_widget)
        empty_label = QLabel("当前筛选下暂无任务，保持从容。")
        empty_label.setObjectName("emptyLabel")
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_box.addStretch(1)
        empty_box.addWidget(empty_label)
        empty_box.addStretch(1)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._table)
        self._stack.addWidget(empty_widget)
        body.addWidget(self._stack, 3)

        # 右侧详情与复盘
        panel = QFrame()
        panel.setObjectName("dayPanel")
        panel_box = QVBoxLayout(panel)
        panel_box.setContentsMargins(14, 12, 14, 12)
        panel_box.setSpacing(8)
        self._detail_title = QLabel("选择左侧任务查看详情")
        self._detail_title.setObjectName("dayPanelTitle")
        self._detail_title.setWordWrap(True)
        panel_box.addWidget(self._detail_title)

        history_caption = QLabel("逾期 / 延期历史与已有复盘")
        history_caption.setObjectName("mutedLabel")
        panel_box.addWidget(history_caption)
        self._history_text = QTextEdit()
        self._history_text.setReadOnly(True)
        self._history_text.setFixedHeight(spx(120))
        panel_box.addWidget(self._history_text)

        self._edit_mode_label = QLabel()
        self._edit_mode_label.setObjectName("faintLabel")
        panel_box.addWidget(self._edit_mode_label)
        self._reason_edit = self._reflect_edit(panel_box, "原因")
        self._lesson_edit = self._reflect_edit(panel_box, "教训")
        self._next_edit = self._reflect_edit(panel_box, "下一步处理")

        buttons_top = QHBoxLayout()
        buttons_top.setSpacing(7)
        self._save_btn = QPushButton("保存复盘")
        self._save_btn.setProperty("buttonStyle", "primary")
        self._save_btn.clicked.connect(self._on_save_reflection)
        self._new_btn = QPushButton("新建复盘")
        self._new_btn.clicked.connect(self._on_new_reflection)
        buttons_top.addWidget(self._save_btn)
        buttons_top.addWidget(self._new_btn)
        buttons_top.addStretch(1)
        panel_box.addLayout(buttons_top)

        buttons_bottom = QHBoxLayout()
        buttons_bottom.setSpacing(7)
        self._open_btn = QPushButton("打开任务")
        self._open_btn.clicked.connect(self._on_open_task)
        self._postpone_btn = QPushButton("延期至……")
        self._postpone_btn.clicked.connect(self._on_postpone)
        self._complete_btn = QPushButton("标记完成")
        self._complete_btn.clicked.connect(self._on_complete)
        buttons_bottom.addWidget(self._open_btn)
        buttons_bottom.addWidget(self._postpone_btn)
        buttons_bottom.addWidget(self._complete_btn)
        buttons_bottom.addStretch(1)
        panel_box.addLayout(buttons_bottom)

        buttons_nav = QHBoxLayout()
        buttons_nav.setSpacing(7)
        self._goal_btn = QPushButton("查看目标")
        self._goal_btn.clicked.connect(self.view_goals_requested.emit)
        self._rule_btn = QPushButton("查看周期规则")
        self._rule_btn.clicked.connect(self._on_view_rule)
        buttons_nav.addWidget(self._goal_btn)
        buttons_nav.addWidget(self._rule_btn)
        buttons_nav.addStretch(1)
        panel_box.addLayout(buttons_nav)
        panel_box.addStretch(1)
        body.addWidget(panel, 2)

        layout.addLayout(body, 1)
        self._set_detail_enabled(False)

    def _reflect_edit(self, box: QVBoxLayout, caption: str) -> QTextEdit:
        label = QLabel(caption)
        label.setObjectName("mutedLabel")
        box.addWidget(label)
        edit = QTextEdit()
        edit.setFixedHeight(spx(48))
        box.addWidget(edit)
        return edit

    # ---------- 数据 ----------

    def _scope_tasks(self) -> list[Task]:
        scope = self._scope_combo.currentData()
        now = self._service.current_time()
        start, end = week_bounds(now.date())
        if scope == "week_overdue":
            return self._reflections.list_week_overdue_tasks(start, end)
        if scope == "week_delayed":
            return self._reflections.list_week_delayed_tasks(start, end)
        if scope == "reflected":
            return self._reflections.list_tasks_with_reflections()
        return self._reflections.list_current_overdue(now)

    def _kind_filter(self, tasks: list[Task]) -> list[Task]:
        kind = self._kind_combo.currentData()
        if kind == "five_star":
            return [t for t in tasks if t.importance == 5]
        if kind == "recurring":
            return [t for t in tasks if t.is_recurrence_instance]
        if kind == "goal_linked":
            return [t for t in tasks if self._task_goals.get(t.id)]
        return tasks

    def refresh(self) -> None:
        selected_id = None
        current = self._selected_task()
        if current is not None:
            selected_id = current.id
        tasks = self._scope_tasks()
        self._task_goals = self._service.get_linked_goals_for_tasks(
            task.id for task in tasks
        )
        tasks = self._kind_filter(tasks)
        self._reflection_counts = self._reflections.reflection_counts(
            task.id for task in tasks
        )
        self._rows = tasks
        now = self._service.current_time()
        self._table.clearSelection()
        self._table.setRowCount(len(tasks))
        for row, task in enumerate(tasks):
            values = (
                task.title,
                TASK_VIEW_STATUS_LABELS[task.view_status(now)],
                task.due_date.isoformat()
                + (f" {task.due_time:%H:%M}" if task.due_time else ""),
                f"{task.delay_count} 次" if task.has_been_delayed else "—",
                f"{importance_stars(task.importance)} "
                f"{importance_label(task.importance)}",
                _goal_summary(self._task_goals.get(task.id, [])),
                "↻" if task.is_recurrence_instance else "—",
                "已复盘" if self._reflection_counts.get(task.id) else "—",
            )
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setFlags(
                    Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                )
                self._table.setItem(row, col, item)
        self._count_label.setText(f"共 {len(tasks)} 项")
        self._stack.setCurrentIndex(0 if tasks else 1)
        if selected_id is not None:
            for row, task in enumerate(tasks):
                if task.id == selected_id:
                    self._table.selectRow(row)
                    break
        self._on_selection_changed()

    def _selected_task(self) -> Task | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        index = rows[0].row()
        return self._rows[index] if 0 <= index < len(self._rows) else None

    # ---------- 详情区 ----------

    def _set_detail_enabled(self, enabled: bool) -> None:
        for widget in (
            self._reason_edit, self._lesson_edit, self._next_edit,
            self._save_btn, self._new_btn, self._open_btn,
        ):
            widget.setEnabled(enabled)
        self._postpone_btn.setEnabled(enabled)
        self._complete_btn.setEnabled(enabled)
        self._goal_btn.setEnabled(enabled)
        self._rule_btn.setEnabled(enabled)

    def _on_selection_changed(self) -> None:
        task = self._selected_task()
        if task is None:
            self._detail_title.setText("选择左侧任务查看详情")
            self._history_text.setPlainText("")
            self._edit_mode_label.setText("")
            for edit in (self._reason_edit, self._lesson_edit, self._next_edit):
                edit.setPlainText("")
            self._set_detail_enabled(False)
            return
        self._set_detail_enabled(True)
        now = self._service.current_time()
        self._detail_title.setText(
            f"{task.title} · {_overdue_text(task, now)}"
        )
        self._history_text.setPlainText(self._history_summary(task))
        reflections = self._reflections.list_reflections(task.id)
        latest = reflections[0] if reflections else None
        if latest is not None:
            self._editing_latest = True
            self._edit_mode_label.setText(
                f"编辑最近一条复盘（共 {len(reflections)} 条）"
            )
            self._reason_edit.setPlainText(latest.reason_text)
            self._lesson_edit.setPlainText(latest.lesson_text)
            self._next_edit.setPlainText(latest.next_action_text)
        else:
            self._editing_latest = False
            self._edit_mode_label.setText("新建复盘")
            for edit in (self._reason_edit, self._lesson_edit, self._next_edit):
                edit.setPlainText("")
        self._complete_btn.setEnabled(not task.is_completed)
        self._postpone_btn.setEnabled(not task.is_completed)
        self._goal_btn.setEnabled(bool(self._task_goals.get(task.id)))
        self._rule_btn.setEnabled(task.is_recurrence_instance)

    def _history_summary(self, task: Task) -> str:
        lines: list[str] = []
        history = self._service.get_delay_history(task.id)
        if history:
            lines.append("延期历史：")
            for item in history:
                lines.append(
                    f"  {item.old_due_date} → {item.new_due_date}"
                    f"（{item.delayed_at:%m-%d %H:%M}）"
                )
        events = self._service.get_overdue_events(task.id)
        if events:
            lines.append("逾期事件：")
            for event in events:
                state = "已解决" if event.resolved_at else "未解决"
                lines.append(
                    f"  截止 {event.due_date_snapshot} · {state}"
                )
        reflections = self._reflections.list_reflections(task.id)
        if reflections:
            lines.append("")
            lines.append(format_reflection_lines(reflections))
        return "\n".join(lines) if lines else "暂无延期或逾期历史。"

    # ---------- 复盘操作 ----------

    def _on_save_reflection(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        try:
            if self._editing_latest:
                self._reflections.update_latest_reflection(
                    task.id,
                    reason_text=self._reason_edit.toPlainText(),
                    lesson_text=self._lesson_edit.toPlainText(),
                    next_action_text=self._next_edit.toPlainText(),
                )
            else:
                now = self._service.current_time()
                start, end = week_bounds(now.date())
                self._reflections.save_reflection(
                    task.id,
                    self._reflections.infer_type(task, now),
                    reason_text=self._reason_edit.toPlainText(),
                    lesson_text=self._lesson_edit.toPlainText(),
                    next_action_text=self._next_edit.toPlainText(),
                    week_start=start,
                    week_end=end,
                )
        except (TaskValidationError, TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        self.refresh()

    def _on_new_reflection(self) -> None:
        """切换到“新建复盘”：清空编辑框，保存时新增记录。"""
        self._editing_latest = False
        self._edit_mode_label.setText("新建复盘")
        for edit in (self._reason_edit, self._lesson_edit, self._next_edit):
            edit.setPlainText("")

    # ---------- 快速任务操作（复用既有逻辑） ----------

    def _on_open_task(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        dialog = TaskDialog(
            self._service,
            task=task,
            parent=self,
            dependency_service=self._dependency_service,
            recurring_service=self._recurring_service,
            reflection_service=self._reflections,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()
            self.tasks_changed.emit()

    def _on_postpone(self) -> None:
        task = self._selected_task()
        if task is None or task.is_completed:
            return
        dialog = PostponeDialog(self._service, task, self)
        if dialog.exec() == PostponeDialog.DialogCode.Accepted:
            self.refresh()
            self.tasks_changed.emit()

    def _confirm_complete_with_pending(self, task: Task, pending: int) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("完成确认")
        box.setText(
            f"该任务仍有 {pending} 项前置任务未完成。仍要标记为完成吗？"
        )
        confirm_btn = box.addButton(
            "仍然完成", QMessageBox.ButtonRole.AcceptRole
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is confirm_btn

    def _on_complete(self) -> None:
        task = self._selected_task()
        if task is None or task.is_completed:
            return
        if self._dependency_service is not None:
            pending = self._dependency_service.pending_predecessor_count(
                task.id
            )
            if pending and not self._confirm_complete_with_pending(
                task, pending
            ):
                return
        try:
            self._service.complete_task(task.id)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "操作失败", str(exc))
        self.refresh()
        self.tasks_changed.emit()

    def _on_view_rule(self) -> None:
        task = self._selected_task()
        if task is None or not task.is_recurrence_instance:
            return
        self.view_rule_requested.emit(task.recurrence_rule_id)

    def apply_ui_scale(self) -> None:
        self._title_rule.apply_ui_scale()
        self._history_text.setFixedHeight(spx(120))
        for edit in (self._reason_edit, self._lesson_edit, self._next_edit):
            edit.setFixedHeight(spx(48))
