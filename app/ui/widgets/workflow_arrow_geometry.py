"""Pure scene-space geometry helpers for workflow dependency arrows."""
from __future__ import annotations

from dataclasses import dataclass
import math

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPainterPath, QPolygonF


TARGET_PORT_GAP = 4.0
ARROW_LENGTH = 11.0
ARROW_HALF_WIDTH = 4.5
EDGE_HIT_WIDTH = 22.0
_MIN_DIRECTION_LENGTH = 1e-6


@dataclass(frozen=True)
class ArrowGeometry:
    """Triangle geometry for an arrow approaching a target port."""

    tip: QPointF
    base_center: QPointF
    left: QPointF
    right: QPointF
    direction: QPointF

    def polygon(self) -> QPolygonF:
        return QPolygonF((self.tip, self.left, self.right))


def calculate_arrow_geometry(
    previous: QPointF,
    target_center: QPointF,
    *,
    port_radius: float,
    gap: float = TARGET_PORT_GAP,
    arrow_length: float = ARROW_LENGTH,
    arrow_half_width: float = ARROW_HALF_WIDTH,
) -> ArrowGeometry:
    """Return a finite arrow whose tip stops before ``target_center``.

    ``previous`` can be the preceding path point or the source endpoint.  A
    stable horizontal fallback handles corrupt layouts with coincident points
    without division by zero; all normal edges use their real 2-D direction.
    """

    dx = float(target_center.x() - previous.x())
    dy = float(target_center.y() - previous.y())
    distance = math.hypot(dx, dy)
    if distance <= _MIN_DIRECTION_LENGTH:
        unit_x, unit_y = 1.0, 0.0
    else:
        unit_x, unit_y = dx / distance, dy / distance

    clearance = max(0.0, float(port_radius)) + max(0.0, float(gap))
    length = max(0.0, float(arrow_length))
    half_width = max(0.0, float(arrow_half_width))
    tip = QPointF(
        target_center.x() - unit_x * clearance,
        target_center.y() - unit_y * clearance,
    )
    base_center = QPointF(
        tip.x() - unit_x * length,
        tip.y() - unit_y * length,
    )
    normal_x, normal_y = -unit_y, unit_x
    left = QPointF(
        base_center.x() + normal_x * half_width,
        base_center.y() + normal_y * half_width,
    )
    right = QPointF(
        base_center.x() - normal_x * half_width,
        base_center.y() - normal_y * half_width,
    )
    return ArrowGeometry(
        tip=tip,
        base_center=base_center,
        left=left,
        right=right,
        direction=QPointF(unit_x, unit_y),
    )


def path_to_arrow(start: QPointF, geometry: ArrowGeometry) -> QPainterPath:
    """Build a stable cubic centerline ending at the visible arrow tip."""

    end = geometry.tip
    dx = float(end.x() - start.x())
    dy = float(end.y() - start.y())
    distance = math.hypot(dx, dy)
    path = QPainterPath(start)
    if distance <= _MIN_DIRECTION_LENGTH:
        return path
    unit_x, unit_y = dx / distance, dy / distance
    handle = min(140.0, distance * 0.36, distance / 2.0)
    control_1 = QPointF(
        start.x() + unit_x * handle,
        start.y() + unit_y * handle,
    )
    control_2 = QPointF(
        end.x() - unit_x * handle,
        end.y() - unit_y * handle,
    )
    path.cubicTo(control_1, control_2, end)
    return path


def build_dependency_path(
    start: QPointF,
    target_center: QPointF,
    *,
    port_radius: float,
    gap: float = TARGET_PORT_GAP,
) -> tuple[QPainterPath, ArrowGeometry]:
    """Build a visible path into a target's left-side input port.

    Forward and diagonal edges can approach the port directly.  When a target
    lies behind or extremely close to the predecessor output, the path takes
    a compact upper lane and approaches from the target's exterior.  This
    keeps reverse arrows out of the target card instead of merely raising Z.
    """

    clearance = max(0.0, float(port_radius)) + max(0.0, float(gap))
    forward_run = float(target_center.x() - start.x())
    minimum_direct_run = clearance + ARROW_LENGTH + 8.0
    if forward_run > minimum_direct_run:
        geometry = calculate_arrow_geometry(
            start,
            target_center,
            port_radius=port_radius,
            gap=gap,
        )
        return path_to_arrow(start, geometry), geometry

    approach_distance = max(44.0, minimum_direct_run + 12.0)
    approach = QPointF(
        target_center.x() - approach_distance,
        target_center.y(),
    )
    geometry = calculate_arrow_geometry(
        approach,
        target_center,
        port_radius=port_radius,
        gap=gap,
    )
    lane_y = min(float(start.y()), float(target_center.y())) - 96.0
    source_exit_x = float(start.x()) + 36.0
    path = QPainterPath(start)
    path.lineTo(QPointF(source_exit_x, start.y()))
    path.lineTo(QPointF(source_exit_x, lane_y))
    path.lineTo(QPointF(approach.x(), lane_y))
    path.lineTo(approach)
    path.lineTo(geometry.tip)
    return path, geometry
