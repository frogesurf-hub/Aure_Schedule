"""Workflow projection, dependency mutations, membership and layout tests."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.database.connection import DatabaseError
from app.database.repositories.workflow_repository import WorkflowRepository
from app.services.task_dependency_service import DependencyCycleError
from app.services.task_service import TaskNotFoundError
from app.services.workflow_service import (
    DuplicateDependencyError,
    WorkflowError,
    WorkflowNodeInUseError,
    WorkflowService,
    layered_layout,
)


def _make(service, title: str, days: int = 1, **kwargs):
    return service.create_task(
        title,
        due_date=date.today() + timedelta(days=days),
        **kwargs,
    )


@pytest.fixture
def workflow(db, service, dependency_service):
    return WorkflowService(
        service, dependency_service, WorkflowRepository(db)
    )


def test_snapshot_reads_real_edges_and_auto_membership(
    workflow, service, dependency_service
):
    isolated = _make(service, "候选任务")
    predecessor = _make(service, "前置任务")
    successor = _make(service, "后续任务", days=2)
    dependency_service.add_dependency(predecessor.id, successor.id)

    snapshot = workflow.load_snapshot()
    assert snapshot.edges == ((predecessor.id, successor.id),)
    assert {info.task_id for info in snapshot.tasks} == {
        isolated.id, predecessor.id, successor.id
    }
    assert workflow.canvas_task_ids(snapshot) == {
        predecessor.id, successor.id
    }

    result = workflow.ensure_canvas_positions(snapshot)
    assert result is not None
    reloaded = workflow.load_snapshot()
    assert set(reloaded.positions) == {predecessor.id, successor.id}
    assert workflow.ensure_canvas_positions(reloaded) is None


def test_canvas_add_save_remove_never_deletes_task(workflow, service):
    task = _make(service, "独立节点")
    workflow.add_task_to_canvas(task.id, 12.5, -8.0)
    snapshot = workflow.load_snapshot()
    assert snapshot.positions[task.id].x == 12.5
    assert snapshot.positions[task.id].y == -8.0

    workflow.save_position(task.id, 44.0, 55.0)
    assert workflow.load_snapshot().positions[task.id].x == 44.0
    assert workflow.remove_task_from_canvas(task.id) is True
    assert task.id not in workflow.load_snapshot().positions
    assert service.get_task(task.id) is not None


def test_dependency_node_cannot_be_removed(
    workflow, service, dependency_service
):
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    dependency_service.add_dependency(a.id, b.id)
    workflow.ensure_canvas_positions(workflow.load_snapshot())
    with pytest.raises(WorkflowNodeInUseError):
        workflow.remove_task_from_canvas(a.id)
    assert dependency_service.list_successors(a.id)[0].id == b.id


def test_add_dependency_messages_and_atomic_guards(workflow, service, db):
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    c = _make(service, "C", days=3)

    with pytest.raises(WorkflowError, match="自己"):
        workflow.add_dependency(a.id, a.id)
    workflow.add_dependency(a.id, b.id)
    with pytest.raises(DuplicateDependencyError, match="已经存在"):
        workflow.add_dependency(a.id, b.id)
    workflow.add_dependency(b.id, c.id)
    with pytest.raises(DependencyCycleError):
        workflow.add_dependency(c.id, a.id)
    with pytest.raises(TaskNotFoundError):
        workflow.add_dependency(a.id, 999999)

    rows = db.query_all(
        "SELECT predecessor_task_id, successor_task_id "
        "FROM task_dependencies ORDER BY predecessor_task_id"
    )
    assert [(row[0], row[1]) for row in rows] == [
        (a.id, b.id), (b.id, c.id)
    ]


def test_remove_dependency_only_removes_relation(workflow, service):
    a = _make(service, "A")
    b = _make(service, "B", days=2)
    workflow.add_dependency(a.id, b.id)
    assert workflow.remove_dependency(a.id, b.id) is True
    assert workflow.remove_dependency(a.id, b.id) is False
    assert service.get_task(a.id) is not None
    assert service.get_task(b.id) is not None
    assert workflow.load_snapshot().edges == ()


def test_layered_layout_is_deterministic_and_non_overlapping():
    edges = ((1, 3), (2, 3), (3, 4), (3, 5))
    first = layered_layout(range(1, 7), edges)
    second = layered_layout(reversed(range(1, 7)), reversed(edges))
    assert first == second
    assert first.cyclic_task_ids == ()
    assert first.positions[1][0] == first.positions[2][0] == 0.0
    assert first.positions[3][0] > first.positions[1][0]
    assert first.positions[4][0] > first.positions[3][0]
    assert len(set(first.positions.values())) == 6


def test_layered_layout_quarantines_historical_cycle():
    result = layered_layout((1, 2, 3, 4), ((1, 2), (2, 3), (3, 1)))
    assert result.cyclic_task_ids == (1, 2, 3)
    assert result.positions[4][0] == 0.0
    assert all(result.positions[item][0] > 0.0 for item in (1, 2, 3))


def test_auto_layout_persists_without_changing_edges(
    workflow, service, dependency_service
):
    tasks = [_make(service, f"T{index}", days=index + 1) for index in range(5)]
    for predecessor, successor in zip(tasks, tasks[1:]):
        dependency_service.add_dependency(predecessor.id, successor.id)
    snapshot = workflow.load_snapshot()
    before = snapshot.edges
    result = workflow.auto_layout(snapshot)
    after = workflow.load_snapshot()
    assert result.cyclic_task_ids == ()
    assert after.edges == before
    assert set(after.positions) == {task.id for task in tasks}


def test_remove_dependency_database_failure_rolls_back(
    workflow, service, db
):
    a = _make(service, "回滚前置")
    b = _make(service, "回滚后续", days=2)
    workflow.add_dependency(a.id, b.id)
    with db.transaction() as conn:
        conn.execute(
            """
            CREATE TRIGGER block_workflow_dependency_delete
            BEFORE DELETE ON task_dependencies
            BEGIN
                SELECT RAISE(ABORT, 'blocked delete');
            END
            """
        )

    with pytest.raises(DatabaseError):
        workflow.remove_dependency(a.id, b.id)

    assert workflow.load_snapshot().edges == ((a.id, b.id),)
    assert service.get_task(a.id) is not None
    assert service.get_task(b.id) is not None

