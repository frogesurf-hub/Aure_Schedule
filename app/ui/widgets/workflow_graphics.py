"""Lightweight interactive graphics items for the workflow page."""
from __future__ import annotations

from datetime import datetime
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsSceneContextMenuEvent,
    QGraphicsSceneMouseEvent,
    QGraphicsView,
    QMenu,
)

from app.models.task import TASK_VIEW_STATUS_LABELS
from app.models.task_dependency import creates_cycle
from app.ui.widgets.workflow_arrow_geometry import (
    EDGE_HIT_WIDTH,
    TARGET_PORT_GAP,
    ArrowGeometry,
    build_dependency_path,
    calculate_arrow_geometry,
    path_to_arrow,
)
from app.ui.theme import (
    COLOR_ACCENT,
    COLOR_BRANCH_GREEN,
    COLOR_BRANCH_GREEN_DEEP,
    COLOR_CARD,
    COLOR_INPUT_BG,
    COLOR_OVERDUE_TEXT,
    COLOR_PAPER_SECONDARY,
    COLOR_TEXT,
    COLOR_TEXT_COMPLETED,
    COLOR_TEXT_MUTED,
)

NODE_WIDTH = 248.0
NODE_HEIGHT = 132.0
PORT_RADIUS = 7.0
PORT_HIT_RADIUS = PORT_RADIUS + 6.0


def _squared_distance(first: QPointF, second: QPointF) -> float:
    return (
        (first.x() - second.x()) ** 2 + (first.y() - second.y()) ** 2
    )


