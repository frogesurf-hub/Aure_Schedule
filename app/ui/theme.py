"""深色星空主题：集中定义配色与全局 QSS。

风格约束：深蓝黑背景、深灰蓝卡片、低饱和蓝紫强调色；
无大面积背景图、无复杂动画、无高饱和霓虹。
"""
from __future__ import annotations

from PySide6.QtWidgets import QApplication

# 基础配色
COLOR_BG = "#0B101D"            # 窗口背景（深蓝黑）
COLOR_SIDEBAR = "#0D1424"       # 侧栏背景
COLOR_CARD = "#141B2E"          # 卡片背景（深灰蓝）
COLOR_CARD_BORDER = "#232D49"   # 卡片描边
COLOR_INPUT_BG = "#101828"      # 输入控件背景
COLOR_TEXT = "#E4E8F4"          # 主文字
COLOR_TEXT_MUTED = "#8B94B0"    # 次级文字
COLOR_TEXT_FAINT = "#66708C"    # 弱化文字
COLOR_TEXT_COMPLETED = "#5F6884"  # 已完成任务降噪文字
COLOR_ACCENT = "#7B87D9"        # 低饱和蓝紫强调
COLOR_ACCENT_SOFT = "#AEB8F0"   # 强调色亮部
COLOR_PRIMARY = "#4A56B8"       # 主按钮
COLOR_PRIMARY_HOVER = "#5563CC"
COLOR_WAITING = "#C9A96E"       # 等待前置任务提示（低饱和琥珀）
COLOR_OVERDUE_TEXT = "#D08A97"  # 逾期强调（克制深红）
COLOR_DELAYED_TEXT = "#929CDC"  # 已延期强调

