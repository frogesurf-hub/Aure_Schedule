"""Interactive task dependency workflow page."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.task import (
    TASK_VIEW_STATUS_LABELS,
    TaskViewStatus,
    importance_label,
)
from app.services.task_service import TaskServiceError, TaskValidationError
from app.services.workflow_service import WorkflowError, WorkflowService
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl
from app.ui.widgets.taxonomy_controls import TaxonomyFilterBar
from app.ui.widgets.workflow_graphics import (
    WorkflowEdgeItem,
    WorkflowNodeItem,
    WorkflowScene,
    WorkflowView,
)
from app.utils.logger import get_logger

logger = get_logger("ui.pages.workflow_page")


class WorkflowPage(QWidget):
    """A visual editor backed by real tasks and real dependency records."""

    tasks_changed = Signal()
    dependencies_changed = Signal()

    def __init__(
        self,
        workflow_service: WorkflowService,
        task_service,
        dependency_service,
        parent: QWidget | None = None,
        *,
        recurring_service=None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__(parent)
        self._workflow = workflow_service
        self._tasks = task_service
        self._dependencies = dependency_service
        self._recurring = recurring_service
        self._scale_manager = scale_manager
        self._snapshot = None
        self._info_by_id = {}
        self._recurrence_rule_names: dict[int, str] = {}
        self._canvas_ids: set[int] = set()
        self._visible_canvas_ids: set[int] = set()
        self._restored_view_state = False
        self._view_save_timer = QTimer(self)
        self._view_save_timer.setSingleShot(True)
        self._view_save_timer.setInterval(450)
        self._view_save_timer.timeout.connect(self._save_view_state)
        self._build_ui()
        self.refresh()

    # ---------- construction ----------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(spx(28), spx(24), spx(28), spx(20))
        layout.setSpacing(spx(10))

        header = QHBoxLayout()
        title = QLabel("任务工作流")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        self._toggle_candidates = QPushButton("隐藏候选区")
        self._toggle_candidates.clicked.connect(self._toggle_candidate_panel)
        header.addWidget(self._toggle_candidates)
        self._toggle_details = QPushButton("隐藏详情区")
        self._toggle_details.clicked.connect(self._toggle_detail_panel)
        header.addWidget(self._toggle_details)
        if self._scale_manager is not None:
            header.addSpacing(spx(8))
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        toolbar = QHBoxLayout()
        direction = QLabel("连接方向：从前置任务拖向后续任务（A → B）")
        direction.setObjectName("mutedLabel")
        toolbar.addWidget(direction)
        toolbar.addStretch(1)
        self._remove_edge_button = QPushButton("解除依赖")
        self._remove_edge_button.setProperty("buttonStyle", "danger")
        self._remove_edge_button.setEnabled(False)
        self._remove_edge_button.clicked.connect(self._remove_selected_edge)
        toolbar.addWidget(self._remove_edge_button)
        self._locate_button = QPushButton("定位选中")
        self._locate_button.setEnabled(False)
        self._locate_button.clicked.connect(self._locate_selected)
        toolbar.addWidget(self._locate_button)
        self._fit_button = QPushButton("适应全部")
        self._fit_button.clicked.connect(self._fit_all)
        toolbar.addWidget(self._fit_button)
        self._reset_zoom_button = QPushButton("恢复 100%")
        self._reset_zoom_button.clicked.connect(self._reset_zoom)
        toolbar.addWidget(self._reset_zoom_button)
        self._layout_button = QPushButton("自动整理")
        self._layout_button.setProperty("buttonStyle", "primary")
        self._layout_button.clicked.connect(self._auto_layout)
        toolbar.addWidget(self._layout_button)
        layout.addLayout(toolbar)

        self._taxonomy_filter = TaxonomyFilterBar()
        self._taxonomy_filter.set_clear_button_visible(False)
        self._taxonomy_filter.filters_changed.connect(self._apply_filters)
        layout.addWidget(self._taxonomy_filter)

        extra_filters = QHBoxLayout()
        extra_filters.addWidget(QLabel("目标"))
        self._goal_combo = QComboBox()
        self._goal_combo.addItem("全部目标", None)
        self._goal_combo.currentIndexChanged.connect(self._apply_filters)
        extra_filters.addWidget(self._goal_combo)
        extra_filters.addWidget(QLabel("状态"))
        self._status_combo = QComboBox()
        self._status_combo.addItem("全部状态", None)
        for status in (
            TaskViewStatus.INCOMPLETE,
            TaskViewStatus.DELAYED,
            TaskViewStatus.OVERDUE,
            TaskViewStatus.COMPLETED,
        ):
            self._status_combo.addItem(
                TASK_VIEW_STATUS_LABELS[status], status.value
            )
        self._status_combo.currentIndexChanged.connect(self._apply_filters)
        extra_filters.addWidget(self._status_combo)
        extra_filters.addWidget(QLabel("逾期"))
        self._overdue_combo = QComboBox()
        self._overdue_combo.addItem("全部", None)
        self._overdue_combo.addItem("仅逾期", True)
        self._overdue_combo.addItem("排除逾期", False)
        self._overdue_combo.currentIndexChanged.connect(self._apply_filters)
        extra_filters.addWidget(self._overdue_combo)
        self._show_recurrence = QCheckBox("显示周期实例")
        self._show_recurrence.setToolTip(
            "包含真实生成的周期任务实例；它们仍需满足关键词、分类、"
            "标签、目标、状态和逾期筛选。周期规则模板不会成为节点。"
        )
        self._show_recurrence.toggled.connect(self._apply_filters)
        extra_filters.addWidget(self._show_recurrence)
        self._clear_filter_button = QPushButton("一键清除筛选")
        self._clear_filter_button.clicked.connect(self._clear_filters)
        extra_filters.addWidget(self._clear_filter_button)
        extra_filters.addStretch(1)
        layout.addLayout(extra_filters)

        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._candidate_panel = self._build_candidate_panel()
        self._scene = WorkflowScene(self)
        self._view = WorkflowView(self._scene)
        self._view.setObjectName("workflowGraph")
        self._detail_panel = self._build_detail_panel()
        self._splitter.addWidget(self._candidate_panel)
        self._splitter.addWidget(self._view)
        self._splitter.addWidget(self._detail_panel)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setStretchFactor(2, 0)
        self._splitter.setSizes([spx(230), spx(700), spx(255)])
        layout.addWidget(self._splitter, 1)

        status_row = QHBoxLayout()
        self._status_label = QLabel("就绪")
        self._status_label.setObjectName("mutedLabel")
        status_row.addWidget(self._status_label, 1)
        self._zoom_label = QLabel("100%")
        self._zoom_label.setObjectName("faintLabel")
        status_row.addWidget(self._zoom_label)
        layout.addLayout(status_row)

        self._scene.node_moved.connect(self._on_node_moved)
        self._scene.node_activated.connect(self._edit_task)
        self._scene.dependency_requested.connect(self._on_dependency_requested)
        self._scene.connection_rejected.connect(
            self._status_label.setText
        )
        self._scene.node_remove_requested.connect(self._remove_node)
        self._scene.edge_remove_requested.connect(self._confirm_remove_edge)
        self._view.auto_layout_requested.connect(self._auto_layout)
        self._scene.selection_context_changed.connect(
            self._on_scene_selection_changed
        )
        self._view.zoom_changed.connect(self._on_zoom_changed)
        self._view.horizontalScrollBar().valueChanged.connect(
            self._schedule_view_state_save
        )
        self._view.verticalScrollBar().valueChanged.connect(
            self._schedule_view_state_save
        )

        for sequence, callback in (
            (QKeySequence("Ctrl+F"), self._taxonomy_filter.focus_keyword),
            (QKeySequence("Ctrl+0"), self._reset_zoom),
        ):
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)

    def _build_candidate_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("workflowSidePanel")
        box = QVBoxLayout(panel)
        heading = QLabel("任务候选")
        heading.setObjectName("sectionTitle")
        box.addWidget(heading)
        hint = QLabel("双击任务，或选中后加入画布。")
        hint.setObjectName("faintLabel")
        hint.setWordWrap(True)
        box.addWidget(hint)
        self._candidate_list = QListWidget()
        self._candidate_list.setObjectName("workflowCandidateList")
        self._candidate_list.itemSelectionChanged.connect(
            self._update_candidate_button
        )
        self._candidate_list.itemDoubleClicked.connect(
            lambda _item: self._add_selected_candidate()
        )
        box.addWidget(self._candidate_list, 1)
        self._add_button = QPushButton("添加到画布")
        self._add_button.setProperty("buttonStyle", "primary")
        self._add_button.setEnabled(False)
        self._add_button.clicked.connect(self._add_selected_candidate)
        box.addWidget(self._add_button)
        return panel

    def _build_detail_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("workflowSidePanel")
        box = QVBoxLayout(panel)
        heading = QLabel("任务详情")
        heading.setObjectName("sectionTitle")
        box.addWidget(heading)
        self._detail_title = QLabel("请选择一个任务节点")
        self._detail_title.setObjectName("cardTitle")
        self._detail_title.setWordWrap(True)
        box.addWidget(self._detail_title)
        self._detail_text = QLabel("")
        self._detail_text.setObjectName("mutedLabel")
        self._detail_text.setWordWrap(True)
        self._detail_text.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        box.addWidget(self._detail_text)
        box.addStretch(1)
        self._edit_button = QPushButton("编辑任务")
        self._edit_button.setEnabled(False)
        self._edit_button.clicked.connect(self._edit_selected_task)
        box.addWidget(self._edit_button)
        self._locate_predecessor_button = QPushButton("定位前置任务")
        self._locate_predecessor_button.setEnabled(False)
        self._locate_predecessor_button.clicked.connect(
            lambda: self._locate_related(predecessors=True)
        )
        box.addWidget(self._locate_predecessor_button)
        self._locate_successor_button = QPushButton("定位后续任务")
        self._locate_successor_button.setEnabled(False)
        self._locate_successor_button.clicked.connect(
            lambda: self._locate_related(predecessors=False)
        )
        box.addWidget(self._locate_successor_button)
        self._remove_node_button = QPushButton("从画布移除")
        self._remove_node_button.setProperty("buttonStyle", "danger")
        self._remove_node_button.setEnabled(False)
        self._remove_node_button.clicked.connect(self._remove_selected_node)
        box.addWidget(self._remove_node_button)
        return panel

    # ---------- refresh and filtering ----------

    def refresh(self) -> None:
        try:
            snapshot = self._workflow.load_snapshot()
            layout_check = self._workflow.analyze_layout(snapshot)
            if self._workflow.ensure_canvas_positions(snapshot) is not None:
                snapshot = self._workflow.load_snapshot()
                layout_check = self._workflow.analyze_layout(snapshot)
            rule_names = self._load_recurrence_rule_names(snapshot)
        except (WorkflowError, TaskServiceError, DatabaseError) as exc:
            logger.exception("工作流加载失败")
            self._status_label.setText(f"加载失败：{exc}")
            return

        self._snapshot = snapshot
        self._info_by_id = {info.task_id: info for info in snapshot.tasks}
        self._recurrence_rule_names = rule_names
        self._canvas_ids = self._workflow.canvas_task_ids(snapshot)
        self._refresh_filter_options()
        positions = {
            task_id: (position.x, position.y)
            for task_id, position in snapshot.positions.items()
            if task_id in self._canvas_ids
        }
        nodes = {
            task_id: self._info_by_id[task_id]
            for task_id in self._canvas_ids
            if task_id in self._info_by_id
        }
        self._scene.set_graph(nodes, snapshot.edges, positions)
        self._apply_filters()
        if layout_check.cyclic_task_ids:
            count = len(layout_check.cyclic_task_ids)
            self._status_label.setText(
                f"警告：检测到历史异常循环关系（{count} 个节点）；数据未被修改。"
            )
        if not self._restored_view_state:
            self._restore_view_state(snapshot.view_state)
            self._restored_view_state = True
        self._on_scene_selection_changed()

    def refresh_taxonomy(self) -> None:
        self.refresh()

    def _load_recurrence_rule_names(self, snapshot) -> dict[int, str]:
        if self._recurring is None:
            return {}
        rule_ids = {
            int(info.task.recurrence_rule_id)
            for info in snapshot.tasks
            if info.task.recurrence_rule_id is not None
        }
        if not rule_ids:
            return {}
        return {
            int(rule.id): rule.title
            for rule in self._recurring.list_rules(include_archived=True)
            if rule.id is not None and int(rule.id) in rule_ids
        }

    def _refresh_filter_options(self) -> None:
        taxonomy = self._tasks.taxonomy
        if taxonomy is not None:
            self._taxonomy_filter.set_options(
                taxonomy.list_categories(), taxonomy.list_tags()
            )
        else:
            self._taxonomy_filter.set_options((), ())

        selected_goal = self._goal_combo.currentData()
        goals = {}
        for info in self._info_by_id.values():
            for goal in info.goals:
                if goal.id is not None:
                    goals[int(goal.id)] = goal
        self._goal_combo.blockSignals(True)
        self._goal_combo.clear()
        self._goal_combo.addItem("全部目标", None)
        for goal_id, goal in sorted(
            goals.items(), key=lambda pair: pair[1].title.casefold()
        ):
            self._goal_combo.addItem(goal.title, goal_id)
        index = self._goal_combo.findData(selected_goal)
        self._goal_combo.setCurrentIndex(max(0, index))
        self._goal_combo.blockSignals(False)

    def _matches_filters(
        self, info, *, apply_recurrence_switch: bool = True
    ) -> bool:
        task = info.task
        if (
            apply_recurrence_switch and task.is_recurrence_instance
            and not self._show_recurrence.isChecked()
        ):
            return False

        keyword = self._taxonomy_filter.keyword.casefold()
        if keyword:
            searchable = [
                task.title,
                task.description,
                info.category_name or "未分类",
                *info.tag_names,
                self._recurrence_rule_names.get(
                    task.recurrence_rule_id, ""
                ),
                *(goal.title for goal in info.goals),
            ]
            if not any(keyword in str(value).casefold() for value in searchable):
                return False

        category_id = self._taxonomy_filter.category_filter
        if category_id is not None:
            if category_id == 0 and task.category_id is not None:
                return False
            if category_id > 0 and task.category_id != category_id:
                return False

        selected_tags = self._taxonomy_filter.selected_tag_ids
        if selected_tags and not selected_tags.intersection(task.tag_ids):
            return False

        goal_id = self._goal_combo.currentData()
        if goal_id is not None and int(goal_id) not in {
            int(goal.id) for goal in info.goals if goal.id is not None
        }:
            return False

        now = self._tasks.current_time()
        status = self._status_combo.currentData()
        if status is not None and task.view_status(now).value != status:
            return False
        overdue = self._overdue_combo.currentData()
        if overdue is not None and task.is_overdue(now) is not bool(overdue):
            return False
        return True

    def _apply_filters(self, *_args) -> None:
        if self._snapshot is None:
            return
        other_matching = {
            task_id
            for task_id, info in self._info_by_id.items()
            if self._matches_filters(info, apply_recurrence_switch=False)
        }
        recurrence_ids = {
            task_id for task_id, info in self._info_by_id.items()
            if info.task.is_recurrence_instance
        }
        self._show_recurrence.setText(
            f"显示周期实例（{len(recurrence_ids)}）"
        )
        matching = set(other_matching)
        if not self._show_recurrence.isChecked():
            matching.difference_update(recurrence_ids)
        self._visible_canvas_ids = self._canvas_ids.intersection(matching)
        for task_id, node in self._scene.node_items.items():
            node.setVisible(task_id in self._visible_canvas_ids)
        for edge, item in self._scene.edge_items.items():
            item.setVisible(
                edge[0] in self._visible_canvas_ids
                and edge[1] in self._visible_canvas_ids
            )

        self._candidate_list.clear()
        candidates = sorted(
            (
                info for task_id, info in self._info_by_id.items()
                if task_id not in self._canvas_ids and task_id in matching
            ),
            key=lambda info: (
                info.task.recurrence_occurrence_date
                or info.task.due_date,
                info.task.due_time is None,
                info.task.due_time,
                info.task_id,
            ),
        )
        for info in candidates:
            item = QListWidgetItem(self._format_candidate_text(info))
            item.setData(Qt.ItemDataRole.UserRole, info.task_id)
            item.setToolTip(self._format_candidate_text(info))
            self._candidate_list.addItem(item)
        self._update_candidate_button()
        off_canvas_recurrence = recurrence_ids - self._canvas_ids
        visible_recurrence = off_canvas_recurrence.intersection(matching)
        recurrence_hidden_by_other = off_canvas_recurrence - other_matching
        hidden = len(self._canvas_ids - self._visible_canvas_ids)
        visible_edges = sum(
            1 for edge in self._snapshot.edges
            if edge[0] in self._visible_canvas_ids
            and edge[1] in self._visible_canvas_ids
        )
        message = (
            f"画布 {len(self._visible_canvas_ids)} 个节点 / {visible_edges} 条依赖"
        )
        if hidden:
            message += f"；当前筛选隐藏了 {hidden} 个节点"
        if self._show_recurrence.isChecked():
            message += f"；周期候选 {len(visible_recurrence)} 个"
            if recurrence_hidden_by_other:
                message += (
                    f"（另有 {len(recurrence_hidden_by_other)} 个被其他筛选隐藏）"
                )
        elif recurrence_ids:
            message += f"；已隐藏 {len(recurrence_ids)} 个周期实例"
        self._status_label.setText(message)

    def _format_candidate_text(self, info) -> str:
        task = info.task
        if not task.is_recurrence_instance:
            completed = " · 已完成" if task.is_completed else ""
            return (
                f"{task.title}\n"
                f"截止日期 {task.due_date.isoformat()}{completed}"
            )
        occurrence = task.recurrence_occurrence_date or task.due_date
        rule_name = self._recurrence_rule_names.get(
            int(task.recurrence_rule_id),
            f"规则 #{task.recurrence_rule_id}",
        )
        completed = " · 已完成" if task.is_completed else ""
        return (
            f"{task.title}\n"
            f"实例日期 {occurrence.isoformat()} · 周期实例{completed}\n"
            f"所属规则：{rule_name}"
        )

    def _clear_filters(self) -> None:
        self._taxonomy_filter.blockSignals(True)
        self._taxonomy_filter.clear_filters()
        self._taxonomy_filter.blockSignals(False)
        for combo in (
            self._goal_combo, self._status_combo, self._overdue_combo
        ):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self._show_recurrence.blockSignals(True)
        self._show_recurrence.setChecked(False)
        self._show_recurrence.blockSignals(False)
        self._apply_filters()

    # ---------- graph mutations ----------

    def _add_selected_candidate(self) -> None:
        item = self._candidate_list.currentItem()
        if item is None:
            return
        task_id = int(item.data(Qt.ItemDataRole.UserRole))
        center = self._view.mapToScene(self._view.viewport().rect().center())
        offset = float(len(self._canvas_ids) % 7) * 28.0
        try:
            self._workflow.add_task_to_canvas(
                task_id, center.x() + offset, center.y() + offset
            )
        except (WorkflowError, TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "无法加入画布", str(exc))
            return
        self.refresh()
        self._select_and_center(task_id)

    def _on_node_moved(self, task_id: int, x: float, y: float) -> None:
        try:
            self._workflow.save_position(task_id, x, y)
        except (WorkflowError, TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "位置保存失败", str(exc))
            self.refresh()
            return
        self._status_label.setText(f"已保存任务 #{task_id} 的画布位置")

    def _on_dependency_requested(
        self, predecessor_id: int, successor_id: int
    ) -> None:
        try:
            self._workflow.add_dependency(predecessor_id, successor_id)
        except (WorkflowError, TaskValidationError, TaskServiceError,
                DatabaseError) as exc:
            QMessageBox.warning(self, "无法建立依赖", str(exc))
            self._status_label.setText(str(exc))
            return
        self.refresh()
        self.dependencies_changed.emit()
        self._status_label.setText(
            f"已建立依赖：任务 #{predecessor_id} → 任务 #{successor_id}"
        )

    def _confirm_remove_edge(
        self, predecessor_id: int, successor_id: int
    ) -> None:
        predecessor = self._info_by_id.get(predecessor_id)
        successor = self._info_by_id.get(successor_id)
        if predecessor is None or successor is None:
            return
        answer = QMessageBox.question(
            self,
            "解除任务依赖",
            (
                f"是否解除“{predecessor.task.title} → "
                f"{successor.task.title}”的前置关系？\n"
                "任务本身不会被删除。"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            removed = self._workflow.remove_dependency(
                predecessor_id, successor_id
            )
        except (WorkflowError, TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "解除失败", str(exc))
            return
        self.refresh()
        if removed:
            self.dependencies_changed.emit()
            self._status_label.setText("依赖已解除；两个任务均保留。")
        else:
            self._status_label.setText("该依赖已不存在，画布已刷新。")

    def _remove_selected_edge(self) -> None:
        edge = self._selected_edge()
        if edge is not None:
            self._confirm_remove_edge(edge[0], edge[1])

    def _remove_node(self, task_id: int) -> None:
        info = self._info_by_id.get(int(task_id))
        if info is None:
            return
        answer = QMessageBox.question(
            self,
            "从画布移除",
            f"从画布移除“{info.task.title}”？任务本身不会被删除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._workflow.remove_task_from_canvas(task_id)
        except (WorkflowError, TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "无法移除", str(exc))
            return
        self.refresh()

    def _remove_selected_node(self) -> None:
        task_id = self._selected_task_id()
        if task_id is not None:
            self._remove_node(task_id)

    # ---------- edit and selection ----------

    def _edit_task(self, task_id: int) -> None:
        task = self._tasks.get_task(int(task_id))
        if task is None:
            QMessageBox.warning(self, "无法编辑", "任务不存在，可能已被删除。")
            self.refresh()
            return
        dialog = TaskDialog(
            self._tasks,
            task=task,
            parent=self,
            dependency_service=self._dependencies,
            recurring_service=self._recurring,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh()
            self.tasks_changed.emit()

    def _edit_selected_task(self) -> None:
        task_id = self._selected_task_id()
        if task_id is not None:
            self._edit_task(task_id)

    def _selected_task_id(self) -> int | None:
        for item in self._scene.selectedItems():
            if isinstance(item, WorkflowNodeItem):
                return int(item.task_id)
        return None

    def _selected_edge(self) -> tuple[int, int] | None:
        for item in self._scene.selectedItems():
            if isinstance(item, WorkflowEdgeItem):
                return int(item.predecessor_id), int(item.successor_id)
        return None

    def _on_scene_selection_changed(self, *_args) -> None:
        task_id = self._selected_task_id()
        edge = self._selected_edge()
        self._remove_edge_button.setEnabled(edge is not None)
        self._locate_button.setEnabled(task_id is not None)
        enabled = task_id is not None
        for button in (
            self._edit_button,
            self._remove_node_button,
        ):
            button.setEnabled(enabled)
        if task_id is None:
            self._detail_title.setText(
                "已选择一条依赖" if edge is not None else "请选择一个任务节点"
            )
            self._detail_text.setText(
                "可按 Delete 或使用“解除依赖”。" if edge else ""
            )
            self._locate_predecessor_button.setEnabled(False)
            self._locate_successor_button.setEnabled(False)
            return
        info = self._info_by_id.get(task_id)
        if info is None:
            return
        task = info.task
        now = self._tasks.current_time()
        status = TASK_VIEW_STATUS_LABELS[task.view_status(now)]
        deadline = task.due_date.isoformat()
        if task.due_time is not None:
            deadline += f" {task.due_time.strftime('%H:%M')}"
        category = info.category_name or "未分类"
        tags = "、".join(info.tag_names) or "无"
        goals = "、".join(goal.title for goal in info.goals) or "无"
        summary = info.dependency_summary
        predecessor_count = (
            summary.predecessor_total if summary is not None else 0
        )
        successor_count = summary.successor_total if summary is not None else 0
        recurrence = (
            f"是（规则 #{task.recurrence_rule_id}）"
            if task.is_recurrence_instance else "否"
        )
        self._detail_title.setText(task.title)
        self._detail_text.setText(
            f"状态：{status}\n"
            f"截止：{deadline}\n"
            f"优先级：{importance_label(task.importance)}\n"
            f"分类：{category}\n"
            f"标签：{tags}\n"
            f"所属目标：{goals}\n"
            f"周期实例：{recurrence}\n"
            f"前置任务：{predecessor_count} 个\n"
            f"后续任务：{successor_count} 个"
        )
        self._locate_predecessor_button.setEnabled(predecessor_count > 0)
        self._locate_successor_button.setEnabled(successor_count > 0)

    def _locate_selected(self) -> None:
        task_id = self._selected_task_id()
        if task_id is not None:
            self._view.center_on_task(task_id)

    def _select_and_center(self, task_id: int) -> None:
        node = self._scene.node_items.get(int(task_id))
        if node is None:
            return
        self._scene.clearSelection()
        node.setSelected(True)
        self._view.center_on_task(task_id)

    def _locate_related(self, *, predecessors: bool) -> None:
        task_id = self._selected_task_id()
        if task_id is None or self._snapshot is None:
            return
        related = sorted(
            predecessor_id if predecessors else successor_id
            for predecessor_id, successor_id in self._snapshot.edges
            if (successor_id == task_id if predecessors else predecessor_id == task_id)
        )
        visible = [item for item in related if item in self._visible_canvas_ids]
        if not visible:
            QMessageBox.information(
                self,
                "任务当前不可见",
                "相关任务被当前筛选隐藏，请先清除筛选或显示周期实例。",
            )
            return
        self._select_and_center(visible[0])

    # ---------- view operations ----------

    def _fit_all(self) -> None:
        self._view.fit_all()
        self._on_zoom_changed(self._view.current_zoom)

    def _reset_zoom(self) -> None:
        self._view.reset_zoom()
        self._on_zoom_changed(self._view.current_zoom)

    def _auto_layout(self) -> None:
        if self._snapshot is None:
            return
        try:
            result = self._workflow.auto_layout(self._snapshot)
        except (WorkflowError, TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "自动整理失败", str(exc))
            return
        self.refresh()
        self._fit_all()
        if result.cyclic_task_ids:
            QMessageBox.warning(
                self,
                "发现历史异常依赖",
                (
                    "检测到循环关系，异常节点已放入单独区域。"
                    "工作流未自动修改任何依赖数据。"
                ),
            )

    def _schedule_view_state_save(self, *_args) -> None:
        try:
            self._view_save_timer.start()
        except RuntimeError:
            # Scroll bars may emit while Qt tears down their parent view.
            pass

    def _on_zoom_changed(self, zoom: float) -> None:
        self._zoom_label.setText(f"{round(float(zoom) * 100)}%")
        self._schedule_view_state_save()

    def _restore_view_state(self, state) -> None:
        if state is None:
            if self._scene.node_items:
                self._view.fit_all()
            return
        set_zoom = getattr(self._view, "set_zoom", None)
        if callable(set_zoom):
            set_zoom(state.zoom)
        else:
            self._view.reset_zoom()
            self._view.scale(state.zoom, state.zoom)
        self._view.centerOn(state.center_x, state.center_y)
        self._zoom_label.setText(f"{round(state.zoom * 100)}%")

    def _save_view_state(self) -> None:
        if not self._restored_view_state:
            return
        center = self._view.mapToScene(self._view.viewport().rect().center())
        try:
            self._workflow.save_view_state(
                self._view.current_zoom, center.x(), center.y()
            )
        except (WorkflowError, TaskServiceError, DatabaseError):
            logger.exception("工作流视图状态保存失败")

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        """Flush the debounced zoom/center update before navigation or exit."""
        if self._view_save_timer.isActive():
            self._view_save_timer.stop()
        self._save_view_state()
        super().hideEvent(event)

    def _toggle_candidate_panel(self) -> None:
        visible = not self._candidate_panel.isVisible()
        self._candidate_panel.setVisible(visible)
        self._toggle_candidates.setText(
            "隐藏候选区" if visible else "显示候选区"
        )

    def _toggle_detail_panel(self) -> None:
        visible = not self._detail_panel.isVisible()
        self._detail_panel.setVisible(visible)
        self._toggle_details.setText("隐藏详情区" if visible else "显示详情区")

    def _update_candidate_button(self) -> None:
        self._add_button.setEnabled(self._candidate_list.currentItem() is not None)

    def apply_ui_scale(self) -> None:
        self._title_rule.apply_ui_scale()
        self._splitter.setSizes([spx(230), spx(700), spx(255)])
        apply_scale = getattr(self._scene, "apply_ui_scale", None)
        if callable(apply_scale):
            apply_scale()

