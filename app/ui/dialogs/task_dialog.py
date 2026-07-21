"""任务新建 / 编辑对话框；编辑时展示只读历史信息。"""
from __future__ import annotations

from PySide6.QtCore import QDate, Qt, QTime
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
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
from app.services.taxonomy_service import TaxonomyError
from app.ui.scaling import spx
from app.ui.widgets.taxonomy_controls import (
    TagListWidget,
    TaxonomyFilterBar,
    category_badge_text,
    configure_category_combo,
    tag_badges_text,
)
from app.ui.widgets.time_edit import OptionalTimeEdit


class TaskDialog(QDialog):
    """task 为 None 时新建，否则编辑。

    dependency_service 为 None 时隐藏“前置任务”区域（兼容旧调用方）。
    default_planned_date：从日历选中日期新建任务时预填计划日期；
    只影响计划安排，绝不写入截止日期。
    """

    def __init__(
        self,
        service: TaskService,
        task: Task | None = None,
        parent: QWidget | None = None,
        dependency_service: TaskDependencyService | None = None,
        default_planned_date=None,
        recurring_service=None,
        reflection_service=None,
    ):
        super().__init__(parent)
        self._service = service
        self._dependency_service = dependency_service
        self._taxonomy_service = getattr(service, "taxonomy", None)
        self._taxonomy_available = False
        self._original_category_id = getattr(task, "category_id", None)
        self._original_tag_ids = tuple(getattr(task, "tag_ids", ()) or ())
        self._taxonomy_categories = []
        self._taxonomy_tags = []
        self._category_names: dict[int, str] = {}
        self._tag_names: dict[int, str] = {}
        self._goal_items: dict[int, tuple[object, QListWidgetItem]] = {}
        self._predecessor_items: dict[int, tuple[Task, QListWidgetItem]] = {}
        self._initial_selected_recurrence_ids: set[int] = set()
        self._recurring_service = recurring_service
        self._reflection_service = reflection_service
        self._task = task
        self.setWindowTitle("编辑任务" if task else "新建任务")
        self.setModal(True)
        self.setMinimumWidth(spx(500))
        self._build_ui()
        self._build_recurrence_banner(task)
        self._load_taxonomy_options(task)
        self._load_goal_options(task)
        self._load_predecessor_options(task)
        if task is not None:
            self._load_task(task)
            self._load_history(task)
            self._add_reflection_summary(task)
        elif default_planned_date is not None:
            self._planned_date_check.setChecked(True)
            self._planned_date_edit.setDate(
                QDate(
                    default_planned_date.year,
                    default_planned_date.month,
                    default_planned_date.day,
                )
            )

    def _build_ui(self) -> None:
        # 内容较高（尤其高缩放下），放入滚动区：窗口被屏幕高度限制时
        # 内容滚动而非压缩，避免固定高度的多行控件与相邻字段重叠。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        # 周期实例来源横幅插入到内容区顶部
        self._content_layout = layout

        form = QFormLayout()
        # 行间距随全局缩放放大，避免高缩放下控件变大而行距不变，
        # 导致多行“描述”框与其后的“重要程度”下拉框贴合、看似嵌套。
        form.setHorizontalSpacing(spx(12))
        form.setVerticalSpacing(spx(18))
        self._title_edit = QLineEdit()
        self._title_edit.setMaxLength(200)
        self._title_edit.setPlaceholderText("输入任务标题（必填）")
        form.addRow("标题", self._title_edit)

        self._desc_edit = QTextEdit()
        self._desc_edit.setPlaceholderText("任务描述（可选）")
        self._desc_edit.setFixedHeight(spx(88))
        form.addRow("描述", self._desc_edit)

        self._importance_combo = QComboBox()
        for value in sorted(IMPORTANCE_LABELS):
            self._importance_combo.addItem(
                f"{value} · {IMPORTANCE_LABELS[value]}", value
            )
        self._importance_combo.setCurrentIndex(2)
        form.addRow("重要程度", self._importance_combo)
        layout.addLayout(form)

        # 截止安排与计划安排是两个独立概念：截止 = 最晚必须完成；
        # 计划 = 准备何时处理。视觉上明确分组，避免混淆。
        schedule_row = QHBoxLayout()
        schedule_row.setSpacing(12)

        due_group = QGroupBox("截止安排")
        due_form = QFormLayout(due_group)
        due_form.setSpacing(10)
        self._date_edit = QDateEdit()
        self._date_edit.setCalendarPopup(True)
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        self._date_edit.setDate(QDate.currentDate())
        due_form.addRow("截止日期", self._date_edit)

        time_row = QHBoxLayout()
        self._time_check = QCheckBox("指定具体时间")
        self._time_edit = OptionalTimeEdit()
        self._time_edit.setTime(QTime(9, 0))
        self._time_edit.setEnabled(False)
        self._time_check.toggled.connect(self._time_edit.setEnabled)
        time_row.addWidget(self._time_check)
        time_row.addWidget(self._time_edit)
        time_row.addStretch(1)
        due_form.addRow("截止时间", time_row)
        schedule_row.addWidget(due_group, 1)

        plan_group = QGroupBox("计划安排")
        plan_form = QFormLayout(plan_group)
        plan_form.setSpacing(10)
        planned_date_row = QHBoxLayout()
        self._planned_date_check = QCheckBox("安排到某天")
        self._planned_date_edit = QDateEdit()
        self._planned_date_edit.setCalendarPopup(True)
        self._planned_date_edit.setDisplayFormat("yyyy-MM-dd")
        self._planned_date_edit.setDate(QDate.currentDate())
        self._planned_date_edit.setEnabled(False)
        self._planned_date_check.toggled.connect(self._on_planned_date_toggled)
        planned_date_row.addWidget(self._planned_date_check)
        planned_date_row.addWidget(self._planned_date_edit)
        planned_date_row.addStretch(1)
        plan_form.addRow("计划日期", planned_date_row)

        planned_time_row = QHBoxLayout()
        self._planned_time_check = QCheckBox("指定具体时间")
        self._planned_time_check.setEnabled(False)
        self._planned_time_edit = OptionalTimeEdit()
        self._planned_time_edit.setTime(QTime(19, 0))
        self._planned_time_edit.setEnabled(False)
        self._planned_time_check.toggled.connect(
            self._planned_time_edit.setEnabled
        )
        planned_time_row.addWidget(self._planned_time_check)
        planned_time_row.addWidget(self._planned_time_edit)
        planned_time_row.addStretch(1)
        plan_form.addRow("计划时间", planned_time_row)

        plan_hint = QLabel("计划安排只用于日历计划，不影响逾期判定。")
        plan_hint.setObjectName("mutedLabel")
        plan_form.addRow(plan_hint)
        schedule_row.addWidget(plan_group, 1)
        layout.addLayout(schedule_row)
        self._taxonomy_group = QGroupBox("分类与标签")
        taxonomy_form = QFormLayout(self._taxonomy_group)
        taxonomy_form.setHorizontalSpacing(spx(12))
        taxonomy_form.setVerticalSpacing(spx(10))
        self._category_combo = QComboBox()
        self._category_combo.setObjectName("taskCategoryCombo")
        self._category_combo.setAccessibleName("任务主分类")
        configure_category_combo(self._category_combo)
        taxonomy_form.addRow("主分类（单选）", self._category_combo)
        self._tag_list = TagListWidget()
        self._tag_list.setObjectName("taskTagList")
        self._tag_list.setAccessibleName("任务标签，可多选")
        self._tag_list.setMinimumHeight(spx(92))
        self._tag_list.setMaximumHeight(spx(132))
        taxonomy_form.addRow("标签（可多选）", self._tag_list)
        taxonomy_hint = QLabel(
            "每个任务可选择一个主分类和多个标签；不选择主分类时显示为“未分类”。"
        )
        taxonomy_hint.setObjectName("mutedLabel")
        taxonomy_hint.setWordWrap(True)
        taxonomy_form.addRow(taxonomy_hint)
        self._taxonomy_group.setVisible(self._taxonomy_service is not None)
        layout.addWidget(self._taxonomy_group)

        goals_group = QGroupBox("关联目标")
        goals_layout = QVBoxLayout(goals_group)
        goals_layout.setContentsMargins(10, 14, 10, 10)
        hint = QLabel("可多选；已完成或已归档目标仍可用于历史关联。")
        hint.setObjectName("mutedLabel")
        goals_layout.addWidget(hint)
        self._goal_filter = TaxonomyFilterBar()
        self._goal_filter.setObjectName("taskGoalFilterBar")
        self._goal_filter.setAccessibleName("关联目标组合筛选")
        self._goal_filter.filters_changed.connect(self._apply_goal_filters)
        goals_layout.addWidget(self._goal_filter)
        self._goal_list = QListWidget()
        self._goal_list.setObjectName("taskGoalList")
        self._goal_list.setMinimumHeight(spx(168))
        self._goal_list.setMaximumHeight(spx(238))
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
        self._show_recurrence_instances_check = QCheckBox(
            "显示周期任务实例"
        )
        self._show_recurrence_instances_check.setObjectName(
            "showRecurrencePredecessorsCheck"
        )
        self._show_recurrence_instances_check.setToolTip(
            "默认仅显示普通任务；已关联的周期实例始终保留显示。"
        )
        self._show_recurrence_instances_check.toggled.connect(
            self._apply_predecessor_filters
        )
        predecessor_layout.addWidget(self._show_recurrence_instances_check)
        self._predecessor_filter = TaxonomyFilterBar()
        self._predecessor_filter.setObjectName("taskPredecessorFilterBar")
        self._predecessor_filter.setAccessibleName("前置任务组合筛选")
        self._predecessor_filter.filters_changed.connect(
            self._apply_predecessor_filters
        )
        predecessor_layout.addWidget(self._predecessor_filter)
        self._predecessor_list = QListWidget()
        self._predecessor_list.setObjectName("taskPredecessorList")
        self._predecessor_list.setMinimumHeight(spx(168))
        self._predecessor_list.setMaximumHeight(spx(238))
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
        self._history_form = history_form
        self._history_group.setVisible(self._task is not None)
        layout.addWidget(self._history_group)
        layout.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        # 主操作按钮固定在滚动区外，任何缩放 / 窗口高度下始终可见
        footer = QHBoxLayout()
        footer.setContentsMargins(24, 12, 24, 16)
        footer.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("保存")
        save_btn.setProperty("buttonStyle", "primary")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        outer.addLayout(footer)

        self._cap_height_to_screen()

    def _cap_height_to_screen(self) -> None:
        """把对话框高度限制在屏幕可用高度内，超出部分交给滚动区。"""
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.setMaximumHeight(screen.availableGeometry().height())

    def _build_recurrence_banner(self, task: Task | None) -> None:
        """编辑周期实例时在顶部提示来源与“仅本次 / 编辑规则”语义。"""
        self._rule_banner = None
        if (
            task is None
            or not task.is_recurrence_instance
            or self._recurring_service is None
        ):
            return
        rule = self._recurring_service.get_rule(task.recurrence_rule_id)
        if rule is None:
            return
        from app.models.recurrence import recurrence_summary

        banner = QFrame()
        banner.setObjectName("recurrenceBanner")
        box = QVBoxLayout(banner)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(2)
        source = QLabel(
            f"↻ 此任务来自周期规则：{recurrence_summary(rule)}"
        )
        source.setObjectName("recurrenceTag")
        hint = QLabel(
            "编辑此任务 = 仅修改本次实例；"
            "编辑周期规则 = 修改未来规则与符合条件的未来实例。"
        )
        hint.setObjectName("faintLabel")
        hint.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(source)
        row.addStretch(1)
        edit_rule_btn = QPushButton("编辑周期规则")
        edit_rule_btn.clicked.connect(
            lambda: self._on_edit_rule(rule.id)
        )
        row.addWidget(edit_rule_btn)
        box.addLayout(row)
        box.addWidget(hint)
        self._rule_banner = banner
        self._content_layout.insertWidget(0, banner)

    def _on_edit_rule(self, rule_id: int) -> None:
        from app.ui.dialogs.recurrence_rule_dialog import RecurrenceRuleDialog

        rule = self._recurring_service.get_rule(rule_id)
        if rule is None:
            return
        dialog = RecurrenceRuleDialog(
            self._recurring_service, self._service, rule=rule, parent=self
        )
        dialog.exec()

    def _on_planned_date_toggled(self, checked: bool) -> None:
        """计划时间只有在计划日期存在时可编辑；清空日期时自动清空时间。"""
        self._planned_date_edit.setEnabled(checked)
        self._planned_time_check.setEnabled(checked)
        if not checked:
            self._planned_time_check.setChecked(False)

    def planned_date_value(self):
        """当前计划日期（未启用时为 None）。"""
        if not self._planned_date_check.isChecked():
            return None
        return self._planned_date_edit.date().toPython()

    def planned_time_value(self):
        """当前计划时间（无计划日期或未指定时间时为 None）。"""
        if (
            not self._planned_date_check.isChecked()
            or not self._planned_time_check.isChecked()
        ):
            return None
        return self._planned_time_edit.time().toPython()

    def _load_taxonomy_options(
        self,
        task: Task | None,
        *,
        selection: tuple[int | None, tuple[int, ...]] | None = None,
    ) -> None:
        """Reload choices, preserving only selections that still exist."""
        if selection is None:
            selected_category_id = (
                getattr(task, "category_id", None) if task is not None else None
            )
            selected_tag_ids = set(
                getattr(task, "tag_ids", ()) or () if task is not None else ()
            )
        else:
            selected_category_id, selected_tags = selection
            selected_tag_ids = set(selected_tags)

        self._taxonomy_available = False
        self._category_combo.setEnabled(True)
        self._tag_list.setEnabled(True)
        self._category_combo.clear()
        self._category_combo.addItem("未分类", None)
        self._tag_list.clear()

        if self._taxonomy_service is None:
            self._taxonomy_categories = []
            self._taxonomy_tags = []
        else:
            try:
                self._taxonomy_categories = list(
                    self._taxonomy_service.list_categories()
                )
                self._taxonomy_tags = list(
                    self._taxonomy_service.list_tags()
                )
            except (TaxonomyError, DatabaseError) as exc:
                self._taxonomy_categories = []
                self._taxonomy_tags = []
                self._category_combo.setEnabled(False)
                self._tag_list.setEnabled(False)
                item = QListWidgetItem(f"分类与标签加载失败：{exc}")
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                self._tag_list.addItem(item)
                self._goal_filter.set_options((), ())
                self._predecessor_filter.set_options((), ())
                return
            self._taxonomy_available = True

        self._category_names = {
            int(category.id): category.name
            for category in self._taxonomy_categories
        }
        self._tag_names = {
            int(tag.id): tag.name for tag in self._taxonomy_tags
        }
        self._goal_filter.set_options(
            self._taxonomy_categories, self._taxonomy_tags
        )
        self._predecessor_filter.set_options(
            self._taxonomy_categories, self._taxonomy_tags
        )

        for category in self._taxonomy_categories:
            self._category_combo.addItem(category.name, int(category.id))
        category_index = self._category_combo.findData(selected_category_id)
        self._category_combo.setCurrentIndex(
            category_index if category_index >= 0 else 0
        )

        if not self._taxonomy_tags:
            empty = QListWidgetItem("暂无标签（可在设置中创建）")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self._tag_list.addItem(empty)
            return
        for tag in self._taxonomy_tags:
            item = QListWidgetItem(tag.name)
            item.setData(Qt.ItemDataRole.UserRole, int(tag.id))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if int(tag.id) in selected_tag_ids
                else Qt.CheckState.Unchecked
            )
            self._tag_list.addItem(item)

    def refresh_taxonomy(self) -> None:
        """Refresh assignments and selector filters after taxonomy CRUD."""
        category_id = self.selected_category_id()
        tag_ids = tuple(self.selected_tag_ids())
        goal_ids = self.selected_goal_ids()
        predecessor_ids = self.selected_predecessor_ids()
        self._original_category_id = category_id
        self._original_tag_ids = tag_ids
        self._load_taxonomy_options(
            self._task, selection=(category_id, tag_ids)
        )
        self._load_goal_options(self._task, selected_ids=goal_ids)
        if self._dependency_service is not None:
            self._load_predecessor_options(
                self._task, selected_ids=predecessor_ids
            )

    def selected_category_id(self) -> int | None:
        if not self._taxonomy_available:
            return self._original_category_id
        value = self._category_combo.currentData()
        return None if value is None else int(value)

    def selected_tag_ids(self) -> list[int]:
        if not self._taxonomy_available:
            return list(self._original_tag_ids)
        return [
            int(self._tag_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self._tag_list.count())
            if self._tag_list.item(index).data(Qt.ItemDataRole.UserRole)
            is not None
            and self._tag_list.item(index).checkState()
            is Qt.CheckState.Checked
        ]

    @staticmethod
    def _entity_taxonomy(entity) -> tuple[int | None, set[int]]:
        category_id = getattr(entity, "category_id", None)
        tag_ids = {
            int(tag_id) for tag_id in (getattr(entity, "tag_ids", ()) or ())
        }
        return category_id, tag_ids

    def _matches_entity_filter(
        self, entity, filter_bar: TaxonomyFilterBar
    ) -> bool:
        """Apply keyword AND category AND (any selected tag) semantics."""
        category_id, tag_ids = self._entity_taxonomy(entity)
        selected_category = filter_bar.category_filter
        if selected_category == 0 and category_id is not None:
            return False
        if (
            selected_category not in (None, 0)
            and category_id != selected_category
        ):
            return False
        selected_tags = filter_bar.selected_tag_ids
        if selected_tags and selected_tags.isdisjoint(tag_ids):
            return False

        keyword = filter_bar.keyword.casefold()
        if not keyword:
            return True
        values = [
            str(getattr(entity, "title", "")),
            str(getattr(entity, "description", "")),
            self._category_names.get(category_id, ""),
        ]
        values.extend(
            self._tag_names[tag_id]
            for tag_id in tag_ids
            if tag_id in self._tag_names
        )
        return keyword in " ".join(values).casefold()

    def _load_task(self, task: Task) -> None:
        self._title_edit.setText(task.title)
        self._desc_edit.setPlainText(task.description)
        self._date_edit.setDate(
            QDate(task.due_date.year, task.due_date.month, task.due_date.day)
        )
        if task.due_time is not None:
            self._time_check.setChecked(True)
            self._time_edit.setTime(QTime(task.due_time.hour, task.due_time.minute))
        if task.planned_date is not None:
            self._planned_date_check.setChecked(True)
            self._planned_date_edit.setDate(
                QDate(
                    task.planned_date.year,
                    task.planned_date.month,
                    task.planned_date.day,
                )
            )
            if task.planned_time is not None:
                self._planned_time_check.setChecked(True)
                self._planned_time_edit.setTime(
                    QTime(task.planned_time.hour, task.planned_time.minute)
                )
        index = self._importance_combo.findData(task.importance)
        if index >= 0:
            self._importance_combo.setCurrentIndex(index)

    def _taxonomy_summary(self, entity) -> str:
        if self._taxonomy_service is None:
            return ""
        category_id, tag_ids = self._entity_taxonomy(entity)
        parts = [category_badge_text(self._category_names.get(category_id))]
        tag_text = tag_badges_text(
            self._tag_names[tag_id]
            for tag_id in sorted(tag_ids)
            if tag_id in self._tag_names
        )
        if tag_text != "—":
            parts.append(tag_text)
        return " · ".join(parts)
    def _load_goal_options(
        self, task: Task | None, *, selected_ids=None
    ) -> None:
        self._goal_list.clear()
        self._goal_items.clear()
        selected = (
            set(selected_ids)
            if selected_ids is not None
            else (
                {goal.id for goal in self._service.get_linked_goals(task.id)}
                if task is not None else set()
            )
        )
        goals = list(self._service.list_linkable_goals())
        for goal in goals:
            metadata = self._taxonomy_summary(goal)
            metadata_text = f" · {metadata}" if metadata else ""
            text = (
                f"{GOAL_TYPE_LABELS[goal.goal_type]} · {goal.title}  "
                f"[{GOAL_STATUS_LABELS[goal.status]} · {goal.progress}%"
                f"{metadata_text}]"
            )
            item = QListWidgetItem(text)
            goal_id = int(goal.id)
            item.setData(Qt.ItemDataRole.UserRole, goal_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if goal_id in selected
                else Qt.CheckState.Unchecked
            )
            self._goal_list.addItem(item)
            self._goal_items[goal_id] = (goal, item)

        self._goal_empty_item = QListWidgetItem()
        self._goal_empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
        self._goal_list.addItem(self._goal_empty_item)
        self._apply_goal_filters()

    def _apply_goal_filters(self, *_args) -> None:
        visible_count = 0
        for goal, item in self._goal_items.values():
            visible = self._matches_entity_filter(goal, self._goal_filter)
            item.setHidden(not visible)
            visible_count += int(visible)
        if visible_count > 0:
            if self._goal_empty_item is not None:
                row = self._goal_list.row(self._goal_empty_item)
                self._goal_list.takeItem(row)
                self._goal_empty_item = None
            return
        if self._goal_empty_item is None:
            self._goal_empty_item = QListWidgetItem()
            self._goal_empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._goal_list.addItem(self._goal_empty_item)
        if not self._goal_items:
            self._goal_empty_item.setText(
                "暂无目标（可先到目标中心创建）"
            )
        else:
            self._goal_empty_item.setText("没有符合当前组合筛选的目标。")
        self._goal_empty_item.setHidden(visible_count > 0)

    def selected_goal_ids(self) -> list[int]:
        return [
            int(self._goal_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self._goal_list.count())
            if self._goal_list.item(index).data(Qt.ItemDataRole.UserRole)
            is not None
            and self._goal_list.item(index).checkState()
            is Qt.CheckState.Checked
        ]

    def _load_predecessor_options(
        self, task: Task | None, *, selected_ids=None
    ) -> None:
        if self._dependency_service is None:
            return
        self._predecessor_list.clear()
        self._predecessor_items.clear()
        self._initial_selected_recurrence_ids.clear()
        selected = (
            set(selected_ids)
            if selected_ids is not None
            else (
                {
                    int(item.id)
                    for item in self._dependency_service.list_predecessors(task.id)
                }
                if task is not None else set()
            )
        )
        candidates = list(
            self._dependency_service.list_candidate_predecessors(
                exclude_task_id=task.id if task is not None else None
            )
        )
        now = self._service.current_time()
        for candidate in candidates:
            candidate_id = int(candidate.id)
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
            recurring_text = (
                " · 周期实例" if candidate.is_recurrence_instance else ""
            )
            metadata = self._taxonomy_summary(candidate)
            metadata_text = f" · {metadata}" if metadata else ""
            prefix = "↻ " if candidate.is_recurrence_instance else ""
            text = (
                f"{prefix}{candidate.title}  "
                f"[{TASK_VIEW_STATUS_LABELS[status]} · 截止 {due_text}"
                f"{extra}{recurring_text}{metadata_text}]"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, candidate_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if candidate_id in selected
                else Qt.CheckState.Unchecked
            )
            self._predecessor_list.addItem(item)
            self._predecessor_items[candidate_id] = (candidate, item)
            if candidate.is_recurrence_instance and candidate_id in selected:
                self._initial_selected_recurrence_ids.add(candidate_id)

        self._predecessor_empty_item = QListWidgetItem()
        self._predecessor_empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
        self._predecessor_list.addItem(self._predecessor_empty_item)
        self._apply_predecessor_filters()

    def _apply_predecessor_filters(self, *_args) -> None:
        if not hasattr(self, "_predecessor_empty_item"):
            return
        visible_count = 0
        show_instances = self._show_recurrence_instances_check.isChecked()
        for candidate_id, (candidate, item) in self._predecessor_items.items():
            preserve_selected_instance = (
                candidate_id in self._initial_selected_recurrence_ids
            )
            recurrence_visible = (
                not candidate.is_recurrence_instance or show_instances
            )
            matches = self._matches_entity_filter(
                candidate, self._predecessor_filter
            )
            visible = preserve_selected_instance or (
                recurrence_visible and matches
            )
            item.setHidden(not visible)
            visible_count += int(visible)
        if visible_count > 0:
            if self._predecessor_empty_item is not None:
                row = self._predecessor_list.row(self._predecessor_empty_item)
                self._predecessor_list.takeItem(row)
                self._predecessor_empty_item = None
            return
        if self._predecessor_empty_item is None:
            self._predecessor_empty_item = QListWidgetItem()
            self._predecessor_empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._predecessor_list.addItem(self._predecessor_empty_item)

        if not self._predecessor_items:
            text = "暂无其他任务可作为前置任务。"
        elif (
            not show_instances
            and not self._predecessor_filter.keyword
            and self._predecessor_filter.category_filter is None
            and not self._predecessor_filter.selected_tag_ids
        ):
            text = "暂无普通任务；可勾选“显示周期任务实例”查看更多。"
        else:
            text = "没有符合当前组合筛选的前置任务。"
        self._predecessor_empty_item.setText(text)
        self._predecessor_empty_item.setHidden(visible_count > 0)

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

    def _add_reflection_summary(self, task: Task) -> None:
        """任务已有复盘记录时，在历史信息中给出条数与查看入口（v0.9）。"""
        if self._reflection_service is None:
            return
        reflections = self._reflection_service.list_reflections(task.id)
        if not reflections:
            return
        row = QHBoxLayout()
        count_label = QLabel(f"{len(reflections)} 条")
        self._reflection_count_label = count_label
        view_btn = QPushButton("查看复盘")
        view_btn.clicked.connect(lambda: self._show_reflections(task.id))
        row.addWidget(count_label)
        row.addWidget(view_btn)
        row.addStretch(1)
        self._history_form.addRow("复盘记录", row)

    def _show_reflections(self, task_id: int) -> None:
        from app.models.task_reflection import format_reflection_lines

        viewer = QDialog(self)
        viewer.setWindowTitle("复盘记录")
        viewer.setModal(True)
        viewer.setMinimumSize(spx(420), spx(320))
        box = QVBoxLayout(viewer)
        box.setContentsMargins(20, 16, 20, 16)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(
            format_reflection_lines(
                self._reflection_service.list_reflections(task_id)
            )
        )
        box.addWidget(text, 1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(viewer.accept)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(close_btn)
        box.addLayout(buttons)
        viewer.exec()

    def _confirm_plan_warning(self, message: str) -> bool:
        """计划晚于截止的轻量确认；返回 True 表示仍要保存。"""
        box = QMessageBox(self)
        box.setWindowTitle("计划安排提示")
        box.setText(message)
        save_btn = box.addButton("仍要保存", QMessageBox.ButtonRole.AcceptRole)
        back_btn = box.addButton("返回修改", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(back_btn)
        box.exec()
        return box.clickedButton() is save_btn

    def _on_save(self) -> None:
        title = self._title_edit.text()
        description = self._desc_edit.toPlainText()
        due_date = self._date_edit.date().toPython()
        due_time = (
            self._time_edit.time().toPython()
            if self._time_check.isChecked() else None
        )
        planned_date = self.planned_date_value()
        planned_time = self.planned_time_value()
        importance = self._importance_combo.currentData()
        goal_ids = self.selected_goal_ids()
        predecessor_ids = (
            self.selected_predecessor_ids()
            if self._dependency_service is not None else None
        )
        taxonomy_values = {}
        if self._taxonomy_service is not None:
            taxonomy_values = {
                "category_id": self.selected_category_id(),
                "tag_ids": self.selected_tag_ids(),
            }
        try:
            warning = self._service.plan_schedule_warning(
                planned_date, planned_time, due_date, due_time
            )
        except TaskValidationError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        if warning is not None and not self._confirm_plan_warning(warning):
            return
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
                    planned_date=planned_date,
                    planned_time=planned_time,
                    **taxonomy_values,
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
                    planned_date=planned_date,
                    planned_time=planned_time,
                    **taxonomy_values,
                )
        except TaskValidationError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.accept()