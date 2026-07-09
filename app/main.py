"""应用装配与启动逻辑。

run.py 只调用这里的 main()；本模块负责初始化目录、日志、
数据库、迁移和服务，再创建主窗口。
"""
from __future__ import annotations

import logging
import sys
from datetime import timedelta

from PySide6.QtWidgets import QApplication, QMessageBox

from app.config.paths import ensure_directories, get_database_path
from app.config.settings import SettingsStore
from app.database.connection import Database
from app.database.migrations import apply_migrations
from app.database.repositories.goal_repository import GoalRepository
from app.database.repositories.task_dependency_repository import (
    TaskDependencyRepository,
)
from app.database.repositories.task_repository import TaskRepository
from app.database.repositories.task_goal_link_repository import (
    TaskGoalLinkRepository,
)
from app.database.repositories.recurrence_repository import (
    RecurrenceRuleRepository,
)
from app.database.repositories.reminder_repository import ReminderRepository
from app.database.repositories.task_reflection_repository import (
    TaskReflectionRepository,
)
from app.database.repositories.weekly_review_repository import (
    WeeklyReviewRepository,
)
from app.services.goal_service import GoalService
from app.services.reflection_service import ReflectionService
from app.services.weekly_review_service import WeeklyReviewService
from app.services.recurring_task_service import (
    GENERATION_HORIZON_DAYS,
    RecurringTaskService,
)
from app.services.reminder_service import ReminderService
from app.services.task_dependency_service import TaskDependencyService
from app.services.task_service import TaskService
from app.ui.main_window import MainWindow
from app.ui.scaling import UiScaleManager
from app.utils.logger import LOGGER_NAME, get_logger, setup_logging


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Aure_Schedule")
    app.setApplicationDisplayName("Aure Schedule")

    db: Database | None = None
    try:
        ensure_directories()
        setup_logging()
        logger = get_logger("main")
        logger.info("Aure Schedule 启动")

        # 读取用户缩放设置并按当前倍率应用全局主题
        scale_manager = UiScaleManager(SettingsStore(), app)
        scale_manager.apply()
        logger.info("UI 缩放 %s%%", scale_manager.percent)

        db = Database(get_database_path())
        db.connect()
        apply_migrations(db)
        link_repository = TaskGoalLinkRepository(db)
        dependency_repository = TaskDependencyRepository(db)
        task_repository = TaskRepository(
            db, link_repository, dependency_repository
        )
        service = TaskService(
            task_repository, link_repository=link_repository
        )
        goal_service = GoalService(
            GoalRepository(db), link_repository=link_repository
        )
        dependency_service = TaskDependencyService(
            dependency_repository, task_repository
        )
        recurring_service = RecurringTaskService(
            RecurrenceRuleRepository(db), task_repository
        )
        settings_store = SettingsStore()
        reminder_service = ReminderService(
            service, ReminderRepository(db),
            dependency_service=dependency_service,
        )
        recurrence_repository = RecurrenceRuleRepository(db)
        reflection_repository = TaskReflectionRepository(db)
        weekly_review_service = WeeklyReviewService(
            service,
            task_repository,
            recurrence_repository=recurrence_repository,
            review_repository=WeeklyReviewRepository(db),
            reflection_repository=reflection_repository,
        )
        reflection_service = ReflectionService(
            service, task_repository, reflection_repository
        )
        service.reconcile_overdue_events()
        # 启动时为 active 周期规则幂等补充今天起 30 天的实例
        today = service.current_time().date()
        recurring_service.ensure_instances_for_range(
            today, today + timedelta(days=GENERATION_HORIZON_DAYS)
        )
        window = MainWindow(
            service, goal_service, dependency_service, scale_manager,
            recurring_service=recurring_service,
            reminder_service=reminder_service,
            settings_store=settings_store,
            weekly_review_service=weekly_review_service,
            reflection_service=reflection_service,
        )
    except Exception:
        logging.getLogger(LOGGER_NAME).exception("初始化失败")
        QMessageBox.critical(
            None,
            "启动失败",
            "程序初始化失败，请查看日志目录中的日志文件。\n"
            r"日志位置：%APPDATA%\Aure_Schedule\logs",
        )
        if db is not None:
            db.close()
        return 1

    window.show()
    # 窗口显示后执行一次启动提醒检查并开始运行期调度
    window.start_reminders()
    exit_code = app.exec()
    logger.info("Aure Schedule 退出，代码 %s", exit_code)
    db.close()
    return exit_code
