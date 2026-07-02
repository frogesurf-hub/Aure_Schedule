"""任务依赖关系模型与图算法。

“等待前置任务”是依赖派生的补充提示，不写入 tasks.status，
也不改变 completed > overdue > delayed > pending 的主状态优先级。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class TaskDependencySummary:
    """单个任务的依赖计数摘要（用于列表批量展示）。"""

    task_id: int
    predecessor_total: int = 0
    predecessor_pending: int = 0
    successor_total: int = 0

    @property
    def has_pending_predecessors(self) -> bool:
        return self.predecessor_pending > 0

    @property
    def has_dependencies(self) -> bool:
        return self.predecessor_total > 0 or self.successor_total > 0


def creates_cycle(
    edges: Iterable[tuple[int, int]],
    predecessor_id: int,
    successor_id: int,
) -> bool:
    """判断在现有边集（predecessor → successor）上新增一条边是否成环。

    等价判定：若 successor 沿后续方向已能到达 predecessor，则新增边闭环。
    完整遍历依赖链，可发现任意深度的间接循环。
    """
    if predecessor_id == successor_id:
        return True
    adjacency: dict[int, list[int]] = {}
    for pred, succ in edges:
        adjacency.setdefault(pred, []).append(succ)
    stack = [successor_id]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if node == predecessor_id:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(adjacency.get(node, ()))
    return False


def waiting_hint_text(pending_count: int) -> str:
    """详情与提示场景使用的完整等待文案。"""
    if pending_count <= 1:
        return "等待前置任务"
    return f"等待 {pending_count} 项前置任务"


def dependency_summary_text(
    summary: TaskDependencySummary, task_completed: bool
) -> str:
    """任务总览“依赖”列的紧凑文本。已完成任务不显示等待/就绪状态。"""
    if not summary.has_dependencies:
        return "无依赖"
    parts: list[str] = []
    if summary.predecessor_total:
        if task_completed:
            parts.append(f"前置 {summary.predecessor_total}")
        elif summary.predecessor_pending:
            parts.append(f"等待前置 {summary.predecessor_pending}")
        else:
            parts.append(f"前置 {summary.predecessor_total} · 已就绪")
    if summary.successor_total:
        parts.append(f"后续 {summary.successor_total}")
    return " / ".join(parts)
