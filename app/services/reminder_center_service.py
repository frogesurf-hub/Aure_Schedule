"""提醒中心服务（v1.1.1）：当前需要处理任务的实时分类视图。

只读聚合，不写任何表、不受提醒去重记录影响：
- 逾期判定复用 Task.is_overdue；
- 近期截止窗口复用 v0.8 的 DUE_SOON_MIN/MAX_DAYS（1~15 天）；
- 已完成任务与已跳过的周期实例（跳过即删除）天然不出现；
- 未单独调整的周期实例按 recurrence_rule_id 聚合为规则摘要，
  单独调整（override / 延期）的实例逐条列出；
- 可注入 clock，便于测试固定时间。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum

from app.models.recurrence import (
    RECURRENCE_STATUS_LABELS,
    recurrence_summary,
)
from app.models.reminder import DUE_SOON_MAX_DAYS, DUE_SOON_MIN_DAYS
from app.models.task import Task, TaskViewStatus
from app.services.task_service import TaskService

_MAX_TIME = time(23, 59, 59)


class ReminderCategory(str, Enum):
    """提醒中心分类；值与通知点击上下文一致。"""

    ALL = "all"
    OVERDUE = "overdue"
    TODAY_DUE = "today_due"
    TODAY_INCOMPLETE = "today_incomplete"
    UPCOMING = "upcoming"


REMINDER_CATEGORY_LABELS: dict[ReminderCategory, str] = {
    ReminderCategory.ALL: "全部关注",
    ReminderCategory.OVERDUE: "当前逾期",
    ReminderCategory.TODAY_DUE: "今日截止",
    ReminderCategory.TODAY_INCOMPLETE: "今日未完成",
    ReminderCategory.UPCOMING: "近期截止",
}

# “全部关注”去重优先级：高优先级在前，同一任务只归入首个命中的分类
CATEGORY_PRIORITY: tuple[ReminderCategory, ...] = (
    ReminderCategory.OVERDUE,
    ReminderCategory.TODAY_DUE,
    ReminderCategory.TODAY_INCOMPLETE,
    ReminderCategory.UPCOMING,
)


def normalize_category(value) -> ReminderCategory:
    """把通知上下文 / 字符串安全归一为分类；无法识别时回到全部关注。"""
    if isinstance(value, ReminderCategory):
        return value
    try:
        return ReminderCategory(str(value))
    except (ValueError, TypeError):
        return ReminderCategory.ALL


def is_standalone_instance(task: Task) -> bool:
    """周期实例是否“单独调整”（不进入规则聚合，逐条显示）。

    只用稳定业务字段判断：override 标记或有延期记录；绝不按标题分组。
    """
    return bool(task.is_recurrence_override or task.delay_count > 0)


@dataclass(frozen=True)
class RuleSummary:
    """一条周期规则在提醒中心的聚合摘要卡。"""

    rule_id: int
    title: str
    recurrence_text: str            # 每日 / 每周：… / 每月 …
    status_label: str               # 正在进行 / 已暂停 / 已归档
    instance_count: int             # 当前分类涉及的未修改实例数
    earliest_date: date | None      # 当前分类最早发生 / 截止日期
    overdue_count: int              # 该规则全景计数（跨分类）
    today_due_count: int
    today_incomplete_count: int
    upcoming_count: int
    max_overdue_days: int = 0
    goal_titles: tuple[str, ...] = ()
    instances: tuple[Task, ...] = ()   # 当前分类聚合的实例（展示/测试用）


@dataclass(frozen=True)
class CategorySection:
    """一个分类下的展示数据：普通任务 / 规则摘要卡 / 单独调整实例。"""

    regular: tuple[Task, ...] = ()
    rule_summaries: tuple[RuleSummary, ...] = ()
    overridden: tuple[Task, ...] = ()

    @property
    def rule_count(self) -> int:
        return len(self.rule_summaries)

    @property
    def instance_count(self) -> int:
        """周期实例真实总数（聚合内 + 单独调整）。"""
        return sum(
            summary.instance_count for summary in self.rule_summaries
        ) + len(self.overridden)

    @property
    def total(self) -> int:
        """任务级总数（统计口径仍按真实实例数）。"""
        return len(self.regular) + self.instance_count


@dataclass(frozen=True)
class ReminderCenterSnapshot:
    """一次实时快照：各分类的分区任务与统计。"""

    generated_at: datetime
    sections: dict[ReminderCategory, CategorySection]

    def section(self, category: ReminderCategory) -> CategorySection:
        return self.sections.get(category, CategorySection())

    def count(self, category: ReminderCategory) -> int:
        return self.section(category).total


class ReminderCenterService:
    def __init__(
        self,
        task_service: TaskService,
        recurring_service=None,
        clock: Callable[[], datetime] | None = None,
    ):
        self._tasks = task_service
        self._recurring = recurring_service
        self._clock = clock or task_service.current_time

    def _now(self, now: datetime | None) -> datetime:
        return now if now is not None else self._clock()

    # ---------- 分类判定（复用现有语义，不重新发明） ----------

    @staticmethod
    def is_today_due(task: Task, now: datetime) -> bool:
        """今日截止：due_date = 今天且尚未逾期（有 due_time 则未过点）。"""
        return not task.is_overdue(now) and task.due_date == now.date()

    @staticmethod
    def is_today_incomplete(task: Task, now: datetime) -> bool:
        """今日未完成：今天计划执行但尚未完成，排除逾期与今日截止。

        周期实例被 override 挪走计划日期时以当前 planned_date 为准，
        不因 occurrence_date 是今天而重复出现。
        """
        if task.is_overdue(now) or task.due_date == now.date():
            return False
        today = now.date()
        if task.is_recurrence_instance:
            if task.planned_date is not None:
                return task.planned_date == today
            return task.recurrence_occurrence_date == today
        return task.planned_date == today

    @staticmethod
    def is_upcoming(task: Task, now: datetime) -> bool:
        """近期截止：距截止 1~15 天，不含今天、不含逾期，只看截止安排。"""
        if task.is_overdue(now) or task.due_date == now.date():
            return False
        days = (task.due_date - now.date()).days
        return DUE_SOON_MIN_DAYS <= days <= DUE_SOON_MAX_DAYS

    def _category_of(self, task: Task, now: datetime) -> ReminderCategory | None:
        if task.is_overdue(now):
            return ReminderCategory.OVERDUE
        if self.is_today_due(task, now):
            return ReminderCategory.TODAY_DUE
        if self.is_today_incomplete(task, now):
            return ReminderCategory.TODAY_INCOMPLETE
        if self.is_upcoming(task, now):
            return ReminderCategory.UPCOMING
        return None

    # ---------- 快照 ----------

    def snapshot(self, now: datetime | None = None) -> ReminderCenterSnapshot:
        now = self._now(now)
        pending = self._tasks.list_tasks(
            status=TaskViewStatus.INCOMPLETE, now=now
        )

        # 分类过滤（单分类视图按各自定义，不跨类排重）
        by_category: dict[ReminderCategory, list[Task]] = {
            ReminderCategory.OVERDUE: [
                t for t in pending if t.is_overdue(now)
            ],
            ReminderCategory.TODAY_DUE: [
                t for t in pending if self.is_today_due(t, now)
            ],
            ReminderCategory.TODAY_INCOMPLETE: [
                t for t in pending if self.is_today_incomplete(t, now)
            ],
            ReminderCategory.UPCOMING: [
                t for t in pending if self.is_upcoming(t, now)
            ],
        }
        by_category[ReminderCategory.OVERDUE].sort(
            key=lambda t: (t.deadline(), -t.importance, t.id)
        )
        by_category[ReminderCategory.TODAY_DUE].sort(key=lambda t: (
            t.due_time is None, t.due_time or _MAX_TIME, -t.importance, t.id
        ))
        by_category[ReminderCategory.TODAY_INCOMPLETE].sort(key=lambda t: (
            t.planned_time is None, t.planned_time or _MAX_TIME,
            -t.importance, t.id,
        ))
        by_category[ReminderCategory.UPCOMING].sort(
            key=lambda t: (t.due_date, -t.importance, t.id)
        )

        # 全部关注：按优先级去重，同一任务只出现一次
        seen: set[int] = set()
        merged: list[Task] = []
        for category in CATEGORY_PRIORITY:
            for task in by_category[category]:
                if task.id not in seen:
                    seen.add(task.id)
                    merged.append(task)

        # 规则全景计数（跨分类，摘要卡展示用）——一次遍历，无 N+1
        panorama: dict[int, dict[ReminderCategory, int]] = {}
        for task in merged:
            if not task.is_recurrence_instance or is_standalone_instance(task):
                continue
            category = self._category_of(task, now)
            if category is None:
                continue
            counts = panorama.setdefault(task.recurrence_rule_id, {})
            counts[category] = counts.get(category, 0) + 1

        rule_info = self._load_rule_info(panorama.keys())

        sections = {
            category: self._build_section(
                tasks, panorama, rule_info, now
            )
            for category, tasks in by_category.items()
        }
        sections[ReminderCategory.ALL] = self._build_section(
            merged, panorama, rule_info, now
        )
        return ReminderCenterSnapshot(generated_at=now, sections=sections)

    def _load_rule_info(self, rule_ids) -> dict[int, dict]:
        """批量取规则元信息与关联目标；无周期服务时安全降级。"""
        rule_ids = [rid for rid in rule_ids if rid is not None]
        if not rule_ids or self._recurring is None:
            return {}
        info: dict[int, dict] = {}
        rules = {
            rule.id: rule
            for rule in self._recurring.list_rules(include_archived=True)
        }
        goals = self._recurring.goals_for_rules(rule_ids)
        for rule_id in rule_ids:
            rule = rules.get(rule_id)
            if rule is None:
                continue
            info[rule_id] = {
                "title": rule.title,
                "recurrence_text": recurrence_summary(rule),
                "status_label": RECURRENCE_STATUS_LABELS[rule.status],
                "goal_titles": tuple(
                    goal.title for goal in goals.get(rule_id, [])
                ),
            }
        return info

    def _build_section(
        self, tasks, panorama, rule_info, now: datetime
    ) -> CategorySection:
        regular: list[Task] = []
        overridden: list[Task] = []
        grouped: dict[int, list[Task]] = {}
        for task in tasks:
            if not task.is_recurrence_instance:
                regular.append(task)
            elif is_standalone_instance(task):
                overridden.append(task)
            else:
                grouped.setdefault(task.recurrence_rule_id, []).append(task)

        summaries: list[RuleSummary] = []
        for rule_id, instances in grouped.items():
            counts = panorama.get(rule_id, {})
            info = rule_info.get(rule_id, {})
            first = instances[0]
            earliest = min(
                (t.recurrence_occurrence_date or t.due_date)
                for t in instances
            )
            max_overdue = max(
                (
                    (now.date() - t.due_date).days
                    for t in instances if t.is_overdue(now)
                ),
                default=0,
            )
            summaries.append(RuleSummary(
                rule_id=rule_id,
                title=info.get("title", first.title),
                recurrence_text=info.get("recurrence_text", "周期"),
                status_label=info.get("status_label", ""),
                instance_count=len(instances),
                earliest_date=earliest,
                overdue_count=counts.get(ReminderCategory.OVERDUE, 0),
                today_due_count=counts.get(ReminderCategory.TODAY_DUE, 0),
                today_incomplete_count=counts.get(
                    ReminderCategory.TODAY_INCOMPLETE, 0
                ),
                upcoming_count=counts.get(ReminderCategory.UPCOMING, 0),
                max_overdue_days=max_overdue,
                goal_titles=info.get("goal_titles", ()),
                instances=tuple(instances),
            ))
        summaries.sort(key=lambda s: (s.earliest_date or date.max, s.rule_id))
        return CategorySection(
            regular=tuple(regular),
            rule_summaries=tuple(summaries),
            overridden=tuple(overridden),
        )
