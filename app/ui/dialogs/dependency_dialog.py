"""任务依赖详情对话框：前置/后续任务列表与基础依赖关系图。

图以当前任务为中心，仅展示直接前置与直接后续（前置 → 当前 → 后续）。
图构建失败时自动降级为仅文字列表，不影响信息获取。
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsScene,
    QGraphicsView,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.models.task import (
    TASK_VIEW_STATUS_LABELS,
    Task,
    TaskViewStatus,
    importance_stars,
)
from app.models.task_dependency import waiting_hint_text
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import TaskService
from app.ui.scaling import spx
from app.ui.theme import (
    COLOR_ACCENT_SOFT,
    COLOR_CARD,
    COLOR_DELAYED_TEXT,
    COLOR_OVERDUE_TEXT,
    COLOR_TEXT,
    COLOR_TEXT_COMPLETED,
    COLOR_TEXT_MUTED,
    COLOR_WAITING,
)
from app.utils.logger import get_logger

logger = get_logger("ui.dependency_dialog")

_NODE_WIDTH = 190
_NODE_HEIGHT = 48
_COLUMN_GAP = 110
_ROW_GAP = 64
_TITLE_MAX_CHARS = 13

_STATUS_COLORS: dict[TaskViewStatus, str] = {
    TaskViewStatus.COMPLETED: COLOR_TEXT_COMPLETED,
    TaskViewStatus.OVERDUE: COLOR_OVERDUE_TEXT,
    TaskViewStatus.DELAYED: COLOR_DELAYED_TEXT,
    TaskViewStatus.INCOMPLETE: COLOR_ACCENT_SOFT,
}


def _elide(text: str, limit: int = _TITLE_MAX_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _node_status_text(task: Task, now: datetime, waiting: bool) -> str:
    label = TASK_VIEW_STATUS_LABELS[task.view_status(now)]
    if waiting:
        label += " · 等待前置"
    return label


class TaskDependencyDialog(QDialog):
    def __init__(
        self,
        service: TaskService,
        dependency_service: TaskDependencyService,
        task: Task,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._service = service
        self._dependency_service = dependency_service
        self._task = task
        self._graph_available = False
        self.setWindowTitle(f"依赖详情 · {task.title}")
        self.setModal(True)
        self.setMinimumSize(spx(720), spx(520))
        # 图形节点尺寸按全局缩放换算（QGraphics 元素不受 QSS 影响）
        self._node_w = spx(_NODE_WIDTH)
        self._node_h = spx(_NODE_HEIGHT)
        self._column_gap = spx(_COLUMN_GAP)
        self._row_gap = spx(_ROW_GAP)

        now = service.current_time()
        self._predecessors = dependency_service.list_predecessors(task.id)
        self._successors = dependency_service.list_successors(task.id)
        summaries = dependency_service.get_summaries_for_tasks(
            [task.id]
            + [item.id for item in self._predecessors]
            + [item.id for item in self._successors]
        )
        self._waiting_ids = {
            item_id
            for item_id, summary in summaries.items()
            if summary.has_pending_predecessors
        }
        self._build_ui(now)

    # ---------- UI ----------

    def _build_ui(self, now: datetime) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)

        status_line = QLabel(self._headline(now))
        status_line.setObjectName("mutedLabel")
        layout.addWidget(status_line)

        lists_row = QHBoxLayout()
        lists_row.setSpacing(12)
        lists_row.addWidget(
            self._build_task_group(
                f"前置任务 · {len(self._predecessors)}",
                self._predecessors,
                now,
                "_pred_list",
                "暂无前置任务。",
            )
        )
        lists_row.addWidget(
            self._build_task_group(
                f"后续任务 · {len(self._successors)}",
                self._successors,
                now,
                "_succ_list",
                "暂无后续任务。",
            )
        )
        layout.addLayout(lists_row)

        layout.addWidget(self._build_graph_section(now), 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

    def _headline(self, now: datetime) -> str:
        if self._task.is_completed:
            return "该任务已完成，不再受前置任务影响。"
        pending = sum(
            1 for item in self._predecessors if not item.is_completed
        )
        if pending:
            return f"依赖提示：{waiting_hint_text(pending)}。"
        if self._predecessors:
            return "前置任务已全部完成，可以开始此任务。"
        return "该任务没有前置任务。"

    def _build_task_group(
        self,
        title: str,
        tasks: list[Task],
        now: datetime,
        attribute_name: str,
        empty_text: str,
    ) -> QGroupBox:
        group = QGroupBox(title)
        box = QVBoxLayout(group)
        box.setContentsMargins(8, 12, 8, 8)
        task_list = QListWidget()
        task_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        setattr(self, attribute_name, task_list)
        if not tasks:
            item = QListWidgetItem(empty_text)
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            task_list.addItem(item)
        for task in tasks:
            status = task.view_status(now)
            due_text = task.due_date.isoformat()
            if task.due_time is not None:
                due_text += f" {task.due_time:%H:%M}"
            item = QListWidgetItem(
                f"{task.title}\n"
                f"{TASK_VIEW_STATUS_LABELS[status]} · 截止 {due_text}"
                f" · {importance_stars(task.importance)}"
            )
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            item.setForeground(QColor(_STATUS_COLORS[status]))
            task_list.addItem(item)
        box.addWidget(task_list)
        return group

    # ---------- 依赖关系图 ----------

    def _build_graph_section(self, now: datetime) -> QWidget:
        container = QGroupBox("依赖关系图 · 前置 → 当前 → 后续")
        box = QVBoxLayout(container)
        box.setContentsMargins(8, 12, 8, 8)
        if not self._predecessors and not self._successors:
            empty = QLabel("该任务暂无依赖关系。")
            empty.setObjectName("emptyLabel")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(empty)
            return container
        try:
            view = self._build_graph_view(now)
        except Exception:
            logger.exception("依赖关系图构建失败，已降级为文字列表")
            fallback = QLabel("依赖关系图暂不可用，请查看上方文字列表。")
            fallback.setObjectName("emptyLabel")
            fallback.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(fallback)
            return container
        self._graph_available = True
        box.addWidget(view)
        return container

    def _build_graph_view(self, now: datetime) -> QGraphicsView:
        scene = QGraphicsScene(self)
        rows = max(len(self._predecessors), len(self._successors), 1)
        total_height = rows * self._row_gap
        center_y = (total_height - self._node_h) / 2
        pred_x = 0.0
        center_x = self._node_w + self._column_gap
        succ_x = 2 * (self._node_w + self._column_gap)

        current_anchor = self._add_node(
            scene, center_x, center_y, self._task, now, is_current=True
        )
        for index, task in enumerate(self._predecessors):
            y = index * self._row_gap
            anchor = self._add_node(scene, pred_x, y, task, now)
            self._add_arrow(
                scene,
                QPointF(pred_x + self._node_w, anchor.y()),
                QPointF(center_x, current_anchor.y()),
            )
        for index, task in enumerate(self._successors):
            y = index * self._row_gap
            anchor = self._add_node(scene, succ_x, y, task, now)
            self._add_arrow(
                scene,
                QPointF(succ_x - self._column_gap, current_anchor.y()),
                QPointF(succ_x, anchor.y()),
            )
        view = QGraphicsView(scene)
        view.setObjectName("dependencyGraph")
        view.setRenderHint(QPainter.RenderHint.Antialiasing)
        view.setMinimumHeight(spx(190))
        view.setDragMode(QGraphicsView.DragMode.NoDrag)
        return view

    def _add_node(
        self,
        scene: QGraphicsScene,
        x: float,
        y: float,
        task: Task,
        now: datetime,
        is_current: bool = False,
    ) -> QPointF:
        """绘制单个节点，返回其右侧/左侧连线锚点的纵向中心。"""
        waiting = (
            not task.is_completed and task.id in self._waiting_ids
        )
        status = task.view_status(now)
        border = QColor(
            COLOR_WAITING if waiting and status is TaskViewStatus.INCOMPLETE
            else _STATUS_COLORS[status]
        )
        pen = QPen(border)
        pen.setWidth(2 if is_current else 1)
        rect = scene.addRect(
            x, y, self._node_w, self._node_h, pen, QBrush(QColor(COLOR_CARD))
        )
        rect.setZValue(1)

        title_item = scene.addSimpleText(_elide(task.title))
        title_font = title_item.font()
        title_font.setPixelSize(spx(13))
        title_item.setFont(title_font)
        title_item.setBrush(QBrush(QColor(COLOR_TEXT)))
        title_item.setPos(x + spx(10), y + spx(6))
        title_item.setZValue(2)

        status_item = scene.addSimpleText(_node_status_text(task, now, waiting))
        status_font = status_item.font()
        status_font.setPixelSize(spx(12))
        status_item.setFont(status_font)
        status_item.setBrush(
            QBrush(QColor(COLOR_WAITING if waiting else _STATUS_COLORS[status]))
        )
        status_item.setPos(x + spx(10), y + spx(26))
        status_item.setZValue(2)
        return QPointF(x, y + self._node_h / 2)

    @staticmethod
    def _add_arrow(
        scene: QGraphicsScene, start: QPointF, end: QPointF
    ) -> None:
        pen = QPen(QColor(COLOR_TEXT_MUTED))
        pen.setWidthF(1.2)
        scene.addLine(start.x(), start.y(), end.x() - 8, end.y(), pen)
        arrow = QPolygonF(
            [
                QPointF(end.x(), end.y()),
                QPointF(end.x() - 9, end.y() - 4.5),
                QPointF(end.x() - 9, end.y() + 4.5),
            ]
        )
        scene.addPolygon(
            arrow, QPen(Qt.PenStyle.NoPen), QBrush(QColor(COLOR_TEXT_MUTED))
        )
