"""Reusable keyword, category, and tag filtering controls."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QKeyEvent, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from app.ui.scaling import spx


class _NamedOption(Protocol):
    """Minimum option interface; concrete data models are not required."""

    id: int
    name: str

_TAG_UNCHECKED_BACKGROUND = QColor("#EAD8B8")
_TAG_UNCHECKED_BORDER = QColor("#B99A68")
_TAG_UNCHECKED_TEXT = QColor("#2C211B")
_TAG_CHECKED_BACKGROUND = QColor("#526149")
_TAG_CHECKED_BORDER = QColor("#394638")
_TAG_CHECKED_TEXT = QColor("#FFF7E8")
_TAG_DISABLED_BACKGROUND = QColor("#EFE4CC")
_TAG_DISABLED_TEXT = QColor("#8B7968")


def category_badge_text(name: str | None) -> str:
    """Format a single primary classification distinctly from tag chips."""
    normalized = str(name or "").strip() or "未分类"
    return f"分类：{normalized}"


def tag_badges_text(names: Iterable[str]) -> str:
    """Format multiple supplemental attributes as separate textual chips."""
    normalized = [str(name).strip() for name in names if str(name).strip()]
    return "  ".join(f"#{name}" for name in normalized) or "—"


def configure_category_combo(combo: QComboBox) -> None:
    """Give the single-choice category control a primary badge treatment."""
    combo.setProperty("taxonomyRole", "category")
    combo.setAccessibleDescription("唯一主要归属，只能选择一个分类")
    combo.setToolTip("主分类是唯一主要归属；未选择时为“未分类”。")
    combo.setStyleSheet(
        "QComboBox[taxonomyRole='category'] {"
        " background-color: #EEF0E7; border: 2px solid #526149;"
        " border-radius: 7px; padding: 6px 10px; color: #26382E;"
        " font-weight: 600; }"
        "QComboBox[taxonomyRole='category']:hover {"
        " background-color: #E4E9DC; border-color: #394638; }"
        "QComboBox[taxonomyRole='category']:focus {"
        " border-color: #B88624; }"
    )


class _TagPillDelegate(QStyledItemDelegate):
    """Paint each checkable tag as a separate, high-contrast pill block."""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt API
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), spx(34)))
        return size

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index,
    ) -> None:
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        flags = index.flags()
        enabled = bool(flags & Qt.ItemFlag.ItemIsEnabled)
        checked = (
            index.data(Qt.ItemDataRole.CheckStateRole)
            in (
                Qt.CheckState.Checked,
                Qt.CheckState.Checked.value,
            )
        )

        if not enabled:
            background = _TAG_DISABLED_BACKGROUND
            border = _TAG_UNCHECKED_BORDER
            foreground = _TAG_DISABLED_TEXT
        elif checked:
            background = _TAG_CHECKED_BACKGROUND
            border = _TAG_CHECKED_BORDER
            foreground = _TAG_CHECKED_TEXT
        else:
            background = _TAG_UNCHECKED_BACKGROUND
            border = _TAG_UNCHECKED_BORDER
            foreground = _TAG_UNCHECKED_TEXT

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pill = option.rect.adjusted(spx(5), spx(3), -spx(5), -spx(3))
        painter.setBrush(background)
        painter.setPen(QPen(border, max(1, spx(1))))
        painter.drawRoundedRect(pill, spx(8), spx(8))

        marker_size = spx(15)
        marker = QRect(
            pill.left() + spx(8),
            pill.center().y() - marker_size // 2,
            marker_size,
            marker_size,
        )
        painter.setBrush(
            _TAG_CHECKED_TEXT if checked else QColor("#FCF6E9")
        )
        painter.setPen(QPen(foreground if checked else border, max(1, spx(1))))
        painter.drawRoundedRect(marker, spx(4), spx(4))
        if checked:
            painter.setPen(QPen(_TAG_CHECKED_BACKGROUND, max(1, spx(2))))
            painter.drawLine(
                marker.left() + spx(3),
                marker.center().y(),
                marker.center().x() - spx(1),
                marker.bottom() - spx(3),
            )
            painter.drawLine(
                marker.center().x() - spx(1),
                marker.bottom() - spx(3),
                marker.right() - spx(2),
                marker.top() + spx(3),
            )

        font = option.font
        font.setBold(checked)
        painter.setFont(font)
        painter.setPen(foreground)
        text_rect = pill.adjusted(spx(31), 0, -spx(8), 0)
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            text,
        )
        if option.state & QStyle.StateFlag.State_HasFocus:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#B88624"), max(1, spx(1))))
            painter.drawRoundedRect(
                pill.adjusted(spx(1), spx(1), -spx(1), -spx(1)),
                spx(7),
                spx(7),
            )
        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:  # noqa: N802
        flags = index.flags()
        if not (
            flags & Qt.ItemFlag.ItemIsEnabled
            and flags & Qt.ItemFlag.ItemIsUserCheckable
        ):
            return False
        activate = (
            isinstance(event, QMouseEvent)
            and event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
            and option.rect.contains(event.position().toPoint())
        ) or (
            isinstance(event, QKeyEvent)
            and event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Select)
        )
        if not activate:
            return False
        checked = (
            index.data(Qt.ItemDataRole.CheckStateRole)
            in (
                Qt.CheckState.Checked,
                Qt.CheckState.Checked.value,
            )
        )
        return model.setData(
            index,
            Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked,
            Qt.ItemDataRole.CheckStateRole,
        )


class TagListWidget(QListWidget):
    """Multi-select tag list whose rows read as independent pill blocks."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setProperty("taxonomyRole", "tags")
        self.setAccessibleDescription("补充属性，可同时选择多个标签")
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setUniformItemSizes(True)
        self.setSpacing(spx(1))
        self.setItemDelegate(_TagPillDelegate(self))
        self.setStyleSheet(
            "QListWidget[taxonomyRole='tags'] {"
            " background-color: #FCF6E9; border: 1px solid #C7AE87;"
            " border-radius: 7px; padding: 3px; color: #2C211B; }"
        )


