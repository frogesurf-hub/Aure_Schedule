"""设置页（v1.0 正式版）：外观、提醒、数据（备份 / 恢复）、应用。

危险操作（恢复备份）必须强确认并自动创建回滚点；
备份 / 恢复业务全部在 BackupService / RestoreService，本页只做编排。
"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.config.paths import get_logs_dir, get_user_data_dir
from app.config.settings import SettingsStore
from app.services.startup_service import (
    StartupServiceError,
    StartupStatus,
)
from app.ui.dialogs.taxonomy_manager_dialog import TaxonomyManagerDialog
from app.services.backup_service import BackupError
from app.ui.dialogs.about_dialog import AboutDialog, open_directory
from app.ui.scaling import UiScaleManager, spx
from app.ui.widgets.decorations import PageTitleRule
from app.ui.widgets.scale_control import UiScaleControl

_RUNTIME_HINT = (
    "提醒仅在 Aure Schedule 正在运行时检查（包括最小化到系统托盘时）。\n"
    "从托盘菜单退出后，关闭期间不会发送提醒。"
)
_TRAY_LIMIT_HINT = (
    "Aure Schedule 只有在程序运行时才能提醒。\n"
    "若从托盘菜单退出，关闭期间不会发送提醒。"
)
_TRAY_UNAVAILABLE_HINT = "当前系统托盘不可用，关闭窗口将直接退出。"
_RULE_HINT = (
    "近期截止：启动时与每日 23:00 检查距截止 15 天内任务。\n"
    "截止当天：09:00、12:00、16:00、20:00、23:00 提醒。\n"
    "已逾期任务：仅在应用启动时汇总提醒。"
)
_RESTORE_WARNING = (
    "恢复备份会替换当前数据。\n"
    "当前数据会先自动备份一份作为回滚点。\n\n"
    "确定要继续吗？"
)


def _format_size(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    return f"{max(1, size_bytes // 1024)} KB"


class SettingsPage(QWidget):
    reminder_enabled_changed = Signal(bool)
    test_reminder_requested = Signal()
    data_restored = Signal()
    reopen_onboarding_requested = Signal()
    # v1.2：减少界面动效
    reduce_motion_changed = Signal(bool)
    taxonomy_changed = Signal()

    def __init__(
        self,
        settings_store: SettingsStore,
        parent: QWidget | None = None,
        scale_manager: UiScaleManager | None = None,
        backup_service=None,
        restore_service=None,
        schema_version: int | None = None,
        startup_service=None,
        taxonomy_service=None,
    ):
        super().__init__(parent)
        self._settings = settings_store
        self._scale_manager = scale_manager
        self._backup_service = backup_service
        self._restore_service = restore_service
        self._schema_version = schema_version
        self._startup_service = startup_service
        self._taxonomy_service = taxonomy_service
        self._build_ui()
        self.refresh()

    # ---------- 构建 ----------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel("设置")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        header.addStretch(1)
        if self._scale_manager is not None:
            header.addWidget(UiScaleControl(self._scale_manager))
        layout.addLayout(header)

        self._title_rule = PageTitleRule()
        layout.addWidget(self._title_rule)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, spx(6), 0)
        body.setSpacing(12)

        body.addWidget(self._build_appearance_card())
        body.addWidget(self._build_reminder_card())
        body.addWidget(self._build_tray_card())
        if self._taxonomy_service is not None:
            body.addWidget(self._build_taxonomy_card())
        if self._backup_service is not None:
            body.addWidget(self._build_data_card())
        body.addWidget(self._build_app_card())
        body.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 14)
        box.setSpacing(8)
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        box.addWidget(label)
        return card, box

    def _build_appearance_card(self) -> QFrame:
        card, box = self._card("外观")
        theme_label = QLabel("当前主题：Aure Journal（墨绿书封 · 牛皮纸内页）")
        theme_label.setObjectName("mutedLabel")
        box.addWidget(theme_label)
        if self._scale_manager is not None:
            scale_row = QHBoxLayout()
            scale_row.addWidget(QLabel("UI 缩放"))
            scale_row.addWidget(UiScaleControl(self._scale_manager))
            scale_row.addStretch(1)
            box.addLayout(scale_row)
        else:
            hint = QLabel("UI 缩放入口位于每个页面右上角。")
            hint.setObjectName("faintLabel")
            box.addWidget(hint)
        # v1.2：减少界面动效（默认关闭）
        self._reduce_motion_check = QCheckBox(
            "减少界面动效（页面切换与提示直接显示，功能不受影响）"
        )
        self._reduce_motion_check.setChecked(
            self._settings.get_reduce_motion()
        )
        self._reduce_motion_check.toggled.connect(self._on_reduce_motion)
        box.addWidget(self._reduce_motion_check)
        return card

    def _build_reminder_card(self) -> QFrame:
        card, box = self._card("提醒")
        self._reminder_check = QCheckBox("启用截止提醒")
        self._reminder_check.setChecked(self._settings.get_reminder_enabled())
        self._reminder_check.toggled.connect(self._on_reminder_toggle)
        box.addWidget(self._reminder_check)
        runtime_hint = QLabel(_RUNTIME_HINT)
        runtime_hint.setObjectName("mutedLabel")
        runtime_hint.setWordWrap(True)
        box.addWidget(runtime_hint)
        rule_hint = QLabel(_RULE_HINT)
        rule_hint.setObjectName("faintLabel")
        rule_hint.setWordWrap(True)
        box.addWidget(rule_hint)
        test_row = QHBoxLayout()
        self._test_btn = QPushButton("发送测试提醒")
        self._test_btn.clicked.connect(self.test_reminder_requested.emit)
        self._test_btn.setEnabled(self._reminder_check.isChecked())
        test_row.addWidget(self._test_btn)
        self._test_hint = QLabel()
        self._test_hint.setObjectName("faintLabel")
        self._update_test_hint(self._reminder_check.isChecked())
        test_row.addWidget(self._test_hint)
        test_row.addStretch(1)
        box.addLayout(test_row)
        return card

    def _build_tray_card(self) -> QFrame:
        """v1.1：后台与托盘。"""
        card, box = self._card("后台与托盘")
        self._close_to_tray_check = QCheckBox(
            "关闭窗口时最小化到系统托盘（程序继续运行并提醒）"
        )
        self._close_to_tray_check.setChecked(
            self._settings.get_close_to_tray_enabled()
        )
        self._close_to_tray_check.toggled.connect(
            self._settings.set_close_to_tray_enabled
        )
        box.addWidget(self._close_to_tray_check)

        self._startup_check = QCheckBox(
            "\u5f00\u673a\u81ea\u52a8\u542f\u52a8 Aure_Schedule"
        )
        self._startup_check.setEnabled(self._startup_service is not None)
        self._startup_check.toggled.connect(self._on_startup_toggled)
        box.addWidget(self._startup_check)
        self._startup_hint = QLabel("")
        self._startup_hint.setObjectName("faintLabel")
        self._startup_hint.setWordWrap(True)
        self._startup_hint.setVisible(True)
        box.addWidget(self._startup_hint)

        limit_hint = QLabel(_TRAY_LIMIT_HINT)
        limit_hint.setObjectName("mutedLabel")
        limit_hint.setWordWrap(True)
        box.addWidget(limit_hint)

        self._tray_unavailable_label = QLabel(_TRAY_UNAVAILABLE_HINT)
        self._tray_unavailable_label.setObjectName("mutedLabel")
        self._tray_unavailable_label.setWordWrap(True)
        self._tray_unavailable_label.setVisible(False)
        box.addWidget(self._tray_unavailable_label)

        hint_row = QHBoxLayout()
        self._reset_tray_hint_btn = QPushButton("重新显示托盘提示")
        self._reset_tray_hint_btn.clicked.connect(self._on_reset_tray_hint)
        hint_row.addWidget(self._reset_tray_hint_btn)
        self._tray_hint_feedback = QLabel("")
        self._tray_hint_feedback.setObjectName("faintLabel")
        hint_row.addWidget(self._tray_hint_feedback)
        hint_row.addStretch(1)
        box.addLayout(hint_row)
        return card

    def _build_data_card(self) -> QFrame:
        card, box = self._card("数据")
        dir_row = QHBoxLayout()
        dir_label = QLabel(f"用户数据目录：{get_user_data_dir()}")
        dir_label.setObjectName("mutedLabel")
        dir_label.setWordWrap(True)
        dir_row.addWidget(dir_label, 1)
        open_dir_btn = QPushButton("打开数据目录")
        open_dir_btn.clicked.connect(
            lambda: open_directory(get_user_data_dir())
        )
        dir_row.addWidget(open_dir_btn)
        box.addLayout(dir_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(7)
        self._backup_btn = QPushButton("手动备份")
        self._backup_btn.setProperty("buttonStyle", "primary")
        self._backup_btn.clicked.connect(self._on_manual_backup)
        action_row.addWidget(self._backup_btn)
        self._restore_btn = QPushButton("恢复备份……")
        self._restore_btn.clicked.connect(self._on_restore)
        self._restore_btn.setEnabled(self._restore_service is not None)
        action_row.addWidget(self._restore_btn)
        action_row.addStretch(1)
        box.addLayout(action_row)

        self._auto_backup_check = QCheckBox(
            "启用自动备份（每次启动检查，距上次超过 24 小时自动备份，"
            "最多保留 7 份）"
        )
        self._auto_backup_check.setChecked(
            self._settings.get_auto_backup_enabled()
        )
        self._auto_backup_check.toggled.connect(
            self._settings.set_auto_backup_enabled
        )
        box.addWidget(self._auto_backup_check)

        self._backup_status = QLabel()
        self._backup_status.setObjectName("faintLabel")
        self._backup_status.setWordWrap(True)
        box.addWidget(self._backup_status)

        recent_title = QLabel("最近备份")
        recent_title.setObjectName("mutedLabel")
        box.addWidget(recent_title)
        recent_container = QWidget()
        self._recent_box = QVBoxLayout(recent_container)
        self._recent_box.setContentsMargins(0, 0, 0, 0)
        self._recent_box.setSpacing(2)
        box.addWidget(recent_container)
        return card

    def _build_taxonomy_card(self) -> QFrame:
        card, box = self._card("分类与标签")
        hint = QLabel(
            "集中创建、重命名和删除分类与标签；删除不会移除任务或目标。"
        )
        hint.setObjectName("mutedLabel")
        hint.setWordWrap(True)
        box.addWidget(hint)
        row = QHBoxLayout()
        manage_btn = QPushButton("管理分类与标签……")
        manage_btn.setObjectName("manageTaxonomyButton")
        manage_btn.clicked.connect(self._on_manage_taxonomy)
        row.addWidget(manage_btn)
        row.addStretch(1)
        box.addLayout(row)
        return card

    def _build_app_card(self) -> QFrame:
        card, box = self._card("应用")
        onboarding_row = QHBoxLayout()
        self._onboarding_label = QLabel()
        self._onboarding_label.setObjectName("mutedLabel")
        onboarding_row.addWidget(self._onboarding_label)
        reopen_btn = QPushButton("重新打开引导")
        reopen_btn.clicked.connect(self.reopen_onboarding_requested.emit)
        onboarding_row.addWidget(reopen_btn)
        onboarding_row.addStretch(1)
        box.addLayout(onboarding_row)

        misc_row = QHBoxLayout()
        misc_row.setSpacing(7)
        logs_btn = QPushButton("打开日志目录")
        logs_btn.clicked.connect(lambda: open_directory(get_logs_dir()))
        misc_row.addWidget(logs_btn)
        about_btn = QPushButton("关于 Aure Schedule")
        about_btn.clicked.connect(self._on_about)
        misc_row.addWidget(about_btn)
        misc_row.addStretch(1)
        box.addLayout(misc_row)
        return card

    # ---------- 刷新 ----------

    def refresh(self) -> None:
        self._onboarding_label.setText(
            "首次启动引导：已完成"
            if self._settings.get_onboarding_completed()
            else "首次启动引导：未完成"
        )
        self._sync_startup_state()
        if self._backup_service is None:
            return
        status_parts = []
        last_auto = self._settings.get_last_auto_backup_at()
        if last_auto:
            status_parts.append(f"最近自动备份：{last_auto}")
        error = getattr(self._backup_service, "last_auto_backup_error", None)
        if error:
            status_parts.append(f"最近自动备份错误：{error}")
        self._backup_status.setText(
            " · ".join(status_parts) if status_parts else "尚未进行自动备份。"
        )
        self._rebuild_recent_backups()

    def _rebuild_recent_backups(self) -> None:
        while self._recent_box.count():
            item = self._recent_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        backups = self._backup_service.list_backups(limit=5)
        if not backups:
            empty = QLabel("暂无备份。")
            empty.setObjectName("faintLabel")
            self._recent_box.addWidget(empty)
            return
        for info in backups:
            row = QWidget()
            row_box = QHBoxLayout(row)
            row_box.setContentsMargins(0, 0, 0, 0)
            row_box.setSpacing(8)
            kind = "自动" if info.kind == "auto" else "手动"
            label = QLabel(
                f"{info.path.name} · {info.created_at:%Y-%m-%d %H:%M} · "
                f"{_format_size(info.size_bytes)} · v{info.app_version} · {kind}"
            )
            label.setObjectName("faintLabel")
            row_box.addWidget(label, 1)
            open_btn = QPushButton("打开所在文件夹")
            open_btn.setObjectName("linkButton")
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.clicked.connect(
                lambda _checked=False, p=info.path: open_directory(p.parent)
            )
            row_box.addWidget(open_btn)
            self._recent_box.addWidget(row)

    # ---------- 提醒 ----------

    def _on_reminder_toggle(self, checked: bool) -> None:
        self._settings.set_reminder_enabled(checked)
        self._test_btn.setEnabled(checked)
        self._update_test_hint(checked)
        self.reminder_enabled_changed.emit(checked)

    def _update_test_hint(self, checked: bool) -> None:
        self._test_hint.setText(
            "" if checked else "提醒已关闭，测试提醒不可用。"
        )

    def _on_reduce_motion(self, checked: bool) -> None:
        self._settings.set_reduce_motion(checked)
        self.reduce_motion_changed.emit(checked)

    # ---------- 后台与托盘（v1.1） ----------

    def set_tray_available(self, available: bool) -> None:
        """主窗口托盘初始化后调用；不可用时禁用勾选并显示降级说明。"""
        available = bool(available)
        self._tray_unavailable_label.setVisible(not available)
        self._close_to_tray_check.setEnabled(available)
        self._reset_tray_hint_btn.setEnabled(available)

    def _sync_startup_state(self) -> None:
        """Refresh the checkbox from the real Windows registry state."""
        if self._startup_service is None:
            blocker = QSignalBlocker(self._startup_check)
            self._startup_check.setChecked(False)
            del blocker
            self._startup_check.setEnabled(False)
            self._startup_hint.setText(
                "\u5f53\u524d\u73af\u5883\u4e0d\u652f\u6301 Windows "
                "\u5f00\u673a\u81ea\u52a8\u542f\u52a8\u3002"
            )
            return
        try:
            status = self._startup_service.get_status()
        except StartupServiceError as exc:
            blocker = QSignalBlocker(self._startup_check)
            self._startup_check.setChecked(False)
            del blocker
            self._startup_check.setEnabled(False)
            self._startup_hint.setText(str(exc))
            return

        blocker = QSignalBlocker(self._startup_check)
        self._startup_check.setChecked(status is StartupStatus.ENABLED)
        del blocker
        self._startup_check.setEnabled(True)
        if status is StartupStatus.STALE:
            self._startup_hint.setText(
                "\u68c0\u6d4b\u5230\u65e7\u542f\u52a8\u8def\u5f84\uff0c"
                "\u8bf7\u91cd\u65b0\u52fe\u9009\u4ee5\u66f4\u65b0\u3002"
            )
        elif status is StartupStatus.ENABLED:
            self._startup_hint.setText(
                "\u5df2\u4e0e Windows \u5f53\u524d\u542f\u52a8\u9879\u540c\u6b65\u3002"
            )
        else:
            self._startup_hint.setText(
                "\u5f53\u524d\u672a\u8bbe\u7f6e\u5f00\u673a\u81ea\u52a8\u542f\u52a8\u3002"
            )

    def _on_startup_toggled(self, checked: bool) -> None:
        if self._startup_service is None:
            return
        try:
            if checked:
                self._startup_service.enable()
            else:
                self._startup_service.disable()
        except StartupServiceError as exc:
            QMessageBox.warning(self, "\u8bbe\u7f6e\u5931\u8d25", str(exc))
        self._sync_startup_state()

    def _on_reset_tray_hint(self) -> None:
        self._settings.set_tray_close_hint_shown(False)
        self._tray_hint_feedback.setText("已重置，下次最小化到托盘时会再次提示。")

    # ---------- 备份 / 恢复 ----------

    def _on_manual_backup(self) -> None:
        try:
            path = self._backup_service.create_backup(kind="manual")
        except BackupError as exc:
            QMessageBox.warning(self, "备份失败", str(exc))
            return
        self.refresh()
        QMessageBox.information(
            self, "备份完成", f"备份已保存到：\n{path}"
        )

    def _pick_backup_file(self) -> str | None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "选择备份文件",
            str(self._backup_service.manual_dir),
            "Aure Schedule 备份 (*.zip)",
        )
        return path or None

    def _confirm_restore(self) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("恢复备份")
        box.setText(_RESTORE_WARNING)
        restore_btn = box.addButton(
            "恢复并替换当前数据", QMessageBox.ButtonRole.AcceptRole
        )
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.exec()
        return box.clickedButton() is restore_btn

    def _on_restore(self) -> None:
        if self._restore_service is None:
            return
        path = self._pick_backup_file()
        if not path:
            return
        try:
            self._restore_service.validate_backup(path)
        except BackupError as exc:
            QMessageBox.warning(self, "无法恢复", str(exc))
            return
        if not self._confirm_restore():
            return
        try:
            rollback = self._restore_service.restore_backup(path)
        except BackupError as exc:
            QMessageBox.warning(self, "恢复失败", str(exc))
            self.refresh()
            return
        self.refresh()
        self.data_restored.emit()
        QMessageBox.information(
            self, "恢复完成",
            "备份已恢复。建议重启应用以确保所有页面完全刷新。\n"
            f"恢复前数据的回滚备份：\n{rollback}",
        )

    # ---------- 其他 ----------

    def _on_about(self) -> None:
        AboutDialog(self._schema_version, parent=self).exec()

    def _on_manage_taxonomy(self) -> None:
        if self._taxonomy_service is None:
            return
        dialog = TaxonomyManagerDialog(self._taxonomy_service, parent=self)
        dialog.taxonomy_changed.connect(self.taxonomy_changed.emit)
        dialog.exec()

    def apply_ui_scale(self) -> None:
        self._title_rule.apply_ui_scale()
