"""任务依赖关系测试：CRUD、循环防护、级联清理、等待状态与摘要。"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.models.task import TaskStatus, TaskViewStatus
from app.models.task_dependency import (
    TaskDependencySummary,
    creates_cycle,
    dependency_summary_text,
    waiting_hint_text,
)
from app.services.task_dependency_service import DependencyCycleError
from app.services.task_service import (
    TaskNotFoundError,
    TaskValidationError,
)


def _make(service, title, days=1, **kwargs):
    return service.create_task(
        title, due_date=date.today() + timedelta(days=days), **kwargs
    )


def _edge_count(db) -> int:
    return db.query_one("SELECT COUNT(*) AS n FROM task_dependencies")["n"]


# ---------- 纯图算法 ----------

def test_creates_cycle_detects_self_direct_and_indirect():
    assert creates_cycle([], 1, 1)
    assert creates_cycle([(1, 2)], 2, 1)
    assert creates_cycle([(1, 2), (2, 3)], 3, 1)
    assert creates_cycle([(1, 2), (2, 3), (3, 4), (4, 5)], 5, 1)
    assert not creates_cycle([(1, 2), (2, 3)], 1, 3)
    assert not creates_cycle([], 1, 2)


# ---------- 基础增删查 ----------

def test_add_dependency_and_query(service, dependency_service):
    a = _make(service, "前置 A")
    b = _make(service, "后置 B", days=2)
    assert dependency_service.add_dependency(a.id, b.id) is True
    assert [t.id for t in dependency_service.list_predecessors(b.id)] == [a.id]
    assert [t.id for t in dependency_service.list_successors(a.id)] == [b.id]
    assert dependency_service.list_predecessors(a.id) == []
    assert dependency_service.list_successors(b.id) == []


def test_multiple_predecessors_and_successors(service, dependency_service):
    hub = _make(service, "汇聚任务", days=5)
    preds = [_make(service, f"前置{i}", days=i) for i in (1, 2, 3)]
    for pred in preds:
        dependency_service.add_dependency(pred.id, hub.id)
    assert {t.id for t in dependency_service.list_predecessors(hub.id)} == {
        p.id for p in preds
    }

    succs = [_make(service, f"后续{i}", days=6 + i) for i in (1, 2)]
    for succ in succs:
        dependency_service.add_dependency(hub.id, succ.id)
    assert {t.id for t in dependency_service.list_successors(hub.id)} == {
        s.id for s in succs
    }


def test_duplicate_dependency_safely_ignored(service, dependency_service, db):
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    assert dependency_service.add_dependency(a.id, b.id) is True
    assert dependency_service.add_dependency(a.id, b.id) is False
    assert _edge_count(db) == 1


def test_self_dependency_rejected(service, dependency_service):
    a = _make(service, "自依赖")
    with pytest.raises(TaskValidationError):
        dependency_service.add_dependency(a.id, a.id)
    with pytest.raises(TaskValidationError):
        dependency_service.replace_predecessors(a.id, [a.id])


def test_direct_cycle_rejected(service, dependency_service, db):
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    dependency_service.add_dependency(a.id, b.id)
    with pytest.raises(DependencyCycleError) as excinfo:
        dependency_service.add_dependency(b.id, a.id)
    assert "循环依赖" in str(excinfo.value)
    assert _edge_count(db) == 1


def test_indirect_three_level_cycle_rejected(service, dependency_service, db):
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    c = _make(service, "C", days=3)
    dependency_service.add_dependency(a.id, b.id)
    dependency_service.add_dependency(b.id, c.id)
    with pytest.raises(DependencyCycleError):
        dependency_service.add_dependency(c.id, a.id)
    # 通过 replace 形成的间接循环同样被阻止
    with pytest.raises(DependencyCycleError):
        dependency_service.replace_predecessors(a.id, [c.id])
    assert _edge_count(db) == 2


def test_missing_task_rejected(service, dependency_service):
    a = _make(service, "存在的任务")
    with pytest.raises(TaskNotFoundError):
        dependency_service.add_dependency(a.id, 9999)
    with pytest.raises(TaskValidationError):
        dependency_service.replace_predecessors(a.id, [9999])


# ---------- 删除任务的级联清理 ----------

def test_delete_predecessor_cleans_links_keeps_successor(
    service, dependency_service, db
):
    a = _make(service, "将删前置")
    b = _make(service, "保留后置", days=2)
    dependency_service.add_dependency(a.id, b.id)
    service.delete_task(a.id)
    assert _edge_count(db) == 0
    assert service.get_task(b.id) is not None
    assert dependency_service.list_predecessors(b.id) == []


def test_delete_successor_cleans_links_keeps_predecessor(
    service, dependency_service, db
):
    a = _make(service, "保留前置")
    b = _make(service, "将删后置", days=2)
    dependency_service.add_dependency(a.id, b.id)
    service.delete_task(b.id)
    assert _edge_count(db) == 0
    assert service.get_task(a.id) is not None
    assert dependency_service.list_successors(a.id) == []


# ---------- 批量替换与事务 ----------

def test_replace_predecessors_diff(service, dependency_service, db):
    target = _make(service, "目标任务", days=5)
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    c = _make(service, "C", days=3)
    dependency_service.replace_predecessors(target.id, [a.id, b.id])
    kept_created_at = db.query_one(
        "SELECT created_at FROM task_dependencies"
        " WHERE predecessor_task_id = ? AND successor_task_id = ?",
        (a.id, target.id),
    )["created_at"]

    dependency_service.replace_predecessors(target.id, [a.id, c.id])
    assert {t.id for t in dependency_service.list_predecessors(target.id)} == {
        a.id, c.id
    }
    # 未变化的关联保留原 created_at
    assert db.query_one(
        "SELECT created_at FROM task_dependencies"
        " WHERE predecessor_task_id = ? AND successor_task_id = ?",
        (a.id, target.id),
    )["created_at"] == kept_created_at

    dependency_service.replace_predecessors(target.id, [])
    assert dependency_service.list_predecessors(target.id) == []


def test_replace_failure_leaves_no_partial_state(
    service, dependency_service, db
):
    target = _make(service, "目标任务", days=5)
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    dependency_service.replace_predecessors(target.id, [a.id])

    # 混入不存在的任务 ID：整体失败，原关系不变
    with pytest.raises(TaskValidationError):
        dependency_service.replace_predecessors(target.id, [b.id, 9999])
    assert [t.id for t in dependency_service.list_predecessors(target.id)] == [
        a.id
    ]

    # 混入会形成循环的边：整体失败，原关系不变
    dependency_service.add_dependency(target.id, b.id)
    with pytest.raises(DependencyCycleError):
        dependency_service.replace_predecessors(target.id, [a.id, b.id])
    assert [t.id for t in dependency_service.list_predecessors(target.id)] == [
        a.id
    ]


def test_replace_allows_reversal_after_removal(service, dependency_service):
    """移除旧边后，原本会成环的方向应变为合法。"""
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    dependency_service.add_dependency(a.id, b.id)
    dependency_service.replace_predecessors(b.id, [])
    dependency_service.replace_predecessors(a.id, [b.id])
    assert [t.id for t in dependency_service.list_predecessors(a.id)] == [b.id]


def test_create_and_update_task_with_predecessors(service, dependency_service):
    a = _make(service, "先行任务")
    b = service.create_task(
        "带依赖创建",
        due_date=date.today() + timedelta(days=3),
        predecessor_ids=[a.id],
    )
    assert [t.id for t in dependency_service.list_predecessors(b.id)] == [a.id]

    service.update_task(
        b.id,
        title="带依赖创建",
        due_date=b.due_date,
        predecessor_ids=[],
    )
    assert dependency_service.list_predecessors(b.id) == []

    # predecessor_ids=None 表示不触碰依赖关系
    dependency_service.add_dependency(a.id, b.id)
    service.update_task(b.id, title="改名不动依赖", due_date=b.due_date)
    assert [t.id for t in dependency_service.list_predecessors(b.id)] == [a.id]


def test_create_task_with_cycle_rolls_back_task_insert(service, dependency_service, db):
    a = _make(service, "自环预备")
    before = db.query_one("SELECT COUNT(*) AS n FROM tasks")["n"]
    with pytest.raises(TaskValidationError):
        service.create_task(
            "非法依赖任务",
            due_date=date.today() + timedelta(days=1),
            predecessor_ids=[9999],
        )
    assert db.query_one("SELECT COUNT(*) AS n FROM tasks")["n"] == before


# ---------- 等待状态 ----------

def test_waiting_state_follows_predecessor_completion(
    service, dependency_service
):
    a = _make(service, "前置")
    b = _make(service, "后置", days=2)
    dependency_service.add_dependency(a.id, b.id)

    assert dependency_service.is_waiting(service.get_task(b.id)) is True
    assert dependency_service.waiting_hint(service.get_task(b.id)) == "等待前置任务"

    service.complete_task(a.id)
    assert dependency_service.is_waiting(service.get_task(b.id)) is False
    assert dependency_service.waiting_hint(service.get_task(b.id)) is None

    # 前置恢复未完成后重新进入等待
    service.reopen_task(a.id)
    assert dependency_service.is_waiting(service.get_task(b.id)) is True


def test_waiting_requires_all_predecessors_completed(
    service, dependency_service
):
    b = _make(service, "后置", days=3)
    p1 = _make(service, "前置一")
    p2 = _make(service, "前置二", days=2)
    dependency_service.replace_predecessors(b.id, [p1.id, p2.id])
    service.complete_task(p1.id)
    assert dependency_service.is_waiting(service.get_task(b.id)) is True
    assert dependency_service.waiting_hint(service.get_task(b.id)) is not None
    service.complete_task(p2.id)
    assert dependency_service.is_waiting(service.get_task(b.id)) is False


def test_overdue_task_keeps_overdue_status_with_waiting_hint(
    service, dependency_service
):
    pred = _make(service, "未完成前置", days=3)
    overdue = service.create_task(
        "已逾期后置", due_date=date.today() - timedelta(days=1)
    )
    dependency_service.add_dependency(pred.id, overdue.id)
    task = service.get_task(overdue.id)
    assert task.view_status(service.current_time()) is TaskViewStatus.OVERDUE
    assert dependency_service.is_waiting(task) is True


def test_delayed_task_keeps_delayed_status_with_waiting_hint(
    service, dependency_service
):
    pred = _make(service, "未完成前置", days=5)
    delayed = _make(service, "已延期后置", days=1)
    service.postpone_task(delayed.id, date.today() + timedelta(days=2))
    dependency_service.add_dependency(pred.id, delayed.id)
    task = service.get_task(delayed.id)
    assert task.view_status(service.current_time()) is TaskViewStatus.DELAYED
    assert dependency_service.is_waiting(task) is True


def test_completed_task_never_waits(service, dependency_service):
    pred = _make(service, "未完成前置")
    done = _make(service, "已完成后置", days=2)
    dependency_service.add_dependency(pred.id, done.id)
    service.complete_task(done.id)
    task = service.get_task(done.id)
    assert dependency_service.is_waiting(task) is False
    assert dependency_service.waiting_hint(task) is None


def test_complete_with_pending_predecessors_is_allowed_at_service_level(
    service, dependency_service
):
    """服务层不强行阻止完成；确认交互由 UI 层负责。"""
    pred = _make(service, "前置")
    succ = _make(service, "后置", days=2)
    dependency_service.add_dependency(pred.id, succ.id)
    completed = service.complete_task(succ.id)
    assert completed.status is TaskStatus.COMPLETED
    # 依赖关系在完成后保留
    assert [t.id for t in dependency_service.list_predecessors(succ.id)] == [
        pred.id
    ]


def test_dependencies_survive_postpone_and_goal_changes(
    service, dependency_service, goal_service
):
    pred = _make(service, "前置")
    succ = _make(service, "后置", days=2)
    dependency_service.add_dependency(pred.id, succ.id)

    service.postpone_task(succ.id, date.today() + timedelta(days=9))
    goal = goal_service.create_goal(
        title="关联目标",
        goal_type="month",
        start_date=date.today(),
        end_date=date.today() + timedelta(days=30),
    )
    service.replace_task_goals(succ.id, [goal.id])
    service.replace_task_goals(succ.id, [])
    assert [t.id for t in dependency_service.list_predecessors(succ.id)] == [
        pred.id
    ]


# ---------- 摘要与文本 ----------

def test_summaries_batch_counts(service, dependency_service):
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    c = _make(service, "C", days=3)
    solo = _make(service, "独立", days=4)
    dependency_service.add_dependency(a.id, b.id)
    dependency_service.add_dependency(b.id, c.id)
    service.complete_task(a.id)

    summaries = dependency_service.get_summaries_for_tasks(
        [a.id, b.id, c.id, solo.id]
    )
    assert summaries[a.id].successor_total == 1
    assert summaries[a.id].predecessor_total == 0
    assert summaries[b.id].predecessor_total == 1
    assert summaries[b.id].predecessor_pending == 0
    assert summaries[b.id].successor_total == 1
    assert summaries[c.id].predecessor_pending == 1
    assert not summaries[solo.id].has_dependencies


def test_dependency_summary_texts():
    no_deps = TaskDependencySummary(task_id=1)
    ready = TaskDependencySummary(task_id=1, predecessor_total=2)
    waiting = TaskDependencySummary(
        task_id=1, predecessor_total=2, predecessor_pending=1
    )
    mixed = TaskDependencySummary(
        task_id=1, predecessor_total=1, successor_total=3
    )
    succ_only = TaskDependencySummary(task_id=1, successor_total=3)

    assert dependency_summary_text(no_deps, False) == "无依赖"
    assert dependency_summary_text(ready, False) == "前置 2 · 已就绪"
    assert dependency_summary_text(waiting, False) == "等待前置 1"
    assert dependency_summary_text(mixed, False) == "前置 1 · 已就绪 / 后续 3"
    assert dependency_summary_text(succ_only, False) == "后续 3"
    # 已完成任务不显示等待/就绪
    assert dependency_summary_text(waiting, True) == "前置 2"
    assert waiting_hint_text(1) == "等待前置任务"
    assert waiting_hint_text(2) == "等待 2 项前置任务"
