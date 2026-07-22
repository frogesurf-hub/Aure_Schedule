"""Disaster-regression guard for the v1.4 minimum graph size."""
from __future__ import annotations

import os
from datetime import date, timedelta
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.database.repositories.workflow_repository import WorkflowRepository
from app.services.workflow_service import WorkflowService, layered_layout
from app.ui.widgets.workflow_graphics import WorkflowScene


def test_100_nodes_200_edges_remain_operable(
    db, service, dependency_service
):
    tasks = [
        service.create_task(
            f"性能节点 {index:03d}",
            due_date=date.today() + timedelta(days=index + 1),
        )
        for index in range(100)
    ]
    edges = []
    edges.extend((tasks[index].id, tasks[index + 1].id) for index in range(99))
    edges.extend((tasks[index].id, tasks[index + 2].id) for index in range(98))
    edges.extend((tasks[index].id, tasks[index + 3].id) for index in range(3))
    assert len(edges) == 200
    for predecessor_id, successor_id in edges:
        dependency_service.add_dependency(predecessor_id, successor_id)

    workflow = WorkflowService(
        service, dependency_service, WorkflowRepository(db)
    )
    started = perf_counter()
    snapshot = workflow.load_snapshot()
    workflow.ensure_canvas_positions(snapshot)
    snapshot = workflow.load_snapshot()
    load_seconds = perf_counter() - started
    assert len(snapshot.tasks) == 100
    assert len(snapshot.edges) == 200
    assert len(snapshot.positions) == 100
    assert load_seconds < 10.0

    started = perf_counter()
    result = layered_layout(
        (info.task_id for info in snapshot.tasks), snapshot.edges
    )
    layout_seconds = perf_counter() - started
    assert len(result.positions) == 100
    assert result.cyclic_task_ids == ()
    assert layout_seconds < 2.0

    app = QApplication.instance() or QApplication([])
    scene = WorkflowScene()
    started = perf_counter()
    scene.set_graph(
        {info.task_id: info for info in snapshot.tasks},
        snapshot.edges,
        snapshot.positions,
    )
    app.processEvents()
    scene_seconds = perf_counter() - started
    assert len(scene.node_items) == 100
    assert len(scene.edge_items) == 200
    assert scene_seconds < 10.0

