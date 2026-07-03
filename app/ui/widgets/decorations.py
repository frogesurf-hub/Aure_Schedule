"""Aure Journal 枝条装饰控件。

枝条只作页角与章节装饰，不承载信息。SVG 不可用（缺少 QtSvg 模块或
资源文件缺失）时优雅降级为普通细分隔线，布局与信息不受影响。
所有装饰尺寸走 spx() 基准换算，兼容 80%～160% 全局缩放。
"""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QWidget

from app.config.paths import get_theme_asset_path
from app.ui.scaling import spx
from app.utils.logger import get_logger

logger = get_logger("ui.decorations")

BRAND_DIVIDER_SVG = "botanical_divider.svg"
PAGE_ORNAMENT_SVG = "botanical_corner_right.svg"
EMPTY_STATE_SVG = "botanical_corner_left.svg"


def _create_svg_widget(asset_name: str) -> QWidget | None:
    """加载主题 SVG；QtSvg 缺失或资源异常时返回 None（由调用方降级）。"""
    try:
        from PySide6.QtSvgWidgets import QSvgWidget
    except ImportError:
        logger.info("QtSvgWidgets 不可用，枝条装饰降级为细分隔线")
        return None
    path = get_theme_asset_path(asset_name)
    if not path.is_file():
        logger.warning("枝条资源缺失，降级为细分隔线: %s", path)
        return None
    try:
        widget = QSvgWidget(str(path))
    except Exception:
        logger.exception("枝条资源加载失败，降级为细分隔线: %s", path)
        return None
    return widget


class BotanicalOrnament(QWidget):
    """固定基准尺寸的枝条装饰；QSvgWidget 会把内容渲染到当前尺寸，
    因此 apply_ui_scale() 重设尺寸即可随全局缩放适配。"""

    def __init__(
        self,
        asset_name: str,
        base_width: int,
        base_height: int,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._base_width = base_width
        self._base_height = base_height
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._svg = _create_svg_widget(asset_name)
        if self._svg is not None:
            layout.addWidget(self._svg)
        else:
            line = QFrame()
            line.setObjectName("brandDivider")
            line.setFixedHeight(1)
            layout.addWidget(line)
        self.apply_ui_scale()

    @property
    def is_svg(self) -> bool:
        return self._svg is not None

    def apply_ui_scale(self) -> None:
        self.setFixedSize(spx(self._base_width), spx(self._base_height))


class PageTitleRule(QWidget):
    """页面标题下的克制分隔线，末端带极小枝条；无 SVG 时为纯细线。"""

    _ORNAMENT_WIDTH = 44
    _ORNAMENT_HEIGHT = 18

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._line = QFrame()
        self._line.setObjectName("pageTitleRule")
        self._line.setFixedHeight(1)
        self._layout.addWidget(self._line, 1)
        self._ornament = BotanicalOrnament(
            PAGE_ORNAMENT_SVG, self._ORNAMENT_WIDTH, self._ORNAMENT_HEIGHT
        )
        if self._ornament.is_svg:
            self._layout.addWidget(self._ornament)
        else:
            # 无 SVG 支持：不加末端装饰，保持整条细线
            self._ornament.deleteLater()
            self._ornament = None
        self.apply_ui_scale()

    def apply_ui_scale(self) -> None:
        self._layout.setSpacing(spx(8))
        if self._ornament is not None:
            self._ornament.apply_ui_scale()
