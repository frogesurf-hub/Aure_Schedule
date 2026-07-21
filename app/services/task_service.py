"""任务服务层：校验、派生状态、延期和逾期事件协调。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from app.database.repositories.task_repository import TaskRepository
from app.database.repositories.task_goal_link_repository import (
    TaskGoalLinkRepository,
)
from app.models.goal import Goal
from app.models.task import (
    IMPORTANCE_DEFAULT,
    IMPORTANCE_MAX,
    IMPORTANCE_MIN,
    Task,
    TaskDelayHistory,
    TaskOverdueEvent,
    TaskSortKey,
    TaskSource,
    TaskStatus,
    TaskViewStatus,
)
from app.services.taxonomy_service import TaxonomyError, TaxonomyService
from app.utils.logger import get_logger

logger = get_logger("services.task_service")
UPCOMING_DAYS = 7
_UNSET = object()


class TaskServiceError(Exception):
    """服务层错误基类，message 可直接展示给用户。"""


class TaskValidationError(TaskServiceError):
    """输入或业务规则校验失败。"""


class TaskNotFoundError(TaskServiceError):
    def __init__(self, message: str = "任务不存在，可能已被删除。"):
        super().__init__(message)


class PlanLateConfirmationError(TaskValidationError):
    """拖动计划日期晚于截止日期，需要用户确认后才能执行。"""

    def __init__(self, message: str = "计划日期晚于截止日期，需要确认。"):
        super().__init__(message)


@dataclass(frozen=True)
class PlanMovePreview:
    """日历拖动改计划日期的预检查结果。"""

    task_id: int
    target_date: date
    current_planned_date: date | None
    due_date: date
    is_noop: bool                 # 目标日期与当前计划日期相同
    requires_late_confirm: bool   # 目标日期晚于截止日期，需确认


@dataclass(frozen=True)
class BulkDeletePreview:
    """批量删除的确认统计（v1.0.1）。"""

    total: int
    regular_count: int            # 普通任务
    recurring_count: int          # 周期实例（删除 = 跳过本次）
    completed_count: int
    pending_count: int
    overdue_count: int
    goal_linked_count: int
    dependency_count: int
    deletable_ids: tuple[int, ...]
    missing_ids: tuple[int, ...]  # 不存在 / 已被删除的 ID


@dataclass
class BulkDeleteResult:
    """批量删除执行结果。"""

    requested: int
    deleted: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    missing_ids: tuple[int, ...] = ()


@dataclass
class DashboardSummary:
    today: date
    today_pending: int
    today_completed: int
    overdue: list[Task] = field(default_factory=list)
    upcoming: list[Task] = field(default_factory=list)
    generated_at: datetime | None = None

    @property
    def today_total(self) -> int:
        return self.today_pending + self.today_completed

    @property
    def progress_percent(self) -> int | None:
        if self.today_total == 0:
            return None
        return round(self.today_completed * 100 / self.today_total)


@dataclass
class DayPlan:
    """某一天的日历数据：计划任务与当天截止任务。

    同时计划且当天截止的任务只进入 planned，不在 due 中重复。
    两个列表均已按各自区块规则排序（有时间在前、时间升序、
    无时间按重要程度降序、id 稳定排序）。
    """

    day: date
    planned: list[Task] = field(default_factory=list)
    due: list[Task] = field(default_factory=list)

    @property
    def all_tasks(self) -> list[Task]:
        return self.planned + self.due

    @property
    def total(self) -> int:
        return len(self.planned) + len(self.due)


def calendar_cell_entries(
    plan: DayPlan, now: datetime, limit: int = 2
) -> tuple[list[Task], int]:
    """月视图日期格的摘要条目：按优先级排序，返回前 limit 条与剩余数。

    优先级：当前逾期 / 当天截止且未完成 > 5 星未完成计划 >
    有计划时间的未完成计划 > 其他未完成计划 > 已完成（降噪）。
    同一优先级内保持仓储排序（稳定）。
    """

    def rank(task: Task) -> int:
        if task.is_completed:
            return 4
        if task.is_overdue(now) or task.due_date == plan.day:
            return 0
        if task.importance == 5 and task.planned_date == plan.day:
            return 1
        if task.planned_date == plan.day and task.planned_time is not None:
            return 2
        return 3

    ordered = sorted(plan.all_tasks, key=rank)
    return ordered[:limit], max(0, len(ordered) - limit)


def _system_now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _normalize_title(value) -> str:
    cleaned = str(value).strip() if value is not None else ""
    if not cleaned:
        raise TaskValidationError("任务标题不能为空。")
    return cleaned


def _normalize_description(value) -> str:
    return str(value).strip() if value is not None else ""


def _normalize_due_date(value) -> date:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise TaskValidationError("截止日期不能为空。")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise TaskValidationError(
                "截止日期无效，请使用 YYYY-MM-DD 格式。"
            ) from None
    raise TaskValidationError("截止日期无效，请使用 YYYY-MM-DD 格式。")


def _normalize_due_time(value) -> time | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if isinstance(value, str):
        try:
            parsed = time.fromisoformat(value.strip())
        except ValueError:
            raise TaskValidationError(
                "截止时间无效，请使用 HH:MM 格式。"
            ) from None
        return parsed.replace(second=0, microsecond=0)
    raise TaskValidationError("截止时间无效，请使用 HH:MM 格式。")


def _normalize_planned_date(value) -> date | None:
    """计划日期可为空；非法格式拒绝保存。"""
    if value is None or (isinstance(value, str) and not value.strip()):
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
                "计划日期无效，请使用 YYYY-MM-DD 格式。"
            ) from None
    raise TaskValidationError("计划日期无效，请使用 YYYY-MM-DD 格式。")


def _normalize_planned_time(value) -> time | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if isinstance(value, str):
        try:
            parsed = time.fromisoformat(value.strip())
        except ValueError:
            raise TaskValidationError(
                "计划时间无效，请使用 HH:MM 格式。"
            ) from None
        return parsed.replace(second=0, microsecond=0)
    raise TaskValidationError("计划时间无效，请使用 HH:MM 格式。")


def _normalize_plan(planned_date, planned_time) -> tuple[date | None, time | None]:
    """计划安排整体校验：计划时间不允许脱离计划日期单独存在。"""
    plan_date = _normalize_planned_date(planned_date)
    plan_time = _normalize_planned_time(planned_time)
    if plan_time is not None and plan_date is None:
        raise TaskValidationError("请先设置计划日期，再设置计划时间。")
    return plan_date, plan_time


def _normalize_importance(value) -> int:
    if value is None:
        return IMPORTANCE_DEFAULT
    if isinstance(value, bool):
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。") from None
    if not IMPORTANCE_MIN <= number <= IMPORTANCE_MAX:
        raise TaskValidationError("重要程度必须是 1 到 5 的整数。")
    return number


def _normalize_view_filter(value) -> TaskViewStatus | TaskStatus | None:
    if value is None or value == TaskViewStatus.ALL or value == "all":
        return None
    if isinstance(value, TaskStatus):
        return value
    if isinstance(value, TaskViewStatus):
        return value
    if value == TaskStatus.PENDING.value:
        return TaskStatus.PENDING
    if value == TaskStatus.COMPLETED.value:
        return TaskStatus.COMPLETED
    try:
        return TaskViewStatus(value)
    except (TypeError, ValueError):
        raise ValueError(f"非法的任务状态筛选: {value!r}") from None


class TaskService:
    def __init__(
        self,
        repository: TaskRepository,
        clock: Callable[[], datetime] | None = None,
        link_repository: TaskGoalLinkRepository | None = None,
        taxonomy_service: TaxonomyService | None = None,
    ):
        self._repo = repository
        self._clock = clock or _system_now
        self._link_repo = link_repository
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

    def _hydrate_goal_tags(self, goals: list[Goal]) -> list[Goal]:
        if self._taxonomy is None or not goals:
            return goals
        tag_map = self._taxonomy.tag_map(
            "goal", [goal.id for goal in goals if goal.id is not None]
        )
        for goal in goals:
            goal.tag_ids = tuple(tag.id for tag in tag_map.get(goal.id, ()))
        return goals

    def _hydrate_goal_map(
        self, goal_map: dict[int, list[Goal]]
    ) -> dict[int, list[Goal]]:
        unique: dict[int, Goal] = {}
        for goals in goal_map.values():
            for goal in goals:
                if goal.id is not None:
                    unique[goal.id] = goal
        self._hydrate_goal_tags(list(unique.values()))
        return goal_map

    def _now(self, supplied: datetime | None = None) -> datetime:
        value = supplied if supplied is not None else self._clock()
        return value.replace(microsecond=0)

    def current_time(self) -> datetime:
        """为 UI 提供与服务层同源的当前时间。"""
        return self._now()

    def _normalize_goal_ids(self, goal_ids, preserve_none: bool = False):
        if goal_ids is None and preserve_none:
            return None
        values = () if goal_ids is None else goal_ids
        if self._link_repo is None:
            values = tuple(values)
            if values:
                raise TaskValidationError("任务关联服务尚未配置。")
            return values
        try:
            return self._link_repo.normalize_goal_ids(values)
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None

    # ---------- 增删改 ----------

    def create_task(
        self,
        title,
        due_date,
        description=None,
        due_time=None,
        importance=None,
        now: datetime | None = None,
        goal_ids=(),
        predecessor_ids=None,
        planned_date=None,
        planned_time=None,
        category_id=None,
        tag_ids=(),
    ) -> Task:
        current = self._now(now)
        plan_date, plan_time = _normalize_plan(planned_date, planned_time)
        category, tags = self._normalize_taxonomy(category_id, tag_ids)
        task = Task(
            id=None,
            title=_normalize_title(title),
            description=_normalize_description(description),
            due_date=_normalize_due_date(due_date),
            due_time=_normalize_due_time(due_time),
            importance=_normalize_importance(importance),
            status=TaskStatus.PENDING,
            created_at=current,
            updated_at=current,
            completed_at=None,
            planned_date=plan_date,
            planned_time=plan_time,
            category_id=category,
            tag_ids=tags,
        )
        try:
            task = self._repo.insert(
                task,
                self._normalize_goal_ids(goal_ids),
                predecessor_ids=predecessor_ids,
                tag_ids=tags,
            )
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None
        logger.info("创建任务 #%s: %s", task.id, task.title)
        return task

    def update_task(
        self,
        task_id: int,
        title,
        due_date,
        description=None,
        due_time=None,
        importance=None,
        now: datetime | None = None,
        goal_ids=None,
        predecessor_ids=None,
        planned_date=None,
        planned_time=None,
        category_id=_UNSET,
        tag_ids=None,
    ) -> Task:
        task = self._must_get(task_id)
        plan_date, plan_time = _normalize_plan(planned_date, planned_time)
        category, tags = self._normalize_taxonomy(
            category_id, tag_ids, preserve_category=True
        )
        task.title = _normalize_title(title)
        task.description = _normalize_description(description)
        task.due_date = _normalize_due_date(due_date)
        task.due_time = _normalize_due_time(due_time)
        task.importance = _normalize_importance(importance)
        # 计划日期清空时计划时间随之清空（_normalize_plan 已保证）
        task.planned_date = plan_date
        task.planned_time = plan_time
        if category is not _UNSET:
            task.category_id = category
        # 单独编辑周期实例 = 只改本次，并标记 override，
        # 之后规则编辑不得重建该实例（不反向改动规则本身）
        if task.is_recurrence_instance:
            task.is_recurrence_override = True
        task.updated_at = self._now(now)
        try:
            self._repo.update(
                task,
                self._normalize_goal_ids(goal_ids, preserve_none=True),
                predecessor_ids=predecessor_ids,
                tag_ids=tags,
            )
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None
        logger.info("更新任务 #%s: %s", task.id, task.title)
        return task

    def delete_task(self, task_id: int) -> None:
        if not self._repo.delete(task_id):
            raise TaskNotFoundError()
        logger.info("删除任务 #%s", task_id)

    # ---------- 状态与延期 ----------

    def complete_task(
        self, task_id: int, now: datetime | None = None
    ) -> Task:
        task = self._must_get(task_id)
        if task.status is TaskStatus.COMPLETED:
            return task
        current = self._now(now)
        was_overdue = task.is_overdue(current)
        task.status = TaskStatus.COMPLETED
        task.completed_at = current
        task.updated_at = current
        self._repo.complete(task, current, was_overdue)
        logger.info("任务 #%s 标记完成", task.id)
        return task

    def reopen_task(
        self, task_id: int, now: datetime | None = None
    ) -> Task:
        task = self._must_get(task_id)
        if task.status is TaskStatus.PENDING:
            return task
        task.status = TaskStatus.PENDING
        task.completed_at = None
        task.updated_at = self._now(now)
        self._repo.update(task)
        logger.info("任务 #%s 恢复为未完成", task.id)
        return task

    def postpone_task(
        self,
        task_id: int,
        new_due_date,
        now: datetime | None = None,
    ) -> Task:
        task = self._must_get(task_id)
        if task.is_completed:
            raise TaskValidationError("已完成任务不能延期。")
        new_date = _normalize_due_date(new_due_date)
        if new_date <= task.due_date:
            raise TaskValidationError("新截止日期必须晚于当前截止日期。")

        current = self._now(now)
        old_date, old_time = task.due_date, task.due_time
        was_overdue = task.is_overdue(current)
        if task.delay_count == 0:
            # original_due_time 允许为 NULL；delay_count 区分“原本无时间”与未初始化。
            task.original_due_date = old_date
            task.original_due_time = old_time
        task.due_date = new_date
        task.delay_count += 1
        # 延期的周期实例标记 override，防止规则编辑覆盖延期结果
        if task.is_recurrence_instance:
            task.is_recurrence_override = True
        task.updated_at = current
        self._repo.postpone(task, old_date, old_time, current, was_overdue)
        logger.info(
            "任务 #%s 延期：%s -> %s（第 %s 次）",
            task.id,
            old_date,
            new_date,
            task.delay_count,
        )
        return task

    # ---------- 查询与逾期协调 ----------

    def get_task(self, task_id: int) -> Task | None:
        return self._repo.get(task_id)

    def get_delay_history(self, task_id: int) -> list[TaskDelayHistory]:
        self._must_get(task_id)
        return self._repo.list_delay_history(task_id)

    def list_linkable_goals(self) -> list[Goal]:
        """返回全部目标，包括已完成和已归档目标。"""
        if self._link_repo is None:
            return []
        return self._hydrate_goal_tags(self._link_repo.list_all_goals())

    def get_linked_goals(self, task_id: int) -> list[Goal]:
        self._must_get(task_id)
        if self._link_repo is None:
            return []
        return self._hydrate_goal_tags(self._link_repo.list_goals_for_task(task_id))

    def get_linked_goals_for_tasks(
        self, task_ids
    ) -> dict[int, list[Goal]]:
        ids = tuple(int(task_id) for task_id in task_ids)
        if self._link_repo is None:
            return {task_id: [] for task_id in ids}
        return self._hydrate_goal_map(self._link_repo.list_goals_for_tasks(ids))

    def replace_task_goals(self, task_id: int, goal_ids) -> None:
        task = self._must_get(task_id)
        if self._link_repo is None:
            raise TaskServiceError("任务关联服务尚未配置。")
        try:
            self._link_repo.replace_for_task(
                task_id, self._normalize_goal_ids(goal_ids)
            )
        except ValueError as exc:
            raise TaskValidationError(str(exc)) from None
        # 单独修改周期实例的目标关联同样视为 override
        if task.is_recurrence_instance and not task.is_recurrence_override:
            task.is_recurrence_override = True
            task.updated_at = self._now()
            self._repo.update(task)

    def get_overdue_events(
        self, task_id: int | None = None
    ) -> list[TaskOverdueEvent]:
        if task_id is not None:
            self._must_get(task_id)
        return self._repo.list_overdue_events(task_id)

    def reconcile_overdue_events(
        self, now: datetime | None = None
    ) -> int:
        """为当前逾期任务补齐事件；唯一索引保证重复刷新不重复插入。"""
        current = self._now(now)
        created_or_existing = 0
        for task in self._repo.list_tasks(status=TaskStatus.PENDING):
            if task.is_overdue(current):
                self._repo.ensure_overdue_event(task, current)
                created_or_existing += 1
        return created_or_existing

    @staticmethod
    def _filter_by_source(tasks, source: "TaskSource", today: date) -> list[Task]:
        """按“任务来源”过滤（不改数据，仅展示）。

        - REGULAR：仅普通任务（非周期实例）；
        - RECURRING_ALL：全部周期实例；
        - RECURRING_PENDING：未完成且发生日期<=今天的周期实例
          （覆盖今天应做、逾期、延期、等待前置；不含未来与已完成）；
        - ALL：不过滤。
        """
        source = TaskSource(source)
        if source is TaskSource.ALL:
            return list(tasks)
        if source is TaskSource.REGULAR:
            return [t for t in tasks if not t.is_recurrence_instance]
        if source is TaskSource.RECURRING_ALL:
            return [t for t in tasks if t.is_recurrence_instance]
        return [
            t for t in tasks
            if t.is_recurrence_instance
            and not t.is_completed
            and t.recurrence_occurrence_date is not None
            and t.recurrence_occurrence_date <= today
        ]

    def _filter_by_taxonomy(
        self,
        tasks: list[Task],
        keyword=None,
        category_filter=None,
        tag_ids=(),
    ) -> list[Task]:
        query = str(keyword).strip().casefold() if keyword is not None else ""
        category = _UNSET
        selected_tags: tuple[int, ...] = ()

        try:
            if category_filter not in (None, ""):
                if category_filter in (0, "0"):
                    category = None
                elif self._taxonomy is None:
                    raise TaskValidationError("分类标签服务尚未配置。")
                else:
                    category = self._taxonomy.normalize_category_id(
                        category_filter
                    )
            if tag_ids:
                if self._taxonomy is None:
                    raise TaskValidationError("分类标签服务尚未配置。")
                selected_tags = self._taxonomy.normalize_tag_ids(tag_ids)
        except TaxonomyError as exc:
            raise TaskValidationError(str(exc)) from None

        category_map = {}
        tag_map = {}
        if self._taxonomy is not None and tasks:
            ids = [task.id for task in tasks if task.id is not None]
            category_map = self._taxonomy.category_map("task", ids)
            tag_map = self._taxonomy.tag_map("task", ids)
            for task in tasks:
                task.tag_ids = tuple(
                    tag.id for tag in tag_map.get(task.id, ())
                )

        filtered: list[Task] = []
        selected_tag_set = set(selected_tags)
        for task in tasks:
            if category is not _UNSET and task.category_id != category:
                continue
            if selected_tag_set and not selected_tag_set.intersection(
                task.tag_ids
            ):
                continue
            if query:
                category_obj = category_map.get(task.id)
                names = [task.title, task.description]
                if category_obj is not None:
                    names.append(category_obj.name)
                names.extend(tag.name for tag in tag_map.get(task.id, ()))
                if not any(query in str(name).casefold() for name in names):
                    continue
            filtered.append(task)
        return filtered

    def list_tasks(
        self,
        status: TaskStatus | TaskViewStatus | str | None = None,
        sort: TaskSortKey | str = TaskSortKey.DUE_DATE,
        descending: bool | None = None,
        now: datetime | None = None,
        source: "TaskSource | str | None" = None,
        keyword=None,
        category_filter=None,
        tag_ids=(),
    ) -> list[Task]:
        current = self._now(now)
        self.reconcile_overdue_events(current)
        selected = _normalize_view_filter(status)

        if selected in (TaskStatus.PENDING, TaskViewStatus.INCOMPLETE):
            tasks = self._repo.list_tasks(
                status=TaskStatus.PENDING, sort=sort, descending=descending
            )
        elif selected in (TaskStatus.COMPLETED, TaskViewStatus.COMPLETED):
            tasks = self._repo.list_tasks(
                status=TaskStatus.COMPLETED, sort=sort, descending=descending
            )
        else:
            tasks = self._repo.list_tasks(sort=sort, descending=descending)
            if selected is TaskViewStatus.DELAYED:
                tasks = [
                    task for task in tasks
                    if task.view_status(current) is TaskViewStatus.DELAYED
                ]
            elif selected is TaskViewStatus.OVERDUE:
                tasks = [
                    task for task in tasks
                    if task.view_status(current) is TaskViewStatus.OVERDUE
                ]

        if source is not None:
            tasks = self._filter_by_source(tasks, source, current.date())
        return self._filter_by_taxonomy(
            tasks, keyword, category_filter, tag_ids
        )

    # ---------- v0.5 日历计划 ----------

    @staticmethod
    def plan_schedule_warning(
        planned_date, planned_time, due_date, due_time
    ) -> str | None:
        """计划安排晚于截止安排时返回轻量警告文案，否则 None。

        只提示、不阻止保存，也绝不自动修改任何日期。
        """
        plan_date, plan_time = _normalize_plan(planned_date, planned_time)
        if plan_date is None:
            return None
        deadline = _normalize_due_date(due_date)
        deadline_time = _normalize_due_time(due_time)
        if plan_date > deadline:
            return "计划日期晚于截止日期，请确认安排是否合理。"
        if (
            plan_date == deadline
            and plan_time is not None
            and deadline_time is not None
            and plan_time > deadline_time
        ):
            return "计划时间晚于截止时间，请确认安排是否合理。"
        return None

    def get_calendar_days(
        self, start: date, end: date, now: datetime | None = None
    ) -> dict[date, DayPlan]:
        """日历范围聚合：按天返回计划任务与当天截止任务。

        同时计划且当天截止的任务只进入 planned 桶；
        逾期判定仍完全基于截止安排。
        """
        current = self._now(now)
        self.reconcile_overdue_events(current)
        days: dict[date, DayPlan] = {}

        def bucket(day: date) -> DayPlan:
            plan = days.get(day)
            if plan is None:
                plan = DayPlan(day=day)
                days[day] = plan
            return plan

        for task in self._repo.list_planned_between(start, end):
            bucket(task.planned_date).planned.append(task)
        for task in self._repo.list_due_between(start, end):
            if task.planned_date == task.due_date:
                continue  # 已在同一天的计划任务中，不重复
            bucket(task.due_date).due.append(task)
        return days

    def get_day_plan(
        self, day: date, now: datetime | None = None
    ) -> DayPlan:
        """单日计划面板数据；当天无任务时返回空 DayPlan。"""
        return self.get_calendar_days(day, day, now).get(
            day, DayPlan(day=day)
        )

    # ---------- v0.7 日历拖动改计划日期 ----------

    def _validate_plan_move(self, task_id: int, target_date):
        """拖动改计划日期的公共校验；返回 (task, target)。"""
        task = self._must_get(task_id)
        if task.is_completed:
            raise TaskValidationError("已完成任务不能在日历中拖动改期。")
        if task.planned_date is None:
            raise TaskValidationError(
                "只有已安排计划日期的任务才能在日历中拖动。"
            )
        target = _normalize_planned_date(target_date)
        if target is None:
            raise TaskValidationError("目标日期无效。")
        return task, target

    def preview_plan_date_move(
        self, task_id: int, target_date
    ) -> PlanMovePreview:
        """拖动前预检查：是否 no-op、是否需要“晚于截止”确认。

        计划安排只按日期比较：目标日期 == 截止日期不触发确认。
        """
        task, target = self._validate_plan_move(task_id, target_date)
        is_noop = target == task.planned_date
        requires_late = (not is_noop) and target > task.due_date
        return PlanMovePreview(
            task_id=task.id,
            target_date=target,
            current_planned_date=task.planned_date,
            due_date=task.due_date,
            is_noop=is_noop,
            requires_late_confirm=requires_late,
        )

    def move_task_plan_date(
        self,
        task_id: int,
        target_date,
        confirmed_late: bool = False,
        now: datetime | None = None,
    ) -> Task:
        """只修改 planned_date（保留计划时间、截止、状态、目标、依赖等）。

        - 目标日期与当前计划日期相同：no-op，不写库、不改 updated_at；
        - 目标日期晚于截止且未确认：抛 PlanLateConfirmationError；
        - 周期实例：额外置 is_recurrence_override=1（同一事务），
          rule_id 与 occurrence_date 不变，绝不新建 / 删除实例。
        """
        task, target = self._validate_plan_move(task_id, target_date)
        if target == task.planned_date:
            return task  # no-op：不触发任何写入
        if target > task.due_date and not confirmed_late:
            raise PlanLateConfirmationError()
        current = self._now(now)
        # 周期实例被单独改期即视为覆盖；普通任务保持原 override 值（False）
        is_override = task.is_recurrence_override or task.is_recurrence_instance
        self._repo.update_plan_date(task.id, target, is_override, current)
        logger.info(
            "拖动改计划日期 #%s：%s -> %s%s",
            task.id, task.planned_date, target,
            "（周期实例 override）" if task.is_recurrence_instance else "",
        )
        return self._repo.get(task.id)

    # ---------- v1.0.1 批量删除 ----------

    @staticmethod
    def _dedupe_task_ids(task_ids) -> list[int]:
        ids: list[int] = []
        for raw in task_ids:
            try:
                task_id = int(raw)
            except (TypeError, ValueError):
                raise TaskValidationError("任务 ID 无效。") from None
            if task_id not in ids:
                ids.append(task_id)
        return ids

    def preview_bulk_delete(
        self,
        task_ids,
        dependency_service=None,
        now: datetime | None = None,
    ) -> BulkDeletePreview:
        """批量删除前的确认统计；重复 ID 去重、不存在 ID 单独报告。"""
        current = self._now(now)
        ids = self._dedupe_task_ids(task_ids)
        tasks: list[Task] = []
        missing: list[int] = []
        for task_id in ids:
            task = self._repo.get(task_id)
            if task is None:
                missing.append(task_id)
            else:
                tasks.append(task)
        existing_ids = [task.id for task in tasks]
        goal_map = self.get_linked_goals_for_tasks(existing_ids)
        dependency_map = (
            dependency_service.get_summaries_for_tasks(existing_ids)
            if dependency_service is not None else {}
        )
        completed = sum(1 for t in tasks if t.is_completed)
        return BulkDeletePreview(
            total=len(tasks),
            regular_count=sum(
                1 for t in tasks if not t.is_recurrence_instance
            ),
            recurring_count=sum(
                1 for t in tasks if t.is_recurrence_instance
            ),
            completed_count=completed,
            pending_count=len(tasks) - completed,
            overdue_count=sum(1 for t in tasks if t.is_overdue(current)),
            goal_linked_count=sum(
                1 for t in tasks if goal_map.get(t.id)
            ),
            dependency_count=sum(
                1 for t in tasks
                if t.id in dependency_map
                and dependency_map[t.id].has_dependencies
            ),
            deletable_ids=tuple(existing_ids),
            missing_ids=tuple(missing),
        )

    def bulk_delete_tasks(
        self, task_ids, recurring_service=None
    ) -> BulkDeleteResult:
        """批量删除：逐个复用既有删除语义，返回成功 / 失败统计。

        - 普通任务走 delete_task（外键级联清理依赖、目标关联、
          提醒与复盘记录，绝不删除目标本体或其他任务）；
        - 周期实例走 skip_occurrence（写例外后删除，规则本体与
          其他日期实例不受影响，之后不会重新生成）；
        - 不存在的 ID 忽略并报告；单个失败不中断其余任务。
        """
        ids = self._dedupe_task_ids(task_ids)
        result = BulkDeleteResult(requested=len(ids))
        missing: list[int] = []
        for task_id in ids:
            task = self._repo.get(task_id)
            if task is None:
                missing.append(task_id)
                continue
            try:
                if task.is_recurrence_instance:
                    if recurring_service is None:
                        raise TaskValidationError(
                            "周期实例需要周期任务服务处理，未能删除。"
                        )
                    # 周期实例删除 = 跳过本次（不删规则、不影响其他日期）
                    recurring_service.skip_occurrence(task)
                else:
                    self.delete_task(task_id)
                result.deleted += 1
            except Exception as exc:  # 单个失败不中断其余任务
                result.failed += 1
                result.errors.append(f"「{task.title}」：{exc}")
                logger.warning("批量删除任务 #%s 失败：%s", task_id, exc)
        result.missing_ids = tuple(missing)
        logger.info(
            "批量删除完成：请求 %s，成功 %s，失败 %s，不存在 %s",
            result.requested, result.deleted, result.failed, len(missing),
        )
        return result

    def get_dashboard_summary(
        self, now: datetime | None = None
    ) -> DashboardSummary:
        current = self._now(now)
        today = current.date()
        self.reconcile_overdue_events(current)
        pending = self._repo.list_tasks(status=TaskStatus.PENDING)
        overdue = [task for task in pending if task.is_overdue(current)]
        upcoming = [
            task for task in self._repo.list_pending_between(
                today + timedelta(days=1),
                today + timedelta(days=UPCOMING_DAYS),
            )
            if not task.is_overdue(current)
        ]
        return DashboardSummary(
            today=today,
            today_pending=self._repo.count_due_on(today, TaskStatus.PENDING),
            today_completed=self._repo.count_due_on(today, TaskStatus.COMPLETED),
            overdue=overdue,
            upcoming=upcoming,
            generated_at=current,
        )

    def _must_get(self, task_id: int) -> Task:
        task = self._repo.get(task_id)
        if task is None:
            raise TaskNotFoundError()
        return task