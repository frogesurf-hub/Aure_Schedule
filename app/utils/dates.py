"""日历计划的纯日期逻辑：月网格、月份切换与计划摘要文本。

不依赖 Qt，方便独立测试。所有网格均以周一为一周的第一天。
"""
from __future__ import annotations

import calendar as _calendar
from datetime import date, timedelta

WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

_MONDAY_FIRST = _calendar.Calendar(firstweekday=0)


def month_grid(year: int, month: int) -> list[list[date]]:
    """返回某月的周网格（每行 7 天，周一开头），含前后月补位日期。"""
    return _MONDAY_FIRST.monthdatescalendar(year, month)


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """月份偏移，返回 (year, month)。"""
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def clamp_day(year: int, month: int, day: int) -> date:
    """在目标月份中保留同日；该日不存在时回落到该月最后一天。"""
    last = _calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last))


def add_months(base: date, delta: int) -> date:
    """整月偏移并保留同日（不存在时回落到月末）。"""
    year, month = shift_month(base.year, base.month, delta)
    return clamp_day(year, month, base.day)


def week_bounds(day: date) -> tuple[date, date]:
    """返回 day 所在周的（周一, 周日）；周从周一开始。"""
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def shift_week(week_start: date, delta: int) -> tuple[date, date]:
    """按整周偏移：delta=-1 上一周，+1 下一周。"""
    return week_bounds(week_start + timedelta(weeks=delta))


def format_plan_text(planned_date, planned_time, today: date) -> str:
    """任务总览“计划”列的紧凑摘要。

    未安排 / 今天 19:00 / 明天 / 7月9日 19:00 / 2027-01-03
    """
    if planned_date is None:
        return "未安排"
    if planned_date == today:
        base = "今天"
    elif planned_date == today + timedelta(days=1):
        base = "明天"
    elif planned_date.year == today.year:
        base = f"{planned_date.month}月{planned_date.day}日"
    else:
        base = planned_date.isoformat()
    if planned_time is not None:
        base += f" {planned_time:%H:%M}"
    return base