class WorkflowNodeItem(QGraphicsObject):
    """One real task, painted without a proxy widget for large-graph speed."""

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.info = info
        self.task_id = int(info.task_id)
        self._drag_origin = QPointF()
        self._port_state: str | None = None
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemIsFocusable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        self.setZValue(1.0)
        self.setToolTip("拖动节点可移动；从右侧连接点拖向后续任务左侧。")

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt API
        margin = PORT_HIT_RADIUS + 1.0
        return QRectF(
            -margin,
            -margin,
            NODE_WIDTH + margin * 2.0,
            NODE_HEIGHT + margin * 2.0,
        )

    @property
    def body_rect(self) -> QRectF:
        return QRectF(0.0, 0.0, NODE_WIDTH, NODE_HEIGHT)

    def shape(self) -> QPainterPath:
        """Match the painted card while keeping the output easy to grab."""

        path = QPainterPath()
        path.addRoundedRect(self.body_rect, 9.0, 9.0)
        input_radius = PORT_RADIUS + 2.0
        path.addEllipse(
            QPointF(0.0, NODE_HEIGHT / 2.0), input_radius, input_radius
        )
        path.addEllipse(
            QPointF(NODE_WIDTH, NODE_HEIGHT / 2.0),
            PORT_HIT_RADIUS,
            PORT_HIT_RADIUS,
        )
        return path

    def input_port_center(self) -> QPointF:
        return self.mapToScene(QPointF(0.0, NODE_HEIGHT / 2.0))

    def output_port_center(self) -> QPointF:
        return self.mapToScene(QPointF(NODE_WIDTH, NODE_HEIGHT / 2.0))

    def is_input_at(self, scene_pos: QPointF) -> bool:
        return self._near_port(scene_pos, self.input_port_center())

    def is_output_at(self, scene_pos: QPointF) -> bool:
        return self._near_port(scene_pos, self.output_port_center())

    @staticmethod
    def _near_port(point: QPointF, center: QPointF) -> bool:
        delta = point - center
        return delta.x() ** 2 + delta.y() ** 2 <= PORT_HIT_RADIUS ** 2

    def set_port_state(self, state: str | None) -> None:
        if state != self._port_state:
            self._port_state = state
            self.update()

    def itemChange(self, change, value):  # noqa: N802 - Qt API
        result = super().itemChange(change, value)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            scene = self.scene()
            if isinstance(scene, WorkflowScene):
                scene.update_edges_for(self.task_id)
        return result

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.is_output_at(event.scenePos())
        ):
            scene = self.scene()
            if isinstance(scene, WorkflowScene):
                scene.begin_connection(self.task_id, event.scenePos())
                event.accept()
                return
        self._drag_origin = QPointF(self.pos())
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene = self.scene()
        if isinstance(scene, WorkflowScene) and scene.is_connecting:
            scene.update_connection(event.scenePos())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene = self.scene()
        if isinstance(scene, WorkflowScene) and scene.is_connecting:
            scene.finish_connection(event.scenePos())
            event.accept()
            return
        super().mouseReleaseEvent(event)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if isinstance(scene, WorkflowScene) and self.pos() != self._drag_origin:
            scene.node_moved.emit(
                self.task_id, float(self.pos().x()), float(self.pos().y())
            )

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        scene = self.scene()
        if isinstance(scene, WorkflowScene):
            scene.node_activated.emit(self.task_id)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(
        self, event: QGraphicsSceneContextMenuEvent
    ) -> None:
        menu = QMenu()
        edit = menu.addAction("编辑任务")
        remove = menu.addAction("从画布移除")
        remove.setProperty("danger", True)
        chosen = menu.exec(event.screenPos())
        scene = self.scene()
        if not isinstance(scene, WorkflowScene):
            return
        if chosen is edit:
            scene.node_activated.emit(self.task_id)
        elif chosen is remove:
            scene.node_remove_requested.emit(self.task_id)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        task = self.info.task
        now = datetime.now().replace(microsecond=0)
        status = task.view_status(now)
        border = QColor("#8F7351")
        background = QColor(COLOR_CARD)
        if task.is_completed:
            border = QColor(COLOR_TEXT_COMPLETED)
            background = QColor(COLOR_PAPER_SECONDARY)
        elif task.is_overdue(now):
            border = QColor(COLOR_OVERDUE_TEXT)
        if self.isSelected():
            border = QColor(COLOR_BRANCH_GREEN_DEEP)
        pen_width = 3.2 if self.isSelected() else 1.8

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(border, pen_width))
        painter.setBrush(background)
        painter.drawRoundedRect(self.body_rect, 9.0, 9.0)

        title_font = QFont(painter.font())
        title_font.setBold(True)
        title_font.setPointSizeF(max(9.0, title_font.pointSizeF() + 1.0))
        painter.setFont(title_font)
        painter.setPen(QColor(
            COLOR_TEXT_MUTED if task.is_completed else COLOR_TEXT
        ))
        title_rect = QRectF(14.0, 10.0, NODE_WIDTH - 28.0, 25.0)
        title = QFontMetricsF(title_font).elidedText(
            task.title, Qt.TextElideMode.ElideRight, title_rect.width()
        )
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        body_font = QFont(painter.font())
        body_font.setBold(False)
        body_font.setPointSizeF(max(8.0, body_font.pointSizeF() - 1.0))
        painter.setFont(body_font)
        painter.setPen(QColor(COLOR_TEXT_MUTED))
        category = self.info.category_name or "未分类"
        painter.drawText(
            QRectF(14.0, 39.0, NODE_WIDTH - 28.0, 20.0),
            f"分类：{category}  ·  优先级 {task.importance}",
        )
        deadline = task.due_date.isoformat()
        if task.due_time is not None:
            deadline += f" {task.due_time.strftime('%H:%M')}"
        painter.setPen(
            QColor(COLOR_OVERDUE_TEXT)
            if task.is_overdue(now) else QColor(COLOR_TEXT_MUTED)
        )
        painter.drawText(
            QRectF(14.0, 62.0, NODE_WIDTH - 28.0, 20.0),
            f"截止 {deadline}  ·  {TASK_VIEW_STATUS_LABELS[status]}",
        )

        tag_names = list(self.info.tag_names)
        visible_tags = tag_names[:3]
        tag_text = "  ".join(f"#{name}" for name in visible_tags)
        if len(tag_names) > 3:
            tag_text += f"  +{len(tag_names) - 3}"
        painter.setPen(QColor(COLOR_BRANCH_GREEN))
        painter.drawText(
            QRectF(14.0, 87.0, NODE_WIDTH - 28.0, 18.0),
            tag_text or "无标签",
        )
        if task.is_recurrence_instance:
            painter.setPen(QColor(COLOR_BRANCH_GREEN))
            painter.drawText(
                QRectF(14.0, 107.0, NODE_WIDTH - 28.0, 18.0),
                f"周期实例 · 规则 #{task.recurrence_rule_id}",
            )

        self._paint_port(
            painter,
            QPointF(0.0, NODE_HEIGHT / 2.0),
            input_port=True,
        )
        self._paint_port(
            painter,
            QPointF(NODE_WIDTH, NODE_HEIGHT / 2.0),
            input_port=False,
        )
        painter.restore()

    def _paint_port(
        self, painter: QPainter, center: QPointF, *, input_port: bool
    ) -> None:
        state = self._port_state
        if state == "invalid":
            color = QColor(COLOR_OVERDUE_TEXT)
        elif state in ("valid", "source"):
            color = QColor(COLOR_ACCENT)
        else:
            color = QColor(COLOR_BRANCH_GREEN)
        painter.setPen(QPen(QColor(COLOR_INPUT_BG), 2.0))
        painter.setBrush(color)
        painter.drawEllipse(center, PORT_RADIUS, PORT_RADIUS)
        if input_port:
            painter.setPen(QPen(QColor(COLOR_INPUT_BG), 1.2))
            painter.drawEllipse(center, 2.2, 2.2)


