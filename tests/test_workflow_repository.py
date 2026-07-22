"""Workflow position/view persistence and transaction tests."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.database.connection import DatabaseError
from app.database.repositories.workflow_repository import WorkflowRepository
from app.models.workflow import WorkflowNodePosition, WorkflowViewState

NOW = datetime(2026, 7, 22, 9, 30, 0)


def _make_task(service, title="节点"):
    return service.create_task(
        title, due_date=date.today() + timedelta(days=1)
    )


def test_position_upsert_restore_and_delete(db, service):
    task = _make_task(service)
    repository = WorkflowRepository(db)
    repository.save_position(
        WorkflowNodePosition(task.id, 10.5, -2.0, NOW)
    )
    repository.save_position(
        WorkflowNodePosition(task.id, 88.0, 99.0, NOW + timedelta(minutes=1))
    )

    positions = repository.list_positions()
    assert len(positions) == 1
    assert positions[0].task_id == task.id
    assert (positions[0].x, positions[0].y) == (88.0, 99.0)
    assert repository.get_position(task.id) == positions[0]
    assert repository.delete_position(task.id) is True
    assert repository.delete_position(task.id) is False


def test_batch_save_is_one_transaction(db, service):
    first = _make_task(service, "一")
    second = _make_task(service, "二")
    repository = WorkflowRepository(db)
    repository.save_positions(
        (
            WorkflowNodePosition(first.id, 1.0, 2.0, NOW),
            WorkflowNodePosition(second.id, 3.0, 4.0, NOW),
        )
    )
    assert [item.task_id for item in repository.list_positions()] == [
        first.id, second.id
    ]

    with pytest.raises(DatabaseError):
        repository.save_positions(
            (
                WorkflowNodePosition(first.id, 100.0, 200.0, NOW),
                WorkflowNodePosition(999999, 5.0, 6.0, NOW),
            )
        )
    # The valid first update is rolled back with the invalid second insert.
    assert repository.get_position(first.id).x == 1.0


def test_task_delete_cascades_position(db, service):
    task = _make_task(service)
    repository = WorkflowRepository(db)
    repository.save_position(WorkflowNodePosition(task.id, 1.0, 2.0, NOW))
    service.delete_task(task.id)
    assert repository.get_position(task.id) is None
    assert db.query_all("PRAGMA foreign_key_check") == []


def test_view_state_round_trip_single_row(db):
    repository = WorkflowRepository(db)
    assert repository.get_view_state() is None
    repository.save_view_state(WorkflowViewState(1.25, 10.0, 20.0, NOW))
    repository.save_view_state(WorkflowViewState(0.75, -5.0, 8.0, NOW))
    state = repository.get_view_state()
    assert state == WorkflowViewState(0.75, -5.0, 8.0, NOW)
    row = db.query_one("SELECT COUNT(*) AS n FROM workflow_view_state")
    assert row["n"] == 1


@pytest.mark.parametrize("zoom", (0.39, 2.01, float("nan")))
def test_invalid_view_zoom_is_rejected(db, zoom):
    repository = WorkflowRepository(db)
    with pytest.raises(ValueError):
        repository.save_view_state(WorkflowViewState(zoom, 0.0, 0.0, NOW))
    assert repository.get_view_state() is None

