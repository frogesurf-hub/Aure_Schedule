"""提醒引擎的数据模型与纯逻辑（v0.8）。

提醒只基于截止安排（due_date / due_time），绝不使用计划安排。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time
from enum import Enum

# 截止当天固定提醒时段
DUE_DAY_SLOTS: tuple[str, ...] = ("09:00", "12:00", "16:00", "20:00", "23:00")

# 近期截止窗口：距截止 1～15 个自然日
DUE_SOON_MIN_DAYS = 1
DUE_SOON_MAX_DAYS = 15


class ReminderKind(str, Enum):
    """写入去重表的提醒类型（逾期启动摘要不入表，故不在此列）。"""

    STARTUP_DUE_TODAY = "startup_due_today"
    STARTUP_DUE_SOON = "startup_due_soon"
    NIGHTLY_DUE_SOON = "nightly_due_soon"
    DUE_DAY_SLOT = "due_day_slot"


class ReminderSeverity(str, Enum):
    OVERDUE = "overdue"
    TODAY = "today"
    SOON = "soon"


# v1.1.1：通知点击跳转——严重度 → 提醒中心分类（与 ReminderCategory 值一致）
REMINDER_SEVERITY_CATEGORY: dict[ReminderSeverity, str] = {
    ReminderSeverity.OVERDUE: "overdue",
    ReminderSeverity.TODAY: "today_due",
    ReminderSeverity.SOON: "upcoming",
}


def category_for_batch(batch: "ReminderBatch") -> str:
    """一条汇总通知点击后应进入的提醒中心分类；未知严重度回到全部关注。"""
    return REMINDER_SEVERITY_CATEGORY.get(batch.severity, "all")


def due_soon_label(days: int) -> str:
    """近期截止的天数标签：明天截止 / 距截止 N 天。"""
    return "明天截止" if days == 1 else f"距截止 {days} 天"


def due_time_label(due_time: time | None) -> str:
    return f"{due_time:%H:%M}" if due_time is not None else "全天"


@dataclass(frozen=True)
class ReminderItem:
    """一条提醒中的单个任务摘要。"""

    task_id: int
    title: str
    due_date: date
    due_time: time | None
    importance: int
    label: str
    is_recurrence: bool = False
    # v1.1.1：通知正文按规则聚合——未单独调整的周期实例带规则 id
    recurrence_rule_id: int | None = None
    is_standalone: bool = True

    def content_line(self) -> str:
        return f"• {self.title}（{self.label}）"


# 通知正文里规则聚合行的量词：按批次严重度选择
_SEVERITY_GROUP_WORDS: dict[ReminderSeverity, str] = {
    ReminderSeverity.OVERDUE: "逾期",
    ReminderSeverity.TODAY: "今天截止",
    ReminderSeverity.SOON: "近期截止",
}


@dataclass
class ReminderBatch:
    """一轮提醒的一条汇总通知（一类一条，正文最多 3 组）。

    v1.1.1：未单独调整的周期实例按规则聚合为一行“标题：逾期 N 次”，
    避免同一规则刷屏；total / 去重仍按真实实例数，不受聚合影响。
    """

    kind: ReminderKind
    severity: ReminderSeverity
    title: str
    items: list[ReminderItem] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.items)

    def display_lines(self) -> list[str]:
        """展示组：普通任务 / 单独调整实例逐条，规则实例聚合为一行。"""
        lines: list[str] = []
        rule_counts: dict[int, int] = {}
        rule_line_index: dict[int, int] = {}
        for item in self.items:
            rule_id = item.recurrence_rule_id
            if item.is_recurrence and rule_id is not None and not item.is_standalone:
                if rule_id in rule_line_index:
                    rule_counts[rule_id] += 1
                    continue
                rule_line_index[rule_id] = len(lines)
                rule_counts[rule_id] = 1
                lines.append(item.title)     # 占位，稍后带次数重写
            else:
                lines.append(item.content_line())
        word = _SEVERITY_GROUP_WORDS.get(self.severity, "待处理")
        for rule_id, index in rule_line_index.items():
            count = rule_counts[rule_id]
            title = lines[index]
            lines[index] = (
                f"• {title}：{word} {count} 次" if count > 1
                else f"• {title}（{word}）"
            )
        return lines

    def body(self, max_lines: int = 3) -> str:
        groups = self.display_lines()
        lines = groups[:max_lines]
        if len(groups) > max_lines:
            lines.append(f"另有 {len(groups) - max_lines} 个任务/周期规则")
        return "\n".join(lines)


@dataclass(frozen=True)
class AttentionItem:
    """首页“需要关注”区域的一条任务风险信息（与提醒开关无关）。"""

    task_id: int
    title: str
    severity: ReminderSeverity
    due_date: date
    due_time: time | None
    status_text: str
    detail: str
    is_recurrence: bool = False
    waiting: int = 0