class WorkflowEdgeItem(QGraphicsPathItem):
    """Selectable cubic dependency arrow from predecessor to successor."""

    def __init__(
        self,
        predecessor_id: int,
        successor_id: int,
        predecessor: WorkflowNodeItem,
        successor: WorkflowNodeItem,
    ):
        super().__init__()
        self.predecessor_id = int(predecessor_id)
        self.successor_id = int(successor_id)
        self.predecessor = predecessor
        self.successor = successor
        self._arrow_geometry: ArrowGeometry | None = None
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setZValue(-1.0)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_path()

    def update_path(self) -> None:
        start = self.predecessor.output_port_center()
        target_center = self.successor.input_port_center()
        path, geometry = build_dependency_path(
            start,
            target_center,
            port_radius=PORT_RADIUS,
            gap=TARGET_PORT_GAP,
        )
        self.prepareGeometryChange()
        self._arrow_geometry = geometry
        self.setPath(path)
        self.setToolTip(
            f"前置任务 #{self.predecessor_id} → 后续任务 #{self.successor_id}"
        )

    @property
    def arrow_geometry(self) -> ArrowGeometry:
        if self._arrow_geometry is None:
            raise RuntimeError("箭头几何尚未初始化。")
        return self._arrow_geometry

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt API
        rect = super().boundingRect().united(self.shape().boundingRect())
        return rect.adjusted(-1.0, -1.0, 1.0, 1.0)

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(EDGE_HIT_WIDTH)
        shape = stroker.createStroke(self.path())
        if self._arrow_geometry is not None:
            shape.addPolygon(self._arrow_geometry.polygon())
            shape.closeSubpath()
        return shape

    def _paint_color(self) -> QColor:
        if self.isSelected():
            return QColor("#8A6428")
        if (
            self.predecessor.info.task.is_completed
            and self.successor.info.task.is_completed
        ):
            return QColor(COLOR_TEXT_COMPLETED)
        return QColor(COLOR_BRANCH_GREEN)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        color = self._paint_color()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(color, 3.4 if self.isSelected() else 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self.path())
        if self._arrow_geometry is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(self._arrow_geometry.polygon())
        painter.restore()

    def contextMenuEvent(
        self, event: QGraphicsSceneContextMenuEvent
    ) -> None:
        menu = QMenu()
        remove = menu.addAction("删除依赖")
        if menu.exec(event.screenPos()) is remove:
            scene = self.scene()
            if isinstance(scene, WorkflowScene):
                scene.edge_remove_requested.emit(
                    self.predecessor_id, self.successor_id
                )


