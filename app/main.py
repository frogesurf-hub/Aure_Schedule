"""应用装配与启动逻辑。

run.py 只调用这里的 main()；本模块负责初始化目录、日志、
数据库、迁移和服务，再创建主窗口。
"""
from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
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
from app.database.repositories.taxonomy_repository import TaxonomyRepository
from app.database.repositories.workflow_repository import WorkflowRepository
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
from app.services.taxonomy_service import TaxonomyService
from app.services.workflow_service import WorkflowService
from app.services.startup_service import (
    StartupServiceError,
    WindowsStartupService,
)
from app.ui.main_window import MainWindow
from app.ui.scaling import UiScaleManager
from app.utils.logger import LOGGER_NAME, get_logger, setup_logging
from app.utils.startup_diagnostics import (
    StartupDiagnosticLog,
    parse_startup_arguments,
)


def _safe_diagnostic_call(
    diagnostics: StartupDiagnosticLog | None,
    method_name: str,
    *args,
    **kwargs,
) -> bool:
    """Invoke the best-effort startup logger without affecting launch."""
    if diagnostics is None:
        return False
    try:
        callback = getattr(diagnostics, method_name)
        return bool(callback(*args, **kwargs))
    except Exception:
        return False


def _configure_window_presentation(app, window, *, startup_mode: bool) -> bool:
    """Show normally, or remain hidden when login startup has a tray.

    Returns True only when the window intentionally remains hidden in the
    tray. A missing tray always falls back to a visible window so the process
    cannot become an inaccessible background application.
    """
    tray_available = bool(window.tray_available)
    app.setQuitOnLastWindowClosed(not tray_available)
    window.restore_window_state()
    hidden_to_tray = bool(startup_mode and tray_available)
    if not hidden_to_tray:
        window.show()
    return hidden_to_tray


