"""目标中心：筛选、排序、进度展示与显式状态操作。"""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import (
    DEFAULT_GOAL_SORT_DESCENDING,
    GOAL_STATUS_LABELS,
    GOAL_TYPE_LABELS,
    Goal,
    GoalSortKey,
    GoalStatus,
    GoalType,
)
from app.services.goal_service import GoalService, GoalServiceError
from app.services.taxonomy_service import TaxonomyError
from app.ui.dialogs.goal_dialog import GoalDialog
from app.ui.dialogs.linked_tasks_dialog import LinkedTasksDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.theme import (
    COLOR_BRANCH_GREEN,
    COLOR_TEXT_COMPLETED,
    COLOR_TEXT_MUTED,
)
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl
from app.ui.widgets.taxonomy_controls import (
    TaxonomyFilterBar,
    category_badge_text,
    tag_badges_text,
)

_COLUMNS = (
    "状态", "类型", "目标名称", "开始日期", "结束日期",
    "当前进度", "关联任务统计", "时间状态", "创建时间", "最后修改",
    "分类", "标签",
)


class GoalCenterPage(QWidget):
    goals_changed = Signal()
    view_tasks_requested = Signal()

    def __init__(
        self,
        service: GoalService,
        parent: QWidget | None = None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._scale_manager = scale_manager
        self._row_goals: list[Goal] = []
        self._task_stats = {}
        self._goal_categories = {}
        self._goal_tags = {}
        self._taxonomy_option_signature = None
        self._descending = DEFAULT_GOAL_SORT_DESCENDING[GoalSortKey.END_DATE]
        self._build_ui()
        self.refresh()

    def apply_ui_scale(self) -> None:
        """按当前全局缩放重设表格行高（基准值 × 倍率，不累乘）。"""
        self._table.verticalHeader().setDefaultSectionSize(spx(42))
        self._title_rule.apply_ui_scale()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("目标中心")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        new_button = QPushButton("新建目标")
        new_button.setProperty("buttonStyle", "primary")
        new_button.clicked.connect(self._on_create)
        header.addWidget(new_button)
        if self._scale_manager is not None:
            header.addSpacing(10)
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        filters.addWidget(QLabel("类型"))
        self._type_combo = QComboBox()
        self._type_combo.addItem("全部目标", None)
        for goal_type in GoalType:
            self._type_combo.addItem(GOAL_TYPE_LABELS[goal_type], goal_type.value)
        self._type_combo.currentIndexChanged.connect(lambda _index: self.refresh())
        filters.addWidget(self._type_combo)

        filters.addWidget(QLabel("状态"))
        self._status_combo = QComboBox()
        self._status_combo.addItem("全部状态", None)
        for status in GoalStatus:
            self._status_combo.addItem(GOAL_STATUS_LABELS[status], status.value)
        self._status_combo.currentIndexChanged.connect(lambda _index: self.refresh())
        filters.addWidget(self._status_combo)

        filters.addWidget(QLabel("排序"))
        self._sort_combo = QComboBox()
        self._sort_combo.addItem("按结束日期", GoalSortKey.END_DATE.value)
        self._sort_combo.addItem("按创建时间", GoalSortKey.CREATED_AT.value)
        self._sort_combo.addItem("按进度", GoalSortKey.PROGRESS.value)
        self._sort_combo.addItem("按目标类型", GoalSortKey.GOAL_TYPE.value)
        self._sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        filters.addWidget(self._sort_combo)
        self._direction_button = QPushButton()
        self._direction_button.clicked.connect(self._toggle_direction)
        self._update_direction_button()
        filters.addWidget(self._direction_button)
        self._count_label = QLabel()
        self._count_label.setObjectName("faintLabel")
        filters.addWidget(self._count_label)
        filters.addStretch(1)
        layout.addLayout(filters)

        self._taxonomy_filters = TaxonomyFilterBar()
        self._taxonomy_filters.filters_changed.connect(self.refresh)
        layout.addWidget(self._taxonomy_filters)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self._view_tasks_button = QPushButton("查看关联任务")
        self._view_tasks_button.clicked.connect(self._on_view_tasks)
        self._edit_button = QPushButton("编辑")
        self._edit_button.clicked.connect(self._on_edit)
        self._complete_button = QPushButton("标记完成")
        self._complete_button.clicked.connect(
            lambda: self._run_action(self._service.complete_goal)
        )
        self._reopen_button = QPushButton("恢复进行中")
        self._reopen_button.clicked.connect(
            lambda: self._run_action(self._service.reopen_goal)
        )
        self._archive_button = QPushButton("归档")
        self._archive_button.clicked.connect(
            lambda: self._run_action(self._service.archive_goal)
        )
        self._restore_button = QPushButton("恢复归档")
        self._restore_button.clicked.connect(
            lambda: self._run_action(self._service.restore_archived_goal)
        )
        self._delete_button = QPushButton("删除")
        self._delete_button.setProperty("buttonStyle", "danger")
        self._delete_button.clicked.connect(self._on_delete)
        for button in (
            self._edit_button, self._complete_button, self._reopen_button,
            self._view_tasks_button,
            self._archive_button, self._restore_button, self._delete_button,
        ):
            button.setEnabled(False)
            actions.addWidget(button)
        layout.addLayout(actions)

        self._table = QTableWidget(0, len(_COLUMNS))
        self._table.setHorizontalHeaderLabels(_COLUMNS)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(True)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.apply_ui_scale()
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._table.itemSelectionChanged.connect(self._update_buttons)
        self._table.doubleClicked.connect(lambda _index: self._on_edit())

        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_label = QLabel("当前筛选下暂无目标。")
        empty_label.setObjectName("emptyLabel")
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch(1)
        empty_layout.addWidget(empty_label)
        empty_layout.addStretch(1)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._table)
        self._stack.addWidget(empty)
        layout.addWidget(self._stack, 1)

    def _on_sort_changed(self) -> None:
        self._descending = DEFAULT_GOAL_SORT_DESCENDING[self._current_sort()]
        self._update_direction_button()
        self.refresh()

    def _toggle_direction(self) -> None:
        self._descending = not self._descending
        self._update_direction_button()
        self.refresh()

    def _update_direction_button(self) -> None:
        self._direction_button.setText("↓ 降序" if self._descending else "↑ 升序")

    def _current_sort(self) -> GoalSortKey:
        return GoalSortKey(self._sort_combo.currentData())

    def refresh(self) -> None:
        taxonomy = getattr(self._service, "taxonomy", None)
        try:
            categories = taxonomy.list_categories() if taxonomy is not None else ()
            tags = taxonomy.list_tags() if taxonomy is not None else ()
            option_signature = (
                tuple((item.id, item.name) for item in categories),
                tuple((item.id, item.name) for item in tags),
            )
            if option_signature != self._taxonomy_option_signature:
                previous = self._taxonomy_filters.blockSignals(True)
                try:
                    self._taxonomy_filters.set_options(categories, tags)
                finally:
                    self._taxonomy_filters.blockSignals(previous)
                self._taxonomy_option_signature = option_signature

            goals = self._service.list_goals(
                goal_type=self._type_combo.currentData(),
                status=self._status_combo.currentData(),
                sort=self._current_sort(),
                descending=self._descending,
                keyword=self._taxonomy_filters.keyword,
                category_filter=self._taxonomy_filters.category_filter,
                tag_ids=tuple(sorted(self._taxonomy_filters.selected_tag_ids)),
            )
            goal_ids = tuple(goal.id for goal in goals if goal.id is not None)
            task_stats = self._service.get_task_stats_for_goals(goal_ids)
            if taxonomy is None:
                category_map = {}
                tag_map = {}
            else:
                category_map = taxonomy.category_map("goal", goal_ids)
                tag_map = taxonomy.tag_map("goal", goal_ids)
        except (GoalServiceError, TaxonomyError, DatabaseError, ValueError) as exc:
            QMessageBox.warning(self, "加载失败", str(exc))
            return

        self._row_goals = goals
        self._task_stats = task_stats
        self._goal_categories = category_map
        self._goal_tags = tag_map
        self._table.clearSelection()
        self._table.setRowCount(len(goals))
        for row, goal in enumerate(goals):
            self._fill_row(row, goal)
        self._count_label.setText(f"共 {len(goals)} 项")
        self._stack.setCurrentIndex(0 if goals else 1)
        self._update_buttons()

    def _fill_row(self, row: int, goal: Goal) -> None:
        stats = self._task_stats[goal.id]
        stats_text = (
            f"共 {stats.total} · 完成 {stats.completed} · "
            f"未完成 {stats.pending} · 延期 {stats.delayed} · 逾期 {stats.overdue}"
        )
        category = self._goal_categories.get(goal.id)
        tags = self._goal_tags.get(goal.id, ())
        category_text = category_badge_text(category.name if category else None)
        tag_text = tag_badges_text(tag.name for tag in tags)
        values = (
            GOAL_STATUS_LABELS[goal.status],
            GOAL_TYPE_LABELS[goal.goal_type],
            goal.title,
            goal.start_date.isoformat(),
            goal.end_date.isoformat(),
            "",
            stats_text,
            goal.timeline_text(date.today()),
            goal.created_at.strftime("%Y-%m-%d %H:%M"),
            goal.updated_at.strftime("%Y-%m-%d %H:%M"),
            category_text,
            tag_text,
        )
        for column, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            if column == 11 and tags:
                item.setToolTip(tag_text)
            if goal.is_completed:
                item.setForeground(QColor(COLOR_TEXT_COMPLETED))
            elif goal.is_archived:
                item.setForeground(QColor(COLOR_TEXT_MUTED))
            elif column in (0, 1):
                item.setForeground(QColor(COLOR_BRANCH_GREEN))
            elif column in (7, 8, 9):
                item.setForeground(QColor(COLOR_TEXT_MUTED))
            self._table.setItem(row, column, item)
        progress = QProgressBar()
        progress.setRange(0, 100)
        progress.setValue(goal.progress)
        progress.setFormat(f"{goal.progress}%")
        progress.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._table.setCellWidget(row, 5, progress)

    def _selected_goal(self) -> Goal | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        row = rows[0].row()
        return self._row_goals[row] if 0 <= row < len(self._row_goals) else None

    def _update_buttons(self) -> None:
        goal = self._selected_goal()
        for button in (
            self._view_tasks_button, self._edit_button, self._complete_button,
            self._reopen_button, self._archive_button, self._restore_button,
            self._delete_button,
        ):
            button.setEnabled(False)
        if goal is None:
            return
        self._view_tasks_button.setEnabled(True)
        self._edit_button.setEnabled(True)
        self._delete_button.setEnabled(True)
        self._complete_button.setEnabled(goal.is_active)
        self._reopen_button.setEnabled(goal.is_completed)
        self._archive_button.setEnabled(goal.is_active or goal.is_completed)
        self._restore_button.setEnabled(goal.is_archived)

    def _on_create(self) -> None:
        dialog = GoalDialog(self._service, parent=self)
        if dialog.exec() == GoalDialog.DialogCode.Accepted:
            self._changed()

    def _on_view_tasks(self) -> None:
        goal = self._selected_goal()
        if goal is None:
            return
        dialog = LinkedTasksDialog(self._service, goal, self)
        dialog.view_tasks_requested.connect(self.view_tasks_requested.emit)
        dialog.exec()

    def _on_edit(self) -> None:
        goal = self._selected_goal()
        if goal is None:
            return
        dialog = GoalDialog(self._service, goal, self)
        if dialog.exec() == GoalDialog.DialogCode.Accepted:
            self._changed()

    def _run_action(self, action) -> None:
        goal = self._selected_goal()
        if goal is None:
            return
        try:
            action(goal.id)
        except (GoalServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "操作失败", str(exc))
            return
        self._changed()

    def _on_delete(self) -> None:
        goal = self._selected_goal()
        if goal is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("删除目标")
        box.setText(f"确定要删除目标「{goal.title}」吗？")
        box.setInformativeText("删除后无法恢复。")
        delete_button = box.addButton("删除", QMessageBox.ButtonRole.DestructiveRole)
        cancel_button = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() is not delete_button:
            return
        try:
            self._service.delete_goal(goal.id)
        except (GoalServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        self._changed()

    def _changed(self) -> None:
        self.refresh()
        self.goals_changed.emit()