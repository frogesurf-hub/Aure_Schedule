"""Aure Journal 主题：集中定义配色 token、基准尺寸与全局 QSS 生成。

设计方向：一本墨绿精装书封的欧式计划手记——
深墨绿书封与书脊做外框，温暖羊皮纸做内页阅读面，
古金书签与强调标记，低饱和植物枝条点缀。

分层规则：
- 墨绿只用于“书封与边界”：最外层背景、侧栏书脊、主内容区外围、
  少量主操作按钮；绝不进入表格、卡片、输入框等阅读面；
- 牛皮纸是“内容和阅读面”：主纸面、卡片、表格、对话框；
- 古金是“重点和书签”：选中纸签、焦点、进度、5 星强调；
- 状态颜色优先于重要性颜色（已完成降噪、已逾期砖红覆盖星级背景）。

v0.4.1 起：QSS 中所有 px 均为 100% 基准值，build_stylesheet(factor)
按全局缩放倍率从基准重新生成（不累乘）。
"""
from __future__ import annotations

import re

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from app.models.task import TaskViewStatus

# ---------- 书封层（墨绿，仅作外框与边界） ----------
COLOR_BG = "#26382E"             # 应用最外层背景：深墨绿书封
COLOR_SIDEBAR = "#1D2B23"        # 侧栏书脊：更深的墨绿
COLOR_SIDEBAR_HOVER = "#314638"  # 侧栏 Hover：低饱和中墨绿

# ---------- 纸张层（内页阅读面） ----------
COLOR_SURFACE = "#F4E9D4"        # 主内容区纸面
COLOR_CARD = "#FAF2E2"           # 卡片 / 表格表面
COLOR_PAPER_SECONDARY = "#EAD8B8"  # 次级纸面（表头、标题带）
COLOR_PAPER_HOVER = "#E6D2AF"    # Hover 纸面
COLOR_PAPER_SELECTED = "#DCC48B"  # 选中纸签（暖金褐书签）
COLOR_INPUT_BG = "#FCF6E9"       # 输入控件纸面（略亮于卡片）

# ---------- 文字与线条 ----------
COLOR_TEXT = "#2C211B"           # 主文字 / 墨水（深褐近黑）
COLOR_TEXT_MUTED = "#655548"     # 次级文字（暖灰褐）
COLOR_TEXT_FAINT = "#8B7968"     # 弱提示文字
COLOR_TEXT_COMPLETED = "#7A746B"  # 已完成任务降噪文字
COLOR_TEXT_ON_DARK = "#FFF4DC"  # 深色背景上的高对比暖白文字
COLOR_CARD_BORDER = "#C7AE87"    # 普通边框（纸张与皮革之间）
COLOR_DIVIDER = "#D6C1A0"        # 分隔线
COLOR_FOCUS_BORDER = "#B88624"   # 焦点边框（古金）

# ---------- 皮革、古金与枝条 ----------
COLOR_LEATHER = "#3B2A20"        # 深棕皮革（书签文字、深色点缀）
COLOR_LEATHER_MID = "#5A4030"    # 中棕皮革（章节标题）
COLOR_ACCENT = "#B88624"         # 古金强调色
COLOR_ACCENT_SOFT = "#E4C15A"    # 亮古金（描边、进度与 5 星强调）
COLOR_PRIMARY = "#2F463A"        # 主按钮：深墨绿书封基底
COLOR_PRIMARY_HOVER = "#3C5747"
COLOR_BRANCH_GREEN = "#526149"   # 墨绿枝条
COLOR_BRANCH_GREEN_DEEP = "#394638"  # 深墨绿

# ---------- 状态色（状态高于重要性） ----------
COLOR_OVERDUE_TEXT = "#9C4838"   # 已逾期：深砖红，风险优先
COLOR_DELAYED_TEXT = "#846B43"   # 已延期：陈旧琥珀，不抢过逾期
COLOR_WAITING = "#526149"        # 等待前置任务：墨绿附加提示
COLOR_DISABLED = "#AA9984"       # 禁用状态：明确但不刺眼

