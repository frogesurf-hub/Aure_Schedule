"""任务仓储测试：CRUD、状态筛选、排序方向与持久化。"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.database.connection import Database
from app.database.migrations import apply_migrations
from app.database.repositories.task_repository import TaskRepository
from app.models.task import TaskSortKey, TaskStatus
from app.services.task_service import TaskService


def test_insert_and_get_roundtrip(service):
    created = service.create_task(
        "写周报",
        due_date=date(2026, 7, 10),
        description="整理本周进展",
        due_time="18:30",
        importance=4,
    )
    fetched = service.get_task(created.id)
    assert fetched is not None
    assert fetched.title == "写周报"
    assert fetched.description == "整理本周进展"
    assert fetched.due_date == date(2026, 7, 10)
    assert fetched.due_time.strftime("%H:%M") == "18:30"
    assert fetched.importance == 4
    assert fetched.status is TaskStatus.PENDING
    assert fetched.completed_at is None


def test_delete(service):
    task = service.create_task("临时任务", due_date=date.today())
    service.delete_task(task.id)
    assert service.get_task(task.id) is None


def test_list_sorting(service):
    today = date.today()
    service.create_task("后天", due_date=today + timedelta(days=2), importance=2)
    service.create_task("明天", due_date=today + timedelta(days=1), importance=5)
    service.create_task("今天", due_date=today, importance=3)

    by_due = service.list_tasks(sort=TaskSortKey.DUE_DATE)
    assert [t.title for t in by_due] == ["今天", "明天", "后天"]

    by_importance = service.list_tasks(sort=TaskSortKey.IMPORTANCE)
    assert [t.importance for t in by_importance] == [5, 3, 2]

    by_created = service.list_tasks(sort=TaskSortKey.CREATED_AT)
    assert by_created[0].title == "今天"  # 最后创建的排最前


def test_due_time_sorts_before_no_time_same_day(service):
    today = date.today()
    no_time = service.create_task("无时间", due_date=today)
    with_time = service.create_task("有时间", due_date=today, due_time="09:00")
    tasks = service.list_tasks(sort=TaskSortKey.DUE_DATE)
    assert [t.id for t in tasks] == [with_time.id, no_time.id]


def test_status_filter(service):
    kept = service.create_task("未完成任务", due_date=date.today())
    done = service.create_task("要完成的任务", due_date=date.today())
    service.complete_task(done.id)

    pending = service.list_tasks(status=TaskStatus.PENDING)
    completed = service.list_tasks(status=TaskStatus.COMPLETED)
    assert [t.id for t in pending] == [kept.id]
    assert [t.id for t in completed] == [done.id]


# ---------- 状态筛选：枚举 / 字符串 / 非法值 ----------

def test_repository_status_filter_accepts_enum_and_string(service, repository):
    pending = service.create_task("待办", due_date=date.today())
    done = service.create_task("完成", due_date=date.today())
    service.complete_task(done.id)

    assert {t.id for t in repository.list_tasks()} == {pending.id, done.id}
    # 枚举与合法字符串（UI 控件传出的形式）必须等价
    assert [t.id for t in repository.list_tasks(status=TaskStatus.PENDING)] == [
        pending.id
    ]
    assert [t.id for t in repository.list_tasks(status="pending")] == [
        pending.id
    ]
    assert [
        t.id for t in repository.list_tasks(status=TaskStatus.COMPLETED)
    ] == [done.id]
    assert [t.id for t in repository.list_tasks(status="completed")] == [
        done.id
    ]


def test_repository_invalid_status_raises_not_silently_all(service, repository):
    service.create_task("任务一", due_date=date.today())
    service.create_task("任务二", due_date=date.today())
    with pytest.raises(ValueError):
        repository.list_tasks(status="archived")
    with pytest.raises(ValueError):
        repository.list_tasks(status="全部")


def test_repository_invalid_sort_raises(repository):
    with pytest.raises(ValueError):
        repository.list_tasks(sort="magic_field")


# ---------- 排序方向 ----------

def test_due_date_sort_directions(service):
    today = date.today()
    earlier = service.create_task("今天有时间", due_date=today, due_time="10:00")
    later_timed = service.create_task(
        "明天有时间", due_date=today + timedelta(days=1), due_time="09:00"
    )
    later_no_time = service.create_task(
        "明天无时间", due_date=today + timedelta(days=1)
    )

    ascending = service.list_tasks(sort=TaskSortKey.DUE_DATE, descending=False)
    assert [t.id for t in ascending] == [
        earlier.id, later_timed.id, later_no_time.id
    ]

    descending = service.list_tasks(sort=TaskSortKey.DUE_DATE, descending=True)
    assert [t.id for t in descending] == [
        later_no_time.id, later_timed.id, earlier.id
    ]


def test_importance_sort_directions(service):
    today = date.today()
    low = service.create_task("低", due_date=today, importance=1)
    high = service.create_task("高", due_date=today, importance=5)
    mid = service.create_task("中", due_date=today, importance=3)

    ascending = service.list_tasks(
        sort=TaskSortKey.IMPORTANCE, descending=False
    )
    assert [t.importance for t in ascending] == [1, 3, 5]

    descending = service.list_tasks(
        sort=TaskSortKey.IMPORTANCE, descending=True
    )
    assert [t.importance for t in descending] == [5, 3, 1]
    assert descending[0].id == high.id
    assert ascending[0].id == low.id
    assert mid.id in {t.id for t in ascending}


def test_created_at_sort_directions(service):
    today = date.today()
    first = service.create_task("先创建", due_date=today)
    second = service.create_task("后创建", due_date=today)
    third = service.create_task("最后创建", due_date=today)

    ascending = service.list_tasks(
        sort=TaskSortKey.CREATED_AT, descending=False
    )
    assert [t.id for t in ascending] == [first.id, second.id, third.id]

    descending = service.list_tasks(
        sort=TaskSortKey.CREATED_AT, descending=True
    )
    assert [t.id for t in descending] == [third.id, second.id, first.id]


def test_default_directions_match_v01_behavior(service):
    """不传方向时：截止日期升序，重要程度降序，创建时间降序。"""
    today = date.today()
    a = service.create_task("甲", due_date=today + timedelta(days=1), importance=1)
    b = service.create_task("乙", due_date=today, importance=5)

    by_due = service.list_tasks(sort=TaskSortKey.DUE_DATE)
    assert [t.id for t in by_due] == [b.id, a.id]
    by_imp = service.list_tasks(sort=TaskSortKey.IMPORTANCE)
    assert [t.id for t in by_imp] == [b.id, a.id]
    by_created = service.list_tasks(sort=TaskSortKey.CREATED_AT)
    assert [t.id for t in by_created] == [b.id, a.id]


def test_sort_direction_combined_with_status_filter(service):
    today = date.today()
    p_low = service.create_task("待办低", due_date=today, importance=1)
    p_high = service.create_task("待办高", due_date=today, importance=4)
    c_low = service.create_task("完成低", due_date=today, importance=2)
    c_high = service.create_task("完成高", due_date=today, importance=5)
    service.complete_task(c_low.id)
    service.complete_task(c_high.id)

    pending_desc = service.list_tasks(
        status=TaskStatus.PENDING,
        sort=TaskSortKey.IMPORTANCE,
        descending=True,
    )
    assert [t.id for t in pending_desc] == [p_high.id, p_low.id]

    completed_asc = service.list_tasks(
        status="completed", sort=TaskSortKey.IMPORTANCE, descending=False
    )
    assert [t.id for t in completed_asc] == [c_low.id, c_high.id]


def test_data_persists_across_reconnect(tmp_path):
    db_path = tmp_path / "persist.db"

    first = Database(db_path)
    first.connect()
    apply_migrations(first)
    service = TaskService(TaskRepository(first))
    task = service.create_task("跨会话任务", due_date=date(2026, 8, 1))
    first.close()

    second = Database(db_path)
    second.connect()
    apply_migrations(second)
    service2 = TaskService(TaskRepository(second))
    reloaded = service2.get_task(task.id)
    assert reloaded is not None
    assert reloaded.title == "跨会话任务"
    second.close()