class WorkflowTemporaryEdgeItem(QGraphicsPathItem):
    """Preview edge that fills only its arrowhead, never its centerline."""

    def __init__(self):
        super().__init__()
        self._arrow_geometry: ArrowGeometry | None = None
        self._arrow_color = QColor(COLOR_ACCENT)
        self.setBrush(Qt.BrushStyle.NoBrush)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    @property
    def arrow_color(self) -> QColor:
        return QColor(self._arrow_color)

    @property
    def arrow_geometry(self) -> ArrowGeometry:
        if self._arrow_geometry is None:
            raise RuntimeError("临时箭头几何尚未初始化。")
        return self._arrow_geometry

    def set_arrow_geometry(self, geometry: ArrowGeometry) -> None:
        self.prepareGeometryChange()
        self._arrow_geometry = geometry
        self.update()

    def set_arrow_color(self, color: QColor) -> None:
        self._arrow_color = QColor(color)
        self.update()

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt API
        rect = super().boundingRect()
        if self._arrow_geometry is not None:
            rect = rect.united(self._arrow_geometry.polygon().boundingRect())
        return rect.adjusted(-2.0, -2.0, 2.0, 2.0)

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(max(6.0, self.pen().widthF()))
        shape = stroker.createStroke(self.path())
        if self._arrow_geometry is not None:
            shape.addPolygon(self._arrow_geometry.polygon())
            shape.closeSubpath()
        return shape

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(self.pen())
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self.path())
        if self._arrow_geometry is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._arrow_color)
            painter.drawPolygon(self._arrow_geometry.polygon())
        painter.restore()


