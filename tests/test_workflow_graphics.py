"""Offscreen tests for workflow nodes, arrows, connecting and zooming."""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QLineF, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QGraphicsSceneMouseEvent

from app.models.task import Task, TaskStatus
from app.models.task_dependency import TaskDependencySummary
from app.ui.widgets.workflow_graphics import (
    PORT_RADIUS,
    WorkflowEdgeItem,
    WorkflowNodeItem,
    WorkflowScene,
    WorkflowView,
)
from app.ui.widgets.workflow_arrow_geometry import TARGET_PORT_GAP


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _info(task_id: int, title: str, **changes):
    values = dict(
        id=task_id,
        title=title,
        description="",
        due_date=date.today() + timedelta(days=2),
        due_time=None,
        importance=3,
        status=TaskStatus.PENDING,
        created_at=datetime.now(),
        updated_at=datetime.now(),
        completed_at=None,
    )
    values.update(changes)
    task = Task(**values)
    return SimpleNamespace(
        task_id=task_id,
        task=task,
        category_name="开发",
        tag_names=("学习", "Python"),
        goal_names=(),
        goals=(),
        dependency_summary=TaskDependencySummary(task_id),
    )


def test_scene_builds_real_direction_and_updates_path(qapp):
    scene = WorkflowScene()
    scene.set_graph(
        {1: _info(1, "前置"), 2: _info(2, "后续")},
        ((1, 2),),
        {1: (10.0, 20.0), 2: (420.0, 160.0)},
    )
    assert set(scene.node_items) == {1, 2}
    assert set(scene.edge_items) == {(1, 2)}
    edge = scene.edge_items[(1, 2)]
    assert isinstance(edge, WorkflowEdgeItem)
    assert edge.path().pointAtPercent(0.0) == scene.node_items[1].output_port_center()
    target_center = scene.node_items[2].input_port_center()
    tip = edge.arrow_geometry.tip
    assert edge.path().pointAtPercent(1.0) == tip
    assert QLineF(tip, target_center).length() == pytest.approx(
        PORT_RADIUS + TARGET_PORT_GAP
    )
    assert QLineF(tip, target_center).length() > PORT_RADIUS

    old_tip = QPointF(tip)
    scene.node_items[2].setPos(600.0, 220.0)
    new_tip = edge.arrow_geometry.tip
    new_target_center = scene.node_items[2].input_port_center()
    assert new_tip != old_tip
    assert edge.path().pointAtPercent(1.0) == new_tip
    assert QLineF(new_tip, new_target_center).length() == pytest.approx(
        PORT_RADIUS + TARGET_PORT_GAP
    )


def test_connection_emits_predecessor_to_successor(qapp):
    scene = WorkflowScene()
    scene.set_graph(
        {1: _info(1, "A"), 2: _info(2, "B")},
        (),
        {1: (0.0, 0.0), 2: (350.0, 0.0)},
    )
    created = QSignalSpy(scene.dependency_requested)
    source = scene.node_items[1]
    target = scene.node_items[2]
    scene.begin_connection(1, source.output_port_center())
    assert scene.is_connecting
    scene.update_connection(target.input_port_center())
    scene.finish_connection(target.input_port_center())
    assert not scene.is_connecting
    assert created.count() == 1
    assert list(created.at(0)) == [1, 2]


def test_connection_precheck_rejects_self_duplicate_and_cycle(qapp):
    scene = WorkflowScene()
    scene.set_graph(
        {1: _info(1, "A"), 2: _info(2, "B"), 3: _info(3, "C")},
        ((1, 2), (2, 3)),
        {1: (0.0, 0.0), 2: (350.0, 0.0), 3: (700.0, 0.0)},
    )
    rejected = QSignalSpy(scene.connection_rejected)
    for source_id, target_id, expected in (
        (1, 1, "自己"),
        (1, 2, "已经存在"),
        (3, 1, "循环依赖"),
    ):
        source = scene.node_items[source_id]
        target = scene.node_items[target_id]
        scene.begin_connection(source_id, source.output_port_center())
        scene.finish_connection(target.input_port_center())
        assert expected in str(rejected.at(rejected.count() - 1)[0])


def test_delete_selected_edge_requests_confirmation_path(qapp):
    scene = WorkflowScene()
    scene.set_graph(
        {1: _info(1, "A"), 2: _info(2, "B")}, ((1, 2),)
    )
    edge = scene.edge_items[(1, 2)]
    edge.setSelected(True)
    requested = QSignalSpy(scene.edge_remove_requested)
    scene.keyPressEvent(
        QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.NoModifier)
    )
    assert requested.count() == 1
    assert list(requested.at(0)) == [1, 2]
    assert set(scene.node_items) == {1, 2}


