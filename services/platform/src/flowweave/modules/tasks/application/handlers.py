from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application.condensation import (
    process_manual_condensation,
)
from flowweave.modules.agent_sessions.application.draft_attachments import (
    process_draft_attachment_cleanup,
)
from flowweave.modules.agent_sessions.application.schedules import deliver_occurrence
from flowweave.modules.agent_sessions.application.search import (
    process as process_agent_conversation_search,
)
from flowweave.modules.agent_sessions.application.sidebar_conversations import (
    expire_sidebar_conversation,
)
from flowweave.modules.agent_workspaces.public import (
    finalize_agent_conversation_title_failure,
    process_agent_conversation_title,
    process_agent_workspace_runtime,
)
from flowweave.modules.catalog.public import (
    build_capability_dependencies,
    cleanup_capability_import,
    expire_plugin_source,
    fail_plugin_source_resolution,
    resolve_plugin_source,
)
from flowweave.modules.environments import public as environments
from flowweave.modules.orchestration import public as orchestration
from flowweave.modules.sandboxes import public as sandboxes
from flowweave.modules.sandboxes.application.runtime_pause import process_flow_run_runtime_pause
from flowweave.modules.tasks.public import Lease, lease_is_current
from flowweave.modules.users.application.security import tenant_user
from flowweave.shared.models import BackgroundTask, TaskState

Handler = Callable[[Session, str, dict[str, Any], Lease], None]


def _readiness(db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease) -> None:
    orchestration.process_readiness(db, aggregate_id, commit=False)


def _gates(db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease) -> None:
    orchestration.process_gate_stage(db, aggregate_id, str(payload["stage"]), lease, commit=False)


def _start_runtime(db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease) -> None:
    orchestration.process_start_runtime(db, aggregate_id, lease, commit=False)


