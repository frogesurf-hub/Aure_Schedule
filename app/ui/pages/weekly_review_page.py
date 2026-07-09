"""周总结页（v0.9）：周导航、实时统计、任务清单、目标推进与手写总结。

统计与业务规则全部在 WeeklyReviewService，本页只负责展示与编排；
刷新统计不覆盖用户已输入的手写文本。
"""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.models.goal import GOAL_STATUS_LABELS, GOAL_TYPE_LABELS
from app.models.task import (
    TASK_VIEW_STATUS_LABELS,
    Task,
    importance_stars,
)
from app.models.weekly_review import WeeklyMetrics
from app.services.task_service import TaskService
from app.services.weekly_review_service import WeeklyReviewService
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl


class _TaskRow(QFrame):
    """周总结中的紧凑任务行；点击打开任务编辑。"""

    clicked = Signal(int)

    def __init__(self, task: Task, meta_text: str, badges: list[str],
                 severity: str = "none"):
        super().__init__()
        self.setObjectName("weeklyTaskRow")
        self.setProperty("severity", severity)
        self._task_id = task.id
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        box = QHBoxLayout(self)
        box.setContentsMargins(10, 6, 10, 6)
        box.setSpacing(10)
        title = QLabel(task.title)
        title.setObjectName("itemTitle")
        box.addWidget(title, 1)
        for badge in badges:
            label = QLabel(badge)
            label.setObjectName("recurrenceTag")
            box.addWidget(label)
        meta = QLabel(meta_text)
        meta.setObjectName("itemMeta")
        box.addWidget(meta)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._task_id)
        super().mouseReleaseEvent(event)