class WorkflowScene(QGraphicsScene):
    node_moved = Signal(int, float, float)
    node_activated = Signal(int)
    dependency_requested = Signal(int, int)
    connection_rejected = Signal(str)
    node_remove_requested = Signal(int)
    edge_remove_requested = Signal(int, int)
    selection_context_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.node_items: dict[int, WorkflowNodeItem] = {}
        self.edge_items: dict[tuple[int, int], WorkflowEdgeItem] = {}
        self._connection_source: int | None = None
        self._temporary_edge: WorkflowTemporaryEdgeItem | None = None
        self._temporary_arrow_geometry: ArrowGeometry | None = None
        self.setSceneRect(-3000.0, -3000.0, 9000.0, 9000.0)
        self.selectionChanged.connect(self.selection_context_changed.emit)

    @property
    def is_connecting(self) -> bool:
        return self._connection_source is not None

    def clear_graph(self) -> None:
        self.cancel_connection()
        self.clear()
        self.node_items.clear()
        self.edge_items.clear()

    def set_graph(self, node_info, edges=(), positions=None) -> None:
        self.clear_graph()
        positions = positions or {}
        for index, (task_id, info) in enumerate(sorted(node_info.items())):
            node = WorkflowNodeItem(info)
            raw_position = positions.get(task_id)
            if raw_position is None:
                x = float(index % 4) * 300.0
                y = float(index // 4) * 170.0
            elif hasattr(raw_position, "x"):
                raw_x = raw_position.x
                raw_y = raw_position.y
                x = float(raw_x() if callable(raw_x) else raw_x)
                y = float(raw_y() if callable(raw_y) else raw_y)
            else:
                x, y = map(float, raw_position)
            node.setPos(x, y)
            self.addItem(node)
            self.node_items[int(task_id)] = node
        for predecessor_id, successor_id in edges:
            predecessor = self.node_items.get(int(predecessor_id))
            successor = self.node_items.get(int(successor_id))
            if predecessor is None or successor is None:
                continue
            edge = WorkflowEdgeItem(
                predecessor_id, successor_id, predecessor, successor
            )
            self.addItem(edge)
            self.edge_items[(int(predecessor_id), int(successor_id))] = edge
        bounds = self.graph_bounds()
        if not bounds.isNull():
            self.setSceneRect(bounds.adjusted(-800.0, -600.0, 800.0, 600.0))

    def update_edges_for(self, task_id: int) -> None:
        for edge_key, edge in self.edge_items.items():
            if int(task_id) in edge_key:
                edge.update_path()

    def graph_bounds(self) -> QRectF:
        visible = [
            node.sceneBoundingRect()
            for node in self.node_items.values()
            if node.isVisible()
        ]
        if not visible:
            return QRectF()
        bounds = QRectF(visible[0])
        for rect in visible[1:]:
            bounds = bounds.united(rect)
        return bounds

    def selection_context(self):
        for item in self.selectedItems():
            if isinstance(item, WorkflowNodeItem):
                return "node", item.task_id
            if isinstance(item, WorkflowEdgeItem):
                return "edge", (item.predecessor_id, item.successor_id)
        return None, None

    def begin_connection(self, task_id: int, position: QPointF) -> None:
        self.cancel_connection()
        self._connection_source = int(task_id)
        source = self.node_items.get(self._connection_source)
        if source is None:
            self._connection_source = None
            return
        source.set_port_state("source")
        temporary = WorkflowTemporaryEdgeItem()
        temporary.setPen(
            QPen(QColor(COLOR_ACCENT), 2.0, Qt.PenStyle.DashLine)
        )
        temporary.setZValue(-0.5)
        self.addItem(temporary)
        self._temporary_edge = temporary
        self.update_connection(position)

    def _connection_error(self, successor_id: int) -> str | None:
        predecessor_id = self._connection_source
        if predecessor_id is None:
            return "未选择前置任务。"
        if predecessor_id == successor_id:
            return "任务不能设置自己为前置任务。"
        if (predecessor_id, successor_id) in self.edge_items:
            return "该依赖关系已经存在。"
        if creates_cycle(self.edge_items.keys(), predecessor_id, successor_id):
            return "无法保存：该操作会形成循环依赖。"
        return None

    def _target_at(self, position: QPointF) -> WorkflowNodeItem | None:
        candidates = [
            node for node in self.node_items.values()
            if node.isVisible() and node.is_input_at(position)
        ]
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda node: _squared_distance(position, node.input_port_center()),
        )

    def update_connection(self, position: QPointF) -> None:
        if self._connection_source is None or self._temporary_edge is None:
            return
        source = self.node_items.get(self._connection_source)
        if source is None:
            self.cancel_connection()
            return
        start = source.output_port_center()
        target = self._target_at(position)
        error = self._connection_error(target.task_id) if target else None
        target_position = (
            target.input_port_center()
            if target is not None
            else position
        )
        if target is not None:
            path, geometry = build_dependency_path(
                start,
                target_position,
                port_radius=PORT_RADIUS,
                gap=TARGET_PORT_GAP,
            )
        else:
            geometry = calculate_arrow_geometry(
                start,
                target_position,
                port_radius=0.0,
                gap=0.0,
            )
            path = path_to_arrow(start, geometry)
        self._temporary_arrow_geometry = geometry
        color = QColor(
            COLOR_OVERDUE_TEXT if error is not None else COLOR_ACCENT
        )
        self._temporary_edge.setPen(
            QPen(color, 2.0, Qt.PenStyle.DashLine)
        )
        self._temporary_edge.set_arrow_color(color)
        self._temporary_edge.setPath(path)
        self._temporary_edge.set_arrow_geometry(geometry)
        for task_id, node in self.node_items.items():
            if node is target:
                node.set_port_state(
                    "invalid" if error else "valid"
                )
            elif task_id == self._connection_source:
                node.set_port_state("source")
            else:
                node.set_port_state(None)

    def finish_connection(self, position: QPointF) -> None:
        source = self._connection_source
        target = self._target_at(position)
        if source is None or target is None:
            self.cancel_connection()
            return
        error = self._connection_error(target.task_id)
        successor_id = target.task_id
        self.cancel_connection()
        if error:
            self.connection_rejected.emit(error)
            return
        self.dependency_requested.emit(source, successor_id)

    def cancel_connection(self) -> None:
        if self._temporary_edge is not None:
            self.removeItem(self._temporary_edge)
            self._temporary_edge = None
        self._connection_source = None
        self._temporary_arrow_geometry = None
        for node in self.node_items.values():
            node.set_port_state(None)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if self.is_connecting:
                self.cancel_connection()
            else:
                self.clearSelection()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Delete:
            for item in self.selectedItems():
                if isinstance(item, WorkflowEdgeItem):
                    self.edge_remove_requested.emit(
                        item.predecessor_id, item.successor_id
                    )
                    event.accept()
                    return
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if self.is_connecting and event.button() == Qt.MouseButton.RightButton:
            self.cancel_connection()
            event.accept()
            return
        super().mousePressEvent(event)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:  # noqa: N802
        painter.fillRect(rect, QColor(COLOR_INPUT_BG))
        spacing = 28.0
        left = math.floor(rect.left() / spacing) * spacing
        top = math.floor(rect.top() / spacing) * spacing
        points = []
        x = left
        while x < rect.right():
            y = top
            while y < rect.bottom():
                points.append(QPointF(x, y))
                y += spacing
            x += spacing
        painter.setPen(QPen(QColor(199, 174, 135, 90), 1.0))
        painter.drawPoints(points)

    def apply_ui_scale(self) -> None:
        for node in self.node_items.values():
            node.update()


