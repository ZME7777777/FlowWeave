from __future__ import annotations

import mimetypes
from collections.abc import Sequence
from pathlib import PurePosixPath
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from flowweave.modules.agent_sessions.application.schedules import validate_template_configuration
from flowweave.modules.agent_sessions.infrastructure.models import AgentConversationBinding
from flowweave.modules.agent_sessions.public import conversations
from flowweave.modules.agent_workspaces import public as agent_workspaces
from flowweave.modules.agent_workspaces.application import work_directories
from flowweave.modules.agent_workspaces.infrastructure.models import AgentWorkDirectoryVersion
from flowweave.modules.cases.infrastructure.models import (
    Case,
    CaseAgentTask,
    CaseControlPlan,
    CaseControlRound,
    CaseDecisionProposal,
    CaseFlowRun,
    CaseStage,
)
from flowweave.modules.model_providers.application.service import list_providers
from flowweave.modules.orchestration import public as orchestration
from flowweave.modules.runs.infrastructure.models import (
    ArtifactVersion,
    FlowRun,
    NodeAttempt,
    NodeRun,
)
from flowweave.modules.sandboxes.infrastructure.models import FlowRunRuntime
from flowweave.modules.tasks.application.service import enqueue
from flowweave.modules.users.application.security import tenant_user
from flowweave.shared.application.transactions import finish, savepoint
from flowweave.shared.database import now
from flowweave.shared.errors import DomainError, conflict, illegal, not_found
from flowweave.shared.models import TaskState
from flowweave.shared.schemas import (
    AttemptStartWrite,
    AttemptVersionWrite,
    AutomaticRunCopyWrite,
    AutomaticRunStartWrite,
    CaseBundleImportWrite,
    CaseControlConversationWrite,
    CaseControlPlanWrite,
    CaseControlSuggestionWrite,
    CaseCreateWrite,
    CaseDecisionProposalWrite,
    CaseFlowRunWrite,
    CasePathWrite,
    CaseSessionConfigWrite,
    CaseStageExecutionStartWrite,
    CaseStageFlowRunWrite,
    CaseStageLaunchWrite,
    CaseStageStateWrite,
    CaseStartWrite,
    CaseUpdateWrite,
    NodeRunCopyWrite,
    RejectWrite,
    StepwiseNodeDraftStartWrite,
    StepwiseRunRecordCopyWrite,
)


class CaseActionFailure(DomainError):
    """A dispatched action failed after its auditable result was recorded."""


