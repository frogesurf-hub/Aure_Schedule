"""Targeted geometry and hit-area tests for workflow dependency arrows."""
from __future__ import annotations

import math
import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QLineF, QPointF, Qt
from PySide6.QtGui import QColor, QTransform
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.models.task import Task, TaskStatus
from app.models.task_dependency import TaskDependencySummary
from app.ui.theme import (
    COLOR_ACCENT,
    COLOR_BRANCH_GREEN,
    COLOR_OVERDUE_TEXT,
    COLOR_TEXT_COMPLETED,
)
from app.ui.widgets.workflow_arrow_geometry import (
    ARROW_HALF_WIDTH,
    ARROW_LENGTH,
    EDGE_HIT_WIDTH,
    TARGET_PORT_GAP,
    calculate_arrow_geometry,
    path_to_arrow,
)
from app.ui.widgets.workflow_graphics import (
    PORT_RADIUS,
    WorkflowScene,
    WorkflowView,
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _info(task_id: int, title: str):
    task = Task(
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
    return SimpleNamespace(
        task_id=task_id,
        task=task,
        category_name=None,
        tag_names=(),
        goal_names=(),
        goals=(),
        dependency_summary=TaskDependencySummary(task_id),
    )


@pytest.mark.parametrize(
    ("previous", "target", "expected_direction"),
    (
        (QPointF(0.0, 0.0), QPointF(100.0, 0.0), QPointF(1.0, 0.0)),
        (QPointF(100.0, 0.0), QPointF(0.0, 0.0), QPointF(-1.0, 0.0)),
        (QPointF(0.0, 0.0), QPointF(30.0, 40.0), QPointF(0.6, 0.8)),
    ),
)
def test_arrow_geometry_uses_real_two_dimensional_direction(
    previous, target, expected_direction
):
    geometry = calculate_arrow_geometry(
        previous, target, port_radius=PORT_RADIUS
    )

    assert geometry.direction.x() == pytest.approx(expected_direction.x())
    assert geometry.direction.y() == pytest.approx(expected_direction.y())
    assert QLineF(geometry.tip, target).length() == pytest.approx(
        PORT_RADIUS + TARGET_PORT_GAP
    )
    assert QLineF(geometry.tip, geometry.base_center).length() == pytest.approx(
        ARROW_LENGTH
    )
    assert QLineF(geometry.left, geometry.right).length() == pytest.approx(
        ARROW_HALF_WIDTH * 2.0
    )
    toward_target = target - geometry.tip
    assert (
        toward_target.x() * geometry.direction.x()
        + toward_target.y() * geometry.direction.y()
    ) > 0.0


@pytest.mark.parametrize(
    ("previous", "target"),
    (
        (QPointF(0.0, 0.0), QPointF(0.2, 0.0)),
        (QPointF(0.0, 0.0), QPointF(0.0, 0.0)),
    ),
)
def test_arrow_geometry_stays_finite_for_abnormally_short_distance(
    previous, target
):
    geometry = calculate_arrow_geometry(
        previous, target, port_radius=PORT_RADIUS
    )
    path = path_to_arrow(previous, geometry)

    for point in (
        geometry.tip,
        geometry.base_center,
        geometry.left,
        geometry.right,
        geometry.direction,
    ):
        assert math.isfinite(point.x())
        assert math.isfinite(point.y())
    for index in range(path.elementCount()):
        element = path.elementAt(index)
        assert math.isfinite(element.x)
        assert math.isfinite(element.y)


@pytest.mark.parametrize(
    ("source_position", "target_position"),
    (
        ((0.0, 0.0), (420.0, 0.0)),
        ((600.0, 0.0), (0.0, 0.0)),
        ((0.0, 0.0), (420.0, 180.0)),
        ((0.0, 0.0), (420.0, 600.0)),
        ((0.0, 0.0), (280.0, 0.0)),
    ),
)
def test_saved_edge_tip_is_outside_target_port_in_all_layouts(
    qapp, source_position, target_position
):
    scene = WorkflowScene()
    scene.set_graph(
        {1: _info(1, "前置"), 2: _info(2, "后续")},
        ((1, 2),),
        {1: source_position, 2: target_position},
    )
    edge = scene.edge_items[(1, 2)]
    target_node = scene.node_items[2]
    target_center = target_node.input_port_center()
    local_tip = target_node.mapFromScene(edge.arrow_geometry.tip)

    assert edge.path().pointAtPercent(1.0) == edge.arrow_geometry.tip
    assert QLineF(edge.arrow_geometry.tip, target_center).length() == pytest.approx(
        PORT_RADIUS + TARGET_PORT_GAP
    )
    assert QLineF(edge.arrow_geometry.tip, target_center).length() > PORT_RADIUS
    assert not target_node.shape().contains(local_tip)
    assert scene.items(edge.arrow_geometry.tip)[0] is edge


@pytest.mark.parametrize("zoom", (0.4, 1.0, 2.0))
def test_arrow_remains_separated_and_directional_at_common_zoom_levels(zoom):
    target = QPointF(160.0, 90.0)
    geometry = calculate_arrow_geometry(
        QPointF(10.0, 20.0), target, port_radius=PORT_RADIUS
    )
    transform = QTransform.fromScale(zoom, zoom)
    mapped_tip = transform.map(geometry.tip)
    mapped_target = transform.map(target)
    mapped_base = transform.map(geometry.base_center)

    assert QLineF(mapped_tip, mapped_target).length() > PORT_RADIUS * zoom
    assert QLineF(mapped_tip, mapped_base).length() == pytest.approx(
        ARROW_LENGTH * zoom
    )


def test_edge_hit_area_exceeds_visual_line_and_selection_uses_gold(qapp):
    scene = WorkflowScene()
    scene.set_graph(
        {1: _info(1, "A"), 2: _info(2, "B")},
        ((1, 2),),
        {1: (0.0, 0.0), 2: (420.0, 0.0)},
    )
    edge = scene.edge_items[(1, 2)]
    midpoint = edge.path().pointAtPercent(0.5)
    probe = midpoint + QPointF(0.0, 9.0)

    assert edge.shape().boundingRect().height() >= EDGE_HIT_WIDTH
    assert edge.boundingRect().contains(edge.shape().boundingRect())
    assert edge in scene.items(probe)
    assert edge.shape().contains(midpoint + QPointF(0.0, 9.0))
    assert not edge.shape().contains(midpoint + QPointF(0.0, 13.0))
    assert edge._paint_color().name() == QColor(COLOR_BRANCH_GREEN).name()
    view = WorkflowView(scene)
    view.resize(640, 320)
    view.show()
    view.set_zoom(0.4)
    view.centerOn(midpoint)
    qapp.processEvents()
    QTest.mouseClick(
        view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(probe)
    )
    assert edge.isSelected()
    assert edge._paint_color().name() == QColor("#8A6428").name()
    view.close()

def test_completed_edge_is_muted_until_selected(qapp):
    first = _info(1, "已完成前置")
    second = _info(2, "已完成后续")
    for info in (first, second):
        info.task.status = TaskStatus.COMPLETED
        info.task.completed_at = datetime.now()
    scene = WorkflowScene()
    scene.set_graph(
        {1: first, 2: second},
        ((1, 2),),
        {1: (0.0, 0.0), 2: (420.0, 0.0)},
    )
    edge = scene.edge_items[(1, 2)]

    assert edge._paint_color().name() == QColor(COLOR_TEXT_COMPLETED).name()
    edge.setSelected(True)
    assert edge._paint_color().name() == QColor("#8A6428").name()



def test_temporary_invalid_arrow_is_red_and_stops_before_port(qapp):
    scene = WorkflowScene()
    scene.set_graph({1: _info(1, "自身")}, positions={1: (0.0, 0.0)})
    node = scene.node_items[1]
    target_center = node.input_port_center()

    scene.begin_connection(1, node.output_port_center())
    scene.update_connection(target_center)

    assert scene._temporary_edge is not None
    assert scene._temporary_arrow_geometry is not None
    assert node._port_state == "invalid"
    temporary = scene._temporary_edge
    assert temporary.arrow_color.name() == QColor(COLOR_OVERDUE_TEXT).name()
    assert temporary.brush().style() == Qt.BrushStyle.NoBrush
    assert temporary.acceptedMouseButtons() == Qt.MouseButton.NoButton
    assert QLineF(
        scene._temporary_arrow_geometry.tip, target_center
    ).length() == pytest.approx(PORT_RADIUS + TARGET_PORT_GAP)
    assert len(temporary.arrow_geometry.polygon()) == 3
    assert not temporary.shape().contains(QPointF(100.0, 0.0))
    scene.cancel_connection()


def test_temporary_valid_arrow_uses_gold(qapp):
    scene = WorkflowScene()
    scene.set_graph(
        {1: _info(1, "A"), 2: _info(2, "B")},
        positions={1: (0.0, 0.0), 2: (420.0, 0.0)},
    )
    source = scene.node_items[1]
    target = scene.node_items[2]

    scene.begin_connection(1, source.output_port_center())
    scene.update_connection(target.input_port_center())

    assert scene._temporary_edge is not None
    assert target._port_state == "valid"
    temporary = scene._temporary_edge
    assert temporary.arrow_color.name() == QColor(COLOR_ACCENT).name()
    assert temporary.brush().style() == Qt.BrushStyle.NoBrush
    assert temporary.acceptedMouseButtons() == Qt.MouseButton.NoButton
    scene.cancel_connection()