def _run_ui_lifecycle(
    app,
    window,
    settings_store,
    backup_service,
    logger,
    diagnostics: StartupDiagnosticLog | None,
    *,
    startup_mode: bool,
) -> int:
    """Present the UI, start background services, and enter Qt event loop."""
    hidden_to_tray = _configure_window_presentation(
        app, window, startup_mode=startup_mode
    )
    _safe_diagnostic_call(
        diagnostics,
        "write",
        "ui_ready",
        startup_mode=startup_mode,
        tray_available=bool(window.tray_available),
        window_visible=not hidden_to_tray,
        hidden_to_tray=hidden_to_tray,
        single_instance_exit=False,
    )

    backup_path = backup_service.auto_backup_if_due()
    if backup_path is not None:
        logger.info("启动自动备份完成: %s", backup_path)

    # Login startup must not steal focus with the first-run guide. Its
    # completion flag remains untouched for the next manual launch.
    if not startup_mode and not settings_store.get_onboarding_completed():
        window.show_onboarding()

    window.start_reminders()
    _safe_diagnostic_call(
        diagnostics,
        "write",
        "event_loop",
        state="enter",
        startup_mode=startup_mode,
        single_instance_exit=False,
    )
    exit_code = app.exec()
    _safe_diagnostic_call(
        diagnostics,
        "write",
        "event_loop",
        state="exit",
        exit_code=exit_code,
    )
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    original_arguments = list(sys.argv if argv is None else argv)
    qt_arguments, startup_mode = parse_startup_arguments(original_arguments)
    diagnostics: StartupDiagnosticLog | None = None
    try:
        diagnostics = StartupDiagnosticLog()
    except Exception:
        pass
    _safe_diagnostic_call(
        diagnostics,
        "write_launch",
        original_arguments,
        startup_mode=startup_mode,
    )

    try:
        app = QApplication(qt_arguments)
        app.setApplicationName("Aure_Schedule")
        app.setApplicationDisplayName("Aure Schedule")
    except Exception as exc:
        _safe_diagnostic_call(
            diagnostics, "write_exception", "qapplication_failed", exc
        )
        return 1

    db: Database | None = None
    logger = get_logger("main")
    try:
        ensure_directories()
        try:
            setup_logging()
        except Exception as exc:
            _safe_diagnostic_call(
                diagnostics, "write_exception", "logging_setup_failed", exc
            )
        logger.info(
            "Aure Schedule 启动%s",
            "（开机启动）" if startup_mode else "",
        )
        # v1.2 发布候选：未捕获异常写入日志（不含任务正文）
        default_hook = sys.excepthook

        def _log_unhandled(exc_type, exc, tb):
            _safe_diagnostic_call(
                diagnostics, "write_exception", "unhandled_exception", exc
            )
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
        taxonomy_repository = TaxonomyRepository(db)
        taxonomy_service = TaxonomyService(taxonomy_repository)
        link_repository = TaskGoalLinkRepository(db)
        dependency_repository = TaskDependencyRepository(db)
        task_repository = TaskRepository(
            db,
            link_repository,
            dependency_repository,
            taxonomy_repository,
        )
        service = TaskService(
            task_repository,
            link_repository=link_repository,
            taxonomy_service=taxonomy_service,
        )
        goal_service = GoalService(
            GoalRepository(db, taxonomy_repository),
            link_repository=link_repository,
            taxonomy_service=taxonomy_service,
        )
        dependency_service = TaskDependencyService(
            dependency_repository, task_repository
        )
        workflow_service = WorkflowService(
            service, dependency_service, WorkflowRepository(db)
        )
        settings_store = SettingsStore()
        try:
            startup_service = WindowsStartupService()
        except StartupServiceError as exc:
            logger.warning("Windows startup integration unavailable: %s", exc)
            startup_service = None

        backup_service = BackupService(db, settings_store)
        recurrence_repository = RecurrenceRuleRepository(
            db, taxonomy_repository
        )
        recurring_service = RecurringTaskService(
            recurrence_repository,
            task_repository,
            backup_service=backup_service,
            taxonomy_service=taxonomy_service,
        )
        reminder_service = ReminderService(
            service, ReminderRepository(db),
            dependency_service=dependency_service,
        )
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
            _safe_diagnostic_call(diagnostics, "write", "quick_check_failed")
            if not startup_mode:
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
            startup_service=startup_service,
            taxonomy_service=taxonomy_service,
            workflow_service=workflow_service,
        )
    except Exception as exc:
        _safe_diagnostic_call(
            diagnostics, "write_exception", "initialization_failed", exc
        )
        logging.getLogger(LOGGER_NAME).exception("初始化失败")
        if not startup_mode:
            QMessageBox.critical(
                None,
                "启动失败",
                "程序初始化失败，请查看日志目录中的日志文件。\n"
                r"日志位置：%APPDATA%\Aure_Schedule\logs",
            )
        if db is not None:
            try:
                db.close()
            except Exception as close_exc:
                _safe_diagnostic_call(
                    diagnostics, "write_exception", "database_close_failed", close_exc
                )
        return 1

    try:
        exit_code = _run_ui_lifecycle(
            app,
            window,
            settings_store,
            backup_service,
            logger,
            diagnostics,
            startup_mode=startup_mode,
        )
        logger.info("Aure Schedule 退出，代码 %s", exit_code)
        return exit_code
    except Exception as exc:
        _safe_diagnostic_call(
            diagnostics, "write_exception", "runtime_start_failed", exc
        )
        logging.getLogger(LOGGER_NAME).exception(
            "启动事件循环前后发生异常"
        )
        if not startup_mode:
            QMessageBox.critical(
                None,
                "启动失败",
                "程序未能正常进入运行状态，请查看启动日志。\n"
                r"日志位置：%LOCALAPPDATA%\Aure_Schedule\logs\startup.log",
            )
        return 1
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as exc:
                _safe_diagnostic_call(
                    diagnostics, "write_exception", "database_close_failed", exc
                )
