"""提醒中心页面（v1.1.1）。

完整展示当前需要处理的任务（不截断“另有 N 项”）：
普通任务逐条；未单独调整的周期实例按规则聚合为摘要卡
（点击跳周期任务页并选中规则）；单独调整（override / 延期）
的周期实例逐条列出（点击打开该次实例详情）。
数据全部来自 ReminderCenterService，页面不做时间判断、不写 SQL。
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.models.goal import Goal
from app.models.recurrence import recurrence_summary
from app.models.reminder import due_soon_label, due_time_label
from app.models.task import TASK_VIEW_STATUS_LABELS, Task
from app.services.reminder_center_service import (
    REMINDER_CATEGORY_LABELS,
    CATEGORY_PRIORITY,
    ReminderCategory,
    ReminderCenterService,
    RuleSummary,
    normalize_category,
)
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl

_CATEGORY_ORDER: tuple[ReminderCategory, ...] = (
    ReminderCategory.ALL,
    ReminderCategory.OVERDUE,
    ReminderCategory.TODAY_DUE,
    ReminderCategory.TODAY_INCOMPLETE,
    ReminderCategory.UPCOMING,
)

_DETAIL_OBJECT_NAMES = {
    ReminderCategory.OVERDUE: "attentionDetailOverdue",
    ReminderCategory.TODAY_DUE: "attentionDetailToday",
    ReminderCategory.TODAY_INCOMPLETE: "attentionDetailPlanned",
    ReminderCategory.UPCOMING: "attentionDetailSoon",
}


def _goal_summary(goals: list[Goal]) -> str:
    if not goals:
        return ""
    if len(goals) == 1:
        return goals[0].title
    return f"{goals[0].title} +{len(goals) - 1}"


def _goal_titles_summary(titles: tuple[str, ...]) -> str:
    if not titles:
        return ""
    if len(titles) == 1:
        return titles[0]
    return f"{titles[0]} +{len(titles) - 1}"


class _ClickableRow(QFrame):
    clicked = Signal(int)

    def __init__(self, task_id: int, parent: QWidget | None = None):
        super().__init__(parent)
        self._task_id = task_id
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit(self._task_id)
        super().mouseReleaseEvent(event)


class ReminderCenterPage(QWidget):
    tasks_changed = Signal()
    # 点击规则摘要卡 / “查看周期规则”：跳周期任务页并选中该规则
    view_rule_requested = Signal(int)

    def __init__(
        self,
        center_service: ReminderCenterService,
        task_service,
        parent: QWidget | None = None,
        dependency_service=None,
        recurring_service=None,
        scale_manager: UiScaleManager | None = None,
        settings_store=None,
    ):
        super().__init__(parent)
        self._center = center_service
        self._service = task_service
        self._dependency_service = dependency_service
        self._recurring_service = recurring_service
        self._scale_manager = scale_manager
        self._settings = settings_store
        # v1.2：记住上次分类（损坏 / 未知值回退全部关注）
        saved = (
            settings_store.get_ui_state("reminder_center_category")
            if settings_store is not None else None
        )
        self._category = normalize_category(saved)
        self._snapshot = None
        self._task_goals: dict[int, list[Goal]] = {}
        self._dep_summaries: dict = {}
        self._rule_texts: dict[int, str] = {}
        self._build_ui()
        self.refresh()

    # ---------- 构建 ----------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("提醒中心")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        if self._scale_manager is not None:
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        summary_row = QHBoxLayout()
        self._summary_label = QLabel()
        self._summary_label.setObjectName("mutedLabel")
        self._summary_label.setWordWrap(True)
        summary_row.addWidget(self._summary_label, 1)
        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(self.refresh)
        summary_row.addWidget(refresh_btn)
        layout.addLayout(summary_row)

        category_row = QHBoxLayout()
        category_row.setSpacing(7)
        self._category_buttons: dict[ReminderCategory, QPushButton] = {}
        for category in _CATEGORY_ORDER:
            button = QPushButton(REMINDER_CATEGORY_LABELS[category])
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, c=category: self.set_category(c)
            )
            self._category_buttons[category] = button
            category_row.addWidget(button)
        category_row.addStretch(1)
        layout.addLayout(category_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, spx(6), 0)
        body.setSpacing(10)

        self._regular_title = QLabel("普通任务（0）")
        self._regular_title.setObjectName("sectionTitle")
        body.addWidget(self._regular_title)
        regular_card = QFrame()
        regular_card.setObjectName("card")
        self._regular_box = QVBoxLayout(regular_card)
        self._regular_box.setContentsMargins(12, 10, 12, 10)
        self._regular_box.setSpacing(4)
        body.addWidget(regular_card)

        self._recurring_title = QLabel("周期规则（0）")
        self._recurring_title.setObjectName("sectionTitle")
        body.addWidget(self._recurring_title)
        recurring_card = QFrame()
        recurring_card.setObjectName("card")
        self._recurring_box = QVBoxLayout(recurring_card)
        self._recurring_box.setContentsMargins(12, 10, 12, 10)
        self._recurring_box.setSpacing(4)
        body.addWidget(recurring_card)

        self._overridden_title = QLabel("单独调整的周期实例（0）")
        self._overridden_title.setObjectName("sectionTitle")
        body.addWidget(self._overridden_title)
        overridden_card = QFrame()
        overridden_card.setObjectName("card")
        self._overridden_box = QVBoxLayout(overridden_card)
        self._overridden_box.setContentsMargins(12, 10, 12, 10)
        self._overridden_box.setSpacing(4)
        body.addWidget(overridden_card)

        body.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self._sync_category_buttons()

    # ---------- 分类切换 ----------

    @property
    def current_category(self) -> ReminderCategory:
        return self._category

    def set_category(self, category) -> None:
        """切换分类并立即刷新；通知 / 托盘 / 首页跳转复用此入口。"""
        self._category = normalize_category(category)
        if self._settings is not None:
            self._settings.set_ui_state(
                "reminder_center_category", self._category.value
            )
        self._sync_category_buttons()
        self.refresh()

    def _sync_category_buttons(self) -> None:
        for category, button in self._category_buttons.items():
            active = category is self._category
            button.setChecked(active)
            button.setProperty("buttonStyle", "primary" if active else "")
            button.style().unpolish(button)
            button.style().polish(button)

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        snapshot = self._center.snapshot()
        self._snapshot = snapshot
        self._summary_label.setText(self._summary_text(snapshot))

        section = snapshot.section(self._category)
        tasks = list(section.regular) + list(section.overridden)
        task_ids = [task.id for task in tasks]
        self._task_goals = self._service.get_linked_goals_for_tasks(task_ids)
        self._dep_summaries = (
            self._dependency_service.get_summaries_for_tasks(task_ids)
            if self._dependency_service is not None else {}
        )
        self._rule_texts = self._build_rule_texts(section.overridden)

        self._regular_title.setText(f"普通任务（{len(section.regular)}）")
        self._recurring_title.setText(f"周期规则（{section.rule_count}）")
        self._overridden_title.setText(
            f"单独调整的周期实例（{len(section.overridden)}）"
        )
        self._rebuild_rows(
            self._regular_box, section.regular,
            "当前分类下没有需要处理的普通任务。",
        )
        self._rebuild_rule_cards(section.rule_summaries)
        self._rebuild_rows(
            self._overridden_box, section.overridden,
            "当前分类下没有单独调整的周期实例。",
        )

    @staticmethod
    def _summary_text(snapshot) -> str:
        """规则数量与实例数量分开表述，统计仍按真实实例数。"""

        def part(category: ReminderCategory) -> str:
            section = snapshot.section(category)
            return (
                f"{REMINDER_CATEGORY_LABELS[category]} {section.total} 项"
                f"（普通任务 {len(section.regular)} · "
                f"周期规则 {section.rule_count} · "
                f"周期实例 {section.instance_count}）"
            )

        return " ｜ ".join(
            part(category) for category in CATEGORY_PRIORITY
        )

    def _build_rule_texts(self, recurring_tasks) -> dict[int, str]:
        if self._recurring_service is None:
            return {}
        texts: dict[int, str] = {}
        for task in recurring_tasks:
            rule_id = task.recurrence_rule_id
            if rule_id is None or rule_id in texts:
                continue
            rule = self._recurring_service.get_rule(rule_id)
            if rule is not None:
                texts[rule_id] = recurrence_summary(rule)
        return texts

    @staticmethod
    def _clear_box(box) -> None:
        while box.count():
            item = box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    @staticmethod
    def _empty_label(text: str) -> QLabel:
        empty = QLabel(text)
        empty.setObjectName("emptyLabel")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setContentsMargins(0, 12, 0, 12)
        return empty

    def _rebuild_rows(self, box, tasks, empty_text: str) -> None:
        self._clear_box(box)
        if not tasks:
            box.addWidget(self._empty_label(empty_text))
            return
        for task in tasks:
            box.addWidget(self._make_task_row(task))

    def _rebuild_rule_cards(self, summaries) -> None:
        self._clear_box(self._recurring_box)
        if not summaries:
            self._recurring_box.addWidget(
                self._empty_label("当前分类下没有需要处理的周期规则。")
            )
            return
        for summary in summaries:
            self._recurring_box.addWidget(self._make_rule_card(summary))

    # ---------- 条目 ----------

    def _task_category(self, task: Task, now: datetime) -> ReminderCategory:
        """条目所属分类（按优先级），用于风险标签着色与文案。"""
        if task.is_overdue(now):
            return ReminderCategory.OVERDUE
        if ReminderCenterService.is_today_due(task, now):
            return ReminderCategory.TODAY_DUE
        if ReminderCenterService.is_today_incomplete(task, now):
            return ReminderCategory.TODAY_INCOMPLETE
        return ReminderCategory.UPCOMING

    def _detail_text(self, task: Task, category: ReminderCategory,
                     now: datetime) -> str:
        if category is ReminderCategory.OVERDUE:
            days = (now.date() - task.due_date).days
            return f"逾期 {days} 天" if days >= 1 else "今天已过时"
        if category is ReminderCategory.TODAY_DUE:
            return f"今天 {due_time_label(task.due_time)} 截止"
        if category is ReminderCategory.TODAY_INCOMPLETE:
            return "计划今天"
        return due_soon_label((task.due_date - now.date()).days)

    def _make_task_row(self, task: Task) -> QFrame:
        now = self._snapshot.generated_at
        category = self._task_category(task, now)
        row = _ClickableRow(task.id)
        row.setObjectName("attentionRow")
        row.setProperty("severity", category.value)
        row.clicked.connect(self._open_task_editor)
        outer = QVBoxLayout(row)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(2)

        top = QHBoxLayout()
        top.setSpacing(10)
        detail = QLabel(self._detail_text(task, category, now))
        detail.setObjectName(
            _DETAIL_OBJECT_NAMES.get(category, "mutedLabel")
        )
        detail.setMinimumWidth(spx(88))
        top.addWidget(detail)
        title = QLabel(task.title)
        top.addWidget(title, 1)
        if task.is_recurrence_instance:
            rule_text = self._rule_texts.get(task.recurrence_rule_id, "周期")
            tag = QLabel(f"↻ {rule_text}")
            tag.setObjectName("recurrenceTag")
            top.addWidget(tag)
        summary = self._dep_summaries.get(task.id)
        if (
            summary is not None
            and getattr(summary, "has_pending_predecessors", False)
        ):
            badge = QLabel(f"等待前置 {summary.predecessor_pending}")
            badge.setObjectName("waitingBadge")
            top.addWidget(badge)
        meta = QLabel(
            f"{'★' * task.importance} · "
            f"{TASK_VIEW_STATUS_LABELS[task.view_status(now)]}"
        )
        meta.setObjectName("mutedLabel")
        top.addWidget(meta)
        outer.addLayout(top)

        sub = QLabel(self._sub_line(task))
        sub.setObjectName("faintLabel")
        sub.setWordWrap(True)
        outer.addWidget(sub)
        return row

    def _sub_line(self, task: Task) -> str:
        parts: list[str] = []
        if task.is_recurrence_instance and task.recurrence_occurrence_date:
            parts.append(f"发生 {task.recurrence_occurrence_date:%m-%d}")
        if task.planned_date is not None:
            planned = f"计划 {task.planned_date:%m-%d}"
            if task.planned_time is not None:
                planned += f" {task.planned_time:%H:%M}"
            parts.append(planned)
        due = f"截止 {task.due_date:%m-%d}"
        due += (
            f" {task.due_time:%H:%M}" if task.due_time is not None else " 全天"
        )
        parts.append(due)
        if task.is_recurrence_override:
            parts.append("已单独调整")
        if task.delay_count:
            parts.append(f"延期 {task.delay_count} 次")
        goals = _goal_summary(self._task_goals.get(task.id, []))
        if goals:
            parts.append(f"目标：{goals}")
        return " · ".join(parts)

    # ---------- 周期规则摘要卡 ----------

    def _make_rule_card(self, summary: RuleSummary) -> QFrame:
        card = _ClickableRow(summary.rule_id)
        card.setObjectName("attentionRow")
        card.setProperty("severity", self._category.value)
        card.clicked.connect(self.view_rule_requested.emit)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(2)

        top = QHBoxLayout()
        top.setSpacing(10)
        tag = QLabel(f"↻ {summary.recurrence_text}")
        tag.setObjectName("recurrenceTag")
        top.addWidget(tag)
        title = QLabel(summary.title)
        top.addWidget(title, 1)
        if summary.status_label:
            status = QLabel(summary.status_label)
            status.setObjectName("mutedLabel")
            top.addWidget(status)
        view_btn = QPushButton("查看周期规则")
        view_btn.setObjectName("linkButton")
        view_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        view_btn.clicked.connect(
            lambda _checked=False, rid=summary.rule_id:
            self.view_rule_requested.emit(rid)
        )
        top.addWidget(view_btn)
        outer.addLayout(top)

        counts: list[str] = []
        if summary.overdue_count:
            counts.append(f"当前逾期 {summary.overdue_count} 次")
        if summary.today_due_count:
            counts.append(f"今日截止 {summary.today_due_count} 次")
        if summary.today_incomplete_count:
            counts.append(f"今日待处理 {summary.today_incomplete_count} 次")
        if summary.upcoming_count:
            counts.append(f"近期截止 {summary.upcoming_count} 次")
        middle = QLabel(" · ".join(counts) if counts else "当前没有待处理实例")
        middle.setObjectName("mutedLabel")
        middle.setWordWrap(True)
        outer.addWidget(middle)

        parts: list[str] = [f"本分类涉及 {summary.instance_count} 次"]
        if summary.earliest_date is not None:
            parts.append(f"最早未处理：{summary.earliest_date:%Y-%m-%d}")
        if summary.max_overdue_days > 0:
            parts.append(f"最长逾期 {summary.max_overdue_days} 天")
        goals = _goal_titles_summary(summary.goal_titles)
        if goals:
            parts.append(f"目标:{goals}")
        sub = QLabel(" · ".join(parts))
        sub.setObjectName("faintLabel")
        sub.setWordWrap(True)
        outer.addWidget(sub)
        return card

    # ---------- 交互 ----------

    def _open_task_editor(self, task_id: int) -> None:
        task = self._service.get_task(task_id)
        if task is None:
            self.refresh()
            return
        dialog = TaskDialog(
            self._service, task=task, parent=self,
            dependency_service=self._dependency_service,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()
            self.tasks_changed.emit()

    def apply_ui_scale(self) -> None:
        self._title_rule.apply_ui_scale()
