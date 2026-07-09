"""v0.9 ReflectionService：逾期 / 延期视图与复盘记录读写。"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models.task import TaskStatus
from app.models.task_reflection import ReflectionType
from app.services.reflection_service import ReflectionService
from app.services.task_service import TaskService, TaskValidationError
from app.utils.dates import week_bounds

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()
WEEK_START, WEEK_END = week_bounds(TODAY)


@pytest.fixture
def svc(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def reflections(svc, repository, reflection_repository):
    return ReflectionService(
        svc, repository, reflection_repository, clock=lambda: NOW
    )


# ---------- 列表视图 ----------

def test_current_overdue_sorted_five_star_first(svc, reflections):
    older = svc.create_task(
        "逾期更久", due_date=TODAY - timedelta(days=5), importance=3, now=NOW
    )
    newer = svc.create_task(
        "刚逾期", due_date=TODAY - timedelta(days=1), importance=3, now=NOW
    )
    five = svc.create_task(
        "五星逾期", due_date=TODAY - timedelta(days=2), importance=5, now=NOW
    )
    svc.create_task("未逾期", due_date=TODAY + timedelta(days=1), now=NOW)
    tasks = reflections.list_current_overdue()
    assert [t.id for t in tasks] == [five.id, older.id, newer.id]


def test_week_overdue_uses_events(svc, reflections):
    in_week = svc.create_task(
        "本周逾期", due_date=TODAY - timedelta(days=1), now=NOW
    )
    svc.reconcile_overdue_events(NOW)
    tasks = reflections.list_week_overdue_tasks(WEEK_START, WEEK_END)
    assert [t.id for t in tasks] == [in_week.id]
    # 上一周范围内无事件
    prev = reflections.list_week_overdue_tasks(
        WEEK_START - timedelta(days=7), WEEK_END - timedelta(days=7)
    )
    assert prev == []


def test_week_delayed_uses_history(svc, reflections):
    task = svc.create_task(
        "本周延期", due_date=TODAY + timedelta(days=1), now=NOW
    )
    svc.postpone_task(task.id, TODAY + timedelta(days=3), now=NOW)
    old = svc.create_task(
        "上周延期", due_date=TODAY + timedelta(days=1), now=NOW
    )
    svc.postpone_task(
        old.id, TODAY + timedelta(days=5), now=NOW - timedelta(days=8)
    )
    tasks = reflections.list_week_delayed_tasks(WEEK_START, WEEK_END)
    assert [t.id for t in tasks] == [task.id]
    history = reflections.week_delay_history(WEEK_START, WEEK_END)
    assert len(history) == 1 and history[0].task_id == task.id


# ---------- 复盘记录 ----------

def test_save_overdue_and_postponed_reflections(svc, reflections):
    task = svc.create_task(
        "被复盘", due_date=TODAY - timedelta(days=1), now=NOW
    )
    first = reflections.save_reflection(
        task.id, ReflectionType.OVERDUE,
        reason_text="估算过于乐观",
        week_start=WEEK_START, week_end=WEEK_END,
    )
    assert first.id is not None
    second = reflections.save_reflection(
        task.id, "postponed", lesson_text="要尽早拆分任务",
    )
    history = reflections.list_reflections(task.id)
    assert len(history) == 2                       # 同一任务允许多条
    assert history[0].id == second.id              # 最新在前
    assert history[0].reflection_type is ReflectionType.POSTPONED
    counts = reflections.reflection_counts([task.id])
    assert counts[task.id] == 2


def test_reflection_requires_content(svc, reflections):
    task = svc.create_task("空复盘", due_date=TODAY, now=NOW)
    with pytest.raises(TaskValidationError):
        reflections.save_reflection(
            task.id, ReflectionType.MANUAL,
            reason_text="   ", lesson_text="", next_action_text="",
        )
    assert reflections.list_reflections(task.id) == []


def test_update_latest_reflection(svc, reflections):
    task = svc.create_task("编辑复盘", due_date=TODAY, now=NOW)
    reflections.save_reflection(
        task.id, ReflectionType.MANUAL, reason_text="旧原因",
    )
    updated = reflections.update_latest_reflection(
        task.id, reason_text="新原因", lesson_text="新教训",
    )
    assert updated.reason_text == "新原因"
    assert updated.lesson_text == "新教训"
    assert len(reflections.list_reflections(task.id)) == 1  # 编辑不新增


def test_update_without_existing_rejected(svc, reflections):
    task = svc.create_task("无记录", due_date=TODAY, now=NOW)
    with pytest.raises(TaskValidationError):
        reflections.update_latest_reflection(task.id, reason_text="内容")


def test_reflection_does_not_change_task_state(svc, reflections):
    task = svc.create_task(
        "状态不变", due_date=TODAY - timedelta(days=1), now=NOW
    )
    before = svc.get_task(task.id)
    reflections.save_reflection(
        task.id, ReflectionType.OVERDUE, reason_text="原因",
    )
    after = svc.get_task(task.id)
    assert after.status is TaskStatus.PENDING
    assert after.due_date == before.due_date
    assert after.delay_count == before.delay_count
    assert after.updated_at == before.updated_at   # 任务本体未被触碰


def test_delete_task_cleans_reflections(svc, reflections, db):
    task = svc.create_task("将删除", due_date=TODAY, now=NOW)
    reflections.save_reflection(
        task.id, ReflectionType.MANUAL, reason_text="记录",
    )
    svc.delete_task(task.id)
    assert db.query_one(
        "SELECT COUNT(*) AS n FROM task_reflections"
    )["n"] == 0


def test_infer_type_matches_state(svc, reflections):
    overdue = svc.create_task(
        "推断逾期", due_date=TODAY - timedelta(days=1), now=NOW
    )
    assert reflections.infer_type(overdue) is ReflectionType.OVERDUE
    delayed = svc.create_task(
        "推断延期", due_date=TODAY + timedelta(days=1), now=NOW
    )
    svc.postpone_task(delayed.id, TODAY + timedelta(days=3), now=NOW)
    assert (
        reflections.infer_type(svc.get_task(delayed.id))
        is ReflectionType.POSTPONED
    )
    plain = svc.create_task(
        "推断未完成", due_date=TODAY + timedelta(days=1), now=NOW
    )
    assert reflections.infer_type(plain) is ReflectionType.UNFINISHED
    svc.complete_task(plain.id, now=NOW)
    assert (
        reflections.infer_type(svc.get_task(plain.id))
        is ReflectionType.MANUAL
    )


def test_views_refresh_after_task_operations(svc, reflections):
    """延期 / 完成后，复盘页面的数据源立即反映最新状态。"""
    task = svc.create_task(
        "操作刷新", due_date=TODAY - timedelta(days=1), now=NOW
    )
    assert task.id in {t.id for t in reflections.list_current_overdue()}
    # 延期到未来：不再是当前逾期，但进入本周延期
    svc.postpone_task(task.id, TODAY + timedelta(days=3), now=NOW)
    assert task.id not in {t.id for t in reflections.list_current_overdue()}
    assert task.id in {
        t.id for t in reflections.list_week_delayed_tasks(WEEK_START, WEEK_END)
    }
    # 完成后：从当前逾期与“已有复盘”外的所有活跃视图消失
    svc.complete_task(task.id, now=NOW)
    assert task.id not in {t.id for t in reflections.list_current_overdue()}


def test_tasks_with_reflections_listing(svc, reflections):
    a = svc.create_task("有复盘", due_date=TODAY, now=NOW)
    svc.create_task("无复盘", due_date=TODAY, now=NOW)
    reflections.save_reflection(a.id, ReflectionType.MANUAL, reason_text="x")
    tasks = reflections.list_tasks_with_reflections()
    assert [t.id for t in tasks] == [a.id]