_QSS = """
QWidget {
    color: @text;
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog, QMessageBox { background-color: @bg; }

/* ---------- 侧栏导航 ---------- */
#navSidebar { background-color: @sidebar; border-right: 1px solid #1B2438; }
#appTitle { font-size: 17px; font-weight: 600; letter-spacing: 1px; background: transparent; }
#appSubtitle { font-size: 11px; color: @faint; letter-spacing: 3px; background: transparent; }
#versionLabel { font-size: 11px; color: @faint; background: transparent; }
#navList { background: transparent; border: none; outline: none; }
#navList::item {
    height: 36px; padding-left: 12px; margin: 2px 10px;
    border-radius: 8px; color: #98A1BD;
}
#navList::item:hover { background-color: rgba(123, 135, 217, 0.10); color: #C9D0EA; }
#navList::item:selected { background-color: rgba(123, 135, 217, 0.20); color: @accentSoft; }

/* ---------- 文本层级 ---------- */
#pageTitle { font-size: 20px; font-weight: 600; }
#sectionTitle { font-size: 14px; font-weight: 600; color: #B9C1DC; }
#mutedLabel { color: @muted; }
#faintLabel { color: @faint; }
#emptyLabel { color: @faint; }
#statValue { font-size: 26px; font-weight: 700; color: @accentSoft; }
#statCaption { color: @muted; font-size: 12px; }
#placeholderGlyph { font-size: 34px; color: #3A4568; }

/* ---------- 卡片 ---------- */
QFrame#card, QFrame#statCard {
    background-color: @card;
    border: 1px solid @cardBorder;
    border-radius: 12px;
}
QFrame#overdueCard {
    background-color: rgba(72, 27, 40, 0.48);
    border: 1px solid #633849;
    border-radius: 12px;
}
#overdueTitle { color: #D19AA5; font-size: 14px; font-weight: 600; }
#overdueMeta { color: #B9828D; }
QFrame#overdueRow {
    background-color: rgba(98, 39, 53, 0.22);
    border: none; border-bottom: 1px solid #52303E;
}
QFrame#upcomingRow, QFrame#goalOverviewRow {
    background: transparent; border: none; border-bottom: 1px solid #1B2438;
}
#goalTypeLabel {
    color: #AAB4E8; font-size: 12px; font-weight: 600;
}
#waitingBadge {
    color: #C9A96E; background-color: rgba(201, 169, 110, 0.10);
    border: 1px solid rgba(201, 169, 110, 0.35);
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
    background-color: #1A2338; border: 1px solid #2B3554;
    border-radius: 8px; padding: 7px 16px; color: #D8DDEE;
}
QPushButton:hover { background-color: #212C46; border-color: #3A4671; }
QPushButton:pressed { background-color: #151D30; }
QPushButton:disabled { background-color: #131A2B; border-color: #1D2539; color: #525A75; }
QPushButton[buttonStyle="primary"] {
    background-color: @primary; border-color: @primary;
    color: #F2F4FE; font-weight: 600;
}
QPushButton[buttonStyle="primary"]:hover { background-color: @primaryHover; border-color: @primaryHover; }
QPushButton[buttonStyle="primary"]:pressed { background-color: #3F4AA3; }
QPushButton[buttonStyle="primary"]:disabled { background-color: #2A3161; border-color: #2A3161; color: #8F96C0; }
QPushButton[buttonStyle="danger"] { background: transparent; border-color: #5A3742; color: #D08C96; }
QPushButton[buttonStyle="danger"]:hover { background-color: rgba(176, 86, 94, 0.12); border-color: #7A4753; }
QPushButton[buttonStyle="danger"]:disabled { background: transparent; border-color: #33272E; color: #6B525A; }

/* ---------- 输入控件 ---------- */
QLineEdit, QTextEdit, QDateEdit, QTimeEdit, QComboBox, QSpinBox {
    background-color: @input; border: 1px solid #283252;
    border-radius: 8px; padding: 6px 10px;
    selection-background-color: @primary;
}
QLineEdit:focus, QTextEdit:focus, QDateEdit:focus, QTimeEdit:focus, QComboBox:focus { border-color: #5B68CE; }
QLineEdit:disabled, QTimeEdit:disabled { color: #525A75; background-color: #0E1524; }
QComboBox::drop-down, QDateEdit::drop-down { border: none; width: 22px; }
QComboBox::down-arrow, QDateEdit::down-arrow {
    image: none; width: 0; height: 0; margin-right: 8px;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid #8B94B0;
}
QComboBox QAbstractItemView {
    background-color: @card; border: 1px solid @cardBorder;
    selection-background-color: #26304E; selection-color: @text; outline: none;
}
QTimeEdit::up-button, QTimeEdit::down-button, QSpinBox::up-button, QSpinBox::down-button {
    background: transparent; border: none; width: 16px;
}
QTimeEdit::up-arrow, QSpinBox::up-arrow {
    image: none; width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-bottom: 5px solid #8B94B0;
}
QTimeEdit::down-arrow, QSpinBox::down-arrow {
    image: none; width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid #8B94B0;
}
QCheckBox { spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid #2B3554;
    border-radius: 4px; background-color: @input;
}
QCheckBox::indicator:hover { border-color: #3A4671; }
QCheckBox::indicator:checked { background-color: @primary; border-color: @primary; }

/* ---------- 表格 ---------- */
QTableWidget {
    background-color: #0F1626; alternate-background-color: #121A2C;
    border: 1px solid @cardBorder; border-radius: 10px;
    gridline-color: transparent;
}
QTableWidget::item { padding: 4px 8px; border: none; }
QTableWidget::item:selected { background-color: rgba(123, 135, 217, 0.18); color: @text; }
QHeaderView::section {
    background-color: #131B2F; color: @muted; border: none;
    border-bottom: 1px solid @cardBorder; padding: 8px; font-weight: 600;
}
QTableCornerButton::section { background-color: #131B2F; border: none; }

/* ---------- 进度条 / 滚动条 ---------- */
QProgressBar {
    background-color: @input; border: 1px solid #283252;
    border-radius: 6px; min-height: 12px; max-height: 12px;
}
QProgressBar::chunk { background-color: #5B68CE; border-radius: 5px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #2B3554; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #39456E; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #2B3554; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }

/* ---------- 日历弹窗 / 提示 ---------- */
QCalendarWidget QWidget#qt_calendar_navigationbar { background-color: #131B2F; }
QCalendarWidget QToolButton {
    background: transparent; color: @text; border-radius: 6px; padding: 4px 8px;
}
QCalendarWidget QToolButton:hover { background-color: #212C46; }
QCalendarWidget QMenu { background-color: @card; color: @text; }
QCalendarWidget QSpinBox { background-color: @input; color: @text; }
QCalendarWidget QAbstractItemView:enabled {
    background-color: @card; color: @text;
    selection-background-color: @primary; selection-color: #F2F4FE; outline: none;
}
QCalendarWidget QAbstractItemView:disabled { color: #525A75; }
QToolTip { background-color: @card; color: @text; border: 1px solid @cardBorder; padding: 4px 8px; }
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


def build_stylesheet() -> str:
    qss = _QSS
    for token in sorted(_TOKENS, key=len, reverse=True):
        qss = qss.replace(token, _TOKENS[token])
    return qss


def apply_theme(app: QApplication) -> None:
    app.setStyleSheet(build_stylesheet())
