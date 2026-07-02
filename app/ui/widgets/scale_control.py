"""页面右上角的全局 UI 缩放控件：A− ━━●━━ A+ 110%。

所有页面复用同一个 UiScaleManager，任何入口调整后全局同步。
拖动滑条期间只预览数值，松手后一次性应用（避免频繁重建样式表）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSlider,
    QToolTip,
    QWidget,
)

from app.config.settings import (
    UI_SCALE_MAX,
    UI_SCALE_MIN,
    UI_SCALE_STEP,
    clamp_ui_scale,
    parse_ui_scale,
)
from app.ui.scaling import UiScaleManager, spx


class UiScaleControl(QWidget):
    def __init__(self, manager: UiScaleManager, parent: QWidget | None = None):
        super().__init__(parent)
        self._manager = manager
        self.setObjectName("uiScaleControl")
        self.setToolTip("界面缩放（80% ~ 160%）")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(spx(4))

        self._minus_btn = QPushButton("A−")
        self._minus_btn.setObjectName("scaleButton")
        self._minus_btn.setToolTip("缩小 5%")
        self._minus_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._minus_btn.clicked.connect(self._manager.step_down)
        layout.addWidget(self._minus_btn)

        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(UI_SCALE_MIN, UI_SCALE_MAX)
        self._slider.setSingleStep(UI_SCALE_STEP)
        self._slider.setPageStep(UI_SCALE_STEP)
        # 拖动期间不触发 valueChanged，松手后一次性应用
        self._slider.setTracking(False)
        self._slider.valueChanged.connect(self._on_slider_value)
        self._slider.sliderMoved.connect(self._on_slider_preview)
        layout.addWidget(self._slider)

        self._plus_btn = QPushButton("A+")
        self._plus_btn.setObjectName("scaleButton")
        self._plus_btn.setToolTip("放大 5%")
        self._plus_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._plus_btn.clicked.connect(self._manager.step_up)
        layout.addWidget(self._plus_btn)

        self._input = QLineEdit()
        self._input.setObjectName("scaleInput")
        self._input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._input.setFixedWidth(spx(48))
        self._input.setToolTip("输入 80~160 的百分比，回车应用")
        self._input.editingFinished.connect(self._on_input_committed)
        layout.addWidget(self._input)

        self._manager.scale_changed.connect(self._sync)
        self._sync(self._manager.percent)

    # ---------- 同步 ----------

    def _sync(self, percent: int) -> None:
        self._slider.blockSignals(True)
        self._slider.setValue(percent)
        self._slider.blockSignals(False)
        self._input.setText(f"{percent}%")
        self._input.setFixedWidth(spx(48))

    # ---------- 交互 ----------

    def _on_slider_preview(self, value: int) -> None:
        self._input.setText(f"{self._snap(value)}%")

    def _on_slider_value(self, value: int) -> None:
        applied = self._manager.set_percent(self._snap(value))
        if applied != value:
            self._sync(applied)

    @staticmethod
    def _snap(value: int) -> int:
        """滑条值对齐到 5% 步进。"""
        return clamp_ui_scale(round(value / UI_SCALE_STEP) * UI_SCALE_STEP)

    def _on_input_committed(self) -> None:
        text = self._input.text()
        parsed = parse_ui_scale(text)
        if parsed is None:
            # 非法输入：恢复上一个有效值，给轻量提示
            self._sync(self._manager.percent)
            QToolTip.showText(
                self._input.mapToGlobal(self._input.rect().bottomLeft()),
                "请输入 80 ~ 160 之间的百分比",
                self._input,
            )
            return
        clamped = clamp_ui_scale(parsed)
        if clamped != parsed:
            QToolTip.showText(
                self._input.mapToGlobal(self._input.rect().bottomLeft()),
                f"缩放范围为 {UI_SCALE_MIN}% ~ {UI_SCALE_MAX}%，已调整为 {clamped}%",
                self._input,
            )
        self._manager.set_percent(clamped)
        self._sync(self._manager.percent)
