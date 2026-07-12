"""周期任务页（v0.6 展示优化）：以“规则”为单位管理，不铺开实例。

一条持续一年的每日规则在这里只显示一行，而不是 365 条任务。
实例按需通过“查看近期实例”查看。
"""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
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
from app.models.goal import Goal
from app.models.recurrence import (
    RECURRENCE_STATUS_LABELS,
    RecurrenceRule,
    RecurrenceStatus,
    recurrence_summary,
)
from app.services.recurring_task_service import RecurringTaskService
from app.services.task_service import TaskService, TaskServiceError
from app.ui.dialogs.recurring_delete_dialog import RecurringDeleteDialog
from app.ui.dialogs.recent_instances_dialog import RecentInstancesDialog
from app.ui.dialogs.recurrence_rule_dialog import RecurrenceRuleDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl

_COLUMNS = (
    "状态", "标题", "重复", "开始日期", "结束日期",
    "下次发生", "计划时间", "截止", "关联目标", "实例数",
)

# 状态筛选项
_STATUS_FILTERS = (
    ("all", "全部", None),
    ("active", "进行中", RecurrenceStatus.ACTIVE),
    ("paused", "已暂停", RecurrenceStatus.PAUSED),
    ("archived", "已归档", RecurrenceStatus.ARCHIVED),
)

# 排序键
_SORT_NEXT = "next"
_SORT_CREATED = "created"
_SORT_TITLE = "title"


def _goal_summary(goals: list[Goal]) -> str:
    if not goals:
        return "—"
    if len(goals) == 1:
        return goals[0].title
    return f"{goals[0].title} +{len(goals) - 1}"


def _due_summary(rule: RecurrenceRule) -> str:
    if rule.due_offset_days == 0:
        base = "当天"
    else:
        base = f"+{rule.due_offset_days} 天"
    if rule.due_time is not None:
        base += f" {rule.due_time:%H:%M}"
    return base


