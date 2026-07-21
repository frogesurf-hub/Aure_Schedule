"""周期任务服务：规则 CRUD、生命周期、实例幂等生成与“跳过本次”。

核心原则（v0.6）：
- 规则（模板）→ 生成实例；实例的完成 / 延期 / 编辑绝不反向改动规则；
- 生成幂等：已存在实例（唯一索引 + 查询双保险）与 skip 例外绝不重复生成；
- 只向前生成：无论 start_date 多早，都只从“今天”起生成，不补历史欠账。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from app.database.repositories.recurrence_repository import (
    RecurrenceRuleRepository,
)
from app.database.repositories.task_repository import TaskRepository
from app.models.goal import Goal
from app.models.recurrence import (
    RECURRENCE_TYPE_LABELS,
    RecurrenceRule,
    RecurrenceStatus,
    RecurrenceType,
    next_occurrence_on_or_after,
    occurrences_between,
    recurrence_summary,
)
from app.models.task import (
    IMPORTANCE_MAX,
    IMPORTANCE_MIN,
    Task,
    TaskStatus,
)
from app.services.backup_service import BackupError, BackupService
from app.services.task_service import TaskServiceError, TaskValidationError
from app.services.taxonomy_service import TaxonomyError, TaxonomyService
from app.utils.logger import get_logger

logger = get_logger("services.recurring_task_service")

GENERATION_HORIZON_DAYS = 30
_UNSET = object()


class RecurrenceRuleNotFoundError(TaskValidationError):
    def __init__(self, message: str = "周期规则不存在，可能已被删除。"):
        super().__init__(message)


class RecurringDeleteError(TaskServiceError):
    """永久删除在备份或数据库阶段失败。"""


@dataclass(frozen=True)
class RecurringDeletePreview:
    rule_id: int
    title: str
    recurrence_type: RecurrenceType
    status: RecurrenceStatus
    start_date: date
    end_date: date | None
    total_instances: int
    completed_instances: int
    incomplete_instances: int
    overdue_instances: int
    delayed_instances: int
    override_instances: int
    skip_exceptions: int
    linked_goals: int
    dependency_instances: int
    reflection_instances: int

    @property
    def instance_count(self) -> int:
        return self.total_instances

    @property
    def completed_count(self) -> int:
        return self.completed_instances

    @property
    def incomplete_count(self) -> int:
        return self.incomplete_instances

    @property
    def overdue_count(self) -> int:
        return self.overdue_instances

    @property
    def delayed_count(self) -> int:
        return self.delayed_instances

    @property
    def override_count(self) -> int:
        return self.override_instances

    @property
    def skip_count(self) -> int:
        return self.skip_exceptions

    @property
    def goal_count(self) -> int:
        return self.linked_goals

    @property
    def dependency_count(self) -> int:
        return self.dependency_instances

    @property
    def reflection_count(self) -> int:
        return self.reflection_instances


@dataclass(frozen=True)
class RecurringDeleteResult:
    rule_id: int
    deleted_instances: int
    backup_path: Path


def _system_now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _normalize_title(value) -> str:
    cleaned = str(value).strip() if value is not None else ""
    if not cleaned:
        raise TaskValidationError("周期任务标题不能为空。")
    return cleaned


def _normalize_date(value, label: str, required: bool) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise TaskValidationError(f"{label}不能为空。")
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise TaskValidationError(
                f"{label}无效，请使用 YYYY-MM-DD 格式。"
            ) from None
    raise TaskValidationError(f"{label}无效，请使用 YYYY-MM-DD 格式。")


def _normalize_time(value, label: str) -> time | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if isinstance(value, str):
        try:
            parsed = time.fromisoformat(value.strip())
        except ValueError:
            raise TaskValidationError(
                f"{label}无效，请使用 HH:MM 格式。"
            ) from None
        return parsed.replace(second=0, microsecond=0)
    raise TaskValidationError(f"{label}无效，请使用 HH:MM 格式。")


def _normalize_importance(value) -> int:
    if value is None:
        return 3
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。") from None
    if not IMPORTANCE_MIN <= number <= IMPORTANCE_MAX:
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。")
    return number


def _normalize_recurrence_fields(
    recurrence_type, weekly_days, monthly_day
) -> tuple[RecurrenceType, tuple[int, ...], int | None]:
    try:
        rtype = RecurrenceType(recurrence_type)
    except (TypeError, ValueError):
        raise TaskValidationError("重复方式只支持每日、每周、每月。") from None
    if rtype is RecurrenceType.WEEKLY:
        try:
            days = tuple(sorted({int(day) for day in (weekly_days or ())}))
        except (TypeError, ValueError):
            raise TaskValidationError("每周重复的星期选择无效。") from None
        if not days:
            raise TaskValidationError("每周重复至少选择一个星期。")
        if any(day < 0 or day > 6 for day in days):
            raise TaskValidationError("每周重复的星期选择无效。")
        return rtype, days, None
    if rtype is RecurrenceType.MONTHLY:
        try:
            day = int(monthly_day)
        except (TypeError, ValueError):
            raise TaskValidationError("每月重复日期必须是 1 到 31。") from None
        if not 1 <= day <= 31:
            raise TaskValidationError("每月重复日期必须是 1 到 31。")
        return rtype, (), day
    # daily 不依赖 weekly/monthly 字段
    return rtype, (), None


def _normalize_due_offset(value) -> int:
    if value is None:
        return 0
    try:
        offset = int(value)
    except (TypeError, ValueError):
        raise TaskValidationError("截止偏移天数必须是非负整数。") from None
    if offset < 0:
        raise TaskValidationError("截止偏移天数必须是非负整数。")
    return offset


class RecurringTaskService:
    def __init__(
        self,
        rule_repository: RecurrenceRuleRepository,
        task_repository: TaskRepository,
        clock: Callable[[], datetime] | None = None,
        backup_service: BackupService | None = None,
        taxonomy_service: TaxonomyService | None = None,
    ):
        self._rules = rule_repository
        self._tasks = task_repository
        self._clock = clock or _system_now
        self._backup = backup_service
        self._taxonomy = taxonomy_service

    @property
    def taxonomy(self) -> TaxonomyService | None:
        return self._taxonomy

    def _normalize_taxonomy(
        self, category_id, tag_ids, *, preserve_category: bool = False
    ):
        if self._taxonomy is None:
            category_supplied = category_id not in (_UNSET, None, 0, "0", "")
            if category_supplied or tag_ids:
                raise TaskValidationError("分类标签服务尚未配置。")
            category = _UNSET if preserve_category and category_id is _UNSET else None
            return category, None if tag_ids is None else ()
        try:
            category = (
                _UNSET
                if preserve_category and category_id is _UNSET
                else self._taxonomy.normalize_category_id(category_id)
            )
            tags = (
                None
                if tag_ids is None
                else self._taxonomy.normalize_tag_ids(tag_ids)
            )
            return category, tags
        except TaxonomyError as exc:
            raise TaskValidationError(str(exc)) from None

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = supplied if supplied is not None else self._clock()
        return value.replace(microsecond=0)

    def _must_get(self, rule_id: int) -> RecurrenceRule:
        rule = self._rules.get(rule_id)
        if rule is None:
            raise RecurrenceRuleNotFoundError()
        return rule

    # ---------- 规则 CRUD ----------

    def _build_rule_fields(
        self,
        title,
        recurrence_type,
        start_date,
        end_date,
        weekly_days,
        monthly_day,
        description,
        importance,
        planned_time,
        due_offset_days,
        due_time,
    ) -> dict:
        start = _normalize_date(start_date, "开始日期", required=True)
        end = _normalize_date(end_date, "结束日期", required=False)
        if end is not None and end < start:
            raise TaskValidationError("结束日期不能早于开始日期。")
        rtype, days, month_day = _normalize_recurrence_fields(
            recurrence_type, weekly_days, monthly_day
        )
        return dict(
            title=_normalize_title(title),
            description=(
                str(description).strip() if description is not None else ""
            ),
            importance=_normalize_importance(importance),
            recurrence_type=rtype,
            start_date=start,
            end_date=end,
            weekly_days=days,
            monthly_day=month_day,
            planned_time=_normalize_time(planned_time, "计划时间"),
            due_offset_days=_normalize_due_offset(due_offset_days),
            due_time=_normalize_time(due_time, "截止时间"),
        )

    def create_rule(
        self,
        title,
        recurrence_type,
        start_date,
        end_date=None,
        weekly_days=(),
        monthly_day=None,
        description=None,
        importance=None,
        planned_time=None,
        due_offset_days=0,
        due_time=None,
        goal_ids=(),
        now: datetime | None = None,
        category_id=None,
        tag_ids=(),
    ) -> RecurrenceRule:
        current = self._now(now)
        category, tags = self._normalize_taxonomy(category_id, tag_ids)
        fields = self._build_rule_fields(
            title, recurrence_type, start_date, end_date, weekly_days,
            monthly_day, description, importance, planned_time,
            due_offset_days, due_time,
        )
        rule = RecurrenceRule(
            id=None,
            status=RecurrenceStatus.ACTIVE,
            created_at=current,
            updated_at=current,
            **fields,
            category_id=category,
            tag_ids=tags,
        )
        rule = self._rules.insert(
            rule, goal_ids=goal_ids, tag_ids=tags
        )
        logger.info("创建周期规则 #%s: %s", rule.id, rule.title)
        # 新建后立即生成：从 max(今天, start_date) 到今天后 30 天
        self.ensure_instances_for_rule(rule, now=current)
        return rule

    def update_rule(
        self,
        rule_id: int,
        title,
        recurrence_type,
        start_date,
        end_date=None,
        weekly_days=(),
        monthly_day=None,
        description=None,
        importance=None,
        planned_time=None,
        due_offset_days=0,
        due_time=None,
        goal_ids=None,
        now: datetime | None = None,
        category_id=_UNSET,
        tag_ids=None,
    ) -> RecurrenceRule:
        """编辑规则并按安全规则重建未来实例。

        只重建：未完成、发生日期为今天及以后、未单独编辑（override=0）
        且没有延期历史的实例；已完成 / 已延期 / 已跳过 / 已单独编辑 /
        过去发生的实例保持不变。重建不写 skip 例外。
        """
        rule = self._must_get(rule_id)
        current = self._now(now)
        category, tags = self._normalize_taxonomy(
            category_id, tag_ids, preserve_category=True
        )
        fields = self._build_rule_fields(
            title, recurrence_type, start_date, end_date, weekly_days,
            monthly_day, description, importance, planned_time,
            due_offset_days, due_time,
        )
        for key, value in fields.items():
            setattr(rule, key, value)
        rule.updated_at = current
        if category is not _UNSET:
            rule.category_id = category
        self._rules.update(rule, goal_ids=goal_ids, tag_ids=tags)

        today = current.date()
        removed = 0
        for task in self._tasks.list_rebuildable_instances(rule_id, today):
            self._tasks.delete(task.id)
            removed += 1
        if rule.is_active:
            self.ensure_instances_for_rule(rule, now=current)
        logger.info(
            "更新周期规则 #%s，安全重建 %s 个未来实例", rule.id, removed
        )
        return rule

    def get_rule(self, rule_id: int) -> RecurrenceRule | None:
        return self._rules.get(rule_id)

    def list_rules(self, include_archived: bool = False):
        return self._rules.list_rules(include_archived=include_archived)

    # ---------- 生命周期 ----------

    def _set_status(
        self, rule_id: int, status: RecurrenceStatus, now: datetime | None
    ) -> RecurrenceRule:
        rule = self._must_get(rule_id)
        current = self._now(now)
        rule.status = status
        rule.updated_at = current
        rule.paused_at = current if status is RecurrenceStatus.PAUSED else None
        rule.archived_at = (
            current if status is RecurrenceStatus.ARCHIVED else None
        )
        self._rules.update(rule)
        logger.info("周期规则 #%s 状态 -> %s", rule.id, status.value)
        return rule

    def pause_rule(self, rule_id: int, now=None) -> RecurrenceRule:
        """暂停：停止生成未来实例；已生成实例全部保留、可正常操作。"""
        return self._set_status(rule_id, RecurrenceStatus.PAUSED, now)

    def resume_rule(self, rule_id: int, now=None) -> RecurrenceRule:
        """恢复：从今天起重新补充未来 30 天，不补造过去实例。"""
        rule = self._set_status(rule_id, RecurrenceStatus.ACTIVE, now)
        self.ensure_instances_for_rule(rule, now=self._now(now))
        return rule

    def archive_rule(self, rule_id: int, now=None) -> RecurrenceRule:
        """归档：停止生成；实例保留；可随时恢复。（不做物理删除）"""
        return self._set_status(rule_id, RecurrenceStatus.ARCHIVED, now)

    def restore_rule(self, rule_id: int, now=None) -> RecurrenceRule:
        """恢复归档为进行中，并从今天起补充未来 30 天。"""
        return self.resume_rule(rule_id, now=now)

    # ---------- 永久删除 ----------

    def preview_delete_rule(
        self, rule_id: int, now: datetime | None = None
    ) -> RecurringDeletePreview:
        """预览永久删除影响范围；只读，不改变任何数据。"""
        rule = self._must_get(rule_id)
        current = self._now(now)
        instances = self._tasks.list_by_rule(rule_id)
        completed = sum(task.is_completed for task in instances)
        related = self._rules.delete_preview_related_counts(rule_id)
        return RecurringDeletePreview(
            rule_id=rule.id,
            title=rule.title,
            recurrence_type=rule.recurrence_type,
            status=rule.status,
            start_date=rule.start_date,
            end_date=rule.end_date,
            total_instances=len(instances),
            completed_instances=completed,
            incomplete_instances=len(instances) - completed,
            overdue_instances=sum(
                task.is_overdue(current) for task in instances
            ),
            delayed_instances=sum(
                task.has_been_delayed for task in instances
            ),
            override_instances=sum(
                task.is_recurrence_override for task in instances
            ),
            **related,
        )

    def delete_rule_permanently(self, rule_id: int) -> RecurringDeleteResult:
        """先创建安全备份，再在单一数据库事务中永久删除规则及其实例。"""
        self._must_get(rule_id)
        if self._backup is None:
            raise RecurringDeleteError(
                "未配置安全备份服务，已阻止永久删除。"
            )
        try:
            backup_path = self._backup.create_backup(
                kind="pre_recurring_rule_delete"
            )
        except BackupError as exc:
            logger.warning(
                "周期规则 #%s 永久删除前备份失败；删除已阻止",
                rule_id,
            )
            raise RecurringDeleteError(
                f"创建安全备份失败，未删除任何数据：{exc}"
            ) from exc

        try:
            deleted = self._rules.delete_permanently(rule_id)
            if deleted is None:
                raise RecurrenceRuleNotFoundError()
        except Exception:
            logger.exception(
                "周期规则 #%s 永久删除失败；数据库已回滚，备份保留于 %s",
                rule_id,
                backup_path,
            )
            raise

        logger.info(
            "永久删除周期规则 #%s 及 %s 个实例；删除前备份: %s",
            rule_id,
            deleted,
            backup_path,
        )
        return RecurringDeleteResult(
            rule_id=rule_id,
            deleted_instances=deleted,
            backup_path=Path(backup_path),
        )

    # ---------- 实例生成（幂等） ----------

    def ensure_instances_for_range(
        self, start: date, end: date, now: datetime | None = None
    ) -> int:
        """为全部 active 规则补齐 [start, end] 内的实例；幂等。

        只生成今天及以后的日期：浏览过去月份不会补造历史欠账。
        返回本次新生成的实例数。
        """
        current = self._now(now)
        created = 0
        for rule in self._rules.list_active_rules():
            created += self._generate_for_rule(rule, start, end, current)
        return created

    def ensure_instances_for_rule(
        self, rule: RecurrenceRule, now: datetime | None = None
    ) -> int:
        """单条规则的默认生成窗口：今天 ～ 今天后 30 天。"""
        current = self._now(now)
        today = current.date()
        return self._generate_for_rule(
            rule, today, today + timedelta(days=GENERATION_HORIZON_DAYS),
            current,
        )

    def _generate_for_rule(
        self,
        rule: RecurrenceRule,
        start: date,
        end: date,
        now: datetime,
    ) -> int:
        if not rule.is_active:
            return 0
        today = now.date()
        lower = max(start, today)  # 只向前生成，绝不补历史
        if lower > end:
            return 0
        wanted = occurrences_between(rule, lower, end)
        if not wanted:
            return 0
        existing = self._tasks.existing_occurrence_dates(rule.id)
        skipped = self._rules.skipped_dates(rule.id)
        goal_ids = self._rules.list_goal_ids(rule.id)
        created = 0
        for occurrence in wanted:
            if occurrence in existing or occurrence in skipped:
                continue
            task = Task(
                id=None,
                title=rule.title,
                description=rule.description,
                due_date=occurrence + timedelta(days=rule.due_offset_days),
                due_time=rule.due_time,
                importance=rule.importance,
                status=TaskStatus.PENDING,
                created_at=now,
                updated_at=now,
                completed_at=None,
                planned_date=occurrence,
                planned_time=rule.planned_time,
                recurrence_rule_id=rule.id,
                recurrence_occurrence_date=occurrence,
                category_id=rule.category_id,
                tag_ids=rule.tag_ids,
            )
            # 复制规则当前的目标关联；不复制任何任务依赖
            self._tasks.insert(
                task, goal_ids=goal_ids, tag_ids=rule.tag_ids
            )
            created += 1
        if created:
            logger.info(
                "周期规则 #%s 生成 %s 个实例（%s ~ %s）",
                rule.id, created, lower, end,
            )
        return created

    # ---------- 跳过本次 ----------

    def skip_occurrence(self, task: Task, now: datetime | None = None) -> None:
        """删除周期实例 = 跳过本次：先登记例外，再删除任务。

        不影响规则与其他日期；之后任何刷新都不会重生成这一天。
        """
        if not task.is_recurrence_instance:
            raise TaskValidationError("该任务不是周期任务实例。")
        current = self._now(now)
        self._rules.add_skip_exception(
            task.recurrence_rule_id,
            task.recurrence_occurrence_date,
            current,
        )
        self._tasks.delete(task.id)
        logger.info(
            "跳过周期规则 #%s 的 %s 实例（任务 #%s）",
            task.recurrence_rule_id,
            task.recurrence_occurrence_date,
            task.id,
        )

    # ---------- 查询辅助 ----------

    def next_occurrence(
        self, rule: RecurrenceRule, today: date | None = None
    ) -> date | None:
        """下一次发生日期（今天起，排除已跳过日期）；无则 None。"""
        base = today if today is not None else self._now().date()
        if not rule.is_active and rule.status is RecurrenceStatus.ARCHIVED:
            return None
        return next_occurrence_on_or_after(
            rule, base, excluded=self._rules.skipped_dates(rule.id)
        )

    def instance_counts(self, rule_ids) -> dict[int, int]:
        return self._tasks.instance_counts(rule_ids)

    def list_instances(self, rule_id: int) -> list[Task]:
        return self._tasks.list_by_rule(rule_id)

    def goals_for_rules(self, rule_ids) -> dict[int, list[Goal]]:
        return self._rules.list_goals_for_rules(rule_ids)

    def list_goal_ids(self, rule_id: int) -> list[int]:
        return self._rules.list_goal_ids(rule_id)

    def type_labels_for_tasks(self, tasks) -> dict[int, str]:
        """任务 id → “每日/每周/每月”标签；非周期任务不在结果中。"""
        rule_ids = {
            task.recurrence_rule_id
            for task in tasks
            if task.recurrence_rule_id is not None
        }
        if not rule_ids:
            return {}
        rules = self._rules.get_rules_for_ids(rule_ids)
        labels: dict[int, str] = {}
        for task in tasks:
            rule = rules.get(task.recurrence_rule_id)
            if rule is not None:
                labels[task.id] = RECURRENCE_TYPE_LABELS[rule.recurrence_type]
        return labels

    def summary_for_rule(self, rule: RecurrenceRule) -> str:
        return recurrence_summary(rule)
