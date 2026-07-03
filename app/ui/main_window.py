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
from app.services.task_service import TaskService
from app.ui.pages.calendar_planning_page import CalendarPlanningPage
from app.ui.pages.dashboard_page import DashboardPage
from app.ui.pages.goal_center_page import GoalCenterPage
from app.ui.pages.placeholder_page import PlaceholderPage
from app.ui.pages.task_overview_page import TaskOverviewPage
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import BRAND_DIVIDER_SVG, BotanicalOrnament

NAV_ITEMS = ("首页", "任务总览", "日历计划", "目标中心", "周总结", "忏悔页", "设置")
_SIDEBAR_WIDTH = 188


class MainWindow(QMainWindow):
    def __init__(
        self,
        service: TaskService,
        goal_service: GoalService,
        dependency_service=None,
        scale_manager: UiScaleManager | None = None,
    ):
        super().__init__()
        self._service = service
        self._goal_service = goal_service
        self._dependency_service = dependency_service
        self._scale_manager = scale_manager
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
        )
        self._overview = TaskOverviewPage(
            service,
            dependency_service=dependency_service,
            scale_manager=scale_manager,
        )
        self._goal_center = GoalCenterPage(
            goal_service, scale_manager=scale_manager
        )
        self._calendar = CalendarPlanningPage(
            service,
            dependency_service=dependency_service,
            scale_manager=scale_manager,
        )
        self._stack.addWidget(self._dashboard)
        self._stack.addWidget(self._overview)
        self._stack.addWidget(self._calendar)
        self._stack.addWidget(self._goal_center)
        for name in NAV_ITEMS[4:]:
            self._stack.addWidget(
                PlaceholderPage(name, scale_manager=scale_manager)
            )
        root.addWidget(self._stack, 1)

        self.setCentralWidget(central)

        self._dashboard.view_all_requested.connect(
            lambda: self._nav.setCurrentRow(1)
        )
        self._dashboard.view_goals_requested.connect(
            lambda: self._nav.setCurrentRow(3)
        )
        self._goal_center.view_tasks_requested.connect(
            lambda: self._nav.setCurrentRow(1)
        )
        self._goal_center.goals_changed.connect(self._dashboard.refresh)
        self._nav.currentRowChanged.connect(self._on_nav_changed)
        self._nav.setCurrentRow(0)
        if scale_manager is not None:
            scale_manager.scale_changed.connect(self._on_scale_changed)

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