class RecurringTasksPage(QWidget):
    """周期任务管理页；规则变化后发 rules_changed。"""

    rules_changed = Signal()
    delete_succeeded = Signal(str)
    go_to_calendar = Signal(object)   # date

    def __init__(
        self,
        recurring_service: RecurringTaskService,
        task_service: TaskService,
        parent: QWidget | None = None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__(parent)
        self._recurring = recurring_service
        self._service = task_service
        self._scale_manager = scale_manager
        self._rules: list[RecurrenceRule] = []
        self._next_days: dict[int, object] = {}
        self._descending = False
        self._build_ui()
        self.refresh()

    # ---------- 构建 ----------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("周期任务")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        new_btn = QPushButton("新建周期任务")
        new_btn.setProperty("buttonStyle", "primary")
        new_btn.clicked.connect(self._on_create)
        header.addWidget(new_btn)
        if self._scale_manager is not None:
            header.addSpacing(10)
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(7)
        toolbar.addWidget(QLabel("状态"))
        self._status_combo = QComboBox()
        for key, label, _status in _STATUS_FILTERS:
            self._status_combo.addItem(label, key)
        self._status_combo.currentIndexChanged.connect(
            lambda _i: self.refresh()
        )
        toolbar.addWidget(self._status_combo)

        toolbar.addSpacing(5)
        toolbar.addWidget(QLabel("排序"))
        self._sort_combo = QComboBox()
        self._sort_combo.addItem("下次发生", _SORT_NEXT)
        self._sort_combo.addItem("创建时间", _SORT_CREATED)
        self._sort_combo.addItem("标题", _SORT_TITLE)
        self._sort_combo.currentIndexChanged.connect(lambda _i: self.refresh())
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
        layout.addLayout(toolbar)

        actions = QHBoxLayout()
        actions.setSpacing(7)
        actions.addStretch(1)
        self._edit_btn = QPushButton("编辑规则")
        self._edit_btn.clicked.connect(self._on_edit)
        self._pause_btn = QPushButton("暂停")
        self._pause_btn.clicked.connect(
            lambda: self._apply(self._recurring.pause_rule)
        )
        self._resume_btn = QPushButton("恢复")
        self._resume_btn.clicked.connect(
            lambda: self._apply(self._recurring.resume_rule)
        )
        self._archive_btn = QPushButton("归档")
        self._archive_btn.clicked.connect(
            lambda: self._apply(self._recurring.archive_rule)
        )
        self._restore_btn = QPushButton("恢复归档")
        self._restore_btn.clicked.connect(
            lambda: self._apply(self._recurring.restore_rule)
        )
        self._instances_btn = QPushButton("查看近期实例")
        self._instances_btn.clicked.connect(self._on_show_instances)
        self._delete_btn = QPushButton("永久删除")
        self._delete_btn.setObjectName("permanentDeleteButton")
        self._delete_btn.setProperty("buttonStyle", "danger")
        self._delete_btn.setDefault(False)
        self._delete_btn.setAutoDefault(False)
        self._delete_btn.clicked.connect(self._on_permanent_delete)

        for button in (
            self._edit_btn, self._pause_btn, self._resume_btn,
            self._archive_btn, self._restore_btn, self._instances_btn,
            self._delete_btn,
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
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self._table.itemSelectionChanged.connect(self._update_buttons)
        self._table.doubleClicked.connect(lambda _i: self._on_edit())

        empty_widget = QWidget()
        empty_box = QVBoxLayout(empty_widget)
        empty_label = QLabel("暂无周期任务规则，点击右上角新建。")
        empty_label.setObjectName("emptyLabel")
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_box.addStretch(1)
        empty_box.addWidget(empty_label)
        empty_box.addStretch(1)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._table)
        self._stack.addWidget(empty_widget)
        layout.addWidget(self._stack, 1)
        self.apply_ui_scale()

    def apply_ui_scale(self) -> None:
        self._table.verticalHeader().setDefaultSectionSize(spx(36))
        self._table.setColumnWidth(1, spx(180))
        self._title_rule.apply_ui_scale()

    # ---------- 数据 ----------

    def _current_status(self) -> RecurrenceStatus | None:
        key = self._status_combo.currentData()
        for item_key, _label, status in _STATUS_FILTERS:
            if item_key == key:
                return status
        return None

    def _update_direction_button(self) -> None:
        self._direction_btn.setText("↓ 降序" if self._descending else "↑ 升序")

    def _on_direction_toggled(self) -> None:
        self._descending = not self._descending
        self._update_direction_button()
        self.refresh()

    def refresh(self) -> None:
        status = self._current_status()
        rules = self._recurring.list_rules(include_archived=True)
        if status is not None:
            rules = [rule for rule in rules if rule.status is status]

        today = self._service.current_time().date()
        self._next_days = {
            rule.id: self._recurring.next_occurrence(rule, today)
            for rule in rules
        }
        rules = self._sorted(rules)
        self._rules = rules

        rule_ids = [rule.id for rule in rules]
        goals = self._recurring.goals_for_rules(rule_ids)
        counts = self._recurring.instance_counts(rule_ids)

        self._table.clearSelection()
        self._table.setRowCount(len(rules))
        for row, rule in enumerate(rules):
            next_day = self._next_days.get(rule.id)
            values = (
                RECURRENCE_STATUS_LABELS[rule.status],
                rule.title,
                recurrence_summary(rule),
                rule.start_date.isoformat(),
                rule.end_date.isoformat() if rule.end_date else "—",
                next_day.isoformat() if next_day else "—",
                f"{rule.planned_time:%H:%M}" if rule.planned_time else "未定时",
                _due_summary(rule),
                _goal_summary(goals.get(rule.id, [])),
                str(counts.get(rule.id, 0)),
            )
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setFlags(
                    Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                )
                self._table.setItem(row, col, item)
        self._count_label.setText(f"共 {len(rules)} 条")
        self._stack.setCurrentIndex(0 if rules else 1)
        self._update_buttons()

    def _sorted(self, rules: list[RecurrenceRule]) -> list[RecurrenceRule]:
        key = self._sort_combo.currentData()
        far = date.max
        if key == _SORT_TITLE:
            rules.sort(key=lambda r: r.title, reverse=self._descending)
        elif key == _SORT_CREATED:
            rules.sort(key=lambda r: (r.created_at, r.id),
                       reverse=self._descending)
        else:  # next occurrence；无下次发生的排在最后（升序时）
            rules.sort(
                key=lambda r: (self._next_days.get(r.id) or far, r.id),
                reverse=self._descending,
            )
        return rules

    def _selected_rule(self) -> RecurrenceRule | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        index = rows[0].row()
        return self._rules[index] if 0 <= index < len(self._rules) else None

    def _update_buttons(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            for button in (
                self._edit_btn, self._pause_btn, self._resume_btn,
                self._archive_btn, self._restore_btn, self._instances_btn,
                self._delete_btn,
            ):
                button.setEnabled(False)
            return
        status = rule.status
        self._instances_btn.setEnabled(True)
        self._edit_btn.setEnabled(status is not RecurrenceStatus.ARCHIVED)
        self._delete_btn.setEnabled(True)
        self._pause_btn.setEnabled(status is RecurrenceStatus.ACTIVE)
        self._resume_btn.setEnabled(status is RecurrenceStatus.PAUSED)
        self._archive_btn.setEnabled(status is not RecurrenceStatus.ARCHIVED)
        self._restore_btn.setEnabled(status is RecurrenceStatus.ARCHIVED)

    # ---------- 外部定位 ----------

    def select_rule(self, rule_id: int) -> None:
        """按 rule_id 选中对应规则（用于“查看所属规则”跳转定位）。"""
        for row, rule in enumerate(self._rules):
            if rule.id == rule_id:
                self._table.selectRow(row)
                return
        # 当前筛选下不可见（例如已归档）时，切到“全部”再定位
        self._status_combo.setCurrentIndex(0)
        self.refresh()
        for row, rule in enumerate(self._rules):
            if rule.id == rule_id:
                self._table.selectRow(row)
                return

    # ---------- 操作 ----------

    def _apply(self, action) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        try:
            action(rule.id)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "操作失败", str(exc))
        self.refresh()
        self.rules_changed.emit()

    def _on_create(self) -> None:
        dialog = RecurrenceRuleDialog(self._recurring, self._service, parent=self)
        if dialog.exec() == RecurrenceRuleDialog.DialogCode.Accepted:
            self.refresh()
            self.rules_changed.emit()

    def _on_edit(self) -> None:
        rule = self._selected_rule()
        if rule is None or rule.status is RecurrenceStatus.ARCHIVED:
            return
        dialog = RecurrenceRuleDialog(
            self._recurring, self._service, rule=rule, parent=self
        )
        if dialog.exec() == RecurrenceRuleDialog.DialogCode.Accepted:
            self.refresh()
            self.rules_changed.emit()

    def _on_permanent_delete(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        try:
            preview = self._recurring.preview_delete_rule(rule.id)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "无法生成删除预览", str(exc))
            return

        dialog = RecurringDeleteDialog(preview, parent=self)
        if dialog.exec() != RecurringDeleteDialog.DialogCode.Accepted:
            return

        self._delete_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            result = self._recurring.delete_rule_permanently(rule.id)
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(
                self,
                "永久删除失败",
                f"{exc}\n\n数据未被部分删除；如已生成安全备份，备份会保留。",
            )
            self._update_buttons()
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.refresh()
        self.rules_changed.emit()
        self.delete_succeeded.emit(
            f"已永久删除周期任务及 {result.deleted_instances} 个实例。"
            f" 删除前备份已保存：{result.backup_path}"
        )

    def _on_show_instances(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        dialog = RecentInstancesDialog(
            self._service, self._recurring, rule, parent=self
        )
        dialog.go_to_calendar.connect(self._on_instance_go_calendar)
        dialog.instances_changed.connect(self._on_instances_changed)
        dialog.exec()

    def _on_instances_changed(self) -> None:
        self.refresh()
        self.rules_changed.emit()

    def _on_instance_go_calendar(self, day) -> None:
        self.go_to_calendar.emit(day)
