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
from app.database.migrations import get_current_version
from app.database.repositories.reminder_repository import ReminderRepository
from app.database.repositories.task_reflection_repository import (
    TaskReflectionRepository,
)
from app.services.backup_service import BackupService, RestoreService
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
        # v1.2 发布候选：未捕获异常写入日志（不含任务正文）
        default_hook = sys.excepthook

        def _log_unhandled(exc_type, exc, tb):
            logging.getLogger(LOGGER_NAME).critical(
                "未捕获异常", exc_info=(exc_type, exc, tb)
            )
            default_hook(exc_type, exc, tb)

        sys.excepthook = _log_unhandled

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
        settings_store = SettingsStore()
        backup_service = BackupService(db, settings_store)
        recurring_service = RecurringTaskService(
            RecurrenceRuleRepository(db), task_repository,
            backup_service=backup_service,
        )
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
        restore_service = RestoreService(db, settings_store, backup_service)
        schema_version = get_current_version(db)
        # 启动健康检查：目录已由 ensure_directories 创建；
        # 数据库完整性问题只提示、不阻止使用（用户可先备份再处理）
        if not db.quick_check():
            logger.error("数据库完整性检查未通过")
            QMessageBox.warning(
                None,
                "数据检查提示",
                "数据库完整性检查未通过。建议立即在设置页创建备份，\n"
                "并考虑从最近的正常备份恢复。",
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
            backup_service=backup_service,
            restore_service=restore_service,
            schema_version=schema_version,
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

    # v1.1：托盘可用时，隐藏最后一个窗口不再自动退出；
    # 真正退出统一走 closeEvent 的 force_quit 分支 / app.quit()。
    if window.tray_available:
        app.setQuitOnLastWindowClosed(False)
        logger.info("系统托盘可用，关闭窗口将最小化到托盘（若设置启用）")
    else:
        logger.info("系统托盘不可用，关闭窗口将直接退出")

    # v1.2：恢复上次窗口几何 / 最大化状态（越界自动纠正）
    window.restore_window_state()
    window.show()
    # 自动备份：距上次超过 24 小时才触发；失败绝不阻止启动。
    # 放在引导之前执行，不依赖任何用户交互。
    backup_path = backup_service.auto_backup_if_due()
    if backup_path is not None:
        logger.info("启动自动备份完成: %s", backup_path)
    # 首次启动引导（完成或跳过后不再自动弹出）
    if not settings_store.get_onboarding_completed():
        window.show_onboarding()
    # 窗口显示后执行一次启动提醒检查并开始运行期调度
    window.start_reminders()
    exit_code = app.exec()
    logger.info("Aure Schedule 退出，代码 %s", exit_code)
    db.close()
    return exit_code
