"""测试公共夹具：使用临时目录中的数据库，绝不触碰用户真实数据。"""
from __future__ import annotations

import pytest

from app.database.connection import Database
from app.database.migrations import apply_migrations
from app.database.repositories.task_repository import TaskRepository
from app.services.task_service import TaskService


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test_space_schedule.db")
    database.connect()
    apply_migrations(database)
    yield database
    database.close()


@pytest.fixture
def repository(db):
    return TaskRepository(db)


@pytest.fixture
def service(repository):
    return TaskService(repository)