class TaxonomyFilterBar(QWidget):
    """Keyword, single-category, and multi-tag combination filter.

    category_filter uses None for all categories, 0 for uncategorized items,
    and a positive integer for a custom category ID. Multiple selected tags
    use OR semantics: matching any selected tag is sufficient for the tag
    condition.
    """

    filters_changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("taxonomyFilterBar")
        self._selected_tag_ids: set[int] = set()
        self._tag_names: dict[int, str] = {}
        self._tag_actions: dict[int, QAction] = {}
        self._build_ui()
        self.set_options((), ())

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(spx(7))

        self._keyword_edit = QLineEdit()
        self._keyword_edit.setObjectName("taxonomyKeywordEdit")
        self._keyword_edit.setPlaceholderText("搜索关键词")
        self._keyword_edit.setClearButtonEnabled(True)
        self._keyword_edit.setAccessibleName("关键词")
        self._keyword_edit.textChanged.connect(self._on_basic_filter_changed)
        layout.addWidget(self._keyword_edit, 1)

        self._category_combo = QComboBox()
        self._category_combo.setObjectName("taxonomyCategoryCombo")
        self._category_combo.setAccessibleName("分类筛选")
        self._category_combo.currentIndexChanged.connect(
            self._on_basic_filter_changed
        )
        layout.addWidget(self._category_combo)

        self._tag_button = QPushButton()
        self._tag_button.setObjectName("taxonomyTagButton")
        self._tag_button.setAccessibleName("标签筛选，满足任一")
        self._tag_button.setToolTip(
            "可多选；项目满足任一所选标签即可显示。"
        )
        self._tag_menu = QMenu(self._tag_button)
        self._tag_button.setMenu(self._tag_menu)
        layout.addWidget(self._tag_button)

        self._clear_button = QPushButton("清空筛选")
        self._clear_button.setObjectName("taxonomyClearButton")
        self._clear_button.clicked.connect(self.clear_filters)
        layout.addWidget(self._clear_button)

    @property
    def keyword(self) -> str:
        """Return the keyword with surrounding whitespace removed."""
        return self._keyword_edit.text().strip()

    @property
    def category_filter(self) -> int | None:
        """Return None=all, 0=uncategorized, or a positive category ID."""
        value = self._category_combo.currentData()
        return None if value is None else int(value)

    @property
    def selected_tag_ids(self) -> set[int]:
        """Return a copy of selected tag IDs (matching any selected tag)."""
        return set(self._selected_tag_ids)

    def set_clear_button_visible(self, visible: bool) -> None:
        """Let composite filter pages provide one unified clear action."""
        self._clear_button.setVisible(bool(visible))

    def focus_keyword(self) -> None:
        """Focus and select the keyword field for Ctrl+F integrations."""
        self._keyword_edit.setFocus()
        self._keyword_edit.selectAll()

    def set_options(
        self,
        categories: Iterable[_NamedOption],
        tags: Iterable[_NamedOption],
    ) -> None:
        """Replace options while preserving filters that remain valid."""
        category_options = self._normalize_options(categories, "分类")
        tag_options = self._normalize_options(tags, "标签")
        old_category = (
            self.category_filter if self._category_combo.count() else None
        )
        old_tags = set(self._selected_tag_ids)

        self._category_combo.blockSignals(True)
        self._category_combo.clear()
        self._category_combo.addItem("全部分类", None)
        self._category_combo.addItem("未分类", 0)
        for option_id, name in category_options:
            self._category_combo.addItem(name, option_id)
        category_ids = {option_id for option_id, _name in category_options}
        if old_category in (None, 0) or old_category in category_ids:
            target_category = old_category
        else:
            target_category = None
        self._category_combo.setCurrentIndex(
            self._category_index(target_category)
        )
        self._category_combo.blockSignals(False)

        self._tag_menu.clear()
        self._tag_actions.clear()
        self._tag_names = dict(tag_options)
        self._selected_tag_ids &= set(self._tag_names)
        for tag_id, name in tag_options:
            action = QAction(name, self._tag_menu)
            action.setCheckable(True)
            action.setData(tag_id)
            action.setChecked(tag_id in self._selected_tag_ids)
            action.toggled.connect(
                lambda checked, selected_id=tag_id: self._on_tag_toggled(
                    selected_id, checked
                )
            )
            self._tag_menu.addAction(action)
            self._tag_actions[tag_id] = action

        self._tag_button.setEnabled(bool(tag_options))
        self._update_tag_button_text()
        self._sync_clear_button()
        if (
            target_category != old_category
            or self._selected_tag_ids != old_tags
        ):
            self.filters_changed.emit()

    @staticmethod
    def _normalize_options(
        options: Iterable[_NamedOption], kind: str
    ) -> list[tuple[int, str]]:
        result: list[tuple[int, str]] = []
        seen: set[int] = set()
        for option in options:
            try:
                option_id = int(option.id)
                name = str(option.name).strip()
            except (AttributeError, TypeError, ValueError):
                raise ValueError(
                    f"{kind}选项必须提供有效的 id 和 name。"
                ) from None
            if option_id <= 0 or not name:
                raise ValueError(
                    f"{kind}选项必须使用正整数 ID 和非空名称。"
                )
            if option_id in seen:
                raise ValueError(f"{kind}选项 ID 不能重复：{option_id}。")
            seen.add(option_id)
            result.append((option_id, name))
        return result

    def _category_index(self, value: int | None) -> int:
        for index in range(self._category_combo.count()):
            if self._category_combo.itemData(index) == value:
                return index
        return 0

    def _on_basic_filter_changed(self, *_args) -> None:
        self._sync_clear_button()
        self.filters_changed.emit()

    def _on_tag_toggled(self, tag_id: int, checked: bool) -> None:
        if checked:
            self._selected_tag_ids.add(tag_id)
        else:
            self._selected_tag_ids.discard(tag_id)
        self._update_tag_button_text()
        self._sync_clear_button()
        self.filters_changed.emit()

    def _update_tag_button_text(self) -> None:
        if not self._tag_names:
            text = "标签（满足任一）：暂无标签"
        elif not self._selected_tag_ids:
            text = "标签（满足任一）：全部"
        elif len(self._selected_tag_ids) == 1:
            tag_id = next(iter(self._selected_tag_ids))
            text = f"标签（满足任一）：{self._tag_names[tag_id]}"
        else:
            text = (
                f"标签（满足任一）：已选 {len(self._selected_tag_ids)} 项"
            )
        self._tag_button.setText(text)

    def _sync_clear_button(self) -> None:
        self._clear_button.setEnabled(
            bool(self._keyword_edit.text())
            or self.category_filter is not None
            or bool(self._selected_tag_ids)
        )

    def clear_filters(self) -> None:
        """Clear every condition and emit at most one change signal."""
        changed = (
            bool(self._keyword_edit.text())
            or self.category_filter is not None
            or bool(self._selected_tag_ids)
        )
        if not changed:
            return

        self._keyword_edit.blockSignals(True)
        self._category_combo.blockSignals(True)
        self._keyword_edit.clear()
        self._category_combo.setCurrentIndex(self._category_index(None))
        self._keyword_edit.blockSignals(False)
        self._category_combo.blockSignals(False)

        self._selected_tag_ids.clear()
        for action in self._tag_actions.values():
            previous = action.blockSignals(True)
            action.setChecked(False)
            action.blockSignals(previous)
        self._update_tag_button_text()
        self._sync_clear_button()
        self.filters_changed.emit()
