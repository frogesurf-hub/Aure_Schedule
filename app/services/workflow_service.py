"""Application service for the task dependency workflow canvas.

The workflow is a projection of real tasks and ``task_dependencies``.  Only
canvas positions and view state are workflow-specific data; dependency writes
always go through :class:`TaskDependencyService`.
"""
from __future__ import annotations

from collections import defaultdict
import heapq

from app.database.repositories.workflow_repository import WorkflowRepository
from app.models.task import TaskSource
from app.models.workflow import (
    WorkflowLayoutResult,
    WorkflowNodePosition,
    WorkflowSnapshot,
    WorkflowTaskInfo,
    WorkflowViewState,
)
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import TaskNotFoundError, TaskService
from app.utils.logger import get_logger

logger = get_logger("services.workflow_service")


class WorkflowError(Exception):
    """Base error whose message can be shown directly in the workflow UI."""


class DuplicateDependencyError(WorkflowError):
    def __init__(self):
        super().__init__("该依赖关系已经存在。")


class WorkflowNodeInUseError(WorkflowError):
    def __init__(self):
        super().__init__(
            "该任务仍参与依赖关系，请先解除相关依赖后再从画布移除。"
        )


def layered_layout(
    task_ids,
    edges,
    *,
    horizontal_gap: float = 310.0,
    vertical_gap: float = 170.0,
) -> WorkflowLayoutResult:
    """Return a deterministic left-to-right layout without mutating graph data.

    Kahn's algorithm assigns every acyclic node to its longest-path layer.
    Nodes left behind by malformed historical cycles are placed in a separate
    final column so a corrupt graph remains inspectable and never hangs.
    """
    nodes = {int(task_id) for task_id in task_ids}
    normalized_edges = {
        (int(predecessor_id), int(successor_id))
        for predecessor_id, successor_id in edges
        if int(predecessor_id) in nodes and int(successor_id) in nodes
    }
    indegree = {task_id: 0 for task_id in nodes}
    successors: dict[int, set[int]] = defaultdict(set)
    for predecessor_id, successor_id in normalized_edges:
        if successor_id not in successors[predecessor_id]:
            successors[predecessor_id].add(successor_id)
            indegree[successor_id] += 1

    queue = [task_id for task_id, degree in indegree.items() if degree == 0]
    heapq.heapify(queue)
    layers = {task_id: 0 for task_id in queue}
    visited: list[int] = []
    while queue:
        task_id = heapq.heappop(queue)
        visited.append(task_id)
        for successor_id in sorted(successors.get(task_id, ())):
            layers[successor_id] = max(
                layers.get(successor_id, 0), layers[task_id] + 1
            )
            indegree[successor_id] -= 1
            if indegree[successor_id] == 0:
                heapq.heappush(queue, successor_id)

    cyclic = tuple(sorted(nodes - set(visited)))
    if cyclic:
        cycle_layer = max(layers.values(), default=-1) + 1
        for task_id in cyclic:
            layers[task_id] = cycle_layer

    by_layer: dict[int, list[int]] = defaultdict(list)
    for task_id in sorted(nodes):
        by_layer[layers.get(task_id, 0)].append(task_id)

    positions: dict[int, tuple[float, float]] = {}
    for layer in sorted(by_layer):
        for row, task_id in enumerate(by_layer[layer]):
            positions[task_id] = (
                float(layer) * horizontal_gap,
                float(row) * vertical_gap,
            )
    return WorkflowLayoutResult(positions=positions, cyclic_task_ids=cyclic)


