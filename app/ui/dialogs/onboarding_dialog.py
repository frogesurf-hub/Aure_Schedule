"""首次启动引导（v1.0）：五页可跳过的功能介绍。

完成或跳过后写入 settings（onboarding_completed），
不创建任务、不修改任何业务数据。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config.settings import SettingsStore
from app.ui.scaling import spx

_PAGES: tuple[tuple[str, str], ...] = (
    (
        "欢迎使用 Aure Schedule",
        "一本放在书桌上的私人计划簿：任务、目标、日历、周期安排、"
        "提醒与每周复盘，全部保存在你自己的电脑上。",
    ),
    (
        "计划安排 ≠ 截止安排",
        "每个任务有两套时间：计划日期是“准备哪天做”，截止日期是"
        "“最晚必须完成”。逾期只看截止安排；日历月视图中可以直接"
        "拖动任务调整计划日期。",
    ),
    (
        "目标、依赖与周期任务",
        "任务可以关联到目标（年 / 学期 / 月 / 周），可以设置前置任务；"
        "每日 / 每周 / 每月的例行事务交给周期规则，自动生成的每一次"
        "都是独立任务，可单独完成、跳过或调整。",
    ),
    (
        "提醒、周总结与逾期复盘",
        "应用运行时会在启动、每天 23:00 和截止当天固定时段提醒你"
        "临近截止的任务；关闭窗口会最小化到系统托盘继续提醒，"
        "从托盘菜单才是真正退出。每周可在「周总结」回顾数据并写下"
        "复盘，「忏悔页」帮助整理逾期与延期的原因。",
    ),
    (
        "数据在本机，别忘了备份",
        "全部数据保存在本机用户目录，不会上传。可在「设置」页手动"
        "备份或开启每日自动备份，也可以从备份恢复数据。",
    ),
)


class OnboardingDialog(QDialog):
    """完成或跳过时把 onboarding_completed 写入 settings。"""

    def __init__(
        self,
        settings_store: SettingsStore,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._settings = settings_store
        self.setWindowTitle("欢迎使用 Aure Schedule")
        self.setModal(True)
        self.setMinimumSize(spx(460), spx(300))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(12)

        self._stack = QStackedWidget()
        for title, body in _PAGES:
            page = QWidget()
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(10)
            title_label = QLabel(title)
            title_label.setObjectName("pageTitle")
            title_label.setWordWrap(True)
            body_label = QLabel(body)
            body_label.setObjectName("mutedLabel")
            body_label.setWordWrap(True)
            box.addWidget(title_label)
            box.addWidget(body_label)
            box.addStretch(1)
            self._stack.addWidget(page)
        layout.addWidget(self._stack, 1)

        self._step_label = QLabel()
        self._step_label.setObjectName("faintLabel")
        self._step_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._step_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        self._skip_btn = QPushButton("跳过")
        self._skip_btn.clicked.connect(self._on_skip)
        buttons.addWidget(self._skip_btn)
        buttons.addStretch(1)
        self._back_btn = QPushButton("上一步")
        self._back_btn.clicked.connect(lambda: self._go(-1))
        buttons.addWidget(self._back_btn)
        self._next_btn = QPushButton("下一步")
        self._next_btn.setProperty("buttonStyle", "primary")
        self._next_btn.clicked.connect(self._on_next)
        buttons.addWidget(self._next_btn)
        layout.addLayout(buttons)
        self._sync_buttons()

    # ---------- 导航 ----------

    def _go(self, delta: int) -> None:
        index = self._stack.currentIndex() + delta
        self._stack.setCurrentIndex(max(0, min(self._stack.count() - 1, index)))
        self._sync_buttons()

    def _on_next(self) -> None:
        if self._stack.currentIndex() >= self._stack.count() - 1:
            self._finish()
        else:
            self._go(1)

    def _sync_buttons(self) -> None:
        index = self._stack.currentIndex()
        total = self._stack.count()
        self._back_btn.setEnabled(index > 0)
        self._next_btn.setText("完成" if index == total - 1 else "下一步")
        self._step_label.setText(f"{index + 1} / {total}")

    # ---------- 完成 / 跳过 ----------

    def _finish(self) -> None:
        self._settings.set_onboarding_completed(True)
        self.accept()

    def _on_skip(self) -> None:
        self._settings.set_onboarding_completed(True)
        self.reject()