class WorkflowView(QGraphicsView):
    zoom_changed = Signal(float)
    auto_layout_requested = Signal()

    def __init__(self, scene: WorkflowScene, parent=None):
        super().__init__(scene, parent)
        self.workflow_scene = scene
        self._zoom = 1.0
        self._space_down = False
        self._panning = False
        self._pan_start = None
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
        )
        self.setViewportUpdateMode(
            QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate
        )
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse
        )
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def current_zoom(self) -> float:
        return self._zoom

    def set_zoom(self, factor: float, anchor=None) -> None:
        target = max(0.4, min(2.0, float(factor)))
        if math.isclose(target, self._zoom, rel_tol=1e-9):
            return
        anchor_point = anchor or self.viewport().rect().center()
        before = self.mapToScene(anchor_point)
        self.resetTransform()
        self.scale(target, target)
        self._zoom = target
        after = self.mapToScene(anchor_point)
        delta = after - before
        self.translate(delta.x(), delta.y())
        self.zoom_changed.emit(self._zoom)

    def reset_zoom(self) -> None:
        self.set_zoom(1.0)

    def fit_all(self) -> None:
        bounds = self.workflow_scene.graph_bounds()
        if bounds.isNull() or bounds.isEmpty():
            self.reset_zoom()
            return
        self.resetTransform()
        self.fitInView(
            bounds.adjusted(-35.0, -35.0, 35.0, 35.0),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        target = max(0.4, min(2.0, float(self.transform().m11())))
        self.resetTransform()
        self.scale(target, target)
        self._zoom = target
        self.centerOn(bounds.center())
        self.zoom_changed.emit(self._zoom)

    def center_on_task(self, task_id: int) -> bool:
        node = self.workflow_scene.node_items.get(int(task_id))
        if node is None or not node.isVisible():
            return False
        self.centerOn(node)
        return True

    def wheelEvent(self, event) -> None:
        if event.angleDelta().y() == 0:
            super().wheelEvent(event)
            return
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        self.set_zoom(self._zoom * factor, event.position().toPoint())
        event.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_down = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() == Qt.Key.Key_F and not event.modifiers():
            self.fit_all()
            event.accept()
            return
        if event.key() == Qt.Key.Key_R and not event.modifiers():
            self.auto_layout_requested.emit()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            kind, value = self.workflow_scene.selection_context()
            if kind == "node":
                self.workflow_scene.node_activated.emit(int(value))
                event.accept()
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_down = False
            if not self._panning:
                self.unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event) -> None:
        should_pan = event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton and self._space_down
        )
        if should_pan:
            self._panning = True
            self._pan_start = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._panning and self._pan_start is not None:
            current = event.position().toPoint()
            delta = current - self._pan_start
            self._pan_start = current
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - delta.x()
            )
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - delta.y()
            )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._panning and event.button() in (
            Qt.MouseButton.MiddleButton,
            Qt.MouseButton.LeftButton,
        ):
            self._panning = False
            self._pan_start = None
            self.setCursor(
                Qt.CursorShape.OpenHandCursor
                if self._space_down else Qt.CursorShape.ArrowCursor
            )
            event.accept()
            return
        super().mouseReleaseEvent(event)