# 任务重要性视觉层级：以行底色表达为主；
# 状态颜色优先于重要性颜色（已完成降噪、已逾期砖红保持不变）。
# 5 星亮古金黄纸面（约合 #F5DEA0，明显强于 4 星）、4 星柔和琥珀、
# 3 星极淡墨绿、2 星淡灰褐、1 星普通纸面，3 星以下不增强。
_IMPORTANCE_ROW_TINTS: dict[int, tuple[int, int, int, int]] = {
    5: (228, 193, 90, 115),   # 亮古金黄纸面，叠加卡片纸后接近 #F5DEA0
    4: (148, 110, 58, 56),    # 柔和琥珀纸面
    3: (82, 97, 73, 36),      # 极淡墨绿
    2: (101, 85, 72, 22),     # 淡灰褐纸面
    # 1 星：无背景，保持普通纸面
}


def importance_row_background(
    importance: int, view_status: TaskViewStatus
) -> QColor | None:
    """任务行的重要性弱背景。

    状态优先：已完成行保持降噪、已逾期行保留砖红底色，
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
/* 最外层为墨绿书封；QStackedWidget 是牛皮纸内页，
   四周留出书封边框，内页外缘加一道极轻的古金描边 */
QMainWindow { background-color: @bg; }
QDialog, QMessageBox { background-color: @surface; }
QStackedWidget {
    background-color: @surface;
    border: 1px solid rgba(228, 193, 90, 0.38);
    border-radius: 4px;
}

/* ---------- 侧栏：墨绿皮革书脊 ---------- */
#navSidebar {
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 #223428, stop: 0.55 @sidebar, stop: 1 #182419
    );
    border: 1px solid rgba(228, 193, 90, 0.30);
    border-radius: 4px;
}
#appTitle {
    font-family: "Georgia", "Palatino Linotype", "SimSun", serif;
    font-size: 18px; font-weight: 600; letter-spacing: 1px;
    color: #EAD9B4; background: transparent;
}
#appSubtitle {
    font-size: 11px; color: #BFAE86; letter-spacing: 6px;
    background: transparent;
}
#versionLabel { font-size: 11px; color: #A08E6E; background: transparent; }
#brandDivider {
    background: transparent; border: none;
    border-top: 1px solid rgba(228, 193, 90, 0.45);
    max-height: 1px;
}
#navList { background: transparent; border: none; outline: none; }
#navList::item {
    height: 36px; padding-left: 14px; margin: 2px 10px;
    border-radius: 4px; color: #D8C6A4;
}
#navList::item:hover { background-color: @sidebarHover; color: #EFE1C2; }
#navList::item:selected {
    background-color: @selected;
    color: @leather;
    border-left: 3px solid @gold;
    font-weight: 600;
}

/* ---------- 文本层级 ---------- */
#pageTitle {
    font-family: "Georgia", "Palatino Linotype", "SimSun", serif;
    font-size: 21px; font-weight: 600; color: @text;
}
#pageTitleRule {
    background: transparent; border: none;
    border-top: 1px solid @divider; max-height: 1px;
}
#pageTitleOrnament { color: @green; font-size: 14px; background: transparent; }
#sectionTitle { font-size: 14px; font-weight: 600; color: @leatherMid; }
#mutedLabel { color: @muted; }
#faintLabel { color: @faint; }
#emptyLabel { color: @faint; }
#statValue { font-size: 26px; font-weight: 700; color: @gold; }
#statCaption { color: @muted; font-size: 12px; }
#placeholderGlyph { font-size: 34px; color: @green; }

/* ---------- 卡片：纸面 ---------- */
QFrame#card, QFrame#statCard {
    background-color: @card;
    border: 1px solid @border;
    border-radius: 8px;
}
QFrame#overdueCard {
    background-color: rgba(156, 72, 56, 0.10);
    border: 1px solid rgba(156, 72, 56, 0.45);
    border-radius: 8px;
}
#overdueTitle { color: @brick; font-size: 14px; font-weight: 600; }
#overdueMeta { color: #8F5748; }
QFrame#overdueRow {
    background-color: rgba(156, 72, 56, 0.07);
    border: none; border-bottom: 1px solid rgba(156, 72, 56, 0.26);
}
QFrame#upcomingRow, QFrame#goalOverviewRow {
    background: transparent; border: none; border-bottom: 1px solid @divider;
}

/* 任务重要性渐进层级（仅任务行；目标行不适用）。
   状态优先级不受影响：即将到期区不含已完成/已逾期任务。
   5 星：亮古金黄纸面 + 深古金强调条，明显强于 4 星琥珀。 */
QFrame#upcomingRow[importanceLevel="5"] {
    background-color: rgba(228, 193, 90, 0.42);
    border-left: 3px solid @gold;
}
QFrame#upcomingRow[importanceLevel="4"] {
    background-color: rgba(148, 110, 58, 0.10);
    border-left: 3px solid rgba(148, 110, 58, 0.55);
}
QFrame#upcomingRow[importanceLevel="3"] {
    border-left: 3px solid rgba(82, 97, 73, 0.45);
}
QFrame#upcomingRow[importanceLevel="2"] {
    border-left: 3px solid rgba(101, 85, 72, 0.28);
}

/* 5 星任务的星标与“极高”文字：深古金强调（仅首页任务行使用） */
#importanceTop { color: #8A6428; font-weight: 600; }
/* 周期任务来源标记：低饱和墨绿小字，弱于状态与截止信息 */
#recurrenceTag { color: @green; font-size: 11px; }
/* 文字链接按钮：低调、无边框，仅古金文字 */
QPushButton#linkButton {
    background: transparent; border: none; padding: 1px 2px;
    color: @gold; text-decoration: underline; min-width: 0;
}
QPushButton#linkButton:hover { color: #8A6428; }
QFrame#recurrenceBanner {
    background-color: rgba(82, 97, 73, 0.10);
    border: 1px solid rgba(82, 97, 73, 0.40);
    border-radius: 6px;
}
#goalTypeLabel { color: @green; font-size: 12px; font-weight: 600; }
#waitingBadge {
    color: @greenDeep; background-color: rgba(82, 97, 73, 0.12);
    border: 1px solid rgba(82, 97, 73, 0.45);
    border-radius: 4px; padding: 1px 8px; font-size: 11px;
}
QGraphicsView#dependencyGraph {
    background: transparent;
    border: 1px solid @border; border-radius: 6px;
}
QGraphicsView#workflowGraph {
    background: @input;
    border: 1px solid @border; border-radius: 7px;
}
QFrame#workflowSidePanel {
    background-color: @card;
    border: 1px solid @divider;
    border-radius: 7px;
}
QListWidget#workflowCandidateList {
    background-color: @input;
    alternate-background-color: @input;
    color: @text;
    border: 1px solid @border;
    border-radius: 6px;
    padding: 3px;
    selection-background-color: @greenDeep;
    selection-color: @onDark;
}
QListWidget#workflowCandidateList::item {
    background-color: @input;
    color: @text;
    border-bottom: 1px solid @divider;
    padding: 7px 6px;
}
QListWidget#workflowCandidateList::item:hover:!selected {
    background-color: @hover;
    color: @text;
}
QListWidget#workflowCandidateList::item:selected,
QListWidget#workflowCandidateList::item:selected:hover,
QListWidget#workflowCandidateList::item:selected:!active {
    background-color: @greenDeep;
    color: @onDark;
    border: 2px solid @gold;
    border-radius: 5px;
    font-weight: 600;
}
QGroupBox {
    border: 1px solid @divider; border-radius: 6px;
    margin-top: 10px; padding: 12px 8px 8px 8px; color: @muted;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }

/* ---------- 按钮 ---------- */
QPushButton {
    background-color: @card; border: 1px solid #A98D66;
    border-radius: 6px; padding: 7px 16px; color: @leather;
}
QPushButton:hover { background-color: #F0E2C8; border-color: #8F7351; }
QPushButton:pressed { background-color: @hover; }
QPushButton:disabled {
    background-color: #EFE4CC; border-color: #D8C7A8; color: @disabled;
}
QPushButton:focus { border-color: @gold; }
QPushButton[buttonStyle="primary"] {
    background-color: @primary; border-color: #3E5847;
    color: #EAD9B4; font-weight: 600;
}
QPushButton[buttonStyle="primary"]:hover {
    background-color: @primaryHover; border-color: #4C6A56;
}
QPushButton[buttonStyle="primary"]:pressed { background-color: #24362C; }
QPushButton[buttonStyle="primary"]:disabled {
    background-color: #8B9689; border-color: #8B9689; color: #EFE6D4;
}
QPushButton[buttonStyle="danger"] {
    background: transparent; border-color: #B0705F; color: @brick;
}
QPushButton[buttonStyle="danger"]:hover {
    background-color: rgba(156, 72, 56, 0.10); border-color: @brick;
}
QPushButton[buttonStyle="danger"]:disabled {
    background: transparent; border-color: #D6BCA9; color: #BC9A8B;
}

/* ---------- 页面缩放控件（低调、悬停增强） ---------- */
#uiScaleControl { background: transparent; }
#uiScaleControl QLabel { color: @faint; font-size: 12px; }
QPushButton#scaleButton {
    background: transparent; border: 1px solid transparent;
    border-radius: 5px; padding: 1px 6px; min-width: 22px;
    color: @faint; font-size: 12px; font-weight: 600;
}
QPushButton#scaleButton:hover {
    color: @gold; border-color: @border;
    background-color: rgba(184, 134, 36, 0.10);
}
QPushButton#scaleButton:pressed { background-color: rgba(184, 134, 36, 0.18); }
QLineEdit#scaleInput {
    background-color: transparent; border: 1px solid transparent;
    border-radius: 5px; padding: 1px 4px; color: @faint; font-size: 12px;
}
QLineEdit#scaleInput:hover { border-color: @border; color: @muted; }
QLineEdit#scaleInput:focus {
    border-color: @gold; background-color: @input; color: @text;
}
#uiScaleControl QSlider { min-width: 96px; max-width: 128px; }
#uiScaleControl QSlider::groove:horizontal {
    height: 4px; border-radius: 2px; background: @divider;
}
#uiScaleControl QSlider::sub-page:horizontal {
    background: @goldSoft; border-radius: 2px;
}
#uiScaleControl QSlider::handle:horizontal {
    width: 12px; height: 12px; margin: -4px 0;
    border-radius: 6px; background: @gold; border: none;
}
#uiScaleControl QSlider::handle:horizontal:hover { background: #8A6428; }

/* ---------- 输入控件 ---------- */
QLineEdit, QTextEdit, QDateEdit, QTimeEdit, QComboBox, QSpinBox {
    background-color: @input; border: 1px solid @border;
    border-radius: 6px; padding: 6px 10px;
    selection-background-color: @gold; selection-color: @input;
}
QLineEdit:focus, QTextEdit:focus, QDateEdit:focus, QTimeEdit:focus, QSpinBox:focus {
    border-color: @gold;
}
QLineEdit:disabled, QTimeEdit:disabled {
    color: @disabled; background-color: #EFE4CC;
}

/* 下拉框：整块区域可点击，命中区域清晰、悬停有反馈；
   min-width 防止布局拥挤时文字被压没 */
QComboBox { min-height: 22px; min-width: 86px; color: @text; }
QComboBox:hover { background-color: #F0E2C8; border-color: #A98D66; }
QComboBox:focus { border-color: @gold; }
QComboBox:on { background-color: #F0E2C8; border-color: @gold; }
QComboBox::drop-down {
    border: none; width: 26px;
    subcontrol-origin: padding; subcontrol-position: center right;
}
QComboBox::down-arrow, QDateEdit::down-arrow {
    image: none; width: 0; height: 0; margin-right: 8px;
    border-left: 5px solid transparent; border-right: 5px solid transparent;
    border-top: 6px solid @muted;
}
QComboBox::down-arrow:on { border-top-color: @gold; }
QComboBox QAbstractItemView {
    background-color: @card; color: @text; border: 1px solid @border;
    selection-background-color: @selected; selection-color: @text; outline: none;
    padding: 4px;
}
QComboBox QAbstractItemView::item {
    min-height: 26px; padding: 3px 8px; border-radius: 4px;
    background-color: @card; color: @text;
}
QComboBox QAbstractItemView::item:hover {
    background-color: @hover; color: @text;
}
QComboBox QAbstractItemView::item:selected {
    background-color: @selected; color: @text; font-weight: 600;
}
QDateEdit::drop-down { border: none; width: 26px; }
QTimeEdit::up-button, QTimeEdit::down-button, QSpinBox::up-button, QSpinBox::down-button {
    background: transparent; border: none; width: 16px;
}
QTimeEdit::up-arrow, QSpinBox::up-arrow {
    image: none; width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-bottom: 5px solid @muted;
}
QTimeEdit::down-arrow, QSpinBox::down-arrow {
    image: none; width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid @muted;
}
QCheckBox { spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid #A98D66;
    border-radius: 4px; background-color: @input;
}
QCheckBox::indicator:hover { border-color: @gold; }
QCheckBox::indicator:checked { background-color: @gold; border-color: @gold; }

/* ---------- 表格：整洁的纸质账簿 ---------- */
QTableWidget {
    background-color: @card; alternate-background-color: @surface;
    border: 1px solid @border; border-radius: 8px;
    gridline-color: transparent;
}
/* 注意：不要给 ::item 加 hover 背景——QSS 一旦接管 item 悬停绘制，
   会连带忽略代码里 setBackground 的逾期底色与重要性弱背景。 */
QTableWidget::item { padding: 4px 8px; border: none; }
QTableWidget::item:selected {
    background-color: rgba(200, 164, 98, 0.45); color: @text;
}
QHeaderView::section {
    background-color: @paper2; color: @leatherMid; border: none;
    border-bottom: 1px solid @border; border-right: 1px solid #E3D2B2;
    padding: 8px; font-weight: 600;
}
QTableCornerButton::section { background-color: @paper2; border: none; }
QListWidget {
    background-color: @input; alternate-background-color: @card;
    color: @text;
    border: 1px solid @divider; border-radius: 6px;
    selection-background-color: @selected; selection-color: @text;
}
QListWidget::item { color: @text; }
QListWidget::item:hover { background-color: @hover; color: @text; }
QListWidget::item:selected,
QListWidget::item:selected:!active {
    background-color: @selected; color: @text;
}

/* 普通菜单不能继承 Windows 深色菜单的黑底和应用深色文字。 */
QMenu {
    background-color: @sidebar;
    color: @surface;
    border: 1px solid @gold;
    border-radius: 6px;
    padding: 5px;
}
QMenu::item {
    background-color: transparent;
    color: @surface;
    border-radius: 4px;
    padding: 7px 24px 7px 12px;
    margin: 1px;
}
QMenu::item:selected {
    background-color: @gold;
    color: @sidebar;
    font-weight: 600;
}
QMenu::item:disabled {
    background-color: transparent;
    color: #AA9984;
}
QMenu::separator {
    height: 1px;
    background-color: @green;
    margin: 4px 8px;
}
QMenu::indicator {
    width: 14px;
    height: 14px;
    margin-left: 4px;
    background-color: transparent;
    border: 1px solid #BFAE86;
    border-radius: 3px;
}
QMenu::indicator:checked {
    background-color: @gold;
    border: 2px solid @surface;
}

/* ---------- 进度条 / 滚动条 ---------- */
QProgressBar {
    background-color: #EFE4CC; border: 1px solid @divider;
    border-radius: 6px; min-height: 12px; max-height: 12px;
    color: @text;
}
QProgressBar::chunk { background-color: @gold; border-radius: 5px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #C4A97F; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #A98D66; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #C4A97F; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }

/* ---------- 日历计划页（v0.5） ---------- */
QPushButton#calendarNavButton { padding: 5px 4px; font-size: 12px; }
#calendarMonthLabel {
    font-family: "Georgia", "Palatino Linotype", "SimSun", serif;
    font-size: 16px; font-weight: 600; color: @text; min-width: 92px;
}
#calendarWeekday {
    color: @leatherMid; font-weight: 600; font-size: 12px;
    background-color: @paper2; border-radius: 4px; padding: 4px 0;
}

/* 日期格：纸面阅读区；今天用古金描边，选中是浅古金纸签，两者可区分 */
QFrame#calendarDayCell {
    background-color: @card; border: 1px solid @divider; border-radius: 6px;
}
QFrame#calendarDayCell:hover { background-color: @hover; }
QFrame#calendarDayCell[inMonth="false"] { background-color: #EFE3CC; }
QFrame#calendarDayCell[inMonth="false"] QLabel { color: @faint; }
QFrame#calendarDayCell[isToday="true"] { border: 1px solid @gold; }
QFrame#calendarDayCell[isToday="true"] #dayNumber {
    color: @gold; font-weight: 700;
}
QFrame#calendarDayCell[selected="true"] {
    background-color: @selected; border: 2px solid @gold;
}
QFrame#calendarDayCell[selected="true"]:hover { background-color: @selected; }
/* 拖放目标高亮：浅古金纸签 + 古金边框（无霓虹 / 闪烁） */
QFrame#calendarDayCell[dropHover="true"] {
    background-color: rgba(228, 193, 90, 0.30); border: 2px solid @gold;
}
/* 拖动改期成功的轻量短暂反馈：深墨绿书封底 + 浅纸字 */
#calendarToast {
    background-color: @primary; color: #EAD9B4;
    border: 1px solid @gold; border-radius: 6px;
    padding: 6px 14px; font-size: 12px; font-weight: 600;
}

/* ---------- 提醒（v0.8） ---------- */
/* 应用内 Toast：纸面卡片，逾期用克制砖红边框，其余用古金 */
QFrame#reminderToast {
    background-color: @card; border: 1px solid @gold; border-radius: 8px;
}
QFrame#reminderToast[severity="overdue"] { border: 1px solid @brick; }
#reminderToastTitle { font-size: 13px; font-weight: 600; color: @text; }
#reminderToastBody { font-size: 12px; color: @muted; }

/* 首页“需要关注”区域：逾期砖红、今天古金、近期低调纸签 */
QFrame#attentionCard {
    background-color: @card; border: 1px solid @border; border-radius: 8px;
}
#attentionTitle { font-size: 14px; font-weight: 600; color: @leatherMid; }
QFrame#attentionRow {
    background: transparent; border: none; border-bottom: 1px solid @divider;
    border-left: 3px solid transparent;
}
QFrame#attentionRow[severity="overdue"] {
    border-left: 3px solid @brick;
    background-color: rgba(156, 72, 56, 0.07);
}
QFrame#attentionRow[severity="today"] { border-left: 3px solid @gold; }
QFrame#attentionRow[severity="soon"] {
    border-left: 3px solid rgba(184, 134, 36, 0.35);
}
#attentionDetailOverdue { color: @brick; font-weight: 600; font-size: 12px; }
#attentionDetailToday { color: @gold; font-weight: 600; font-size: 12px; }
#attentionDetailSoon { color: @muted; font-size: 12px; }
#dayNumber { font-weight: 600; font-size: 13px; }
#dueMarker { color: @brick; font-size: 9px; }
#starMarker { color: @gold; font-size: 11px; }
#cellTask { font-size: 11px; color: @muted; }
#cellTaskDue { font-size: 11px; color: @leatherMid; font-weight: 600; }
#cellTaskOverdue { font-size: 11px; color: @brick; font-weight: 600; }
#cellTaskCompleted { font-size: 11px; color: @completed; }
#cellMore { font-size: 11px; color: @faint; }

/* 日历快速完成：命中区透明；小型 ○ / ✓ 与 hover 圆由控件抗锯齿绘制。 */
QToolButton#calendarQuickComplete {
    background: transparent; border: none; padding: 0;
}

/* 单日计划面板 */
QFrame#dayPanel {
    background-color: @card; border: 1px solid @border; border-radius: 8px;
}
#dayPanelTitle {
    font-family: "Georgia", "Palatino Linotype", "SimSun", serif;
    font-size: 15px; font-weight: 600; color: @text;
}
QFrame#calendarTaskItem {
    background: transparent; border: none;
    border-bottom: 1px solid @divider; border-radius: 4px;
}
QFrame#calendarTaskItem:hover { background-color: @hover; }
/* 重要性底色（仅未完成 / 已延期条目携带非 0 等级） */
QFrame#calendarTaskItem[importanceLevel="5"] {
    background-color: rgba(228, 193, 90, 0.42);
    border-left: 3px solid @gold;
}
QFrame#calendarTaskItem[importanceLevel="4"] {
    background-color: rgba(148, 110, 58, 0.10);
    border-left: 3px solid rgba(148, 110, 58, 0.55);
}
/* 状态优先：砖红风险与完成降噪写在重要性之后，双重保证覆盖 */
QFrame#calendarTaskItem[taskState="overdue"] {
    background-color: rgba(156, 72, 56, 0.10);
    border-left: 3px solid @brick;
}
QFrame#calendarTaskItem[taskState="overdue"] #itemStatus,
QFrame#calendarTaskItem[taskState="overdue"] #itemTime {
    color: @brick; font-weight: 600;
}
QFrame#calendarTaskItem[taskState="delayed"] #itemStatus { color: @delayed; }
QFrame#calendarTaskItem[taskState="completed"] QLabel { color: @completed; }
#itemTime { color: @leatherMid; font-weight: 600; font-size: 12px; }
#itemTitle { font-size: 13px; }
#itemStatus { color: @muted; font-size: 12px; }
#itemMeta { color: @faint; font-size: 11px; }

/* ---------- 日历弹窗 / 提示 ---------- */
QCalendarWidget QWidget#qt_calendar_navigationbar { background-color: @paper2; }
QCalendarWidget QToolButton {
    background: transparent; color: @text; border-radius: 5px; padding: 4px 8px;
}
QCalendarWidget QToolButton:hover { background-color: @hover; }
QCalendarWidget QMenu { background-color: @sidebar; color: @surface; }
QCalendarWidget QSpinBox { background-color: @input; color: @text; }
QCalendarWidget QAbstractItemView:enabled {
    background-color: @card; color: @text;
    selection-background-color: @selected; selection-color: @text; outline: none;
}
QCalendarWidget QAbstractItemView:disabled { color: @disabled; }
QToolTip { background-color: @card; color: @text; border: 1px solid @border; padding: 4px 8px; }
QMessageBox QLabel { color: @text; background: transparent; }
"""