def _start_automatic_run(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    orchestration.process_start_automatic_run(db, aggregate_id, commit=False)


def _materialize_flow_run_schedule(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    orchestration.process_flow_run_schedule_occurrence(db, aggregate_id, commit=False)


def _start_automatic_attempt(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    orchestration.process_start_automatic_attempt(db, aggregate_id, commit=False)


def _advance_automatic_attempt(
    db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    orchestration.process_advance_automatic_attempt(db, aggregate_id, lease, commit=False)


def _provision_flow_run_runtime(
    db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    orchestration.process_provision_flow_run_runtime(db, aggregate_id, lease, commit=False)


def _pause_flow_run_runtime(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    process_flow_run_runtime_pause(
        db, aggregate_id, int(payload["generation"]), lease, commit=False
    )


def _provision_agent_workspace_runtime(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    process_agent_workspace_runtime(db, aggregate_id)


def _generate_agent_conversation_title(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    process_agent_conversation_title(db, aggregate_id, payload, lease)


def _search_agent_conversations(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    process_agent_conversation_search(db, aggregate_id)


def _condense_agent_conversation(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    process_manual_condensation(db, aggregate_id, payload, lease)


def _cleanup_agent_work_directory(
    db: Session, aggregate_id: str, payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.agent_workspaces.application.directory_deletion import cleanup

    cleanup(db, aggregate_id, payload)


def _delete_managed_agent_conversations(
    db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    from flowweave.modules.agent_sessions.application.management_deletion import process

    process(db, aggregate_id, lease)


def _cleanup_draft_attachment(
    db: Session, aggregate_id: str, payload: dict[str, Any], _lease: Lease
) -> None:
    process_draft_attachment_cleanup(db, aggregate_id, payload)


def _poll_response_handler(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.response_spaces.application.handler_poll import poll_completed_work

    poll_completed_work(db, aggregate_id)


def _poll_response_triage(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.response_spaces.application.triage_poll import poll_completed_batch

    poll_completed_batch(db, aggregate_id)


def _dispatch_response_handler(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.response_spaces.application.handler_dispatch import dispatch_initial_work
    from flowweave.modules.tasks.application.service import TaskDeferred
    from flowweave.shared.errors import DomainError

    try:
        dispatch_initial_work(db, aggregate_id)
    except DomainError as exc:
        if exc.code in {"RESPONSE_RUNTIME_NOT_READY", "RESPONSE_SPACE_PAUSED"}:
            raise TaskDeferred(exc.code, delay_seconds=15) from None
        raise


def _dispatch_response_triage(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.response_spaces.application.dispatch_routing import dispatch_batch
    from flowweave.modules.tasks.application.service import TaskDeferred
    from flowweave.shared.errors import DomainError

    try:
        dispatch_batch(db, aggregate_id)
    except DomainError as exc:
        if exc.code in {
            "RESPONSE_RUNTIME_NOT_READY",
            "RESPONSE_SPACE_PAUSED",
            "RESPONSE_TRIAGE_NOT_IDLE",
        }:
            raise TaskDeferred(exc.code, delay_seconds=15) from None
        raise


def _deliver_agent_conversation_schedule(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    deliver_occurrence(db, aggregate_id)


def _delete_agent_conversation_family(
    db: Session, _aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    from flowweave.modules.agent_sessions.application.child_deletion import process

    process(db, lease)


def _cleanup_deleted_conversation_attachments(
    db: Session, _aggregate_id: str, payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.agent_sessions.application.child_deletion import (
        sweep_deleted_attachments,
    )

    sweep_deleted_attachments(db, payload)


def _expire_agent_sidebar_conversation(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    expire_sidebar_conversation(db, aggregate_id)


def _watch_agent_task_timeout(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    """Retire historical Task watchdog jobs without touching OpenHands."""


def _confirm_agent_task_timeout(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    """Retire historical Task interruption jobs without touching OpenHands."""


def _resume_agent_task_timeout(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    """Retire historical Task recovery jobs without touching OpenHands."""


def _poll_runtime(db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease) -> None:
    orchestration.process_poll_runtime(
        db,
        aggregate_id,
        int(payload.get("poll_no", 1)),
        lease,
        commit=False,
    )


def _wait_runtime_wakeup(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    orchestration.process_runtime_wakeup(
        db,
        aggregate_id,
        int(payload.get("wakeup_no", 1)),
        lease,
        backoff_no=int(payload.get("backoff_no", 0)),
        commit=False,
    )


def _resume_runtime(db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease) -> None:
    orchestration.process_resume_runtime(
        db, aggregate_id, str(payload["action_id"]), lease, commit=False
    )


def _respond_runtime_confirmation(
    db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    orchestration.process_runtime_confirmation(db, aggregate_id, lease, commit=False)


def _cancel_runtime(db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease) -> None:
    raw_mode = payload.get("recovery_mode")
    raw_sandbox_ids = payload.get("sandbox_ids")
    sandbox_ids = (
        tuple(
            str(item)
            for item in cast(list[object], raw_sandbox_ids)
            if isinstance(item, str) and item
        )
        if isinstance(raw_sandbox_ids, list)
        else ()
    )
    orchestration.process_cancel_runtime(
        db,
        aggregate_id,
        lease,
        recovery_mode=str(raw_mode) if raw_mode is not None else None,
        sandbox_ids=sandbox_ids,
        commit=False,
    )


def _delete_node_run_record(
    db: Session, aggregate_id: str, payload: dict[str, Any], _lease: Lease
) -> None:
    orchestration.process_delete_node_run_record(
        db,
        aggregate_id,
        str(payload["flow_run_id"]),
        commit=False,
    )


def _delete_automatic_run_record(
    db: Session, aggregate_id: str, payload: dict[str, Any], _lease: Lease
) -> None:
    orchestration.process_delete_automatic_run_record(
        db,
        aggregate_id,
        str(payload["parent_flow_run_id"]),
        commit=False,
    )


def _delete_flow_run_schedule(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    orchestration.process_delete_flow_run_schedule(db, aggregate_id, commit=False)


def _cleanup_setup_container(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    environments.process_cleanup_setup_container(db, aggregate_id, payload, lease, commit=False)


def _publish_environment_version(
    db: Session, aggregate_id: str, payload: dict[str, Any], _lease: Lease
) -> None:
    environments.process_publish_environment_version(db, aggregate_id, payload, commit=False)


def _cleanup_environment_image(
    db: Session, _aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    environments.process_cleanup_environment_image(db, payload, lease, commit=False)


def _cleanup_environment_credentials(
    db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    environments.process_cleanup_environment_credentials(db, aggregate_id, lease, commit=False)


def _replace_flow_run_runtime(
    db: Session, aggregate_id: str, payload: dict[str, Any], lease: Lease
) -> None:
    sandboxes.process_flow_run_runtime_replacement(
        db,
        aggregate_id,
        int(payload["failed_generation"]),
        lease,
        commit=False,
        **(
            {"node_attempt_id": payload["node_attempt_id"]}
            if payload.get("node_attempt_id")
            else {}
        ),
    )


def _stop_flow_run_runtimes(
    db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    if not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost before terminal Runtime stop")
    sandboxes.stop_flow_run_runtimes(db, aggregate_id, commit=False)


def _cleanup_capability_import(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    cleanup_capability_import(db, aggregate_id)


def _build_capability_dependencies(
    db: Session, aggregate_id: str, payload: dict[str, Any], _lease: Lease
) -> None:
    build_capability_dependencies(db, aggregate_id, int(payload["position"]))


def _resolve_plugin_source(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    resolve_plugin_source(db, aggregate_id)


def _expire_plugin_source(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    expire_plugin_source(db, aggregate_id)


def _bootstrap_case_control_round(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.cases.application.coordination import deliver_control_round

    deliver_control_round(db, aggregate_id)


def _deliver_case_feedback(
    db: Session, aggregate_id: str, _payload: dict[str, Any], lease: Lease
) -> None:
    from flowweave.modules.cases.application.feedback import deliver_feedback

    deliver_feedback(db, aggregate_id, lease)


def _deliver_personal_assistant_proposal(
    db: Session, aggregate_id: str, _payload: dict[str, Any], _lease: Lease
) -> None:
    from flowweave.modules.personal_assistant.application.proactive import deliver_proposal

    deliver_proposal(db, aggregate_id)


HANDLERS: dict[str, Handler] = {
    "DELETE_AGENT_CONVERSATION_FAMILY": _delete_agent_conversation_family,
    "CLEANUP_DELETED_CONVERSATION_ATTACHMENTS": _cleanup_deleted_conversation_attachments,
    "DELIVER_CASE_FEEDBACK": _deliver_case_feedback,
    "DELIVER_PERSONAL_ASSISTANT_PROPOSAL": _deliver_personal_assistant_proposal,
    "BOOTSTRAP_CASE_CONTROL_ROUND": _bootstrap_case_control_round,
    "EVALUATE_READINESS": _readiness,
    "RUN_GATE_POLICY": _gates,
    "START_RUNTIME": _start_runtime,
    "START_AUTOMATIC_RUN": _start_automatic_run,
    "MATERIALIZE_FLOW_RUN_SCHEDULE": _materialize_flow_run_schedule,
    "START_AUTOMATIC_ATTEMPT": _start_automatic_attempt,
    "ADVANCE_AUTOMATIC_ATTEMPT": _advance_automatic_attempt,
    "PROVISION_FLOW_RUN_RUNTIME": _provision_flow_run_runtime,
    "PAUSE_FLOW_RUN_RUNTIME": _pause_flow_run_runtime,
    "PROVISION_AGENT_WORKSPACE_RUNTIME": _provision_agent_workspace_runtime,
    "CONDENSE_AGENT_CONVERSATION": _condense_agent_conversation,
    "CLEANUP_DRAFT_ATTACHMENT": _cleanup_draft_attachment,
    "CLEANUP_AGENT_WORK_DIRECTORY": _cleanup_agent_work_directory,
    "DELETE_MANAGED_AGENT_CONVERSATIONS": _delete_managed_agent_conversations,
    "POLL_RESPONSE_HANDLER": _poll_response_handler,
    "POLL_RESPONSE_TRIAGE": _poll_response_triage,
    "DISPATCH_RESPONSE_HANDLER": _dispatch_response_handler,
    "DISPATCH_RESPONSE_TRIAGE": _dispatch_response_triage,
    "DELIVER_AGENT_CONVERSATION_SCHEDULE": _deliver_agent_conversation_schedule,
    "EXPIRE_AGENT_SIDEBAR_CONVERSATION": _expire_agent_sidebar_conversation,
    "GENERATE_AGENT_CONVERSATION_TITLE": _generate_agent_conversation_title,
    "SEARCH_AGENT_CONVERSATIONS": _search_agent_conversations,
    "WATCH_AGENT_TASK_TIMEOUT": _watch_agent_task_timeout,
    "CONFIRM_AGENT_TASK_TIMEOUT": _confirm_agent_task_timeout,
    "RESUME_AGENT_TASK_TIMEOUT": _resume_agent_task_timeout,
    "POLL_RUNTIME": _poll_runtime,
    "WAIT_RUNTIME_WAKEUP": _wait_runtime_wakeup,
    "RESUME_RUNTIME": _resume_runtime,
    "RESPOND_RUNTIME_CONFIRMATION": _respond_runtime_confirmation,
    "CANCEL_RUNTIME": _cancel_runtime,
    "DELETE_NODE_RUN_RECORD": _delete_node_run_record,
    "DELETE_AUTOMATIC_RUN_RECORD": _delete_automatic_run_record,
    "DELETE_FLOW_RUN_SCHEDULE": _delete_flow_run_schedule,
    "PUBLISH_ENVIRONMENT_VERSION": _publish_environment_version,
    "CLEANUP_SETUP_CONTAINER": _cleanup_setup_container,
    "CLEANUP_ENVIRONMENT_IMAGE": _cleanup_environment_image,
    "CLEANUP_ENVIRONMENT_CREDENTIALS": _cleanup_environment_credentials,
    "REPLACE_FLOW_RUN_RUNTIME": _replace_flow_run_runtime,
    "STOP_FLOW_RUN_RUNTIMES": _stop_flow_run_runtimes,
    "CLEANUP_CAPABILITY_IMPORT": _cleanup_capability_import,
    "BUILD_CAPABILITY_DEPENDENCIES": _build_capability_dependencies,
    "RESOLVE_PLUGIN_SOURCE": _resolve_plugin_source,
    "EXPIRE_PLUGIN_SOURCE": _expire_plugin_source,
}


def handle(db: Session, task: BackgroundTask, lease: Lease) -> None:
    if not lease_is_current(db, lease):
        raise RuntimeError("task lease was lost before handler execution")
    handler = HANDLERS.get(task.task_type)
    if handler is None:
        raise ValueError(f"Unknown task type: {task.task_type}")
    handler(db, task.aggregate_id, dict(task.payload_json or {}), lease)


def record_terminal_failure(db: Session, task_id: str, error: str) -> None:
    task = db.get(BackgroundTask, task_id)
    if task is None or task.state != TaskState.DEAD:
        return
    if task.task_type == "DISPATCH_RESPONSE_HANDLER":
        from flowweave.modules.response_spaces.application.handler_failure import (
            record_dispatch_failure,
        )

        with tenant_user(task.owner_user_id):
            record_dispatch_failure(db, task.aggregate_id, task.idempotency_key)
        return
    if task.task_type == "DELIVER_AGENT_CONVERSATION_SCHEDULE":
        from flowweave.modules.agent_sessions.infrastructure.models import (
            AgentConversationScheduleOccurrence,
        )

        with tenant_user(task.owner_user_id):
            occurrence = db.get(AgentConversationScheduleOccurrence, task.aggregate_id)
            if occurrence is not None and occurrence.state == "PENDING":
                occurrence.state = "FAILED"
                occurrence.error_detail = f"AGENT_SCHEDULE_DELIVERY_EXHAUSTED: {error[:1800]}"
        return
    if task.task_type == "DELIVER_CASE_FEEDBACK":
        from flowweave.modules.cases.application.feedback import record_feedback_failure

        with tenant_user(task.owner_user_id):
            record_feedback_failure(db, task.aggregate_id)
        return
    if task.task_type == "BOOTSTRAP_CASE_CONTROL_ROUND":
        from flowweave.modules.cases.infrastructure.models import CaseControlRound

        entry = db.get(CaseControlRound, task.aggregate_id)
        expected_key = f"case-round:{entry.id}:{entry.delivery_attempt}" if entry else ""
        if entry is not None and entry.state == "PENDING" and task.idempotency_key == expected_key:
            entry.state = "FAILED"
            entry.error_code = "CASE_AGENT_DELIVERY_EXHAUSTED"
        return
    if task.task_type == "GENERATE_AGENT_CONVERSATION_TITLE":
        finalize_agent_conversation_title_failure(
            db, task.aggregate_id, dict(task.payload_json or {}), task.id
        )
    automatic_task_types = {
        "START_AUTOMATIC_RUN",
        "EVALUATE_READINESS",
        "RUN_GATE_POLICY",
        "START_AUTOMATIC_ATTEMPT",
        "ADVANCE_AUTOMATIC_ATTEMPT",
        "START_RUNTIME",
        "POLL_RUNTIME",
        "WAIT_RUNTIME_WAKEUP",
        "RESUME_RUNTIME",
        "RESPOND_RUNTIME_CONFIRMATION",
    }
    if task.task_type in automatic_task_types:
        orchestration.record_automatic_task_failure(
            db,
            task.aggregate_id,
            task.task_type,
            dict(task.payload_json or {}),
            error,
        )
    orchestration.record_stepwise_runtime_task_failure(
        db, task.aggregate_id, task.task_type, dict(task.payload_json or {}), error
    )
    if task.task_type == "CANCEL_RUNTIME":
        orchestration.record_runtime_task_failure(db, task.aggregate_id, error, terminal=True)
    elif task.task_type == "REPLACE_FLOW_RUN_RUNTIME":
        sandboxes.record_terminal_runtime_replacement_failure(
            db,
            task.aggregate_id,
            error,
            replacement_task_id=task.id,
            **(
                {"node_attempt_id": task.payload_json["node_attempt_id"]}
                if (task.payload_json or {}).get("node_attempt_id")
                else {}
            ),
        )
    elif task.task_type == "RESOLVE_PLUGIN_SOURCE":
        fail_plugin_source_resolution(db, task.aggregate_id, error)
    elif task.task_type == "PUBLISH_ENVIRONMENT_VERSION":
        environments.record_publish_environment_version_failure(db, task.aggregate_id, error)