class WeeklyReviewPage(QWidget):
    tasks_changed = Signal()

    def __init__(
        self,
        weekly_service: WeeklyReviewService,
        task_service: TaskService,
        parent: QWidget | None = None,
        dependency_service=None,
        recurring_service=None,
        reflection_service=None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__(parent)
        self._weekly = weekly_service
        self._service = task_service
        self._dependency_service = dependency_service
        self._recurring_service = recurring_service
        self._reflection_service = reflection_service
        self._scale_manager = scale_manager
        self._week_start, self._week_end = weekly_service.current_week()
        self._metrics: WeeklyMetrics | None = None
        self._build_ui()
        self.refresh()

    # ---------- 构建 ----------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("周总结")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addSpacing(18)
        self._prev_btn = QPushButton("上一周")
        self._prev_btn.clicked.connect(lambda: self._shift_week(-1))
        header.addWidget(self._prev_btn)
        self._week_label = QLabel()
        self._week_label.setObjectName("calendarMonthLabel")
        self._week_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._week_label)
        self._next_btn = QPushButton("下一周")
        self._next_btn.clicked.connect(lambda: self._shift_week(1))
        header.addWidget(self._next_btn)
        self._this_week_btn = QPushButton("本周")
        self._this_week_btn.clicked.connect(self._on_this_week)
        header.addWidget(self._this_week_btn)
        header.addStretch(1)
        self._refresh_btn = QPushButton("刷新统计")
        self._refresh_btn.clicked.connect(self.refresh_stats)
        header.addWidget(self._refresh_btn)
        if self._scale_manager is not None:
            header.addSpacing(10)
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, spx(6), 0)
        body.setSpacing(12)

        # 概览统计卡片
        cards = QHBoxLayout()
        cards.setSpacing(12)
        self._card_completed = self._stat_card(cards, "完成任务")
        self._card_plan_rate = self._stat_card(cards, "计划完成率")
        self._card_overdue = self._stat_card(cards, "当前逾期")
        self._card_delays = self._stat_card(cards, "延期次数")
        self._card_recur = self._stat_card(cards, "周期完成率")
        body.addLayout(cards)

        self._overview_label = QLabel()
        self._overview_label.setObjectName("mutedLabel")
        self._overview_label.setWordWrap(True)
        overview_card, overview_box = self._section_card("本周概览")
        overview_box.addWidget(self._overview_label)
        body.addWidget(overview_card)

        completed_card, self._completed_box = self._section_card("完成清单")
        body.addWidget(completed_card)
        risk_card, self._risk_box = self._section_card("未完成与逾期")
        body.addWidget(risk_card)
        delay_card, self._delay_box = self._section_card("延期与复盘")
        body.addWidget(delay_card)
        goal_card, self._goal_box = self._section_card("目标推进")
        body.addWidget(goal_card)

        # 手写总结
        review_card, review_box = self._section_card("手写总结")
        self._summary_edit = self._review_edit(review_box, "本周总述")
        self._wins_edit = self._review_edit(review_box, "做得好的地方")
        self._problems_edit = self._review_edit(review_box, "问题与阻碍")
        self._next_edit = self._review_edit(review_box, "下周调整")
        save_row = QHBoxLayout()
        self._save_hint = QLabel()
        self._save_hint.setObjectName("faintLabel")
        save_row.addWidget(self._save_hint)
        save_row.addStretch(1)
        self._save_btn = QPushButton("保存周总结")
        self._save_btn.setProperty("buttonStyle", "primary")
        self._save_btn.clicked.connect(self._on_save)
        save_row.addWidget(self._save_btn)
        review_box.addLayout(save_row)
        body.addWidget(review_card)
        body.addStretch(1)

        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

    def _stat_card(self, row: QHBoxLayout, caption: str) -> QLabel:
        card = QFrame()
        card.setObjectName("statCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(2)
        value = QLabel("—")
        value.setObjectName("statValue")
        caption_label = QLabel(caption)
        caption_label.setObjectName("statCaption")
        box.addWidget(value)
        box.addWidget(caption_label)
        row.addWidget(card, 1)
        return value

    def _section_card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 12)
        box.setSpacing(6)
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        box.addWidget(title_label)
        return card, box

    def _review_edit(self, box: QVBoxLayout, caption: str) -> QTextEdit:
        label = QLabel(caption)
        label.setObjectName("mutedLabel")
        box.addWidget(label)
        edit = QTextEdit()
        edit.setFixedHeight(spx(64))
        box.addWidget(edit)
        return edit

    # ---------- 数据 ----------

    def refresh(self) -> None:
        """切周 / 页面进入：刷新统计并加载该周已保存的手写总结。"""
        self.refresh_stats()
        self._load_review_texts()

    def refresh_stats(self) -> None:
        """只刷新统计与清单，不触碰手写文本。"""
        self._week_label.setText(
            f"{self._week_start.isoformat()} ～ {self._week_end.isoformat()}"
        )
        metrics = self._weekly.compute_metrics(self._week_start)
        self._metrics = metrics
        self._card_completed.setText(str(metrics.completed_total))
        rate = metrics.plan_completion_rate
        self._card_plan_rate.setText("—" if rate is None else f"{rate}%")
        self._card_overdue.setText(str(metrics.current_overdue))
        self._card_delays.setText(str(metrics.delay_events))
        recur_rate = metrics.recur_completion_rate
        self._card_recur.setText(
            "—" if recur_rate is None else f"{recur_rate}%"
        )
        self._overview_label.setText(
            f"本周完成 {metrics.completed_total} 项"
            f"（5 星 {metrics.completed_five_star} · 周期 "
            f"{metrics.completed_recurring} · 普通 {metrics.completed_regular}）；"
            f"计划 {metrics.planned_total} 项、完成 {metrics.planned_completed} 项；"
            f"截止 {metrics.due_in_week} 项、本周新逾期 {metrics.overdue_new} 项、"
            f"本周解决逾期 {metrics.overdue_resolved} 项；"
            f"延期 {metrics.delay_events} 次（涉及 {metrics.delayed_task_count} 项，"
            f"多次延期 {metrics.multi_delay_task_count} 项）；"
            f"周期实例 {metrics.recur_total} 项"
            f"（跳过 {metrics.recur_skipped} · 单次调整 {metrics.recur_override}）。"
        )
        self._rebuild_completed(metrics)
        self._rebuild_risk(metrics)
        self._rebuild_delay(metrics)
        self._rebuild_goals(metrics)

    def _clear_section(self, box: QVBoxLayout) -> None:
        # 保留第一个（区块标题），清掉其余行
        while box.count() > 1:
            item = box.takeAt(1)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _reflection_flags(self, tasks: list[Task]) -> dict[int, int]:
        if self._reflection_service is None or not tasks:
            return {}
        return self._reflection_service.reflection_counts(
            task.id for task in tasks
        )

    def _task_meta(self, task: Task) -> str:
        parts = []
        if task.planned_date is not None:
            parts.append(f"计划 {task.planned_date:%m-%d}")
        parts.append(f"截止 {task.due_date:%m-%d}")
        if task.completed_at is not None:
            parts.append(f"完成 {task.completed_at:%m-%d %H:%M}")
        parts.append(importance_stars(task.importance))
        return " · ".join(parts)

    def _badges(self, task: Task, reflected: bool) -> list[str]:
        badges = []
        if task.is_recurrence_instance:
            badges.append("↻ 周期")
        if task.has_been_delayed:
            badges.append(f"延期 {task.delay_count}")
        if reflected:
            badges.append("已复盘")
        return badges

    def _add_rows(self, box: QVBoxLayout, tasks: list[Task],
                  empty_text: str, severity: str = "none",
                  limit: int = 8) -> None:
        if not tasks:
            empty = QLabel(empty_text)
            empty.setObjectName("faintLabel")
            box.addWidget(empty)
            return
        flags = self._reflection_flags(tasks)
        goals = self._service.get_linked_goals_for_tasks(
            task.id for task in tasks
        )
        now = self._service.current_time()
        for task in tasks[:limit]:
            meta = self._task_meta(task)
            linked = goals.get(task.id, [])
            if linked:
                meta = f"{linked[0].title} · {meta}"
            row = _TaskRow(
                task,
                f"{TASK_VIEW_STATUS_LABELS[task.view_status(now)]} · {meta}",
                self._badges(task, flags.get(task.id, 0) > 0),
                severity=severity,
            )
            row.clicked.connect(self._open_task)
            box.addWidget(row)
        if len(tasks) > limit:
            more = QLabel(f"另有 {len(tasks) - limit} 项")
            more.setObjectName("faintLabel")
            box.addWidget(more)

    def _rebuild_completed(self, metrics: WeeklyMetrics) -> None:
        self._clear_section(self._completed_box)
        self._add_rows(
            self._completed_box, metrics.completed_tasks,
            "本周还没有完成的任务。",
        )

    def _rebuild_risk(self, metrics: WeeklyMetrics) -> None:
        self._clear_section(self._risk_box)
        if metrics.overdue_tasks:
            label = QLabel(f"当前逾期 {len(metrics.overdue_tasks)} 项")
            label.setObjectName("overdueTitle")
            self._risk_box.addWidget(label)
            self._add_rows(
                self._risk_box, metrics.overdue_tasks, "", severity="overdue",
                limit=5,
            )
        pending = [
            t for t in metrics.unfinished_tasks
            if t not in metrics.overdue_tasks
        ]
        self._add_rows(
            self._risk_box, pending,
            "计划在本周的任务都已完成。" if not metrics.overdue_tasks
            else "没有其他未完成的本周计划任务。",
            limit=5,
        )

    def _rebuild_delay(self, metrics: WeeklyMetrics) -> None:
        self._clear_section(self._delay_box)
        summary = QLabel(
            f"本周延期 {metrics.delay_events} 次 · "
            f"涉及 {metrics.delayed_task_count} 项任务 · "
            f"本周复盘记录 {metrics.reflection_count} 条"
        )
        summary.setObjectName("mutedLabel")
        self._delay_box.addWidget(summary)
        self._add_rows(
            self._delay_box, metrics.delayed_tasks,
            "本周没有延期记录。", limit=5,
        )

    def _rebuild_goals(self, metrics: WeeklyMetrics) -> None:
        self._clear_section(self._goal_box)
        if not metrics.goal_progress:
            empty = QLabel("本周暂无与目标关联的完成或风险任务。")
            empty.setObjectName("faintLabel")
            self._goal_box.addWidget(empty)
            return
        for row in metrics.goal_progress:
            goal = row.goal
            label = QLabel(
                f"{GOAL_TYPE_LABELS[goal.goal_type]} · {goal.title}  "
                f"完成 {row.completed_count} 项 · 风险 {row.risk_count} 项 · "
                f"进度 {goal.progress}% · {GOAL_STATUS_LABELS[goal.status]}"
            )
            label.setObjectName("mutedLabel")
            self._goal_box.addWidget(label)

    def _load_review_texts(self) -> None:
        review = self._weekly.get_review(self._week_start, self._week_end)
        self._summary_edit.setPlainText(review.summary_text if review else "")
        self._wins_edit.setPlainText(review.wins_text if review else "")
        self._problems_edit.setPlainText(
            review.problems_text if review else ""
        )
        self._next_edit.setPlainText(review.next_week_text if review else "")
        if review is not None and review.updated_at is not None:
            self._save_hint.setText(
                f"上次保存：{review.updated_at:%Y-%m-%d %H:%M}"
            )
        else:
            self._save_hint.setText("本周尚未保存总结。")

    # ---------- 交互 ----------

    def _shift_week(self, delta: int) -> None:
        self._week_start, self._week_end = self._weekly.shift_week(
            self._week_start, delta
        )
        self.refresh()

    def _on_this_week(self) -> None:
        self._week_start, self._week_end = self._weekly.current_week()
        self.refresh()

    def _on_save(self) -> None:
        review = self._weekly.save_review(
            self._week_start,
            self._week_end,
            summary_text=self._summary_edit.toPlainText(),
            wins_text=self._wins_edit.toPlainText(),
            problems_text=self._problems_edit.toPlainText(),
            next_week_text=self._next_edit.toPlainText(),
            metrics=self._metrics,
        )
        self._save_hint.setText(
            f"已保存：{review.updated_at:%Y-%m-%d %H:%M}"
        )

    def _open_task(self, task_id: int) -> None:
        task = self._service.get_task(task_id)
        if task is None:
            self.refresh_stats()
            return
        dialog = TaskDialog(
            self._service,
            task=task,
            parent=self,
            dependency_service=self._dependency_service,
            recurring_service=self._recurring_service,
            reflection_service=self._reflection_service,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh_stats()   # 只刷统计，不覆盖手写文本
            self.tasks_changed.emit()

    def apply_ui_scale(self) -> None:
        self._title_rule.apply_ui_scale()
        for edit in (
            self._summary_edit, self._wins_edit,
            self._problems_edit, self._next_edit,
        ):
            edit.setFixedHeight(spx(64))
