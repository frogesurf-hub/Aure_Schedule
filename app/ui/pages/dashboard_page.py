"""首页：今日统计、当前逾期任务和未来 7 天待办。"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.models.goal import GOAL_TYPE_LABELS, Goal
from app.models.reminder import AttentionItem, ReminderSeverity
from app.models.task_goal_link import GoalTaskStats
from app.models.task import Task, importance_label, importance_stars
from app.models.task_dependency import TaskDependencySummary
from app.services.goal_service import GoalService
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import TaskService
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl

WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
WEEKDAYS_SHORT = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def overdue_duration_text(task: Task, now: datetime) -> str:
    seconds = max(0, int((now - task.deadline()).total_seconds()))
    if seconds < 24 * 60 * 60:
        return f"已逾期 {seconds // 3600} 小时"
    return f"已逾期 {seconds // (24 * 60 * 60)} 天"


class _ClickableFrame(QFrame):
    """可点击的行框；点击发出 clicked(task_id)。"""

    clicked = Signal(int)

    def __init__(self, task_id: int, parent: QWidget | None = None):
        super().__init__(parent)
        self._task_id = task_id
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._task_id)
        super().mouseReleaseEvent(event)


class DashboardPage(QWidget):
    view_all_requested = Signal()
    # v1.1.1：“需要关注”→ 提醒中心（全部关注）
    view_reminder_center_requested = Signal()
    view_goals_requested = Signal()
    view_weekly_requested = Signal()
    view_repentance_requested = Signal()

    def __init__(
        self,
        service: TaskService,
        goal_service: GoalService,
        parent: QWidget | None = None,
        dependency_service: TaskDependencyService | None = None,
        scale_manager: UiScaleManager | None = None,
        reminder_service=None,
        weekly_review_service=None,
    ):
        super().__init__(parent)
        self._service = service
        self._goal_service = goal_service
        self._dependency_service = dependency_service
        self._scale_manager = scale_manager
        self._reminder_service = reminder_service
        self._weekly_review_service = weekly_review_service
        self._overdue_tasks: list[Task] = []
        self._goal_overview: list[Goal] = []
        self._goal_task_stats: dict[int, GoalTaskStats] = {}
        self._dependency_summaries: dict[int, TaskDependencySummary] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(4)
        page_title = QLabel("首页")
        page_title.setObjectName("pageTitle")
        self._date_label = QLabel()
        self._date_label.setObjectName("mutedLabel")
        title_box.addWidget(page_title)
        title_box.addWidget(self._date_label)
        header.addLayout(title_box)
        header.addStretch(1)
        new_btn = QPushButton("快速新建任务")
        new_btn.setProperty("buttonStyle", "primary")
        new_btn.clicked.connect(self._on_quick_create)
        view_all_btn = QPushButton("查看全部任务")
        view_all_btn.clicked.connect(self.view_all_requested.emit)
        header.addWidget(new_btn)
        header.addWidget(view_all_btn)
        if self._scale_manager is not None:
            header.addSpacing(10)
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        # 周总结 / 忏悔页轻量联动行（v0.9）
        self._week_stats_label = None
        if self._weekly_review_service is not None:
            week_row = QHBoxLayout()
            week_row.setSpacing(8)
            self._week_stats_label = QLabel()
            self._week_stats_label.setObjectName("mutedLabel")
            week_row.addWidget(self._week_stats_label)
            weekly_btn = QPushButton("查看周总结")
            weekly_btn.setObjectName("linkButton")
            weekly_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            weekly_btn.clicked.connect(self.view_weekly_requested.emit)
            week_row.addWidget(weekly_btn)
            self._repentance_hint = QLabel()
            self._repentance_hint.setObjectName("faintLabel")
            week_row.addWidget(self._repentance_hint)
            repentance_btn = QPushButton("打开忏悔页")
            repentance_btn.setObjectName("linkButton")
            repentance_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            repentance_btn.clicked.connect(self.view_repentance_requested.emit)
            week_row.addWidget(repentance_btn)
            week_row.addStretch(1)
            layout.addLayout(week_row)

        # “需要关注”区域（与提醒开关无关；无提醒服务时不显示）
        self._attention_section = None
        if self._reminder_service is not None:
            self._attention_section = self._build_attention_section()
            layout.addWidget(self._attention_section)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(14)
        pending_card, self._pending_value = self._make_stat_card("今日待完成")
        completed_card, self._completed_value = self._make_stat_card("今日已完成")
        stats_row.addWidget(pending_card, 1)
        stats_row.addWidget(completed_card, 1)
        stats_row.addWidget(self._make_progress_card(), 1)
        layout.addLayout(stats_row)

        goal_section = QFrame()
        goal_section.setObjectName("card")
        goal_box = QVBoxLayout(goal_section)
        goal_box.setContentsMargins(18, 14, 18, 10)
        goal_box.setSpacing(6)
        goal_header = QHBoxLayout()
        goal_title = QLabel("当前目标")
        goal_title.setObjectName("sectionTitle")
        self._goal_count_label = QLabel()
        self._goal_count_label.setObjectName("faintLabel")
        view_goals = QPushButton("查看目标中心")
        view_goals.clicked.connect(self.view_goals_requested.emit)
        goal_header.addWidget(goal_title)
        goal_header.addStretch(1)
        goal_header.addWidget(self._goal_count_label)
        goal_header.addWidget(view_goals)
        goal_box.addLayout(goal_header)
        goal_container = QWidget()
        self._goal_layout = QVBoxLayout(goal_container)
        self._goal_layout.setContentsMargins(0, 0, 0, 0)
        self._goal_layout.setSpacing(0)
        self._goal_layout.addStretch(1)
        goal_box.addWidget(goal_container)
        layout.addWidget(goal_section)

        overdue_section = QFrame()
        overdue_section.setObjectName("overdueCard")
        overdue_box = QVBoxLayout(overdue_section)
        overdue_box.setContentsMargins(18, 14, 18, 10)
        overdue_box.setSpacing(6)
        overdue_header = QHBoxLayout()
        overdue_title = QLabel("已逾期任务")
        overdue_title.setObjectName("overdueTitle")
        self._overdue_count_label = QLabel()
        self._overdue_count_label.setObjectName("faintLabel")
        overdue_header.addWidget(overdue_title)
        overdue_header.addStretch(1)
        overdue_header.addWidget(self._overdue_count_label)
        overdue_box.addLayout(overdue_header)
        overdue_scroll = QScrollArea()
        overdue_scroll.setWidgetResizable(True)
        self._overdue_scroll = overdue_scroll
        overdue_scroll.setMaximumHeight(spx(150))
        overdue_container = QWidget()
        self._overdue_layout = QVBoxLayout(overdue_container)
        self._overdue_layout.setContentsMargins(0, 0, 0, 0)
        self._overdue_layout.setSpacing(0)
        self._overdue_layout.addStretch(1)
        overdue_scroll.setWidget(overdue_container)
        overdue_box.addWidget(overdue_scroll)
        layout.addWidget(overdue_section)

        upcoming_section = QFrame()
        upcoming_section.setObjectName("card")
        section_layout = QVBoxLayout(upcoming_section)
        section_layout.setContentsMargins(18, 16, 18, 12)
        section_layout.setSpacing(8)
        section_header = QHBoxLayout()
        section_title = QLabel("即将到期 · 未来 7 天")
        section_title.setObjectName("sectionTitle")
        self._upcoming_count_label = QLabel()
        self._upcoming_count_label.setObjectName("faintLabel")
        section_header.addWidget(section_title)
        section_header.addStretch(1)
        section_header.addWidget(self._upcoming_count_label)
        section_layout.addLayout(section_header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        self._upcoming_layout = QVBoxLayout(container)
        self._upcoming_layout.setContentsMargins(0, 0, 0, 0)
        self._upcoming_layout.setSpacing(0)
        self._upcoming_layout.addStretch(1)
        scroll.setWidget(container)
        section_layout.addWidget(scroll, 1)
        layout.addWidget(upcoming_section, 1)

    def _build_attention_section(self) -> QFrame:
        card = QFrame()
        card.setObjectName("attentionCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 12)
        box.setSpacing(6)
        header = QHBoxLayout()
        title = QLabel("需要关注")
        title.setObjectName("attentionTitle")
        self._attention_count_label = QLabel()
        self._attention_count_label.setObjectName("faintLabel")
        view_all = QPushButton("查看全部")
        view_all.setObjectName("linkButton")
        view_all.setCursor(Qt.CursorShape.PointingHandCursor)
        view_all.clicked.connect(self.view_reminder_center_requested.emit)
        self._attention_more_btn = view_all
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self._attention_count_label)
        header.addWidget(view_all)
        box.addLayout(header)
        container = QWidget()
        self._attention_layout = QVBoxLayout(container)
        self._attention_layout.setContentsMargins(0, 0, 0, 0)
        self._attention_layout.setSpacing(0)
        self._attention_layout.addStretch(1)
        box.addWidget(container)
        return card

    def apply_ui_scale(self) -> None:
        """按当前全局缩放重设代码内尺寸（基准值 × 倍率，不累乘）。"""
        self._title_rule.apply_ui_scale()
        self._overdue_scroll.setMaximumHeight(spx(150))

    def _make_stat_card(self, caption: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setObjectName("statCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 14)
        box.setSpacing(2)
        value = QLabel("0")
        value.setObjectName("statValue")
        caption_label = QLabel(caption)
        caption_label.setObjectName("statCaption")
        box.addWidget(value)
        box.addWidget(caption_label)
        return card, value

    def _make_progress_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("statCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 14)
        box.setSpacing(6)
        self._progress_value = QLabel("—")
        self._progress_value.setObjectName("statValue")
        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setTextVisible(False)
        self._progress_caption = QLabel("今日完成进度")
        self._progress_caption.setObjectName("statCaption")
        box.addWidget(self._progress_value)
        box.addWidget(self._progress_bar)
        box.addWidget(self._progress_caption)
        return card

    def refresh(self) -> None:
        summary = self._service.get_dashboard_summary()
        today = summary.today
        self._date_label.setText(
            f"{today.year} 年 {today.month} 月 {today.day} 日 · {WEEKDAYS[today.weekday()]}"
        )
        self._pending_value.setText(str(summary.today_pending))
        self._completed_value.setText(str(summary.today_completed))
        percent = summary.progress_percent
        if percent is None:
            self._progress_value.setText("—")
            self._progress_bar.setValue(0)
            self._progress_caption.setText("今日暂无任务")
        else:
            self._progress_value.setText(f"{percent}%")
            self._progress_bar.setValue(percent)
            self._progress_caption.setText(
                f"今日完成进度 · {summary.today_completed}/{summary.today_total}"
            )
        self._overdue_scroll.setMaximumHeight(spx(150))
        goals = self._goal_service.get_active_overview(3)
        self._goal_task_stats = self._goal_service.get_task_stats_for_goals(
            goal.id for goal in goals
        )
        self._dependency_summaries = (
            self._dependency_service.get_summaries_for_tasks(
                task.id for task in summary.overdue + summary.upcoming
            )
            if self._dependency_service is not None else {}
        )
        self._rebuild_goals(goals)
        self._rebuild_overdue(summary.overdue, summary.generated_at)
        self._rebuild_upcoming(summary.upcoming)
        if self._attention_section is not None:
            self._rebuild_attention()
        if self._week_stats_label is not None:
            completed, delays, overdue_count = (
                self._weekly_review_service.quick_week_stats()
            )
            self._week_stats_label.setText(
                f"本周完成 {completed} 项 · 延期 {delays} 次 · "
                f"当前逾期 {overdue_count} 项"
            )
            self._repentance_hint.setText(
                "当前逾期任务较多，建议进行复盘"
                if overdue_count >= 3 else ""
            )

    def _rebuild_attention(self) -> None:
        self._clear_rows(self._attention_layout)
        items, total = self._reminder_service.attention_items()
        if not items:
            self._attention_count_label.setText("")
            self._attention_more_btn.setVisible(False)
            empty = QLabel("当前没有需要关注的截止任务。")
            empty.setObjectName("emptyLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setContentsMargins(0, 10, 0, 10)
            self._attention_layout.insertWidget(0, empty)
            return
        self._attention_count_label.setText(f"共 {total} 项")
        # 首页只显示前几项；完整列表在提醒中心，入口常驻（v1.1.1）
        self._attention_more_btn.setVisible(True)
        for index, item in enumerate(items):
            self._attention_layout.insertWidget(
                index, self._make_attention_row(item)
            )

    def _make_attention_row(self, item: AttentionItem) -> QFrame:
        row = _ClickableFrame(item.task_id)
        row.setObjectName("attentionRow")
        row.setProperty("severity", item.severity.value)
        row.clicked.connect(self._open_task_editor)
        box = QHBoxLayout(row)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(10)
        detail = QLabel(item.detail)
        detail.setObjectName({
            ReminderSeverity.OVERDUE: "attentionDetailOverdue",
            ReminderSeverity.TODAY: "attentionDetailToday",
            ReminderSeverity.SOON: "attentionDetailSoon",
        }[item.severity])
        detail.setMinimumWidth(spx(72))
        title = QLabel(item.title)
        due = f"{item.due_date:%m-%d}"
        if item.due_time is not None:
            due += f" {item.due_time:%H:%M}"
        meta = QLabel(f"{due} · {item.status_text}")
        meta.setObjectName("mutedLabel")
        box.addWidget(detail)
        box.addWidget(title, 1)
        if item.is_recurrence:
            tag = QLabel("↻ 周期")
            tag.setObjectName("recurrenceTag")
            box.addWidget(tag)
        if item.waiting:
            badge = QLabel(f"等待前置 {item.waiting}")
            badge.setObjectName("waitingBadge")
            box.addWidget(badge)
        box.addWidget(meta)
        return row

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

    def _waiting_badge(self, task: Task) -> QLabel | None:
        """未完成且有未完成前置任务时返回小型等待提示，否则 None。"""
        if task.is_completed:
            return None
        summary = self._dependency_summaries.get(task.id)
        if summary is None or not summary.has_pending_predecessors:
            return None
        badge = QLabel(f"等待前置 {summary.predecessor_pending}")
        badge.setObjectName("waitingBadge")
        return badge

    @staticmethod
    def _clear_rows(layout: QVBoxLayout) -> None:
        while layout.count() > 1:
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild_goals(self, goals: list[Goal]) -> None:
        self._clear_rows(self._goal_layout)
        self._goal_overview = goals
        if not goals:
            self._goal_count_label.setText("")
            empty = QLabel("暂无进行中目标，先写下新的一页。")
            empty.setObjectName("emptyLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setContentsMargins(0, 10, 0, 10)
            self._goal_layout.insertWidget(0, empty)
            return
        self._goal_count_label.setText(f"显示 {len(goals)} 项")
        for index, goal in enumerate(goals):
            self._goal_layout.insertWidget(
                index, self._make_goal_row(goal, self._goal_task_stats[goal.id])
            )

    def _make_goal_row(self, goal: Goal, stats: GoalTaskStats) -> QFrame:
        row = QFrame()
        row.setObjectName("goalOverviewRow")
        box = QHBoxLayout(row)
        box.setContentsMargins(4, 7, 4, 7)
        box.setSpacing(10)
        goal_type = QLabel(GOAL_TYPE_LABELS[goal.goal_type])
        goal_type.setObjectName("goalTypeLabel")
        goal_type.setMinimumWidth(spx(105))
        title = QLabel(goal.title)
        progress = QProgressBar()
        progress.setRange(0, 100)
        task_summary = QLabel(
            f"关联任务完成 {stats.completed} / {stats.total}"
            if stats.total else "暂无关联任务"
        )
        task_summary.setObjectName("mutedLabel")
        task_summary.setMinimumWidth(spx(145))
        progress.setValue(goal.progress)
        progress.setTextVisible(False)
        progress.setFixedWidth(spx(150))
        percent = QLabel(f"{goal.progress}%")
        percent.setObjectName("mutedLabel")
        percent.setMinimumWidth(spx(38))
        end_date = QLabel(f"至 {goal.end_date.isoformat()}")
        end_date.setObjectName("mutedLabel")
        box.addWidget(goal_type)
        box.addWidget(title, 1)
        box.addWidget(progress)
        box.addWidget(percent)
        box.addWidget(task_summary)
        box.addWidget(end_date)
        return row

    def _rebuild_overdue(self, tasks: list[Task], now: datetime) -> None:
        self._clear_rows(self._overdue_layout)
        self._overdue_tasks = tasks
        if not tasks:
            self._overdue_count_label.setText("")
            empty = QLabel("暂无逾期任务")
            empty.setObjectName("emptyLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setContentsMargins(0, 12, 0, 12)
            self._overdue_layout.insertWidget(0, empty)
            return
        self._overdue_count_label.setText(f"共 {len(tasks)} 项")
        for index, task in enumerate(tasks):
            self._overdue_layout.insertWidget(index, self._make_overdue_row(task, now))

    def _make_overdue_row(self, task: Task, now: datetime) -> QFrame:
        row = QFrame()
        row.setObjectName("overdueRow")
        box = QHBoxLayout(row)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(12)
        due = task.due_date.isoformat()
        if task.due_time:
            due += f" {task.due_time:%H:%M}"
        due_label = QLabel(due)
        due_label.setObjectName("overdueMeta")
        due_label.setMinimumWidth(spx(145))
        title = QLabel(task.title)
        duration = QLabel(overdue_duration_text(task, now))
        duration.setObjectName("overdueMeta")
        box.addWidget(due_label)
        box.addWidget(title, 1)
        recurrence = self._recurrence_tag(task)
        if recurrence is not None:
            box.addWidget(recurrence)
        badge = self._waiting_badge(task)
        if badge is not None:
            box.addWidget(badge)
        box.addWidget(duration)
        return row

    @staticmethod
    def _recurrence_tag(task: Task) -> QLabel | None:
        """周期实例的轻量来源标记；普通任务返回 None。"""
        if not task.is_recurrence_instance:
            return None
        tag = QLabel("↻ 周期")
        tag.setObjectName("recurrenceTag")
        return tag

    def _rebuild_upcoming(self, tasks: list[Task]) -> None:
        self._clear_rows(self._upcoming_layout)
        if not tasks:
            self._upcoming_count_label.setText("")
            empty = QLabel("未来 7 天暂无待办任务，日程安然。")
            empty.setObjectName("emptyLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setContentsMargins(0, 24, 0, 24)
            self._upcoming_layout.insertWidget(0, empty)
            return
        self._upcoming_count_label.setText(f"共 {len(tasks)} 项")
        for index, task in enumerate(tasks):
            self._upcoming_layout.insertWidget(index, self._make_task_row(task))

    def _make_task_row(self, task: Task) -> QFrame:
        row = QFrame()
        row.setObjectName("upcomingRow")
        # 重要性渐进层级：左侧强调条 + 弱背景由 QSS 按该属性渲染；
        # 即将到期区不含已完成/已逾期任务，状态优先级不受影响。
        row.setProperty("importanceLevel", str(task.importance))
        box = QHBoxLayout(row)
        box.setContentsMargins(8, 10, 4, 10)
        box.setSpacing(12)
        date_text = f"{task.due_date:%m-%d} {WEEKDAYS_SHORT[task.due_date.weekday()]}"
        if task.due_time is not None:
            date_text += f" {task.due_time:%H:%M}"
        date_label = QLabel(date_text)
        date_label.setObjectName("mutedLabel")
        date_label.setMinimumWidth(spx(120))
        title_label = QLabel(task.title)
        importance = QLabel(
            f"{importance_stars(task.importance)} {importance_label(task.importance)}"
        )
        # 5 星星标与“极高”文字用深古金强调；4 星保持章节标题色；其余降噪
        if task.importance == 5:
            importance.setObjectName("importanceTop")
        elif task.importance == 4:
            importance.setObjectName("sectionTitle")
        else:
            importance.setObjectName("mutedLabel")
        box.addWidget(date_label)
        box.addWidget(title_label, 1)
        recurrence = self._recurrence_tag(task)
        if recurrence is not None:
            box.addWidget(recurrence)
        badge = self._waiting_badge(task)
        if badge is not None:
            box.addWidget(badge)
        box.addWidget(importance)
        return row

    def _on_quick_create(self) -> None:
        dialog = TaskDialog(
            self._service,
            parent=self,
            dependency_service=self._dependency_service,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()