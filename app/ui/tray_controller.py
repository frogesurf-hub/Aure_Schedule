"""系统托盘控制器（v1.1）。

负责托盘图标、右键菜单与各动作的编排：显示主窗口、打开今日计划 /
任务总览、会话级暂停提醒、发送测试提醒与真正退出。
托盘不可用时 is_available 为 False，应用照常运行、不崩溃。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRect, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QMessageBox, QSystemTrayIcon

from app.ui.scaling import spx
from app.utils.logger import get_logger

logger = get_logger("ui.tray_controller")

_QUIT_CONFIRM_TEXT = (
    "退出后 Aure Schedule 将停止运行，关闭期间不会发送提醒。\n\n"
    "确定要退出吗？"
)


def build_tray_menu_qss() -> str:
    """托盘菜单专用高对比样式（Aure Journal 深墨绿菜单）。

    独立于全局主题与系统深浅色模式：托盘菜单是系统级弹窗，
    不能依赖普通页面控件的样式继承或系统自动文字颜色。
    px 值经 spx 缩放，80%~160% 下保持可读。
    """
    return (
        "QMenu {"
        f" background-color: #1D2B23;"            # 深墨绿（书脊色）
        f" color: #F4E9D4;"                       # 米白正文
        f" border: 1px solid #B88624;"            # 古金细边
        f" padding: {spx(6)}px {spx(4)}px;"
        " }"
        "QMenu::item {"
        f" background: transparent;"
        f" color: #F4E9D4;"
        f" padding: {spx(7)}px {spx(26)}px {spx(7)}px {spx(16)}px;"
        f" border-radius: {spx(4)}px;"
        " }"
        "QMenu::item:selected {"
        f" background-color: #B88624;"            # 古金悬停底
        f" color: #1D2B23;"                       # 深墨字，高对比
        " }"
        "QMenu::item:disabled {"
        f" color: #8C8172;"                       # 灰棕禁用
        f" background: transparent;"
        " }"
        "QMenu::separator {"
        f" height: 1px;"
        f" background: #6B5A33;"                  # 低饱和金棕分隔线
        f" margin: {spx(4)}px {spx(8)}px;"
        " }"
    )


def build_tray_icon() -> QIcon:
    """程序化占位图标：深墨绿圆底 + 古金“A”（Aure Journal 风格）。

    不依赖任何外部资源；后续可替换为正式 .ico / .svg。
    """
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#1D2B23"))          # 侧栏书脊墨绿
    painter.setPen(QColor("#B88624"))            # 古金描边
    painter.drawEllipse(2, 2, size - 4, size - 4)
    font = QFont("Georgia")
    font.setBold(True)
    font.setPixelSize(int(size * 0.56))
    painter.setFont(font)
    painter.setPen(QColor("#E4C15A"))            # 亮古金字
    painter.drawText(
        QRect(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, "A"
    )
    painter.end()
    return QIcon(pixmap)


class TrayController(QObject):
    """window 需提供 show_from_tray / open_today_plan / open_overview /
    force_quit 方法与 _on_test_reminder；scheduler 可为 None。"""

    def __init__(
        self,
        window,
        scheduler=None,
        settings_store=None,
        parent: QObject | None = None,
        available: bool | None = None,
    ):
        """available=None 时按系统实际探测；测试可显式传 True/False。"""
        super().__init__(parent)
        self._window = window
        self._scheduler = scheduler
        self._settings = settings_store
        self._tray: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        # v1.1.1：最近一条可点击通知的目标分类（messageClicked 无 payload）
        self._last_notification_target: str | None = None
        if available is None:
            available = QSystemTrayIcon.isSystemTrayAvailable()
        if not available:
            logger.info("系统托盘不可用，关闭窗口将直接退出")
            return
        self._build_tray()
        logger.info("系统托盘已初始化")

    @property
    def is_available(self) -> bool:
        return self._tray is not None

    # ---------- 构建 ----------

    def _build_tray(self) -> None:
        self._tray = QSystemTrayIcon(build_tray_icon(), self)
        self._tray.setToolTip("Aure Schedule")
        menu = QMenu()
        menu.setStyleSheet(build_tray_menu_qss())
        self._menu = menu

        self._show_action = menu.addAction("显示主窗口")
        self._show_action.triggered.connect(self._on_show_window)
        self._reminder_center_action = menu.addAction("打开提醒中心")
        self._reminder_center_action.triggered.connect(
            self._on_open_reminder_center
        )
        self._today_action = menu.addAction("打开今日计划")
        self._today_action.triggered.connect(self._on_open_today)
        self._overview_action = menu.addAction("打开任务总览")
        self._overview_action.triggered.connect(self._on_open_overview)
        menu.addSeparator()
        self._pause_action = menu.addAction("暂停提醒")
        self._pause_action.triggered.connect(self._on_toggle_pause)
        self._test_action = menu.addAction("发送测试提醒")
        self._test_action.triggered.connect(self._on_test_reminder)
        menu.addSeparator()
        self._quit_action = menu.addAction("退出 Aure Schedule")
        self._quit_action.triggered.connect(self._on_quit)

        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_activated)
        self._tray.messageClicked.connect(self._on_message_clicked)
        self._sync_pause_action()
        self._tray.show()

    # ---------- 动作 ----------

    def _on_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._on_show_window()

    def _on_show_window(self) -> None:
        self._window.show_from_tray()

    def _on_open_reminder_center(self) -> None:
        self._window.open_reminder_center()

    def _on_open_today(self) -> None:
        self._window.open_today_plan()

    def _on_open_overview(self) -> None:
        self._window.open_overview()

    def _on_toggle_pause(self) -> None:
        """会话级暂停 / 恢复提醒：只影响当前运行，不改设置总开关。"""
        if self._scheduler is None:
            return
        paused = not self._scheduler.is_session_paused
        self._scheduler.set_session_paused(paused)
        self._sync_pause_action()

    def _sync_pause_action(self) -> None:
        if self._scheduler is None:
            self._pause_action.setEnabled(False)
            return
        paused = self._scheduler.is_session_paused
        self._pause_action.setText("恢复提醒" if paused else "暂停提醒")
        # 暂停期间测试提醒也不发送（禁用入口即“不发送”）
        self._test_action.setEnabled(not paused)

    def _on_test_reminder(self) -> None:
        if self._scheduler is not None and self._scheduler.is_session_paused:
            return
        self._window._on_test_reminder()

    def _confirm_quit(self) -> bool:
        box = QMessageBox(self._window)
        box.setWindowTitle("退出 Aure Schedule")
        box.setText(_QUIT_CONFIRM_TEXT)
        quit_btn = box.addButton("退出", QMessageBox.ButtonRole.AcceptRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is quit_btn

    def _on_quit(self) -> None:
        if not self._confirm_quit():
            return
        logger.info("用户从托盘请求退出")
        self.hide()
        self._window.force_quit()

    # ---------- 提示与清理 ----------

    def apply_ui_scale(self) -> None:
        """全局缩放变化后重建菜单样式，保持 80%~160% 可读。"""
        if self._menu is not None:
            self._menu.setStyleSheet(build_tray_menu_qss())

    def show_message(self, title: str, body: str) -> bool:
        """托盘气泡（首次隐藏提示 / 原生通知失败的后备渠道）。

        返回是否已实际交给托盘显示，供通知降级链判断是否继续回退。
        非跳转类通知会清空点击上下文：点击只恢复主窗口。
        """
        if self._tray is None:
            return False
        self._last_notification_target = None
        self._tray.showMessage(
            title, body, QSystemTrayIcon.MessageIcon.Information, 6000
        )
        return True

    def show_actionable_message(
        self, title: str, body: str, category: str
    ) -> bool:
        """可点击汇总提醒（v1.1.1）：点击进入提醒中心对应分类。

        QSystemTrayIcon.messageClicked 没有 payload，这里记录最近一条
        通知的目标分类；连续通知时后一条覆盖前一条（与气泡的
        视觉顶替行为一致）。
        """
        if self._tray is None:
            return False
        self._last_notification_target = str(category) if category else None
        self._tray.showMessage(
            title, body, QSystemTrayIcon.MessageIcon.Information, 6000
        )
        return True

    def _on_message_clicked(self) -> None:
        """托盘通知被点击：恢复主窗口并进入提醒中心。

        无上下文（异常情况 / 提示类气泡）默认进入“全部关注”。
        """
        target = self._last_notification_target or "all"
        logger.info("托盘通知被点击（目标分类 %s）", target)
        self._window.open_reminder_center(target)

    def hide(self) -> None:
        if self._tray is not None:
            self._tray.hide()
