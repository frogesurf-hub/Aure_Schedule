"""v0.6 周期日期计算：daily / weekly / monthly、边界与月末回落。"""
from __future__ import annotations

from datetime import date, datetime

from app.models.recurrence import (
    RecurrenceRule,
    RecurrenceStatus,
    RecurrenceType,
    next_occurrence_on_or_after,
    occurrences_between,
    recurrence_summary,
)

_NOW = datetime(2026, 7, 4, 12, 0, 0)


def make_rule(
    recurrence_type=RecurrenceType.DAILY,
    start=date(2026, 7, 6),
    end=None,
    weekly_days=(),
    monthly_day=None,
    status=RecurrenceStatus.ACTIVE,
) -> RecurrenceRule:
    return RecurrenceRule(
        id=1,
        title="测试规则",
        description="",
        importance=3,
        recurrence_type=RecurrenceType(recurrence_type),
        start_date=start,
        end_date=end,
        weekly_days=tuple(weekly_days),
        monthly_day=monthly_day,
        planned_time=None,
        due_offset_days=0,
        due_time=None,
        status=status,
        created_at=_NOW,
        updated_at=_NOW,
    )


def test_daily_starts_from_start_date():
    rule = make_rule(start=date(2026, 7, 6))
    days = occurrences_between(rule, date(2026, 7, 1), date(2026, 7, 9))
    assert days == [
        date(2026, 7, 6), date(2026, 7, 7),
        date(2026, 7, 8), date(2026, 7, 9),
    ]


def test_weekly_single_day():
    # 2026-07-06 是周一
    rule = make_rule(
        RecurrenceType.WEEKLY, start=date(2026, 7, 6), weekly_days=(0,)
    )
    days = occurrences_between(rule, date(2026, 7, 1), date(2026, 7, 31))
    assert days == [
        date(2026, 7, 6), date(2026, 7, 13),
        date(2026, 7, 20), date(2026, 7, 27),
    ]


def test_weekly_multiple_days():
    rule = make_rule(
        RecurrenceType.WEEKLY, start=date(2026, 7, 6),
        weekly_days=(0, 2, 4),  # 周一、周三、周五
    )
    days = occurrences_between(rule, date(2026, 7, 6), date(2026, 7, 12))
    assert days == [date(2026, 7, 6), date(2026, 7, 8), date(2026, 7, 10)]


def test_weekly_not_before_start_date():
    # start 是周四(7-9)：本周更早的周一、周三不生成
    rule = make_rule(
        RecurrenceType.WEEKLY, start=date(2026, 7, 9),
        weekly_days=(0, 2, 4),
    )
    days = occurrences_between(rule, date(2026, 7, 6), date(2026, 7, 12))
    assert days == [date(2026, 7, 10)]


def test_monthly_first_day():
    rule = make_rule(
        RecurrenceType.MONTHLY, start=date(2026, 7, 1), monthly_day=1
    )
    days = occurrences_between(rule, date(2026, 7, 1), date(2026, 9, 30))
    assert days == [date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1)]


def test_monthly_31_falls_back_to_month_end():
    rule = make_rule(
        RecurrenceType.MONTHLY, start=date(2026, 1, 1), monthly_day=31
    )
    days = occurrences_between(rule, date(2026, 1, 1), date(2026, 6, 30))
    assert days == [
        date(2026, 1, 31),
        date(2026, 2, 28),   # 2026 非闰年
        date(2026, 3, 31),
        date(2026, 4, 30),
        date(2026, 5, 31),
        date(2026, 6, 30),
    ]


def test_monthly_leap_year_february():
    rule = make_rule(
        RecurrenceType.MONTHLY, start=date(2028, 1, 1), monthly_day=30
    )
    days = occurrences_between(rule, date(2028, 2, 1), date(2028, 2, 29))
    assert days == [date(2028, 2, 29)]  # 2028 闰年二月取 29 日


def test_end_date_boundary_inclusive():
    rule = make_rule(start=date(2026, 7, 6), end=date(2026, 7, 8))
    days = occurrences_between(rule, date(2026, 7, 1), date(2026, 7, 31))
    assert days == [date(2026, 7, 6), date(2026, 7, 7), date(2026, 7, 8)]
    assert occurrences_between(rule, date(2026, 7, 9), date(2026, 7, 31)) == []


def test_range_clamps_do_not_go_before_query_start():
    """start_date 早于查询起点时，只返回查询范围内日期。"""
    rule = make_rule(start=date(2026, 1, 1))
    days = occurrences_between(rule, date(2026, 7, 4), date(2026, 7, 6))
    assert days == [date(2026, 7, 4), date(2026, 7, 5), date(2026, 7, 6)]


def test_next_occurrence_skips_excluded_dates():
    rule = make_rule(start=date(2026, 7, 6))
    assert next_occurrence_on_or_after(rule, date(2026, 7, 6)) == date(2026, 7, 6)
    assert next_occurrence_on_or_after(
        rule, date(2026, 7, 6), excluded={date(2026, 7, 6), date(2026, 7, 7)}
    ) == date(2026, 7, 8)


def test_next_occurrence_none_after_end():
    rule = make_rule(start=date(2026, 7, 6), end=date(2026, 7, 8))
    assert next_occurrence_on_or_after(rule, date(2026, 7, 9)) is None


def test_recurrence_summary_texts():
    assert recurrence_summary(make_rule()) == "每日"
    assert recurrence_summary(
        make_rule(RecurrenceType.WEEKLY, weekly_days=(0, 2, 4))
    ) == "每周：周一、周三、周五"
    assert recurrence_summary(
        make_rule(RecurrenceType.MONTHLY, monthly_day=31)
    ) == "每月：每月 31 日"
def test_weekly_workdays_cross_year_boundary():
    rule = make_rule(
        RecurrenceType.WEEKLY,
        start=date(2026, 12, 28),
        weekly_days=(0, 1, 2, 3, 4),
    )
    assert occurrences_between(
        rule, date(2026, 12, 28), date(2027, 1, 3)
    ) == [
        date(2026, 12, 28),
        date(2026, 12, 29),
        date(2026, 12, 30),
        date(2026, 12, 31),
        date(2027, 1, 1),
    ]


def test_weekly_weekend_cross_year_boundary():
    rule = make_rule(
        RecurrenceType.WEEKLY,
        start=date(2026, 12, 26),
        weekly_days=(5, 6),
    )
    assert occurrences_between(
        rule, date(2026, 12, 26), date(2027, 1, 3)
    ) == [
        date(2026, 12, 26),
        date(2026, 12, 27),
        date(2027, 1, 2),
        date(2027, 1, 3),
    ]


def test_monthly_rule_crosses_year_end():
    rule = make_rule(
        RecurrenceType.MONTHLY,
        start=date(2026, 11, 1),
        monthly_day=31,
    )
    assert occurrences_between(
        rule, date(2026, 11, 1), date(2027, 1, 31)
    ) == [
        date(2026, 11, 30),
        date(2026, 12, 31),
        date(2027, 1, 31),
    ]
