"""TaskDialog taxonomy, selector filtering, and recurrence UX tests."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication

from PySide6.QtCore import Qt

from app.models.goal import GoalStatus, GoalType
from app.models.task import TaskViewStatus
from app.services.taxonomy_service import TaxonomyError
from app.ui.dialogs.task_dialog import TaskDialog
from app.ui.scaling import spx



@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@dataclass(frozen=True)
class _Option:
    id: int
    name: str


class _Taxonomy:
    def __init__(self):
        self.categories = [_Option(1, "学习"), _Option(2, "工作")]
        self.tags = [_Option(10, "Python"), _Option(20, "紧急")]

    def list_categories(self):
        return list(self.categories)

    def list_tags(self):
        return list(self.tags)


class _Service:
    def __init__(self, goals=(), linked_goal_ids=()):
        self.taxonomy = _Taxonomy()
        self.goals = list(goals)
        self.linked_goal_ids = set(linked_goal_ids)
        self.created = None
        self.updated = None

    def list_linkable_goals(self):
        return list(self.goals)

    def get_linked_goals(self, _task_id):
        return [
            goal for goal in self.goals if goal.id in self.linked_goal_ids
        ]

    @staticmethod
    def current_time():
        return datetime(2026, 7, 21, 12, 0)

    @staticmethod
    def plan_schedule_warning(*_args):
        return None

    @staticmethod
    def get_delay_history(_task_id):
        return []

    def create_task(self, **kwargs):
        self.created = kwargs

    def update_task(self, task_id, **kwargs):
        self.updated = (task_id, kwargs)


@dataclass
class _Candidate:
    id: int
    title: str
    category_id: int | None = None
    tag_ids: tuple[int, ...] = ()
    recurrence_rule_id: int | None = None
    description: str = ""
    due_time: object | None = None

    @property
    def due_date(self):
        return date(2026, 7, 21) + timedelta(days=self.id)

    @property
    def has_been_delayed(self):
        return False

    @property
    def is_recurrence_instance(self):
        return self.recurrence_rule_id is not None

    @staticmethod
    def view_status(_now):
        return TaskViewStatus.INCOMPLETE


class _DependencyService:
    def __init__(self, candidates, selected=()):
        self.candidates = list(candidates)
        self.selected = set(selected)

    def list_candidate_predecessors(self, exclude_task_id=None):
        return [
            item for item in self.candidates if item.id != exclude_task_id
        ]

    def list_predecessors(self, _task_id):
        return [item for item in self.candidates if item.id in self.selected]


def _goal(goal_id, title, category_id=None, tag_ids=()):
    return SimpleNamespace(
        id=goal_id,
        title=title,
        description="",
        goal_type=GoalType.WEEK,
        status=GoalStatus.ACTIVE,
        progress=25,
        category_id=category_id,
        tag_ids=tuple(tag_ids),
    )


def _editing_task(category_id=None, tag_ids=()):
    return SimpleNamespace(
        id=99,
        title="编辑对象",
        description="",
        due_date=date(2026, 7, 30),
        due_time=None,
        planned_date=None,
        planned_time=None,
        importance=3,
        original_due_date=None,
        original_due_time=None,
        delay_count=0,
        category_id=category_id,
        tag_ids=tuple(tag_ids),
        is_recurrence_instance=False,
    )


def _visible_ids(widget):
    return {
        int(widget.item(index).data(Qt.ItemDataRole.UserRole))
        for index in range(widget.count())
        if widget.item(index).data(Qt.ItemDataRole.UserRole) is not None
        and not widget.item(index).isHidden()
    }


def test_task_taxonomy_assignment_restores_and_saves(qapp):
    service = _Service()
    task = _editing_task(category_id=2, tag_ids=(10,))
    dialog = TaskDialog(service, task=task)

    assert dialog.selected_category_id() == 2
    assert dialog.selected_tag_ids() == [10]

    dialog._category_combo.setCurrentIndex(
        dialog._category_combo.findData(1)
    )
    for index in range(dialog._tag_list.count()):
        item = dialog._tag_list.item(index)
        if item.data(Qt.ItemDataRole.UserRole) == 20:
            item.setCheckState(Qt.CheckState.Checked)
    dialog._on_save()

    task_id, values = service.updated
    assert task_id == 99
    assert values["category_id"] == 1
    assert set(values["tag_ids"]) == {10, 20}

    create_service = _Service()
    create_dialog = TaskDialog(create_service)
    create_dialog._title_edit.setText("新任务")
    create_dialog._category_combo.setCurrentIndex(
        create_dialog._category_combo.findData(2)
    )
    for index in range(create_dialog._tag_list.count()):
        item = create_dialog._tag_list.item(index)
        if item.data(Qt.ItemDataRole.UserRole) == 20:
            item.setCheckState(Qt.CheckState.Checked)
    create_dialog._on_save()
    assert create_service.created["category_id"] == 2
    assert create_service.created["tag_ids"] == [20]


def test_goal_selector_combines_keyword_category_and_tag_or(qapp):
    goals = [
        _goal(1, "Alpha 中文", 1, (10,)),
        _goal(2, "alpha 第二项", 1, (20,)),
        _goal(3, "Gamma", 2, (10,)),
        _goal(4, "未分类目标", None, (20,)),
    ]
    dialog = TaskDialog(_Service(goals))
    assert dialog._goal_list.count() == 4
    assert dialog._goal_list.minimumHeight() == spx(168)

    dialog._goal_filter._keyword_edit.setText("中文")
    qapp.processEvents()
    assert _visible_ids(dialog._goal_list) == {1}
    dialog._goal_filter.clear_filters()
    dialog._goal_filter._keyword_edit.setText("完全不存在")
    qapp.processEvents()
    assert _visible_ids(dialog._goal_list) == set()
    assert dialog._goal_list.item(dialog._goal_list.count() - 1).text() == (
        "没有符合当前组合筛选的目标。"
    )
    dialog._goal_filter.clear_filters()
    assert dialog._goal_list.count() == 4

    dialog._goal_items[2][1].setCheckState(Qt.CheckState.Checked)
    dialog._goal_filter._keyword_edit.setText("ALPHA")
    combo = dialog._goal_filter._category_combo
    combo.setCurrentIndex(combo.findData(1))
    dialog._goal_filter._tag_actions[10].setChecked(True)
    qapp.processEvents()
    assert _visible_ids(dialog._goal_list) == {1}
    assert dialog.selected_goal_ids() == [2]

    dialog._goal_filter._tag_actions[20].setChecked(True)
    qapp.processEvents()
    assert _visible_ids(dialog._goal_list) == {1, 2}

    dialog._goal_filter.clear_filters()
    qapp.processEvents()
    assert _visible_ids(dialog._goal_list) == {1, 2, 3, 4}


def test_predecessor_hides_instances_but_preserves_selected_instance(qapp):
    regular = _Candidate(1, "普通前置", 1, (10,))
    hidden_instance = _Candidate(
        2, "周期实例 A", 2, (20,), recurrence_rule_id=7
    )
    selected_instance = _Candidate(
        3, "周期实例 B", 1, (10,), recurrence_rule_id=8
    )
    dependency = _DependencyService(
        [regular, hidden_instance, selected_instance], selected=(3,)
    )
    dialog = TaskDialog(
        _Service(), task=_editing_task(), dependency_service=dependency
    )

    assert not dialog._show_recurrence_instances_check.isChecked()
    assert _visible_ids(dialog._predecessor_list) == {1, 3}
    assert dialog.selected_predecessor_ids() == [3]
    assert dialog._predecessor_list.minimumHeight() == spx(168)

    dialog._predecessor_filter._keyword_edit.setText("DOES-NOT-MATCH")
    qapp.processEvents()
    assert _visible_ids(dialog._predecessor_list) == {3}
    assert dialog.selected_predecessor_ids() == [3]

    dialog._predecessor_filter.clear_filters()
    dialog._show_recurrence_instances_check.setChecked(True)
    qapp.processEvents()
    assert _visible_ids(dialog._predecessor_list) == {1, 2, 3}

    filtered = TaskDialog(_Service(), dependency_service=dependency)
    filtered._show_recurrence_instances_check.setChecked(True)
    filtered._predecessor_filter._keyword_edit.setText("周期")
    category_combo = filtered._predecessor_filter._category_combo
    category_combo.setCurrentIndex(category_combo.findData(2))
    filtered._predecessor_filter._tag_actions[20].setChecked(True)
    qapp.processEvents()
    assert _visible_ids(filtered._predecessor_list) == {2}
    filtered._predecessor_filter.clear_filters()
    qapp.processEvents()
    assert _visible_ids(filtered._predecessor_list) == {1, 2, 3}


def test_selector_lists_reserve_at_least_five_rows(qapp):
    goals = [_goal(index, f"目标 {index}") for index in range(1, 7)]
    candidates = [
        _Candidate(index, f"前置 {index}") for index in range(1, 7)
    ]
    dialog = TaskDialog(
        _Service(goals),
        dependency_service=_DependencyService(candidates),
    )
    dialog.show()
    qapp.processEvents()

    for widget in (dialog._goal_list, dialog._predecessor_list):
        assert widget.count() == 6
        row_height = max(
            widget.sizeHintForRow(index) for index in range(widget.count())
        )
        assert row_height > 0
        assert widget.minimumHeight() >= (
            row_height * 5 + widget.frameWidth() * 2
        )
    dialog.close()
class _FailingTaxonomy:
    def list_categories(self):
        raise TaxonomyError("读取失败")

    def list_tags(self):
        raise TaxonomyError("读取失败")


def test_task_taxonomy_load_failure_preserves_existing_assignment(qapp):
    service = _Service()
    service.taxonomy = _FailingTaxonomy()
    task = _editing_task(category_id=2, tag_ids=(10,))
    dialog = TaskDialog(service, task=task)

    assert not dialog._category_combo.isEnabled()
    assert not dialog._tag_list.isEnabled()
    assert dialog.selected_category_id() == 2
    assert dialog.selected_tag_ids() == [10]

    dialog._on_save()
    _task_id, values = service.updated
    assert values["category_id"] == 2
    assert values["tag_ids"] == [10]
def test_task_dialog_refresh_clears_deleted_taxonomy_and_keeps_links(qapp):
    goal = _goal(1, "关联目标", 1, (10,))
    candidate = _Candidate(7, "保留前置", 1, (10,))
    service = _Service([goal], linked_goal_ids=(1,))
    dependency = _DependencyService([candidate], selected=(7,))
    dialog = TaskDialog(
        service,
        task=_editing_task(category_id=1, tag_ids=(10,)),
        dependency_service=dependency,
    )
    assert dialog._tag_list.property("taxonomyRole") == "tags"
    assert dialog._category_combo.property("taxonomyRole") == "category"

    dialog._goal_filter._category_combo.setCurrentIndex(
        dialog._goal_filter._category_combo.findData(1)
    )
    dialog._goal_filter._tag_actions[10].trigger()
    service.taxonomy.categories = [_Option(2, "工作")]
    service.taxonomy.tags = [_Option(20, "紧急")]

    dialog.refresh_taxonomy()

    assert dialog.selected_category_id() is None
    assert dialog.selected_tag_ids() == []
    assert dialog._goal_filter.category_filter is None
    assert dialog._goal_filter.selected_tag_ids == set()
    assert dialog.selected_goal_ids() == [1]
    assert dialog.selected_predecessor_ids() == [7]
