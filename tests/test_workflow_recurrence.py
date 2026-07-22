"""Workflow-owned recurrence instances survive rule rebuilds."""
from __future__ import annotations

from datetime import timedelta

from app.database.repositories.workflow_repository import WorkflowRepository
from app.services.workflow_service import WorkflowService


def test_rule_edit_preserves_instances_with_dependency_or_canvas_position(
    db,
    service,
    dependency_service,
    recurring_service,
    repository,
):
    today = service.current_time().date()
    rule = recurring_service.create_rule("原规则", "daily", today)
    instances = repository.list_by_rule(rule.id)
    linked = instances[0]
    positioned = instances[1]
    plain = service.create_task("普通后续", due_date=today + timedelta(days=40))
    dependency_service.add_dependency(linked.id, plain.id)
    workflow = WorkflowService(
        service, dependency_service, WorkflowRepository(db)
    )
    workflow.add_task_to_canvas(positioned.id, 12.0, 34.0)

    recurring_service.update_rule(rule.id, "新规则标题", "daily", today)

    assert repository.get(linked.id) is not None
    assert repository.get(positioned.id) is not None
    assert dependency_service.list_successors(linked.id)[0].id == plain.id
    assert workflow.load_snapshot().positions[positioned.id].x == 12.0

