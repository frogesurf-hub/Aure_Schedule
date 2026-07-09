"""关于 Aure Schedule 对话框（v1.0）：版本、路径与可复制诊断信息。"""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.config.paths import get_logs_dir, get_user_data_dir
from app.ui.scaling import spx
from app.utils.diagnostics import format_diagnostics


def open_directory(path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class AboutDialog(QDialog):
    def __init__(
        self,
        schema_version: int | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._schema_version = schema_version
        self.setWindowTitle("关于 Aure Schedule")
        self.setModal(True)
        self.setMinimumWidth(spx(430))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        title = QLabel("Aure Schedule")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        subtitle = QLabel("欧式手记风格的本地日程管理")
        subtitle.setObjectName("mutedLabel")
        layout.addWidget(subtitle)

        info = QLabel(
            f"版本：{__version__}\n"
            f"数据库 schema：v{schema_version if schema_version else '?'}\n"
            f"主题：Aure Journal\n"
            f"数据目录：{get_user_data_dir()}\n"
            "本应用的全部数据保存在本机，不做任何联网上传。"
        )
        info.setObjectName("mutedLabel")
        info.setWordWrap(True)
        layout.addWidget(info)

        self._copy_hint = QLabel()
        self._copy_hint.setObjectName("faintLabel")
        layout.addWidget(self._copy_hint)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        data_btn = QPushButton("打开数据目录")
        data_btn.clicked.connect(lambda: open_directory(get_user_data_dir()))
        logs_btn = QPushButton("打开日志目录")
        logs_btn.clicked.connect(lambda: open_directory(get_logs_dir()))
        self._copy_btn = QPushButton("复制诊断信息")
        self._copy_btn.clicked.connect(self._copy_diagnostics)
        buttons.addWidget(data_btn)
        buttons.addWidget(logs_btn)
        buttons.addWidget(self._copy_btn)
        buttons.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

    def _copy_diagnostics(self) -> None:
        text = format_diagnostics(self._schema_version)
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self._copy_hint.setText("诊断信息已复制到剪贴板。")
