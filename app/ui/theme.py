"""深色星空主题：集中定义配色 token、基准尺寸与全局 QSS 生成。

风格约束：深蓝黑背景、深灰蓝卡片、低饱和蓝紫强调色；
无大面积背景图、无复杂动画、无高饱和霓虹。

v0.4.1：
- 整体小幅提亮、增强对比度与层级；
- QSS 中所有 px 均为 100% 基准值，build_stylesheet(factor) 按全局
  缩放倍率从基准重新生成（不累乘）；
- 任务重要性行背景与强调色在此集中定义。
"""
from __future__ import annotations

import re

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from app.models.task import TaskViewStatus

# 基础配色（v0.4.1 提亮后）
COLOR_BG = "#0E1424"            # 窗口背景（深蓝黑，略提亮）
COLOR_SIDEBAR = "#111A2D"       # 侧栏背景
COLOR_CARD = "#182136"          # 卡片背景（深灰蓝）
COLOR_CARD_BORDER = "#2C3757"   # 卡片描边
COLOR_INPUT_BG = "#131C30"      # 输入控件背景
COLOR_TEXT = "#EAEEF9"          # 主文字
COLOR_TEXT_MUTED = "#9BA5C2"    # 次级文字
COLOR_TEXT_FAINT = "#78829F"    # 弱化文字
COLOR_TEXT_COMPLETED = "#6B7591"  # 已完成任务降噪文字
COLOR_ACCENT = "#8490E0"        # 低饱和蓝紫强调
COLOR_ACCENT_SOFT = "#B6BFF4"   # 强调色亮部
COLOR_PRIMARY = "#5361C8"       # 主按钮
COLOR_PRIMARY_HOVER = "#6472D8"
COLOR_WAITING = "#D2B378"       # 等待前置任务提示（低饱和琥珀）
COLOR_OVERDUE_TEXT = "#D998A5"  # 逾期强调（克制深红）
COLOR_DELAYED_TEXT = "#9CA6E4"  # 已延期强调

# 任务重要性视觉层级：只用行底色表达，不给文字上色；
# 状态颜色优先于重要性颜色（已完成降噪、已逾期深红保持不变）。
_IMPORTANCE_ROW_TINTS: dict[int, tuple[int, int, int, int]] = {
    5: (218, 168, 92, 74),    # 暖金背景，明显抓眼但不刺眼
    4: (200, 156, 104, 52),   # 柔和琥珀
    3: (132, 144, 224, 34),   # 中性蓝紫
    2: (155, 165, 194, 20),   # 淡灰蓝
    # 1 星：无背景，接近普通任务行
}


def importance_row_background(
    importance: int, view_status: TaskViewStatus
) -> QColor | None:
    """任务行的重要性弱背景。

    状态优先：已完成行保持降噪、已逾期行保留逾期底色，
    两者都不叠加重要性背景；已延期与普通未完成允许弱背景。
    """
    if view_status in (TaskViewStatus.COMPLETED, TaskViewStatus.OVERDUE):
        return None
    tint = _IMPORTANCE_ROW_TINTS.get(importance)
    return QColor(*tint) if tint else None


# ---------- 全局 QSS（所有 px 为 100% 基准值） ----------

