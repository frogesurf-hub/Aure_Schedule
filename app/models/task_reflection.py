"""任务复盘记录模型（v0.9）。

复盘只是文字记录：不改任务状态、不自动延期 / 完成 / 归档任务，
也不影响提醒去重。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum


class ReflectionType(str, Enum):
    OVERDUE = "overdue"
    POSTPONED = "postponed"
    SKIPPED = "skipped"
    UNFINISHED = "unfinished"
    MANUAL = "manual"


REFLECTION_TYPE_LABELS: dict[ReflectionType, str] = {
    ReflectionType.OVERDUE: "逾期复盘",
    ReflectionType.POSTPONED: "延期原因",
    ReflectionType.SKIPPED: "跳过复盘",
    ReflectionType.UNFINISHED: "未完成复盘",
    ReflectionType.MANUAL: "主动复盘",
}


@dataclass
class TaskReflection:
    id: int | None
    task_id: int
    reflection_type: ReflectionType
    week_start: date | None = None
    week_end: date | None = None
    reason_text: str = ""
    lesson_text: str = ""
    next_action_text: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def has_content(self) -> bool:
        return bool(
            self.reason_text.strip()
            or self.lesson_text.strip()
            or self.next_action_text.strip()
        )


def format_reflection_lines(reflections: list["TaskReflection"]) -> str:
    """复盘历史的只读文本（任务详情与忏悔页共用）。"""
    if not reflections:
        return "暂无复盘记录。"
    blocks: list[str] = []
    for item in reflections:
        stamp = (
            item.created_at.strftime("%Y-%m-%d %H:%M")
            if item.created_at else ""
        )
        lines = [f"[{REFLECTION_TYPE_LABELS[item.reflection_type]}] {stamp}"]
        if item.reason_text:
            lines.append(f"原因：{item.reason_text}")
        if item.lesson_text:
            lines.append(f"教训：{item.lesson_text}")
        if item.next_action_text:
            lines.append(f"下一步：{item.next_action_text}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
