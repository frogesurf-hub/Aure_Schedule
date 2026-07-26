"""主窗口：左侧“皮革书脊”导航 + 右侧纸面页面栈。"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.services.goal_service import GoalService
from app.services.notification_service import (
    FallbackNotifier,
    InAppToastNotifier,
    create_windows_notifier,
)
from app.services.reminder_scheduler import ReminderScheduler
from app.services.task_service import TaskService
from app.services.reminder_center_service import ReminderCenterService
from app.ui import animations
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.pages.dashboard_page import DashboardPage
from app.ui.pages.goal_center_page import GoalCenterPage
from app.ui.pages.placeholder_page import PlaceholderPage
from app.ui.pages.recurring_tasks_page import RecurringTasksPage
from app.ui.pages.reminder_center_page import ReminderCenterPage
from app.ui.pages.repentance_page import RepentancePage
from app.ui.pages.settings_page import SettingsPage
from app.ui.pages.task_overview_page import TaskOverviewPage
from app.ui.pages.weekly_review_page import WeeklyReviewPage
from app.ui.pages.workflow_page import WorkflowPage
from app.ui.scaling import UiScaleManager, spx
from app.ui.tray_controller import TrayController
from app.ui.widgets.decorations import BRAND_DIVIDER_SVG, BotanicalOrnament
from app.ui.widgets.in_app_toast import ToastHost
from app.utils.logger import get_logger

logger = get_logger("ui.main_window")

_TRAY_HINT_TEXT = (
    "Aure Schedule 已最小化到系统托盘，提醒会继续运行。\n"
    "可在托盘图标中选择“显示主窗口”或“退出 Aure Schedule”。"
)

NAV_ITEMS = (
    "首页", "提醒中心", "任务总览", "日历计划", "周期任务",
    "目标中心", "周总结", "忏悔页", "任务工作流", "设置",
)
NAV_KEYS = (
    "dashboard", "reminders", "overview", "calendar", "recurring",
    "goals", "weekly", "repentance", "workflow", "settings",
)
# 各页面在 stack / nav 中的固定索引，供导航跳转使用
NAV_REMINDER = 1
NAV_OVERVIEW = 2
NAV_CALENDAR = 3
NAV_RECURRING = 4
NAV_GOALS = 5
NAV_WEEKLY = 6
NAV_REPENTANCE = 7
NAV_WORKFLOW = 8
NAV_SETTINGS = 9
_SIDEBAR_WIDTH = 188


class MainWindow(QMainWindow):
    def __init__(
        self,
        service: TaskService,
        goal_service: GoalService,
        dependency_service=None,
        scale_manager: UiScaleManager | None = None,
        recurring_service=None,
        reminder_service=None,
        settings_store=None,
        weekly_review_service=None,
        reflection_service=None,
        backup_service=None,
        restore_service=None,
        schema_version=None,
        startup_service=None,
        taxonomy_service=None,
        workflow_service=None,
    ):
        super().__init__()
        self._service = service
        self._goal_service = goal_service
        self._dependency_service = dependency_service
        self._scale_manager = scale_manager
        self._recurring_service = recurring_service
        self._reminder_service = reminder_service
        self._settings_store = settings_store
        self._weekly_review_service = weekly_review_service
        self._reflection_service = reflection_service
        self._taxonomy_service = taxonomy_service
        self._workflow_service = workflow_service
        # 通知降级链（v1.1 修正）：原生 Windows 通知 → 托盘气泡 →
        # 应用内 Toast（仅窗口可见时）。托盘此刻尚未创建，
        # 回调在发送时才解析 self._tray，避免构造顺序耦合。
        self._toast_host = ToastHost(self)
        self._notifier = FallbackNotifier(
            create_windows_notifier(),
            InAppToastNotifier(self._toast_host),
            tray_send=self._notify_via_tray,
            window_visible=self._is_visible_for_toast,
            tray_actionable=self._notify_via_tray_actionable,
        )
        self._scheduler = None
        self._tray = None
        # v1.1：托盘退出与关闭到托盘的分流标志
        self._force_quit = False
        self.setWindowTitle("Aure Schedule")
        # 初始窗口随当前缩放放大；最小尺寸保持固定，避免小屏无法缩窗
        self.resize(spx(1160), spx(740))
        self.setMinimumSize(980, 620)

        central = QWidget()
        root = QHBoxLayout(central)
        self._root_box = root
        # 四周留出墨绿“书封”边框，书脊与内页之间露出一道书沟
        root.setContentsMargins(spx(9), spx(9), spx(9), spx(9))
        root.setSpacing(spx(8))

        root.addWidget(self._build_sidebar())

        self._stack = QStackedWidget()
        # v1.1.1：提醒中心（只读聚合服务，页面不做时间判断）
        self._reminder_center_service = ReminderCenterService(
            service, recurring_service=recurring_service
        )
        self._dashboard = DashboardPage(
            service,
            goal_service,
            dependency_service=dependency_service,
            scale_manager=scale_manager,
            reminder_service=reminder_service,
            weekly_review_service=weekly_review_service,
        )
        self._overview = TaskOverviewPage(
            service,
            dependency_service=dependency_service,
            scale_manager=scale_manager,
            recurring_service=recurring_service,
            settings_store=settings_store,
        )
        self._goal_center = GoalCenterPage(
            goal_service, scale_manager=scale_manager
        )
        self._calendar = CalendarPlanningPage(
            service,
            dependency_service=dependency_service,
            scale_manager=scale_manager,
            recurring_service=recurring_service,
            settings_store=settings_store,
        )
        self._recurring_page = (
            RecurringTasksPage(
                recurring_service, service, scale_manager=scale_manager
            )
            if recurring_service is not None
            else PlaceholderPage("周期任务", scale_manager=scale_manager)
        )
        self._settings_page = (
            SettingsPage(
                settings_store,
                scale_manager=scale_manager,
                backup_service=backup_service,
                restore_service=restore_service,
                schema_version=schema_version,
                startup_service=startup_service,
                taxonomy_service=taxonomy_service,
            )
            if settings_store is not None
            else PlaceholderPage("设置", scale_manager=scale_manager)
        )
        self._weekly_page = (
            WeeklyReviewPage(
                weekly_review_service,
                service,
                dependency_service=dependency_service,
                recurring_service=recurring_service,
                reflection_service=reflection_service,
                scale_manager=scale_manager,
            )
            if weekly_review_service is not None
            else PlaceholderPage("周总结", scale_manager=scale_manager)
        )
        self._repentance_page = (
            RepentancePage(
                reflection_service,
                service,
                dependency_service=dependency_service,
                recurring_service=recurring_service,
                scale_manager=scale_manager,
            )
            if reflection_service is not None
            else PlaceholderPage("忏悔页", scale_manager=scale_manager)
        )
        self._reminder_center = ReminderCenterPage(
            self._reminder_center_service,
            service,
            dependency_service=dependency_service,
            recurring_service=recurring_service,
            scale_manager=scale_manager,
            settings_store=settings_store,
        )
        self._workflow_page = (
            WorkflowPage(
                workflow_service,
                service,
                dependency_service,
                recurring_service=recurring_service,
                scale_manager=scale_manager,
            )
            if workflow_service is not None and dependency_service is not None
            else PlaceholderPage("任务工作流", scale_manager=scale_manager)
        )
        self._stack.addWidget(self._dashboard)        # 0 首页
        self._stack.addWidget(self._reminder_center)  # 1 提醒中心
        self._stack.addWidget(self._overview)          # 2 任务总览
        self._stack.addWidget(self._calendar)          # 3 日历计划
        self._stack.addWidget(self._recurring_page)    # 4 周期任务
        self._stack.addWidget(self._goal_center)       # 5 目标中心
        self._stack.addWidget(self._weekly_page)       # 6 周总结
        self._stack.addWidget(self._repentance_page)   # 7 忏悔页
        self._stack.addWidget(self._workflow_page)     # 8 任务工作流
        self._stack.addWidget(self._settings_page)     # 9 设置
        root.addWidget(self._stack, 1)

        self.setCentralWidget(central)

        self._dashboard.view_all_requested.connect(
            lambda: self._nav.setCurrentRow(NAV_OVERVIEW)
        )
        # v1.1.1：首页“需要关注”→ 提醒中心；提醒中心操作后跨页刷新
        self._dashboard.view_reminder_center_requested.connect(
            lambda: self.open_reminder_center()
        )
        self._reminder_center.tasks_changed.connect(
            self._on_reminder_center_tasks_changed
        )
        # 规则摘要卡 → 周期任务页并选中规则（复用既有跳转）
        self._reminder_center.view_rule_requested.connect(self._on_view_rule)
        self._dashboard.view_goals_requested.connect(
            lambda: self._nav.setCurrentRow(NAV_GOALS)
        )
        self._goal_center.view_tasks_requested.connect(
            lambda: self._nav.setCurrentRow(NAV_OVERVIEW)
        )
        self._goal_center.goals_changed.connect(self._dashboard.refresh)
        # 任务总览 -> 周期任务页面（管理入口 / 查看所属规则）
        self._overview.manage_recurring_requested.connect(
            lambda: self._nav.setCurrentRow(NAV_RECURRING)
        )
        self._overview.view_rule_requested.connect(self._on_view_rule)
        # 批量删除后刷新其他相关页面（v1.0.1；总览自身已刷新）
        self._overview.tasks_changed.connect(self._on_overview_tasks_changed)
        if workflow_service is not None and dependency_service is not None:
            self._workflow_page.tasks_changed.connect(
                self._on_workflow_tasks_changed
            )
            self._workflow_page.dependencies_changed.connect(
                self._on_workflow_dependencies_changed
            )
        # 日历改期 / 快速完成后刷新所有任务相关页面（日历自身已刷新）
        self._calendar.tasks_changed.connect(self._on_calendar_tasks_changed)
        # 周总结 / 忏悔页（v0.9）：首页跳转与任务变化后的跨页刷新
        self._dashboard.view_weekly_requested.connect(
            lambda: self._nav.setCurrentRow(NAV_WEEKLY)
        )
        self._dashboard.view_repentance_requested.connect(
            lambda: self._nav.setCurrentRow(NAV_REPENTANCE)
        )
        if weekly_review_service is not None:
            self._weekly_page.tasks_changed.connect(
                self._on_calendar_tasks_changed
            )
        if reflection_service is not None:
            self._repentance_page.tasks_changed.connect(
                self._on_repentance_tasks_changed
            )
            self._repentance_page.view_goals_requested.connect(
                lambda: self._nav.setCurrentRow(NAV_GOALS)
            )
            self._repentance_page.view_rule_requested.connect(
                self._on_view_rule
            )
        if recurring_service is not None:
            # 周期规则变化后刷新其它页面；近期实例“前往日历”跳转
            self._recurring_page.rules_changed.connect(self._on_rules_changed)
            self._recurring_page.delete_succeeded.connect(
                lambda body: self._toast_host.show_toast(
                    "永久删除完成", body, "soon"
                )
            )
            self._recurring_page.go_to_calendar.connect(self._on_go_to_calendar)
        # 提醒调度器与设置页开关 / 测试提醒
        if reminder_service is not None and settings_store is not None:
            self._scheduler = ReminderScheduler(
                reminder_service, self._notifier, settings_store,
                clock=service.current_time, parent=self,
            )
        # v1.1：系统托盘（不可用时 is_available=False，关闭窗口直接退出）
        if settings_store is not None:
            self._tray = TrayController(
                self,
                scheduler=self._scheduler,
                settings_store=settings_store,
                parent=self,
            )
        if isinstance(self._settings_page, SettingsPage):
            self._settings_page.set_tray_available(self.tray_available)
            self._settings_page.reminder_enabled_changed.connect(
                self._on_reminder_enabled_changed
            )
            self._settings_page.test_reminder_requested.connect(
                self._on_test_reminder
            )
            # v1.0：恢复备份后全量刷新；设置页可重新打开引导
            self._settings_page.data_restored.connect(self.refresh_all_pages)
            self._settings_page.reopen_onboarding_requested.connect(
                self.show_onboarding
            )
            self._settings_page.taxonomy_changed.connect(
                self._on_taxonomy_changed
            )
        self._nav.currentRowChanged.connect(self._on_nav_changed)
        # v1.2：恢复上次页面；动效偏好；全局快捷键
        animations.set_reduce_motion(
            settings_store.get_reduce_motion()
            if settings_store is not None else False
        )
        if isinstance(self._settings_page, SettingsPage):
            self._settings_page.reduce_motion_changed.connect(
                animations.set_reduce_motion
            )
        initial_row = 0
        if settings_store is not None:
            saved_key = settings_store.get_ui_state("last_page_key")
            if isinstance(saved_key, str) and saved_key in NAV_KEYS:
                initial_row = NAV_KEYS.index(saved_key)
            else:
                saved_row = settings_store.get_ui_state("last_page_id")
                if isinstance(saved_row, int):
                    if saved_row == 8:
                        # v1.3 的索引 8 是设置页。
                        initial_row = NAV_SETTINGS
                    elif 0 <= saved_row < len(NAV_ITEMS):
                        initial_row = saved_row
        self._nav.setCurrentRow(initial_row)
        self._install_shortcuts()
        self._update_reminder_badge()
        if scale_manager is not None:
            scale_manager.scale_changed.connect(self._on_scale_changed)

    # ---------- v1.2：快捷键 / 徽章 / 窗口状态 ----------

    def _install_shortcuts(self) -> None:
        """全局快捷键：数量克制，全部写入 README。"""
        QShortcut(QKeySequence("Ctrl+N"), self,
                  activated=self._shortcut_new_task)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self,
                  activated=self._shortcut_new_rule)
        QShortcut(QKeySequence("Ctrl+R"), self,
                  activated=self._shortcut_refresh_page)
        QShortcut(QKeySequence("Ctrl+,"), self,
                  activated=lambda: self._nav.setCurrentRow(NAV_SETTINGS))

    def _shortcut_new_task(self) -> None:
        self._nav.setCurrentRow(NAV_OVERVIEW)
        create = getattr(self._overview, "_on_create", None)
        if callable(create):
            create()

    def _shortcut_new_rule(self) -> None:
        self._nav.setCurrentRow(NAV_RECURRING)
        create = getattr(self._recurring_page, "_on_create", None)
        if callable(create):
            create()

    def _shortcut_refresh_page(self) -> None:
        page = self._stack.currentWidget()
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            refresh()
        self._update_reminder_badge()

    def _update_reminder_badge(self) -> None:
        """左侧“提醒中心”导航项的低调数量徽章（无动画、失败静默）。"""
        if self._reminder_service is None:
            return
        try:
            _items, total = self._reminder_service.attention_items()
            item = self._nav.item(NAV_REMINDER)
            if item is not None:
                item.setText(
                    f"提醒中心 ·{total}" if total else "提醒中心"
                )
        except Exception:
            logger.exception("提醒中心徽章更新失败（忽略）")

    def restore_window_state(self) -> None:
        """启动时恢复窗口几何与最大化状态；越界自动纠正到当前屏幕。"""
        if self._settings_store is None:
            return
        geometry = self._settings_store.get_ui_state("window_geometry")
        if isinstance(geometry, str) and geometry:
            try:
                self.restoreGeometry(
                    QByteArray.fromBase64(geometry.encode("ascii"))
                )
            except Exception:
                logger.warning("窗口几何恢复失败，使用默认尺寸")
        self._ensure_on_screen()
        if self._settings_store.get_ui_state("window_maximized") is True:
            self.setWindowState(
                self.windowState() | Qt.WindowState.WindowMaximized
            )

    def _ensure_on_screen(self) -> None:
        """多显示器断开等导致窗口落在屏幕外时，移回主屏中央。"""
        screens = QApplication.screens()
        frame = self.frameGeometry()
        if any(
            screen.availableGeometry().intersects(frame)
            for screen in screens
        ):
            return
        primary = QApplication.primaryScreen()
        if primary is None:
            return
        available = primary.availableGeometry()
        self.move(
            available.center().x() - self.width() // 2,
            available.center().y() - self.height() // 2,
        )
        logger.info("窗口位置越界，已纠正到主屏")

    def _save_window_state(self) -> None:
        """保存窗口与页面状态；失败绝不阻止关闭 / 退出。"""
        if self._settings_store is None:
            return
        try:
            geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self._settings_store.set_ui_state("window_geometry", geometry)
            self._settings_store.set_ui_state(
                "window_maximized", self.isMaximized()
            )
            self._settings_store.set_ui_state(
                "last_page_id", self._nav.currentRow()
            )
            row = self._nav.currentRow()
            if 0 <= row < len(NAV_KEYS):
                self._settings_store.set_ui_state(
                    "last_page_key", NAV_KEYS[row]
                )
        except Exception:
            logger.exception("窗口状态保存失败（不影响退出）")

    # ---------- 提醒生命周期 ----------

    def start_reminders(self) -> None:
        """应用显示后调用：运行一次启动检查并开始运行期调度。"""
        if self._scheduler is not None:
            self._scheduler.start()
        self._update_reminder_badge()

    def _on_reminder_enabled_changed(self, enabled: bool) -> None:
        if self._scheduler is not None:
            self._scheduler.set_enabled(enabled)

    def _on_test_reminder(self) -> None:
        # 测试提醒带“全部关注”上下文：点击可回到提醒中心（spec：或恢复主窗口）
        self._notifier.send(
            "测试提醒",
            "这是一条 Aure Schedule 测试提醒。若你看到它，通知功能可用。",
            severity="soon",
            payload={"category": "all"},
        )

    # ---------- v1.1：托盘与关闭 / 退出 ----------

    @property
    def tray_available(self) -> bool:
        return self._tray is not None and self._tray.is_available

    def _should_close_to_tray(self) -> bool:
        return (
            self.tray_available
            and self._settings_store is not None
            and self._settings_store.get_close_to_tray_enabled()
        )

    def _maybe_show_tray_hint(self) -> None:
        """首次隐藏到托盘时提示一次，之后不再打扰。"""
        if self._settings_store is None or self._tray is None:
            return
        if self._settings_store.get_tray_close_hint_shown():
            return
        self._tray.show_message("Aure Schedule 仍在运行", _TRAY_HINT_TEXT)
        self._settings_store.set_tray_close_hint_shown(True)

    def _notify_via_tray(self, title: str, body: str) -> bool:
        """通知降级链的托盘气泡渠道；托盘不可用返回 False 继续回退。"""
        if self._tray is None or not self._tray.is_available:
            return False
        return self._tray.show_message(title, body)

    def _notify_via_tray_actionable(
        self, title: str, body: str, category: str
    ) -> bool:
        """带跳转上下文的托盘通知（v1.1.1）：点击进入提醒中心对应分类。"""
        if self._tray is None or not self._tray.is_available:
            return False
        return self._tray.show_actionable_message(title, body, category)

    def _is_visible_for_toast(self) -> bool:
        """应用内 Toast 只有窗口真正可见时才有意义（隐藏/最小化看不到）。"""
        return self.isVisible() and not self.isMinimized()

    def show_from_tray(self) -> None:
        """从托盘恢复显示：不新建窗口，只恢复当前实例。

        刻意保持用户离开时所在的页面，不强制跳转首页——
        “打开今日计划”“打开任务总览”才是明确的跳转入口。
        """
        self.setWindowState(
            self.windowState() & ~Qt.WindowState.WindowMinimized
        )
        self.show()
        self.raise_()
        self.activateWindow()
        self._dashboard.refresh()
        logger.info("主窗口已从托盘恢复显示")

    def open_today_plan(self) -> None:
        self.show_from_tray()
        self._nav.setCurrentRow(NAV_CALENDAR)
        go = getattr(self._calendar, "go_to_date", None)
        if callable(go):
            go(self._service.current_time().date())

    def open_overview(self) -> None:
        self.show_from_tray()
        self._nav.setCurrentRow(NAV_OVERVIEW)

    def open_reminder_center(self, category=None) -> None:
        """恢复主窗口并进入提醒中心（通知 / 托盘 / 首页共用入口）。

        category 为通知上下文（"overdue"/"today_due"/…），
        None 或无法识别时进入“全部关注”。
        """
        self.show_from_tray()
        self._nav.setCurrentRow(NAV_REMINDER)
        self._reminder_center.set_category(category)
        logger.info("已打开提醒中心（分类 %s）",
                    self._reminder_center.current_category.value)

    def force_quit(self) -> None:
        """托盘“退出 Aure Schedule”：绕过关闭到托盘拦截，真正退出。"""
        self._force_quit = True
        self.close()

    def closeEvent(self, event) -> None:
        # v1.2：无论隐藏到托盘还是真正退出，都先保存窗口与页面状态
        self._save_window_state()
        if not self._force_quit and self._should_close_to_tray():
            event.ignore()
            self.hide()
            self._maybe_show_tray_hint()
            logger.info("主窗口已隐藏到系统托盘，提醒调度继续运行")
            return
        if self._scheduler is not None:
            self._scheduler.stop()
        if self._tray is not None:
            self._tray.hide()
        logger.info("Aure Schedule 正在退出，提醒调度器已停止")
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("navSidebar")
        self._sidebar = sidebar
        sidebar.setFixedWidth(spx(_SIDEBAR_WIDTH))
        box = QVBoxLayout(sidebar)
        box.setContentsMargins(0, 20, 0, 14)
        box.setSpacing(4)

        title = QLabel("Aure Schedule")
        title.setObjectName("appTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        subtitle = QLabel("私人计划簿")
        subtitle.setObjectName("appSubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        box.addWidget(title)
        box.addWidget(subtitle)
        box.addSpacing(8)

        # 品牌区下方的浅古金枝条（无 SVG 支持时自动降级为细分隔线）
        self._brand_ornament = BotanicalOrnament(BRAND_DIVIDER_SVG, 128, 14)
        ornament_row = QHBoxLayout()
        ornament_row.addStretch(1)
        ornament_row.addWidget(self._brand_ornament)
        ornament_row.addStretch(1)
        box.addLayout(ornament_row)
        box.addSpacing(10)

        self._nav = QListWidget()
        self._nav.setObjectName("navList")
        self._nav.addItems(NAV_ITEMS)
        box.addWidget(self._nav, 1)

        version = QLabel(f"v{__version__} · 数据保存在本地")
        version.setObjectName("versionLabel")
        version.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        box.addWidget(version)
        return sidebar

    def _on_nav_changed(self, row: int) -> None:
        if row < 0:
            return
        self._stack.setCurrentIndex(row)
        page = self._stack.widget(row)
        refresh = getattr(page, "refresh", None)
        if callable(refresh):
            refresh()
        # v1.2：轻微淡入帮助理解页面变化；reduce_motion 时直接显示。
        # 内容立即可交互（只动透明度），快速连续切换会停掉旧动画。
        animations.page_fade_in(page)
        self._update_reminder_badge()

    def _on_view_rule(self, rule_id: int) -> None:
        """从任务实例“查看所属规则”：切到周期任务页并选中该规则。"""
        self._nav.setCurrentRow(NAV_RECURRING)
        select = getattr(self._recurring_page, "select_rule", None)
        if callable(select):
            select(rule_id)

    def _on_rules_changed(self) -> None:
        """周期规则变化后刷新受影响的其它页面（不动日历未来实例语义）。"""
        for page in (
            self._dashboard, self._overview, self._calendar,
            self._reminder_center, self._goal_center,
            self._weekly_page, self._repentance_page,
            self._workflow_page,
        ):
            page.refresh()
        self._update_reminder_badge()

    def _on_calendar_tasks_changed(self) -> None:
        """日历任务变化后同步所有任务状态消费者（日历自身已刷新）。"""
        for page in (
            self._dashboard, self._overview, self._recurring_page,
            self._reminder_center, self._goal_center, self._weekly_page,
            self._repentance_page, self._workflow_page,
        ):
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()
        self._update_reminder_badge()

    def _on_overview_tasks_changed(self) -> None:
        """批量删除后刷新首页、日历、周期任务、周总结、忏悔页。"""
        for page in (
            self._dashboard, self._calendar, self._recurring_page,
            self._weekly_page, self._repentance_page,
            self._reminder_center,
            self._workflow_page,
        ):
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()

    def _on_repentance_tasks_changed(self) -> None:
        """忏悔页延期 / 完成后刷新首页、提醒区、任务总览与日历。"""
        self._dashboard.refresh()
        self._overview.refresh()
        self._calendar.refresh()
        self._workflow_page.refresh()
        self._reminder_center.refresh()

    def _on_reminder_center_tasks_changed(self) -> None:
        """提醒中心完成 / 延期任务后刷新其它页面（自身已刷新）。"""
        for page in (
            self._dashboard, self._overview, self._calendar,
            self._recurring_page, self._weekly_page, self._repentance_page,
            self._workflow_page,
        ):
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()
        self._update_reminder_badge()

    def _on_taxonomy_changed(self) -> None:
        """Refresh taxonomy-backed filters and visible metadata after CRUD."""
        refresh_taxonomy = getattr(self._overview, "refresh_taxonomy", None)
        if callable(refresh_taxonomy):
            refresh_taxonomy()
        else:
            self._overview.refresh()
        self._goal_center.refresh()
        refresh = getattr(self._recurring_page, "refresh", None)
        if callable(refresh):
            refresh()
        refresh_taxonomy = getattr(
            self._workflow_page, "refresh_taxonomy", None
        )
        if callable(refresh_taxonomy):
            refresh_taxonomy()

    def _on_workflow_tasks_changed(self) -> None:
        """Workflow task edits refresh every task-backed page."""
        for page in (
            self._dashboard, self._overview, self._calendar,
            self._recurring_page, self._reminder_center,
            self._goal_center, self._weekly_page, self._repentance_page,
        ):
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()
        self._update_reminder_badge()

    def _on_workflow_dependencies_changed(self) -> None:
        """Dependency changes affect waiting and reminder summaries."""
        for page in (
            self._dashboard, self._overview, self._calendar,
            self._reminder_center, self._weekly_page, self._repentance_page,
        ):
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()
        self._update_reminder_badge()

    def refresh_all_pages(self) -> None:
        """恢复备份等全局数据变化后，刷新全部页面。"""
        for index in range(self._stack.count()):
            page = self._stack.widget(index)
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()

    def show_onboarding(self) -> None:
        """打开首次启动引导（完成或跳过后写入 settings）。"""
        if self._settings_store is None:
            return
        from app.ui.dialogs.onboarding_dialog import OnboardingDialog

        OnboardingDialog(self._settings_store, parent=self).exec()

    def _on_go_to_calendar(self, day) -> None:
        self._nav.setCurrentRow(NAV_CALENDAR)
        go = getattr(self._calendar, "go_to_date", None)
        if callable(go):
            go(day)

    def _on_scale_changed(self, _percent: int) -> None:
        """全局缩放变化：样式表已由管理器重建，这里更新代码内尺寸。"""
        self._sidebar.setFixedWidth(spx(_SIDEBAR_WIDTH))
        self._root_box.setContentsMargins(spx(9), spx(9), spx(9), spx(9))
        self._root_box.setSpacing(spx(8))
        self._brand_ornament.apply_ui_scale()
        if self._tray is not None:
            self._tray.apply_ui_scale()
        for index in range(self._stack.count()):
            page = self._stack.widget(index)
            apply_scale = getattr(page, "apply_ui_scale", None)
            if callable(apply_scale):
                apply_scale()
        current = self._stack.currentWidget()
        refresh = getattr(current, "refresh", None)
        if callable(refresh):
            refresh()
