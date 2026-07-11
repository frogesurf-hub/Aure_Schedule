"""提醒服务（v0.8）：集中计算提醒候选、批次与去重。

提醒资格只基于截止安排（due_date / due_time），复用现有 TaskService /
Task 的逾期判定，不重复实现。可注入 clock 便于测试固定时间。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time

from app.database.repositories.reminder_repository import ReminderRepository
from app.models.reminder import (
    DUE_SOON_MAX_DAYS,
    DUE_SOON_MIN_DAYS,
    AttentionItem,
    ReminderBatch,
    ReminderItem,
    ReminderKind,
    ReminderSeverity,
    due_soon_label,
    due_time_label,
)
from app.models.task import (
    TASK_VIEW_STATUS_LABELS,
    Task,
    TaskViewStatus,
)
from app.services.task_service import TaskService
from app.utils.logger import get_logger

logger = get_logger("services.reminder_service")

_MAX_TIME = time(23, 59, 59)


class ReminderService:
    def __init__(
        self,
        task_service: TaskService,
        reminder_repository: ReminderRepository,
        clock: Callable[[], datetime] | None = None,
        dependency_service=None,
    ):
        self._tasks = task_service
        self._repo = reminder_repository
        self._clock = clock or task_service.current_time
        self._deps = dependency_service

    def _now(self, now: datetime | None) -> datetime:
        return now if now is not None else self._clock()

    # ---------- 候选分类 ----------

    def _pending(self, now: datetime) -> list[Task]:
        """未完成、有截止日期的任务（已完成/已跳过实例天然不在其中）。"""
        return self._tasks.list_tasks(
            status=TaskViewStatus.INCOMPLETE, now=now
        )

    def _overdue(self, pending, now) -> list[Task]:
        tasks = [t for t in pending if t.is_overdue(now)]
        tasks.sort(key=lambda t: (t.deadline(), -t.importance, t.id))
        return tasks

    def _due_today(self, pending, now) -> list[Task]:
        today = now.date()
        tasks = [
            t for t in pending
            if not t.is_overdue(now) and t.due_date == today
        ]
        tasks.sort(key=lambda t: (
            t.due_time is None, t.due_time or _MAX_TIME, -t.importance, t.id
        ))
        return tasks

    def _due_soon(self, pending, now) -> list[Task]:
        today = now.date()
        result = []
        for t in pending:
            if t.is_overdue(now) or t.due_date == today:
                continue
            days = (t.due_date - today).days
            if DUE_SOON_MIN_DAYS <= days <= DUE_SOON_MAX_DAYS:
                result.append(t)
        result.sort(key=lambda t: (t.due_date, -t.importance, t.id))
        return result

    # ---------- 批次构造 ----------

    def _item(self, task: Task, label: str) -> ReminderItem:
        return ReminderItem(
            task_id=task.id,
            title=task.title,
            due_date=task.due_date,
            due_time=task.due_time,
            importance=task.importance,
            label=label,
            is_recurrence=task.is_recurrence_instance,
            recurrence_rule_id=task.recurrence_rule_id,
            # 单独调整（override / 延期）的实例在通知里逐条显示
            is_standalone=bool(
                task.is_recurrence_override or task.delay_count > 0
            ),
        )

    def _today_label(self, task: Task) -> str:
        return due_time_label(task.due_time)

    def _soon_label(self, task: Task, now: datetime) -> str:
        return due_soon_label((task.due_date - now.date()).days)

    def _filter_new(self, tasks, kind, slot, now):
        """逐条原子去重，仅保留本次为新递送的任务（保持排序）。"""
        today = now.date()
        return [
            t for t in tasks
            if self._repo.mark_delivered(
                t.id, kind, today, slot, t.due_date, t.due_time, now
            )
        ]

    def startup_batches(self, now: datetime | None = None) -> list[ReminderBatch]:
        """启动检查：逾期（每次启动，不入表）+ 今天截止 + 近期截止（同日去重）。"""
        now = self._now(now)
        pending = self._pending(now)
        batches: list[ReminderBatch] = []

        overdue = self._overdue(pending, now)
        if overdue:
            batches.append(ReminderBatch(
                kind=ReminderKind.STARTUP_DUE_TODAY,  # 逾期不入表，kind 仅占位
                severity=ReminderSeverity.OVERDUE,
                title=f"有 {len(overdue)} 项任务已逾期",
                items=[self._item(t, "已逾期") for t in overdue],
            ))
            # 逾期批次不写去重表：每次启动允许一次

        new_today = self._filter_new(
            self._due_today(pending, now),
            ReminderKind.STARTUP_DUE_TODAY, "", now,
        )
        if new_today:
            batches.append(ReminderBatch(
                kind=ReminderKind.STARTUP_DUE_TODAY,
                severity=ReminderSeverity.TODAY,
                title=f"今天有 {len(new_today)} 项任务截止",
                items=[self._item(t, self._today_label(t)) for t in new_today],
            ))

        new_soon = self._filter_new(
            self._due_soon(pending, now),
            ReminderKind.STARTUP_DUE_SOON, "", now,
        )
        if new_soon:
            batches.append(ReminderBatch(
                kind=ReminderKind.STARTUP_DUE_SOON,
                severity=ReminderSeverity.SOON,
                title=f"近期有 {len(new_soon)} 项任务临近截止",
                items=[self._item(t, self._soon_label(t, now)) for t in new_soon],
            ))
        return batches

    def nightly_batch(self, now: datetime | None = None) -> ReminderBatch | None:
        """每天 23:00：近期截止（1～15 天，不含今天与逾期），同日去重。"""
        now = self._now(now)
        new_soon = self._filter_new(
            self._due_soon(self._pending(now), now),
            ReminderKind.NIGHTLY_DUE_SOON, "", now,
        )
        if not new_soon:
            return None
        return ReminderBatch(
            kind=ReminderKind.NIGHTLY_DUE_SOON,
            severity=ReminderSeverity.SOON,
            title=f"近期有 {len(new_soon)} 项任务临近截止",
            items=[self._item(t, self._soon_label(t, now)) for t in new_soon],
        )

    def due_day_slot_batch(
        self, slot: str, now: datetime | None = None
    ) -> ReminderBatch | None:
        """截止当天固定时段：今天截止、未逾期、当前仍有效，按时段去重。"""
        now = self._now(now)
        cands = [
            t for t in self._due_today(self._pending(now), now)
            if t.due_time is None or now.time() <= t.due_time
        ]
        new_items = self._filter_new(
            cands, ReminderKind.DUE_DAY_SLOT, slot, now
        )
        if not new_items:
            return None
        return ReminderBatch(
            kind=ReminderKind.DUE_DAY_SLOT,
            severity=ReminderSeverity.TODAY,
            title=f"今天截止：{len(new_items)} 项任务待处理",
            items=[self._item(t, self._today_label(t)) for t in new_items],
        )

    # ---------- 首页“需要关注” ----------

    def attention_items(
        self,
        now: datetime | None = None,
        per_category: int = 3,
        total_cap: int = 8,
    ) -> tuple[list[AttentionItem], int]:
        """返回 (展示项, 全部风险任务数)。与提醒开关无关，不写去重表。"""
        now = self._now(now)
        pending = self._pending(now)
        overdue = self._overdue(pending, now)
        today = self._due_today(pending, now)
        soon = self._due_soon(pending, now)
        total = len(overdue) + len(today) + len(soon)

        items: list[AttentionItem] = []
        items += [
            self._attention(t, ReminderSeverity.OVERDUE, "已逾期", now)
            for t in overdue[:per_category]
        ]
        items += [
            self._attention(t, ReminderSeverity.TODAY, "今天截止", now)
            for t in today[:per_category]
        ]
        items += [
            self._attention(
                t, ReminderSeverity.SOON, self._soon_label(t, now), now
            )
            for t in soon[:per_category]
        ]
        return items[:total_cap], total

    def _attention(self, task, severity, detail, now) -> AttentionItem:
        waiting = 0
        if self._deps is not None and not task.is_completed:
            waiting = self._deps.pending_predecessor_count(task.id)
        return AttentionItem(
            task_id=task.id,
            title=task.title,
            severity=severity,
            due_date=task.due_date,
            due_time=task.due_time,
            status_text=TASK_VIEW_STATUS_LABELS[task.view_status(now)],
            detail=detail,
            is_recurrence=task.is_recurrence_instance,
            waiting=waiting,
        )
