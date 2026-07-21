"""测试公共夹具：使用临时目录中的数据库，绝不触碰用户真实数据。"""
from __future__ import annotations

import pytest

from app.database.connection import Database
from app.database.migrations import apply_migrations
from app.database.repositories.goal_repository import GoalRepository
from app.database.repositories.recurrence_repository import (
    RecurrenceRuleRepository,
)
from app.database.repositories.task_dependency_repository import (
    TaskDependencyRepository,
)
from app.database.repositories.reminder_repository import ReminderRepository
from app.database.repositories.task_reflection_repository import (
    TaskReflectionRepository,
)
from app.database.repositories.task_repository import TaskRepository
from app.database.repositories.taxonomy_repository import TaxonomyRepository
from app.database.repositories.task_goal_link_repository import TaskGoalLinkRepository
from app.database.repositories.weekly_review_repository import (
    WeeklyReviewRepository,
)
from app.services.goal_service import GoalService
from app.services.recurring_task_service import RecurringTaskService
from app.services.reminder_service import ReminderService
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import TaskService
from app.services.taxonomy_service import TaxonomyService


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test_aure_schedule.db")
    database.connect()
    apply_migrations(database)
    yield database
    database.close()


@pytest.fixture
def link_repository(db):
    return TaskGoalLinkRepository(db)


@pytest.fixture
def taxonomy_repository(db):
    return TaxonomyRepository(db)


@pytest.fixture
def taxonomy_service(taxonomy_repository):
    return TaxonomyService(taxonomy_repository)


@pytest.fixture
def dependency_repository(db):
    return TaskDependencyRepository(db)


@pytest.fixture
def repository(
    db, link_repository, dependency_repository, taxonomy_repository
):
    return TaskRepository(
        db, link_repository, dependency_repository, taxonomy_repository
    )


@pytest.fixture
def service(repository, link_repository, taxonomy_service):
    return TaskService(
        repository,
        link_repository=link_repository,
        taxonomy_service=taxonomy_service,
    )


@pytest.fixture
def dependency_service(dependency_repository, repository):
    return TaskDependencyService(dependency_repository, repository)


@pytest.fixture
def rule_repository(db, taxonomy_repository):
    return RecurrenceRuleRepository(db, taxonomy_repository)


@pytest.fixture
def recurring_service(rule_repository, repository, taxonomy_service):
    return RecurringTaskService(
        rule_repository, repository,
        taxonomy_service=taxonomy_service,
    )


@pytest.fixture
def reminder_repository(db):
    return ReminderRepository(db)


@pytest.fixture
def review_repository(db):
    return WeeklyReviewRepository(db)


@pytest.fixture
def reflection_repository(db):
    return TaskReflectionRepository(db)


@pytest.fixture
def goal_repository(db, taxonomy_repository):
    return GoalRepository(db, taxonomy_repository)


@pytest.fixture
def goal_service(goal_repository, link_repository, taxonomy_service):
    return GoalService(
        goal_repository,
        link_repository=link_repository,
        taxonomy_service=taxonomy_service,
    )