def _case(db: Session, case_id: str, *, lock: bool = False) -> Case:
    item = (
        db.scalar(
            select(Case)
            .where(Case.id == case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if lock
        else db.get(Case, case_id)
    )
    if item is None:
        raise not_found("case", case_id)
    return item


def require_case_action(item: Case, action: str) -> None:
    """Keep every Case command on the same pause and terminal boundary."""

    if item.state in {"COMPLETED", "ARCHIVED"}:
        raise illegal("terminal Case cannot execute actions", state=item.state, action=action)
    if item.state == "PAUSED" and action not in {"STOP_EXECUTION", "STOP_FLOW_RUN"}:
        raise DomainError(
            "CASE_PAUSED",
            "场景已暂停，请恢复后再执行此动作",
            409,
            {"case_id": item.id, "action": action},
        )


def _pause_case(item: Case, reason: str, note: str | None = None) -> None:
    """Single place that parks a Case, so the UI and coordinator never infer why."""

    item.state = "PAUSED"
    item.pause_reason = reason
    item.pause_note = note
    item.row_version += 1


def _resume_case(item: Case, note: str | None) -> None:
    item.state = "ACTIVE"
    item.pause_reason = None
    item.pause_note = None
    item.resume_note = note
    item.row_version += 1


def _stage_start_result(proposal: CaseDecisionProposal) -> dict[str, Any]:
    if proposal.state == "EXECUTED":
        return _proposal_dict(proposal)
    code = str(proposal.result_json.get("code") or "CASE_STAGE_START_NOT_EXECUTED")
    raise DomainError(
        code,
        "阶段启动未成功，请检查执行记录后显式重试",
        409,
        {"decision_id": proposal.id, "state": proposal.state},
    )


def _stage(db: Session, item: Case, stage_id: str) -> CaseStage:
    stage = db.get(CaseStage, stage_id)
    if stage is None or stage.case_id != item.id:
        raise not_found("case_stage", stage_id)
    return stage


def _stage_execution_summary(db: Session, stage: CaseStage) -> dict[str, Any] | None:
    if not stage.current_execution_flow_run_id:
        return None
    run = db.get(FlowRun, stage.current_execution_flow_run_id)
    if run is None:
        return {"state": "MISSING", "message": "当前执行副本已不可用"}
    detail = orchestration.run_detail(db, run.id, include_artifacts=False)
    active_snapshot = next(
        (
            snapshot
            for snapshot in detail["snapshots"]
            if snapshot["id"] == detail["active_snapshot_id"]
        ),
        detail["snapshots"][-1] if detail["snapshots"] else None,
    )
    nodes = {
        str(node.get("instance_key") or ""): node
        for node in (active_snapshot or {}).get("definition", {}).get("nodes", [])
    }
    node_runs = list(detail["node_runs"])
    accepted_keys = {
        str(node_run["flow_node_snapshot_key"])
        for node_run in node_runs
        if node_run["state"] == "ACCEPTED"
    }
    terminal_attempt_states = {"ACCEPTED", "REJECTED", "CANCELLED"}
    active_node = next(
        (
            node_run
            for node_run in reversed(node_runs)
            if not node_run["attempts"]
            or node_run["attempts"][-1]["state"] not in terminal_attempt_states
        ),
        None,
    )
    active = None
    if active_node is not None:
        key = str(active_node["flow_node_snapshot_key"])
        node = nodes.get(key, {})
        attempt = active_node["attempts"][-1] if active_node["attempts"] else None
        active = {
            "node_key": key,
            "node_name": str(node.get("alias") or node.get("instance_key") or key),
            "state": attempt["state"] if attempt else active_node["state"],
            "error_code": attempt.get("error_code") if attempt else None,
        }
    ready_node_keys: list[str] = []
    if stage.execution_mode == "STEPWISE" and detail["state"] not in {"COMPLETED", "CANCELLED"}:
        definition = (active_snapshot or {}).get("definition", {})
        drafts = detail.get("stepwise_node_drafts") or {}
        started_keys = {str(node_run["flow_node_snapshot_key"]) for node_run in node_runs}
        for node_key in drafts:
            if node_key in started_keys:
                continue
            predecessors = {
                str(edge.get("source_instance_key") or "")
                for edge in definition.get("edges", [])
                if str(edge.get("target_instance_key") or "") == node_key
            }
            if predecessors.issubset(accepted_keys):
                ready_node_keys.append(node_key)
    node_statuses = []
    node_runs_by_key: dict[str, dict[str, Any]] = {}
    for node_run in node_runs:
        key = str(node_run["flow_node_snapshot_key"])
        node_runs_by_key[key] = node_run
    for key, node in nodes.items():
        node_run = node_runs_by_key.get(key)
        latest_attempt = node_run["attempts"][-1] if node_run and node_run["attempts"] else None
        node_statuses.append(
            {
                "node_key": key,
                "node_name": str(node.get("alias") or node.get("instance_key") or key),
                "state": (
                    latest_attempt["state"]
                    if latest_attempt is not None
                    else node_run["state"]
                    if node_run is not None
                    else "PENDING"
                ),
                "active": bool(active and active["node_key"] == key),
            }
        )
    edges = [
        {
            "source": str(edge.get("source_instance_key") or ""),
            "target": str(edge.get("target_instance_key") or ""),
        }
        for edge in (active_snapshot or {}).get("definition", {}).get("edges", [])
        if edge.get("source_instance_key") and edge.get("target_instance_key")
    ]
    return {
        "flow_run_id": run.id,
        "parent_flow_run_id": run.parent_flow_run_id,
        "run_mode": run.run_mode,
        "state": detail["state"],
        "progress": detail["progress"],
        "active_node": active,
        "nodes": node_statuses,
        "edges": edges,
        "ready_node_keys": sorted(ready_node_keys),
        "automatic_block": detail["automatic_block"],
        "finished_at": detail.get("finished_at"),
    }


def _stage_dict(db: Session, item: CaseStage, *, summary: bool = False) -> dict[str, Any]:
    return {
        "id": item.id,
        "case_id": item.case_id,
        "stage_key": item.stage_key,
        "name": item.name,
        "objective": item.objective,
        "position": item.position,
        "flow_run_id": item.flow_run_id,
        "current_execution_flow_run_id": item.current_execution_flow_run_id,
        "execution_mode": item.execution_mode,
        "state": item.state,
        "execution": None if summary else _stage_execution_summary(db, item),
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def _task_dict(item: CaseAgentTask) -> dict[str, Any]:
    return {
        "id": item.id,
        "case_id": item.case_id,
        "stage_id": item.stage_id,
        "task_key": item.task_key,
        "task_type": item.task_type,
        "state": item.state,
        "flow_run_id": item.flow_run_id,
        "node_attempt_id": item.node_attempt_id,
        "input_context": item.input_context_json,
        "result": item.result_json,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def _proposal_dict(item: CaseDecisionProposal) -> dict[str, Any]:
    return {
        "id": item.id,
        "case_id": item.case_id,
        "flow_run_id": item.flow_run_id,
        "node_run_id": item.node_run_id,
        "node_attempt_id": item.node_attempt_id,
        "proposal_key": item.proposal_key,
        "source_task_id": item.source_task_id,
        "action": item.action,
        "state": item.state,
        "reason": item.reason,
        "payload": item.payload_json,
        "result": item.result_json,
        "created_at": item.created_at.isoformat(),
        "executed_at": item.executed_at.isoformat() if item.executed_at else None,
    }


def _control_plan_dict(item: CaseControlPlan) -> dict[str, Any]:
    return {
        "id": item.id,
        "case_id": item.case_id,
        "stage_id": item.stage_id,
        "source_binding_id": item.source_binding_id,
        "execution_flow_run_id": item.execution_flow_run_id,
        "node_run_id": item.node_run_id,
        "node_attempt_id": item.node_attempt_id,
        "action": item.action,
        "state": item.state,
        "idempotency_key": item.idempotency_key,
        "retry_of_plan_id": item.retry_of_plan_id,
        "reason": item.reason,
        "input_snapshot": item.input_snapshot_json,
        "result": item.result_json,
        "error_code": item.error_code,
        "created_at": item.created_at.isoformat(),
        "validated_at": item.validated_at.isoformat() if item.validated_at else None,
        "executed_at": item.executed_at.isoformat() if item.executed_at else None,
    }


def _case_linked_run(db: Session, case_id: str, flow_run_id: str) -> FlowRun:
    linked = db.scalar(
        select(CaseFlowRun.id).where(
            CaseFlowRun.case_id == case_id,
            CaseFlowRun.flow_run_id == flow_run_id,
        )
    )
    if linked is None:
        raise conflict("FlowRun is not linked to this Case", flow_run_id=flow_run_id)
    run = db.get(FlowRun, flow_run_id)
    if run is None:
        raise not_found("flow_run", flow_run_id)
    return run


def resolve_case_control_binding_scope(
    db: Session, binding_id: str, *, require_active_stage: bool = True
) -> dict[str, Any]:
    """Resolve a Binding to its one authorized Case scope without model input."""

    binding = db.get(AgentConversationBinding, binding_id)
    if binding is None or binding.host_kind != "AGENT_WORKSPACE":
        raise not_found("case_control_binding", binding_id)
    item = db.scalar(select(Case).where(Case.control_conversation_binding_id == binding.id))
    if item is None:
        raise not_found("case_control_binding", binding_id)
    if item.state in {"COMPLETED", "ARCHIVED"}:
        raise illegal("terminal Case has no control scope", state=item.state)
    if item.control_work_directory_id is None:
        raise conflict("Case control Binding has no working directory", case_id=item.id)
    directory_version = db.get(AgentWorkDirectoryVersion, binding.work_directory_version_id)
    if (
        directory_version is None
        or directory_version.work_directory_id != item.control_work_directory_id
    ):
        raise conflict("Case control Binding is outside its Case work directory", case_id=item.id)
    stage = db.scalar(
        select(CaseStage)
        .where(CaseStage.case_id == item.id, CaseStage.state.in_(("ACTIVE", "REVIEW_PENDING")))
        .order_by(CaseStage.position)
    )
    if require_active_stage and stage is None:
        raise conflict("Case has no active stage", case_id=item.id)
    return {
        "case": item,
        "stage": stage,
        "binding": binding,
        "execution_flow_run_id": stage.current_execution_flow_run_id if stage else None,
    }


def _current_stage_execution(db: Session, item: Case, run: FlowRun) -> CaseStage:
    stage = db.scalar(
        select(CaseStage).where(
            CaseStage.case_id == item.id,
            CaseStage.current_execution_flow_run_id == run.id,
        )
    )
    if stage is None or stage.state not in {"ACTIVE", "REVIEW_PENDING"}:
        raise conflict(
            "Case remediation may target only its current stage execution copy",
            flow_run_id=run.id,
        )
    return stage


def _proposal(db: Session, case_id: str, proposal_id: str) -> CaseDecisionProposal:
    item = db.get(CaseDecisionProposal, proposal_id)
    if item is None or item.case_id != case_id:
        raise not_found("case_decision_proposal", proposal_id)
    return item


def _case_flow_runs(db: Session, case_id: str) -> list[str]:
    return list(
        db.scalars(
            select(CaseFlowRun.flow_run_id)
            .where(CaseFlowRun.case_id == case_id)
            .order_by(CaseFlowRun.created_at)
        )
    )


def write_case_files(db: Session, item: Case) -> None:
    if not item.control_work_directory_id:
        return
    # Case facts can be projected from a Worker task that runs without a user
    # (for example the gate task that completes the last node). The Case's own
    # owner defines the workspace, so bind it explicitly instead of relying on
    # the caller's ambient principal.
    with tenant_user(item.owner_user_id):
        _write_case_files(db, item)


def _write_case_files(db: Session, item: Case) -> None:
    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    stages = tuple(
        {
            "id": stage.id,
            "stage_key": stage.stage_key,
            "name": stage.name,
            "objective": stage.objective,
            "position": stage.position,
            "state": stage.state,
            "execution_mode": stage.execution_mode,
            "flow_run_id": stage.flow_run_id,
            "current_execution_flow_run_id": stage.current_execution_flow_run_id,
        }
        for stage in db.scalars(
            select(CaseStage).where(CaseStage.case_id == item.id).order_by(CaseStage.position)
        )
    )
    plans = tuple(
        _control_plan_dict(plan)
        for plan in db.scalars(
            select(CaseControlPlan)
            .where(CaseControlPlan.case_id == item.id)
            .order_by(CaseControlPlan.created_at.desc())
        )
    )
    agent_workspaces.write_case_files(
        db,
        workspace.id,
        item.control_work_directory_id,
        case_id=item.id,
        name=item.name,
        objective=item.objective,
        state=item.state,
        stages=stages,
        control_plans=plans,
        description=item.description,
        materials=tuple(item.materials_json or []),
    )


def _case_dict(db: Session, item: Case, *, summary: bool = False) -> dict[str, Any]:
    """Project a Case; ``summary`` omits the heavy per-case history for list views."""

    from flowweave.modules.cases.application.feedback import delivery_status

    current_round = (
        db.get(CaseControlRound, item.current_control_round_id)
        if item.current_control_round_id
        else None
    )
    stages = db.scalars(
        select(CaseStage).where(CaseStage.case_id == item.id).order_by(CaseStage.position)
    ).all()
    tasks: Sequence[CaseAgentTask] = ()
    proposals: Sequence[CaseDecisionProposal] = ()
    control_plans: Sequence[CaseControlPlan] = ()
    if not summary:
        tasks = db.scalars(
            select(CaseAgentTask)
            .where(CaseAgentTask.case_id == item.id)
            .order_by(CaseAgentTask.created_at.desc())
        ).all()
        proposals = db.scalars(
            select(CaseDecisionProposal)
            .where(CaseDecisionProposal.case_id == item.id)
            .order_by(CaseDecisionProposal.created_at.desc())
        ).all()
        control_plans = db.scalars(
            select(CaseControlPlan)
            .where(CaseControlPlan.case_id == item.id)
            .order_by(CaseControlPlan.created_at.desc())
        ).all()
    rounds = db.scalars(
        select(CaseControlRound)
        .where(CaseControlRound.case_id == item.id)
        .order_by(CaseControlRound.created_at.desc(), CaseControlRound.id)
    ).all()
    # The Agent-generated title is the conversation's own projection; Case never
    # invents or stores a second name for it.
    titles = {
        binding_id: title
        for binding_id, title in db.execute(
            select(AgentConversationBinding.id, AgentConversationBinding.display_title).where(
                AgentConversationBinding.id.in_([x.binding_id for x in rounds if x.binding_id])
            )
        )
    }
    return {
        "id": item.id,
        "name": item.name,
        "objective": item.objective,
        "description": item.description,
        "materials": item.materials_json or [],
        "work_directory_id": item.work_directory_id,
        "session_config": item.session_config_json or {},
        "state": item.state,
        "pause_reason": (item.pause_reason or "MANUAL") if item.state == "PAUSED" else None,
        "pause_note": item.pause_note if item.state == "PAUSED" else None,
        "control_conversation_binding_id": (
            item.control_conversation_binding_id
            if current_round is None or current_round.state == "STARTED"
            else None
        ),
        "control_work_directory_id": item.control_work_directory_id,
        "current_control_round_id": item.current_control_round_id,
        "control_rounds": [
            {
                "id": entry.id,
                "binding_id": entry.binding_id if entry.state == "STARTED" else None,
                "display_title": titles.get(entry.binding_id or "") or None,
                "state": entry.state,
                "is_current": entry.id == item.current_control_round_id,
                "error_code": entry.error_code,
                "created_at": entry.created_at.isoformat(),
                "started_at": entry.started_at.isoformat() if entry.started_at else None,
            }
            for entry in rounds
        ],
        "row_version": item.row_version,
        "stages": [_stage_dict(db, stage, summary=summary) for stage in stages],
        "flow_run_ids": _case_flow_runs(db, item.id),
        "tasks": [_task_dict(task) for task in tasks],
        "decision_proposals": [_proposal_dict(proposal) for proposal in proposals],
        "feedback_deliveries": [] if summary else delivery_status(db, item.id),
        "control_plans": [_control_plan_dict(plan) for plan in control_plans],
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def list_cases(db: Session) -> list[dict[str, Any]]:
    cases = db.scalars(select(Case).order_by(Case.updated_at.desc()))
    return [_case_dict(db, item, summary=True) for item in cases]


def get_case(db: Session, case_id: str) -> dict[str, Any]:
    return _case_dict(db, _case(db, case_id))


def create_case(db: Session, payload: CaseCreateWrite) -> dict[str, Any]:
    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    if payload.work_directory_id:
        work_directories.get_work_directory(db, workspace.id, payload.work_directory_id)
    if any(material.kind == "FILE" for material in payload.materials):
        raise DomainError("CASE_MATERIAL_INVALID", "请先保存 Case，再上传文件资料", 422)
    item = Case(
        name=payload.name.strip(),
        description=payload.description.strip(),
        objective=payload.objective.strip(),
        work_directory_id=payload.work_directory_id,
        materials_json=[material.model_dump() for material in payload.materials],
    )
    db.add(item)
    db.flush()
    for position, stage in enumerate(payload.stages):
        db.add(
            CaseStage(
                case_id=item.id,
                stage_key=stage.stage_key,
                name=stage.name.strip(),
                objective=stage.objective.strip(),
                position=position,
                state="ACTIVE" if position == 0 else "PENDING",
            )
        )
    item.state = "ACTIVE" if payload.stages else "DRAFT"
    directory = agent_workspaces.create_case_work_directory(
        db, workspace.id, item.id, f"Case · {item.name[:120]} · {item.id[:8]}"
    )
    item.control_work_directory_id = str(directory["id"])
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


_CASE_BUNDLE_FORMAT = "flowweave.case-bundle"


def _stage_blueprint(stage: CaseStage) -> dict[str, Any]:
    return {
        "stage_key": stage.stage_key,
        "name": stage.name,
        "objective": stage.objective,
        "execution_mode": stage.execution_mode,
        "template_flow_run_id": stage.flow_run_id,
    }


def _build_case_from_blueprint(
    db: Session,
    *,
    name: str,
    description: str,
    objective: str,
    work_directory_id: str | None,
    link_materials: list[dict[str, Any]],
    file_materials: list[tuple[str, bytes | None]],
    stages: list[dict[str, Any]],
    session_config: dict[str, Any],
) -> dict[str, Any]:
    """One creation path for both *copy* and *import*, so they can never diverge.

    A blueprint is configuration only. Each stage's reusable launch template is cloned into a
    new, independent record (``case_stages.flow_run_id`` is unique, so two Cases can never share
    one). Runtime state - coordinator conversations, execution copies, plans, proposals, pause
    state - has no place in a blueprint and is therefore never inherited. Whatever cannot be
    carried over is reported in ``copy_report`` instead of failing the whole operation or being
    silently dropped.
    """

    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    report: dict[str, list[dict[str, str]]] = {"copied": [], "skipped": []}
    if work_directory_id:
        work_directories.get_work_directory(db, workspace.id, work_directory_id)

    item = Case(
        name=name[:220],
        description=description,
        objective=objective,
        work_directory_id=work_directory_id,
        materials_json=[],
    )
    db.add(item)
    db.flush()
    directory = agent_workspaces.create_case_work_directory(
        db, workspace.id, item.id, f"Case · {item.name[:120]} · {item.id[:8]}"
    )
    item.control_work_directory_id = str(directory["id"])

    materials: list[dict[str, Any]] = [dict(material) for material in link_materials]
    for filename, content in file_materials:
        if content is None:
            report["skipped"].append({"item": f"资料 {filename}", "reason": "FILE_UNAVAILABLE"})
            continue
        stored = agent_workspaces.write_case_material_file(db, workspace.id, item.id, content)
        materials.append({"kind": "FILE", "name": filename, "value": stored})
    item.materials_json = materials

    for position, blueprint in enumerate(stages):
        label = f"「{blueprint['name']}」的流程模板"
        copied_stage = CaseStage(
            case_id=item.id,
            stage_key=blueprint["stage_key"],
            name=blueprint["name"],
            objective=blueprint["objective"],
            position=position,
            state="ACTIVE" if position == 0 else "PENDING",
            execution_mode=blueprint["execution_mode"],
        )
        db.add(copied_stage)
        template_id = blueprint.get("template_flow_run_id")
        if not template_id:
            continue
        template = db.get(FlowRun, template_id)
        if template is None:
            report["skipped"].append({"item": label, "reason": "TEMPLATE_UNAVAILABLE"})
            continue
        clone_name = f"{item.name} · {blueprint['name']} 模板"[:220]
        try:
            with savepoint(db):
                if blueprint["execution_mode"] == "STEPWISE":
                    if template.parent_flow_run_id is None:
                        raise conflict("source stepwise template is not a record")
                    clone = orchestration.copy_nested_stepwise_run_record(
                        db,
                        template.parent_flow_run_id,
                        template.id,
                        StepwiseRunRecordCopyWrite(name=clone_name),
                        as_template=True,
                    )
                else:
                    clone = orchestration.copy_automatic_run_draft(
                        db, template.id, AutomaticRunCopyWrite(name=clone_name)
                    )
            copied_stage.flow_run_id = str(clone["id"])
            report["copied"].append({"item": label, "reason": "COPIED"})
        except DomainError as exc:
            report["skipped"].append({"item": label, "reason": exc.code or "TEMPLATE_NOT_COPIED"})

    if session_config:
        try:
            config = CaseControlConversationWrite.model_validate(session_config)
            item.session_config_json = validate_case_session_config(db, config)
            report["copied"].append({"item": "Case Agent 会话配置", "reason": "COPIED"})
        except (DomainError, ValueError) as exc:
            report["skipped"].append(
                {
                    "item": "Case Agent 会话配置",
                    "reason": getattr(exc, "code", "SESSION_CONFIG_INVALID"),
                }
            )

    item.state = "ACTIVE" if stages else "DRAFT"
    write_case_files(db, item)
    finish(db)
    return {**_case_dict(db, item), "copy_report": report}


def _read_source_files(db: Session, source: Case) -> list[tuple[str, bytes | None]]:
    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    files: list[tuple[str, bytes | None]] = []
    for material in source.materials_json or []:
        if material["kind"] != "FILE":
            continue
        try:
            content: bytes | None = agent_workspaces.read_case_material_file(
                db, workspace.id, source.id, material["value"]
            )
        except DomainError:
            content = None
        files.append((material["name"], content))
    return files


def copy_case(db: Session, case_id: str) -> dict[str, Any]:
    """Create a new Case from a source Case's configuration, never its runtime."""

    source = _case(db, case_id)
    stages = list(
        db.scalars(
            select(CaseStage).where(CaseStage.case_id == source.id).order_by(CaseStage.position)
        )
    )
    return _build_case_from_blueprint(
        db,
        name=f"{source.name} 副本",
        description=source.description,
        objective=source.objective,
        work_directory_id=source.work_directory_id,
        link_materials=[m for m in source.materials_json or [] if m["kind"] == "LINK"],
        file_materials=_read_source_files(db, source),
        stages=[_stage_blueprint(stage) for stage in stages],
        session_config=dict(source.session_config_json or {}),
    )


def export_cases(db: Session, case_ids: Sequence[str]) -> dict[str, Any]:
    """Export Cases as a self-describing bundle (references + file contents, no runtime).

    The bundle refers to each stage's template record by id, which is meaningful on the same
    platform only; it is a backup/migration document, not a portable template definition.
    Secrets never appear: the session configuration holds capability and credential *ids*.
    """

    import base64

    entries: list[dict[str, Any]] = []
    for case_id in case_ids:
        source = _case(db, case_id)
        stages = list(
            db.scalars(
                select(CaseStage).where(CaseStage.case_id == source.id).order_by(CaseStage.position)
            )
        )
        entries.append(
            {
                "name": source.name,
                "description": source.description,
                "objective": source.objective,
                "work_directory_id": source.work_directory_id,
                "link_materials": [m for m in source.materials_json or [] if m["kind"] == "LINK"],
                "file_materials": [
                    {
                        "name": name,
                        "content_base64": None
                        if content is None
                        else base64.b64encode(content).decode("ascii"),
                    }
                    for name, content in _read_source_files(db, source)
                ],
                "stages": [_stage_blueprint(stage) for stage in stages],
                "session_config": dict(source.session_config_json or {}),
            }
        )
    return {
        "format": _CASE_BUNDLE_FORMAT,
        "version": 1,
        "exported_at": now().isoformat(),
        "cases": entries,
    }


def import_cases(db: Session, payload: CaseBundleImportWrite) -> list[dict[str, Any]]:
    """Recreate Cases from an export bundle through the same path as *copy*."""

    import base64
    import binascii

    created: list[dict[str, Any]] = []
    for entry in payload.cases:
        files: list[tuple[str, bytes | None]] = []
        for material in entry.file_materials:
            try:
                content = (
                    base64.b64decode(material.content_base64, validate=True)
                    if material.content_base64 is not None
                    else None
                )
            except (binascii.Error, ValueError):
                content = None
            if content is not None and len(content) > 64 * 1024 * 1024:
                content = None
            files.append((material.name, content))
        created.append(
            _build_case_from_blueprint(
                db,
                name=entry.name,
                description=entry.description,
                objective=entry.objective,
                work_directory_id=entry.work_directory_id,
                link_materials=[m.model_dump() for m in entry.link_materials],
                file_materials=files,
                stages=[stage.model_dump() for stage in entry.stages],
                session_config=entry.session_config,
            )
        )
    return created


def _editable_case(db: Session, case_id: str, expected_row_version: int) -> Case:
    item = db.scalar(select(Case).where(Case.id == case_id).with_for_update())
    if item is None:
        raise not_found("case", case_id)
    if item.row_version != expected_row_version:
        raise conflict("Case 已更新，请刷新后重试")
    return item


def update_case(db: Session, case_id: str, payload: CaseUpdateWrite) -> dict[str, Any]:
    item = _editable_case(db, case_id, payload.expected_row_version)
    if payload.name.strip() != item.name or payload.work_directory_id != item.work_directory_id:
        raise DomainError("CASE_IDENTITY_FROZEN", "名称和工作区创建后不可修改", 409)
    if (
        payload.description.strip() != item.description
        or payload.objective.strip() != item.objective
    ):
        raise DomainError("CASE_IDENTITY_FROZEN", "说明和目标创建后不可修改", 409)
    known_files = {
        material["value"] for material in item.materials_json or [] if material["kind"] == "FILE"
    }
    if any(
        material.kind == "FILE" and material.value not in known_files
        for material in payload.materials
    ):
        raise DomainError("CASE_MATERIAL_INVALID", "文件资料必须已上传到当前 Case", 422)
    item.name = payload.name.strip()
    item.description = payload.description.strip()
    item.objective = payload.objective.strip()
    item.work_directory_id = payload.work_directory_id
    changed = item.materials_json != [material.model_dump() for material in payload.materials]
    item.materials_json = [material.model_dump() for material in payload.materials]
    item.row_version += 1
    if changed:
        from flowweave.modules.cases.application.feedback import record_case_change

        record_case_change(db, item, "MATERIALS_CHANGED")
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def upload_case_material(
    db: Session, case_id: str, expected_row_version: int, filename: str, content: bytes
) -> dict[str, Any]:
    item = _editable_case(db, case_id, expected_row_version)
    if len(content) > 64 * 1024 * 1024:
        raise DomainError("CASE_MATERIAL_TOO_LARGE", "文件超过 64 MB", 413)
    if len(item.materials_json or []) >= 100:
        raise DomainError("CASE_MATERIAL_LIMIT", "最多添加 100 项资料", 422)
    if (
        not filename
        or len(filename) > 220
        or PurePosixPath(filename).name != filename
        or "\\" in filename
        or "\x00" in filename
    ):
        raise DomainError("CASE_MATERIAL_INVALID", "文件名无效", 422)
    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    if not item.control_work_directory_id:
        directory = agent_workspaces.create_case_work_directory(
            db, workspace.id, item.id, f"Case · {item.name[:120]} · {item.id[:8]}"
        )
        item.control_work_directory_id = str(directory["id"])
    stored_path = agent_workspaces.write_case_material_file(db, workspace.id, item.id, content)
    item.materials_json = [
        *(item.materials_json or []),
        {
            "kind": "FILE",
            "name": filename,
            "value": stored_path,
        },
    ]
    item.row_version += 1
    from flowweave.modules.cases.application.feedback import record_case_change

    record_case_change(db, item, "MATERIALS_CHANGED")
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def read_case_material(db: Session, case_id: str, value: str) -> tuple[bytes, str, str]:
    item = _case(db, case_id)
    material = next(
        (
            entry
            for entry in item.materials_json or []
            if entry["kind"] == "FILE" and entry["value"] == value
        ),
        None,
    )
    if material is None:
        raise not_found("case_material", value)
    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    content = agent_workspaces.read_case_material_file(db, workspace.id, item.id, value)
    mime = mimetypes.guess_type(material["name"])[0] or "application/octet-stream"
    if mime in {"text/html", "application/xhtml+xml", "image/svg+xml"}:
        mime = "text/plain"
    return content, material["name"], mime


def validate_case_session_config(
    db: Session, payload: CaseControlConversationWrite
) -> dict[str, Any]:
    provider = next((p for p in list_providers(db) if p["id"] == payload.model_provider_id), None)
    model = next(
        (
            m
            for m in (provider or {}).get("models", [])
            if m["model_name"] == payload.model_name and m["enabled"]
        ),
        None,
    )
    if not provider or not provider["available_for_nodes"] or not model:
        raise DomainError("CASE_MODEL_UNAVAILABLE", "请选择可用的供应商和模型", 422)
    if payload.reasoning_effort and payload.reasoning_effort not in model.get(
        "supported_reasoning_efforts", []
    ):
        raise DomainError("CASE_REASONING_INVALID", "模型不支持所选思考程度", 422)
    capabilities, credentials = validate_template_configuration(
        db, tuple(payload.capability_version_ids), tuple(payload.credential_ids)
    )
    return {
        **payload.model_dump(),
        "capability_version_ids": list(capabilities),
        "credential_ids": list(credentials),
    }


def save_case_session_config(
    db: Session, case_id: str, payload: CaseSessionConfigWrite
) -> dict[str, Any]:
    item = _editable_case(db, case_id, payload.expected_row_version)
    config = CaseControlConversationWrite.model_validate(
        payload.model_dump(exclude={"expected_row_version"})
    )
    validated = validate_case_session_config(db, config)
    changed = item.session_config_json != validated
    item.session_config_json = validated
    item.row_version += 1
    if changed:
        from flowweave.modules.cases.application.feedback import record_case_change

        record_case_change(db, item, "SESSION_CONFIG_CHANGED")
    finish(db)
    return _case_dict(db, item)


def set_case_coordination_state(
    db: Session, case_id: str, expected_row_version: int, state: str
) -> dict[str, Any]:
    item = _editable_case(db, case_id, expected_row_version)
    if state not in {"ACTIVE", "PAUSED"} or item.state not in {"ACTIVE", "PAUSED"}:
        raise DomainError("CASE_STATE_TRANSITION_INVALID", "当前场景不可暂停或恢复", 409)
    if item.state != state:
        if state == "PAUSED":
            _pause_case(item, "MANUAL")
        else:
            if item.pause_reason == "CONCLUSION_PROPOSED":
                raise DomainError(
                    "CASE_CONCLUSION_DECISION_REQUIRED",
                    "Agent 提议结束场景，请选择“确认结束”或“继续”",
                    409,
                )
            # A plain resume of a question the human has not answered in the conversation is
            # still allowed (the Agent re-reads state); the note tells it what happened.
            note = (
                "用户未在会话中回复你的提问，而是直接恢复了场景；不要假设已获得回答，"
                "请重新读取最新状态，并在必要时用 ask_user 再次确认（不要重复相同问题）。"
                if item.pause_reason == "WAITING_HUMAN"
                else None
            )
            _resume_case(item, note)
        from flowweave.modules.cases.application.feedback import record_case_change

        if state == "ACTIVE":
            record_case_change(db, item, "CASE_RESUMED")
        write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def note_case_control_waiting(db: Session, binding_id: str) -> bool:
    """Mirror an open ask_user question onto the Case: it waits for the human, not the Agent.

    The fact is the latest formal ask_user event with no later user message; there is no
    Case-level action the Agent must remember to call.
    """

    item = db.scalar(
        select(Case).where(Case.control_conversation_binding_id == binding_id).with_for_update()
    )
    if item is None or item.state != "ACTIVE":
        return False
    _pause_case(item, "WAITING_HUMAN", "Agent 正在等待你在会话中的回复")
    write_case_files(db, item)
    return True


def note_case_control_reply(db: Session, binding_id: str, reply_event_id: str | None) -> bool:
    """Resume a Case waiting on an open ask_user question once the human replied in the control conversation.

    The reply is the formal user MessageEvent that resumes the native ask_user wait; this only
    mirrors that fact onto the Case. Returns True when a Case was resumed.
    """

    item = db.scalar(
        select(Case).where(Case.control_conversation_binding_id == binding_id).with_for_update()
    )
    if item is None or item.state != "PAUSED" or item.pause_reason != "WAITING_HUMAN":
        return False
    reference = f"（回复事件 {reply_event_id}）" if reply_event_id else ""
    _resume_case(
        item,
        f"用户已在会话中回复你的提问{reference}。请先阅读该回复；若回复是“跳过”，"
        "则按你推荐的稳妥方案继续并说明假设；然后重新读取最新状态再行动。",
    )
    from flowweave.modules.cases.application.feedback import record_case_change

    record_case_change(db, item, "CASE_RESUMED")
    write_case_files(db, item)
    return True


def _finish_conclusion(db: Session, item: Case, plan: CaseControlPlan) -> dict[str, Any]:
    """The irreversible tail of an early conclusion; only a human confirmation reaches it."""

    stage = db.get(CaseStage, plan.stage_id)
    if stage is None or stage.case_id != item.id:
        raise conflict("Case stage is not part of this Case", stage_id=plan.stage_id)
    running = stage.current_execution_flow_run_id
    cancelled = False
    run = db.get(FlowRun, running) if running else None
    if run is not None and run.state not in {"COMPLETED", "FAILED", "CANCELLED"}:
        orchestration.cancel_run(db, run.id, f"case-plan-conclude:{plan.id}")
        cancelled = True
    skipped: list[str] = []
    for later in db.scalars(
        select(CaseStage).where(CaseStage.case_id == item.id, CaseStage.position > stage.position)
    ):
        if later.state not in {"COMPLETED", "SKIPPED"}:
            later.state = "SKIPPED"
            skipped.append(later.stage_key)
    stage.state = "COMPLETED"
    item.state = "COMPLETED"
    item.pause_reason = None
    item.pause_note = None
    item.row_version += 1
    return {
        "concluded_stage_key": stage.stage_key,
        "skipped_stage_keys": skipped,
        "execution_cancelled": cancelled,
        "conclusion": plan.reason,
    }


def _pending_conclusion(db: Session, item: Case) -> CaseControlPlan:
    if item.state != "PAUSED" or item.pause_reason != "CONCLUSION_PROPOSED":
        raise DomainError("CASE_NO_CONCLUSION_PROPOSED", "当前没有待确认的结束提议", 409)
    plan = db.scalar(
        select(CaseControlPlan)
        .where(
            CaseControlPlan.case_id == item.id,
            CaseControlPlan.action == "CONCLUDE_CASE",
            CaseControlPlan.state == "SUCCEEDED",
        )
        .order_by(CaseControlPlan.created_at.desc())
        .limit(1)
    )
    if plan is None or plan.result_json.get("resolution"):
        raise DomainError("CASE_NO_CONCLUSION_PROPOSED", "当前没有待确认的结束提议", 409)
    return plan


def confirm_case_conclusion(db: Session, case_id: str, expected_row_version: int) -> dict[str, Any]:
    """Human accepts the coordinator's proposal: the Case really ends."""

    item = _editable_case(db, case_id, expected_row_version)
    plan = _pending_conclusion(db, item)
    outcome = _finish_conclusion(db, item, plan)
    plan.result_json = {**plan.result_json, **outcome, "resolution": "CONFIRMED"}
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def reject_case_conclusion(
    db: Session, case_id: str, expected_row_version: int, note: str | None = None
) -> dict[str, Any]:
    """Human declines: the Case resumes untouched and the coordinator is told why."""

    item = _editable_case(db, case_id, expected_row_version)
    plan = _pending_conclusion(db, item)
    plan.result_json = {**plan.result_json, "resolution": "REJECTED"}
    detail = (note or "").strip()
    _resume_case(
        item,
        "用户否决了你提出的提前结束，场景与执行保持原样，请继续推进。"
        + (f"用户补充：{detail}" if detail else ""),
    )
    from flowweave.modules.cases.application.feedback import record_case_change

    record_case_change(db, item, "CASE_RESUMED")
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def save_case_path(db: Session, case_id: str, payload: CasePathWrite) -> dict[str, Any]:
    item = _editable_case(db, case_id, payload.expected_row_version)
    if item.state in {"COMPLETED", "ARCHIVED"}:
        raise illegal("terminal case cannot change its path", state=item.state)
    stages = list(db.scalars(select(CaseStage).where(CaseStage.case_id == item.id)))
    by_id = {stage.id: stage for stage in stages}
    ids = [card.id for card in payload.cards if card.id]
    if len(ids) != len(set(ids)) or any(id_ not in by_id for id_ in ids):
        raise DomainError("CASE_PATH_INVALID", "路径卡片重复或不属于当前 Case", 422)
    removed = [stage for stage in stages if stage.id not in ids]
    removed_ids = [stage.id for stage in removed]
    if any(stage.current_execution_flow_run_id for stage in removed) or (
        removed_ids
        and (
            db.scalar(
                select(CaseControlPlan.id).where(CaseControlPlan.stage_id.in_(removed_ids)).limit(1)
            )
            or db.scalar(
                select(CaseAgentTask.id).where(CaseAgentTask.stage_id.in_(removed_ids)).limit(1)
            )
        )
    ):
        raise DomainError("CASE_PATH_IN_USE", "已有执行历史的阶段不可移除", 409)
    candidates = {
        candidate["id"]: candidate for candidate in list_case_stage_templates(db, item.id)
    }
    new_ids = [card.flow_run_id for card in payload.cards if card.flow_run_id]
    if len(new_ids) != len(set(new_ids)):
        raise DomainError("CASE_PATH_INVALID", "不能重复添加同一运行记录", 422)
    ordered: list[CaseStage] = []
    for card in payload.cards:
        if card.id:
            ordered.append(by_id[card.id])
            continue
        candidate = candidates.get(card.flow_run_id)
        if candidate is None:
            raise DomainError(
                "CASE_TEMPLATE_UNAVAILABLE", "运行记录不可用或已被关联，请重新选择", 409
            )
        ordered.append(
            CaseStage(
                case_id=item.id,
                stage_key=f"run-{uuid4()}",
                flow_run_id=candidate["id"],
                name=candidate["name"],
                objective="",
                execution_mode=candidate["execution_mode"],
                state="PENDING",
            )
        )
    # Unique positions stay valid throughout reordering, including a complete swap.
    temporary_position = max((stage.position for stage in stages), default=0) + len(stages) + 1
    for index, stage in enumerate(stages):
        stage.position = temporary_position + index
    db.flush()
    for stage in removed:
        db.delete(stage)
    db.flush()
    for position, stage in enumerate(ordered):
        stage.position = position
        db.add(stage)
    if ordered and not any(stage.state in {"ACTIVE", "REVIEW_PENDING"} for stage in ordered):
        next((stage for stage in ordered if stage.state == "PENDING"), ordered[0]).state = "ACTIVE"
    item.state = "ACTIVE" if ordered else "DRAFT"
    item.row_version += 1
    db.flush()
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def _case_has_unresolved_control_plan(db: Session, case_id: str) -> bool:
    return (
        db.scalar(
            select(CaseControlPlan.id).where(
                CaseControlPlan.case_id == case_id,
                CaseControlPlan.state.in_(("PENDING", "VALIDATED", "EXECUTING")),
            )
        )
        is not None
    )


def delete_case_control_conversation(
    db: Session, case_id: str, expected_binding_id: str | None = None
) -> None:
    item = _case(db, case_id, lock=True)
    if expected_binding_id and expected_binding_id != item.control_conversation_binding_id:
        raise conflict("Case coordinator has changed; refresh before deleting")
    current_round = (
        db.get(CaseControlRound, item.current_control_round_id)
        if item.current_control_round_id
        else None
    )
    if current_round and current_round.state == "PENDING":
        raise DomainError("CASE_AGENT_START_PENDING", "协调会话仍在创建，请稍后重试", 409)
    binding_id = item.control_conversation_binding_id
    if not binding_id:
        return
    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    binding = db.get(AgentConversationBinding, binding_id)
    if binding is not None:
        conversations.delete_conversation(
            db,
            workspace.id,
            binding.id,
            f"delete-case-control-conversation:{case_id}:{binding.id}",
        )
    item.control_conversation_binding_id = None
    if current_round:
        current_round.state = "DELETED"
    item.current_control_round_id = None
    item.row_version += 1
    finish(db)


def _case_owned_execution_run_ids(db: Session, case_id: str) -> list[str]:
    """Execution copies this Case created and no other Case still references.

    Stage templates (from any Case) are never included, nor runs another Case links.
    Parents come before their nested records, so a nested record already removed
    together with its parent is skipped.
    """

    candidates = set(
        db.scalars(
            select(CaseFlowRun.flow_run_id).where(
                CaseFlowRun.case_id == case_id, CaseFlowRun.ownership == "EXECUTION"
            )
        )
    )
    candidates.update(
        run_id
        for run_id in db.scalars(
            select(CaseStage.current_execution_flow_run_id).where(
                CaseStage.case_id == case_id,
                CaseStage.current_execution_flow_run_id.is_not(None),
            )
        )
        if run_id
    )
    if not candidates:
        return []
    templates = set(
        db.scalars(select(CaseStage.flow_run_id).where(CaseStage.flow_run_id.in_(candidates)))
    )
    shared = set(
        db.scalars(
            select(CaseFlowRun.flow_run_id).where(
                CaseFlowRun.flow_run_id.in_(candidates), CaseFlowRun.case_id != case_id
            )
        )
    )
    shared.update(
        run_id
        for run_id in db.scalars(
            select(CaseStage.current_execution_flow_run_id).where(
                CaseStage.current_execution_flow_run_id.in_(candidates),
                CaseStage.case_id != case_id,
            )
        )
        if run_id
    )
    runs = list(
        db.scalars(
            select(FlowRun)
            .where(FlowRun.id.in_(candidates - templates - shared))
            .order_by(FlowRun.started_at, FlowRun.id)
        )
    )
    # Never delete a parent that still owns a protected template or foreign record.
    protected = templates | shared
    blocked_parents = {
        parent
        for parent in db.scalars(
            select(FlowRun.parent_flow_run_id).where(FlowRun.id.in_(protected))
        )
        if parent
    }
    ids = {run.id for run in runs}
    return [
        run.id
        for run in sorted(runs, key=lambda run: run.parent_flow_run_id in ids)
        if run.id not in blocked_parents
    ]


def delete_case(db: Session, case_id: str) -> dict[str, bool]:
    item = _case(db, case_id, lock=True)
    # A paused Case only pauses coordinator autonomy. Retire plans that have
    # not begun dispatch; an executing plan must finish its atomic action first.
    plans = list(db.scalars(select(CaseControlPlan).where(CaseControlPlan.case_id == item.id)))
    if any(plan.state == "EXECUTING" for plan in plans):
        raise DomainError("CASE_CONTROL_PLAN_PENDING", "场景控制动作正在提交，请稍后重试删除", 409)
    for plan in plans:
        if plan.state in {"PENDING", "VALIDATED"}:
            plan.state = "CANCELLED"
    if _case_has_unresolved_control_plan(db, item.id):
        raise DomainError(
            "CASE_CONTROL_PLAN_PENDING", "事项仍有未完成的受控计划，完成或取消后才能删除", 409
        )
    execution_run_ids = _case_owned_execution_run_ids(db, item.id)
    blocker = orchestration.case_execution_run_delete_blocker(db, execution_run_ids)
    if blocker:
        # A Case's paused state only stops its coordinator from starting more
        # work. Deletion owns its private execution copies, so stop the blocked
        # FlowRun through its normal lifecycle and let the client retry after
        # the cancellation worker has fenced its Attempts and Runtime.
        for run_id in execution_run_ids:
            run = db.get(FlowRun, run_id)
            runtime_statuses = set(
                db.scalars(
                    select(FlowRunRuntime.status).where(FlowRunRuntime.flow_run_id == run_id)
                )
            )
            if any(status not in {"STOPPED", "DELETING"} for status in runtime_statuses):
                if run is not None and run.state in {"ACTIVE", "WAITING_HUMAN"}:
                    orchestration.cancel_run(db, run_id, f"case-delete-stop:{item.id}:{run_id}")
                stop_task = enqueue(
                    db,
                    task_type="STOP_FLOW_RUN_RUNTIMES",
                    aggregate_type="FLOW_RUN",
                    aggregate_id=run_id,
                    idempotency_key=f"stop-flow-run-runtimes:{run_id}",
                )
                if stop_task.state in {TaskState.DEAD, TaskState.SUCCEEDED}:
                    stop_task.state = TaskState.RETRY
                    stop_task.attempts = 0
                    stop_task.available_at = now()
                    stop_task.last_error = None
                stop_task.max_attempts = max(stop_task.max_attempts, 20)
        finish(db)
        return {"deleted": False, "stopping": True}
    workspace = agent_workspaces.ensure_default_agent_workspace(db)
    rounds = list(db.scalars(select(CaseControlRound).where(CaseControlRound.case_id == item.id)))
    if any(entry.state == "PENDING" for entry in rounds):
        raise DomainError("CASE_AGENT_START_PENDING", "协调会话仍在创建，请稍后重试", 409)
    binding_ids = {entry.binding_id for entry in rounds if entry.state != "DELETED"}
    if item.control_conversation_binding_id:
        binding_ids.add(item.control_conversation_binding_id)
    work_directory_id = item.control_work_directory_id
    conversation_stopping = False
    for binding_id in binding_ids:
        binding = db.get(AgentConversationBinding, binding_id)
        if binding is not None:
            readiness = conversations.input_readiness(db, workspace.id, binding.id)
            if str(readiness.get("execution_status") or "").strip().lower() in {
                "starting",
                "running",
                "executing",
                "stopping",
                "waiting_for_confirmation",
                "pausing",
                "resuming",
            }:
                conversations.interrupt(db, workspace.id, binding.id)
                conversation_stopping = True
    if conversation_stopping:
        finish(db)
        return {"deleted": False, "stopping": True}
    for binding_id in binding_ids:
        binding = db.get(AgentConversationBinding, binding_id)
        if binding is not None:
            conversations.delete_conversation(
                db,
                workspace.id,
                binding.id,
                f"delete-case:{item.id}:{binding.id}",
            )
    if work_directory_id:
        agent_workspaces.delete_case_work_directory(db, workspace.id, item.id, work_directory_id)
    db.execute(delete(CaseControlRound).where(CaseControlRound.case_id == item.id))
    db.execute(delete(CaseControlPlan).where(CaseControlPlan.case_id == item.id))
    db.execute(delete(CaseDecisionProposal).where(CaseDecisionProposal.case_id == item.id))
    db.execute(delete(CaseAgentTask).where(CaseAgentTask.case_id == item.id))
    from flowweave.modules.cases.application.materials import delete_case_artifact_references

    delete_case_artifact_references(db, item.id)
    db.execute(delete(CaseFlowRun).where(CaseFlowRun.case_id == item.id))
    db.flush()
    # Execution copies belong to this Case; templates and observed runs survive.
    orchestration.delete_case_execution_runs(db, execution_run_ids)
    db.execute(delete(CaseStage).where(CaseStage.case_id == item.id))
    db.delete(item)
    finish(db)
    return {"deleted": True, "stopping": False}


def set_case_stage_state(
    db: Session, case_id: str, stage_id: str, payload: CaseStageStateWrite
) -> dict[str, Any]:
    item = _case(db, case_id)
    if item.row_version != payload.expected_case_row_version:
        raise conflict(
            "case was modified",
            expected=payload.expected_case_row_version,
            actual=item.row_version,
        )
    if item.state in {"COMPLETED", "ARCHIVED"}:
        raise illegal("terminal case cannot change stages", state=item.state)
    stage = _stage(db, item, stage_id)
    if stage.state == "REVIEW_PENDING":
        raise conflict("review-pending stage must be resolved by a governed Case action")
    if payload.state == "ACTIVE":
        db.execute(
            CaseStage.__table__.update()
            .where(
                CaseStage.case_id == item.id,
                CaseStage.id != stage.id,
                CaseStage.state.in_(("ACTIVE", "REVIEW_PENDING")),
            )
            .values(state="PENDING")
        )
    stage.state = payload.state
    item.row_version += 1
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def list_case_stage_templates(db: Session, case_id: str) -> list[dict[str, Any]]:
    """List reusable run records that can become an isolated Case execution."""

    _case(db, case_id)
    bound_ids = set(db.scalars(select(CaseStage.flow_run_id)))
    templates: list[dict[str, Any]] = []
    for run in db.scalars(
        select(FlowRun)
        .where(FlowRun.run_mode.in_(("MANUAL", "AUTOMATIC")))
        .order_by(FlowRun.started_at.desc())
    ):
        if run.id in bound_ids:
            continue
        if run.run_mode == "MANUAL":
            if run.parent_flow_run_id is None:
                continue
            try:
                readiness = _validate_stepwise_template_structure(db, run.id)
            except DomainError:
                continue
            templates.append(
                {
                    "id": run.id,
                    "name": run.name,
                    "execution_mode": "STEPWISE",
                    "state": run.state,
                    "parent_flow_run_id": run.parent_flow_run_id,
                    **readiness,
                }
            )
        else:
            plan = dict(run.automation_plan_json or {})
            if not plan.get("start_node_key") or not plan.get("readiness", {}).get("ready"):
                continue
            templates.append(
                {
                    "id": run.id,
                    "name": run.name,
                    "execution_mode": "CONTINUOUS",
                    "state": run.state,
                    "parent_flow_run_id": run.parent_flow_run_id,
                    "start_node_key": plan["start_node_key"],
                    "reachable_node_keys": list(plan.get("reachable_node_keys") or []),
                }
            )
    return templates


def bind_case_stage_flow_run(
    db: Session, case_id: str, stage_id: str, payload: CaseStageFlowRunWrite
) -> dict[str, Any]:
    item = _case(db, case_id)
    if item.state in {"COMPLETED", "ARCHIVED"}:
        raise illegal("terminal case cannot bind stage FlowRuns", state=item.state)
    stage = _stage(db, item, stage_id)
    run = db.get(FlowRun, payload.flow_run_id)
    if run is None:
        raise not_found("flow_run", payload.flow_run_id)
    expected_mode = "MANUAL" if payload.execution_mode == "STEPWISE" else "AUTOMATIC"
    if run.run_mode != expected_mode:
        raise conflict(
            "FlowRun mode does not match Case stage execution mode",
            expected=expected_mode,
            actual=run.run_mode,
        )
    if payload.execution_mode == "STEPWISE":
        if run.parent_flow_run_id is None:
            raise conflict("Case stepwise templates must be existing stepwise run records")
        _validate_stepwise_template_structure(db, run.id)
    if stage.flow_run_id and stage.flow_run_id != run.id:
        raise conflict("Case stage is already bound to a FlowRun", flow_run_id=stage.flow_run_id)
    stage.flow_run_id = run.id
    stage.execution_mode = payload.execution_mode
    item.row_version += 1
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def launch_case_stage(
    db: Session, case_id: str, stage_id: str, payload: CaseStageLaunchWrite
) -> dict[str, Any]:
    """Clone a configured stage template into this Case's next execution record."""

    item = _case(db, case_id)
    require_case_action(item, "CREATE_EXECUTION_COPY")
    stage = _stage(db, item, stage_id)
    if stage.state != "ACTIVE":
        raise conflict("only the active Case stage can launch", state=stage.state)
    if stage.current_execution_flow_run_id:
        raise conflict(
            "Case stage already has a current execution copy",
            flow_run_id=stage.current_execution_flow_run_id,
        )
    if not stage.flow_run_id:
        raise conflict("Case stage has no configured FlowRun template", stage_id=stage.id)
    template = db.get(FlowRun, stage.flow_run_id)
    if template is None:
        raise not_found("flow_run", stage.flow_run_id)
    if stage.execution_mode == "STEPWISE":
        if template.parent_flow_run_id is None:
            raise conflict(
                "Case stepwise template is not a stepwise record", flow_run_id=template.id
            )
        _validate_stepwise_template_structure(db, template.id)
        execution = orchestration.copy_nested_stepwise_run_record(
            db,
            template.parent_flow_run_id,
            template.id,
            StepwiseRunRecordCopyWrite(name=payload.name),
        )
    else:
        if template.run_mode != "AUTOMATIC":
            raise conflict(
                "Case continuous template is not an automatic run", flow_run_id=template.id
            )
        execution = orchestration.copy_automatic_run_draft(
            db, template.id, AutomaticRunCopyWrite(name=payload.name)
        )
    execution_id = str(execution["id"])
    stage.current_execution_flow_run_id = execution_id
    if (
        db.scalar(
            select(CaseFlowRun.id).where(
                CaseFlowRun.case_id == item.id,
                CaseFlowRun.flow_run_id == execution_id,
            )
        )
        is None
    ):
        db.add(CaseFlowRun(case_id=item.id, flow_run_id=execution_id, ownership="EXECUTION"))
    item.row_version += 1
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def project_case_observations(db: Session, case_id: str, *, commit: bool = True) -> dict[str, Any]:
    """Project linked Run observation outputs into idempotent Case tasks."""

    item = _case(db, case_id)
    flow_run_ids = _case_flow_runs(db, item.id)
    if not flow_run_ids:
        return _case_dict(db, item)
    artifacts = db.execute(
        select(ArtifactVersion, NodeAttempt)
        .join(NodeAttempt, NodeAttempt.id == ArtifactVersion.producer_attempt_id)
        .where(
            ArtifactVersion.flow_run_id.in_(flow_run_ids),
            ArtifactVersion.source == "RUNTIME",
        )
        .order_by(ArtifactVersion.created_at)
    ).all()
    for artifact, attempt in artifacts:
        target = (attempt.output_targets_json or {}).get(artifact.field_key)
        if not isinstance(target, dict):
            continue
        scope = str(target.get("output_scope") or "FLOW")
        if scope not in {"OBSERVATION", "CASE"}:
            continue
        task_key = f"observation:{artifact.id}"
        if (
            db.scalar(
                select(CaseAgentTask.id).where(
                    CaseAgentTask.case_id == item.id,
                    CaseAgentTask.task_key == task_key,
                )
            )
            is not None
        ):
            continue
        db.add(
            CaseAgentTask(
                case_id=item.id,
                task_key=task_key,
                task_type="OBSERVE",
                flow_run_id=artifact.flow_run_id,
                node_attempt_id=attempt.id,
                input_context_json={
                    "artifact_id": artifact.id,
                    "field_key": artifact.field_key,
                    "display_name": str(target.get("display_name") or artifact.field_key),
                    "output_scope": scope,
                    "artifact_type": artifact.artifact_type,
                    "mime_type": artifact.mime_type,
                    "content_hash": artifact.content_hash,
                    "byte_size": artifact.byte_size,
                    "uri": artifact.uri,
                    "storage_key": artifact.storage_key,
                    "metadata": artifact.metadata_json or {},
                },
            )
        )
    if commit:
        finish(db)
    else:
        db.flush()
    return _case_dict(db, item)


def project_flow_run_observations(db: Session, flow_run_id: str) -> None:
    case_ids = db.scalars(
        select(CaseFlowRun.case_id).where(CaseFlowRun.flow_run_id == flow_run_id)
    ).all()
    for case_id in case_ids:
        project_case_observations(db, case_id, commit=False)


def project_flow_run_event(
    db: Session,
    flow_run_id: str,
    event_type: str,
    *,
    node_run_id: str | None = None,
    node_attempt_id: str | None = None,
    payload: dict[str, Any] | None = None,
    run_event_cursor: int | None = None,
) -> None:
    """Expose terminal runtime facts to Case coordination without executing decisions."""

    if event_type not in {
        "NODE_RUN_COMPLETED",
        "RUNTIME_FAILED",
        "FLOW_RUN_COMPLETED",
        "FLOW_RUN_CANCELLED",
    }:
        return
    case_ids = db.scalars(
        select(CaseFlowRun.case_id).where(CaseFlowRun.flow_run_id == flow_run_id)
    ).all()
    for case_id in case_ids:
        task_key = (
            f"event:{run_event_cursor}"
            if run_event_cursor is not None
            else f"event:{event_type}:{node_attempt_id or flow_run_id}"
        )
        if (
            db.scalar(
                select(CaseAgentTask.id).where(
                    CaseAgentTask.case_id == case_id,
                    CaseAgentTask.task_key == task_key,
                )
            )
            is not None
        ):
            continue
        db.add(
            CaseAgentTask(
                case_id=case_id,
                task_key=task_key,
                task_type="REVIEW",
                flow_run_id=flow_run_id,
                node_attempt_id=node_attempt_id,
                input_context_json={
                    "event_type": event_type,
                    "run_event_cursor": run_event_cursor,
                    "node_run_id": node_run_id,
                    "node_attempt_id": node_attempt_id,
                    "event": payload or {},
                },
            )
        )
    reconcile_case_execution_state(db, flow_run_id)
    db.flush()


def reconcile_case_execution_state(db: Session, flow_run_id: str) -> None:
    """Advance only the owning active Case stage from durable execution facts."""

    stages = list(
        db.scalars(select(CaseStage).where(CaseStage.current_execution_flow_run_id == flow_run_id))
    )
    for stage in stages:
        item = _case(db, stage.case_id)
        run = db.get(FlowRun, flow_run_id)
        if run is None or item.state in {"COMPLETED", "ARCHIVED"}:
            continue
        changed = False
        if run.state == "COMPLETED" and stage.state == "ACTIVE":
            stage.state = "REVIEW_PENDING"
            changed = True
        elif run.state == "CANCELLED" and stage.state == "ACTIVE":
            if item.state != "PAUSED":
                _pause_case(item, "EXECUTION_CANCELLED", "当前执行已被取消")
            changed = True
        if changed:
            if item.state != "PAUSED" or item.pause_reason != "EXECUTION_CANCELLED":
                item.row_version += 1
            write_case_files(db, item)
    db.flush()


def attach_case_flow_run(db: Session, case_id: str, payload: CaseFlowRunWrite) -> dict[str, Any]:
    item = _case(db, case_id)
    run = db.get(FlowRun, payload.flow_run_id)
    if run is None or run.parent_flow_run_id is not None:
        raise not_found("flow_run", payload.flow_run_id)
    if item.state in {"COMPLETED", "ARCHIVED"}:
        raise illegal("terminal case cannot attach flow runs", state=item.state)
    existing = db.scalar(
        select(CaseFlowRun).where(
            CaseFlowRun.case_id == item.id,
            CaseFlowRun.flow_run_id == run.id,
        )
    )
    if existing is None:
        db.add(CaseFlowRun(case_id=item.id, flow_run_id=run.id, ownership="OBSERVED"))
        db.flush()
    return project_case_observations(db, item.id)


def create_case_control_plan(
    db: Session, case_id: str, payload: CaseControlPlanWrite
) -> dict[str, Any]:
    """Persist a platform-owned Case command before a later validator executes it."""

    item = _case(db, case_id)
    if item.state in {"COMPLETED", "ARCHIVED"}:
        raise illegal("terminal case cannot create control plans", state=item.state)
    return _create_case_control_plan(
        db, item, _stage(db, item, payload.stage_id), payload, source_binding_id=None
    )


def ingest_case_control_suggestion(
    db: Session, binding_id: str, payload: CaseControlSuggestionWrite
) -> dict[str, Any]:
    """Translate a bounded control-session suggestion into one platform plan."""

    scope = resolve_case_control_binding_scope(db, binding_id)
    item = scope["case"]
    stage = scope["stage"]
    if not isinstance(item, Case) or not isinstance(stage, CaseStage):
        raise conflict("Case control Binding has no active stage")
    if payload.action == "RERUN_STEPWISE_NODE":
        raise illegal("suggested remediation action requires explicit human plan creation")
    if payload.action == "START_STEPWISE_NODE":
        raise illegal("stepwise continuation is derived from predecessor acceptance")
    return _create_case_control_plan(
        db,
        item,
        stage,
        CaseControlPlanWrite(
            stage_id=stage.id,
            action=payload.action,
            idempotency_key=f"suggestion:{binding_id}:{payload.suggestion_key}",
            reason=payload.reason,
            node_run_id=payload.node_run_id,
            node_attempt_id=payload.node_attempt_id,
            input_snapshot={"suggestion_key": payload.suggestion_key, "evidence": payload.evidence},
        ),
        source_binding_id=binding_id,
    )


def create_case_control_plan_for_binding(
    db: Session,
    binding_id: str,
    payload: CaseControlPlanWrite,
    *,
    retry_of_plan_id: str | None = None,
) -> dict[str, Any]:
    """Create a plan only inside the Case scope proven by its control Binding."""

    scope = resolve_case_control_binding_scope(db, binding_id)
    item = scope["case"]
    stage = scope["stage"]
    if not isinstance(item, Case) or not isinstance(stage, CaseStage):
        raise conflict("Case control Binding has no active stage")
    if payload.stage_id != stage.id:
        raise conflict(
            "control Binding may plan only for its active Case stage",
            expected_stage_id=stage.id,
            actual_stage_id=payload.stage_id,
        )
    return _create_case_control_plan(
        db, item, stage, payload, source_binding_id=binding_id, retry_of_plan_id=retry_of_plan_id
    )


def _create_case_control_plan(
    db: Session,
    item: Case,
    stage: CaseStage,
    payload: CaseControlPlanWrite,
    *,
    source_binding_id: str | None,
    retry_of_plan_id: str | None = None,
) -> dict[str, Any]:
    require_case_action(item, payload.action)
    existing = db.scalar(
        select(CaseControlPlan).where(
            CaseControlPlan.case_id == item.id,
            CaseControlPlan.idempotency_key == payload.idempotency_key,
        )
    )
    if existing is not None:
        if existing.source_binding_id != source_binding_id:
            raise conflict("control plan idempotency key belongs to another control scope")
        return _control_plan_dict(existing)
    execution_flow_run_id = stage.current_execution_flow_run_id
    if payload.action != "CREATE_EXECUTION_COPY" and not execution_flow_run_id:
        raise conflict("control plan requires a Case execution copy", action=payload.action)
    plan = CaseControlPlan(
        case_id=item.id,
        stage_id=stage.id,
        source_binding_id=source_binding_id,
        execution_flow_run_id=execution_flow_run_id,
        node_run_id=payload.node_run_id,
        node_attempt_id=payload.node_attempt_id,
        action=payload.action,
        idempotency_key=payload.idempotency_key,
        retry_of_plan_id=retry_of_plan_id,
        reason=payload.reason.strip(),
        input_snapshot_json={
            "case_state": item.state,
            "stage_state": stage.state,
            "stage_execution_mode": stage.execution_mode,
            "stage_template_flow_run_id": stage.flow_run_id,
            "stage_execution_flow_run_id": execution_flow_run_id,
            "requested": payload.input_snapshot,
        },
    )
    db.add(plan)
    write_case_files(db, item)
    finish(db)
    return _control_plan_dict(plan)


def _plan_snapshot(plan: CaseControlPlan) -> dict[str, Any]:
    """Plain copy of a plan row, usable after a rollback expires or removes the ORM object."""

    columns = CaseControlPlan.__table__.columns.keys()
    return {name: getattr(plan, name) for name in columns}


def _restore_plan_after_rollback(
    db: Session, plan: CaseControlPlan, snapshot: dict[str, Any]
) -> CaseControlPlan:
    """Return a live plan row, re-inserting it when the session rollback removed it."""

    try:
        db.refresh(plan)
        return plan
    except Exception:
        # ObjectDeletedError / InvalidRequestError: the row did not survive the rollback.
        try:
            db.expunge(plan)
        except Exception:  # noqa: BLE001 - already detached
            pass
        restored = CaseControlPlan(**snapshot)
        db.add(restored)
        db.flush()
        return restored


def execute_case_control_plan(db: Session, case_id: str, plan_id: str) -> dict[str, Any]:
    """Validate and dispatch one Case plan through established orchestration services."""

    item = _case(db, case_id)
    plan = db.get(CaseControlPlan, plan_id)
    if plan is None or plan.case_id != item.id:
        raise not_found("case_control_plan", plan_id)
    if plan.state in {"SUCCEEDED", "CANCELLED"}:
        return _control_plan_dict(plan)
    if plan.state == "FAILED":
        raise DomainError(
            plan.error_code or "CASE_CONTROL_PLAN_FAILED",
            "此控制动作已失败，请创建关联重试，不会重复执行原计划",
            409,
            {"plan_id": plan.id, "state": plan.state},
        )
    if plan.state == "EXECUTING":
        raise conflict("Case control plan is already executing", plan_id=plan.id)
    require_case_action(item, plan.action)
    plan_snapshot = _plan_snapshot(plan)
    stage = _stage(db, item, plan.stage_id)
    allowed_stage_state = (
        "REVIEW_PENDING"
        if plan.action
        in {
            "COPY_CONTINUOUS_EXECUTION",
            "COPY_STEPWISE_EXECUTION",
            "ADVANCE_CASE_STAGE",
            "COMPLETE_CASE",
        }
        else "ACTIVE"
    )
    if plan.action == "CONCLUDE_CASE" and stage.state in {
        "ACTIVE",
        "REVIEW_PENDING",
    }:
        allowed_stage_state = stage.state
    if stage.state != allowed_stage_state:
        # Versions can match here, so this is a precondition failure, not a concurrent edit.
        # Report it as such, otherwise the coordinator keeps re-reading and waiting for a version
        # change that can never make the stage ready.
        raise DomainError(
            "CASE_STAGE_STATE_NOT_READY",
            f"{plan.action} 需要阶段处于 {allowed_stage_state}，当前为 {stage.state}；"
            "这不是并发冲突，重新读取不会改变结果。请先让流程跑到可评审状态。",
            409,
            {"required_stage_state": allowed_stage_state, "stage_state": stage.state},
        )
    db.refresh(item, with_for_update=True)
    db.refresh(stage)
    require_case_action(item, plan.action)
    if stage.state != allowed_stage_state:
        raise conflict("Case stage changed while waiting to execute", state=stage.state)
    if plan.execution_flow_run_id != stage.current_execution_flow_run_id:
        raise conflict("plan no longer targets the current Case execution copy", plan_id=plan.id)
    plan.state = "VALIDATED"
    plan.validated_at = now()
    finish(db)
    try:
        plan.state = "EXECUTING"
        from flowweave.modules.cases.application.flow_tools import (
            configure_execution,
            validate_action_preconditions,
        )

        validate_action_preconditions(db, item, stage, plan)
        if plan.action == "CONFIGURE_EXECUTION":
            with savepoint(db):
                result = configure_execution(db, stage, plan)
        elif plan.action == "CREATE_EXECUTION_COPY":
            with savepoint(db):
                result = {"case": launch_case_stage(db, item.id, stage.id, CaseStageLaunchWrite())}
        elif plan.action == "START_EXECUTION":
            result = {
                "decision": start_case_stage_execution(
                    db,
                    item.id,
                    stage.id,
                    CaseStageExecutionStartWrite(reason=plan.reason),
                    retry_plan_id=plan.id if plan.retry_of_plan_id else None,
                )
            }
            decision = result["decision"]
            if decision.get("state") != "EXECUTED":
                raise DomainError(
                    "CASE_STAGE_START_NOT_EXECUTED",
                    "阶段启动动作未执行成功",
                    409,
                    {"decision_id": decision.get("id"), "state": decision.get("state")},
                )
        elif plan.action == "START_STEPWISE_NODE":
            if not stage.current_execution_flow_run_id:
                raise conflict("Case stage has no execution copy", stage_id=stage.id)
            run = _case_linked_run(db, item.id, stage.current_execution_flow_run_id)
            requested = plan.input_snapshot_json.get("requested", {})
            node_key = str(requested.get("flow_node_key") or "")
            draft_row_version = requested.get("draft_row_version")
            if not node_key or not isinstance(draft_row_version, int):
                raise conflict("stepwise plan lacks a frozen node draft reference", plan_id=plan.id)
            result = {
                "attempt": orchestration.start_stepwise_node_draft(
                    db,
                    run.id,
                    node_key,
                    StepwiseNodeDraftStartWrite(expected_row_version=draft_row_version),
                    f"case-plan-stepwise-start:{plan.id}",
                )
            }
        elif plan.action in {"ACCEPT_STEPWISE_ATTEMPT", "REJECT_STEPWISE_ATTEMPT"}:
            requested = plan.input_snapshot_json.get("requested", {})
            attempt_id = str(requested.get("node_attempt_id") or "")
            expected_version = requested.get("expected_attempt_state_version")
            if (
                not attempt_id
                or not isinstance(expected_version, int)
                or plan.node_attempt_id != attempt_id
            ):
                raise conflict("stepwise review lacks a frozen Attempt reference", plan_id=plan.id)
            if plan.action == "ACCEPT_STEPWISE_ATTEMPT":
                result = {
                    "flow_run": orchestration.accept_attempt(
                        db,
                        attempt_id,
                        AttemptVersionWrite(expected_state_version=expected_version),
                        f"case-plan-accept:{plan.id}",
                    )
                }
            else:
                result = {
                    "attempt": orchestration.reject_attempt(
                        db,
                        attempt_id,
                        RejectWrite(
                            expected_state_version=expected_version,
                            reason=plan.reason,
                            copy_input_bindings=bool(requested.get("copy_input_bindings", True)),
                        ),
                        f"case-plan-reject:{plan.id}",
                    )
                }
        elif plan.action == "CANCEL_STEPWISE_ATTEMPT":
            requested = plan.input_snapshot_json.get("requested", {})
            attempt_id = str(requested.get("node_attempt_id") or "")
            expected_version = requested.get("expected_attempt_state_version")
            if (
                not attempt_id
                or not isinstance(expected_version, int)
                or plan.node_attempt_id != attempt_id
            ):
                raise conflict("stepwise cancel lacks a frozen Attempt reference", plan_id=plan.id)
            result = {
                "attempt": orchestration.cancel_attempt(
                    db,
                    attempt_id,
                    AttemptVersionWrite(expected_state_version=expected_version),
                    f"case-plan-cancel:{plan.id}",
                )
            }
        elif plan.action == "RERUN_STEPWISE_NODE":
            if not stage.current_execution_flow_run_id or not plan.node_run_id:
                raise conflict("Case rerun lacks an execution or node reference", plan_id=plan.id)
            requested = plan.input_snapshot_json.get("requested", {})
            node_key = str(requested.get("flow_node_key") or "")
            if not node_key or requested.get("node_run_id") != plan.node_run_id:
                raise conflict("stepwise rerun lacks a frozen node reference", plan_id=plan.id)
            result = {
                "draft": orchestration.reactivate_stepwise_node_for_rerun(
                    db,
                    stage.current_execution_flow_run_id,
                    node_key,
                    plan.node_run_id,
                )
            }
        elif plan.action == "COPY_CONTINUOUS_EXECUTION":
            source_run_id = stage.current_execution_flow_run_id
            if not source_run_id:
                raise conflict("Case stage has no execution copy", stage_id=stage.id)
            requested = plan.input_snapshot_json.get("requested", {})
            with savepoint(db):
                copied = orchestration.copy_automatic_run_draft(
                    db,
                    source_run_id,
                    AutomaticRunCopyWrite(name=requested.get("copy_name")),
                )
                copied_id = str(copied["id"])
                stage.current_execution_flow_run_id = copied_id
                stage.state = "ACTIVE"
                db.add(CaseFlowRun(case_id=item.id, flow_run_id=copied_id, ownership="EXECUTION"))
                item.row_version += 1
                db.flush()
                result = {
                    "source_execution_flow_run_id": source_run_id,
                    "execution_flow_run_id": copied_id,
                }
        elif plan.action == "COPY_STEPWISE_EXECUTION":
            source_run_id = stage.current_execution_flow_run_id
            source_run = db.get(FlowRun, source_run_id) if source_run_id else None
            if source_run is None or source_run.parent_flow_run_id is None:
                raise conflict("Case stage has no stepwise execution record", stage_id=stage.id)
            requested = plan.input_snapshot_json.get("requested", {})
            with savepoint(db):
                copied = orchestration.copy_nested_stepwise_run_record(
                    db,
                    source_run.parent_flow_run_id,
                    source_run.id,
                    StepwiseRunRecordCopyWrite(name=requested.get("copy_name")),
                )
                copied_id = str(copied["id"])
                stage.current_execution_flow_run_id = copied_id
                stage.state = "ACTIVE"
                db.add(CaseFlowRun(case_id=item.id, flow_run_id=copied_id, ownership="EXECUTION"))
                item.row_version += 1
                db.flush()
                result = {
                    "source_execution_flow_run_id": source_run.id,
                    "execution_flow_run_id": copied_id,
                }
        elif plan.action == "ADVANCE_CASE_STAGE":
            next_stage = db.scalar(
                select(CaseStage)
                .where(CaseStage.case_id == item.id, CaseStage.position > stage.position)
                .order_by(CaseStage.position)
                .limit(1)
            )
            if next_stage is None:
                raise DomainError(
                    "CASE_FINAL_STAGE_REQUIRES_COMPLETION",
                    "这是最后一个阶段，不能推进；请改用 COMPLETE_CASE 并提供正式产物证据",
                    409,
                    {"required_action": "COMPLETE_CASE"},
                )
            stage.state = "COMPLETED"
            next_stage.state = "ACTIVE"
            item.row_version += 1
            result = {
                "completed_stage_key": stage.stage_key,
                "active_stage_key": next_stage.stage_key,
            }
        elif plan.action == "COMPLETE_CASE":
            requested = plan.input_snapshot_json.get("requested", {})
            stage.state = "COMPLETED"
            item.state = "COMPLETED"
            item.row_version += 1
            result = {
                "completed_stage_key": stage.stage_key,
                "evidence_artifact_version_ids": list(
                    requested.get("evidence_artifact_version_ids") or []
                ),
            }
        elif plan.action == "CONCLUDE_CASE":
            # The coordinator may only PROPOSE. Nothing is cancelled or skipped until a human
            # confirms; a rejection resumes the Case exactly as it was.
            _pause_case(item, "CONCLUSION_PROPOSED", plan.reason)
            result = {
                "proposal": plan.reason,
                "case_state": "PAUSED",
                "next": "已提交结束提议并暂停场景，执行与阶段保持不变；由用户决定“确认结束”或"
                "“继续”。被否决时你会收到通知，需重新读取最新状态后继续推进。",
            }
        elif plan.action == "STOP_EXECUTION":
            if not stage.current_execution_flow_run_id:
                raise conflict("Case stage has no execution copy", stage_id=stage.id)
            result = {
                "flow_run": orchestration.cancel_run(
                    db, stage.current_execution_flow_run_id, f"case-plan-stop:{plan.id}"
                )
            }
        else:
            raise illegal("Case control plan action is not yet dispatchable", action=plan.action)
    except Exception as exc:
        # An orchestration command may roll the session back to report a stale version. That also
        # discards a plan row created in the same transaction, so restore it before recording the
        # failure; otherwise the handler itself crashes (ObjectDeletedError) and hides the cause.
        plan = _restore_plan_after_rollback(db, plan, plan_snapshot)
        plan.state = "FAILED"
        plan.error_code = str(getattr(exc, "code", "CASE_CONTROL_PLAN_FAILED"))
        plan.result_json = {"code": plan.error_code}
        if (
            isinstance(exc, DomainError)
            and plan.input_snapshot_json.get("requested", {}).get("expected_case_row_version")
            is not None
        ):
            plan.result_json["validation"] = {
                key: exc.details[key]
                for key in ("field", "fields", "field_key", "field_keys", "node_key", "node_keys")
                if key in exc.details
            }
        if isinstance(exc, DomainError) and exc.details.get("decision_id"):
            plan.result_json = {**plan.result_json, "decision_id": exc.details["decision_id"]}
        plan.executed_at = now()
        write_case_files(db, item)
        finish(db)
        if isinstance(exc, DomainError):
            raise CaseActionFailure(exc.code, exc.message, exc.status, exc.details) from exc
        raise CaseActionFailure(
            plan.error_code or "CASE_CONTROL_PLAN_FAILED",
            "场景控制动作执行失败",
            500,
            {"plan_id": plan.id},
        ) from exc
    plan.state = "SUCCEEDED"
    plan.result_json = result
    plan.error_code = None
    plan.executed_at = now()
    write_case_files(db, item)
    finish(db)
    return _control_plan_dict(plan)


def retry_case_control_plan(db: Session, case_id: str, plan_id: str) -> dict[str, Any]:
    """Create a new auditable attempt for one failed, still-authorized plan."""

    item = _case(db, case_id)
    failed = db.scalar(
        select(CaseControlPlan)
        .where(
            CaseControlPlan.id == plan_id,
            CaseControlPlan.case_id == item.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if failed is None or failed.case_id != item.id:
        raise not_found("case_control_plan", plan_id)
    require_case_action(item, failed.action)
    if failed.state != "FAILED":
        raise conflict("only failed Case control plans can be retried", state=failed.state)
    if failed.action not in {
        "CREATE_EXECUTION_COPY",
        "START_EXECUTION",
        "START_STEPWISE_NODE",
        "STOP_EXECUTION",
        "COPY_CONTINUOUS_EXECUTION",
        "COPY_STEPWISE_EXECUTION",
        "ADVANCE_CASE_STAGE",
        "COMPLETE_CASE",
    }:
        raise illegal("failed plan action is not eligible for human retry", action=failed.action)
    if failed.action == "CREATE_EXECUTION_COPY":
        stage = _stage(db, item, failed.stage_id)
        if stage.state != "ACTIVE" or stage.current_execution_flow_run_id is not None:
            raise conflict("copy retry no longer targets an unstarted active Case stage")
    else:
        stage = _current_stage_execution(
            db, item, _case_linked_run(db, item.id, str(failed.execution_flow_run_id or ""))
        )
    existing_retry = db.scalar(
        select(CaseControlPlan)
        .where(
            CaseControlPlan.case_id == item.id,
            CaseControlPlan.retry_of_plan_id == failed.id,
            CaseControlPlan.state.in_(("PENDING", "VALIDATED", "EXECUTING", "SUCCEEDED")),
        )
        .order_by(CaseControlPlan.created_at.desc(), CaseControlPlan.id.desc())
        .limit(1)
    )
    if existing_retry is not None:
        return _control_plan_dict(existing_retry)
    retry_number = (
        len(
            list(
                db.scalars(
                    select(CaseControlPlan.id).where(CaseControlPlan.retry_of_plan_id == failed.id)
                )
            )
        )
        + 1
    )
    requested = failed.input_snapshot_json.get("requested")
    return _create_case_control_plan(
        db,
        item,
        stage,
        CaseControlPlanWrite(
            stage_id=stage.id,
            action=failed.action,
            idempotency_key=f"retry:{failed.id}:{retry_number}",
            reason=failed.reason,
            node_run_id=failed.node_run_id,
            node_attempt_id=failed.node_attempt_id,
            input_snapshot=requested if isinstance(requested, dict) else {},
        ),
        source_binding_id=failed.source_binding_id,
        retry_of_plan_id=failed.id,
    )


def advance_case_stepwise_execution(db: Session, flow_run_id: str) -> None:
    """Keep accepted Case outputs editable; the coordinator starts successors explicitly."""

    # Formal acceptance already creates and port-binds downstream drafts. Starting
    # them here would consume the coordinator's review/revision window and turn a
    # durable execution fact into a business decision. CASE coordinators must read
    # the fresh draft and submit START_STEPWISE_NODE themselves.
    return None


def rerun_case_stage(db: Session, case_id: str, stage_id: str) -> dict[str, Any]:
    """Detach a finished execution so the stage can launch a fresh copy of its template.

    The previous FlowRun, its CaseFlowRun link, sessions and Artifacts stay untouched; only the
    stage pointer moves. A completed Case or a still-running execution cannot be rerun.
    """

    item = _case(db, case_id, lock=True)
    if item.state == "ARCHIVED":
        raise illegal("archived Case cannot rerun a stage", state=item.state)
    if item.state == "PAUSED":
        require_case_action(item, "CREATE_EXECUTION_COPY")
    stage = _stage(db, item, stage_id)
    if not stage.current_execution_flow_run_id:
        raise conflict("Case stage has no execution to rerun", stage_id=stage.id)
    if not stage.flow_run_id:
        raise conflict("Case stage has no configured FlowRun template", stage_id=stage.id)
    run = db.get(FlowRun, stage.current_execution_flow_run_id)
    if run is not None and run.state not in {"COMPLETED", "FAILED", "CANCELLED"}:
        raise DomainError(
            "CASE_STAGE_EXECUTION_RUNNING",
            "当前执行仍未结束，请先停止后再重新运行",
            409,
            {"stage_id": stage.id, "flow_run_id": run.id, "state": run.state},
        )
    if _case_has_unresolved_control_plan(db, item.id):
        raise DomainError("CASE_CONTROL_PLAN_UNRESOLVED", "仍有未完成的受控动作，请稍后再试", 409)
    later = [
        other
        for other in db.scalars(select(CaseStage).where(CaseStage.case_id == item.id))
        if other.position > stage.position and other.current_execution_flow_run_id
    ]
    if later:
        raise conflict("后续阶段已经开始执行，不能重新运行前面的阶段", stage_id=stage.id)
    db.execute(
        CaseStage.__table__.update()
        .where(
            CaseStage.case_id == item.id,
            CaseStage.id != stage.id,
            CaseStage.state.in_(("ACTIVE", "REVIEW_PENDING")),
        )
        .values(state="PENDING")
    )
    stage.state = "ACTIVE"
    stage.current_execution_flow_run_id = None
    if item.state == "COMPLETED":
        item.state = "ACTIVE"
    item.row_version += 1
    write_case_files(db, item)
    finish(db)
    return _case_dict(db, item)


def start_case_stage_execution(
    db: Session,
    case_id: str,
    stage_id: str,
    payload: CaseStageExecutionStartWrite,
    *,
    retry_plan_id: str | None = None,
) -> dict[str, Any]:
    """Start once; retries preserve failed decisions and cannot duplicate partial starts."""

    item = _case(db, case_id)
    require_case_action(item, "START_EXECUTION")
    stage = _stage(db, item, stage_id)
    if stage.state != "ACTIVE":
        raise conflict("only the active Case stage can start", state=stage.state)
    if not stage.current_execution_flow_run_id:
        raise conflict("Case stage has no execution copy", stage_id=stage.id)
    run = _case_linked_run(db, item.id, stage.current_execution_flow_run_id)
    # Match the orchestration lock so different retry requests cannot launch the
    # same stage concurrently with different command identities.
    db.refresh(run, with_for_update=True)
    db.refresh(item)
    db.refresh(stage)
    require_case_action(item, "START_EXECUTION")
    if stage.state != "ACTIVE" or stage.current_execution_flow_run_id != run.id:
        raise conflict("Case stage changed while waiting to start")
    proposal_key = f"stage-start:{stage.id}:{run.id}"
    previous = db.scalar(
        select(CaseDecisionProposal)
        .where(
            CaseDecisionProposal.case_id == item.id,
            CaseDecisionProposal.flow_run_id == run.id,
            CaseDecisionProposal.action == "START_STAGE_EXECUTION",
        )
        .order_by(CaseDecisionProposal.created_at.desc(), CaseDecisionProposal.id.desc())
        .limit(1)
    )
    retry_of_proposal_id: str | None = None
    if retry_plan_id:
        retry = db.get(CaseControlPlan, retry_plan_id)
        if retry is None or retry.case_id != item.id:
            raise not_found("case_control_plan", retry_plan_id)
        failed = db.get(CaseControlPlan, retry.retry_of_plan_id) if retry.retry_of_plan_id else None
        if (
            failed is None
            or any(
                plan.case_id != item.id
                or plan.stage_id != stage.id
                or plan.execution_flow_run_id != run.id
                or plan.action != "START_EXECUTION"
                for plan in (retry, failed)
            )
            or failed.state != "FAILED"
        ):
            raise conflict("stage start retry no longer matches its failed plan")
        proposal_key = f"stage-start:retry:{retry.id}"
        repeated = db.scalar(
            select(CaseDecisionProposal).where(
                CaseDecisionProposal.case_id == item.id,
                CaseDecisionProposal.proposal_key == proposal_key,
            )
        )
        if repeated is not None:
            return _stage_start_result(repeated)
        previous_id = failed.result_json.get("decision_id")
        if isinstance(previous_id, str):
            previous = _proposal(db, item.id, previous_id)
            if previous.flow_run_id != run.id or previous.action != "START_STAGE_EXECUTION":
                raise conflict("failed plan references another stage start")
        if previous is not None:
            if previous.state != "FAILED":
                return _stage_start_result(previous)
            retry_of_proposal_id = previous.id
        # An earlier request may have committed before its response failed. Do not
        # use a fresh start key against an existing attempt/frozen automatic plan.
        started = db.scalar(select(NodeRun.id).where(NodeRun.flow_run_id == run.id).limit(1))
        if started or (stage.execution_mode == "CONTINUOUS" and run.state != "DRAFT"):
            raise DomainError(
                "CASE_START_RECONCILIATION_REQUIRED",
                "当前执行已有启动事实，请先核对原执行，不能重复启动",
                409,
                {"flow_run_id": run.id, "decision_id": retry_of_proposal_id},
            )
    elif previous is not None:
        return _stage_start_result(previous)
    proposal = CaseDecisionProposal(
        case_id=item.id,
        flow_run_id=run.id,
        proposal_key=proposal_key,
        action="START_STAGE_EXECUTION",
        reason=payload.reason.strip(),
        payload_json={
            "stage_id": stage.id,
            "execution_mode": stage.execution_mode,
            **({"retry_of_proposal_id": retry_of_proposal_id} if retry_of_proposal_id else {}),
        },
    )
    db.add(proposal)
    db.flush()
    return _execute_case_stage_start(db, item, stage, run, proposal)


def _execute_case_stage_start(
    db: Session,
    item: Case,
    stage: CaseStage,
    run: FlowRun,
    proposal: CaseDecisionProposal,
) -> dict[str, Any]:
    try:
        if stage.execution_mode == "STEPWISE":
            template = orchestration.validate_stepwise_record_template(db, run.id)
            start_node_key = str(template["start_node_key"])
            draft = dict(
                (run.automation_plan_json or {}).get("node_drafts", {}).get(start_node_key) or {}
            )
            result: dict[str, Any] = {
                "attempt": orchestration.start_stepwise_node_draft(
                    db,
                    run.id,
                    start_node_key,
                    StepwiseNodeDraftStartWrite(
                        expected_row_version=int(draft.get("row_version") or 1)
                    ),
                    f"case-stage-start:{proposal.id}",
                )
            }
        else:
            result = {
                "flow_run": orchestration.start_automatic_run(
                    db,
                    run.id,
                    AutomaticRunStartWrite(expected_row_version=run.row_version),
                    f"case-stage-start:{proposal.id}",
                )
            }
    except Exception as exc:
        proposal.state = "FAILED"
        proposal.result_json = {"code": getattr(exc, "code", "CASE_STAGE_START_FAILED")}
        proposal.executed_at = now()
        finish(db)
        if isinstance(exc, DomainError):
            raise CaseActionFailure(
                exc.code,
                exc.message,
                exc.status,
                {**exc.details, "decision_id": proposal.id},
            ) from exc
        raise CaseActionFailure(
            "CASE_STAGE_START_FAILED", "阶段启动失败", 500, {"decision_id": proposal.id}
        ) from exc
    proposal.state = "EXECUTED"
    proposal.result_json = result
    proposal.executed_at = now()
    item.row_version += 1
    write_case_files(db, item)
    finish(db)
    return _proposal_dict(proposal)


def create_case_decision_proposal(
    db: Session, case_id: str, payload: CaseDecisionProposalWrite
) -> dict[str, Any]:
    item = _case(db, case_id)
    require_case_action(item, payload.action)
    existing = db.scalar(
        select(CaseDecisionProposal).where(
            CaseDecisionProposal.case_id == item.id,
            CaseDecisionProposal.proposal_key == payload.proposal_key,
        )
    )
    if existing is not None:
        return _proposal_dict(existing)
    run = _case_linked_run(db, item.id, payload.flow_run_id)
    _current_stage_execution(db, item, run)
    if payload.source_task_id:
        task = db.get(CaseAgentTask, payload.source_task_id)
        if task is None or task.case_id != item.id:
            raise not_found("case_agent_task", payload.source_task_id)
    node_run = None
    if payload.node_run_id:
        node_run = db.get(NodeRun, payload.node_run_id)
        if node_run is None or node_run.flow_run_id != run.id:
            raise not_found("node_run", payload.node_run_id)
    manual_actions = {"CONTINUE_STEPWISE", "RERUN_STEPWISE_NODE"}
    if payload.action in manual_actions and run.run_mode != "MANUAL":
        raise illegal("decision is only available for stepwise FlowRuns", state=run.state)
    if payload.action == "COPY_AUTOMATIC_RUN" and run.run_mode != "AUTOMATIC":
        raise illegal("copy decision is only available for continuous FlowRuns", state=run.state)
    if payload.action in {"CONTINUE_STEPWISE", "RERUN_STEPWISE_NODE"} and node_run is None:
        raise conflict("decision requires a node run", action=payload.action)
    proposal = CaseDecisionProposal(
        case_id=item.id,
        flow_run_id=run.id,
        node_run_id=node_run.id if node_run else None,
        node_attempt_id=payload.node_attempt_id,
        proposal_key=payload.proposal_key,
        source_task_id=payload.source_task_id,
        action=payload.action,
        reason=payload.reason.strip(),
        payload_json=payload.payload,
    )
    db.add(proposal)
    finish(db)
    return execute_case_decision_proposal(db, item.id, proposal.id)


def execute_case_decision_proposal(db: Session, case_id: str, proposal_id: str) -> dict[str, Any]:
    item = _case(db, case_id)
    proposal = _proposal(db, item.id, proposal_id)
    require_case_action(item, proposal.action)
    if proposal.state != "PROPOSED":
        raise illegal("Case decision has already executed", state=proposal.state)
    run = _case_linked_run(db, proposal.case_id, proposal.flow_run_id)
    _current_stage_execution(db, item, run)
    try:
        if proposal.action == "CONTINUE_STEPWISE":
            if proposal.node_attempt_id is None:
                raise conflict("continue decision has no node attempt")
            attempt = db.get(NodeAttempt, proposal.node_attempt_id)
            if attempt is None or (
                proposal.node_run_id is not None and attempt.node_run_id != proposal.node_run_id
            ):
                raise not_found("node_attempt", proposal.node_attempt_id)
            start_payload = AttemptStartWrite.model_validate(proposal.payload_json or {})
            result: dict[str, Any] = {
                "attempt": orchestration.confirm_start(
                    db,
                    attempt.id,
                    start_payload,
                    f"case-continue:{proposal.id}",
                )
            }
        elif proposal.action == "STOP_FLOW_RUN":
            result = {"flow_run": orchestration.cancel_run(db, run.id, f"case-stop:{proposal.id}")}
        elif proposal.action == "RERUN_STEPWISE_NODE":
            if proposal.node_run_id is None:
                raise conflict("rerun decision has no node run")
            copy_payload = NodeRunCopyWrite.model_validate(proposal.payload_json or {})
            result = {
                "node_run": orchestration.copy_node_run(
                    db, run.id, proposal.node_run_id, copy_payload
                )
            }
        elif proposal.action == "COPY_AUTOMATIC_RUN":
            copy_payload = AutomaticRunCopyWrite.model_validate(proposal.payload_json or {})
            copied = orchestration.copy_automatic_run_draft(db, run.id, copy_payload)
            if (
                db.scalar(
                    select(CaseFlowRun.id).where(
                        CaseFlowRun.case_id == proposal.case_id,
                        CaseFlowRun.flow_run_id == copied["id"],
                    )
                )
                is None
            ):
                db.add(
                    CaseFlowRun(
                        case_id=proposal.case_id, flow_run_id=copied["id"], ownership="EXECUTION"
                    )
                )
            result = {"flow_run": copied}
        else:
            raise illegal("Case decision action is not dispatchable", action=proposal.action)
    except Exception as exc:
        proposal.state = "FAILED"
        proposal.result_json = {"code": getattr(exc, "code", "CASE_DECISION_EXECUTION_FAILED")}
        proposal.executed_at = now()
        finish(db)
        if isinstance(exc, DomainError):
            raise CaseActionFailure(exc.code, exc.message, exc.status, exc.details) from exc
        raise CaseActionFailure(
            "CASE_DECISION_EXECUTION_FAILED",
            "场景决策执行失败",
            500,
            {"decision_id": proposal.id},
        ) from exc
    proposal.state = "EXECUTED"
    proposal.result_json = result
    proposal.executed_at = now()
    finish(db)
    return _proposal_dict(proposal)


def request_case_start(
    db: Session, case_id: str, payload: CaseStartWrite, idempotency_key: str
) -> dict[str, Any]:
    """Raise the one start event for a Case; the coordinator Agent decides everything else.

    The platform neither copies nor launches a stage. A replayed key returns the same Case.
    """

    from flowweave.modules.cases.application.coordination import reserve_control_round
    from flowweave.modules.cases.application.feedback import record_case_change

    if not idempotency_key.strip() or len(idempotency_key) > 120:
        raise DomainError("CASE_START_KEY_INVALID", "启动请求标识长度应为 1–120", 422)
    item = _case(db, case_id, lock=True)
    if item.row_version != payload.expected_row_version:
        raise conflict(
            "case was modified", expected=payload.expected_row_version, actual=item.row_version
        )
    require_case_action(item, "START_AGENT")
    saved = item.session_config_json or {}
    if not saved.get("model_provider_id") or not saved.get("model_name"):
        raise DomainError("CASE_AGENT_CONFIG_REQUIRED", "请先保存 Agent 配置", 409)
    stages = list(
        db.scalars(
            select(CaseStage)
            .where(CaseStage.case_id == item.id)
            .order_by(CaseStage.position, CaseStage.id)
        )
    )
    validate_case_start_path(db, stages)
    has_session = bool(item.control_conversation_binding_id)
    if payload.session == "NEW" or not has_session:
        # A fresh round freezes the current Case snapshot, including this start request, in its
        # first message, so it is itself the start event.
        return reserve_control_round(
            db, case_id, CaseControlConversationWrite.model_validate(saved), idempotency_key
        )
    recorded = record_case_change(
        db, item, "CASE_START_REQUESTED", request_key=f"{idempotency_key}:{payload.note[:40]}"
    )
    if not recorded:
        raise DomainError("CASE_AGENT_NOT_READY", "协调会话尚未就绪，请稍后再试", 409)
    item.row_version += 1
    finish(db)
    return _case_dict(db, item)


def _validate_stepwise_template_structure(db: Session, run_id: str) -> dict[str, Any]:
    """A stage template only has to be a valid stepwise record with a resolvable start node.

    Node drafts are intentionally not required: the coordinator Agent configures them on the
    execution copy from the Case materials before it starts anything.
    """

    readiness = orchestration.stepwise_record_template_readiness(db, run_id)
    return {
        "start_node_key": readiness["start_node_key"],
        "reachable_node_keys": readiness["reachable_node_keys"],
    }


def validate_case_start_path(db: Session, stages: list[CaseStage]) -> None:
    if not stages or any(not stage.flow_run_id for stage in stages):
        raise DomainError("CASE_PATH_INCOMPLETE", "请先配置完整的 Case 路径", 409)
    for stage in stages:
        template = db.get(FlowRun, stage.flow_run_id)
        if template is None:
            raise DomainError("CASE_TEMPLATE_UNAVAILABLE", "流程模板已不可用，请重新配置路径", 409)
        if stage.execution_mode == "STEPWISE":
            if template.run_mode != "MANUAL" or not template.parent_flow_run_id:
                raise DomainError("CASE_TEMPLATE_UNAVAILABLE", "逐步流程模板不可用", 409)
            _validate_stepwise_template_structure(db, template.id)
        else:
            plan = template.automation_plan_json or {}
            if (
                template.run_mode != "AUTOMATIC"
                or not plan.get("start_node_key")
                or not plan.get("readiness", {}).get("ready")
            ):
                raise DomainError("CASE_TEMPLATE_UNAVAILABLE", "连续流程模板配置不完整", 409)


def create_case_control_conversation(
    db: Session,
    case_id: str,
    payload: CaseControlConversationWrite,
    idempotency_key: str,
) -> dict[str, Any]:
    from flowweave.modules.cases.application.coordination import reserve_control_round

    return reserve_control_round(db, case_id, payload, idempotency_key)
