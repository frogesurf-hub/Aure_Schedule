"""任务总览页：v0.1 管理能力加延期、逾期派生状态与筛选。"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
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
from app.ui.widgets.taxonomy_controls import (
    TaxonomyFilterBar,
    category_badge_text,
    tag_badges_text,
)
from app.utils.dates import format_plan_text

_COLUMNS = (
    "状态", "标题", "关联目标", "描述", "截止日期", "截止时间",
    "计划", "延期", "依赖", "重要程度", "创建时间", "最后修改",
    "分类", "标签",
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
    # 批量删除后通知主窗口刷新其他页面（v1.0.1）
    tasks_changed = Signal()

    def __init__(
        self,
        service: TaskService,
        parent: QWidget | None = None,
        dependency_service: TaskDependencyService | None = None,
        scale_manager: UiScaleManager | None = None,
        recurring_service=None,
        settings_store=None,
    ):
        super().__init__(parent)
        self._service = service
        self._dependency_service = dependency_service
        self._scale_manager = scale_manager
        self._recurring_service = recurring_service
        self._taxonomy = getattr(service, "taxonomy", None)
        self._settings = settings_store
        self._row_tasks: list[Task] = []
        self._task_goals: dict[int, list[Goal]] = {}
        self._recurrence_labels: dict[int, str] = {}
        self._task_categories = {}
        self._task_tags = {}
        self._dependency_summaries: dict[int, TaskDependencySummary] = {}
        # 批量选择：按 task_id 记录，筛选 / 排序 / 刷新后不串行
        self._checked_ids: set[int] = set()
        self._refreshing = False
        self._display_now = service.current_time()
        self._descending = DEFAULT_SORT_DESCENDING[TaskSortKey.DUE_DATE]
        self._build_ui()
        self._refresh_taxonomy_options()
        # v1.2：恢复上次筛选 / 排序 / 列宽（损坏时保持默认）
        self._restore_view_state()
        self.refresh()
        self._restore_column_widths()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        # 分类筛选增加一行后压缩纵向留白，紧凑窗口仍能完整显示任务行。
        layout.setContentsMargins(28, 16, 28, 16)
        layout.setSpacing(8)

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
                self._on_filters_changed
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
            self._on_filters_changed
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
        self._taxonomy_filter = TaxonomyFilterBar()
        self._taxonomy_filter.setVisible(self._taxonomy is not None)
        self._taxonomy_filter.filters_changed.connect(self._on_filters_changed)
        layout.addWidget(self._taxonomy_filter)


        actions = QHBoxLayout()
        actions.setSpacing(7)
        # 批量选择操作区（v1.0.1）：行首复选框 + 全选 / 清空 / 批量删除
        self._selected_count_label = QLabel("已选择 0 项")
        self._selected_count_label.setObjectName("faintLabel")
        actions.addWidget(self._selected_count_label)
        self._select_all_btn = QPushButton("全选当前可见")
        self._select_all_btn.clicked.connect(self._on_select_all_visible)
        actions.addWidget(self._select_all_btn)
        self._clear_selection_btn = QPushButton("清空选择")
        self._clear_selection_btn.clicked.connect(self._on_clear_selection)
        actions.addWidget(self._clear_selection_btn)
        self._bulk_delete_btn = QPushButton("批量删除")
        self._bulk_delete_btn.setProperty("buttonStyle", "danger")
        self._bulk_delete_btn.clicked.connect(self._on_bulk_delete)
        actions.addWidget(self._bulk_delete_btn)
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
        # v1.2：列宽变化防抖保存（拖动结束 400ms 后写入设置）
        self._column_save_timer = QTimer(self)
        self._column_save_timer.setSingleShot(True)
        self._column_save_timer.timeout.connect(self._save_column_widths)
        header_view.sectionResized.connect(
            lambda *_args: self._column_save_timer.start(400)
        )
        self.apply_ui_scale()
        self._table.itemSelectionChanged.connect(self._update_buttons)
        self._table.itemChanged.connect(self._on_item_changed)
        self._table.doubleClicked.connect(lambda _index: self._on_edit())

        empty_widget = QWidget()
        empty_layout = QVBoxLayout(empty_widget)
        empty_label = QLabel("当前筛选下暂无任务。")
        empty_label.setObjectName("emptyLabel")
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch(1)
        empty_layout.addWidget(empty_label)
        # v1.2：空状态提供合理下一步
        clear_row = QHBoxLayout()
        clear_row.addStretch(1)
        self._clear_filters_btn = QPushButton("清除筛选")
        self._clear_filters_btn.setObjectName("linkButton")
        self._clear_filters_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_filters_btn.clicked.connect(self._clear_filters)
        clear_row.addWidget(self._clear_filters_btn)
        clear_row.addStretch(1)
        empty_layout.addLayout(clear_row)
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
        self._save_view_state()

    def _on_direction_toggled(self) -> None:
        self._descending = not self._descending
        self._update_direction_button()
        self.refresh()
        self._save_view_state()

    def _on_filters_changed(self, _index: int = 0) -> None:
        self.refresh()
        self._save_view_state()

    def _clear_filters(self) -> None:
        """空状态下一步：回到默认筛选（状态=全部，来源=常规任务）。"""
        for combo in (self._status_combo, self._source_combo):
            if combo is not None:
                combo.blockSignals(True)
                combo.setCurrentIndex(0)
                combo.blockSignals(False)
        self._taxonomy_filter.blockSignals(True)
        self._taxonomy_filter.clear_filters()
        self._taxonomy_filter.blockSignals(False)
        self._on_filters_changed()

    # ---------- v1.2：筛选 / 排序 / 列宽记忆 ----------

    def _restore_view_state(self) -> None:
        if self._settings is None:
            return
        filters = self._settings.get_ui_state("task_overview_filters")
        if isinstance(filters, dict):
            for combo, key in (
                (self._source_combo, "source"),
                (self._status_combo, "status"),
            ):
                if combo is None:
                    continue
                value = filters.get(key)
                index = combo.findData(value) if value is not None else -1
                if index >= 0:
                    combo.blockSignals(True)
                    combo.setCurrentIndex(index)
                    combo.blockSignals(False)
        sort_state = self._settings.get_ui_state("task_overview_sort")
        if isinstance(sort_state, dict):
            index = self._sort_combo.findData(sort_state.get("key"))
            if index >= 0:
                self._sort_combo.blockSignals(True)
                self._sort_combo.setCurrentIndex(index)
                self._sort_combo.blockSignals(False)
                self._descending = DEFAULT_SORT_DESCENDING[
                    self._current_sort()
                ]
            descending = sort_state.get("descending")
            if isinstance(descending, bool):
                self._descending = descending
            self._update_direction_button()

    def _save_view_state(self) -> None:
        if self._settings is None:
            return
        filters = {"status": self._status_combo.currentData()}
        if self._source_combo is not None:
            filters["source"] = self._source_combo.currentData()
        self._settings.set_ui_state("task_overview_filters", filters)
        self._settings.set_ui_state("task_overview_sort", {
            "key": self._sort_combo.currentData(),
            "descending": self._descending,
        })

    def _restore_column_widths(self) -> None:
        if self._settings is None:
            return
        widths = self._settings.get_ui_state("task_table_column_widths")
        if not isinstance(widths, list):
            return
        for column in (1, 3):        # 仅手动可调的标题 / 描述列
            if (
                column < len(widths)
                and isinstance(widths[column], int)
                and widths[column] > 20
            ):
                self._table.setColumnWidth(column, widths[column])

    def _save_column_widths(self) -> None:
        if self._settings is None:
            return
        self._settings.set_ui_state("task_table_column_widths", [
            self._table.columnWidth(column)
            for column in range(self._table.columnCount())
        ])

    def _update_direction_button(self) -> None:
        self._direction_btn.setText("↓ 降序" if self._descending else "↑ 升序")

    def _refresh_taxonomy_options(self) -> None:
        if self._taxonomy is None or not hasattr(self, "_taxonomy_filter"):
            return
        try:
            categories = self._taxonomy.list_categories()
            tags = self._taxonomy.list_tags()
        except DatabaseError as exc:
            QMessageBox.warning(self, "加载分类与标签失败", str(exc))
            return
        self._taxonomy_filter.set_options(categories, tags)

    def refresh_taxonomy(self) -> None:
        """Reload taxonomy options after the management dialog changes them."""
        self._refresh_taxonomy_options()
        self.refresh()

    def refresh(self) -> None:
        now = self._service.current_time()
        try:
            tasks = self._service.list_tasks(
                status=self._current_status(),
                sort=self._current_sort(),
                descending=self._descending,
                now=now,
                source=self._current_source(),
                keyword=(
                    self._taxonomy_filter.keyword if self._taxonomy else None
                ),
                category_filter=(
                    self._taxonomy_filter.category_filter
                    if self._taxonomy else None
                ),
                tag_ids=(
                    self._taxonomy_filter.selected_tag_ids
                    if self._taxonomy else ()
                ),
            )
        except (TaskServiceError, DatabaseError, ValueError) as exc:
            QMessageBox.warning(self, "加载失败", str(exc))
            return
        self._display_now = now
        self._row_tasks = tasks
        entity_ids = [task.id for task in tasks]
        try:
            if self._taxonomy is not None:
                self._task_categories = self._taxonomy.category_map(
                    "task", entity_ids
                )
                self._task_tags = self._taxonomy.tag_map("task", entity_ids)
            else:
                self._task_categories = {}
                self._task_tags = {}
        except DatabaseError as exc:
            QMessageBox.warning(self, "加载分类与标签失败", str(exc))
            return
        # 刷新后：仍可见的任务保持选择，已消失（删除或被筛掉）的自动移除
        self._checked_ids &= {task.id for task in tasks}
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
        self._refreshing = True
        try:
            self._table.setRowCount(len(tasks))
            for row, task in enumerate(tasks):
                self._fill_row(row, task, now)
        finally:
            self._refreshing = False
        self._count_label.setText(f"共 {len(tasks)} 项")
        self._stack.setCurrentIndex(0 if tasks else 1)
        self._update_buttons()
        self._update_bulk_ui()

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
            category_badge_text(
                self._task_categories[task.id].name
                if self._task_categories.get(task.id) is not None
                else None
            ),
            tag_badges_text(
                tag.name for tag in self._task_tags.get(task.id, ())
            ),
        )
        # 文字配色只保留两种特殊情况：已逾期整行红字、已完成置灰降噪；
        # 其余一律正常字体，重要程度完全交给行底色（状态优先，
        # 已完成/已逾期行由 helper 返回 None，不叠加重要性底色）。
        importance_bg = importance_row_background(task.importance, view_status)
        for col, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            if col == 0:
                # 行首复选框：批量选择按 task_id 记录，不随行号错位
                item.setFlags(
                    item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                )
                item.setCheckState(
                    Qt.CheckState.Checked
                    if task.id in self._checked_ids
                    else Qt.CheckState.Unchecked
                )
            if col == 1:
                # v1.2：长标题被列宽截断时悬停可见完整内容
                item.setToolTip(task.title)
            if col == 2:
                item.setToolTip(_goal_tooltip(self._task_goals.get(task.id, [])))
            if col == 3 and task.description:
                item.setToolTip(task.description)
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

    # ---------- 批量选择与批量删除（v1.0.1） ----------

    def _on_item_changed(self, item) -> None:
        if self._refreshing or item.column() != 0:
            return
        row = item.row()
        if not (0 <= row < len(self._row_tasks)):
            return
        task_id = self._row_tasks[row].id
        if item.checkState() == Qt.CheckState.Checked:
            self._checked_ids.add(task_id)
        else:
            self._checked_ids.discard(task_id)
        self._update_bulk_ui()

    def _set_all_checks(self, checked: bool) -> None:
        """批量改写复选框状态（guard 住 itemChanged，避免逐行触发）。"""
        self._refreshing = True
        try:
            state = (
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            for row in range(self._table.rowCount()):
                item = self._table.item(row, 0)
                if item is not None:
                    item.setCheckState(state)
        finally:
            self._refreshing = False

    def _on_select_all_visible(self) -> None:
        """全选当前可见任务：只选当前筛选结果，不选隐藏任务。"""
        self._checked_ids = {task.id for task in self._row_tasks}
        self._set_all_checks(True)
        self._update_bulk_ui()

    def _on_clear_selection(self) -> None:
        self._checked_ids.clear()
        self._set_all_checks(False)
        self._update_bulk_ui()

    def selected_task_ids(self) -> list[int]:
        """当前选择的任务 ID（按当前可见顺序）。"""
        return [
            task.id for task in self._row_tasks
            if task.id in self._checked_ids
        ]

    def _update_bulk_ui(self) -> None:
        count = len(self._checked_ids)
        self._selected_count_label.setText(f"已选择 {count} 项")
        self._bulk_delete_btn.setEnabled(count > 0)
        self._clear_selection_btn.setEnabled(count > 0)
        self._select_all_btn.setEnabled(bool(self._row_tasks))

    def _confirm_bulk_delete(self, preview) -> bool:
        """批量删除强确认；返回 True 表示确认删除。"""
        lines = [
            f"你将删除 {preview.total} 个任务。",
            "",
            "其中：",
            f"普通任务：{preview.regular_count}",
            f"周期实例：{preview.recurring_count}",
            f"未完成：{preview.pending_count}",
            f"已完成：{preview.completed_count}",
            f"逾期：{preview.overdue_count}",
            f"有关联目标：{preview.goal_linked_count}",
            f"有依赖关系：{preview.dependency_count}",
            "",
            "周期实例会被视为“跳过本次”，不会删除周期规则。",
            "",
            "此操作无法直接撤销。建议删除前先确认已经备份。",
        ]
        if preview.total >= 10:
            lines.append("选中任务较多，强烈建议先在设置页创建备份。")
        box = QMessageBox(self)
        box.setWindowTitle("批量删除")
        box.setText("\n".join(lines))
        delete_btn = box.addButton(
            "确认删除", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)   # 默认焦点不落在“确认删除”
        box.exec()
        return box.clickedButton() is delete_btn

    def _on_bulk_delete(self) -> None:
        ids = self.selected_task_ids()
        if not ids:
            return
        try:
            preview = self._service.preview_bulk_delete(
                ids, dependency_service=self._dependency_service
            )
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "无法删除", str(exc))
            return
        if preview.total == 0:
            self.refresh()   # 全部已不存在：只刷新
            return
        if not self._confirm_bulk_delete(preview):
            return           # 取消：不删除任何任务
        result = self._service.bulk_delete_tasks(
            preview.deletable_ids,
            recurring_service=self._recurring_service,
        )
        self._checked_ids.clear()
        self.refresh()
        self.tasks_changed.emit()   # 首页 / 日历 / 周期 / 周总结 / 忏悔页刷新
        if result.failed:
            detail = "\n".join(result.errors[:5])
            if result.failed > 5:
                detail += f"\n……另有 {result.failed - 5} 项失败"
            QMessageBox.warning(
                self,
                "部分删除失败",
                f"成功删除 {result.deleted} 项，失败 {result.failed} 项。\n\n"
                f"{detail}",
            )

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