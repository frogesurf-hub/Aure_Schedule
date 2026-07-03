"""v0.5 日历数据逻辑：月网格、月份切换、单日聚合、月格摘要与计划摘要。"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app.services.task_service import calendar_cell_entries
from app.utils.dates import (
    add_months,
    clamp_day,
    format_plan_text,
    month_grid,
    shift_month,
)

TODAY = date(2026, 7, 9)
NOW = datetime(2026, 7, 9, 12, 0, 0)


# ---------- 月网格与月份切换 ----------

def test_month_grid_is_monday_first_and_complete():
    weeks = month_grid(2026, 7)
    assert all(len(week) == 7 for week in weeks)
    # 每行从周一开始、周日结束
    assert all(week[0].weekday() == 0 for week in weeks)
    assert all(week[-1].weekday() == 6 for week in weeks)
    days = [day for week in weeks for day in week]
    # 覆盖整月，并按顺序连续
    for offset in range(31):
        assert date(2026, 7, offset + 1) in days
    assert days == sorted(days)
    # 2026-07-01 是周三：前两格是六月补位日期
    assert weeks[0][0] == date(2026, 6, 29)
    assert weeks[0][2] == date(2026, 7, 1)


def test_shift_month_wraps_year():
    assert shift_month(2026, 1, -1) == (2025, 12)
    assert shift_month(2026, 12, 1) == (2027, 1)
    assert shift_month(2026, 7, 1) == (2026, 8)


def test_clamp_day_falls_back_to_month_end():
    assert clamp_day(2026, 6, 31) == date(2026, 6, 30)
    assert clamp_day(2026, 2, 31) == date(2026, 2, 28)  # 2026 非闰年
    assert clamp_day(2026, 8, 15) == date(2026, 8, 15)


def test_add_months_preserves_day_when_possible():
    assert add_months(date(2026, 7, 31), -1) == date(2026, 6, 30)
    assert add_months(date(2026, 7, 9), 1) == date(2026, 8, 9)
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)


# ---------- 计划摘要文本 ----------

def test_format_plan_text_variants():
    assert format_plan_text(None, None, TODAY) == "未安排"
    assert format_plan_text(TODAY, None, TODAY) == "今天"
    assert format_plan_text(TODAY, time(19, 0), TODAY) == "今天 19:00"
    assert format_plan_text(TODAY + timedelta(days=1), None, TODAY) == "明天"
    assert format_plan_text(
        TODAY + timedelta(days=1), time(9, 30), TODAY
    ) == "明天 09:30"
    assert format_plan_text(date(2026, 8, 3), None, TODAY) == "8月3日"
    assert format_plan_text(
        date(2026, 8, 3), time(19, 0), TODAY
    ) == "8月3日 19:00"
    assert format_plan_text(date(2027, 1, 3), None, TODAY) == "2027-01-03"
    assert format_plan_text(
        date(2027, 1, 3), time(8, 0), TODAY
    ) == "2027-01-03 08:00"


# ---------- 单日聚合 ----------

def test_day_plan_buckets_and_sorting(service):
    day = TODAY + timedelta(days=2)
    untimed = service.create_task(
        "未定时计划", due_date=day + timedelta(days=5),
        planned_date=day, importance=4, now=NOW,
    )
    timed = service.create_task(
        "定时计划", due_date=day + timedelta(days=5),
        planned_date=day, planned_time="19:00", now=NOW,
    )
    due_timed = service.create_task(
        "当天截止", due_date=day, due_time="23:00", now=NOW,
    )
    due_untimed = service.create_task("全天截止", due_date=day, now=NOW)
    service.create_task("无关任务", due_date=day + timedelta(days=9), now=NOW)

    plan = service.get_day_plan(day, now=NOW)
    assert [task.id for task in plan.planned] == [timed.id, untimed.id]
    assert [task.id for task in plan.due] == [due_timed.id, due_untimed.id]
    assert plan.total == 4


def test_task_planned_and_due_same_day_not_duplicated(service):
    day = TODAY + timedelta(days=1)
    dual = service.create_task(
        "又计划又截止", due_date=day, due_time="23:00",
        planned_date=day, planned_time="19:00", now=NOW,
    )
    plan = service.get_day_plan(day, now=NOW)
    assert [task.id for task in plan.planned] == [dual.id]
    assert plan.due == []
    # 全部任务中只出现一次
    assert [task.id for task in plan.all_tasks].count(dual.id) == 1


def test_empty_day_returns_empty_plan(service):
    plan = service.get_day_plan(TODAY + timedelta(days=30), now=NOW)
    assert plan.planned == []
    assert plan.due == []
    assert plan.total == 0


def test_calendar_days_move_when_planned_date_changes(service):
    old_day = TODAY + timedelta(days=2)
    new_day = TODAY + timedelta(days=6)
    task = service.create_task(
        "被移动", due_date=TODAY + timedelta(days=10),
        planned_date=old_day, now=NOW,
    )
    days = service.get_calendar_days(TODAY, TODAY + timedelta(days=7), now=NOW)
    assert task.id in [t.id for t in days[old_day].planned]

    service.update_task(
        task.id, title="被移动", due_date=TODAY + timedelta(days=10),
        planned_date=new_day, now=NOW,
    )
    days = service.get_calendar_days(TODAY, TODAY + timedelta(days=7), now=NOW)
    assert old_day not in days  # 旧日期消失
    assert task.id in [t.id for t in days[new_day].planned]


# ---------- 月格摘要优先级 ----------

def test_cell_entries_priority_order(service):
    day = TODAY
    plain = service.create_task(
        "普通计划", due_date=TODAY + timedelta(days=5),
        planned_date=day, importance=3, now=NOW,
    )
    timed = service.create_task(
        "定时计划", due_date=TODAY + timedelta(days=5),
        planned_date=day, planned_time="15:00", importance=3, now=NOW,
    )
    five_star = service.create_task(
        "五星计划", due_date=TODAY + timedelta(days=5),
        planned_date=day, importance=5, now=NOW,
    )
    due_today = service.create_task(
        "当天截止", due_date=day, due_time="23:00", now=NOW,
    )
    done = service.create_task(
        "已完成计划", due_date=TODAY + timedelta(days=5),
        planned_date=day, importance=5, now=NOW,
    )
    service.complete_task(done.id, now=NOW)

    plan = service.get_day_plan(day, now=NOW)
    ordered, extra = calendar_cell_entries(plan, NOW, limit=5)
    assert [task.id for task in ordered] == [
        due_today.id, five_star.id, timed.id, plain.id, done.id
    ]
    assert extra == 0

    top_two, extra = calendar_cell_entries(plan, NOW, limit=2)
    assert [task.id for task in top_two] == [due_today.id, five_star.id]
    assert extra == 3


def test_cell_entries_overdue_beats_five_star(service):
    """已逾期风险优先于 5 星计划的抓眼位置。"""
    day = TODAY
    five_star = service.create_task(
        "五星计划", due_date=TODAY + timedelta(days=5),
        planned_date=day, importance=5, now=NOW,
    )
    overdue = service.create_task(
        "逾期且计划今天", due_date=TODAY - timedelta(days=1),
        planned_date=day, importance=1, now=NOW,
    )
    plan = service.get_day_plan(day, now=NOW)
    ordered, _ = calendar_cell_entries(plan, NOW, limit=2)
    assert ordered[0].id == overdue.id
    assert ordered[1].id == five_star.id


def test_cell_entries_completed_tasks_are_denoised_last(service):
    day = TODAY + timedelta(days=1)
    done = service.create_task(
        "完成的", due_date=day, planned_date=day, importance=5, now=NOW,
    )
    service.complete_task(done.id, now=NOW)
    pending = service.create_task(
        "未完成的", due_date=day + timedelta(days=3),
        planned_date=day, importance=1, now=NOW,
    )
    plan = service.get_day_plan(day, now=NOW)
    ordered, _ = calendar_cell_entries(plan, NOW, limit=5)
    assert [task.id for task in ordered] == [pending.id, done.id]
    assert ordered[-1].is_completed