class WorkflowService:
    """Build workflow snapshots and coordinate canvas-only persistence."""

    def __init__(
        self,
        task_service: TaskService,
        dependency_service: TaskDependencyService,
        repository: WorkflowRepository,
    ):
        self._tasks = task_service
        self._dependencies = dependency_service
        self._repository = repository

    def load_snapshot(self) -> WorkflowSnapshot:
        """Read tasks, metadata, dependencies and positions in bounded queries."""
        tasks = self._tasks.list_tasks(source=TaskSource.ALL)
        task_ids = tuple(
            int(task.id) for task in tasks if task.id is not None
        )
        taxonomy = self._tasks.taxonomy
        category_map = (
            taxonomy.category_map("task", task_ids)
            if taxonomy is not None and task_ids else {}
        )
        tag_map = (
            taxonomy.tag_map("task", task_ids)
            if taxonomy is not None and task_ids else {}
        )
        goal_map = self._tasks.get_linked_goals_for_tasks(task_ids)
        summaries = self._dependencies.get_summaries_for_tasks(task_ids)

        infos: list[WorkflowTaskInfo] = []
        for task in tasks:
            if task.id is None:
                continue
            tags = tuple(tag_map.get(task.id, ()))
            task.tag_ids = tuple(int(tag.id) for tag in tags)
            category = category_map.get(task.id)
            infos.append(
                WorkflowTaskInfo(
                    task=task,
                    category_name=(category.name if category else None),
                    tag_names=tuple(tag.name for tag in tags),
                    goals=tuple(goal_map.get(task.id, ())),
                    dependency_summary=summaries.get(task.id),
                )
            )

        edges = tuple(self._dependencies.list_all_edges())
        positions = {
            position.task_id: position
            for position in self._repository.list_positions()
        }
        valid_ids = set(task_ids)
        edges = tuple(
            edge for edge in edges
            if edge[0] in valid_ids and edge[1] in valid_ids
        )
        return WorkflowSnapshot(
            tasks=tuple(infos),
            edges=edges,
            positions=positions,
            view_state=self._repository.get_view_state(),
        )

    @staticmethod
    def canvas_task_ids(snapshot: WorkflowSnapshot) -> set[int]:
        """Tasks explicitly positioned or required by a real dependency edge."""
        available = {info.task_id for info in snapshot.tasks}
        result = set(snapshot.positions).intersection(available)
        for predecessor_id, successor_id in snapshot.edges:
            result.add(predecessor_id)
            result.add(successor_id)
        return result

    def ensure_canvas_positions(
        self, snapshot: WorkflowSnapshot
    ) -> WorkflowLayoutResult | None:
        """Persist deterministic positions for dependency nodes seen first time."""
        canvas_ids = self.canvas_task_ids(snapshot)
        missing = canvas_ids - set(snapshot.positions)
        if not missing:
            return None
        result = layered_layout(canvas_ids, snapshot.edges)
        now = self._tasks.current_time()
        new_positions = [
            WorkflowNodePosition(
                task_id=task_id,
                x=result.positions[task_id][0],
                y=result.positions[task_id][1],
                updated_at=now,
            )
            for task_id in sorted(missing)
        ]
        self._repository.save_positions(new_positions)
        return result

    def add_task_to_canvas(
        self, task_id: int, x: float = 0.0, y: float = 0.0
    ) -> WorkflowNodePosition:
        task = self._tasks.get_task(int(task_id))
        if task is None:
            raise TaskNotFoundError()
        position = WorkflowNodePosition(
            task_id=int(task_id),
            x=float(x),
            y=float(y),
            updated_at=self._tasks.current_time(),
        )
        self._repository.save_position(position)
        logger.info("工作流加入节点：任务 #%s", task_id)
        return position

    def remove_task_from_canvas(self, task_id: int) -> bool:
        task_id = int(task_id)
        if any(task_id in edge for edge in self._dependencies.list_all_edges()):
            raise WorkflowNodeInUseError()
        removed = self._repository.delete_position(task_id)
        if removed:
            logger.info("工作流移除节点：任务 #%s", task_id)
        return removed

    def save_position(
        self, task_id: int, x: float, y: float
    ) -> WorkflowNodePosition:
        if self._tasks.get_task(int(task_id)) is None:
            raise TaskNotFoundError()
        position = WorkflowNodePosition(
            task_id=int(task_id),
            x=float(x),
            y=float(y),
            updated_at=self._tasks.current_time(),
        )
        self._repository.save_position(position)
        logger.info("工作流保存节点位置：任务 #%s", task_id)
        return position

    def analyze_layout(
        self, snapshot: WorkflowSnapshot
    ) -> WorkflowLayoutResult:
        """Inspect layers and historical cycles without writing any data."""
        return layered_layout(self.canvas_task_ids(snapshot), snapshot.edges)

    def auto_layout(self, snapshot: WorkflowSnapshot) -> WorkflowLayoutResult:
        result = self.analyze_layout(snapshot)
        now = self._tasks.current_time()
        self._repository.save_positions(
            WorkflowNodePosition(
                task_id=task_id,
                x=position[0],
                y=position[1],
                updated_at=now,
            )
            for task_id, position in sorted(result.positions.items())
        )
        logger.info(
            "工作流自动整理：%s 个节点，%s 个异常环节点",
            len(result.positions),
            len(result.cyclic_task_ids),
        )
        return result

    def add_dependency(self, predecessor_id: int, successor_id: int) -> None:
        predecessor_id = int(predecessor_id)
        successor_id = int(successor_id)
        if predecessor_id == successor_id:
            raise WorkflowError("任务不能设置自己为前置任务。")
        if (predecessor_id, successor_id) in set(
            self._dependencies.list_all_edges()
        ):
            raise DuplicateDependencyError()
        if not self._dependencies.add_dependency(
            predecessor_id, successor_id
        ):
            # The repository rechecks in its transaction, so this also covers
            # a relation inserted between the optimistic read and the write.
            raise DuplicateDependencyError()

    def remove_dependency(
        self, predecessor_id: int, successor_id: int
    ) -> bool:
        return self._dependencies.remove_dependency(
            int(predecessor_id), int(successor_id)
        )

    def save_view_state(
        self, zoom: float, center_x: float, center_y: float
    ) -> WorkflowViewState:
        state = WorkflowViewState(
            zoom=max(0.4, min(2.0, float(zoom))),
            center_x=float(center_x),
            center_y=float(center_y),
            updated_at=self._tasks.current_time(),
        )
        self._repository.save_view_state(state)
        return state