def test_view_zoom_clamps_and_centers(qapp):
    scene = WorkflowScene()
    scene.set_graph({1: _info(1, "A")}, positions={1: QPointF(30.0, 40.0)})
    view = WorkflowView(scene)
    changed = QSignalSpy(view.zoom_changed)
    view.set_zoom(5.0)
    assert view.current_zoom == 2.0
    view.set_zoom(0.1)
    assert view.current_zoom == 0.4
    view.reset_zoom()
    assert view.current_zoom == 1.0
    assert changed.count() == 3
    assert view.center_on_task(1) is True
    assert view.center_on_task(999) is False


def test_node_contains_required_visual_metadata(qapp):
    info = _info(8, "工作流任务")
    node = WorkflowNodeItem(info)
    assert node.task_id == 8
    assert node.info.category_name == "开发"
    assert node.info.tag_names == ("学习", "Python")
    assert node.boundingRect().width() > 200



def test_temporary_connection_has_arrowhead_and_self_target_is_invalid(qapp):
    scene = WorkflowScene()
    scene.set_graph({1: _info(1, "A")}, positions={1: (0.0, 0.0)})
    node = scene.node_items[1]
    scene.begin_connection(1, node.output_port_center())
    scene.update_connection(node.input_port_center())

    assert scene._temporary_edge is not None
    assert len(scene._temporary_edge.arrow_geometry.polygon()) == 3
    assert node._port_state == "invalid"
    scene.cancel_connection()


def test_node_double_click_activates_existing_task(qapp):
    scene = WorkflowScene()
    scene.set_graph({1: _info(1, "双击编辑")})
    activated = QSignalSpy(scene.node_activated)
    event = QGraphicsSceneMouseEvent(
        QEvent.Type.GraphicsSceneMouseDoubleClick
    )
    event.setButton(Qt.MouseButton.LeftButton)

    scene.node_items[1].mouseDoubleClickEvent(event)

    assert activated.count() == 1
    assert list(activated.at(0)) == [1]


def test_node_move_emits_persistence_signal_only_on_release(qapp):
    scene = WorkflowScene()
    scene.set_graph({1: _info(1, "拖动保存")}, positions={1: (0.0, 0.0)})
    node = scene.node_items[1]
    moved = QSignalSpy(scene.node_moved)
    node._drag_origin = QPointF(node.pos())

    node.setPos(120.0, 80.0)
    assert moved.count() == 0

    event = QGraphicsSceneMouseEvent(QEvent.Type.GraphicsSceneMouseRelease)
    event.setButton(Qt.MouseButton.LeftButton)
    event.setButtons(Qt.MouseButton.NoButton)
    event.setScenePos(node.scenePos())
    node.mouseReleaseEvent(event)

    assert moved.count() == 1
    assert list(moved.at(0)) == [1, 120.0, 80.0]


def test_middle_and_space_left_drag_pan_without_moving_nodes(qapp):
    scene = WorkflowScene()
    scene.set_graph({1: _info(1, "平移")}, positions={1: (0.0, 0.0)})
    view = WorkflowView(scene)
    view.resize(420, 300)
    view.show()
    qapp.processEvents()
    node_position = QPointF(scene.node_items[1].pos())

    before = (
        view.horizontalScrollBar().value(),
        view.verticalScrollBar().value(),
    )
    QTest.mousePress(
        view.viewport(),
        Qt.MouseButton.MiddleButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(180, 130),
    )
    QTest.mouseMove(view.viewport(), QPoint(220, 160))
    QTest.mouseRelease(
        view.viewport(),
        Qt.MouseButton.MiddleButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(220, 160),
    )
    after_middle = (
        view.horizontalScrollBar().value(),
        view.verticalScrollBar().value(),
    )
    assert after_middle != before

    QTest.keyPress(view, Qt.Key.Key_Space)
    QTest.mousePress(
        view.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(180, 130),
    )
    QTest.mouseMove(view.viewport(), QPoint(150, 105))
    QTest.mouseRelease(
        view.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(150, 105),
    )
    QTest.keyRelease(view, Qt.Key.Key_Space)
    after_space = (
        view.horizontalScrollBar().value(),
        view.verticalScrollBar().value(),
    )
    assert after_space != after_middle
    assert scene.node_items[1].pos() == node_position
