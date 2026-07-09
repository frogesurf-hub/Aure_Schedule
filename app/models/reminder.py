"""提醒引擎的数据模型与纯逻辑（v0.8）。

提醒只基于截止安排（due_date / due_time），绝不使用计划安排。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time
from enum import Enum

# 截止当天固定提醒时段
DUE_DAY_SLOTS: tuple[str, ...] = ("09:00", "12:00", "16:00", "20:00", "23:00")

# 近期截止窗口：距截止 1～15 个自然日
DUE_SOON_MIN_DAYS = 1
DUE_SOON_MAX_DAYS = 15


class ReminderKind(str, Enum):
    """写入去重表的提醒类型（逾期启动摘要不入表，故不在此列）。"""

    STARTUP_DUE_TODAY = "startup_due_today"
    STARTUP_DUE_SOON = "startup_due_soon"
    NIGHTLY_DUE_SOON = "nightly_due_soon"
    DUE_DAY_SLOT = "due_day_slot"


class ReminderSeverity(str, Enum):
    OVERDUE = "overdue"
    TODAY = "today"
    SOON = "soon"


def due_soon_label(days: int) -> str:
    """近期截止的天数标签：明天截止 / 距截止 N 天。"""
    return "明天截止" if days == 1 else f"距截止 {days} 天"


def due_time_label(due_time: time | None) -> str:
    return f"{due_time:%H:%M}" if due_time is not None else "全天"


@dataclass(frozen=True)
class ReminderItem:
    """一条提醒中的单个任务摘要。"""

    task_id: int
    title: str
    due_date: date
    due_time: time | None
    importance: int
    label: str
    is_recurrence: bool = False

    def content_line(self) -> str:
        return f"• {self.title}（{self.label}）"


@dataclass
class ReminderBatch:
    """一轮提醒的一条汇总通知（一类一条，正文最多 3 项）。"""

    kind: ReminderKind
    severity: ReminderSeverity
    title: str
    items: list[ReminderItem] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.items)

    def body(self, max_lines: int = 3) -> str:
        lines = [item.content_line() for item in self.items[:max_lines]]
        if self.total > max_lines:
            lines.append(f"另有 {self.total - max_lines} 项")
        return "\n".join(lines)


@dataclass(frozen=True)
class AttentionItem:
    """首页“需要关注”区域的一条任务风险信息（与提醒开关无关）。"""

    task_id: int
    title: str
    severity: ReminderSeverity
    due_date: date
    due_time: time | None
    status_text: str
    detail: str
    is_recurrence: bool = False
    waiting: int = 0