_QSS = """
QWidget {
    color: @text;
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog, QMessageBox { background-color: @bg; }

/* ---------- 侧栏导航 ---------- */
#navSidebar { background-color: @sidebar; border-right: 1px solid #26314E; }
#appTitle { font-size: 17px; font-weight: 600; letter-spacing: 1px; background: transparent; }
#appSubtitle { font-size: 11px; color: @faint; letter-spacing: 3px; background: transparent; }
#versionLabel { font-size: 11px; color: @faint; background: transparent; }
#navList { background: transparent; border: none; outline: none; }
#navList::item {
    height: 36px; padding-left: 12px; margin: 2px 10px;
    border-radius: 8px; color: #A9B2CC;
}
#navList::item:hover { background-color: rgba(132, 144, 224, 0.14); color: #D3D9F0; }
#navList::item:selected {
    background-color: rgba(132, 144, 224, 0.26);
    color: @accentSoft;
}

/* ---------- 文本层级 ---------- */
#pageTitle { font-size: 20px; font-weight: 600; }
#sectionTitle { font-size: 14px; font-weight: 600; color: #C6CDE6; }
#mutedLabel { color: @muted; }
#faintLabel { color: @faint; }
#emptyLabel { color: @faint; }
#statValue { font-size: 26px; font-weight: 700; color: @accentSoft; }
#statCaption { color: @muted; font-size: 12px; }
#placeholderGlyph { font-size: 34px; color: #49557E; }

/* ---------- 卡片 ---------- */
QFrame#card, QFrame#statCard {
    background-color: @card;
    border: 1px solid @cardBorder;
    border-radius: 12px;
}
QFrame#overdueCard {
    background-color: rgba(84, 32, 47, 0.52);
    border: 1px solid #74424F;
    border-radius: 12px;
}
#overdueTitle { color: #DBA6B1; font-size: 14px; font-weight: 600; }
#overdueMeta { color: #C48F9A; }
QFrame#overdueRow {
    background-color: rgba(112, 45, 61, 0.26);
    border: none; border-bottom: 1px solid #5E3A48;
}
QFrame#upcomingRow, QFrame#goalOverviewRow {
    background: transparent; border: none; border-bottom: 1px solid #232E4C;
}

/* 任务重要性渐进层级（仅任务行；目标行不适用） */
QFrame#upcomingRow[importanceLevel="5"] {
    background-color: rgba(214, 168, 96, 0.11);
    border-left: 3px solid rgba(222, 178, 108, 0.70);
}
QFrame#upcomingRow[importanceLevel="4"] {
    background-color: rgba(196, 155, 106, 0.08);
    border-left: 3px solid rgba(206, 166, 118, 0.48);
}
QFrame#upcomingRow[importanceLevel="3"] {
    border-left: 3px solid rgba(132, 144, 224, 0.40);
}
QFrame#upcomingRow[importanceLevel="2"] {
    border-left: 3px solid rgba(155, 165, 194, 0.22);
}

#goalTypeLabel { color: #B4BDF0; font-size: 12px; font-weight: 600; }
#waitingBadge {
    color: #D2B378; background-color: rgba(210, 179, 120, 0.12);
    border: 1px solid rgba(210, 179, 120, 0.40);
    border-radius: 8px; padding: 1px 8px; font-size: 11px;
}
QGraphicsView#dependencyGraph {
    background: transparent;
    border: 1px solid @cardBorder; border-radius: 10px;
}
QGroupBox {
    border: 1px solid @cardBorder; border-radius: 9px;
    margin-top: 10px; padding: 12px 8px 8px 8px; color: @muted;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }

/* ---------- 按钮 ---------- */
QPushButton {
    background-color: #212B47; border: 1px solid #39456B;
    border-radius: 8px; padding: 7px 16px; color: #E2E7F4;
}
QPushButton:hover { background-color: #2A3555; border-color: #4A5782; }
QPushButton:pressed { background-color: #1B2338; }
QPushButton:disabled { background-color: #161D30; border-color: #232C45; color: #5E6883; }
QPushButton:focus { border-color: @accent; }
QPushButton[buttonStyle="primary"] {
    background-color: @primary; border-color: #6572D6;
    color: #F4F6FE; font-weight: 600;
}
QPushButton[buttonStyle="primary"]:hover { background-color: @primaryHover; border-color: #7684E4; }
QPushButton[buttonStyle="primary"]:pressed { background-color: #4550AC; }
QPushButton[buttonStyle="primary"]:disabled { background-color: #303A6E; border-color: #303A6E; color: #99A0CC; }
QPushButton[buttonStyle="danger"] { background: transparent; border-color: #6B4450; color: #D998A5; }
QPushButton[buttonStyle="danger"]:hover { background-color: rgba(190, 98, 110, 0.14); border-color: #8A5462; }
QPushButton[buttonStyle="danger"]:disabled { background: transparent; border-color: #3A2C34; color: #745B64; }

/* ---------- 页面缩放控件（低调、悬停增强） ---------- */
#uiScaleControl { background: transparent; }
#uiScaleControl QLabel { color: @faint; font-size: 12px; }
QPushButton#scaleButton {
    background: transparent; border: 1px solid transparent;
    border-radius: 6px; padding: 1px 6px; min-width: 22px;
    color: @faint; font-size: 12px; font-weight: 600;
}
QPushButton#scaleButton:hover {
    color: @accentSoft; border-color: #39456B;
    background-color: rgba(132, 144, 224, 0.10);
}
QPushButton#scaleButton:pressed { background-color: rgba(132, 144, 224, 0.18); }
QLineEdit#scaleInput {
    background-color: transparent; border: 1px solid transparent;
    border-radius: 6px; padding: 1px 4px; color: @faint; font-size: 12px;
}
QLineEdit#scaleInput:hover { border-color: #39456B; color: @muted; }
QLineEdit#scaleInput:focus { border-color: @accent; background-color: @input; color: @text; }
#uiScaleControl QSlider { min-width: 96px; max-width: 128px; }
#uiScaleControl QSlider::groove:horizontal {
    height: 4px; border-radius: 2px; background: #2A3453;
}
#uiScaleControl QSlider::sub-page:horizontal { background: #4A5688; border-radius: 2px; }
#uiScaleControl QSlider::handle:horizontal {
    width: 12px; height: 12px; margin: -4px 0;
    border-radius: 6px; background: #8892CE; border: none;
}
#uiScaleControl QSlider::handle:horizontal:hover { background: @accentSoft; }

/* ---------- 输入控件 ---------- */
QLineEdit, QTextEdit, QDateEdit, QTimeEdit, QComboBox, QSpinBox {
    background-color: @input; border: 1px solid #33405F;
    border-radius: 8px; padding: 6px 10px;
    selection-background-color: @primary;
}
QLineEdit:focus, QTextEdit:focus, QDateEdit:focus, QTimeEdit:focus, QSpinBox:focus { border-color: #6673D4; }
QLineEdit:disabled, QTimeEdit:disabled { color: #5E6883; background-color: #111828; }

/* 下拉框：整块区域可点击，命中区域清晰、悬停有反馈；
   min-width 防止布局拥挤时文字被压没 */
QComboBox { min-height: 22px; min-width: 86px; }
QComboBox:hover { background-color: #182238; border-color: #48598A; }
QComboBox:focus { border-color: #6673D4; }
QComboBox:on { background-color: #182238; border-color: #6673D4; }
QComboBox::drop-down {
    border: none; width: 26px;
    subcontrol-origin: padding; subcontrol-position: center right;
}
QComboBox::down-arrow, QDateEdit::down-arrow {
    image: none; width: 0; height: 0; margin-right: 8px;
    border-left: 5px solid transparent; border-right: 5px solid transparent;
    border-top: 6px solid #9BA5C2;
}
QComboBox::down-arrow:on { border-top-color: @accentSoft; }
QComboBox QAbstractItemView {
    background-color: @card; border: 1px solid #3B4870;
    selection-background-color: #33406B; selection-color: @text; outline: none;
    padding: 4px;
}
QComboBox QAbstractItemView::item {
    min-height: 26px; padding: 3px 8px; border-radius: 5px;
}
QDateEdit::drop-down { border: none; width: 26px; }
QTimeEdit::up-button, QTimeEdit::down-button, QSpinBox::up-button, QSpinBox::down-button {
    background: transparent; border: none; width: 16px;
}
QTimeEdit::up-arrow, QSpinBox::up-arrow {
    image: none; width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-bottom: 5px solid #9BA5C2;
}
QTimeEdit::down-arrow, QSpinBox::down-arrow {
    image: none; width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid #9BA5C2;
}
QCheckBox { spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid #39456B;
    border-radius: 4px; background-color: @input;
}
QCheckBox::indicator:hover { border-color: #4A5782; }
QCheckBox::indicator:checked { background-color: @primary; border-color: @primary; }

/* ---------- 表格 ---------- */
QTableWidget {
    background-color: #121A2D; alternate-background-color: #172136;
    border: 1px solid @cardBorder; border-radius: 10px;
    gridline-color: transparent;
}
/* 注意：不要给 ::item 加 hover 背景——QSS 一旦接管 item 悬停绘制，
   会连带忽略代码里 setBackground 的逾期底色与重要性弱背景。 */
QTableWidget::item { padding: 4px 8px; border: none; }
QTableWidget::item:selected {
    background-color: rgba(126, 138, 226, 0.34); color: #F0F3FC;
}
QHeaderView::section {
    background-color: #1B2440; color: #B7C0DC; border: none;
    border-bottom: 1px solid #344063; border-right: 1px solid #222C49;
    padding: 8px; font-weight: 600;
}
QTableCornerButton::section { background-color: #1B2440; border: none; }

/* ---------- 进度条 / 滚动条 ---------- */
QProgressBar {
    background-color: @input; border: 1px solid #33405F;
    border-radius: 6px; min-height: 12px; max-height: 12px;
}
QProgressBar::chunk { background-color: #6673D4; border-radius: 5px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #39456B; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #4A5782; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #39456B; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }

/* ---------- 日历弹窗 / 提示 ---------- */
QCalendarWidget QWidget#qt_calendar_navigationbar { background-color: #1B2440; }
QCalendarWidget QToolButton {
    background: transparent; color: @text; border-radius: 6px; padding: 4px 8px;
}
QCalendarWidget QToolButton:hover { background-color: #2A3555; }
QCalendarWidget QMenu { background-color: @card; color: @text; }
QCalendarWidget QSpinBox { background-color: @input; color: @text; }
QCalendarWidget QAbstractItemView:enabled {
    background-color: @card; color: @text;
    selection-background-color: @primary; selection-color: #F4F6FE; outline: none;
}
QCalendarWidget QAbstractItemView:disabled { color: #5E6883; }
QToolTip { background-color: @card; color: @text; border: 1px solid #3B4870; padding: 4px 8px; }
QMessageBox QLabel { color: @text; background: transparent; }
"""

