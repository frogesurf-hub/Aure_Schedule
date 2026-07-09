"""主窗口：左侧“皮革书脊”导航 + 右侧纸面页面栈。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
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
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.pages.dashboard_page import DashboardPage
from app.ui.pages.goal_center_page import GoalCenterPage
from app.ui.pages.placeholder_page import PlaceholderPage
from app.ui.pages.recurring_tasks_page import RecurringTasksPage
from app.ui.pages.repentance_page import RepentancePage
from app.ui.pages.settings_page import SettingsPage
from app.ui.pages.task_overview_page import TaskOverviewPage
from app.ui.pages.weekly_review_page import WeeklyReviewPage
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import BRAND_DIVIDER_SVG, BotanicalOrnament
from app.ui.widgets.in_app_toast import ToastHost

NAV_ITEMS = (
    "首页", "任务总览", "日历计划", "周期任务",
    "目标中心", "周总结", "忏悔页", "设置",
)
# 各页面在 stack / nav 中的固定索引，供导航跳转使用
NAV_OVERVIEW = 1
NAV_CALENDAR = 2
NAV_RECURRING = 3
NAV_GOALS = 4
NAV_WEEKLY = 5
NAV_REPENTANCE = 6
NAV_SETTINGS = 7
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
        # 应用内 Toast 兜底 + 通知后端（原生 Windows 通知失败自动回退）
        self._toast_host = ToastHost(self)
        self._notifier = FallbackNotifier(
            create_windows_notifier(), InAppToastNotifier(self._toast_host)
        )
        self._scheduler = None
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
        )
        self._goal_center = GoalCenterPage(
            goal_service, scale_manager=scale_manager
        )
        self._calendar = CalendarPlanningPage(
            service,
            dependency_service=dependency_service,
            scale_manager=scale_manager,
            recurring_service=recurring_service,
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
        self._stack.addWidget(self._dashboard)        # 0 首页
        self._stack.addWidget(self._overview)          # 1 任务总览
        self._stack.addWidget(self._calendar)          # 2 日历计划
        self._stack.addWidget(self._recurring_page)    # 3 周期任务
        self._stack.addWidget(self._goal_center)       # 4 目标中心
        self._stack.addWidget(self._weekly_page)       # 5 周总结
        self._stack.addWidget(self._repentance_page)   # 6 忏悔页
        self._stack.addWidget(self._settings_page)     # 7 设置
        root.addWidget(self._stack, 1)

        self.setCentralWidget(central)

        self._dashboard.view_all_requested.connect(
            lambda: self._nav.setCurrentRow(NAV_OVERVIEW)
        )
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
        # 日历拖动改期后刷新任务总览 / 首页（日历自身已刷新）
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
            self._recurring_page.go_to_calendar.connect(self._on_go_to_calendar)
        # 提醒调度器与设置页开关 / 测试提醒
        if reminder_service is not None and settings_store is not None:
            self._scheduler = ReminderScheduler(
                reminder_service, self._notifier, settings_store,
                clock=service.current_time, parent=self,
            )
        if isinstance(self._settings_page, SettingsPage):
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
        self._nav.currentRowChanged.connect(self._on_nav_changed)
        self._nav.setCurrentRow(0)
        if scale_manager is not None:
            scale_manager.scale_changed.connect(self._on_scale_changed)

    # ---------- 提醒生命周期 ----------

    def start_reminders(self) -> None:
        """应用显示后调用：运行一次启动检查并开始运行期调度。"""
        if self._scheduler is not None:
            self._scheduler.start()

    def _on_reminder_enabled_changed(self, enabled: bool) -> None:
        if self._scheduler is not None:
            self._scheduler.set_enabled(enabled)

    def _on_test_reminder(self) -> None:
        self._notifier.send(
            "测试提醒",
            "这是一条 Aure Schedule 测试提醒。若你看到它，通知功能可用。",
            severity="soon",
        )

    def closeEvent(self, event) -> None:
        if self._scheduler is not None:
            self._scheduler.stop()
        super().closeEvent(event)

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

    def _on_view_rule(self, rule_id: int) -> None:
        """从任务实例“查看所属规则”：切到周期任务页并选中该规则。"""
        self._nav.setCurrentRow(NAV_RECURRING)
        select = getattr(self._recurring_page, "select_rule", None)
        if callable(select):
            select(rule_id)

    def _on_rules_changed(self) -> None:
        """周期规则变化后刷新受影响的其它页面（不动日历未来实例语义）。"""
        for page in (self._dashboard, self._overview, self._calendar):
            page.refresh()

    def _on_calendar_tasks_changed(self) -> None:
        """日历拖动改期后刷新任务总览与首页（日历自身已刷新）。"""
        self._overview.refresh()
        self._dashboard.refresh()

    def _on_overview_tasks_changed(self) -> None:
        """批量删除后刷新首页、日历、周期任务、周总结、忏悔页。"""
        for page in (
            self._dashboard, self._calendar, self._recurring_page,
            self._weekly_page, self._repentance_page,
        ):
            refresh = getattr(page, "refresh", None)
            if callable(refresh):
                refresh()

    def _on_repentance_tasks_changed(self) -> None:
        """忏悔页延期 / 完成后刷新首页、提醒区、任务总览与日历。"""
        self._dashboard.refresh()
        self._overview.refresh()
        self._calendar.refresh()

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
        for index in range(self._stack.count()):
            page = self._stack.widget(index)
            apply_scale = getattr(page, "apply_ui_scale", None)
            if callable(apply_scale):
                apply_scale()
        current = self._stack.currentWidget()
        refresh = getattr(current, "refresh", None)
        if callable(refresh):
            refresh()
