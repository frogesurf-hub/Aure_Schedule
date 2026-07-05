"""v0.4.1 UI 层测试：缩放控件、页面入口、下拉命中区域与重要性视觉。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame

from app.config.settings import SettingsStore
from app.models.task import TaskViewStatus
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.main_window import MainWindow, NAV_ITEMS
from app.ui.pages.dashboard_page import DashboardPage
from app.ui.pages.task_overview_page import TaskOverviewPage
from app.ui.scaling import UiScaleManager, spx
from app.ui.theme import apply_theme, importance_row_background
from app.ui.widgets.scale_control import UiScaleControl


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(
        SettingsStore(tmp_path / "settings.json"), qapp
    )
    yield manager
    manager.set_percent(110)  # 复位，避免影响其他测试


# ---------- 缩放控件 ----------

def test_scale_control_syncs_with_manager(qapp, scale_manager):
    control = UiScaleControl(scale_manager)
    assert control._slider.value() == 110
    assert control._input.text() == "110%"

    scale_manager.set_percent(125)
    assert control._slider.value() == 125
    assert control._input.text() == "125%"


def test_scale_control_buttons_and_slider(qapp, scale_manager):
    control = UiScaleControl(scale_manager)
    control._plus_btn.click()
    assert scale_manager.percent == 115
    control._minus_btn.click()
    assert scale_manager.percent == 110

    control._slider.setValue(150)
    assert scale_manager.percent == 150
    # 非 5 的倍数被对齐到步进
    control._slider.setValue(133)
    assert scale_manager.percent == 135


def test_scale_control_input_commits_and_recovers(qapp, scale_manager):
    control = UiScaleControl(scale_manager)

    control._input.setText("125%")
    control._on_input_committed()
    assert scale_manager.percent == 125
    assert control._slider.value() == 125

    control._input.setText("300")
    control._on_input_committed()
    assert scale_manager.percent == 160  # 越界收敛到边界
    assert control._input.text() == "160%"

    control._input.setText("乱写的")
    control._on_input_committed()
    assert scale_manager.percent == 160  # 非法输入恢复上一个有效值
    assert control._input.text() == "160%"

    control._input.setText("60")
    control._on_input_committed()
    assert scale_manager.percent == 80


def test_all_main_pages_have_scale_entry(qapp, service, goal_service,
                                          dependency_service, scale_manager):
    window = MainWindow(
        service, goal_service, dependency_service, scale_manager
    )
    assert window._stack.count() == len(NAV_ITEMS)
    for index in range(window._stack.count()):
        page = window._stack.widget(index)
        assert page.findChild(UiScaleControl) is not None, (
            f"页面「{NAV_ITEMS[index]}」缺少缩放入口"
        )
    # 任一页面调整后全局同步
    overview_control = window._overview.findChild(UiScaleControl)
    dashboard_control = window._dashboard.findChild(UiScaleControl)
    overview_control._slider.setValue(130)
    assert scale_manager.percent == 130
    assert dashboard_control._input.text() == "130%"
    # 页面切换不报错
    for row in range(len(NAV_ITEMS)):
        window._nav.setCurrentRow(row)
    window.close()


def test_dialog_uses_current_global_scale(qapp, service, scale_manager):
    scale_manager.set_percent(150)
    dialog = TaskDialog(service)
    assert dialog.minimumWidth() == round(500 * 1.5)
    # setFixedHeight 会同时设置最小/最大高度
    assert dialog._desc_edit.maximumHeight() == round(88 * 1.5)

    scale_manager.set_percent(80)
    smaller = TaskDialog(service)
    assert smaller.minimumWidth() == round(500 * 0.8)
    assert smaller._desc_edit.maximumHeight() == round(88 * 0.8)


def test_task_dialog_description_and_importance_are_distinct_rows(qapp, service):
    """描述与重要程度必须是不同控件、不同表单行（不是嵌套关系）。"""
    from PySide6.QtWidgets import QComboBox, QFormLayout, QTextEdit

    dialog = TaskDialog(service)
    assert isinstance(dialog._desc_edit, QTextEdit)
    assert isinstance(dialog._importance_combo, QComboBox)
    assert dialog._desc_edit is not dialog._importance_combo

    form = None
    desc_row = -1
    for candidate in dialog.findChildren(QFormLayout):
        row, _role = candidate.getWidgetPosition(dialog._desc_edit)
        if row != -1:
            form, desc_row = candidate, row
            break
    assert form is not None, "未找到承载描述字段的表单布局"
    imp_row, _role = form.getWidgetPosition(dialog._importance_combo)
    assert imp_row != -1
    # 平级但独立：重要程度是描述之后的独立一行
    assert imp_row == desc_row + 1


def test_task_dialog_description_importance_gap_scales(qapp, service, scale_manager):
    """描述框底部与重要程度框之间存在正向且随缩放放大的间距。"""
    def measure(percent: int) -> int:
        scale_manager.set_percent(percent)
        dialog = TaskDialog(service)
        dialog.show()
        qapp.processEvents()
        desc = dialog._desc_edit
        combo = dialog._importance_combo
        desc_bottom = desc.mapTo(dialog, desc.rect().bottomLeft()).y()
        combo_top = combo.mapTo(dialog, combo.rect().topLeft()).y()
        gap = combo_top - desc_bottom
        dialog.close()
        return gap

    small = measure(80)
    large = measure(160)
    assert small > 0, "描述与重要程度之间必须有可见间距"
    # 修复前该间距是固定 13px（不随缩放变化）；修复后应随缩放放大
    assert large > small


def test_task_dialog_no_overlap_when_window_is_short(qapp, service, scale_manager):
    """窗口被压到很矮时，描述框与重要程度框仍不重叠（滚动而非压缩）。"""
    scale_manager.set_percent(160)
    dialog = TaskDialog(service)
    dialog.resize(dialog.width() or 520, 360)  # 强制远小于内容高度
    dialog.show()
    qapp.processEvents()
    desc = dialog._desc_edit
    combo = dialog._importance_combo
    gap = (
        combo.mapTo(dialog, combo.rect().topLeft()).y()
        - desc.mapTo(dialog, desc.rect().bottomLeft()).y()
    )
    dialog.close()
    # 修复前压缩会使间距变为负值（控件重叠）；滚动区确保恒为正
    assert gap > 0


def test_table_row_height_follows_scale(qapp, service, scale_manager):
    scale_manager.set_percent(100)
    page = TaskOverviewPage(service, scale_manager=scale_manager)
    assert page._table.verticalHeader().defaultSectionSize() == 38
    scale_manager.set_percent(160)
    page.apply_ui_scale()
    assert page._table.verticalHeader().defaultSectionSize() == round(38 * 1.6)


# ---------- 下拉控件整块可点击 ----------

@pytest.mark.parametrize("combo_name", ["_status_combo", "_sort_combo"])
def test_combo_opens_from_left_center_right(qapp, service, combo_name):
    page = TaskOverviewPage(service)
    page.show()
    combo = getattr(page, combo_name)
    width = combo.width()
    height = combo.height()
    for x in (6, width // 2, width - 6):
        QTest.mouseClick(
            combo, Qt.MouseButton.LeftButton,
            pos=QPoint(x, height // 2),
        )
        assert combo.view().isVisible(), f"点击 x={x} 未展开下拉菜单"
        combo.hidePopup()
    page.close()


def test_combo_keyboard_and_semantics_intact(qapp, service):
    today = date.today()
    service.create_task("待办", due_date=today)
    done = service.create_task("完成", due_date=today)
    service.complete_task(done.id)

    page = TaskOverviewPage(service)
    combo = page._status_combo
    combo.setFocus()
    # 键盘方向键切换选项（弹窗未开时向下移动一项 -> 未完成）
    QTest.keyClick(combo, Qt.Key.Key_Down)
    assert combo.currentIndex() == 1
    assert page._table.rowCount() == 1  # 只剩未完成任务，语义未变

    combo.setCurrentIndex(4)
    assert page._table.rowCount() == 1  # 已完成筛选


def test_combo_min_height_and_scaled(qapp, service, scale_manager):
    scale_manager.set_percent(100)
    page = TaskOverviewPage(service, scale_manager=scale_manager)
    base_height = page._status_combo.sizeHint().height()
    assert base_height >= 34, "100% 下下拉控件高度不足 34px"
    scale_manager.set_percent(150)
    page2 = TaskOverviewPage(service, scale_manager=scale_manager)
    assert page2._status_combo.sizeHint().height() > base_height


# ---------- 任务重要性视觉层级 ----------

def test_importance_backgrounds_are_progressive():
    levels = {
        n: importance_row_background(n, TaskViewStatus.INCOMPLETE)
        for n in range(1, 6)
    }
    assert levels[1] is None                     # 1 星接近普通背景
    assert levels[2] is not None
    alphas = [levels[n].alpha() for n in (2, 3, 4, 5)]
    assert alphas == sorted(alphas)              # 星级越高越明显
    assert levels[5].alpha() > levels[2].alpha()
    # 每级颜色稳定可复现
    again = importance_row_background(5, TaskViewStatus.INCOMPLETE)
    assert again.rgba() == levels[5].rgba()


def test_status_priority_over_importance():
    # 已完成 / 已逾期不叠加重要性背景；已延期允许重要性底色
    assert importance_row_background(5, TaskViewStatus.COMPLETED) is None
    assert importance_row_background(5, TaskViewStatus.OVERDUE) is None
    assert importance_row_background(5, TaskViewStatus.DELAYED) is not None


def test_non_overdue_rows_keep_normal_text_color(qapp, service):
    """重要程度只用行底色表达：非逾期行文字不上色（已完成除外）。"""
    today = date.today()
    service.create_task("五星待办任务", due_date=today + timedelta(days=1), importance=5)
    delayed = service.create_task(
        "延期任务", due_date=today + timedelta(days=2), importance=4
    )
    service.postpone_task(delayed.id, today + timedelta(days=5))

    page = TaskOverviewPage(service)
    for row in range(page._table.rowCount()):
        for col in range(page._table.columnCount()):
            item = page._table.item(row, col)
            # 未设置前景色时 foreground 为 NoBrush，即使用默认正常字体色
            assert item.foreground().style() == Qt.BrushStyle.NoBrush, (
                f"行 {row} 列 {col} 不应有特殊文字颜色"
            )


def test_overview_rows_reflect_importance_and_status(qapp, service):
    today = date.today()
    service.create_task("五星待办", due_date=today + timedelta(days=1), importance=5)
    service.create_task("一星待办", due_date=today + timedelta(days=2), importance=1)
    done = service.create_task("五星完成", due_date=today, importance=5)
    service.complete_task(done.id)
    service.create_task("五星逾期", due_date=today - timedelta(days=1), importance=5)

    page = TaskOverviewPage(service)
    backgrounds = {
        page._table.item(row, 1).text(): page._table.item(row, 1).background()
        for row in range(page._table.rowCount())
    }
    # 5 星未完成有重要性弱背景
    assert backgrounds["五星待办"].style() != Qt.BrushStyle.NoBrush
    assert backgrounds["五星待办"].color().alpha() > 0
    # 1 星保持普通背景
    assert backgrounds["一星待办"].style() == Qt.BrushStyle.NoBrush
    # 已完成 5 星不被强调（无重要性背景）
    assert backgrounds["五星完成"].style() == Qt.BrushStyle.NoBrush
    # 已逾期 5 星保留逾期底色（深红系），而不是金橙重要性背景
    overdue_bg = backgrounds["五星逾期"].color()
    assert overdue_bg.red() > overdue_bg.green()
    assert overdue_bg.rgba() != importance_row_background(
        5, TaskViewStatus.INCOMPLETE
    ).rgba()


def test_row_backgrounds_actually_render(qapp, service):
    """渲染级回归：QSS 存在 ::item 规则时，重要性/逾期底色必须真实画出来。

    根因见 _TaskRowDelegate——只断言 item.background() 数据角色
    无法发现样式表引擎忽略画刷的问题。
    """
    apply_theme(qapp, 1.0)  # 此 bug 只在全局 QSS 激活时出现
    today = date.today()
    service.create_task("五星渲染", due_date=today + timedelta(days=1), importance=5)
    service.create_task("一星渲染", due_date=today + timedelta(days=2), importance=1)
    service.create_task("逾期渲染", due_date=today - timedelta(days=1), importance=3)

    page = TaskOverviewPage(service)
    page.resize(1100, 400)
    page.show()
    img = page._table.viewport().grab().toImage()
    row_height = page._table.verticalHeader().defaultSectionSize()

    def pixel(row: int):
        return img.pixelColor(300, row * row_height + row_height // 2)

    titles = [
        page._table.item(row, 1).text()
        for row in range(page._table.rowCount())
    ]
    overdue_px = pixel(titles.index("逾期渲染"))
    five_px = pixel(titles.index("五星渲染"))
    one_px = pixel(titles.index("一星渲染"))

    # 逾期行呈砖红洗底：红明显高于绿，且绿分量明显低于普通纸面行
    assert overdue_px.red() - overdue_px.green() > 15
    assert one_px.green() - overdue_px.green() > 20, "逾期底色未真实渲染"
    # 五星行呈古金调：明显吸收蓝分量，红 > 蓝
    assert five_px.red() > five_px.blue() + 30
    assert one_px.blue() - five_px.blue() > 25, "五星底色未真实渲染"
    # 一星行保持普通明亮纸面（暖白，接近未染色纸张）
    assert one_px.blue() >= 200
    assert one_px.red() - one_px.green() <= 15
    page.close()


def test_dashboard_upcoming_rows_carry_importance_level(
    qapp, service, goal_service
):
    today = date.today()
    service.create_task("高优任务", due_date=today + timedelta(days=1), importance=5)
    service.create_task("低优任务", due_date=today + timedelta(days=2), importance=1)
    page = DashboardPage(service, goal_service)
    page.refresh()
    rows = [
        frame for frame in page.findChildren(QFrame)
        if frame.objectName() == "upcomingRow"
    ]
    levels = {frame.property("importanceLevel") for frame in rows}
    assert {"5", "1"} <= levels


def test_spx_follows_manager(qapp, scale_manager):
    scale_manager.set_percent(120)
    assert spx(100) == 120
    scale_manager.set_percent(80)
    assert spx(100) == 80
