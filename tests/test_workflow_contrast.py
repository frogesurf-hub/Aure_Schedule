"""High-contrast regression tests for workflow options and pop-up menus."""
from __future__ import annotations

from collections import Counter
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QListWidget, QListWidgetItem, QMenu

from app.ui import theme


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    theme.apply_theme(app, 1.0)
    yield app


def _luminance(color: str) -> float:
    value = QColor(color)

    def channel(component: int) -> float:
        normalized = component / 255.0
        if normalized <= 0.04045:
            return normalized / 12.92
        return ((normalized + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * channel(value.red())
        + 0.7152 * channel(value.green())
        + 0.0722 * channel(value.blue())
    )


def _contrast(foreground: str, background: str) -> float:
    first = _luminance(foreground)
    second = _luminance(background)
    return (max(first, second) + 0.05) / (min(first, second) + 0.05)


def _distance(first: QColor, second: QColor) -> int:
    return sum(
        abs(a - b)
        for a, b in zip(first.getRgb()[:3], second.getRgb()[:3])
    )


def _dominant_background(image, rect) -> QColor:
    """Sample the text-free right side and return its most common color."""
    colors: Counter[int] = Counter()
    left = rect.left() + int(rect.width() * 0.68)
    right = rect.right() - 28
    top = rect.top() + 3
    bottom = rect.bottom() - 3
    for y in range(top, bottom + 1):
        for x in range(left, right + 1):
            colors[image.pixel(x, y)] += 1
    assert colors
    rgba, _count = colors.most_common(1)[0]
    return QColor.fromRgba(rgba)


@pytest.mark.parametrize(
    ("foreground", "background"),
    (
        (theme.COLOR_TEXT, theme.COLOR_INPUT_BG),
        (theme.COLOR_TEXT, theme.COLOR_PAPER_HOVER),
        (theme.COLOR_TEXT_ON_DARK, theme.COLOR_BRANCH_GREEN_DEEP),
        (theme.COLOR_SURFACE, theme.COLOR_SIDEBAR),
        (theme.COLOR_SIDEBAR, theme.COLOR_ACCENT),
        (theme.COLOR_TEXT, theme.COLOR_PAPER_SELECTED),
        (theme.COLOR_TEXT, theme.COLOR_CARD),
    ),
)
def test_workflow_option_color_pairs_exceed_wcag_text_contrast(
    foreground, background
):
    assert _contrast(foreground, background) >= 4.5


def test_stylesheet_explicitly_controls_option_and_menu_states():
    qss = theme.build_stylesheet(1.0)
    assert "@" not in qss
    for selector in (
        "QListWidget#workflowCandidateList::item:hover",
        "QListWidget#workflowCandidateList::item:selected",
        "QListWidget::item:selected",
        "QMenu {",
        "QMenu::item:selected",
        "QMenu::item:disabled",
        "QMenu::indicator:checked",
        "QComboBox QAbstractItemView::item:hover",
        "QComboBox QAbstractItemView::item:selected",
        "QToolTip {",
    ):
        assert selector in qss

    selected_start = qss.index(
        "QListWidget#workflowCandidateList::item:selected"
    )
    selected_block = qss[selected_start:qss.index("}", selected_start)]
    assert theme.COLOR_BRANCH_GREEN_DEEP.lower() in selected_block.lower()
    assert theme.COLOR_TEXT_ON_DARK.lower() in selected_block.lower()

    menu_start = qss.index("QMenu {")
    menu_block = qss[menu_start:qss.index("}", menu_start)]
    assert theme.COLOR_SIDEBAR.lower() in menu_block.lower()
    assert theme.COLOR_SURFACE.lower() in menu_block.lower()


def test_candidate_normal_hover_and_selected_backgrounds_render_distinct(qapp):
    widget = QListWidget()
    widget.setObjectName("workflowCandidateList")
    widget.setMouseTracking(True)
    widget.viewport().setMouseTracking(True)
    first = QListWidgetItem("普通任务\n2026-07-22 · 未完成")
    second = QListWidgetItem("完成任务\n2026-07-21 · 已完成")
    widget.addItem(first)
    widget.addItem(second)
    widget.resize(320, 130)
    widget.show()
    qapp.processEvents()

    first_rect = widget.visualItemRect(first)
    second_rect = widget.visualItemRect(second)
    from PySide6.QtTest import QTest
    QTest.mouseMove(widget.viewport(), widget.viewport().rect().bottomRight())
    qapp.processEvents()
    normal_image = widget.viewport().grab().toImage()
    normal = _dominant_background(normal_image, first_rect)

    QTest.mouseMove(widget.viewport(), first_rect.center())
    qapp.processEvents()
    hover_image = widget.viewport().grab().toImage()
    hover = _dominant_background(hover_image, first_rect)

    widget.setCurrentItem(second)
    widget.setFocus(Qt.FocusReason.OtherFocusReason)
    qapp.processEvents()
    selected_image = widget.viewport().grab().toImage()
    selected = _dominant_background(selected_image, second_rect)

    assert _distance(normal, QColor(theme.COLOR_INPUT_BG)) < 40
    assert _distance(hover, QColor(theme.COLOR_PAPER_HOVER)) < 55
    assert _distance(selected, QColor(theme.COLOR_BRANCH_GREEN_DEEP)) < 55
    assert selected.lightness() + 70 < normal.lightness()
    widget.close()


def test_context_menu_normal_and_selected_states_render_distinct(qapp):
    menu = QMenu()
    action = menu.addAction("删除依赖")
    disabled = menu.addAction("不可用操作")
    disabled.setEnabled(False)
    menu.resize(menu.sizeHint())
    menu.show()
    qapp.processEvents()

    rect = menu.actionGeometry(action)
    sample_x = rect.right() - 8
    normal_image = menu.grab().toImage()
    normal = normal_image.pixelColor(sample_x, rect.center().y())

    menu.setActiveAction(action)
    qapp.processEvents()
    selected_image = menu.grab().toImage()
    selected = selected_image.pixelColor(sample_x, rect.center().y())

    assert _distance(normal, QColor(theme.COLOR_SIDEBAR)) < 55
    assert _distance(selected, QColor(theme.COLOR_ACCENT)) < 55
    assert selected.lightness() > normal.lightness() + 35
    menu.close()
