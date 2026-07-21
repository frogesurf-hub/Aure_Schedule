"""周期规则新建 / 编辑对话框（v0.6）。

编辑保存前给出明确确认：只更新未完成、今天及以后、未单独编辑且
未延期的实例；已完成 / 已延期 / 已跳过 / 已单独编辑的实例不被改动。
"""
from __future__ import annotations

from datetime import date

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
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import GOAL_STATUS_LABELS, GOAL_TYPE_LABELS
from app.models.recurrence import RecurrenceRule, RecurrenceType
from app.models.task import IMPORTANCE_LABELS
from app.services.recurring_task_service import RecurringTaskService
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
from app.utils.dates import WEEKDAY_LABELS

_UPDATE_CONFIRM_TEXT = (
    "此修改会更新未完成、发生日期为今天及以后的、且未单独编辑过的"
    "周期任务实例。\n已完成、已延期、已跳过或已单独编辑的实例不会被改动。"
)


class RecurrenceRuleDialog(QDialog):
    """rule 为 None 时新建，否则编辑。"""

    def __init__(
        self,
        recurring_service: RecurringTaskService,
        task_service: TaskService,
        rule: RecurrenceRule | None = None,
        parent: QWidget | None = None,
        default_start_date: date | None = None,
    ):
        super().__init__(parent)
        self._recurring = recurring_service
        self._service = task_service
        self._rule = rule
        self._taxonomy = (
            getattr(recurring_service, "taxonomy", None)
            or getattr(task_service, "taxonomy", None)
        )
        self._taxonomy_available = False
        self._taxonomy_categories = []
        self._taxonomy_tags = []
        self._category_names: dict[int, str] = {}
        self._tag_names: dict[int, str] = {}
        self._goal_items: dict[int, tuple[object, QListWidgetItem]] = {}
        self._goal_empty_item: QListWidgetItem | None = None
        self._original_category_id = getattr(rule, "category_id", None)
        self._original_tag_ids = tuple(getattr(rule, "tag_ids", ()) or ())
        self.setWindowTitle("编辑周期任务" if rule else "新建周期任务")
        self.setModal(True)
        self.setMinimumWidth(spx(520))
        self._build_ui()
        self._load_taxonomy_options(rule)
        self._load_goal_options(rule)
        if rule is not None:
            self._load_rule(rule)
        elif default_start_date is not None:
            self._start_edit.setDate(
                QDate(
                    default_start_date.year,
                    default_start_date.month,
                    default_start_date.day,
                )
            )

    # ---------- 构建 ----------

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
        layout.setSpacing(12)

        form = QFormLayout()
        # 与任务对话框一致：行距随缩放放大，使多行“描述”与“重要程度”
        # 明确分隔为两个平级字段。多行字段的行高由 QTextEdit 固定高度决定，
        # 不使用 AlignTop 表单/标签对齐（会令固定高度行被低估而导致重叠）。
        form.setHorizontalSpacing(spx(10))
        form.setVerticalSpacing(spx(18))
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._title_edit = QLineEdit()
        self._title_edit.setMaxLength(200)
        self._title_edit.setPlaceholderText("输入周期任务标题（必填）")
        form.addRow("标题", self._title_edit)

        self._desc_edit = QTextEdit()
        self._desc_edit.setPlaceholderText("描述（可选）")
        self._desc_edit.setFixedHeight(spx(56))
        form.addRow("描述", self._desc_edit)

        self._importance_combo = QComboBox()
        for value in sorted(IMPORTANCE_LABELS):
            self._importance_combo.addItem(
                f"{value} · {IMPORTANCE_LABELS[value]}", value
            )
        self._importance_combo.setCurrentIndex(2)
        form.addRow("重要程度", self._importance_combo)

        self._start_edit = QDateEdit()
        self._start_edit.setCalendarPopup(True)
        self._start_edit.setDisplayFormat("yyyy-MM-dd")
        self._start_edit.setDate(QDate.currentDate())
        form.addRow("开始日期", self._start_edit)

        end_row = QHBoxLayout()
        self._end_check = QCheckBox("设置结束日期")
        self._end_edit = QDateEdit()
        self._end_edit.setCalendarPopup(True)
        self._end_edit.setDisplayFormat("yyyy-MM-dd")
        self._end_edit.setDate(QDate.currentDate().addMonths(1))
        self._end_edit.setEnabled(False)
        self._end_check.toggled.connect(self._end_edit.setEnabled)
        end_row.addWidget(self._end_check)
        end_row.addWidget(self._end_edit)
        end_row.addStretch(1)
        form.addRow("结束日期", end_row)
        layout.addLayout(form)

        taxonomy_group = QGroupBox("分类与标签")
        taxonomy_form = QFormLayout(taxonomy_group)
        taxonomy_form.setHorizontalSpacing(spx(10))
        taxonomy_form.setVerticalSpacing(spx(8))
        self._category_combo = QComboBox()
        self._category_combo.setObjectName("recurrenceCategoryCombo")
        configure_category_combo(self._category_combo)
        taxonomy_form.addRow("主分类（单选）", self._category_combo)
        self._tag_list = TagListWidget()
        self._tag_list.setObjectName("recurrenceTagList")
        self._tag_list.setAlternatingRowColors(True)
        self._tag_list.setMinimumHeight(spx(92))
        self._tag_list.setMaximumHeight(spx(132))
        taxonomy_form.addRow("标签（可多选）", self._tag_list)
        taxonomy_hint = QLabel(
            "分类与标签会复制到新生成的任务实例；未选择时为“未分类”。"
        )
        taxonomy_hint.setObjectName("mutedLabel")
        taxonomy_hint.setWordWrap(True)
        taxonomy_form.addRow(taxonomy_hint)
        taxonomy_group.setVisible(self._taxonomy is not None)
        layout.addWidget(taxonomy_group)

        # ----- 重复规则 -----
        repeat_group = QGroupBox("重复规则")
        repeat_box = QVBoxLayout(repeat_group)
        repeat_box.setContentsMargins(10, 14, 10, 10)
        repeat_box.setSpacing(8)
        type_row = QHBoxLayout()
        type_row.addWidget(QLabel("重复方式"))
        self._type_combo = QComboBox()
        self._type_combo.addItem("每日", RecurrenceType.DAILY.value)
        self._type_combo.addItem("每周", RecurrenceType.WEEKLY.value)
        self._type_combo.addItem("每月", RecurrenceType.MONTHLY.value)
        self._type_combo.currentIndexChanged.connect(self._on_type_changed)
        type_row.addWidget(self._type_combo)
        type_row.addStretch(1)
        repeat_box.addLayout(type_row)

        self._repeat_stack = QStackedWidget()
        daily_page = QLabel("每天生成一次任务。")
        daily_page.setObjectName("mutedLabel")
        self._repeat_stack.addWidget(daily_page)

        weekly_page = QWidget()
        weekly_box = QVBoxLayout(weekly_page)
        weekly_box.setContentsMargins(0, 0, 0, 0)
        weekly_box.setSpacing(6)
        days_row = QHBoxLayout()
        days_row.setSpacing(8)
        self._weekday_checks: list[QCheckBox] = []
        for name in WEEKDAY_LABELS:
            check = QCheckBox(name)
            self._weekday_checks.append(check)
            days_row.addWidget(check)
        days_row.addStretch(1)
        weekly_box.addLayout(days_row)

        shortcuts_row = QHBoxLayout()
        shortcuts_row.setSpacing(6)
        shortcuts_row.addWidget(QLabel("\u5feb\u6377\u9009\u62e9"))
        for text, days, object_name in (
            ("\u5de5\u4f5c\u65e5", range(5), "weeklyWeekdaysButton"),
            ("\u5468\u672b", range(5, 7), "weeklyWeekendButton"),
            ("\u5168\u9009", range(7), "weeklyAllButton"),
            ("\u6e05\u7a7a", (), "weeklyClearButton"),
        ):
            button = QPushButton(text)
            button.setObjectName(object_name)
            button.clicked.connect(
                lambda _checked=False, values=tuple(days):
                self.set_weekly_days(values)
            )
            shortcuts_row.addWidget(button)
        shortcuts_row.addStretch(1)
        weekly_box.addLayout(shortcuts_row)
        weekly_hint = QLabel("至少选择一个星期。")
        weekly_hint.setObjectName("mutedLabel")
        weekly_box.addWidget(weekly_hint)
        self._repeat_stack.addWidget(weekly_page)

        monthly_page = QWidget()
        monthly_box = QHBoxLayout(monthly_page)
        monthly_box.setContentsMargins(0, 0, 0, 0)
        monthly_box.setSpacing(8)
        monthly_box.addWidget(QLabel("每月"))
        self._monthly_spin = QSpinBox()
        self._monthly_spin.setRange(1, 31)
        self._monthly_spin.setValue(1)
        monthly_box.addWidget(self._monthly_spin)
        monthly_box.addWidget(QLabel("日"))
        monthly_hint = QLabel("选择 29/30/31 时，短月自动安排在月末。")
        monthly_hint.setObjectName("mutedLabel")
        monthly_box.addWidget(monthly_hint)
        monthly_box.addStretch(1)
        self._repeat_stack.addWidget(monthly_page)
        repeat_box.addWidget(self._repeat_stack)
        layout.addWidget(repeat_group)

        # ----- 计划安排 / 截止安排 -----
        schedule_row = QHBoxLayout()
        schedule_row.setSpacing(12)

        plan_group = QGroupBox("计划安排")
        plan_form = QFormLayout(plan_group)
        plan_form.setSpacing(8)
        plan_time_row = QHBoxLayout()
        self._planned_time_check = QCheckBox("每次计划时间")
        self._planned_time_edit = OptionalTimeEdit()
        self._planned_time_edit.setTime(QTime(19, 0))
        self._planned_time_edit.setEnabled(False)
        self._planned_time_check.toggled.connect(
            self._planned_time_edit.setEnabled
        )
        plan_time_row.addWidget(self._planned_time_check)
        plan_time_row.addWidget(self._planned_time_edit)
        plan_time_row.addStretch(1)
        plan_form.addRow(plan_time_row)
        plan_hint = QLabel("每次生成的任务将安排在重复日期。")
        plan_hint.setObjectName("mutedLabel")
        plan_form.addRow(plan_hint)
        schedule_row.addWidget(plan_group, 1)

        due_group = QGroupBox("截止安排")
        due_form = QFormLayout(due_group)
        due_form.setSpacing(8)
        offset_row = QHBoxLayout()
        offset_row.addWidget(QLabel("计划日期后"))
        self._offset_spin = QSpinBox()
        self._offset_spin.setRange(0, 365)
        self._offset_spin.setValue(0)
        offset_row.addWidget(self._offset_spin)
        offset_row.addWidget(QLabel("天截止"))
        offset_row.addStretch(1)
        due_form.addRow(offset_row)
        due_time_row = QHBoxLayout()
        self._due_time_check = QCheckBox("截止时间")
        self._due_time_edit = OptionalTimeEdit()
        self._due_time_edit.setTime(QTime(23, 0))
        self._due_time_edit.setEnabled(False)
        self._due_time_check.toggled.connect(self._due_time_edit.setEnabled)
        due_time_row.addWidget(self._due_time_check)
        due_time_row.addWidget(self._due_time_edit)
        due_time_row.addStretch(1)
        due_form.addRow(due_time_row)
        due_hint = QLabel("截止安排仅影响生成实例的截止日期与逾期判定。")
        due_hint.setObjectName("mutedLabel")
        due_form.addRow(due_hint)
        schedule_row.addWidget(due_group, 1)
        layout.addLayout(schedule_row)

        # ----- 关联目标 -----
        goals_group = QGroupBox("关联目标")
        goals_layout = QVBoxLayout(goals_group)
        goals_layout.setContentsMargins(10, 14, 10, 10)
        goals_hint = QLabel("可多选；生成实例时会复制这些目标关联。")
        goals_hint.setObjectName("mutedLabel")
        goals_layout.addWidget(goals_hint)
        self._goal_filter = TaxonomyFilterBar()
        self._goal_filter.setObjectName("recurrenceGoalFilterBar")
        self._goal_filter.filters_changed.connect(self._apply_goal_filters)
        goals_layout.addWidget(self._goal_filter)
        self._goal_list = QListWidget()
        self._goal_list.setObjectName("taskGoalList")
        self._goal_list.setMinimumHeight(spx(168))
        self._goal_list.setMaximumHeight(spx(238))
        self._goal_list.setAlternatingRowColors(True)
        goals_layout.addWidget(self._goal_list)
        dependency_hint = QLabel(
            "周期规则不设置前置任务；如有需要，可在生成后的单次任务中单独设置。"
        )
        dependency_hint.setObjectName("faintLabel")
        dependency_hint.setWordWrap(True)
        goals_layout.addWidget(dependency_hint)
        layout.addWidget(goals_group)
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
        self._on_type_changed()

    def _cap_height_to_screen(self) -> None:
        """把对话框高度限制在屏幕可用高度内，超出部分交给滚动区。"""
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.setMaximumHeight(screen.availableGeometry().height())

    # ---------- 数据装载 ----------

    def _on_type_changed(self) -> None:
        self._repeat_stack.setCurrentIndex(self._type_combo.currentIndex())

    def _load_taxonomy_options(
        self,
        rule: RecurrenceRule | None,
        *,
        selection: tuple[int | None, tuple[int, ...]] | None = None,
    ) -> None:
        self._taxonomy_available = False
        self._category_combo.setEnabled(True)
        self._tag_list.setEnabled(True)
        self._category_combo.clear()
        self._category_combo.addItem("未分类", None)
        self._tag_list.clear()
        if self._taxonomy is None:
            self._taxonomy_categories = []
            self._taxonomy_tags = []
            self._goal_filter.set_options((), ())
            return
        try:
            self._taxonomy_categories = list(
                self._taxonomy.list_categories()
            )
            self._taxonomy_tags = list(self._taxonomy.list_tags())
        except (TaxonomyError, DatabaseError) as exc:
            self._taxonomy_categories = []
            self._taxonomy_tags = []
            self._category_combo.setEnabled(False)
            self._tag_list.setEnabled(False)
            item = QListWidgetItem(f"分类与标签加载失败：{exc}")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._tag_list.addItem(item)
            self._goal_filter.set_options((), ())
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
        for category in self._taxonomy_categories:
            self._category_combo.addItem(category.name, int(category.id))
        if selection is None:
            selected_category = getattr(rule, "category_id", None)
            selected_tags = set(getattr(rule, "tag_ids", ()) or ())
        else:
            selected_category, tag_ids = selection
            selected_tags = set(tag_ids)
        index = self._category_combo.findData(selected_category)
        self._category_combo.setCurrentIndex(index if index >= 0 else 0)

        if not self._taxonomy_tags:
            item = QListWidgetItem("暂无标签（可在设置中创建）")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._tag_list.addItem(item)
            return
        for tag in self._taxonomy_tags:
            item = QListWidgetItem(tag.name)
            item.setData(Qt.ItemDataRole.UserRole, int(tag.id))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if int(tag.id) in selected_tags
                else Qt.CheckState.Unchecked
            )
            self._tag_list.addItem(item)

    def refresh_taxonomy(self) -> None:
        """Reload choices and clear deleted assignments and filters."""
        category_id = self.selected_category_id()
        tag_ids = self.selected_tag_ids()
        goal_ids = self.selected_goal_ids()
        self._original_category_id = category_id
        self._original_tag_ids = tag_ids
        self._load_taxonomy_options(
            self._rule, selection=(category_id, tag_ids)
        )
        self._load_goal_options(self._rule, selected_ids=goal_ids)
        if self._taxonomy_available:
            self._original_category_id = self.selected_category_id()
            self._original_tag_ids = self.selected_tag_ids()
    def selected_category_id(self) -> int | None:
        if not self._taxonomy_available:
            return self._original_category_id
        value = self._category_combo.currentData()
        return None if value is None else int(value)

    def selected_tag_ids(self) -> tuple[int, ...]:
        if not self._taxonomy_available:
            return self._original_tag_ids
        return tuple(
            int(self._tag_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self._tag_list.count())
            if self._tag_list.item(index).data(Qt.ItemDataRole.UserRole)
            is not None
            and self._tag_list.item(index).checkState()
            is Qt.CheckState.Checked
        )

    @staticmethod
    def _entity_taxonomy(entity) -> tuple[int | None, set[int]]:
        category_id = getattr(entity, "category_id", None)
        tag_ids = {
            int(tag_id) for tag_id in (getattr(entity, "tag_ids", ()) or ())
        }
        return category_id, tag_ids

    def _matches_goal_filter(self, goal) -> bool:
        category_id, tag_ids = self._entity_taxonomy(goal)
        category_filter = self._goal_filter.category_filter
        if category_filter == 0 and category_id is not None:
            return False
        if category_filter not in (None, 0) and category_id != category_filter:
            return False
        selected_tags = self._goal_filter.selected_tag_ids
        if selected_tags and selected_tags.isdisjoint(tag_ids):
            return False
        keyword = self._goal_filter.keyword.casefold()
        if not keyword:
            return True
        values = [
            str(getattr(goal, "title", "")),
            self._category_names.get(category_id, ""),
        ]
        values.extend(
            self._tag_names[tag_id]
            for tag_id in tag_ids
            if tag_id in self._tag_names
        )
        return keyword in " ".join(values).casefold()

    def _taxonomy_summary(self, entity) -> str:
        if self._taxonomy is None:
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
        self, rule: RecurrenceRule | None, *, selected_ids=None
    ) -> None:
        self._goal_list.clear()
        self._goal_items.clear()
        selected = (
            set(selected_ids)
            if selected_ids is not None
            else (
                set(self._recurring.list_goal_ids(rule.id))
                if rule is not None else set()
            )
        )
        for goal in self._service.list_linkable_goals():
            metadata = self._taxonomy_summary(goal)
            suffix = f" · {metadata}" if metadata else ""
            text = (
                f"{GOAL_TYPE_LABELS[goal.goal_type]} · {goal.title}  "
                f"[{GOAL_STATUS_LABELS[goal.status]} · {goal.progress}%"
                f"{suffix}]"
            )
            item = QListWidgetItem(text)
            goal_id = int(goal.id)
            item.setData(Qt.ItemDataRole.UserRole, goal_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if goal_id in selected else Qt.CheckState.Unchecked
            )
            self._goal_list.addItem(item)
            self._goal_items[goal_id] = (goal, item)
        self._apply_goal_filters()

    def _apply_goal_filters(self, *_args) -> None:
        visible_count = 0
        for goal, item in self._goal_items.values():
            visible = self._matches_goal_filter(goal)
            item.setHidden(not visible)
            visible_count += int(visible)
        if visible_count:
            if self._goal_empty_item is not None:
                row = self._goal_list.row(self._goal_empty_item)
                self._goal_list.takeItem(row)
                self._goal_empty_item = None
            return
        if self._goal_empty_item is None:
            self._goal_empty_item = QListWidgetItem()
            self._goal_empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._goal_list.addItem(self._goal_empty_item)
        self._goal_empty_item.setText(
            "暂无目标（可先到目标中心创建）"
            if not self._goal_items
            else "没有符合当前组合筛选的目标。"
        )

    def selected_goal_ids(self) -> list[int]:
        return [
            int(self._goal_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self._goal_list.count())
            if self._goal_list.item(index).data(Qt.ItemDataRole.UserRole)
            is not None
            and self._goal_list.item(index).checkState()
            is Qt.CheckState.Checked
        ]

    def _load_rule(self, rule: RecurrenceRule) -> None:
        self._title_edit.setText(rule.title)
        self._desc_edit.setPlainText(rule.description)
        index = self._importance_combo.findData(rule.importance)
        if index >= 0:
            self._importance_combo.setCurrentIndex(index)
        self._start_edit.setDate(
            QDate(rule.start_date.year, rule.start_date.month,
                  rule.start_date.day)
        )
        if rule.end_date is not None:
            self._end_check.setChecked(True)
            self._end_edit.setDate(
                QDate(rule.end_date.year, rule.end_date.month,
                      rule.end_date.day)
            )
        type_index = self._type_combo.findData(rule.recurrence_type.value)
        if type_index >= 0:
            self._type_combo.setCurrentIndex(type_index)
        for day in rule.weekly_days:
            self._weekday_checks[day].setChecked(True)
        if rule.monthly_day is not None:
            self._monthly_spin.setValue(rule.monthly_day)
        if rule.planned_time is not None:
            self._planned_time_check.setChecked(True)
            self._planned_time_edit.setTime(
                QTime(rule.planned_time.hour, rule.planned_time.minute)
            )
        self._offset_spin.setValue(rule.due_offset_days)
        if rule.due_time is not None:
            self._due_time_check.setChecked(True)
            self._due_time_edit.setTime(
                QTime(rule.due_time.hour, rule.due_time.minute)
            )

    # ---------- 保存 ----------

    def selected_weekly_days(self) -> list[int]:
        return [
            index for index, check in enumerate(self._weekday_checks)
            if check.isChecked()
        ]

    def set_weekly_days(self, days) -> None:
        """Expand a shortcut into concrete weekday indexes (Monday=0)."""
        selected = {int(day) for day in days}
        for index, check in enumerate(self._weekday_checks):
            check.setChecked(index in selected)

    def _confirm_rule_update(self) -> bool:
        """编辑规则的影响范围确认；返回 True 表示继续保存。"""
        box = QMessageBox(self)
        box.setWindowTitle("更新周期规则")
        box.setText(_UPDATE_CONFIRM_TEXT)
        confirm_btn = box.addButton(
            "更新规则", QMessageBox.ButtonRole.AcceptRole
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is confirm_btn

    def _on_save(self) -> None:
        kwargs = dict(
            title=self._title_edit.text(),
            recurrence_type=self._type_combo.currentData(),
            start_date=self._start_edit.date().toPython(),
            end_date=(
                self._end_edit.date().toPython()
                if self._end_check.isChecked() else None
            ),
            weekly_days=self.selected_weekly_days(),
            monthly_day=self._monthly_spin.value(),
            description=self._desc_edit.toPlainText(),
            importance=self._importance_combo.currentData(),
            planned_time=(
                self._planned_time_edit.time().toPython()
                if self._planned_time_check.isChecked() else None
            ),
            due_offset_days=self._offset_spin.value(),
            due_time=(
                self._due_time_edit.time().toPython()
                if self._due_time_check.isChecked() else None
            ),
            goal_ids=self.selected_goal_ids(),
        )
        if self._taxonomy is not None:
            kwargs.update(
                category_id=self.selected_category_id(),
                tag_ids=self.selected_tag_ids(),
            )
        try:
            if self._rule is None:
                self._recurring.create_rule(**kwargs)
            else:
                if not self._confirm_rule_update():
                    return
                self._recurring.update_rule(self._rule.id, **kwargs)
        except TaskValidationError as exc:
            QMessageBox.warning(self, "无法保存", str(exc))
            return
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.accept()
