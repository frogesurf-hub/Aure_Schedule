"""v0.9 周范围与 WeeklyReviewService：统计口径、快照与周记录读写。"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest

from app.models.goal import GoalType
from app.services.recurring_task_service import RecurringTaskService
from app.services.task_service import TaskService
from app.services.weekly_review_service import WeeklyReviewService
from app.utils.dates import shift_week, week_bounds

# 2026-07-15 是周三；本周 = 2026-07-13（周一）～ 2026-07-19（周日）
NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()
WEEK_START = date(2026, 7, 13)
WEEK_END = date(2026, 7, 19)


@pytest.fixture
def svc(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def recurring(rule_repository, repository):
    return RecurringTaskService(rule_repository, repository, clock=lambda: NOW)


@pytest.fixture
def weekly(svc, repository, rule_repository, review_repository,
           reflection_repository):
    return WeeklyReviewService(
        svc, repository,
        recurrence_repository=rule_repository,
        review_repository=review_repository,
        reflection_repository=reflection_repository,
        clock=lambda: NOW,
    )


# ---------- 周范围 ----------

def test_week_bounds_monday_to_sunday():
    assert week_bounds(TODAY) == (WEEK_START, WEEK_END)
    assert week_bounds(WEEK_START) == (WEEK_START, WEEK_END)   # 周一自身
    assert week_bounds(WEEK_END) == (WEEK_START, WEEK_END)     # 周日自身


def test_shift_week_prev_next():
    assert shift_week(WEEK_START, -1) == (
        date(2026, 7, 6), date(2026, 7, 12)
    )
    assert shift_week(WEEK_START, 1) == (
        date(2026, 7, 20), date(2026, 7, 26)
    )


def test_week_bounds_cross_month():
    # 2026-08-01 是周六：所在周从 7 月跨到 8 月
    assert week_bounds(date(2026, 8, 1)) == (
        date(2026, 7, 27), date(2026, 8, 2)
    )


def test_week_bounds_cross_year():
    # 2026-01-01 是周四：所在周从 2025 年跨到 2026 年
    assert week_bounds(date(2026, 1, 1)) == (
        date(2025, 12, 29), date(2026, 1, 4)
    )


# ---------- 完成 / 计划 / 截止统计 ----------

def test_completed_in_week_counts(svc, weekly):
    inside = svc.create_task("本周完成", due_date=TODAY, importance=5, now=NOW)
    svc.complete_task(inside.id, now=NOW)
    outside = svc.create_task(
        "上周完成", due_date=TODAY - timedelta(days=8), now=NOW
    )
    svc.complete_task(outside.id, now=NOW - timedelta(days=8))
    svc.create_task("未完成", due_date=TODAY, now=NOW)

    metrics = weekly.compute_metrics(WEEK_START)
    assert [t.id for t in metrics.completed_tasks] == [inside.id]
    assert metrics.completed_total == 1
    assert metrics.completed_five_star == 1
    assert metrics.completed_regular == 1
    assert metrics.completed_recurring == 0


def test_planned_in_week_and_completed_elsewhere(svc, weekly):
    planned_in = svc.create_task(
        "本周计划", due_date=TODAY + timedelta(days=10),
        planned_date=TODAY, now=NOW,
    )
    # 计划在上周、但本周完成：计入“本周完成”，不计入“计划在本周”
    planned_out = svc.create_task(
        "计划在上周", due_date=TODAY + timedelta(days=10),
        planned_date=TODAY - timedelta(days=7), now=NOW,
    )
    svc.complete_task(planned_out.id, now=NOW)

    metrics = weekly.compute_metrics(WEEK_START)
    assert metrics.planned_total == 1
    assert metrics.planned_pending == 1
    assert metrics.planned_completed == 0
    assert planned_in.id in {t.id for t in metrics.unfinished_tasks}
    assert planned_out.id in {t.id for t in metrics.completed_tasks}
    assert metrics.plan_completion_rate == 0


def test_due_in_week_count(svc, weekly):
    svc.create_task("本周截止", due_date=WEEK_END, now=NOW)
    svc.create_task(
        "下周截止", due_date=WEEK_END + timedelta(days=1), now=NOW
    )
    metrics = weekly.compute_metrics(WEEK_START)
    assert metrics.due_in_week == 1


# ---------- 逾期 / 延期统计 ----------

def test_overdue_event_and_resolution_counts(svc, weekly):
    overdue = svc.create_task(
        "本周逾期", due_date=TODAY - timedelta(days=1), now=NOW
    )
    svc.reconcile_overdue_events(NOW)   # 事件 detected_at 在本周内
    metrics = weekly.compute_metrics(WEEK_START)
    assert metrics.overdue_new == 1
    assert metrics.current_overdue == 1
    assert overdue.id in {t.id for t in metrics.overdue_tasks}
    # 完成后：本周解决 +1、当前逾期归零
    svc.complete_task(overdue.id, now=NOW)
    metrics = weekly.compute_metrics(WEEK_START)
    assert metrics.overdue_resolved == 1
    assert metrics.current_overdue == 0


def test_delay_history_counts_not_delay_count(svc, weekly):
    task = svc.create_task(
        "多次延期", due_date=TODAY + timedelta(days=1), now=NOW
    )
    # 上周延期一次（不计入本周）；本周延期两次
    svc.postpone_task(
        task.id, TODAY + timedelta(days=2), now=NOW - timedelta(days=8)
    )
    svc.postpone_task(task.id, TODAY + timedelta(days=3), now=NOW)
    svc.postpone_task(task.id, TODAY + timedelta(days=4), now=NOW)

    metrics = weekly.compute_metrics(WEEK_START)
    assert metrics.delay_events == 2          # 只数本周延期历史
    assert metrics.delayed_task_count == 1
    assert metrics.multi_delay_task_count == 1
    assert task.id in {t.id for t in metrics.delayed_tasks}


# ---------- 周期实例统计 ----------

def test_recurrence_instance_week_stats(svc, weekly, recurring, repository):
    rule = recurring.create_rule("每日", "daily", TODAY)
    instances = [
        t for t in repository.list_by_rule(rule.id)
        if WEEK_START <= t.recurrence_occurrence_date <= WEEK_END
    ]
    assert instances
    svc.complete_task(instances[0].id, now=NOW)
    recurring.skip_occurrence(instances[1])       # 跳过：实例删除 + 例外
    svc.update_task(                              # 单独编辑 -> override
        instances[2].id, title="单独调整", due_date=instances[2].due_date,
        now=NOW,
    )
    metrics = weekly.compute_metrics(WEEK_START)
    assert metrics.recur_total == len(instances) - 1   # 跳过的已删除
    assert metrics.recur_completed == 1
    assert metrics.recur_skipped == 1
    assert metrics.recur_override == 1
    assert metrics.recur_completion_rate is not None


# ---------- 目标推进 ----------

def test_goal_progress_rows(svc, weekly, goal_service):
    goal = goal_service.create_goal(
        title="周目标", goal_type=GoalType.MONTH,
        start_date=TODAY, end_date=TODAY + timedelta(days=20),
    )
    done = svc.create_task(
        "完成关联", due_date=TODAY, goal_ids=[goal.id], now=NOW
    )
    svc.complete_task(done.id, now=NOW)
    delayed = svc.create_task(
        "延期关联", due_date=TODAY + timedelta(days=1),
        goal_ids=[goal.id], now=NOW,
    )
    svc.postpone_task(delayed.id, TODAY + timedelta(days=3), now=NOW)

    metrics = weekly.compute_metrics(WEEK_START)
    assert len(metrics.goal_progress) == 1
    row = metrics.goal_progress[0]
    assert row.goal.id == goal.id
    assert row.completed_count == 1
    assert row.risk_count == 1


# ---------- 周记录读写 ----------

def test_save_and_reload_review(svc, weekly):
    done = svc.create_task("完成", due_date=TODAY, now=NOW)
    svc.complete_task(done.id, now=NOW)
    review = weekly.save_review(
        WEEK_START, WEEK_END,
        summary_text="本周总述", wins_text="做得好",
        problems_text="问题", next_week_text="下周",
    )
    assert review.id is not None
    loaded = weekly.get_review(WEEK_START, WEEK_END)
    assert loaded.summary_text == "本周总述"
    assert loaded.next_week_text == "下周"
    # 快照随保存写入
    snapshot = json.loads(loaded.snapshot_json)
    assert snapshot["completed_total"] == 1
    assert snapshot["week_start"] == WEEK_START.isoformat()


def test_resave_updates_same_week_record(svc, weekly):
    first = weekly.save_review(WEEK_START, WEEK_END, summary_text="第一版")
    second = weekly.save_review(WEEK_START, WEEK_END, summary_text="第二版")
    assert second.id == first.id                     # 同一周同一条记录
    assert second.created_at == first.created_at
    loaded = weekly.get_review(WEEK_START, WEEK_END)
    assert loaded.summary_text == "第二版"


def test_metrics_refresh_does_not_touch_saved_text(svc, weekly):
    weekly.save_review(WEEK_START, WEEK_END, summary_text="用户手写内容")
    svc.create_task("统计变化", due_date=TODAY, now=NOW)
    weekly.compute_metrics(WEEK_START)   # 刷新统计
    loaded = weekly.get_review(WEEK_START, WEEK_END)
    assert loaded.summary_text == "用户手写内容"


def test_quick_week_stats(svc, weekly):
    done = svc.create_task("完成", due_date=TODAY, now=NOW)
    svc.complete_task(done.id, now=NOW)
    delayed = svc.create_task(
        "延期", due_date=TODAY + timedelta(days=1), now=NOW
    )
    svc.postpone_task(delayed.id, TODAY + timedelta(days=2), now=NOW)
    svc.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    completed, delays, overdue = weekly.quick_week_stats()
    assert (completed, delays, overdue) == (1, 1, 1)
