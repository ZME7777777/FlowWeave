"""Durable Case fact delivery through the existing native coordinator.

Only platform source references and delivery receipts are stored here. Native
messages, branch history, execution state and decisions remain in OpenHands.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy import cast, exists, func, select, update
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH, insert
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application import conversations
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.cases.application import native_tools
from flowweave.modules.cases.application.coordination import _delivery_lock
from flowweave.modules.cases.application.gate_view import (
    failure_policy_state,
    latest_gate_evaluations,
)
from flowweave.modules.cases.infrastructure.models import (
    Case,
    CaseControlRound,
    CaseExecutionEvent,
    CaseFeedbackDelivery,
    CaseStage,
)
from flowweave.modules.runs.infrastructure.models import ArtifactVersion, NodeAttempt, NodeRun
from flowweave.modules.tasks.application.service import TaskDeferred
from flowweave.modules.tasks.public import Lease, enqueue, lease_is_current
from flowweave.modules.users.application.security import tenant_user
from flowweave.runtime.dependencies import get_runtime
from flowweave.shared.database import now, uid
from flowweave.shared.errors import DomainError

_TERMINAL = {"DELIVERED", "AMBIGUOUS", "AUDIT_ONLY", "FAILED"}


def _enqueue(db: Session, entry: CaseFeedbackDelivery) -> None:
    with tenant_user(entry.owner_user_id):
        enqueue(
            db,
            task_type="DELIVER_CASE_FEEDBACK",
            aggregate_type="CASE_FEEDBACK",
            aggregate_id=entry.id,
            idempotency_key=f"case-feedback:{entry.id}",
            available_at=now() + timedelta(seconds=1),
        )


def _record(
    db: Session,
    *,
    item: Case,
    round_id: str,
    binding_id: str,
    source_key: str,
    source_kind: str,
    execution_event_id: str | None = None,
    case_row_version: int | None = None,
) -> None:
    inserted = db.scalar(
        insert(CaseFeedbackDelivery)
        .values(
            id=uid(),
            owner_user_id=item.owner_user_id,
            case_id=item.id,
            round_id=round_id,
            binding_id=binding_id,
            source_key=source_key,
            source_kind=source_kind,
            execution_event_id=execution_event_id,
            case_row_version=case_row_version or item.row_version,
            state="PENDING",
            created_at=now(),
        )
        .on_conflict_do_nothing()
        .returning(CaseFeedbackDelivery.id)
    )
    if inserted:
        entry = db.get(CaseFeedbackDelivery, inserted)
        assert entry is not None
        _enqueue(db, entry)


def record_execution_feedback(db: Session, event_id: str) -> None:
    event = db.get(CaseExecutionEvent, event_id)
    if (
        event is None
        or event.routing_state == "AUDIT_ONLY"
        or not event.round_id
        or not event.binding_id
    ):
        return
    item = db.get(Case, event.case_id)
    if item is not None:
        _record(
            db,
            item=item,
            round_id=event.round_id,
            binding_id=event.binding_id,
            source_key=f"execution:{event.id}",
            source_kind="EXECUTION",
            execution_event_id=event.id,
            case_row_version=event.case_row_version,
        )


def record_case_change(
    db: Session, item: Case, kind: str, *, request_key: str | None = None
) -> bool:
    """Record one Case-level fact for the current coordinator.

    ``CASE_START_REQUESTED`` is the single start event: it carries an explicit request key so
    every user request is its own delivery and can never be merged away by the row version.
    Returns whether a delivery was recorded.
    """

    if kind not in {
        "MATERIALS_CHANGED",
        "SESSION_CONFIG_CHANGED",
        "CASE_RESUMED",
        "CASE_START_REQUESTED",
    }:
        raise ValueError("Unsupported Case feedback source")
    if (kind == "CASE_START_REQUESTED") != (request_key is not None):
        raise ValueError("A start request needs exactly one request key")
    entry = (
        db.get(CaseControlRound, item.current_control_round_id)
        if item.current_control_round_id
        else None
    )
    if (
        entry is not None
        and entry.case_id == item.id
        and entry.owner_user_id == item.owner_user_id
        and entry.state in {"PENDING", "STARTED"}
        and item.state not in {"COMPLETED", "ARCHIVED"}
    ):
        _record(
            db,
            item=item,
            round_id=entry.id,
            binding_id=entry.binding_id,
            source_key=f"{kind}:{request_key or item.row_version}",
            source_kind=kind,
        )
        return True
    return False


def recover_feedback(db: Session) -> int:
    """Schedule only 05A inbox identities with their original frozen recipients.

    Maintenance runs under bypass; all aggregate writes restore the source
    owner's tenant. No old RunEvent is reconstructed or reassigned.
    """
    sources = db.execute(
        select(CaseExecutionEvent.id, CaseExecutionEvent.owner_user_id)
        .where(
            CaseExecutionEvent.routing_state.in_(["PENDING", "HELD"]),
            ~exists().where(CaseFeedbackDelivery.execution_event_id == CaseExecutionEvent.id),
        )
        .order_by(CaseExecutionEvent.run_event_cursor)
        .limit(100)
    ).all()
    for event_id, owner in sources:
        with tenant_user(owner):
            record_execution_feedback(db, event_id)
    return len(sources)


def _set(batch: list[CaseFeedbackDelivery], state: str, reason: str | None = None) -> None:
    for entry in batch:
        entry.state, entry.error_code = state, reason
        if state == "DELIVERED":
            entry.delivered_at = now()


def _source_is_current(db: Session, entry: CaseFeedbackDelivery) -> bool:
    if entry.source_kind != "EXECUTION":
        return True
    event = db.get(CaseExecutionEvent, entry.execution_event_id)
    stage = db.get(CaseStage, event.stage_id) if event else None
    return bool(
        event
        and stage
        and event.owner_user_id == entry.owner_user_id
        and event.case_id == entry.case_id
        and event.round_id == entry.round_id
        and event.binding_id == entry.binding_id
        and event.routing_state != "AUDIT_ONLY"
        and stage.case_id == entry.case_id
        and stage.owner_user_id == entry.owner_user_id
        and stage.state in {"ACTIVE", "REVIEW_PENDING"}
        and stage.current_execution_flow_run_id == event.execution_flow_run_id
    )


def _scope(db: Session, entry: CaseFeedbackDelivery) -> tuple[CaseControlRound, Case]:
    # Edits committed during bootstrap belong to its frozen round but must wait
    # until bootstrap publishes the native binding; they are not stale events.
    pending = db.get(CaseControlRound, entry.round_id, populate_existing=True)
    case = db.get(Case, entry.case_id, populate_existing=True)
    if (
        pending
        and case
        and pending.state == "PENDING"
        and pending.case_id == case.id
        and case.current_control_round_id == pending.id
        and pending.binding_id == entry.binding_id
        and pending.owner_user_id == case.owner_user_id == entry.owner_user_id
        and case.state in {"ACTIVE", "PAUSED"}
    ):
        raise TaskDeferred("CASE_COORDINATOR_STARTING")
    control, item = native_tools._scope(db, entry.round_id, entry.binding_id)
    if control.case_id != entry.case_id or control.owner_user_id != entry.owner_user_id:
        raise native_tools.denied()
    if control.state != "STARTED":
        raise TaskDeferred("CASE_COORDINATOR_STARTING")
    if item.state != "ACTIVE":
        raise TaskDeferred("CASE_PAUSED")
    return control, item


_GATE_FACTS = {"GATE_EVALUATED", "REVIEW_REQUIRED", "EXECUTION_FAILED", "NODE_REJECTED"}


_FACT_ID_KEYS = (
    "stage_id",
    "stage_key",
    "execution_flow_run_id",
    "node_run_id",
    "node_key",
    "node_attempt_id",
    "candidate_output_set_id",
    "artifact_version_id",
)


_PLATFORM_GATE_LABELS = {
    "PLATFORM_OUTPUT_CONTRACT": "平台交付校验",
    "BUSINESS_RESULT_CONTRACT": "业务结果契约",
}


def _gate_label(attempt: NodeAttempt | None, policy_id: str, stage: str) -> str:
    """Name a gate for people: platform gates by kind, author gates by stage and order."""
    policies = [
        policy
        for policy in (attempt.gate_policies_json if attempt else None) or []
        if isinstance(policy, dict)
    ]
    policy = next((item for item in policies if str(item.get("id")) == policy_id), {})
    gate_type = str(policy.get("gate_type") or "")
    if gate_type in _PLATFORM_GATE_LABELS:
        return _PLATFORM_GATE_LABELS[gate_type]
    same_stage = [
        item
        for item in policies
        if item.get("stage") == stage and not (item.get("config") or {}).get("system_owned")
    ]
    order = next((i for i, item in enumerate(same_stage, 1) if str(item.get("id")) == policy_id), 0)
    kind = "启动门禁" if stage == "START" else "完成门禁"
    return f"{kind} {order}" if order else kind


def _facts(db: Session, batch: list[CaseFeedbackDelivery], item: Case) -> str:
    """Event notice: names and identities only; the coordinator reads details itself.

    Standing rules live in the coordinator's startup prompt, so the message carries
    just what happened and which records to look up.
    """
    facts: list[dict[str, Any]] = []
    for entry in batch:
        fact: dict[str, Any] = {"fact_type": entry.source_kind}
        if entry.source_kind == "EXECUTION":
            source = db.get(CaseExecutionEvent, entry.execution_event_id)
            assert source is not None
            fact["fact_type"] = source.fact_type or source.event_type
            for key in _FACT_ID_KEYS:
                value = getattr(source, key)
                if value:
                    fact[key] = value
            node_run = db.get(NodeRun, source.node_run_id) if source.node_run_id else None
            fact["node_name"] = (node_run.name if node_run else None) or source.node_key
            if source.artifact_version_id:
                artifact = db.get(ArtifactVersion, source.artifact_version_id)
                if artifact is not None:
                    fact["artifact_label"] = f"{artifact.field_key} v{artifact.version_no}"
                    fact["artifact_type"] = artifact.artifact_type
                    if artifact.uri:
                        fact["artifact_uri"] = artifact.uri
                    elif artifact.inline_content and len(artifact.inline_content) < 2000:
                        fact["artifact_content"] = artifact.inline_content
                    elif artifact.storage_key:
                        fact["artifact_storage_key"] = artifact.storage_key
                    fact["artifact_mime_type"] = artifact.mime_type
                    fact["artifact_byte_size"] = artifact.byte_size
            attempt = (
                db.get(NodeAttempt, source.node_attempt_id) if source.node_attempt_id else None
            )
            if source.node_attempt_id and source.fact_type in _GATE_FACTS:
                # Include reasons for display; result_json holds the full evaluation outcome.
                fact["gates"] = [
                    {
                        "policy_id": row.policy_snapshot_key,
                        "label": _gate_label(attempt, row.policy_snapshot_key, row.stage),
                        "stage": row.stage,
                        "decision": row.decision,
                        **({"error_code": row.error_code} if row.error_code else {}),
                        "reason": (
                            row.result_json.get("summary")
                            or (row.result_json.get("reasons", [])[0] if row.result_json.get("reasons") else None)
                            or row.result_json.get("reason")
                            or row.result_json.get("message")
                            or ""
                        ).strip()[:500],
                    }
                    for row in latest_gate_evaluations(db, source.node_attempt_id)
                ]
                if source.node_run_id:
                    declared = failure_policy_state(db, source.node_run_id)
                    if declared is not None:
                        fact["author_failure_policy"] = declared
        if entry.source_kind == "CASE_RESUMED" and item.resume_note:
            fact["resume_note"] = item.resume_note
        if entry.source_kind == "CASE_START_REQUESTED":
            fact["instruction"] = (
                "用户请求启动本场景。先读取场景目标、资料与各阶段流程，判断资料是否满足"
                "当前活动阶段的启动条件；不得假设平台已经启动任何流程。"
            )
        facts.append(fact)

    counts: dict[str, int] = {}
    for fact in facts:
        counts[fact["fact_type"]] = counts.get(fact["fact_type"], 0) + 1
    names = "、".join(f"{name}×{n}" if n > 1 else name for name, n in counts.items())
    nodes = "、".join(dict.fromkeys(f["node_key"] for f in facts if f.get("node_key")))
    where = f"节点 {nodes} " if nodes else ""
    payload = {
        "version": 6,
        "case_id": item.id,
        "current_case_row_version": item.row_version,
        "current_user_request": {"content": f"【平台事件】{where}{len(facts)} 条：{names}。"},
        "platform_facts": facts,
    }
    return f"---FLOWWEAVE_MESSAGE_CONTEXT_V6---\n{json.dumps(payload, ensure_ascii=False)}"


def _lease(db: Session, lease: Lease) -> None:
    if not lease_is_current(db, lease):
        raise RuntimeError("Case feedback task lease lost")


def deliver_feedback(db: Session, delivery_id: str, lease: Lease) -> None:
    entry = db.get(CaseFeedbackDelivery, delivery_id)
    if entry is None or entry.state in _TERMINAL:
        return
    try:
        with _delivery_lock(db, entry.round_id):
            _deliver_locked(db, delivery_id, lease)
            # This task can drain older facts outside its own bounded page.
            # Audit-only pages must not accidentally consume its pending source.
            if entry.state not in _TERMINAL:
                raise TaskDeferred("CASE_FEEDBACK_BACKLOG")
    except DomainError as exc:
        if exc.code == "CASE_AGENT_DELIVERY_BUSY":
            raise TaskDeferred("CASE_FEEDBACK_SERIALIZED") from exc
        raise


def _deliver_locked(db: Session, delivery_id: str, lease: Lease) -> None:
    entry = db.get(CaseFeedbackDelivery, delivery_id, populate_existing=True)
    assert entry is not None
    if entry.state in _TERMINAL:
        return
    if entry.batch_id:
        batch = list(
            db.scalars(
                select(CaseFeedbackDelivery)
                .where(
                    CaseFeedbackDelivery.batch_id == entry.batch_id,
                )
                .execution_options(populate_existing=True)
            )
        )
    else:
        # Do not overtake an uncertain earlier submission or an exhausted delivery.
        blocked = db.scalar(
            select(CaseFeedbackDelivery.id)
            .where(
                CaseFeedbackDelivery.round_id == entry.round_id,
                CaseFeedbackDelivery.state.in_(["AMBIGUOUS", "FAILED"]),
            )
            .limit(1)
        )
        if blocked:
            raise TaskDeferred("CASE_FEEDBACK_NEEDS_RECONCILIATION", 60)
        existing = db.scalar(
            select(CaseFeedbackDelivery)
            .where(
                CaseFeedbackDelivery.round_id == entry.round_id,
                CaseFeedbackDelivery.batch_id.is_not(None),
                CaseFeedbackDelivery.state.in_(["PENDING", "SUBMITTING", "ACKNOWLEDGED"]),
            )
            .limit(1)
        )
        if existing:
            # A member's original task may have expired. Recover its receipt
            # before starting a later batch, using this task's live lease.
            _deliver_locked(db, existing.id, lease)
            raise TaskDeferred("CASE_FEEDBACK_PREVIOUS_BATCH")

        # Hold NODE_EXECUTION_FINISHED deliveries while END gates are running:
        # check for PENDING node-finished facts whose attempt is in END_GATES with
        # enabled END-stage gate policies. Urgent facts bypass the hold.
        end_gates_holds = list(
            db.scalars(
                select(CaseFeedbackDelivery.id)
                .join(
                    CaseExecutionEvent,
                    CaseExecutionEvent.id == CaseFeedbackDelivery.execution_event_id,
                )
                .join(NodeAttempt, NodeAttempt.id == CaseExecutionEvent.node_attempt_id)
                .where(
                    CaseFeedbackDelivery.round_id == entry.round_id,
                    CaseFeedbackDelivery.state == "PENDING",
                    CaseExecutionEvent.fact_type == "NODE_EXECUTION_FINISHED",
                    NodeAttempt.state == "END_GATES",
                    func.jsonb_path_exists(
                        cast(NodeAttempt.gate_policies_json, JSONB),
                        cast(
                            # Frozen policies are a list of dicts; "enabled" is omitted when true.
                            '$[*] ? (@.stage == "END" && '
                            "(!exists(@.enabled) || @.enabled == true))",
                            JSONPATH,
                        ),
                    ),
                )
            )
        )
        if end_gates_holds:
            # Check if the oldest hold has exceeded the 30s fallback
            oldest_hold_created = db.scalar(
                select(CaseFeedbackDelivery.created_at)
                .where(CaseFeedbackDelivery.id.in_(end_gates_holds))
                .order_by(CaseFeedbackDelivery.created_at)
                .limit(1)
            )
            if oldest_hold_created and (now() - oldest_hold_created).total_seconds() > 30:
                # Fall back: deliver anyway
                pass
            else:
                # Check for urgent facts that should bypass the hold
                urgent_fact_types = {"EXECUTION_FAILED", "NODE_REJECTED", "REVIEW_REQUIRED"}
                urgent_candidates = list(
                    db.scalars(
                        select(CaseFeedbackDelivery)
                        .join(
                            CaseExecutionEvent,
                            CaseExecutionEvent.id == CaseFeedbackDelivery.execution_event_id,
                        )
                        .where(
                            CaseFeedbackDelivery.round_id == entry.round_id,
                            CaseFeedbackDelivery.state == "PENDING",
                            CaseExecutionEvent.fact_type.in_(urgent_fact_types),
                        )
                        .order_by(CaseFeedbackDelivery.created_at, CaseFeedbackDelivery.id)
                        .limit(32)
                    )
                )
                if urgent_candidates:
                    # Bypass: deliver only the urgent facts
                    batch = []
                    for candidate in urgent_candidates:
                        if _source_is_current(db, candidate):
                            candidate.batch_id = entry.id
                            batch.append(candidate)
                        else:
                            _set([candidate], "AUDIT_ONLY", "EXECUTION_NO_LONGER_CURRENT")
                    if not batch:
                        return
                else:
                    # Hold: defer this task
                    raise TaskDeferred("NODE_END_GATES_RUNNING", 2)

        if not end_gates_holds or (
            oldest_hold_created and (now() - oldest_hold_created).total_seconds() > 30
        ):
            # Normal batch selection with node-attempt aggregation
            candidates = list(
                db.scalars(
                    select(CaseFeedbackDelivery)
                    .where(
                        CaseFeedbackDelivery.round_id == entry.round_id,
                        CaseFeedbackDelivery.state == "PENDING",
                    )
                    .order_by(CaseFeedbackDelivery.created_at, CaseFeedbackDelivery.id)
                    .limit(32)
                )
            )

            # Group by node_attempt_id for aggregation
            by_attempt: dict[
                str | None, list[tuple[CaseFeedbackDelivery, CaseExecutionEvent | None]]
            ] = {}
            for candidate in candidates:
                if _source_is_current(db, candidate):
                    evt = (
                        db.get(CaseExecutionEvent, candidate.execution_event_id)
                        if candidate.execution_event_id
                        else None
                    )
                    attempt_id = evt.node_attempt_id if evt else None
                    by_attempt.setdefault(attempt_id, []).append((candidate, evt))
                else:
                    _set([candidate], "AUDIT_ONLY", "EXECUTION_NO_LONGER_CURRENT")

            # Merge NODE_EXECUTION_FINISHED + GATE_EVALUATED per node_attempt_id
            merged_batch = []
            for attempt_id, group in by_attempt.items():
                if attempt_id is None:
                    # Non-execution or no node-attempt: keep all
                    merged_batch.extend([d for d, _ in group])
                    continue

                merged_types = {"NODE_EXECUTION_FINISHED", "GATE_EVALUATED"}
                node_finished = [
                    d for d, e in group if e and e.fact_type == "NODE_EXECUTION_FINISHED"
                ]
                gate_evaluated = [d for d, e in group if e and e.fact_type == "GATE_EVALUATED"]
                other_facts = [d for d, e in group if not e or e.fact_type not in merged_types]

                if node_finished and gate_evaluated:
                    # Merge: keep gate-evaluated, mark node-finished as DELIVERED
                    merged_batch.append(gate_evaluated[0])
                    for d in node_finished:
                        db.execute(
                            update(CaseFeedbackDelivery)
                            .where(CaseFeedbackDelivery.id == d.id)
                            .values(state="DELIVERED", delivered_at=now())
                        )
                    # Keep other facts
                    merged_batch.extend(other_facts)
                else:
                    # No merge: keep all
                    merged_batch.extend([d for d, _ in group])

            batch = []
            for candidate in merged_batch:
                if candidate.state == "PENDING":
                    candidate.batch_id = entry.id
                    batch.append(candidate)
            if not batch:
                return
    try:
        control, item = _scope(db, batch[0])
    except DomainError:
        _set(batch, "AUDIT_ONLY", "COORDINATOR_NO_LONGER_CURRENT")
        return
    if not all(_source_is_current(db, candidate) for candidate in batch):
        _set(batch, "AUDIT_ONLY", "EXECUTION_NO_LONGER_CURRENT")
        return
    if batch[0].state == "SUBMITTING":
        # Crash after append intent: fixed native API has no client idempotency
        # key. No text matching, event-order guess or blind automatic resend.
        _set(batch, "AMBIGUOUS", "NATIVE_APPEND_OUTCOME_UNKNOWN")
        return
    binding = db.get(AgentConversationBinding, control.binding_id)
    assert binding is not None
    if binding.lifecycle != "ACTIVE":
        raise TaskDeferred("CASE_COORDINATOR_STARTING")
    handle = conversations.usage_reconciliation_handle(db, binding)
    endpoints = native_tools.coordinator_tool_endpoints(db, binding.id)
    runtime = get_runtime()
    _lease(db, lease)
    db.commit()  # No row transaction is held across native I/O.
    for server_name, endpoint in endpoints:
        if not runtime.conversation_mcp_configured(handle, server_name, endpoint):
            raise DomainError(
                "CASE_TOOL_REGISTRATION_MISMATCH",
                "原生场景工具配置需要核对",
                409,
            )
    if batch[0].state == "PENDING":
        readiness = runtime.input_readiness(handle)
        status = readiness.execution_status.lower()
        # Same rule as a user message (conversations.message): an active turn
        # accepts a formal event after its current step; only confirmation,
        # stopping and lifecycle states stay closed.
        running = status in {"running", "executing"}
        if not (status in {"idle", "finished"} and readiness.ready) and not running:
            raise TaskDeferred("CASE_COORDINATOR_NOT_IDLE")
        _, item = _scope(db, batch[0])
        if not all(_source_is_current(db, candidate) for candidate in batch):
            _set(batch, "AUDIT_ONLY", "EXECUTION_NO_LONGER_CURRENT")
            return
        message = _facts(db, batch, item)
        _lease(db, lease)
        _set(batch, "SUBMITTING")
        db.commit()  # Intent must survive process death before POST acknowledgement.
        try:
            # Running: one native send with run=True, as a user message does, so
            # OpenHands itself re-arms a run if the turn ends concurrently.
            result = (
                runtime.send_message(handle, message)
                if running
                else runtime.append_message(handle, message)
            )
            if not result.cursor:
                raise DomainError("NATIVE_APPEND_OUTCOME_UNKNOWN", "Missing native event id", 502)
        except DomainError as exc:
            if exc.details.get("native_append_started") is False:
                _set(batch, "PENDING", "NATIVE_APPEND_NOT_STARTED")
                db.commit()
                raise
            _set(batch, "AMBIGUOUS", "NATIVE_APPEND_OUTCOME_UNKNOWN")
            db.commit()
            return
        except Exception:
            _set(batch, "AMBIGUOUS", "NATIVE_APPEND_OUTCOME_UNKNOWN")
            db.commit()
            return
        for candidate in batch:
            candidate.message_event_id = result.cursor
        _set(batch, "ACKNOWLEDGED")
        db.commit()  # Retries after this point only call native /run.
        if running:
            _set(batch, "DELIVERED")
            if all(candidate.id != delivery_id for candidate in batch):
                raise TaskDeferred("CASE_FEEDBACK_BACKLOG")
            return
    # Re-authorize after append. Pause, supersession or generation replacement
    # cannot make a persisted receipt grant fresh authority to run.
    try:
        _scope(db, batch[0])
    except DomainError:
        _set(batch, "AUDIT_ONLY", "COORDINATOR_NO_LONGER_CURRENT")
        return
    if not all(_source_is_current(db, candidate) for candidate in batch):
        _set(batch, "AUDIT_ONLY", "EXECUTION_NO_LONGER_CURRENT")
        return
    current = conversations.usage_reconciliation_handle(db, binding)
    if current != handle:
        raise TaskDeferred("CASE_COORDINATOR_RUNTIME_CHANGED")
    _lease(db, lease)
    cursor = batch[0].message_event_id
    assert cursor is not None
    db.commit()
    result = runtime.run_pending_message(handle, cursor)
    if result.status not in {"RUNNING", "COMPLETED"}:
        raise TaskDeferred("CASE_COORDINATOR_PAUSED_OR_WAITING")
    _set(batch, "DELIVERED")
    # A newer task may drain the oldest bounded page while its own source is
    # outside that page. Retain that task until its own source has a receipt.
    if all(candidate.id != delivery_id for candidate in batch):
        raise TaskDeferred("CASE_FEEDBACK_BACKLOG")


def record_feedback_failure(db: Session, delivery_id: str) -> None:
    entry = db.get(CaseFeedbackDelivery, delivery_id)
    if entry is None or entry.state in _TERMINAL:
        return
    batch = (
        list(
            db.scalars(
                select(CaseFeedbackDelivery).where(
                    CaseFeedbackDelivery.batch_id == entry.batch_id,
                )
            )
        )
        if entry.batch_id
        else [entry]
    )
    if entry.state == "SUBMITTING":
        _set(batch, "AMBIGUOUS", "NATIVE_APPEND_OUTCOME_UNKNOWN")
    else:
        _set(batch, "FAILED", "CASE_FEEDBACK_RETRIES_EXHAUSTED")


def delivery_status(db: Session, case_id: str) -> list[dict[str, Any]]:
    return [
        {
            "id": row.id,
            "round_id": row.round_id,
            "binding_id": row.binding_id,
            "source_kind": row.source_kind,
            "execution_event_id": row.execution_event_id,
            "state": row.state,
            "batch_id": row.batch_id,
            "message_event_id": row.message_event_id,
            "error_code": row.error_code,
        }
        for row in db.scalars(
            select(CaseFeedbackDelivery)
            .where(
                CaseFeedbackDelivery.case_id == case_id,
            )
            .order_by(CaseFeedbackDelivery.created_at.desc(), CaseFeedbackDelivery.id)
            .limit(50)
        )
    ]
