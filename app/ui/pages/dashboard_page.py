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

from app.models.task import Task, importance_label, importance_stars
from app.services.task_service import TaskService
from app.ui.dialogs.task_dialog import TaskDialog

WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
WEEKDAYS_SHORT = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def overdue_duration_text(task: Task, now: datetime) -> str:
    seconds = max(0, int((now - task.deadline()).total_seconds()))
    if seconds < 24 * 60 * 60:
        return f"已逾期 {seconds // 3600} 小时"
    return f"已逾期 {seconds // (24 * 60 * 60)} 天"


class DashboardPage(QWidget):
    view_all_requested = Signal()

    def __init__(self, service: TaskService, parent: QWidget | None = None):
        super().__init__(parent)
        self._service = service
        self._overdue_tasks: list[Task] = []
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
        layout.addLayout(header)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(14)
        pending_card, self._pending_value = self._make_stat_card("今日待完成")
        completed_card, self._completed_value = self._make_stat_card("今日已完成")
        stats_row.addWidget(pending_card, 1)
        stats_row.addWidget(completed_card, 1)
        stats_row.addWidget(self._make_progress_card(), 1)
        layout.addLayout(stats_row)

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
        overdue_scroll.setMaximumHeight(150)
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
        self._rebuild_overdue(summary.overdue, summary.generated_at)
        self._rebuild_upcoming(summary.upcoming)

    @staticmethod
    def _clear_rows(layout: QVBoxLayout) -> None:
        while layout.count() > 1:
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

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
        due_label.setMinimumWidth(145)
        title = QLabel(task.title)
        duration = QLabel(overdue_duration_text(task, now))
        duration.setObjectName("overdueMeta")
        box.addWidget(due_label)
        box.addWidget(title, 1)
        box.addWidget(duration)
        return row

    def _rebuild_upcoming(self, tasks: list[Task]) -> None:
        self._clear_rows(self._upcoming_layout)
        if not tasks:
            self._upcoming_count_label.setText("")
            empty = QLabel("未来 7 天暂无待办任务，航线平稳。")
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
        box = QHBoxLayout(row)
        box.setContentsMargins(4, 10, 4, 10)
        box.setSpacing(12)
        date_text = f"{task.due_date:%m-%d} {WEEKDAYS_SHORT[task.due_date.weekday()]}"
        if task.due_time is not None:
            date_text += f" {task.due_time:%H:%M}"
        date_label = QLabel(date_text)
        date_label.setObjectName("mutedLabel")
        date_label.setMinimumWidth(120)
        title_label = QLabel(task.title)
        importance = QLabel(
            f"{importance_stars(task.importance)} {importance_label(task.importance)}"
        )
        importance.setObjectName("sectionTitle" if task.importance >= 4 else "mutedLabel")
        box.addWidget(date_label)
        box.addWidget(title_label, 1)
        box.addWidget(importance)
        return row

    def _on_quick_create(self) -> None:
        dialog = TaskDialog(self._service, parent=self)
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()