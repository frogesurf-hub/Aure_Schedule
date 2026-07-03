"""v0.4.2 品牌与 Aure Journal 主题测试。

覆盖：窗口标题与品牌文字、内部品牌常量、README 品牌与数据目录说明、
主题构建、80%～160% 各缩放倍率下主要页面与对话框加载、
选中 / Hover / 状态 / 重要性 token 关系。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLabel

import app as app_package
from app.config import paths
from app.config.settings import SettingsStore
from app.models.task import TaskViewStatus
from app.ui import theme
from app.ui.dialogs.goal_dialog import GoalDialog
from app.ui.dialogs.postpone_dialog import PostponeDialog
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.main_window import MainWindow, NAV_ITEMS
from app.ui.scaling import UiScaleManager
from app.utils import logger as logger_module

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_SCALE_LEVELS = (80, 110, 125, 150, 160)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(SettingsStore(tmp_path / "settings.json"), qapp)
    yield manager
    manager.set_percent(110)


# ---------- 品牌 ----------

def test_window_title_and_brand_labels(qapp, service, goal_service):
    window = MainWindow(service, goal_service)
    assert window.windowTitle() == "Aure Schedule"
    labels = [label.text() for label in window.findChildren(QLabel)]
    assert "Aure Schedule" in labels
    # 主要 UI 品牌文字不再出现旧品牌（含带下划线与空格两种写法）
    for text in labels:
        assert "Space Schedule" not in text
        assert "Space_Schedule" not in text
    # UI 中品牌不使用下划线写法
    assert "Aure_Schedule" not in labels
    window.close()


def test_internal_brand_constants():
    assert app_package.__version__ == "0.5.0"
    assert paths.APP_DIR_NAME == "Aure_Schedule"
    assert paths.DATABASE_FILE_NAME == "aure_schedule.db"
    assert logger_module.LOGGER_NAME == "aure_schedule"
    assert logger_module.LOG_FILE_NAME == "aure_schedule.log"


def test_readme_brand_and_data_dir():
    readme = (_PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    lines = readme.splitlines()
    assert lines[0].strip() == "# Aure Schedule"
    assert r"%APPDATA%\Aure_Schedule" in readme
    assert r'Set-Location "F:\Ai_project\Aure_Schedule"' in readme
    # 旧数据处理方式必须写明：不自动迁移、不删除
    assert "Space_Schedule" in readme
    assert "不会被" in readme or "不做" in readme


def test_botanical_assets_exist_locally():
    """枝条装饰为本地自制 SVG，不依赖网络资源。"""
    assets = paths.get_theme_assets_dir()
    for name in (
        "botanical_divider.svg",
        "botanical_corner_left.svg",
        "botanical_corner_right.svg",
    ):
        content = (assets / name).read_text(encoding="utf-8")
        assert "<svg" in content
        assert "http://www.w3.org/2000/svg" in content  # 仅命名空间声明
        assert "https://" not in content  # 无远程引用


# ---------- 主题构建 ----------

def test_theme_tokens_fully_replaced():
    for factor in (0.8, 1.0, 1.1, 1.25, 1.5, 1.6):
        qss = theme.build_stylesheet(factor)
        assert qss.strip()
        assert "@" not in qss, "存在未替换的颜色 token"


def test_theme_uses_paper_palette_not_starry():
    qss = theme.build_stylesheet(1.0)
    # 纸张与皮革基调进入全局样式
    assert theme.COLOR_BG.lower() in qss.lower()
    assert theme.COLOR_LEATHER.lower() in qss.lower()
    assert theme.COLOR_ACCENT.lower() in qss.lower()
    # 旧深色星空基调不再出现
    for legacy in ("#0E1424", "#111A2D", "#182136", "#8490E0", "#5361C8"):
        assert legacy.lower() not in qss.lower()


def test_cover_green_and_paper_page_layering():
    """墨绿是“书封和边界”，牛皮纸是“内容和阅读面”。"""
    from PySide6.QtGui import QColor

    bg = QColor(theme.COLOR_BG)
    sidebar = QColor(theme.COLOR_SIDEBAR)
    surface = QColor(theme.COLOR_SURFACE)
    card = QColor(theme.COLOR_CARD)
    # 书封为深墨绿：绿分量主导
    for cover in (bg, sidebar):
        assert cover.green() > cover.red()
        assert cover.green() > cover.blue()
    # 内页为明亮暖纸面：显著亮于书封，且不是绿色
    assert surface.lightness() - bg.lightness() > 100
    assert card.lightness() - sidebar.lightness() > 100
    for paper in (surface, card):
        assert paper.red() >= paper.green() >= paper.blue()


def test_five_star_paper_clearly_stronger_than_four_star():
    """5 星亮古金黄纸面必须明显强于 4 星琥珀，3 星以下不增强。"""
    five = theme.importance_row_background(5, TaskViewStatus.INCOMPLETE)
    four = theme.importance_row_background(4, TaskViewStatus.INCOMPLETE)
    three = theme.importance_row_background(3, TaskViewStatus.INCOMPLETE)
    assert five.alpha() > four.alpha() + 30
    assert five.lightness() > four.lightness()
    assert three.alpha() <= 36
    # 状态仍然优先：已逾期 / 已完成 5 星不叠加强化背景
    assert theme.importance_row_background(5, TaskViewStatus.OVERDUE) is None
    assert theme.importance_row_background(5, TaskViewStatus.COMPLETED) is None


def test_surface_layers_are_distinguishable():
    """普通纸面 / Hover / 选中 / 表面层次必须彼此可区分。"""
    layers = {
        theme.COLOR_CARD,
        theme.COLOR_SURFACE,
        theme.COLOR_PAPER_SECONDARY,
        theme.COLOR_PAPER_HOVER,
        theme.COLOR_PAPER_SELECTED,
    }
    assert len(layers) == 5


def test_status_colors_are_distinct_and_risk_first():
    status = {
        theme.COLOR_OVERDUE_TEXT,
        theme.COLOR_DELAYED_TEXT,
        theme.COLOR_WAITING,
        theme.COLOR_TEXT_COMPLETED,
        theme.COLOR_TEXT,
    }
    assert len(status) == 5


def test_importance_token_mapping_stable_for_all_stars():
    for star in range(1, 6):
        first = theme.importance_row_background(
            star, TaskViewStatus.INCOMPLETE
        )
        second = theme.importance_row_background(
            star, TaskViewStatus.INCOMPLETE
        )
        if star == 1:
            assert first is None and second is None
        else:
            assert first is not None
            assert first.rgba() == second.rgba()


# ---------- 多缩放倍率下的页面与对话框 ----------

def _seed_tasks(service, goal_service, dependency_service):
    today = date.today()
    goal = goal_service.create_goal(
        title="主题验收目标",
        goal_type="month",
        start_date=today,
        end_date=today + timedelta(days=30),
        progress=40,
    )
    pred = service.create_task(
        "前置任务", due_date=today + timedelta(days=5), importance=3
    )
    service.create_task(
        "等待任务",
        due_date=today + timedelta(days=2),
        importance=5,
        predecessor_ids=[pred.id],
        goal_ids=[goal.id],
    )
    service.create_task("逾期任务", due_date=today - timedelta(days=1))
    delayed = service.create_task(
        "延期任务", due_date=today + timedelta(days=1)
    )
    service.postpone_task(delayed.id, today + timedelta(days=4))
    done = service.create_task("完成任务", due_date=today)
    service.complete_task(done.id)


@pytest.mark.parametrize("percent", _SCALE_LEVELS)
def test_all_main_pages_load_at_scale(
    qapp, service, goal_service, dependency_service, scale_manager, percent
):
    _seed_tasks(service, goal_service, dependency_service)
    scale_manager.set_percent(percent)
    window = MainWindow(
        service, goal_service, dependency_service, scale_manager
    )
    for row in range(len(NAV_ITEMS)):
        window._nav.setCurrentRow(row)
        assert window._stack.currentIndex() == row
    assert window._overview._table.rowCount() == 5
    window.close()


@pytest.mark.parametrize("percent", (80, 150, 160))
def test_dialogs_open_at_extreme_scales(
    qapp, service, goal_service, scale_manager, percent
):
    scale_manager.set_percent(percent)
    factor = percent / 100
    task = service.create_task("对话框任务", due_date=date.today())

    task_dialog = TaskDialog(service, task=task)
    assert task_dialog.minimumWidth() == round(500 * factor)
    goal_dialog = GoalDialog(goal_service)
    assert goal_dialog.minimumWidth() == round(500 * factor)
    postpone_dialog = PostponeDialog(service, task)
    assert postpone_dialog.minimumWidth() == round(420 * factor)