_TOKENS = {
    "@accentSoft": COLOR_ACCENT_SOFT,
    "@accent": COLOR_ACCENT,
    "@primaryHover": COLOR_PRIMARY_HOVER,
    "@primary": COLOR_PRIMARY,
    "@cardBorder": COLOR_CARD_BORDER,
    "@card": COLOR_CARD,
    "@sidebar": COLOR_SIDEBAR,
    "@bg": COLOR_BG,
    "@input": COLOR_INPUT_BG,
    "@text": COLOR_TEXT,
    "@muted": COLOR_TEXT_MUTED,
    "@faint": COLOR_TEXT_FAINT,
}

_PX_PATTERN = re.compile(r"(-?\d+(?:\.\d+)?)px")


def _scale_qss_px(qss: str, factor: float) -> str:
    """把 QSS 中的基准 px 值按倍率整体换算（最小 1px，负值同步缩放）。"""

    def _replace(match: re.Match) -> str:
        base = float(match.group(1))
        if base == 0:
            return "0px"
        scaled = round(base * factor)
        if base > 0:
            scaled = max(1, scaled)
        else:
            scaled = min(-1, scaled)
        return f"{scaled}px"

    return _PX_PATTERN.sub(_replace, qss)


def build_stylesheet(scale: float | None = None) -> str:
    """按缩放倍率从基准 QSS 生成样式表；不传倍率时使用全局当前值。"""
    if scale is None:
        from app.ui.scaling import current_scale_factor

        scale = current_scale_factor()
    qss = _QSS
    for token in sorted(_TOKENS, key=len, reverse=True):
        qss = qss.replace(token, _TOKENS[token])
    return _scale_qss_px(qss, scale)


def apply_theme(app: QApplication, scale: float | None = None) -> None:
    app.setStyleSheet(build_stylesheet(scale))
