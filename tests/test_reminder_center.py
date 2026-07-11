"""v1.1.1 提醒中心：分类服务、页面、通知点击跳转、托盘与首页入口。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, datetime, timedelta

import pytest
from PySide6.QtWidgets import QApplication

from app.config.settings import SettingsStore
from app.models.reminder import (
    ReminderBatch,
    ReminderKind,
    ReminderSeverity,
    category_for_batch,
)
from app.services.notification_service import (
    FakeNotifier,
    FallbackNotifier,
    InAppToastNotifier,
    notify_batch,
)
from app.services.recurring_task_service import RecurringTaskService
from app.services.reminder_center_service import (
    REMINDER_CATEGORY_LABELS,
    ReminderCategory,
    ReminderCenterService,
    normalize_category,
)
from app.services.reminder_scheduler import ReminderScheduler
from app.services.reminder_service import ReminderService
from app.services.task_service import TaskService
from app.ui.main_window import NAV_ITEMS, NAV_REMINDER, MainWindow
from app.ui.pages import reminder_center_page as page_module
from app.ui.pages.reminder_center_page import ReminderCenterPage
from app.ui.scaling import UiScaleManager
from app.ui.tray_controller import TrayController

NOW = datetime(2026, 7, 15, 12, 0, 0)
TODAY = NOW.date()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def clock_service(repository, link_repository):
    return TaskService(
        repository, clock=lambda: NOW, link_repository=link_repository
    )


@pytest.fixture
def recurring(rule_repository, repository):
    """以 NOW 为“今天”的周期服务（实例从今天起生成）。"""
    return RecurringTaskService(
        rule_repository, repository, clock=lambda: NOW
    )


@pytest.fixture
def past_recurring(rule_repository, repository):
    """把“今天”固定在两天前，用于制造已逾期的周期实例。"""
    past = NOW - timedelta(days=2)
    return RecurringTaskService(
        rule_repository, repository, clock=lambda: past
    )


@pytest.fixture
def center(clock_service):
    return ReminderCenterService(clock_service)


@pytest.fixture
def reminders(clock_service, reminder_repository, dependency_service):
    return ReminderService(
        clock_service, reminder_repository, clock=lambda: NOW,
        dependency_service=dependency_service,
    )


@pytest.fixture
def settings(tmp_path):
    return SettingsStore(tmp_path / "settings.json")


@pytest.fixture
def scale_manager(qapp, tmp_path):
    manager = UiScaleManager(SettingsStore(tmp_path / "scale.json"), qapp)
    yield manager
    manager.set_percent(110)


def _make_window(qapp, clock_service, goal_service, dependency_service,
                 recurring, reminders, settings):
    window = MainWindow(
        clock_service, goal_service, dependency_service,
        recurring_service=recurring,
        reminder_service=reminders, settings_store=settings,
    )
    if window._tray is not None:
        window._tray.hide()
    window._tray = TrayController(
        window, scheduler=window._scheduler, settings_store=settings,
        parent=window, available=True,
    )
    return window


# ---------- 14.1 ReminderCenterService ----------

def test_overdue_regular_task(clock_service, center):
    task = clock_service.create_task(
        "逾期普通", due_date=TODAY - timedelta(days=2), now=NOW
    )
    section = center.snapshot().section(ReminderCategory.OVERDUE)
    assert [t.id for t in section.regular] == [task.id]
    assert section.rule_summaries == ()
    assert section.overridden == ()


def test_overdue_recurring_aggregated_to_one_card(past_recurring, center):
    rule = past_recurring.create_rule("每日晨读", "daily", TODAY - timedelta(days=2))
    section = center.snapshot().section(ReminderCategory.OVERDUE)
    assert section.regular == ()
    assert section.rule_count == 1
    summary = section.rule_summaries[0]
    assert summary.rule_id == rule.id
    # 两天前与昨天的实例逾期（今天的实例是今日截止）
    assert summary.instance_count == 2
    assert summary.earliest_date == TODAY - timedelta(days=2)
    assert summary.max_overdue_days == 2
    assert {
        t.recurrence_occurrence_date for t in summary.instances
    } == {TODAY - timedelta(days=2), TODAY - timedelta(days=1)}


def test_today_due_requires_not_overdue(clock_service, center):
    late = clock_service.create_task(
        "今天已过点", due_date=TODAY, due_time="09:00", now=NOW
    )
    ahead = clock_service.create_task(
        "今天未过点", due_date=TODAY, due_time="23:00", now=NOW
    )
    allday = clock_service.create_task("今天全天", due_date=TODAY, now=NOW)
    snapshot = center.snapshot()
    today_ids = {t.id for t in snapshot.section(ReminderCategory.TODAY_DUE).regular}
    overdue_ids = {t.id for t in snapshot.section(ReminderCategory.OVERDUE).regular}
    assert today_ids == {ahead.id, allday.id}
    assert overdue_ids == {late.id}


def test_today_incomplete_planned_today(clock_service, center):
    task = clock_service.create_task(
        "今天计划", due_date=TODAY + timedelta(days=5),
        planned_date=TODAY, now=NOW,
    )
    other = clock_service.create_task(
        "无计划", due_date=TODAY + timedelta(days=5), now=NOW
    )
    section = center.snapshot().section(ReminderCategory.TODAY_INCOMPLETE)
    ids = {t.id for t in section.regular}
    assert task.id in ids and other.id not in ids


def test_recurring_occurrence_today_with_due_offset(recurring, center):
    """occurrence 今天、截止在 3 天后：属于今日未完成，不与今日截止混淆。"""
    recurring.create_rule("今天发生", "daily", TODAY, due_offset_days=3)
    snapshot = center.snapshot()
    incomplete = snapshot.section(ReminderCategory.TODAY_INCOMPLETE)
    assert incomplete.rule_count == 1
    assert any(
        t.recurrence_occurrence_date == TODAY
        for t in incomplete.rule_summaries[0].instances
    )
    assert snapshot.section(ReminderCategory.TODAY_DUE).rule_summaries == ()


def test_override_moved_instance_not_today_incomplete(
    clock_service, recurring, center
):
    rule = recurring.create_rule("会移走", "daily", TODAY, due_offset_days=5)
    instance = next(
        t for t in clock_service.list_tasks(source="all", now=NOW)
        if t.recurrence_rule_id == rule.id
        and t.recurrence_occurrence_date == TODAY
    )
    clock_service.update_task(
        instance.id, instance.title, instance.due_date,
        planned_date=TODAY + timedelta(days=2), now=NOW,
    )
    section = center.snapshot().section(ReminderCategory.TODAY_INCOMPLETE)
    assert all(t.id != instance.id for t in section.overridden)
    assert all(
        instance.id not in {t.id for t in s.instances}
        for s in section.rule_summaries
    )


def test_upcoming_window_1_to_15_days(clock_service, center):
    tomorrow = clock_service.create_task(
        "明天", due_date=TODAY + timedelta(days=1), now=NOW
    )
    edge = clock_service.create_task(
        "十五天", due_date=TODAY + timedelta(days=15), now=NOW
    )
    section = center.snapshot().section(ReminderCategory.UPCOMING)
    assert {t.id for t in section.regular} == {tomorrow.id, edge.id}


def test_16_days_not_upcoming(clock_service, center):
    clock_service.create_task(
        "十六天", due_date=TODAY + timedelta(days=16), now=NOW
    )
    snapshot = center.snapshot()
    assert snapshot.count(ReminderCategory.UPCOMING) == 0
    assert snapshot.count(ReminderCategory.ALL) == 0


def test_completed_task_hidden(clock_service, center):
    task = clock_service.create_task(
        "已完成", due_date=TODAY - timedelta(days=1), now=NOW
    )
    clock_service.complete_task(task.id, now=NOW)
    assert center.snapshot().count(ReminderCategory.ALL) == 0


def test_skipped_instance_hidden(clock_service, recurring, center):
    rule = recurring.create_rule("会跳过", "daily", TODAY)
    before = center.snapshot().section(ReminderCategory.TODAY_DUE)
    assert before.rule_count == 1
    assert before.rule_summaries[0].instance_count == 1
    instance = next(
        t for t in clock_service.list_tasks(source="all", now=NOW)
        if t.recurrence_rule_id == rule.id
        and t.recurrence_occurrence_date == TODAY
    )
    recurring.skip_occurrence(instance)
    after = center.snapshot().section(ReminderCategory.TODAY_DUE)
    assert after.rule_summaries == ()      # 今天唯一实例被跳过，卡消失


def test_all_category_dedup_by_priority(clock_service, center):
    """计划今天 + 今天截止：全部关注只出现一次并归入今日截止。"""
    task = clock_service.create_task(
        "双重身份", due_date=TODAY, due_time="23:00",
        planned_date=TODAY, now=NOW,
    )
    planned_soon = clock_service.create_task(
        "计划今天截止在后", due_date=TODAY + timedelta(days=3),
        planned_date=TODAY, now=NOW,
    )
    snapshot = center.snapshot()
    all_ids = [t.id for t in snapshot.section(ReminderCategory.ALL).regular]
    assert all_ids.count(task.id) == 1
    assert all_ids.count(planned_soon.id) == 1
    assert task.id in {
        t.id for t in snapshot.section(ReminderCategory.TODAY_DUE).regular
    }
    # 单分类视图：近期截止按定义仍包含它；全部关注中归今日未完成
    assert planned_soon.id in {
        t.id
        for t in snapshot.section(ReminderCategory.TODAY_INCOMPLETE).regular
    }


def test_regular_recurring_split(clock_service, recurring, center):
    regular = clock_service.create_task("普通", due_date=TODAY, now=NOW)
    rule = recurring.create_rule("周期", "daily", TODAY)
    section = center.snapshot().section(ReminderCategory.TODAY_DUE)
    assert [t.id for t in section.regular] == [regular.id]
    assert section.rule_count == 1
    assert section.rule_summaries[0].rule_id == rule.id
    assert section.overridden == ()


def test_snapshot_counts_consistent(clock_service, recurring, center):
    clock_service.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    clock_service.create_task("今天", due_date=TODAY, now=NOW)
    clock_service.create_task(
        "近期", due_date=TODAY + timedelta(days=3), now=NOW
    )
    snapshot = center.snapshot()
    for category in (
        ReminderCategory.OVERDUE, ReminderCategory.TODAY_DUE,
        ReminderCategory.UPCOMING, ReminderCategory.ALL,
    ):
        section = snapshot.section(category)
        assert snapshot.count(category) == (
            len(section.regular) + section.instance_count
        )
    assert snapshot.count(ReminderCategory.ALL) == 3


def test_injectable_clock_changes_categories(clock_service, center):
    clock_service.create_task(
        "晚上截止", due_date=TODAY, due_time="23:00", now=NOW
    )
    noon = center.snapshot(now=NOW)
    late = center.snapshot(now=datetime(2026, 7, 15, 23, 30, 0))
    assert noon.count(ReminderCategory.TODAY_DUE) == 1
    assert noon.count(ReminderCategory.OVERDUE) == 0
    assert late.count(ReminderCategory.TODAY_DUE) == 0
    assert late.count(ReminderCategory.OVERDUE) == 1


def test_normalize_category_fallback():
    assert normalize_category("overdue") is ReminderCategory.OVERDUE
    assert normalize_category(ReminderCategory.UPCOMING) is ReminderCategory.UPCOMING
    assert normalize_category(None) is ReminderCategory.ALL
    assert normalize_category("nonsense") is ReminderCategory.ALL


# ---------- 14.2 ReminderCenterPage ----------

def _page(center, clock_service, dependency_service=None, recurring=None,
          scale_manager=None):
    return ReminderCenterPage(
        center, clock_service,
        dependency_service=dependency_service,
        recurring_service=recurring,
        scale_manager=scale_manager,
    )


def _rows(box):
    rows = []
    for index in range(box.count()):
        widget = box.itemAt(index).widget()
        if widget is not None and widget.metaObject().className() != "QLabel":
            rows.append(widget)
    return rows


def test_page_loads_with_nav_entry(
    qapp, clock_service, goal_service, dependency_service, recurring,
    reminders, settings
):
    assert "提醒中心" in NAV_ITEMS
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring, reminders, settings,
    )
    window._nav.setCurrentRow(NAV_REMINDER)
    assert isinstance(window._stack.currentWidget(), ReminderCenterPage)
    window.close()


def test_category_buttons_switch(qapp, center, clock_service):
    page = _page(center, clock_service)
    for category in (
        ReminderCategory.OVERDUE, ReminderCategory.TODAY_DUE,
        ReminderCategory.TODAY_INCOMPLETE, ReminderCategory.UPCOMING,
        ReminderCategory.ALL,
    ):
        page._category_buttons[category].click()
        assert page.current_category is category
        assert page._category_buttons[category].isChecked()


def test_sections_show_complete_lists_not_truncated(
    qapp, clock_service, past_recurring, center
):
    for index in range(12):
        clock_service.create_task(
            f"逾期 {index}", due_date=TODAY - timedelta(days=1), now=NOW
        )
    past_recurring.create_rule("逾期周期", "daily", TODAY - timedelta(days=2))
    page = _page(center, clock_service)
    page.set_category(ReminderCategory.OVERDUE)
    assert len(_rows(page._regular_box)) == 12       # 不截断“另有 N 项”
    assert len(_rows(page._recurring_box)) == 1      # 同一规则聚合为一张卡
    assert "普通任务（12）" == page._regular_title.text()
    assert "周期规则（1）" == page._recurring_title.text()
    assert "单独调整的周期实例（0）" == page._overridden_title.text()


def test_click_row_opens_task_dialog(
    qapp, clock_service, center, monkeypatch
):
    task = clock_service.create_task("点我", due_date=TODAY, now=NOW)
    opened = []

    class _FakeDialog:
        class DialogCode:
            Accepted = 1
            Rejected = 0

        def __init__(self, service, task=None, parent=None, **kwargs):
            opened.append(task.id)

        def exec(self):
            return self.DialogCode.Rejected

    monkeypatch.setattr(page_module, "TaskDialog", _FakeDialog)
    page = _page(center, clock_service)
    page.set_category(ReminderCategory.TODAY_DUE)
    row = _rows(page._regular_box)[0]
    row.clicked.emit(task.id)
    assert opened == [task.id]


def test_complete_task_disappears_after_refresh(
    qapp, clock_service, center
):
    task = clock_service.create_task("完成我", due_date=TODAY, now=NOW)
    page = _page(center, clock_service)
    page.set_category(ReminderCategory.TODAY_DUE)
    assert len(_rows(page._regular_box)) == 1
    clock_service.complete_task(task.id, now=NOW)
    page.refresh()
    assert len(_rows(page._regular_box)) == 0
    assert "没有需要处理的普通任务" in page._regular_box.itemAt(0).widget().text()


def test_postpone_recategorizes(qapp, clock_service, center):
    task = clock_service.create_task(
        "延我", due_date=TODAY, due_time="23:00", now=NOW
    )
    page = _page(center, clock_service)
    page.set_category(ReminderCategory.TODAY_DUE)
    assert len(_rows(page._regular_box)) == 1
    clock_service.postpone_task(task.id, TODAY + timedelta(days=3), now=NOW)
    page.refresh()
    assert len(_rows(page._regular_box)) == 0
    page.set_category(ReminderCategory.UPCOMING)
    assert len(_rows(page._regular_box)) == 1


def test_empty_states(qapp, center, clock_service):
    page = _page(center, clock_service)
    assert "没有需要处理的普通任务" in page._regular_box.itemAt(0).widget().text()
    assert "没有需要处理的周期规则" in page._recurring_box.itemAt(0).widget().text()
    assert "没有单独调整的周期实例" in (
        page._overridden_box.itemAt(0).widget().text()
    )


def test_summary_separates_rule_and_instance_counts(
    qapp, clock_service, recurring, center
):
    clock_service.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    recurring.create_rule("今日周期", "daily", TODAY)
    page = _page(center, clock_service, recurring=recurring)
    text = page._summary_label.text()
    assert (
        "当前逾期 1 项（普通任务 1 · 周期规则 0 · 周期实例 0）" in text
    )
    assert (
        "今日截止 1 项（普通任务 0 · 周期规则 1 · 周期实例 1）" in text
    )


def test_rule_card_shows_source_status_and_counts(
    qapp, clock_service, recurring
):
    recurring.create_rule("晨读", "daily", TODAY)
    center = ReminderCenterService(
        clock_service, recurring_service=recurring
    )
    page = _page(center, clock_service, recurring=recurring)
    page.set_category(ReminderCategory.TODAY_DUE)
    card = _rows(page._recurring_box)[0]
    from PySide6.QtWidgets import QLabel, QPushButton

    texts = " ".join(label.text() for label in card.findChildren(QLabel))
    assert "↻ 每日" in texts
    assert "晨读" in texts
    assert "进行中" in texts     # 复用周期任务页的规则状态标签
    assert "今日截止 1 次" in texts
    assert "本分类涉及 1 次" in texts
    buttons = [
        b.text() for b in card.findChildren(QPushButton)
    ]
    assert "查看周期规则" in buttons


@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_page_builds_at_all_scales(
    qapp, center, clock_service, scale_manager, percent
):
    scale_manager.set_percent(percent)
    page = _page(center, clock_service, scale_manager=scale_manager)
    assert page._summary_label is not None


# ---------- 周期规则聚合（v1.1.1 修正） ----------

def test_ten_instances_aggregate_to_one_card(rule_repository, repository, center):
    ten_days_ago = NOW - timedelta(days=10)
    service = RecurringTaskService(
        rule_repository, repository, clock=lambda: ten_days_ago
    )
    rule = service.create_rule("十天规则", "daily", TODAY - timedelta(days=10))
    section = center.snapshot().section(ReminderCategory.OVERDUE)
    assert section.rule_count == 1
    summary = section.rule_summaries[0]
    assert summary.rule_id == rule.id
    assert summary.instance_count == 10          # 十天前 ~ 昨天
    assert summary.earliest_date == TODAY - timedelta(days=10)
    assert summary.max_overdue_days == 10
    assert section.overridden == ()


def test_two_rules_two_cards(past_recurring, center):
    first = past_recurring.create_rule("规则甲", "daily", TODAY - timedelta(days=2))
    second = past_recurring.create_rule("规则乙", "daily", TODAY - timedelta(days=2))
    section = center.snapshot().section(ReminderCategory.OVERDUE)
    assert section.rule_count == 2
    assert {s.rule_id for s in section.rule_summaries} == {first.id, second.id}


def test_override_instance_excluded_from_aggregation(
    clock_service, past_recurring, center
):
    rule = past_recurring.create_rule("有例外", "daily", TODAY - timedelta(days=2))
    instance = next(
        t for t in clock_service.list_tasks(source="all", now=NOW)
        if t.recurrence_rule_id == rule.id
        and t.recurrence_occurrence_date == TODAY - timedelta(days=1)
    )
    clock_service.update_task(
        instance.id, "改过的实例", instance.due_date, now=NOW
    )
    section = center.snapshot().section(ReminderCategory.OVERDUE)
    assert section.rule_count == 1
    assert section.rule_summaries[0].instance_count == 1    # 只剩未修改的
    assert [t.id for t in section.overridden] == [instance.id]
    assert section.instance_count == 2                      # 实例总数仍真实


def test_postponed_instance_listed_standalone(
    clock_service, past_recurring, center
):
    rule = past_recurring.create_rule("会延期", "daily", TODAY - timedelta(days=2))
    instance = next(
        t for t in clock_service.list_tasks(source="all", now=NOW)
        if t.recurrence_rule_id == rule.id
        and t.recurrence_occurrence_date == TODAY - timedelta(days=2)
    )
    postponed = clock_service.postpone_task(
        instance.id, TODAY + timedelta(days=3), now=NOW
    )
    assert postponed.delay_count > 0
    section = center.snapshot().section(ReminderCategory.UPCOMING)
    assert [t.id for t in section.overridden] == [instance.id]
    assert all(
        instance.id not in {t.id for t in s.instances}
        for s in section.rule_summaries
    )


def test_all_category_rule_appears_once_with_panorama_counts(
    rule_repository, repository, center
):
    three_days_ago = NOW - timedelta(days=3)
    service = RecurringTaskService(
        rule_repository, repository, clock=lambda: three_days_ago
    )
    rule = service.create_rule("跨类规则", "daily", TODAY - timedelta(days=3))
    section = center.snapshot().section(ReminderCategory.ALL)
    cards = [s for s in section.rule_summaries if s.rule_id == rule.id]
    assert len(cards) == 1                      # 全部关注同一规则只一张卡
    summary = cards[0]
    assert summary.overdue_count == 3           # 三天前 ~ 昨天
    assert summary.today_due_count == 1
    assert summary.upcoming_count == 15
    assert summary.instance_count == 3 + 1 + 15


def test_rule_card_click_emits_view_rule(qapp, clock_service, recurring, center):
    rule = recurring.create_rule("点卡片", "daily", TODAY)
    page = _page(center, clock_service, recurring=recurring)
    page.set_category(ReminderCategory.TODAY_DUE)
    received = []
    page.view_rule_requested.connect(received.append)
    card = _rows(page._recurring_box)[0]
    card.clicked.emit(rule.id)
    from PySide6.QtWidgets import QPushButton

    view_btn = next(
        b for b in card.findChildren(QPushButton)
        if b.text() == "查看周期规则"
    )
    view_btn.click()
    assert received == [rule.id, rule.id]


def test_window_rule_card_navigates_to_recurring_page(
    qapp, clock_service, goal_service, dependency_service, recurring,
    reminders, settings
):
    from app.ui.pages.recurring_tasks_page import RecurringTasksPage

    rule = recurring.create_rule("跳规则页", "daily", TODAY)
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring, reminders, settings,
    )
    window._reminder_center.view_rule_requested.emit(rule.id)
    assert isinstance(window._stack.currentWidget(), RecurringTasksPage)
    window.close()


def test_overridden_row_opens_task_dialog(
    qapp, clock_service, past_recurring, center, monkeypatch
):
    rule = past_recurring.create_rule("单独实例", "daily", TODAY - timedelta(days=1))
    instance = next(
        t for t in clock_service.list_tasks(source="all", now=NOW)
        if t.recurrence_rule_id == rule.id
        and t.recurrence_occurrence_date == TODAY - timedelta(days=1)
    )
    clock_service.update_task(
        instance.id, instance.title, instance.due_date,
        planned_date=TODAY, now=NOW,
    )
    opened = []

    class _FakeDialog:
        class DialogCode:
            Accepted = 1
            Rejected = 0

        def __init__(self, service, task=None, parent=None, **kwargs):
            opened.append(task.id)

        def exec(self):
            return self.DialogCode.Rejected

    monkeypatch.setattr(page_module, "TaskDialog", _FakeDialog)
    page = _page(center, clock_service)
    page.set_category(ReminderCategory.OVERDUE)
    row = _rows(page._overridden_box)[0]
    row.clicked.emit(instance.id)
    assert opened == [instance.id]      # 打开该次实例，不打开规则本体


def test_notification_body_aggregates_by_rule(
    clock_service, past_recurring, reminders
):
    clock_service.create_task("普通逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    rule = past_recurring.create_rule("每日测试", "daily", TODAY - timedelta(days=2))
    batches = reminders.startup_batches(NOW)
    overdue = next(
        b for b in batches if b.severity.value == "overdue"
    )
    assert overdue.total == 3                       # 实例数真实：2 周期 + 1 普通
    body = overdue.body(max_lines=3)
    assert body.count("每日测试") == 1              # 同一规则不重复刷屏
    assert "每日测试：逾期 2 次" in body
    assert "普通逾期" in body
    assert rule.id is not None


def test_notification_more_line_wording(clock_service, reminders):
    for index in range(5):
        clock_service.create_task(
            f"任务{index}", due_date=TODAY, due_time="23:00", now=NOW
        )
    batches = reminders.startup_batches(NOW)
    today = next(b for b in batches if b.severity.value == "today")
    body = today.body(max_lines=3)
    assert "另有 2 个任务/周期规则" in body


def test_overridden_notification_item_not_aggregated(
    clock_service, past_recurring, reminders
):
    rule = past_recurring.create_rule("混合", "daily", TODAY - timedelta(days=2))
    instance = next(
        t for t in clock_service.list_tasks(source="all", now=NOW)
        if t.recurrence_rule_id == rule.id
        and t.recurrence_occurrence_date == TODAY - timedelta(days=1)
    )
    clock_service.update_task(
        instance.id, "被单独改的实例", instance.due_date, now=NOW
    )
    batches = reminders.startup_batches(NOW)
    overdue = next(b for b in batches if b.severity.value == "overdue")
    body = overdue.body(max_lines=5)
    assert "被单独改的实例" in body                 # 单独调整实例逐条显示
    assert "混合（逾期）" in body                   # 剩 1 次的规则行


# ---------- 14.3 通知点击跳转 ----------

def test_batch_category_mapping():
    def batch(severity):
        return ReminderBatch(
            kind=ReminderKind.DUE_DAY_SLOT, severity=severity, title="x"
        )

    assert category_for_batch(batch(ReminderSeverity.OVERDUE)) == "overdue"
    assert category_for_batch(batch(ReminderSeverity.TODAY)) == "today_due"
    assert category_for_batch(batch(ReminderSeverity.SOON)) == "upcoming"


def test_notify_batch_attaches_category_payload():
    fake = FakeNotifier()
    batch = ReminderBatch(
        kind=ReminderKind.DUE_DAY_SLOT,
        severity=ReminderSeverity.TODAY, title="今天截止",
    )
    notify_batch(fake, batch)
    assert fake.messages[0].payload == {"category": "today_due"}
    notify_batch(fake, batch, category="all")
    assert fake.messages[1].payload == {"category": "all"}


def test_actionable_tray_preferred_over_native(qapp):
    native = FakeNotifier()
    actionable = []
    notifier = FallbackNotifier(
        native, None,
        tray_actionable=lambda t, b, c: (actionable.append((t, c)), True)[1],
    )
    notifier.send("逾期摘要", "正文", payload={"category": "overdue"})
    assert actionable == [("逾期摘要", "overdue")]
    assert native.messages == []        # 原生不可靠点击，托盘优先


def test_actionable_unavailable_falls_back_to_chain(qapp):
    native = FakeNotifier()
    notifier = FallbackNotifier(
        native, None,
        tray_actionable=lambda t, b, c: False,
    )
    notifier.send("逾期摘要", "正文", payload={"category": "overdue"})
    assert len(native.messages) == 1    # 回退原生链，不丢通知


def test_scheduler_startup_context_unified_all(
    qapp, clock_service, reminders, settings
):
    clock_service.create_task("逾期", due_date=TODAY - timedelta(days=1), now=NOW)
    clock_service.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(reminders, fake, settings, clock=lambda: NOW)
    scheduler.run_startup(NOW)
    assert len(fake.messages) >= 2
    assert all(
        message.payload == {"category": "all"} for message in fake.messages
    )


def test_scheduler_slot_keeps_own_category(
    qapp, clock_service, reminders, settings
):
    clock_service.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    fake = FakeNotifier()
    scheduler = ReminderScheduler(reminders, fake, settings, clock=lambda: NOW)
    scheduler.run_slot("12:00", NOW)
    assert fake.messages[0].payload == {"category": "today_due"}


@pytest.mark.parametrize("category,expected", [
    ("overdue", ReminderCategory.OVERDUE),
    ("today_due", ReminderCategory.TODAY_DUE),
    ("today_incomplete", ReminderCategory.TODAY_INCOMPLETE),
    ("upcoming", ReminderCategory.UPCOMING),
    ("all", ReminderCategory.ALL),
])
def test_message_click_navigates_to_category(
    qapp, clock_service, goal_service, dependency_service, recurring,
    reminders, settings, category, expected
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring, reminders, settings,
    )
    window.show()
    window.close()                                    # 隐藏到托盘
    assert window.isHidden()
    before = [
        w for w in qapp.topLevelWidgets() if isinstance(w, MainWindow)
    ]
    assert window._tray.show_actionable_message("标题", "正文", category)
    window._tray._on_message_clicked()                # 模拟点击通知
    assert window.isVisible()                         # 恢复并激活
    assert window._nav.currentRow() == NAV_REMINDER
    assert window._reminder_center.current_category is expected
    after = [
        w for w in qapp.topLevelWidgets() if isinstance(w, MainWindow)
    ]
    assert len(after) == len(before)                  # 不新建第二个主窗口
    window.force_quit()


def test_message_click_without_context_defaults_all(
    qapp, clock_service, goal_service, dependency_service, recurring,
    reminders, settings
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring, reminders, settings,
    )
    window.show()
    window._tray.show_message("提示", "非跳转类气泡")   # 清空上下文
    window._tray._on_message_clicked()
    assert window._nav.currentRow() == NAV_REMINDER
    assert window._reminder_center.current_category is ReminderCategory.ALL
    window.force_quit()


def test_test_reminder_click_goes_to_all(
    qapp, clock_service, goal_service, dependency_service, recurring,
    reminders, settings
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring, reminders, settings,
    )
    window.show()
    window.close()
    window._tray._test_action.trigger()   # 真实链：可点击托盘通知
    assert window._tray._last_notification_target == "all"
    window._tray._on_message_clicked()
    assert window.isVisible()
    assert window._reminder_center.current_category is ReminderCategory.ALL
    window.force_quit()


# ---------- 14.4 托盘与首页入口 ----------

def test_tray_menu_opens_reminder_center(
    qapp, clock_service, goal_service, dependency_service, recurring,
    reminders, settings
):
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring, reminders, settings,
    )
    window.show()
    window.close()
    window._tray._reminder_center_action.trigger()
    assert window.isVisible()
    assert window._nav.currentRow() == NAV_REMINDER
    assert window._reminder_center.current_category is ReminderCategory.ALL
    window.force_quit()


def test_dashboard_view_all_opens_reminder_center(
    qapp, clock_service, goal_service, dependency_service, recurring,
    reminders, settings
):
    clock_service.create_task("今天", due_date=TODAY, due_time="23:00", now=NOW)
    window = _make_window(
        qapp, clock_service, goal_service, dependency_service,
        recurring, reminders, settings,
    )
    window._dashboard.refresh()
    assert window._dashboard._attention_more_btn.isVisibleTo(window._dashboard)
    window._dashboard._attention_more_btn.click()
    assert window._nav.currentRow() == NAV_REMINDER
    assert window._reminder_center.current_category is ReminderCategory.ALL
    window.close()
