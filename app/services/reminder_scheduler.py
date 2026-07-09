"""运行期提醒调度器（v0.8）。

单次定时器计算下一个固定时段后触发，不忙轮询、不每秒查库。
应用启动只从当前时间开始调度，不补放已错过时段；从休眠恢复导致
错过多个时段时，只运行“当前时段”一次（合并为一条今日截止摘要）。
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer

from app.models.reminder import DUE_DAY_SLOTS
from app.services.notification_service import Notifier, notify_batch
from app.services.reminder_service import ReminderService
from app.utils.logger import get_logger

logger = get_logger("services.reminder_scheduler")

_NIGHTLY_SLOT = "23:00"


class ReminderScheduler(QObject):
    def __init__(
        self,
        reminder_service: ReminderService,
        notifier: Notifier,
        settings_store,
        clock: Callable[[], datetime],
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._service = reminder_service
        self._notifier = notifier
        self._settings = settings_store
        self._clock = clock
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_tick)
        self._started = False

    def is_enabled(self) -> bool:
        return self._settings.get_reminder_enabled()

    # ---------- 生命周期 ----------

    def start(self) -> None:
        """应用启动：运行一次启动检查并安排下一个固定时段。"""
        if self._started:
            return
        self._started = True
        if not self.is_enabled():
            return
        self.run_startup()
        self._schedule_next()

    def stop(self) -> None:
        self._timer.stop()

    def set_enabled(self, enabled: bool) -> None:
        """设置页切换总开关：开启则恢复调度（不重放启动检查），关闭则停调度。"""
        if enabled:
            if self._started:
                self._schedule_next()
        else:
            self._timer.stop()

    # ---------- 检查（可注入 now，便于测试） ----------

    def run_startup(self, now: datetime | None = None) -> list:
        if not self.is_enabled():
            return []
        batches = self._service.startup_batches(now)
        self._deliver(batches)
        return batches

    def run_slot(self, slot: str, now: datetime | None = None) -> list:
        """某固定时段的检查：当天截止；23:00 额外近期截止。"""
        if not self.is_enabled():
            return []
        batches = []
        due = self._service.due_day_slot_batch(slot, now)
        if due is not None:
            batches.append(due)
        if slot == _NIGHTLY_SLOT:
            nightly = self._service.nightly_batch(now)
            if nightly is not None:
                batches.append(nightly)
        self._deliver(batches)
        return batches

    def _deliver(self, batches) -> None:
        for batch in batches:
            notify_batch(self._notifier, batch)

    # ---------- 定时 ----------

    def _on_tick(self) -> None:
        now = self._clock()
        slot = self._current_slot(now)
        if slot is not None:
            self.run_slot(slot, now)
        self._schedule_next()

    @staticmethod
    def _current_slot(now: datetime) -> str | None:
        """now 对应的固定时段：取 <= now 的最近时段（同一天）。"""
        hhmm = now.strftime("%H:%M")
        passed = [slot for slot in DUE_DAY_SLOTS if slot <= hhmm]
        return passed[-1] if passed else None

    @staticmethod
    def next_slot_datetime(now: datetime) -> datetime:
        for slot in DUE_DAY_SLOTS:
            hour, minute = (int(part) for part in slot.split(":"))
            candidate = now.replace(
                hour=hour, minute=minute, second=0, microsecond=0
            )
            if candidate > now:
                return candidate
        hour, minute = (int(part) for part in DUE_DAY_SLOTS[0].split(":"))
        return (now + timedelta(days=1)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )

    def _schedule_next(self) -> None:
        if not self.is_enabled():
            return
        now = self._clock()
        delay = (self.next_slot_datetime(now) - now).total_seconds()
        self._timer.start(max(1000, int(delay * 1000)))
