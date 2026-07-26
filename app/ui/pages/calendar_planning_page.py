"""日历计划页：月视图 + 单日计划面板（v0.5 基础版）。

计划与截止字段只负责日历展示；快速完成与恢复始终通过 TaskService
正式入口，不在 UI 层复制状态、历史、依赖、提醒或周期业务规则。
"""
from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.database.connection import DatabaseError
from app.models.goal import Goal
from app.models.task_dependency import TaskDependencySummary
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import (
    DayPlan,
    TaskService,
    TaskServiceError,
    TaskValidationError,
)
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.calendar_day_cell import (
    CalendarDayCell,
    plan_task_payload,
)
from app.ui.widgets.calendar_quick_complete_button import (
    CalendarQuickCompleteButton,
)
from app.ui.widgets.calendar_task_item import CalendarTaskItem
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl
from app.utils.dates import WEEKDAY_LABELS, clamp_day, month_grid, shift_month

_MAX_GRID_ROWS = 7  # 表头 1 行 + 最多 6 周


class CalendarPlanningPage(QWidget):
    # 日历任务变更后通知主窗口刷新所有任务相关页面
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
        self._settings = settings_store
        today = service.current_time().date()
        self._selected_date: date = today
        self._visible_month: tuple[int, int] = (today.year, today.month)
        self._last_saved_position: tuple[str, str] | None = None
        self._restore_position()
        self._day_plans: dict[date, DayPlan] = {}
        self._task_goals: dict[int, list[Goal]] = {}
        self._recurrence_labels: dict[int, str] = {}
        self._dependency_summaries: dict[int, TaskDependencySummary] = {}
        self._quick_complete_in_flight: set[int] = set()
        self._build_ui()
        self.refresh()

    # ---------- v1.2：记住上次月份与选中日期 ----------

    def _restore_position(self) -> None:
        """恢复上次浏览位置；数据损坏时保持默认（今天）。"""
        if self._settings is None:
            return
        saved_date = self._settings.get_ui_state("calendar_selected_date")
        saved_month = self._settings.get_ui_state("calendar_visible_month")
        try:
            if isinstance(saved_date, str) and saved_date:
                day = date.fromisoformat(saved_date)
                self._selected_date = day
                self._visible_month = (day.year, day.month)
            if isinstance(saved_month, str) and saved_month:
                year_text, month_text = saved_month.split("-")
                year, month = int(year_text), int(month_text)
                if 1 <= month <= 12:
                    self._visible_month = (year, month)
        except (ValueError, TypeError):
            pass

    def _persist_position(self) -> None:
        if self._settings is None:
            return
        month = f"{self._visible_month[0]:04d}-{self._visible_month[1]:02d}"
        state = (month, self._selected_date.isoformat())
        if state == self._last_saved_position:
            return
        self._last_saved_position = state
        self._settings.set_ui_state("calendar_visible_month", month)
        self._settings.set_ui_state("calendar_selected_date", state[1])

    # ---------- 构建 ----------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("日历计划")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addSpacing(18)

        self._prev_btn = QPushButton("◀")
        self._prev_btn.setObjectName("calendarNavButton")
        self._prev_btn.setToolTip("上个月")
        self._prev_btn.clicked.connect(lambda: self._shift_visible_month(-1))
        header.addWidget(self._prev_btn)

        self._month_label = QLabel()
        self._month_label.setObjectName("calendarMonthLabel")
        self._month_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self._month_label)

        self._next_btn = QPushButton("▶")
        self._next_btn.setObjectName("calendarNavButton")
        self._next_btn.setToolTip("下个月")
        self._next_btn.clicked.connect(lambda: self._shift_visible_month(1))
        header.addWidget(self._next_btn)

        header.addSpacing(6)
        self._today_btn = QPushButton("今天")
        self._today_btn.clicked.connect(self._on_today)
        header.addWidget(self._today_btn)

        header.addStretch(1)
        if self._recurring_service is not None:
            recurring_btn = QPushButton("新建周期任务")
            recurring_btn.clicked.connect(self._on_create_recurring)
            header.addWidget(recurring_btn)
            header.addSpacing(6)
        if self._scale_manager is not None:
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        body = QHBoxLayout()
        body.setSpacing(14)

        # 月视图：放入滚动区，极端缩放 + 小窗口时垂直滚动而不是裁切
        grid_container = QWidget()
        self._grid = QGridLayout(grid_container)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(spx(4))
        for column in range(7):
            self._grid.setColumnStretch(column, 1)
        grid_scroll = QScrollArea()
        grid_scroll.setWidgetResizable(True)
        grid_scroll.setWidget(grid_container)
        body.addWidget(grid_scroll, 2)

        # 单日计划面板
        panel = QFrame()
        panel.setObjectName("dayPanel")
        self._panel = panel
        panel_box = QVBoxLayout(panel)
        panel_box.setContentsMargins(14, 12, 14, 12)
        panel_box.setSpacing(8)
        self._panel_title = QLabel()
        self._panel_title.setObjectName("dayPanelTitle")
        panel_box.addWidget(self._panel_title)

        panel_scroll = QScrollArea()
        panel_scroll.setWidgetResizable(True)
        sections = QWidget()
        self._sections_box = QVBoxLayout(sections)
        self._sections_box.setContentsMargins(0, 0, 0, 0)
        self._sections_box.setSpacing(6)
        self._sections_box.addStretch(1)
        panel_scroll.setWidget(sections)
        panel_box.addWidget(panel_scroll, 1)

        self._create_btn = QPushButton("在此日期新建任务")
        self._create_btn.setProperty("buttonStyle", "primary")
        self._create_btn.clicked.connect(self._on_create_for_selected)
        panel_box.addWidget(self._create_btn)
        body.addWidget(panel, 1)

        layout.addLayout(body, 1)
        self.apply_ui_scale()

    def apply_ui_scale(self) -> None:
        """按当前全局缩放重设代码内尺寸（基准值 × 倍率，不累乘）。"""
        self._title_rule.apply_ui_scale()
        self._panel.setMinimumWidth(spx(272))
        self._grid.setSpacing(spx(4))
        for btn in (self._prev_btn, self._next_btn):
            btn.setFixedWidth(spx(36))
        for cell in self.findChildren(CalendarDayCell):
            cell.apply_ui_scale()
        for item in self.findChildren(CalendarTaskItem):
            item.apply_ui_scale()

    # ---------- 数据刷新 ----------

    def refresh(self) -> None:
        now = self._service.current_time()
        year, month = self._visible_month
        weeks = month_grid(year, month)
        if self._recurring_service is not None:
            # 为当前月视图覆盖的日期范围幂等补充周期实例；
            # 服务内部只生成今天及以后，浏览过去月份不补历史欠账
            self._recurring_service.ensure_instances_for_range(
                weeks[0][0], weeks[-1][-1], now
            )
        self._day_plans = self._service.get_calendar_days(
            weeks[0][0], weeks[-1][-1], now
        )
        all_tasks = [
            task
            for plan in self._day_plans.values()
            for task in plan.all_tasks
        ]
        task_ids = {task.id for task in all_tasks}
        self._recurrence_labels = (
            self._recurring_service.type_labels_for_tasks(all_tasks)
            if self._recurring_service is not None else {}
        )
        self._task_goals = self._service.get_linked_goals_for_tasks(task_ids)
        self._dependency_summaries = (
            self._dependency_service.get_summaries_for_tasks(task_ids)
            if self._dependency_service is not None
            else {}
        )
        self._month_label.setText(f"{year}年{month}月")
        self._rebuild_grid(weeks, now)
        self._rebuild_day_panel(now)
        # v1.2：任何路径改变月份 / 选中日期后都经过 refresh，统一在此记忆
        self._persist_position()

    def _day_plan(self, day: date) -> DayPlan:
        return self._day_plans.get(day, DayPlan(day=day))

    def _rebuild_grid(self, weeks: list[list[date]], now: datetime) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 先脱离父级再销毁：deleteLater 依赖事件循环，
                # 立即脱离可避免刷新后仍被 findChildren 命中旧格子
                widget.setParent(None)
                widget.deleteLater()
        for column, name in enumerate(WEEKDAY_LABELS):
            label = QLabel(name)
            label.setObjectName("calendarWeekday")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._grid.addWidget(label, 0, column)
        self._grid.setRowStretch(0, 0)
        today = now.date()
        year, month = self._visible_month
        for row, week in enumerate(weeks, start=1):
            for column, day in enumerate(week):
                cell = CalendarDayCell(
                    self._day_plan(day),
                    now=now,
                    in_month=(day.month == month and day.year == year),
                    is_today=(day == today),
                    selected=(day == self._selected_date),
                )
                cell.day_clicked.connect(self._on_day_clicked)
                cell.task_clicked.connect(self._open_task_editor)
                cell.task_dropped.connect(self._on_task_dropped)
                cell.task_completion_requested.connect(
                    self._on_quick_completion_requested
                )
                self._grid.addWidget(cell, row, column)
        # 周数在 4～6 之间变化：未使用的行 stretch 归零
        for row in range(1, _MAX_GRID_ROWS):
            self._grid.setRowStretch(row, 1 if row <= len(weeks) else 0)

    def _rebuild_day_panel(self, now: datetime) -> None:
        while self._sections_box.count() > 1:
            item = self._sections_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        day = self._selected_date
        self._panel_title.setText(
            f"{day.year}年{day.month}月{day.day}日 · "
            f"{WEEKDAY_LABELS[day.weekday()]}"
        )
        plan = self._day_plan(day)
        index = 0
        index = self._add_section(
            index, "计划任务", plan.planned, "planned",
            "这一天暂未安排任务。", now,
        )
        self._add_section(
            index, "当天截止", plan.due, "due",
            "这一天没有任务截止。", now,
        )

    def _add_section(
        self,
        index: int,
        title: str,
        tasks,
        kind: str,
        empty_text: str,
        now: datetime,
    ) -> int:
        header = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        header.addWidget(title_label)
        if tasks:
            count = QLabel(f"共 {len(tasks)} 项")
            count.setObjectName("faintLabel")
            header.addWidget(count)
        header.addStretch(1)
        header_widget = QWidget()
        header_widget.setLayout(header)
        self._sections_box.insertWidget(index, header_widget)
        index += 1
        if not tasks:
            empty = QLabel(empty_text)
            empty.setObjectName("emptyLabel")
            self._sections_box.insertWidget(index, empty)
            return index + 1
        for task in tasks:
            # 仅“计划任务”区（kind="planned"）的未完成条目可拖；
            # “当天截止”区只可点击编辑，不作为拖拽源
            payload = (
                plan_task_payload(task, self._selected_date)
                if kind == "planned" else None
            )
            item = CalendarTaskItem(
                task,
                kind,
                self._selected_date,
                now,
                goals=self._task_goals.get(task.id, []),
                dependency_summary=self._dependency_summaries.get(task.id),
                recurrence_label=self._recurrence_labels.get(task.id),
                drag_payload=payload,
            )
            item.clicked.connect(self._open_task_editor)
            item.completion_requested.connect(
                self._on_quick_completion_requested
            )
            self._sections_box.insertWidget(index, item)
            index += 1
        return index

    # ---------- 交互 ----------

    def _confirm_complete_with_pending(self, task, pending: int) -> bool:
        """与任务总览一致：仍有未完成前置时先确认。"""
        box = QMessageBox(self)
        box.setWindowTitle("完成确认")
        box.setText(
            f"“{task.title}”仍有 {pending} 项前置任务未完成。"
            "仍要标记为完成吗？"
        )
        confirm_btn = box.addButton(
            "仍然完成", QMessageBox.ButtonRole.AcceptRole
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is confirm_btn

    def _quick_complete_button(
        self, task_id: int
    ) -> CalendarQuickCompleteButton | None:
        source = self.sender()
        if isinstance(source, CalendarQuickCompleteButton):
            return source
        if isinstance(source, QWidget):
            return next(
                (
                    button
                    for button in source.findChildren(
                        CalendarQuickCompleteButton
                    )
                    if button.task_id == task_id
                ),
                None,
            )
        return None

    def _on_quick_completion_requested(
        self, task_id: int, desired_completed: bool
    ) -> None:
        """经正式服务入口完成 / 恢复一个真实任务实例。"""
        task_id = int(task_id)
        desired_completed = bool(desired_completed)
        button = self._quick_complete_button(task_id)
        if task_id in self._quick_complete_in_flight:
            if button is not None:
                button.finish_operation()
            return

        self._quick_complete_in_flight.add(task_id)
        keep_cooldown = False
        try:
            task = self._service.get_task(task_id)
            if task is None:
                raise TaskServiceError(
                    "任务不存在，可能已被删除。"
                )

            # 旧按钮重复发出同一个目标状态时安静结束，绝不反向 toggle。
            if task.is_completed == desired_completed:
                if button is not None:
                    button.finish_operation()
                self.refresh()
                return

            if (
                desired_completed
                and self._dependency_service is not None
            ):
                pending = (
                    self._dependency_service.pending_predecessor_count(
                        task_id
                    )
                )
                if pending and not self._confirm_complete_with_pending(
                    task, pending
                ):
                    if button is not None:
                        button.finish_operation()
                    return

            if desired_completed:
                self._service.complete_task(task_id)
            else:
                self._service.reopen_task(task_id)
            keep_cooldown = True
        except (TaskServiceError, DatabaseError) as exc:
            if button is not None:
                button.finish_operation()
            try:
                self.refresh()
            except DatabaseError:
                pass
            QMessageBox.warning(self, "操作失败", str(exc))
            return
        finally:
            if keep_cooldown:
                app = QApplication.instance()
                interval = (
                    app.doubleClickInterval() if app is not None else 400
                )
                QTimer.singleShot(
                    interval + 50,
                    lambda task_id=task_id: (
                        self._quick_complete_in_flight.discard(task_id)
                    ),
                )
            else:
                self._quick_complete_in_flight.discard(task_id)

        self.refresh()
        self.tasks_changed.emit()
        action = "已完成" if desired_completed else "已恢复为未完成"
        self._show_toast(f"{action}“{task.title}”")

    def _on_day_clicked(self, day: date) -> None:
        self._selected_date = day
        self.refresh()

    def _shift_visible_month(self, delta: int) -> None:
        """切换月份：选中日期优先保留同日，不存在时回落到该月最后一天。"""
        year, month = shift_month(*self._visible_month, delta)
        self._selected_date = clamp_day(year, month, self._selected_date.day)
        self._visible_month = (year, month)
        self.refresh()

    def _on_today(self) -> None:
        today = self._service.current_time().date()
        self._selected_date = today
        self._visible_month = (today.year, today.month)
        self.refresh()

    def _go_to_date(self, day: date) -> None:
        self._selected_date = day
        self._visible_month = (day.year, day.month)
        self.refresh()

    def go_to_date(self, day: date) -> None:
        """公开入口：跳到并选中指定日期（供跨页面导航使用）。"""
        self._go_to_date(day)

    # ---------- 拖动改计划日期 ----------

    def _on_task_dropped(self, task_id: int, target_date: date) -> None:
        """月视图内拖动：只改 planned_date；晚于截止需确认，失败回滚。"""
        try:
            preview = self._service.preview_plan_date_move(task_id, target_date)
        except TaskValidationError as exc:
            QMessageBox.warning(self, "无法调整计划", str(exc))
            return
        if preview.is_noop:
            return  # 拖回原日期：安静结束，不写库、不刷新
        confirmed_late = False
        if preview.requires_late_confirm:
            if not self._confirm_late(preview):
                return  # 取消：不写库、不刷新、日历维持原状
            confirmed_late = True
        try:
            self._service.move_task_plan_date(
                task_id, target_date, confirmed_late=confirmed_late
            )
        except (TaskServiceError, DatabaseError) as exc:
            QMessageBox.warning(self, "调整失败", str(exc))
            self.refresh()  # 写入失败：从数据库真实状态恢复原位置
            return
        # 成功后目标日期成为选中日期，右侧单日面板切到目标日期，
        # 用户无需再点一次即可看到任务已过去（月格拖拽同样适用）
        self._selected_date = target_date
        self._visible_month = (target_date.year, target_date.month)
        self.refresh()
        self.tasks_changed.emit()   # 同步刷新任务总览 / 首页
        self._show_toast(f"已安排至 {target_date.month}月{target_date.day}日")

    def _confirm_late(self, preview) -> bool:
        """计划日期晚于截止日期的确认；返回 True 表示仍要调整。"""
        box = QMessageBox(self)
        box.setWindowTitle("计划晚于截止")
        box.setText(
            "该任务的计划日期将晚于截止日期。\n\n"
            f"计划日期：{preview.target_date:%Y-%m-%d}\n"
            f"截止日期：{preview.due_date:%Y-%m-%d}\n\n"
            "仍要调整计划吗？"
        )
        confirm_btn = box.addButton(
            "仍然调整", QMessageBox.ButtonRole.AcceptRole
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is confirm_btn

    def _show_toast(self, text: str) -> None:
        """轻量、短暂的成功反馈；不用模态框、不发系统通知。"""
        toast = getattr(self, "_toast", None)
        if toast is None:
            toast = QLabel(self)
            toast.setObjectName("calendarToast")
            toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._toast = toast
        toast.setText(text)
        toast.adjustSize()
        margin = spx(16)
        toast.move(
            max(margin, self.width() - toast.width() - margin),
            self.height() - toast.height() - margin,
        )
        toast.show()
        toast.raise_()
        QTimer.singleShot(1600, toast.hide)

    def _on_create_for_selected(self) -> None:
        dialog = TaskDialog(
            self._service,
            parent=self,
            dependency_service=self._dependency_service,
            default_planned_date=self._selected_date,
        )
        if dialog.exec() == TaskDialog.DialogCode.Accepted:
            self.refresh()
        # 取消时不创建任务，也不改动日历状态

    def _on_create_recurring(self) -> None:
        from app.ui.dialogs.recurrence_rule_dialog import RecurrenceRuleDialog

        dialog = RecurrenceRuleDialog(
            self._recurring_service,
            self._service,
            parent=self,
            default_start_date=self._selected_date,
        )
        if dialog.exec() == RecurrenceRuleDialog.DialogCode.Accepted:
            self.refresh()

    def _open_task_editor(self, task_id: int) -> None:
        task = self._service.get_task(task_id)
        if task is None:
            self.refresh()
            return
        old_planned = task.planned_date
        dialog = TaskDialog(
            self._service,
            task=task,
            parent=self,
            dependency_service=self._dependency_service,
            recurring_service=self._recurring_service,
        )
        if dialog.exec() != TaskDialog.DialogCode.Accepted:
            return
        updated = self._service.get_task(task_id)
        if (
            updated is not None
            and updated.planned_date is not None
            and updated.planned_date != old_planned
        ):
            # 修改计划日期后，日历立即移动到新日期
            self._go_to_date(updated.planned_date)
        else:
            self.refresh()
