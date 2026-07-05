"""任务总览页：v0.1 管理能力加延期、逾期派生状态与筛选。"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import GOAL_STATUS_LABELS, GOAL_TYPE_LABELS, Goal
from app.models.task import (
    DEFAULT_SORT_DESCENDING,
    TASK_SOURCE_LABELS,
    Task,
    TaskSortKey,
    TaskSource,
    TaskViewStatus,
    importance_label,
    importance_stars,
)
from app.models.task_dependency import (
    TaskDependencySummary,
    dependency_summary_text,
)
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import TaskService, TaskServiceError
from app.ui.dialogs.dependency_dialog import TaskDependencyDialog
from app.ui.dialogs.postpone_dialog import PostponeDialog
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.theme import (
    COLOR_OVERDUE_TEXT,
    COLOR_TEXT_COMPLETED,
    importance_row_background,
)
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl
from app.utils.dates import format_plan_text

_COLUMNS = (
    "状态", "标题", "关联目标", "描述", "截止日期", "截止时间",
    "计划", "延期", "依赖", "重要程度", "创建时间", "最后修改",
)
_DESC_SUMMARY_LEN = 24
# 逾期行：砖红风险色优先于星级背景（状态高于重要性）
_COLOR_OVERDUE = COLOR_OVERDUE_TEXT
_COLOR_OVERDUE_SOFT = "#6E4237"          # 逾期行普通列的深褐红墨水
_COLOR_OVERDUE_BG = QColor(156, 72, 56, 60)


class _TaskRowDelegate(QStyledItemDelegate):
    """先手动填充 item 的 BackgroundRole 画刷，再交给默认绘制。

    根因：全局 QSS 中存在 QTableWidget::item 规则时，样式表引擎会
    接管 item 背景绘制并忽略 setBackground 设置的画刷，导致重要性
    底色与逾期底色不可见。此 delegate 在样式绘制前补画背景，
    选中高亮（半透明）仍由样式叠加在其上。
    """

    def paint(self, painter, option, index) -> None:
        value = index.data(Qt.ItemDataRole.BackgroundRole)
        if isinstance(value, QColor):
            value = QBrush(value)
        if isinstance(value, QBrush) and value.style() != Qt.BrushStyle.NoBrush:
            painter.fillRect(option.rect, value)
        super().paint(painter, option, index)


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
    # 请求切换到“周期任务”页面（可带 rule_id 定位到具体规则；-1 表示不定位）
    manage_recurring_requested = Signal()
    view_rule_requested = Signal(int)

    def __init__(
        self,
        service: TaskService,
        parent: QWidget | None = None,
        dependency_service: TaskDependencyService | None = None,
        scale_manager: UiScaleManager | None = None,
        recurring_service=None,
    ):
        super().__init__(parent)
        self._service = service
        self._dependency_service = dependency_service
        self._scale_manager = scale_manager
        self._recurring_service = recurring_service
        self._row_tasks: list[Task] = []
        self._task_goals: dict[int, list[Goal]] = {}
        self._recurrence_labels: dict[int, str] = {}
        self._dependency_summaries: dict[int, TaskDependencySummary] = {}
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
        if self._recurring_service is not None:
            recurring_btn = QPushButton("新建周期任务")
            recurring_btn.clicked.connect(self._on_create_recurring)
            header.addWidget(recurring_btn)
            manage_btn = QPushButton("周期任务管理")
            manage_btn.clicked.connect(self.manage_recurring_requested.emit)
            header.addWidget(manage_btn)
        if self._scale_manager is not None:
            header.addSpacing(10)
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        # 筛选与操作分两行，避免高缩放比例下控件被挤压到不可读
        toolbar = QHBoxLayout()
        toolbar.setSpacing(7)
        # 来源筛选：默认“常规任务”，避免任务总览被未来周期实例刷屏
        if self._recurring_service is not None:
            toolbar.addWidget(QLabel("来源"))
            self._source_combo = QComboBox()
            for source in (
                TaskSource.REGULAR, TaskSource.RECURRING_PENDING,
                TaskSource.RECURRING_ALL, TaskSource.ALL,
            ):
                self._source_combo.addItem(
                    TASK_SOURCE_LABELS[source], source.value
                )
            self._source_combo.currentIndexChanged.connect(
                lambda _i: self.refresh()
            )
            toolbar.addWidget(self._source_combo)
            toolbar.addSpacing(5)
        else:
            self._source_combo = None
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
        # 低调提示 + 前往周期任务入口
        if self._recurring_service is not None:
            hint = QLabel("周期任务请在")
            hint.setObjectName("faintLabel")
            toolbar.addWidget(hint)
            goto_link = QPushButton("周期任务")
            goto_link.setObjectName("linkButton")
            goto_link.setCursor(Qt.CursorShape.PointingHandCursor)
            goto_link.clicked.connect(self.manage_recurring_requested.emit)
            toolbar.addWidget(goto_link)
            hint2 = QLabel("页面管理")
            hint2.setObjectName("faintLabel")
            toolbar.addWidget(hint2)
        layout.addLayout(toolbar)

        actions = QHBoxLayout()
        actions.setSpacing(7)
        actions.addStretch(1)

        self._edit_btn = QPushButton("编辑")
        self._edit_btn.clicked.connect(self._on_edit)
        self._dependency_btn = QPushButton("依赖详情")
        self._dependency_btn.clicked.connect(self._on_show_dependencies)
        self._dependency_btn.setVisible(self._dependency_service is not None)
        self._rule_btn = QPushButton("查看所属规则")
        self._rule_btn.clicked.connect(self._on_view_rule)
        self._rule_btn.setVisible(self._recurring_service is not None)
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
            self._edit_btn, self._dependency_btn, self._rule_btn,
            self._complete_btn, self._reopen_btn, self._postpone_btn,
            self._delete_btn,
        ):
            button.setEnabled(False)
            actions.addWidget(button)
        layout.addLayout(actions)

        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setItemDelegate(_TaskRowDelegate(self._table))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # 列数增多后 Stretch 列会被其他列挤压到不可见，
        # 标题与描述改为固定初始宽度的可调列，保证始终可读。
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.apply_ui_scale()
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

    def apply_ui_scale(self) -> None:
        """按当前全局缩放重设代码内的表格尺寸（基准值 × 倍率，不累乘）。"""
        self._table.verticalHeader().setDefaultSectionSize(spx(38))
        self._table.setColumnWidth(1, spx(180))
        self._table.setColumnWidth(3, spx(140))
        self._title_rule.apply_ui_scale()

    def _current_status(self) -> TaskViewStatus:
        return TaskViewStatus(self._status_combo.currentData())

    def _current_source(self) -> TaskSource | None:
        if self._source_combo is None:
            return None
        return TaskSource(self._source_combo.currentData())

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
                source=self._current_source(),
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
        self._recurrence_labels = (
            self._recurring_service.type_labels_for_tasks(tasks)
            if self._recurring_service is not None else {}
        )
        self._dependency_summaries = (
            self._dependency_service.get_summaries_for_tasks(
                task.id for task in tasks
            )
            if self._dependency_service is not None else {}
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
        summary = self._dependency_summaries.get(task.id)
        if self._dependency_service is None:
            dependency_text = "—"
        else:
            summary = summary or TaskDependencySummary(task_id=task.id)
            dependency_text = dependency_summary_text(
                summary, task.is_completed
            )
        plan_text = format_plan_text(
            task.planned_date, task.planned_time, now.date()
        )
        # 周期实例的轻量来源提示附在计划列，不新增大列、不上色，
        # 不盖过逾期 / 完成状态（状态列与行配色保持原样）
        recurrence_label = self._recurrence_labels.get(task.id)
        if recurrence_label is not None:
            plan_text = f"{plan_text} · ↻{recurrence_label}"
        values = (
            status_text,
            task.title,
            _goal_summary(self._task_goals.get(task.id, [])),
            _summarize(task.description),
            task.due_date.isoformat(),
            task.due_time.strftime("%H:%M") if task.due_time else "—",
            plan_text,
            delay_text,
            dependency_text,
            f"{importance_stars(task.importance)} {importance_label(task.importance)}",
            task.created_at.strftime("%Y-%m-%d %H:%M"),
            task.updated_at.strftime("%Y-%m-%d %H:%M"),
        )
        # 文字配色只保留两种特殊情况：已逾期整行红字、已完成置灰降噪；
        # 其余一律正常字体，重要程度完全交给行底色（状态优先，
        # 已完成/已逾期行由 helper 返回 None，不叠加重要性底色）。
        importance_bg = importance_row_background(task.importance, view_status)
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
                color = _COLOR_OVERDUE if col in (0, 4, 5) else _COLOR_OVERDUE_SOFT
                item.setForeground(QColor(color))
            elif importance_bg is not None:
                item.setBackground(importance_bg)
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
                self._edit_btn, self._dependency_btn, self._rule_btn,
                self._complete_btn, self._reopen_btn, self._postpone_btn,
                self._delete_btn,
            ):
                button.setEnabled(False)
            return
        self._edit_btn.setEnabled(True)
        self._dependency_btn.setEnabled(self._dependency_service is not None)
        # 查看所属规则、跳过本次只对周期实例有意义
        self._rule_btn.setEnabled(
            self._recurring_service is not None
            and task.is_recurrence_instance
        )
        self._delete_btn.setEnabled(True)
        self._complete_btn.setEnabled(not task.is_completed)
        self._reopen_btn.setEnabled(task.is_completed)
        self._postpone_btn.setEnabled(not task.is_completed)

    def _on_create(self) -> None:
        dialog = TaskDialog(
            self._service,
            parent=self,
            dependency_service=self._dependency_service,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()

    def _on_edit(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        dialog = TaskDialog(
            self._service,
            task=task,
            parent=self,
            dependency_service=self._dependency_service,
            recurring_service=self._recurring_service,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()

    def _on_show_dependencies(self) -> None:
        task = self._selected_task()
        if task is None or self._dependency_service is None:
            return
        dialog = TaskDependencyDialog(
            self._service, self._dependency_service, task, parent=self
        )
        dialog.exec()

    def _confirm_complete_with_pending(self, task: Task, pending: int) -> bool:
        """存在未完成前置任务时的完成确认；返回 True 表示仍要完成。"""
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
        if task is None:
            return
        if self._dependency_service is not None and not task.is_completed:
            pending = self._dependency_service.pending_predecessor_count(
                task.id
            )
            if pending and not self._confirm_complete_with_pending(
                task, pending
            ):
                return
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

    def _confirm_skip_occurrence(self, task: Task) -> bool:
        """周期实例的“跳过本次”确认；返回 True 表示确认跳过。"""
        box = QMessageBox(self)
        box.setWindowTitle("跳过本次")
        box.setText(
            "这是一条周期任务的单次实例。\n"
            "删除将跳过本次，不影响周期规则和其他日期。"
        )
        box.setInformativeText("是否跳过本次？")
        skip_btn = box.addButton(
            "跳过本次", QMessageBox.ButtonRole.AcceptRole
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is skip_btn

    def _on_delete(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        # 周期实例：删除 = 跳过本次（写例外后删除，规则与其他日期不受影响）
        if (
            task.is_recurrence_instance
            and self._recurring_service is not None
        ):
            if not self._confirm_skip_occurrence(task):
                return
            try:
                self._recurring_service.skip_occurrence(task)
            except (TaskServiceError, DatabaseError) as exc:
                QMessageBox.warning(self, "操作失败", str(exc))
            self.refresh()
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

    def _on_create_recurring(self) -> None:
        from app.ui.dialogs.recurrence_rule_dialog import RecurrenceRuleDialog

        dialog = RecurrenceRuleDialog(
            self._recurring_service, self._service, parent=self
        )
        if dialog.exec() == RecurrenceRuleDialog.DialogCode.Accepted:
            self.refresh()

    def _on_view_rule(self) -> None:
        """跳转到周期任务页面并定位到该实例所属的规则。"""
        task = self._selected_task()
        if task is None or not task.is_recurrence_instance:
            return
        self.view_rule_requested.emit(task.recurrence_rule_id)