_TOKENS = {
    "@greenDeep": COLOR_BRANCH_GREEN_DEEP,
    "@green": COLOR_BRANCH_GREEN,
    "@goldSoft": COLOR_ACCENT_SOFT,
    "@gold": COLOR_ACCENT,
    "@leatherMid": COLOR_LEATHER_MID,
    "@leather": COLOR_LEATHER,
    "@sidebarHover": COLOR_SIDEBAR_HOVER,
    "@sidebar": COLOR_SIDEBAR,
    "@primaryHover": COLOR_PRIMARY_HOVER,
    "@primary": COLOR_PRIMARY,
    "@border": COLOR_CARD_BORDER,
    "@divider": COLOR_DIVIDER,
    "@surface": COLOR_SURFACE,
    "@card": COLOR_CARD,
    "@paper2": COLOR_PAPER_SECONDARY,
    "@hover": COLOR_PAPER_HOVER,
    "@selected": COLOR_PAPER_SELECTED,
    "@bg": COLOR_BG,
    "@input": COLOR_INPUT_BG,
    "@text": COLOR_TEXT,
    "@onDark": COLOR_TEXT_ON_DARK,
    "@muted": COLOR_TEXT_MUTED,
    "@faint": COLOR_TEXT_FAINT,
    "@brick": COLOR_OVERDUE_TEXT,
    "@delayed": COLOR_DELAYED_TEXT,
    "@completed": COLOR_TEXT_COMPLETED,
    "@disabled": COLOR_DISABLED,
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
