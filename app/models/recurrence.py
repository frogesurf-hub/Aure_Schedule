"""周期任务规则模型与纯日期计算（v0.6）。

核心语义：周期规则（模板）与任务实例分离。规则只负责“何时发生”，
实例是普通任务；实例的完成 / 延期 / 编辑绝不反向改动规则。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import Enum

from app.utils.dates import WEEKDAY_LABELS, clamp_day, shift_month


class RecurrenceType(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class RecurrenceStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"


RECURRENCE_TYPE_LABELS: dict[RecurrenceType, str] = {
    RecurrenceType.DAILY: "每日",
    RecurrenceType.WEEKLY: "每周",
    RecurrenceType.MONTHLY: "每月",
}

RECURRENCE_STATUS_LABELS: dict[RecurrenceStatus, str] = {
    RecurrenceStatus.ACTIVE: "进行中",
    RecurrenceStatus.PAUSED: "已暂停",
    RecurrenceStatus.ARCHIVED: "已归档",
}


@dataclass
class RecurrenceRule:
    id: int | None
    title: str
    description: str
    importance: int
    recurrence_type: RecurrenceType
    start_date: date
    end_date: date | None
    weekly_days: tuple[int, ...]      # 周一=0 ... 周日=6，仅 weekly 使用
    monthly_day: int | None           # 1~31，仅 monthly 使用
    planned_time: time | None
    due_offset_days: int
    due_time: time | None
    status: RecurrenceStatus
    created_at: datetime
    updated_at: datetime
    paused_at: datetime | None = None
    archived_at: datetime | None = None
    goal_ids: tuple[int, ...] = field(default=())
    category_id: int | None = None
    tag_ids: tuple[int, ...] = field(default=())

    @property
    def is_active(self) -> bool:
        return self.status is RecurrenceStatus.ACTIVE


def recurrence_summary(rule: RecurrenceRule) -> str:
    """管理窗口与来源提示使用的重复摘要文本。"""
    if rule.recurrence_type is RecurrenceType.DAILY:
        return "每日"
    if rule.recurrence_type is RecurrenceType.WEEKLY:
        names = "、".join(
            WEEKDAY_LABELS[day] for day in sorted(rule.weekly_days)
        )
        return f"每周：{names}"
    return f"每月：每月 {rule.monthly_day} 日"


def occurrences_between(
    rule: RecurrenceRule, start: date, end: date
) -> list[date]:
    """规则在 [start, end] 内的全部发生日期（含端点）。

    - 不早于 rule.start_date，不晚于 rule.end_date；
    - weekly 只在选中的星期几发生；
    - monthly 选择 29/30/31 时，短月自动回落到该月最后一天
      （clamp_day 基于 calendar.monthrange，闰年二月天然正确）。
    """
    lower = max(start, rule.start_date)
    upper = min(end, rule.end_date) if rule.end_date is not None else end
    if lower > upper:
        return []

    if rule.recurrence_type is RecurrenceType.DAILY:
        span = (upper - lower).days
        return [lower + timedelta(days=offset) for offset in range(span + 1)]

    if rule.recurrence_type is RecurrenceType.WEEKLY:
        selected = set(rule.weekly_days)
        span = (upper - lower).days
        return [
            day for day in (
                lower + timedelta(days=offset) for offset in range(span + 1)
            )
            if day.weekday() in selected
        ]

    # monthly：逐月取“该月的第 monthly_day 日”（短月回落月末）
    results: list[date] = []
    year, month = lower.year, lower.month
    while (year, month) <= (upper.year, upper.month):
        occurrence = clamp_day(year, month, rule.monthly_day)
        if lower <= occurrence <= upper:
            results.append(occurrence)
        year, month = shift_month(year, month, 1)
    return results


def next_occurrence_on_or_after(
    rule: RecurrenceRule,
    day: date,
    excluded: frozenset[date] | set[date] = frozenset(),
    horizon_days: int = 366,
) -> date | None:
    """day 起（含当天）的下一次发生日期；排除已跳过日期。"""
    for occurrence in occurrences_between(
        rule, day, day + timedelta(days=horizon_days)
    ):
        if occurrence not in excluded:
            return occurrence
    return None
