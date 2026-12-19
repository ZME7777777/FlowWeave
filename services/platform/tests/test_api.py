import base64
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from flowweave.modules.agent_sessions.public import AgentConversationMessageAttachment
from flowweave.modules.agent_workspaces.public import (
    AgentWorkDirectory,
    AgentWorkDirectoryPath,
    AgentWorkDirectoryVersion,
)
from flowweave.modules.orchestration.application import service as orchestration_service
from flowweave.modules.sandboxes.infrastructure.docker import DockerSandboxProvider
from flowweave.runtime.base import RuntimeEvent, RuntimeEventBatch
from flowweave.runtime.dependencies import runtime_context
from flowweave.runtime.mock import MockRuntime
from flowweave.runtime.protocol_profiles import DEFAULT_FLOW_RUN_PROTOCOL_PROFILE
from flowweave.shared.artifact_store import artifact_store_context
from flowweave.shared.errors import DomainError
from flowweave.shared.models import (
    AgentConversationBinding,
    AgentConversationCapability,
    AgentConversationCommand,
    ArtifactVersion,
    AttemptInputBinding,
    BackgroundTask,
    EnvironmentVersion,
    FlowDefinition,
    FlowEdge,
    FlowRun,
    FlowRunRuntime,
    FlowRunRuntimeAllocation,
    GateEvaluation,
    HumanAction,
    ManagedSandbox,
    NodeAsset,
    NodeAttempt,
    NodeRun,
    RunEvent,
    RunSnapshot,
    RuntimeConfirmationApproval,
    RuntimeGeneration,
    TaskState,
    TerminalEnvironment,
)
from flowweave.shared.settings import settings_context


def asset_payload(name="方案生成", skill=None):
    del skill
    return {
        "name": name,
        "description": "产品驱动节点",
        "inputs": [
            {
                "field_key": "prd",
                "display_name": "需求",
                "data_type": "URL",
                "template_url": "https://example.feishu.cn/docx/prd-template",
            }
        ],
        "outputs": [
            {
                "field_key": "design",
                "display_name": "方案",
                "data_type": "URL",
                "template_url": "https://example.feishu.cn/docx/design-template",
            }
        ],
        "executor": {
            "startup_prompt": "读取输入并生成方案",
            "context_prompt": "保留证据",
        },
    }


def create_asset(client, skill, name="方案生成"):
    response = client.post("/api/v1/node-assets", json=asset_payload(name, skill))
    assert response.status_code == 201, response.text
    return response.json()


def test_case_control_plane_creates_stages_and_changes_stage_state(client):
    created = client.post(
        "/api/v1/cases",
        json={
            "name": "客户迁移事项",
            "objective": "协调迁移准备与复盘。",
            "stages": [
                {"stage_key": "discover", "name": "发现", "objective": "确认现状"},
                {"stage_key": "execute", "name": "执行", "objective": "完成迁移"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["state"] == "ACTIVE"
    assert [stage["state"] for stage in item["stages"]] == ["ACTIVE", "PENDING"]
    assert item["tasks"] == []

    listed = client.get("/api/v1/cases")
    assert listed.status_code == 200, listed.text
    assert [case["id"] for case in listed.json()] == [item["id"]]

    updated = client.put(
        f"/api/v1/cases/{item['id']}/stages/{item['stages'][1]['id']}/state",
        json={"expected_case_row_version": item["row_version"], "state": "ACTIVE"},
    )
    assert updated.status_code == 200, updated.text
    assert [stage["state"] for stage in updated.json()["stages"]] == ["PENDING", "ACTIVE"]

    stale = client.put(
        f"/api/v1/cases/{item['id']}/stages/{item['stages'][0]['id']}/state",
        json={"expected_case_row_version": item["row_version"], "state": "COMPLETED"},
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"


def test_case_delete_removes_control_plane_but_preserves_linked_flow_run(client, skill_capability):
    asset = create_asset(client, skill_capability, "事项删除节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert run.status_code == 201, run.text
    case = client.post("/api/v1/cases", json={"name": "待删除事项"})
    assert case.status_code == 201, case.text
    attached = client.post(
        f"/api/v1/cases/{case.json()['id']}/flow-runs",
        json={"flow_run_id": run.json()["id"]},
    )
    assert attached.status_code == 200, attached.text

    deleted = client.delete(f"/api/v1/cases/{case.json()['id']}")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/v1/cases/{case.json()['id']}").status_code == 404
    preserved = client.get(f"/api/v1/flow-runs/{run.json()['id']}")
    assert preserved.status_code == 200, preserved.text


def test_case_delete_removes_owned_execution_copy_but_keeps_template(
    client, skill_capability, db_session_factory, monkeypatch
):
    from flowweave.modules.cases.infrastructure.models import CaseFlowRun, CaseStage
    from flowweave.modules.sandboxes.infrastructure.docker import DockerSandboxProvider

    # Physical Runtime cleanup is the provider's concern; this test covers record ownership.
    monkeypatch.setattr(
        DockerSandboxProvider, "delete_flow_run_runtime_network", lambda self, run_id: None
    )

    asset = create_asset(client, skill_capability, "事项执行删除节点")
    flow = create_flow(client, asset["id"])
    template = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    execution = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    observed = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    for response in (template, execution, observed):
        assert response.status_code == 201, response.text
    case = client.post(
        "/api/v1/cases",
        json={"name": "执行副本删除", "stages": [{"stage_key": "run", "name": "执行"}]},
    )
    assert case.status_code == 201, case.text
    case_id = case.json()["id"]
    attached = client.post(
        f"/api/v1/cases/{case_id}/flow-runs", json={"flow_run_id": observed.json()["id"]}
    )
    assert attached.status_code == 200, attached.text
    with db_session_factory() as db:
        stage = db.get(CaseStage, case.json()["stages"][0]["id"])
        assert stage is not None
        stage.flow_run_id = template.json()["id"]
        stage.current_execution_flow_run_id = execution.json()["id"]
        for run_id in (template.json()["id"], execution.json()["id"]):
            db.get(FlowRun, run_id).state = "COMPLETED"
        db.add(
            CaseFlowRun(
                owner_user_id=stage.owner_user_id,
                case_id=case_id,
                flow_run_id=execution.json()["id"],
                ownership="EXECUTION",
            )
        )
        db.commit()

    deleted = client.delete(f"/api/v1/cases/{case_id}")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/v1/flow-runs/{execution.json()['id']}").status_code == 404
    assert client.get(f"/api/v1/flow-runs/{template.json()['id']}").status_code == 200
    assert client.get(f"/api/v1/flow-runs/{observed.json()['id']}").status_code == 200


def test_case_delete_rejects_active_execution(client, skill_capability, db_session_factory):
    from flowweave.modules.cases.infrastructure.models import CaseStage

    asset = create_asset(client, skill_capability, "事项执行保护节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert run.status_code == 201, run.text
    case = client.post(
        "/api/v1/cases",
        json={"name": "执行中事项", "stages": [{"stage_key": "run", "name": "执行"}]},
    )
    assert case.status_code == 201, case.text
    stage = case.json()["stages"][0]
    with db_session_factory() as db:
        current_stage = db.get(CaseStage, stage["id"])
        assert current_stage is not None
        current_stage.current_execution_flow_run_id = run.json()["id"]
        execution = db.get(FlowRun, run.json()["id"])
        assert execution is not None
        execution.state = "ACTIVE"
        db.commit()

    rejected = client.delete(f"/api/v1/cases/{case.json()['id']}")
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "CASE_EXECUTION_RUNNING"


def test_case_delete_removes_active_execution_after_runtime_is_paused(
    client, skill_capability, db_session_factory, monkeypatch
):
    from flowweave.modules.cases.infrastructure.models import CaseFlowRun, CaseStage
    from flowweave.modules.sandboxes.infrastructure.docker import DockerSandboxProvider

    monkeypatch.setattr(
        DockerSandboxProvider, "delete_flow_run_runtime_network", lambda self, run_id: None
    )
    asset = create_asset(client, skill_capability, "暂停后删除事项节点")
    flow = create_flow(client, asset["id"])
    execution = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert execution.status_code == 201, execution.text
    case = client.post(
        "/api/v1/cases",
        json={"name": "暂停后删除事项", "stages": [{"stage_key": "run", "name": "执行"}]},
    )
    assert case.status_code == 201, case.text
    with db_session_factory() as db:
        from flowweave.shared.models import FlowRun, FlowRunRuntime

        stage = db.get(CaseStage, case.json()["stages"][0]["id"])
        run = db.get(FlowRun, execution.json()["id"])
        runtime = db.scalar(
            select(FlowRunRuntime).where(FlowRunRuntime.flow_run_id == execution.json()["id"])
        )
        assert stage is not None and run is not None and runtime is not None
        stage.current_execution_flow_run_id = run.id
        run.state = "ACTIVE"
        runtime.status = "STOPPED"
        db.add(
            CaseFlowRun(
                owner_user_id=stage.owner_user_id,
                case_id=case.json()["id"],
                flow_run_id=run.id,
                ownership="EXECUTION",
            )
        )
        db.commit()

    deleted = client.delete(f"/api/v1/cases/{case.json()['id']}")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/v1/flow-runs/{execution.json()['id']}").status_code == 404


def test_case_delete_requests_stop_for_active_owned_execution_then_deletes_after_fence(
    client, skill_capability, db_session_factory, monkeypatch
):
    from flowweave.modules.cases.infrastructure.models import CaseFlowRun, CaseStage
    from flowweave.modules.sandboxes.infrastructure.docker import DockerSandboxProvider

    monkeypatch.setattr(
        DockerSandboxProvider, "delete_flow_run_runtime_network", lambda self, run_id: None
    )
    asset = create_asset(client, skill_capability, "删除时自动停止节点")
    flow = create_flow(client, asset["id"])
    execution = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert execution.status_code == 201, execution.text
    case = client.post(
        "/api/v1/cases",
        json={"name": "删除时自动停止", "stages": [{"stage_key": "run", "name": "执行"}]},
    )
    assert case.status_code == 201, case.text
    run_id = execution.json()["id"]
    case_id = case.json()["id"]
    with db_session_factory() as db:
        from flowweave.shared.models import FlowRun, FlowRunRuntime

        stage = db.get(CaseStage, case.json()["stages"][0]["id"])
        run = db.get(FlowRun, run_id)
        runtime = db.scalar(select(FlowRunRuntime).where(FlowRunRuntime.flow_run_id == run_id))
        assert stage is not None and run is not None and runtime is not None
        stage.current_execution_flow_run_id = run.id
        run.state = "ACTIVE"
        runtime.status = "ACTIVE"
        db.add(
            CaseFlowRun(
                owner_user_id=stage.owner_user_id,
                case_id=case_id,
                flow_run_id=run.id,
                ownership="EXECUTION",
            )
        )
        db.commit()

    stopping = client.delete(f"/api/v1/cases/{case_id}")
    assert stopping.status_code == 200, stopping.text
    assert stopping.json() == {"deleted": False, "stopping": True}
    assert client.get(f"/api/v1/cases/{case_id}").status_code == 200
    assert client.get(f"/api/v1/flow-runs/{run_id}").json()["state"] == "CANCELLED"

    with db_session_factory() as db:
        from flowweave.shared.models import BackgroundTask

        stop_task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.task_type == "STOP_FLOW_RUN_RUNTIMES",
                BackgroundTask.aggregate_id == run_id,
            )
        )
        assert stop_task is not None
        runtime = db.scalar(select(FlowRunRuntime).where(FlowRunRuntime.flow_run_id == run_id))
        assert runtime is not None
        runtime.status = "STOPPED"
        db.commit()

    deleted = client.delete(f"/api/v1/cases/{case_id}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"deleted": True, "stopping": False}
    assert client.get(f"/api/v1/cases/{case_id}").status_code == 404
    assert client.get(f"/api/v1/flow-runs/{run_id}").status_code == 404


def test_case_attaches_top_level_flow_run_and_projects_idempotently(client, skill_capability):
    asset = create_asset(client, skill_capability, "事项观察节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert run.status_code == 201, run.text
    case = client.post("/api/v1/cases", json={"name": "事项观察"})
    assert case.status_code == 201, case.text

    attached = client.post(
        f"/api/v1/cases/{case.json()['id']}/flow-runs",
        json={"flow_run_id": run.json()["id"]},
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["flow_run_ids"] == [run.json()["id"]]
    assert attached.json()["tasks"] == []

    replayed = client.post(f"/api/v1/cases/{case.json()['id']}/observation-projection")
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["flow_run_ids"] == [run.json()["id"]]
    assert replayed.json()["tasks"] == []


def test_case_stage_rejects_top_level_stepwise_run_as_template(client, skill_capability):
    asset = create_asset(client, skill_capability, "阶段流程节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert run.status_code == 201, run.text
    case = client.post(
        "/api/v1/cases",
        json={
            "name": "阶段路径事项",
            "stages": [{"stage_key": "discover", "name": "梳理"}],
        },
    )
    assert case.status_code == 201, case.text
    stage = case.json()["stages"][0]

    bound = client.put(
        f"/api/v1/cases/{case.json()['id']}/stages/{stage['id']}/flow-run",
        json={"flow_run_id": run.json()["id"], "execution_mode": "STEPWISE"},
    )
    assert bound.status_code == 409, bound.text
    assert bound.json()["error"]["code"] == "VERSION_CONFLICT"


def test_stepwise_template_readiness_reports_every_reachable_node(client, skill_capability):
    asset = create_asset(client, skill_capability, "逐步模板诊断节点")
    flow = create_flow(client, asset["id"])
    parent = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert parent.status_code == 201, parent.text
    record = client.post(
        f"/api/v1/flow-runs/{parent.json()['id']}/stepwise-runs",
        json={"start_node_key": flow["nodes"][0]["instance_key"]},
    )
    assert record.status_code == 201, record.text

    readiness = client.get(f"/api/v1/flow-runs/{record.json()['id']}/stepwise-template-readiness")
    assert readiness.status_code == 200, readiness.text
    result = readiness.json()
    assert result["ready"] is False
    assert result["missing_node_keys"] == [node["instance_key"] for node in flow["nodes"]]
    assert [node["node_key"] for node in result["nodes"]] == [
        node["instance_key"] for node in flow["nodes"]
    ]
    assert all(node["status"] == "MISSING_DRAFT" for node in result["nodes"])


def test_case_stage_launch_copies_configured_continuous_template(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, "连续模板节点")
    flow = create_flow(client, asset["id"])
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "Case 连续模板模型",
            "base_url": "https://models.example.test/v1",
            "api_key": "case-template-secret",
            "models": [{"model_name": "case-template", "enabled": True, "is_default": True}],
        },
    )
    assert provider.status_code == 201, provider.text
    preset = {"model_provider_id": provider.json()["id"], "model_name": "case-template"}
    template = client.post(
        f"/api/v1/flows/{flow['id']}/automatic-runs",
        json={
            "environment_version_id": client.environment_version_id,
            "start_node_key": flow["nodes"][0]["instance_key"],
            "node_plans": {
                flow["nodes"][0]["instance_key"]: {
                    "startup_prompt": "执行连续模板首节点",
                    "agent_preset": preset,
                    "input_urls": {"prd": "https://example.test/case-input"},
                },
                flow["nodes"][1]["instance_key"]: {
                    "startup_prompt": "执行连续模板复核节点",
                    "agent_preset": preset,
                },
            },
        },
    )
    assert template.status_code == 201, template.text
    case = client.post(
        "/api/v1/cases",
        json={"name": "连续模板事项", "stages": [{"stage_key": "run", "name": "执行"}]},
    )
    assert case.status_code == 201, case.text
    stage = case.json()["stages"][0]
    bound = client.put(
        f"/api/v1/cases/{case.json()['id']}/stages/{stage['id']}/flow-run",
        json={"flow_run_id": template.json()["id"], "execution_mode": "CONTINUOUS"},
    )
    assert bound.status_code == 200, bound.text

    case_id = case.json()["id"]
    # The platform exposes no direct launch/start endpoint: the coordinator Agent drives both
    # through control plans, which call these same service functions.
    for removed in ("launch", "execution/start"):
        gone = client.post(f"/api/v1/cases/{case_id}/stages/{stage['id']}/{removed}", json={})
        assert gone.status_code in {404, 405}, gone.text
    from flowweave.modules.cases.application import service as case_service
    from flowweave.modules.users.application.security import tenant_user
    from flowweave.shared.schemas import CaseStageLaunchWrite

    owner = client.get("/api/v1/auth/me").json()["id"]
    with tenant_user(owner), db_session_factory() as db:
        launched_body = case_service.launch_case_stage(
            db, case_id, stage["id"], CaseStageLaunchWrite()
        )
    launched_stage = launched_body["stages"][0]
    execution = client.get(f"/api/v1/flow-runs/{launched_stage['current_execution_flow_run_id']}")
    assert execution.status_code == 200, execution.text
    execution_plan = execution.json()["automation_plan"]
    template_plan = template.json()["automation_plan"]
    assert execution.json()["state"] == "DRAFT"
    assert execution_plan["start_node_key"] == template_plan["start_node_key"]
    assert set(execution_plan["node_plans"]) == set(template_plan["node_plans"])
    first_node_key = flow["nodes"][0]["instance_key"]
    # URL inputs remain declarative until the execution starts; copying a
    # template must preserve them without manufacturing artifact records.
    assert execution_plan["node_plans"][first_node_key]["input_urls"] == {
        "prd": "https://example.test/case-input"
    }
    assert execution_plan["node_plans"][first_node_key]["artifact_ids"] == {}

    from flowweave.shared.schemas import CaseStageExecutionStartWrite

    with tenant_user(owner), db_session_factory() as db:
        started = case_service.start_case_stage_execution(
            db, case_id, stage["id"], CaseStageExecutionStartWrite(reason="开始事项连续执行。")
        )
    assert started["action"] == "START_STAGE_EXECUTION"
    assert started["state"] == "EXECUTED"
    assert started["result"]["flow_run"]["id"] == launched_stage["current_execution_flow_run_id"]
    assert started["result"]["flow_run"]["state"] == "ACTIVE"
    case_detail = client.get(f"/api/v1/cases/{case.json()['id']}")
    assert case_detail.status_code == 200, case_detail.text
    summary = case_detail.json()["stages"][0]["execution"]
    assert summary["flow_run_id"] == launched_stage["current_execution_flow_run_id"]
    assert summary["parent_flow_run_id"] == template.json()["parent_flow_run_id"]
    assert summary["run_mode"] == "AUTOMATIC"
    assert summary["state"] == "ACTIVE"
    assert summary["progress"]["accepted"] == 0
    assert [node["node_key"] for node in summary["nodes"]] == [
        node["instance_key"] for node in flow["nodes"]
    ]
    assert all(node["state"] == "PENDING" for node in summary["nodes"])


def test_node_asset_can_be_saved_without_skill(client):
    response = client.post("/api/v1/node-assets", json=asset_payload("无 Skill 节点"))
    assert response.status_code == 201, response.text
    assert response.json()["executor"] == {
        "startup_prompt": "读取输入并生成方案",
        "context_prompt": "保留证据",
        "context_capability_ids": [],
    }
    assert "capabilities" not in response.json()


def test_stepwise_rerun_edit_rejects_final_node(client, skill_capability):
    asset = create_asset(client, skill_capability, "重跑边界节点")
    flow = create_flow(client, asset["id"])
    parent = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert parent.status_code == 201, parent.text
    record = client.post(
        f"/api/v1/flow-runs/{parent.json()['id']}/stepwise-runs",
        json={"start_node_key": flow["nodes"][0]["instance_key"]},
    )
    assert record.status_code == 201, record.text
    activated = client.post(
        f"/api/v1/flow-runs/{record.json()['id']}/nodes/{flow['nodes'][0]['instance_key']}/runs",
        json={"startup_mode": "CHAT"},
    )
    assert activated.status_code == 201, activated.text

    rejected = client.post(
        f"/api/v1/flow-runs/{record.json()['id']}/stepwise-node-drafts/{flow['nodes'][0]['instance_key']}/rerun-edit",
        json={"node_run_id": activated.json()["id"]},
    )
    assert rejected.status_code == 409, rejected.text


def test_case_rejects_stopping_a_linked_template(client, skill_capability):
    asset = create_asset(client, skill_capability, "事项自动停止节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert run.status_code == 201, run.text
    case = client.post("/api/v1/cases", json={"name": "自主纠偏事项"})
    assert case.status_code == 201, case.text
    attached = client.post(
        f"/api/v1/cases/{case.json()['id']}/flow-runs",
        json={"flow_run_id": run.json()["id"]},
    )
    assert attached.status_code == 200, attached.text

    decision = client.post(
        f"/api/v1/cases/{case.json()['id']}/decision-proposals",
        json={
            "flow_run_id": run.json()["id"],
            "proposal_key": "stop-after-risk",
            "action": "STOP_FLOW_RUN",
            "reason": "事项风险已满足停止条件。",
        },
    )
    assert decision.status_code == 409, decision.text
    assert decision.json()["error"]["code"] == "VERSION_CONFLICT"
    assert client.get(f"/api/v1/flow-runs/{run.json()['id']}").json()["state"] != "CANCELLED"

    case_detail = client.get(f"/api/v1/cases/{case.json()['id']}")
    assert case_detail.status_code == 200, case_detail.text
    assert case_detail.json()["decision_proposals"] == []


def test_confirm_start_rejects_attempt_model_override(client):
    rejected = client.post(
        "/api/v1/node-attempts/missing-attempt/confirm-start",
        json={
            "expected_state_version": 1,
            "model_name": "model-explicit",
        },
        headers={"Idempotency-Key": "explicit-start-model"},
    )

    assert rejected.status_code == 422, rejected.text


def test_case_control_plan_persists_scoped_input_snapshot(client):
    case = client.post(
        "/api/v1/cases",
        json={"name": "计划事项", "stages": [{"stage_key": "prepare", "name": "准备"}]},
    )
    assert case.status_code == 201, case.text
    stage = case.json()["stages"][0]

    created = client.post(
        f"/api/v1/cases/{case.json()['id']}/control-plans",
        json={
            "stage_id": stage["id"],
            "action": "CREATE_EXECUTION_COPY",
            "idempotency_key": "prepare-copy-v1",
            "reason": "为事项准备隔离执行副本。",
            "input_snapshot": {"source": "case-control"},
        },
    )
    assert created.status_code == 201, created.text
    plan = created.json()
    assert plan["state"] == "PENDING"
    assert plan["stage_id"] == stage["id"]
    assert plan["execution_flow_run_id"] is None
    assert plan["input_snapshot"]["requested"] == {"source": "case-control"}

    replayed = client.post(
        f"/api/v1/cases/{case.json()['id']}/control-plans",
        json={
            "stage_id": stage["id"],
            "action": "CREATE_EXECUTION_COPY",
            "idempotency_key": "prepare-copy-v1",
            "reason": "不同的重放文字不会创建第二份计划。",
        },
    )
    assert replayed.status_code == 201, replayed.text
    assert replayed.json()["id"] == plan["id"]

    detail = client.get(f"/api/v1/cases/{case.json()['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["control_plans"][0]["id"] == plan["id"]

    rejected = client.delete(f"/api/v1/cases/{case.json()['id']}")
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "CASE_CONTROL_PLAN_PENDING"
    assert client.get(f"/api/v1/cases/{case.json()['id']}").status_code == 200


def test_case_control_plan_dispatches_copy_and_start_actions(client, skill_capability):
    asset = create_asset(client, skill_capability, "计划调度节点")
    flow = create_flow(client, asset["id"])
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "计划调度模型",
            "base_url": "https://models.example.test/v1",
            "api_key": "plan-dispatch-secret",
            "models": [{"model_name": "plan-dispatch", "enabled": True, "is_default": True}],
        },
    )
    assert provider.status_code == 201, provider.text
    template = client.post(
        f"/api/v1/flows/{flow['id']}/automatic-runs",
        json={
            "environment_version_id": client.environment_version_id,
            "start_node_key": flow["nodes"][0]["instance_key"],
            "node_plans": {
                node["instance_key"]: {
                    "startup_prompt": f"执行 {node['instance_key']}",
                    "agent_preset": {
                        "model_provider_id": provider.json()["id"],
                        "model_name": "plan-dispatch",
                    },
                    **({"input_urls": {"prd": "https://example.test/plan"}} if index == 0 else {}),
                }
                for index, node in enumerate(flow["nodes"])
            },
        },
    )
    assert template.status_code == 201, template.text
    case = client.post(
        "/api/v1/cases",
        json={"name": "计划调度事项", "stages": [{"stage_key": "run", "name": "执行"}]},
    )
    assert case.status_code == 201, case.text
    stage = case.json()["stages"][0]
    bound = client.put(
        f"/api/v1/cases/{case.json()['id']}/stages/{stage['id']}/flow-run",
        json={"flow_run_id": template.json()["id"], "execution_mode": "CONTINUOUS"},
    )
    assert bound.status_code == 200, bound.text

    copy = client.post(
        f"/api/v1/cases/{case.json()['id']}/control-plans",
        json={
            "stage_id": stage["id"],
            "action": "CREATE_EXECUTION_COPY",
            "idempotency_key": "dispatch-copy",
            "reason": "创建隔离副本。",
        },
    )
    assert copy.status_code == 201, copy.text
    copied = client.post(
        f"/api/v1/cases/{case.json()['id']}/control-plans/{copy.json()['id']}/execute"
    )
    assert copied.status_code == 200, copied.text
    assert copied.json()["state"] == "SUCCEEDED"

    current = client.get(f"/api/v1/cases/{case.json()['id']}").json()["stages"][0]
    start = client.post(
        f"/api/v1/cases/{case.json()['id']}/control-plans",
        json={
            "stage_id": stage["id"],
            "action": "START_EXECUTION",
            "idempotency_key": "dispatch-start",
            "reason": "启动隔离副本。",
        },
    )
    assert start.status_code == 201, start.text
    started = client.post(
        f"/api/v1/cases/{case.json()['id']}/control-plans/{start.json()['id']}/execute"
    )
    assert started.status_code == 200, started.text
    assert started.json()["state"] == "SUCCEEDED"
    assert (
        client.get(f"/api/v1/flow-runs/{current['current_execution_flow_run_id']}").json()["state"]
        == "ACTIVE"
    )


@pytest.mark.parametrize("fail_first_native", [False, True])
def test_control_binding_plan_is_limited_to_its_active_case_stage(
    client, monkeypatch, settings, db_session_factory, fail_first_native
):
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "事项控制模型",
            "base_url": "https://models.example.test/v1",
            "api_key": "case-control-secret",
            "models": [{"model_name": "case-control", "enabled": True, "is_default": True}],
        },
    )
    assert provider.status_code == 201, provider.text
    from flowweave.modules.model_providers.presentation import router as provider_router

    async def discover(*_args):
        return ["case-control"]

    monkeypatch.setattr(provider_router, "_discover", discover)
    tested = client.post(f"/api/v1/model-providers/{provider.json()['id']}/test")
    assert tested.status_code == 200, tested.text
    from test_agent_workspaces import _ready_workspace_for_conversation

    with settings_context(settings), db_session_factory() as db:
        _ready_workspace_for_conversation(db)
        db.commit()
    first = client.post(
        "/api/v1/cases",
        json={"name": "控制范围一", "stages": [{"stage_key": "one", "name": "阶段一"}]},
    )
    second = client.post(
        "/api/v1/cases",
        json={"name": "控制范围二", "stages": [{"stage_key": "two", "name": "阶段二"}]},
    )
    assert first.status_code == 201 and second.status_code == 201
    first_stage = first.json()["stages"][0]
    second_stage = second.json()["stages"][0]
    # The binding authorization assertions must run beyond current bootstrap
    # readiness, using an actual reusable template and saved Agent configuration.
    from flowweave.modules.cases.infrastructure.models import CaseStage
    from flowweave.modules.users.application.security import tenant_user

    owner = client.get("/api/v1/auth/me").json()["id"]
    with tenant_user(owner), db_session_factory() as db:
        definition = FlowDefinition(name="控制范围模板")
        db.add(definition)
        db.flush()
        template = FlowRun(
            flow_definition_id=definition.id,
            run_no=1,
            name="控制范围模板记录",
            run_mode="AUTOMATIC",
            state="DRAFT",
            environment_version_id=client.environment_version_id,
            automation_plan_json={"start_node_key": "first", "readiness": {"ready": True}},
        )
        db.add(template)
        db.flush()
        db.get(CaseStage, first_stage["id"]).flow_run_id = template.id
        db.get(CaseStage, first_stage["id"]).execution_mode = "CONTINUOUS"
        db.commit()
    configured = client.put(
        f"/api/v1/cases/{first.json()['id']}/session-config",
        json={
            "expected_row_version": first.json()["row_version"],
            "model_provider_id": provider.json()["id"],
            "model_name": "case-control",
        },
    )
    assert configured.status_code == 200, configured.text
    from dataclasses import replace

    from test_case_native_tools import publish_case_tools

    from flowweave.modules.cases.application import native_tools
    from flowweave.shared.artifact_store import artifact_store_context

    with settings_context(settings), db_session_factory() as db:
        publish_case_tools(db, settings, client.app.state.container.artifact_store, monkeypatch)
    working_directories = {}
    native_calls = []
    create_runtime = MockRuntime.create_conversation
    reload_runtime = MockRuntime.reload_conversation

    def create_in_directory(runtime, request):
        native_calls.append(request.conversation_id)
        working_directories[request.conversation_id] = request.workspace_ref
        mcp = next(
            server
            for server in request.agent_spec.mcp_servers
            if server.name == native_tools.SERVER_NAME
        )
        assert mcp.config["headers"] == {"Authorization": native_tools.AUTH_HEADER}
        assert request.conversation_secrets[native_tools.SECRET_NAME].startswith("fwc1.")
        assert "fwc1." not in request.agent_spec.agent_context.system_message_suffix
        flows = next(
            server
            for server in request.agent_spec.mcp_servers
            if server.name == native_tools.FLOWS.server_name
        )
        assert flows.config["headers"] == {"Authorization": native_tools.FLOWS.auth_header}
        assert request.conversation_secrets[native_tools.FLOWS.secret_name].startswith("fwcf1.")
        assert "fwcf1." not in request.agent_spec.agent_context.system_message_suffix
        material = next(
            server
            for server in request.agent_spec.mcp_servers
            if server.name == native_tools.MATERIALS.server_name
        )
        assert material.config["headers"] == {"Authorization": native_tools.MATERIALS.auth_header}
        assert request.conversation_secrets[native_tools.MATERIALS.secret_name].startswith("fwcm1.")
        assert "fwcm1." not in request.agent_spec.agent_context.system_message_suffix
        if fail_first_native and len(native_calls) == 1:
            from flowweave.shared.errors import DomainError

            raise DomainError("CASE_NATIVE_TEST_FAILURE", "controlled creation failure", 503)
        return create_runtime(runtime, request)

    def reload_in_directory(runtime, handle, **kwargs):
        return replace(
            reload_runtime(runtime, handle, **kwargs),
            workspace_working_dir=working_directories[handle.conversation_id],
        )

    monkeypatch.setattr(MockRuntime, "create_conversation", create_in_directory)
    monkeypatch.setattr(MockRuntime, "reload_conversation", reload_in_directory)
    conversation = client.post(
        f"/api/v1/cases/{first.json()['id']}/control-conversation",
        json={"model_provider_id": provider.json()["id"], "model_name": "case-control"},
        headers={"Idempotency-Key": "case-control-binding-one"},
    )
    assert conversation.status_code == 201, conversation.text
    from flowweave.modules.cases.application.coordination import deliver_control_round
    from flowweave.modules.users.application.security import tenant_user

    owner_id = client.get("/api/v1/auth/me").json()["id"]
    with (
        settings_context(settings),
        tenant_user(owner_id),
        db_session_factory() as db,
        runtime_context(MockRuntime()),
        artifact_store_context(client.app.state.container.artifact_store),
    ):
        round_id = conversation.json()["current_control_round_id"]
        deliver_control_round(db, round_id)
        db.commit()
        if fail_first_native:
            from sqlalchemy import select

            from flowweave.modules.agent_sessions.infrastructure.models import (
                AgentConversationCapability,
            )
            from flowweave.modules.cases.application.coordination import retry_control_round
            from flowweave.modules.cases.infrastructure.models import (
                CaseControlRound,
                CaseToolGrant,
            )

            entry = db.get(CaseControlRound, round_id)
            assert entry.state == "FAILED"
            assert db.scalar(select(CaseToolGrant.id)) is None
            assert (
                db.scalar(
                    select(AgentConversationCapability.id).where(
                        AgentConversationCapability.binding_id == entry.binding_id
                    )
                )
                is None
            )
            retry_control_round(db, first.json()["id"], round_id)
            deliver_control_round(db, round_id)
            db.commit()
    conversation = client.get(f"/api/v1/cases/{first.json()['id']}")
    assert conversation.json()["control_rounds"][0]["state"] == "STARTED", conversation.text
    assert list(working_directories.values())[0].endswith(f"/.flowweave/cases/{first.json()['id']}")
    binding_id = conversation.json()["control_conversation_binding_id"]

    accepted = client.post(
        f"/api/v1/case-control-bindings/{binding_id}/plans",
        json={
            "stage_id": first_stage["id"],
            "action": "CREATE_EXECUTION_COPY",
            "idempotency_key": "binding-one-copy",
            "reason": "由当前控制会话提出。",
        },
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["source_binding_id"] == binding_id

    rejected = client.post(
        f"/api/v1/case-control-bindings/{binding_id}/plans",
        json={
            "stage_id": second_stage["id"],
            "action": "CREATE_EXECUTION_COPY",
            "idempotency_key": "binding-cross-case",
            "reason": "不应跨事项创建计划。",
        },
    )
    assert rejected.status_code == 409, rejected.text


def test_platform_owned_lark_oauth_endpoints_are_removed(client):
    assert client.post("/api/v1/oauth/lark/sessions", json={"scopes": []}).status_code == 404
    assert client.get("/api/v1/credential-connections").status_code == 404
    assert client.get("/api/v1/internal/credential-leases/opaque").status_code == 404


def test_node_asset_ignores_legacy_template_urls_and_creates_blank_output(client):
    payload = asset_payload("无模板节点")
    payload["inputs"][0]["template_url"] = ""
    payload["outputs"][0]["template_url"] = ""
    created = client.post("/api/v1/node-assets", json=payload)
    assert created.status_code == 201, created.text
    asset = created.json()
    assert "template_url" not in asset["inputs"][0]
    assert "template_url" not in asset["outputs"][0]

    flow = create_flow(client, asset["id"])
    started = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "environment_version_id": client.environment_version_id,
            "flow_node_key": "design_a",
            "artifacts": [
                {
                    "field_key": "prd",
                    "artifact_type": "URL",
                    "uri": "https://example.feishu.cn/docx/input-without-template",
                }
            ],
        },
    )
    assert started.status_code == 201, started.text
    attempt = started.json()["node_runs"][0]["attempts"][0]
    confirmed = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/confirm-start",
        json={"expected_state_version": attempt["state_version"]},
        headers={"Idempotency-Key": "blank-output-template"},
    )
    assert confirmed.status_code == 200, confirmed.text
    target = confirmed.json()["output_targets"]["design"]
    assert "template_url" not in target
    assert target["run_name"]
    assert "url" not in target


def test_file_input_form_upload_and_file_output_round_trip(client):
    payload = asset_payload("文件输入输出节点")
    payload["inputs"][0].update(
        {"data_type": "FILE", "display_name": "需求附件", "template_url": ""}
    )
    payload["outputs"][0].update(
        {"data_type": "FILE", "display_name": "结果附件", "template_url": ""}
    )
    created = client.post("/api/v1/node-assets", json=payload)
    assert created.status_code == 201, created.text
    flow = create_flow(client, created.json()["id"])
    started = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert started.status_code == 201, started.text
    run = started.json()

    uploaded = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/input-artifacts/upload",
        data={"field_key": "prd", "display_name": "产品说明"},
        files={"file": ("requirements.pdf", b"%PDF-flowweave", "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    input_artifact = uploaded.json()
    assert input_artifact["artifact_type"] == "FILE"
    assert input_artifact["metadata"]["filename"] == "requirements.pdf"
    assert input_artifact["storage_key"]

    activated = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"prd": input_artifact["id"]}),
    )
    assert activated.status_code == 201, activated.text
    attempt = activated.json()["attempts"][-1]
    confirmed = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/confirm-start",
        json={"expected_state_version": attempt["state_version"], "prompt": "处理附件"},
    )
    assert confirmed.status_code == 200, confirmed.text
    output = confirmed.json()["artifacts"][0]
    assert output["artifact_type"] == "FILE"
    assert output["metadata"]["filename"] == "design.txt"
    downloaded = client.get(f"/api/v1/artifact-versions/{output['id']}/content?download=true")
    assert downloaded.status_code == 200
    assert downloaded.content == b"mock workspace file\n"


def test_copy_node_run_preserves_launch_configuration_without_execution_results(
    client, skill_capability
):
    asset = create_asset(client, skill_capability, "可拷贝节点记录")
    flow = create_flow(client, asset["id"])
    run_response = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()
    source_input = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.test/copied-input",
        },
    )
    assert source_input.status_code == 201, source_input.text
    activated = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"prd": source_input.json()["id"]}),
    )
    assert activated.status_code == 201, activated.text
    source = activated.json()
    source_attempt = source["attempts"][-1]
    completed = client.post(
        f"/api/v1/node-attempts/{source_attempt['id']}/confirm-start",
        json={
            "expected_state_version": source_attempt["state_version"],
            "prompt": "用已配置输入执行",
        },
        headers={"Idempotency-Key": "copy-node-run-source"},
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["artifacts"]

    copied_response = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/{source['id']}/copy", json={"name": "命名副本"}
    )
    assert copied_response.status_code == 201, copied_response.text
    copied = copied_response.json()
    copied_attempt = copied["attempts"][-1]
    assert copied["id"] != source["id"]
    assert copied["flow_node_snapshot_key"] == source["flow_node_snapshot_key"]
    assert copied["name"] == "命名副本"
    assert copied["created_from"] == "RECORD_COPY"
    assert copied_attempt["agent_preset"] == source_attempt["agent_preset"]
    assert copied_attempt["gate_policies"] == source_attempt["gate_policies"]
    assert copied_attempt["startup_prompt"] == "用已配置输入执行"
    assert copied_attempt["conversation_id"] is None
    assert copied_attempt["runtime_phase"] is None
    assert copied_attempt["output_targets"] == {}
    assert copied_attempt["artifacts"] == []
    assert copied_attempt["gate_evaluations"] == []
    assert copied_attempt["error_code"] is None
    assert copied_attempt["error_detail"] is None
    assert len(copied_attempt["input_bindings"]) == 1
    assert copied_attempt["input_bindings"][0]["binding_source"] == "RECORD_COPY"
    assert (
        copied_attempt["input_bindings"][0]["artifact_version_id"]
        != source_attempt["input_bindings"][0]["artifact_version_id"]
    )


def test_copied_start_blocked_node_provisions_runtime_for_agent_workbench(client, skill_capability):
    asset = create_asset(client, skill_capability, "可处理启动门禁的副本节点")
    payload = flow_payload(asset["id"], environment_version_id=client.environment_version_id)
    for node in payload["nodes"]:
        node["gates"][0]["config"]["code"] = (
            "result = {'decision': 'FAIL', 'summary': '需要人工处理', "
            "'reasons': ['缺少说明'], 'evidence': [], 'details': {}}"
        )
    created = client.post("/api/v1/flows", json=payload)
    assert created.status_code == 201, created.text
    run = client.post(
        f"/api/v1/flows/{created.json()['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    artifact = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.test/copied-blocked-input",
        },
    )
    assert artifact.status_code == 201, artifact.text
    source = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"prd": artifact.json()["id"]}),
    )
    assert source.status_code == 201, source.text
    assert source.json()["attempts"][-1]["state"] == "START_BLOCKED"

    copied = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/{source.json()['id']}/copy",
        json={"name": "待处理副本"},
    )
    assert copied.status_code == 201, copied.text
    copied_attempt = copied.json()["attempts"][-1]
    assert copied_attempt["state"] == "START_BLOCKED"

    host = client.get(
        f"/api/v1/flow-runs/{run['id']}/node-attempts/{copied_attempt['id']}/agent-sessions/host"
    )
    assert host.status_code == 200, host.text


def gate_payloads():
    return [
        {
            "stage": "START",
            "position": 0,
            "gate_type": "PYTHON",
            "agent_preset": {},
            "config": {
                "prompt": "检查输入是否完整",
                "code": (
                    "result = {'decision': 'PASS', 'summary': '输入完整', "
                    "'reasons': [], 'evidence': [], 'details': {}}"
                ),
            },
        },
        {
            "stage": "START",
            "position": 1,
            "gate_type": "PYTHON",
            "agent_preset": {},
            "config": {
                "prompt": "执行启动规则检查",
                "code": (
                    "result = {'decision': 'PASS', 'summary': '规则通过', "
                    "'reasons': [], 'evidence': [], 'details': {}}"
                ),
            },
        },
        {
            "stage": "END",
            "position": 0,
            "gate_type": "PYTHON",
            "agent_preset": {},
            "config": {
                "prompt": "检查输出是否完整",
                "code": (
                    "result = {'decision': 'PASS', 'summary': '输出完整', "
                    "'reasons': [], 'evidence': [], 'details': {}}"
                ),
            },
        },
    ]


def prompt_node_start(**values):
    payload = {
        "agent_preset": {
            "capability_version_ids": [],
            "node_context_enabled": False,
        }
    }
    payload.update(values)
    return payload


def flow_payload(asset_id, name="需求到方案", *, environment_version_id=None):
    gates = gate_payloads()
    payload = {
        "name": name,
        "description": "同一资产放置两次，映射显式产物",
        "default_entry_key": "design_a",
        "nodes": [
            {
                "instance_key": "design_a",
                "node_asset_id": asset_id,
                "alias": "首轮方案",
                "position_x": 120,
                "position_y": 180,
                "gates": gates,
            },
            {
                "instance_key": "design_b",
                "node_asset_id": asset_id,
                "alias": "复核方案",
                "position_x": 520,
                "position_y": 180,
                "gates": gates,
            },
        ],
        "edges": [
            {
                "source_instance_key": "design_a",
                "target_instance_key": "design_b",
                "position": 0,
            }
        ],
        "port_mappings": [
            {
                "source_instance_key": "design_a",
                "source_output_key": "design",
                "target_instance_key": "design_b",
                "target_input_key": "prd",
            }
        ],
    }
    if environment_version_id is not None:
        payload["environment_version_id"] = environment_version_id
    return payload


def create_flow(client, asset_id):
    response = client.post(
        "/api/v1/flows",
        json=flow_payload(asset_id, environment_version_id=client.environment_version_id),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_saved_flow_validation_rebuilds_the_strict_write_contract(client, skill_capability):
    asset = create_asset(client, skill_capability, "已保存流程校验节点")
    flow = create_flow(client, asset["id"])

    persisted = client.get(f"/api/v1/flows/{flow['id']}")
    assert persisted.status_code == 200, persisted.text
    saved = persisted.json()
    assert saved["id"]
    assert saved["created_at"]
    assert saved["updated_at"]
    assert all(node["id"] for node in saved["nodes"])
    assert all(edge["id"] for edge in saved["edges"])
    assert all(mapping["id"] for mapping in saved["port_mappings"])
    assert all(
        gate["id"] and gate["content_hash"] for node in saved["nodes"] for gate in node["gates"]
    )
    assert all("agent_preset" not in gate for node in saved["nodes"] for gate in node["gates"])

    validated = client.post(f"/api/v1/flows/{flow['id']}/validate")
    assert validated.status_code == 200, validated.text
    assert validated.json() == {"valid": True, "errors": []}


def test_saved_flow_validation_still_rejects_an_invalid_persisted_graph(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, "非法持久图校验节点")
    flow = create_flow(client, asset["id"])
    with db_session_factory() as db:
        edge = db.scalar(select(FlowEdge).where(FlowEdge.flow_id == flow["id"]))
        assert edge is not None
        edge.target_flow_node_id = edge.source_flow_node_id
        db.commit()

    validated = client.post(f"/api/v1/flows/{flow['id']}/validate")
    assert validated.status_code == 422, validated.text
    error = validated.json()["error"]
    assert error["code"] == "FLOW_GRAPH_INVALID"
    assert error["message"] == "Flow edge cannot connect a node to itself"


def test_flow_template_does_not_bind_environment_and_each_run_freezes_its_selection(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, "多运行环境节点")
    flow = create_flow(client, asset["id"])
    assert "environment_version_id" not in flow

    missing = client.post(f"/api/v1/flows/{flow['id']}/runs", json={})
    assert missing.status_code == 422

    with db_session_factory() as db:
        first = db.get(EnvironmentVersion, client.environment_version_id)
        assert first is not None
        environment = TerminalEnvironment(
            name="second-run-environment",
            description="",
            base_image="python:3.13",
            base_image_digest="sha256:" + "3" * 64,
        )
        db.add(environment)
        db.flush()
        second = EnvironmentVersion(
            environment_id=environment.id,
            version_no=1,
            state="READY",
            base_image_reference="python@sha256:" + "3" * 64,
            base_image_digest="sha256:" + "3" * 64,
            image_reference="flowweave/environment-second:v1",
            image_digest="sha256:" + "4" * 64,
            manifest_json=deepcopy(first.manifest_json),
        )
        second.manifest_json["image_id"] = second.image_digest
        second.manifest_json["build"]["runtime_image_digest"] = second.image_digest
        db.add(second)
        db.commit()
        second_id = second.id

    first_run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    )
    second_run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": second_id},
    )
    assert first_run.status_code == 201, first_run.text
    assert second_run.status_code == 201, second_run.text
    assert first_run.json()["environment_version_id"] == client.environment_version_id
    assert second_run.json()["environment_version_id"] == second_id


def test_flow_run_can_start_empty_and_activate_any_node_later(
    client, skill_capability, db_session_factory, settings, monkeypatch
):
    from flowweave.modules.conversations.application import locator
    from flowweave.modules.conversations.application import service as conversation_service

    asset = create_asset(client, skill_capability)
    flow = create_flow(client, asset["id"])

    created = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "name": "空任务运行",
            "environment_version_id": client.environment_version_id,
        },
    )

    assert created.status_code == 201, created.text
    run = created.json()
    assert run["node_runs"] == []
    assert run["artifacts"] == []
    assert run["lark_folder_token"] is None
    assert run["lark_folder_url"] is None
    with db_session_factory() as db:
        runtime = db.scalar(select(FlowRunRuntime).where(FlowRunRuntime.flow_run_id == run["id"]))
        environment = db.get(EnvironmentVersion, client.environment_version_id)
        assert runtime is not None
        assert environment is not None
        assert environment.runtime_protocol_profile == DEFAULT_FLOW_RUN_PROTOCOL_PROFILE.value
        assert runtime.protocol_profile == environment.runtime_protocol_profile
        runtime_session_id = runtime.id
    monkeypatch.setattr(
        conversation_service.sandboxes,
        "active_flow_run_runtime_connection",
        lambda _db, *, flow_run_id: SimpleNamespace(
            runtime_session_id=runtime_session_id,
            flow_run_id=flow_run_id,
            managed_runtime_id="mock-runtime",
            resource_name="mock-runtime",
            generation=1,
        ),
    )
    monkeypatch.setattr(
        locator.sandboxes,
        "active_flow_run_runtime_connection",
        lambda _db, *, flow_run_id: SimpleNamespace(
            runtime_session_id=runtime_session_id,
            flow_run_id=flow_run_id,
            managed_runtime_id="mock-runtime",
            resource_name="mock-runtime",
            generation=1,
        ),
    )
    assert client.get(f"/api/v1/flow-runs/{run['id']}/conversations").json() == []
    missing_node = client.post(
        f"/api/v1/flow-runs/{run['id']}/conversations",
        json={"title": "首个会话"},
        headers={"Idempotency-Key": "empty-run-first-conversation"},
    )
    assert missing_node.status_code == 422, missing_node.text
    errors = missing_node.json()["error"]["details"]["errors"]
    assert errors[0]["loc"][-1] == "node_attempt_id"
    artifact = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_b/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.feishu.cn/docx/selected-node-input",
        },
    ).json()
    activated = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_b/runs",
        json=prompt_node_start(artifact_ids={"prd": artifact["id"]}),
    )
    assert activated.status_code == 201, activated.text
    node_run = activated.json()
    attempt = node_run["attempts"][0]
    assert attempt["state"] == "WAITING_START_CONFIRMATION"
    scope = f"/api/v1/flow-runs/{run['id']}/node-attempts/{attempt['id']}/agent-sessions"
    assert client.get(scope).json() == []
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "节点会话测试模型",
            "base_url": "https://models.example.test/v1",
            "api_key": "node-session-secret",
            "models": [{"model_name": "gpt-node", "enabled": True, "is_default": True}],
        },
    ).json()
    # Node entry is only a route to the shared Agent session product. It must
    # not accept a node-specific capability selection for the first session.
    rejected_capability_override = client.post(
        f"{scope}/bootstrap",
        json={
            "client_question_id": "selected-node-capability-override",
            "content": "能力不能由节点首发配置",
            "model_provider_id": provider["id"],
            "model_name": "gpt-node",
            "reasoning_effort": None,
            "capability_version_ids": [],
        },
        headers={"Idempotency-Key": "selected-node-capability-override"},
    )
    assert rejected_capability_override.status_code == 422, rejected_capability_override.text
    assert (
        client.put(f"{scope}/capabilities", json={"capability_version_ids": []}).status_code == 405
    )

    class RejectedBootstrapRuntime(MockRuntime):
        deleted = 0

        def send_message(self, handle, content, image_urls=()):
            del handle, content, image_urls
            raise DomainError(
                "OPENHANDS_REQUEST_FAILED",
                "OpenHands rejected the first event",
                502,
                {"status_code": 500, "outcome_unknown": False},
            )

        def delete_conversation(self, handle):
            super().delete_conversation(handle)
            self.deleted += 1

    original_runtime = client.app.state.container.runtime
    rejected_runtime = RejectedBootstrapRuntime()
    client.app.state.container.runtime = rejected_runtime
    rejected = client.post(
        f"{scope}/bootstrap",
        json={
            "content": "明确失败不能留下空会话",
            "model_provider_id": provider["id"],
            "model_name": "gpt-node",
            "reasoning_effort": None,
        },
        headers={"Idempotency-Key": "selected-node-rejected-bootstrap"},
    )
    assert rejected.status_code == 502, rejected.text
    assert rejected.json()["error"]["code"] == "OPENHANDS_REQUEST_FAILED"
    assert rejected_runtime.deleted == 1
    assert client.get(scope).json() == []
    with db_session_factory() as db:
        assert (
            db.scalar(
                select(AgentConversationBinding).where(
                    AgentConversationBinding.create_idempotency_key
                    == "selected-node-rejected-bootstrap"
                )
            )
            is None
        )
        assert (
            db.scalar(
                select(AgentConversationCommand).where(
                    AgentConversationCommand.idempotency_key == "selected-node-rejected-bootstrap"
                )
            )
            is None
        )

    class ReconciledBootstrapRuntime(MockRuntime):
        sent = 0
        expose_first_event = False
        deleted_conversation_ids: list[str] = []

        def send_message(self, handle, content, image_urls=()):
            self.sent += 1
            if self.sent == 1:
                raise DomainError(
                    "EXECUTOR_UNAVAILABLE",
                    "first event response was lost",
                    503,
                    {"outcome_unknown": True},
                )
            return super().send_message(handle, content, image_urls)

        def read_active_events(self, handle):
            del handle
            if not self.expose_first_event:
                return RuntimeEventBatch(events=())
            return RuntimeEventBatch(
                events=(
                    RuntimeEvent(
                        cursor="node-native-first-user",
                        event_type="MESSAGE",
                        payload={"source": "user", "parent_id": "__root__"},
                    ),
                )
            )

        def delete_conversation(self, handle):
            self.deleted_conversation_ids.append(handle.conversation_id)
            super().delete_conversation(handle)

    recovered_runtime = ReconciledBootstrapRuntime()
    client.app.state.container.runtime = recovered_runtime
    bootstrap_headers = {"Idempotency-Key": "selected-node-first-conversation"}
    bootstrap_payload = {
        "client_question_id": "selected-node-first-message",
        "content": [{"type": "text", "text": "首条节点消息"}],
        "model_provider_id": provider["id"],
        "model_name": "gpt-node",
        "reasoning_effort": None,
    }
    ambiguous = client.post(f"{scope}/bootstrap", json=bootstrap_payload, headers=bootstrap_headers)
    assert ambiguous.status_code == 504, ambiguous.text
    assert ambiguous.json()["error"]["code"] == "AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS"
    assert recovered_runtime.sent == 1
    assert client.get(scope).json() == []
    with db_session_factory() as db:
        reservation = db.scalar(
            select(AgentConversationBinding).where(
                AgentConversationBinding.create_idempotency_key
                == "selected-node-first-conversation"
            )
        )
        command = db.scalar(
            select(AgentConversationCommand).where(
                AgentConversationCommand.idempotency_key == "selected-node-first-conversation"
            )
        )
        assert reservation is not None and reservation.lifecycle == "PROVISIONING"
        assert command is not None and command.state == "AMBIGUOUS"

    recovered_runtime.expose_first_event = True
    conversation = client.post(
        f"{scope}/bootstrap",
        json=bootstrap_payload,
        headers=bootstrap_headers,
    )
    assert conversation.status_code == 201, conversation.text
    assert recovered_runtime.sent == 1
    assert conversation.json()["conversation"]["id"]
    assert conversation.json()["conversation"]["display_title"] == "首条节点消息"
    binding_id = conversation.json()["conversation"]["id"]
    uploaded = client.post(
        f"{scope}/{binding_id}/attachments",
        files={"file": ("node-note.txt", b"node attachment", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    follow_up = client.post(
        f"{scope}/{binding_id}/messages",
        json={"content": "请读取附件", "attachments": [uploaded.json()]},
    )
    assert follow_up.status_code == 202, follow_up.text
    assert client.get(f"{scope}/{binding_id}/pending-confirmation").json() == {"pending": False}
    listed = client.get(scope)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [conversation.json()["conversation"]["id"]]
    with db_session_factory() as db:
        allocation = db.scalar(
            select(FlowRunRuntimeAllocation).where(
                FlowRunRuntimeAllocation.flow_run_id == run["id"],
                FlowRunRuntimeAllocation.node_attempt_id.is_(None),
            )
        )
        assert allocation is not None
        assert (
            db.scalar(
                select(FlowRunRuntimeAllocation.id).where(
                    FlowRunRuntimeAllocation.node_attempt_id == attempt["id"]
                )
            )
            is None
        )
        assert (
            db.scalar(
                select(FlowRunRuntime.id).where(
                    FlowRunRuntime.flow_run_id == run["id"],
                    FlowRunRuntime.node_attempt_id == attempt["id"],
                )
            )
            is None
        )
        capabilities = settings.workspace_root / allocation.relative_root / "capabilities"
        # The provider mount is read-only; the control plane parent remains
        # writable so rootless bind mounts can publish and roll back bundles.
        assert capabilities.stat().st_mode & 0o777 == 0o700
    assert node_run["flow_node_snapshot_key"] == "design_b"
    record_workspace = Path(attempt["workspace_ref"])
    assert record_workspace.is_dir()
    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}/nodes/{node_run['id']}")
    assert deleted.status_code == 202, deleted.text
    app_container = client.app.state.container
    with (
        settings_context(app_container.settings),
        runtime_context(recovered_runtime),
        artifact_store_context(app_container.artifact_store),
        db_session_factory() as db,
    ):
        orchestration_service.process_delete_node_run_record(db, node_run["id"], run["id"])
    with db_session_factory() as db:
        assert db.get(AgentConversationBinding, binding_id) is None
        assert db.get(NodeRun, node_run["id"]) is None
    assert recovered_runtime.deleted_conversation_ids == [binding_id]
    assert not record_workspace.exists()
    client.app.state.container.runtime = original_runtime


def test_human_can_create_another_step_record_for_the_same_node(client, skill_capability):
    asset = create_asset(client, skill_capability)
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "name": "重复人工启动",
            "environment_version_id": client.environment_version_id,
        },
    ).json()
    artifact = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.feishu.cn/docx/repeated-start-input",
        },
    ).json()

    first = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"prd": artifact["id"]}),
    )
    assert first.status_code == 201, first.text
    first_attempt = first.json()["attempts"][0]
    assert first_attempt["state"] == "WAITING_START_CONFIRMATION"

    second = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"prd": artifact["id"]}),
    )

    assert second.status_code == 201, second.text
    second_record = second.json()
    assert second_record["id"] != first.json()["id"]
    assert second_record["attempts"][0]["attempt_no"] == 1
    assert second_record["attempts"][0]["state"] == "WAITING_START_CONFIRMATION"
    detail = client.get(f"/api/v1/flow-runs/{run['id']}").json()
    matching = [
        item for item in detail["node_runs"] if item["flow_node_snapshot_key"] == "design_a"
    ]
    assert len(matching) == 2
    assert {item["id"] for item in matching} == {first.json()["id"], second_record["id"]}
    assert all(item["attempts"][0]["attempt_no"] == 1 for item in matching)


def test_saved_step_record_starts_with_frozen_prompt_and_auto_advances_after_gates(
    client, skill_capability
):
    asset = create_asset(client, skill_capability, name="逐步运行节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "name": "逐步运行配置后启动",
            "environment_version_id": client.environment_version_id,
        },
    ).json()
    artifact = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.test/step-run-input",
        },
    ).json()
    configured = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(
            artifact_ids={"prd": artifact["id"]},
            startup_prompt="使用已保存的逐步运行配置",
        ),
    )
    assert configured.status_code == 201, configured.text
    configured_record = configured.json()
    configured_attempt = configured_record["attempts"][0]
    assert configured_attempt["state"] == "WAITING_START_CONFIRMATION"
    assert configured_attempt["startup_prompt"] == "使用已保存的逐步运行配置"

    direct = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={"startup_mode": "CHAT"},
    )
    assert direct.status_code == 201, direct.text
    assert direct.json()["id"] != configured_record["id"]
    assert direct.json()["attempts"][0]["startup_mode"] == "CHAT"

    changed = client.post(
        f"/api/v1/node-attempts/{configured_attempt['id']}/confirm-start",
        json={
            "expected_state_version": configured_attempt["state_version"],
            "startup_mode": "PROMPT",
            "prompt": "试图覆盖保存配置",
        },
        headers={"Idempotency-Key": "start-saved-step-with-changed-prompt"},
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["code"] == "START_CONFIGURATION_IMMUTABLE"

    started = client.post(
        f"/api/v1/node-attempts/{configured_attempt['id']}/confirm-start",
        json={
            "expected_state_version": configured_attempt["state_version"],
            "startup_mode": "PROMPT",
            "prompt": "使用已保存的逐步运行配置",
        },
        headers={"Idempotency-Key": "start-saved-step"},
    )
    assert started.status_code == 200, started.text
    assert started.json()["state"] == "ACCEPTED"

    detail = client.get(f"/api/v1/flow-runs/{run['id']}").json()
    assert detail["node_runs"][0]["state"] == "ACCEPTED"
    downstream = next(
        record for record in detail["node_runs"] if record["flow_node_snapshot_key"] == "design_b"
    )
    assert downstream["attempts"][0]["state"] == "WAITING_INPUT"


def test_session_only_node_launch_skips_inputs_gates_outputs_and_runtime_execution(
    client, db_session_factory, skill_capability
):
    asset = create_asset(client, skill_capability, name="人工导向会话节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "name": "仅创建会话启动",
            "environment_version_id": client.environment_version_id,
        },
    ).json()

    launched = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={
            "startup_mode": "CHAT",
            # These are intentionally ignored. A session-only launch is not an
            # automated attempt and must not persist any execution contract.
            "input_urls": {"prd": "https://example.test/ignored-node-input"},
            "gates": [
                {
                    "stage": "START",
                    "position": 0,
                    "gate_type": "PROMPT",
                    "enabled": True,
                    "timeout_seconds": 30,
                    "config": {"prompt": "always pass"},
                    "agent_preset": {},
                }
            ],
        },
    )

    assert launched.status_code == 201, launched.text
    node_run = launched.json()
    attempt = node_run["attempts"][0]
    assert attempt["state"] == "WAITING_START_CONFIRMATION"
    assert attempt["startup_mode"] == "CHAT"
    assert attempt["input_bindings"] == []
    assert [gate["stage"] for gate in attempt["gate_policies"]] == ["END"]
    assert attempt["gate_evaluations"] == []
    assert attempt["output_targets"] == {}
    assert attempt["artifacts"] == []

    scope = f"/api/v1/flow-runs/{run['id']}/node-attempts/{attempt['id']}/agent-sessions"
    assert client.get(f"{scope}/host").status_code == 200
    with db_session_factory() as db:
        assert not list(
            db.scalars(select(BackgroundTask).where(BackgroundTask.aggregate_id == attempt["id"]))
        )
        events = list(
            db.scalars(
                select(RunEvent).where(
                    RunEvent.flow_run_id == run["id"], RunEvent.attempt_id == attempt["id"]
                )
            )
        )
        assert [event.event_type for event in events] == [
            "ATTEMPT_CREATED",
            "ATTEMPT_SESSION_READY",
        ]


def test_session_only_node_can_submit_explicit_outputs_and_enter_acceptance(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, name="人工会话产出节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    launched = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={"startup_mode": "CHAT"},
    ).json()
    attempt = launched["attempts"][0]

    missing = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/manual-outputs",
        json={
            "expected_state_version": attempt["state_version"],
            "outputs": {"extra": {"artifact_type": "URL", "uri": "https://example.test/extra"}},
        },
    )
    assert missing.status_code == 422, missing.text
    assert missing.json()["error"]["code"] == "MANUAL_OUTPUT_CONTRACT_INVALID"

    submitted = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/manual-outputs",
        json={
            "expected_state_version": attempt["state_version"],
            "outputs": {
                "design": {
                    "artifact_type": "URL",
                    "uri": "https://example.test/manual-design",
                }
            },
        },
    )
    assert submitted.status_code == 200, submitted.text
    result = submitted.json()
    assert result["state"] == "WAITING_ACCEPTANCE"
    assert result["runtime_phase"] == "MANUAL_OUTPUTS_SUBMITTED"
    assert result["artifacts"][0]["source"] == "HUMAN_SESSION"
    assert result["artifacts"][0]["uri"] == "https://example.test/manual-design"

    stale = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/manual-outputs",
        json={
            "expected_state_version": attempt["state_version"],
            "outputs": {
                "design": {
                    "artifact_type": "URL",
                    "uri": "https://example.test/stale",
                }
            },
        },
    )
    assert stale.status_code == 409, stale.text

    accepted = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/accept",
        json={"expected_state_version": result["state_version"]},
        headers={"Idempotency-Key": "accept-direct-session-with-manual-output"},
    )
    assert accepted.status_code == 200, accepted.text
    direct_records = accepted.json()["node_runs"]
    assert len(direct_records) == 1
    assert direct_records[0]["flow_node_snapshot_key"] == "design_a"
    assert direct_records[0]["created_from"] == "HUMAN_CHAT"
    assert direct_records[0]["state"] == "ACCEPTED"

    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}/nodes/{direct_records[0]['id']}")
    assert deleted.status_code == 202, deleted.text
    app_container = client.app.state.container
    with (
        settings_context(app_container.settings),
        runtime_context(app_container.runtime),
        artifact_store_context(app_container.artifact_store),
        db_session_factory() as db,
    ):
        orchestration_service.process_delete_node_run_record(db, direct_records[0]["id"], run["id"])
    assert client.get(f"/api/v1/flow-runs/{run['id']}").json()["node_runs"] == []


def test_manual_output_can_reuse_only_an_output_from_its_current_node_run(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, name="复用节点输出")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    attempt = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={"startup_mode": "CHAT"},
    ).json()["attempts"][0]
    source_id = str(uuid4())
    with db_session_factory() as db:
        db.add(
            ArtifactVersion(
                id=source_id,
                flow_run_id=run["id"],
                producer_attempt_id=attempt["id"],
                consumer_node_key=None,
                field_key="design",
                version_no=1,
                runtime_completion_event_id=None,
                artifact_type="URL",
                storage_key=None,
                uri="https://example.test/existing-design",
                inline_content=None,
                content_hash="a" * 64,
                byte_size=36,
                mime_type="text/uri-list",
                source="RUNTIME",
                metadata_json={"filename": "existing-design"},
            )
        )
        db.commit()

    submitted = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/manual-outputs",
        json={
            "expected_state_version": attempt["state_version"],
            "outputs": {"design": {"artifact_type": "URL", "artifact_id": source_id}},
        },
    )
    assert submitted.status_code == 200, submitted.text
    copied = next(
        item
        for item in submitted.json()["artifacts"]
        if item["metadata"].get("source_artifact_id") == source_id
    )
    assert copied["uri"] == "https://example.test/existing-design"
    assert copied["metadata"]["source_artifact_id"] == source_id


def test_manual_output_rejects_an_artifact_from_another_flow_run(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, name="拒绝跨运行输出")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    attempt = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={"startup_mode": "CHAT"},
    ).json()["attempts"][0]
    other_run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    foreign_id = str(uuid4())
    with db_session_factory() as db:
        db.add(
            ArtifactVersion(
                id=foreign_id,
                flow_run_id=other_run["id"],
                producer_attempt_id=None,
                consumer_node_key=None,
                field_key="design",
                version_no=1,
                runtime_completion_event_id=None,
                artifact_type="URL",
                storage_key=None,
                uri="https://example.test/foreign-design",
                inline_content=None,
                content_hash="b" * 64,
                byte_size=35,
                mime_type="text/uri-list",
                source="HUMAN",
                metadata_json={},
            )
        )
        db.commit()

    rejected = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/manual-outputs",
        json={
            "expected_state_version": attempt["state_version"],
            "outputs": {"design": {"artifact_type": "URL", "artifact_id": foreign_id}},
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error"]["code"] == "MANUAL_OUTPUT_ARTIFACT_INVALID"


def test_session_only_file_output_is_copied_from_authorized_project(
    client, skill_capability, monkeypatch
):
    payload = asset_payload("人工文件产出节点")
    payload["inputs"][0]["data_type"] = "FILE"
    payload["outputs"][0]["data_type"] = "FILE"
    created = client.post("/api/v1/node-assets", json=payload)
    assert created.status_code == 201, created.text
    flow = create_flow(client, created.json()["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    attempt = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={"startup_mode": "CHAT"},
    ).json()["attempts"][0]

    escaped = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/manual-outputs",
        json={
            "expected_state_version": attempt["state_version"],
            "outputs": {
                "design": {
                    "artifact_type": "FILE",
                    "path": "/etc/passwd",
                }
            },
        },
    )
    assert escaped.status_code == 422, escaped.text
    assert escaped.json()["error"]["code"] == "FLOW_RUN_WORKSPACE_PATH_INVALID"

    monkeypatch.setattr(
        orchestration_service.agent_sessions.flow_node_workspace,
        "read_file",
        lambda *args, **kwargs: (b"frozen manual output", "text/markdown", "design.md"),
    )
    submitted = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/manual-outputs",
        json={
            "expected_state_version": attempt["state_version"],
            "outputs": {
                "design": {
                    "artifact_type": "FILE",
                    "path": "/runtime/workspace/project/design.md",
                }
            },
        },
    )
    assert submitted.status_code == 200, submitted.text
    artifact = submitted.json()["artifacts"][0]
    assert artifact["metadata"]["runtime_path"] == "/runtime/workspace/project/design.md"
    downloaded = client.get(f"/api/v1/artifact-versions/{artifact['id']}/content")
    assert downloaded.content == b"frozen manual output"


def test_human_start_freezes_selected_node_context_and_chat_starts_without_it(
    client, skill_capability
):
    asset = create_asset(client, skill_capability, name="可选 Context 节点")
    flow = create_flow(client, asset["id"])
    prompt_run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    prompt_started = client.post(
        f"/api/v1/flow-runs/{prompt_run['id']}/nodes/design_a/runs",
        json=prompt_node_start(
            input_urls={"prd": "https://example.test/selected-context-input"},
            agent_preset={
                "capability_version_ids": [],
                "node_context_enabled": True,
            },
        ),
    )
    assert prompt_started.status_code == 201, prompt_started.text
    prompt_attempt = prompt_started.json()["attempts"][0]
    assert prompt_attempt["context_ids"] == ["__node_context_prompt__"]

    snapshot_node = prompt_run["snapshots"][0]["definition"]["nodes"][0]
    filtered = orchestration_service._node_with_selected_context(
        snapshot_node, prompt_attempt["context_ids"]
    )
    assert filtered["asset"]["executor"]["context_prompt"] == "保留证据"
    assert (
        orchestration_service._node_with_selected_context(snapshot_node, [])["asset"]["executor"][
            "context_prompt"
        ]
        == ""
    )

    chat_run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    chat_started = client.post(
        f"/api/v1/flow-runs/{chat_run['id']}/nodes/design_a/runs",
        json={
            "startup_mode": "CHAT",
        },
    )
    assert chat_started.status_code == 201, chat_started.text
    assert chat_started.json()["attempts"][0]["context_ids"] == []


def test_attempt_detail_projects_context_frozen_on_first_agent_session(client, skill_capability):
    validated = client.post(
        "/api/v1/capability-imports/validate",
        json={
            "capability_type": "CONTEXT",
            "filename": "code-conventions.md",
            "content_base64": base64.b64encode("# 代码规范\n必须编写测试。\n".encode()).decode(),
        },
    )
    assert validated.status_code == 200, validated.text
    context = client.post(
        "/api/v1/capability-imports", json={"import_token": validated.json()["import_token"]}
    )
    assert context.status_code == 201, context.text
    context_capability = context.json()["capabilities"][0]

    asset = create_asset(client, skill_capability, name="首会话 Context 节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    started = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(
            input_urls={"prd": "https://example.test/first-session-context"},
            agent_preset={
                "capability_version_ids": [context_capability["capability_id"]],
                "node_context_enabled": False,
            },
        ),
    )
    assert started.status_code == 201, started.text
    attempt = started.json()["attempts"][0]

    confirmed = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/confirm-start",
        json={"expected_state_version": attempt["state_version"], "prompt": "按代码规范执行"},
        headers={"Idempotency-Key": "first-session-context-projection"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["frozen_session_contexts"] == [
        {
            "id": context_capability["capability_id"],
            "capability_key": "code-conventions",
            "digest": context_capability["normalized_config"]["digest"],
            "text": "# 代码规范\n必须编写测试。",
        }
    ]


def test_flow_run_rejects_ready_version_of_deleted_environment(
    client, db_session_factory, skill_capability
):
    asset = create_asset(client, skill_capability, name="软删环境运行节点")
    with db_session_factory() as db:
        environment = TerminalEnvironment(
            name="已删除环境不可创建运行",
            description="",
            base_image="flowweave-openhands-runtime:1",
            base_image_digest="sha256:" + "5" * 64,
        )
        db.add(environment)
        db.flush()
        version = EnvironmentVersion(
            environment_id=environment.id,
            version_no=1,
            state="READY",
            base_image_reference=environment.base_image,
            base_image_digest=environment.base_image_digest,
            image_reference="flowweave/environment-deleted-run:v1",
            image_digest="sha256:" + "6" * 64,
            manifest_json={},
        )
        db.add(version)
        db.flush()
        version_id = version.id
        db.delete(environment)
        db.commit()

    saved = client.post(
        "/api/v1/flows",
        json=flow_payload(asset["id"], environment_version_id=version_id),
    )
    assert saved.status_code == 201, saved.text
    response = client.post(
        f"/api/v1/flows/{saved.json()['id']}/runs",
        json={"environment_version_id": version_id},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "RUN_ENVIRONMENT_VERSION_INVALID"


def test_flow_run_rejects_ready_environment_without_runtime_provenance(
    client, db_session_factory, skill_capability
):
    asset = create_asset(client, skill_capability, name="不兼容环境运行节点")
    with db_session_factory() as db:
        environment = TerminalEnvironment(
            name="旧环境不可创建运行",
            description="",
            base_image="flowweave-openhands-runtime:1",
            base_image_digest="sha256:" + "7" * 64,
        )
        db.add(environment)
        db.flush()
        version = EnvironmentVersion(
            environment_id=environment.id,
            version_no=1,
            state="READY",
            base_image_reference=environment.base_image,
            base_image_digest=environment.base_image_digest,
            image_reference="flowweave/environment-legacy-run:v1",
            image_digest="sha256:" + "7" * 64,
            manifest_json={"schema_version": 1},
        )
        db.add(version)
        db.commit()
        environment_id = environment.id
        version_id = version.id

    listed = client.get(f"/api/v1/terminal-environments/{environment_id}").json()["versions"][0]
    assert "runtime_compatible" not in listed
    assert "runtime_incompatibility_reason" not in listed

    saved = client.post(
        "/api/v1/flows",
        json=flow_payload(asset["id"], environment_version_id=version_id),
    )
    assert saved.status_code == 201, saved.text
    response = client.post(
        f"/api/v1/flows/{saved.json()['id']}/runs",
        json={"environment_version_id": version_id},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "ENVIRONMENT_RUNTIME_INCOMPATIBLE"


def test_manual_completion_exposes_branches_and_merges_into_one_configurable_node_run(client):
    def create_graph_asset(name, inputs, outputs):
        response = client.post(
            "/api/v1/node-assets",
            json={
                "name": name,
                "inputs": inputs,
                "outputs": outputs,
                "executor": {"startup_prompt": f"执行{name}"},
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    source = create_graph_asset(
        "分支源节点",
        [],
        [
            {
                "field_key": "result",
                "display_name": "结果",
                "data_type": "URL",
                "template_url": "https://example.feishu.cn/docx/result-template",
            }
        ],
    )
    root = create_graph_asset("流程入口", [], [])
    merge = create_graph_asset(
        "汇聚节点",
        [
            {
                "field_key": "left",
                "display_name": "左输入",
                "data_type": "URL",
                "template_url": "https://example.feishu.cn/docx/left-template",
            },
            {
                "field_key": "right",
                "display_name": "右输入",
                "data_type": "URL",
                "template_url": "https://example.feishu.cn/docx/right-template",
            },
        ],
        [],
    )
    branch = create_graph_asset(
        "分支目标节点",
        [
            {
                "field_key": "input",
                "display_name": "输入",
                "data_type": "URL",
                "template_url": "https://example.feishu.cn/docx/input-template",
            }
        ],
        [],
    )
    created_flow = client.post(
        "/api/v1/flows",
        json={
            "name": "分支与汇聚流程",
            "environment_version_id": client.environment_version_id,
            "nodes": [
                {"instance_key": "root", "node_asset_id": root["id"]},
                {"instance_key": "source_a", "node_asset_id": source["id"]},
                {"instance_key": "source_b", "node_asset_id": source["id"]},
                {"instance_key": "merge", "node_asset_id": merge["id"]},
                {"instance_key": "branch", "node_asset_id": branch["id"]},
            ],
            "edges": [
                {"source_instance_key": "root", "target_instance_key": "source_a"},
                {"source_instance_key": "root", "target_instance_key": "source_b"},
                {"source_instance_key": "source_a", "target_instance_key": "merge"},
                {"source_instance_key": "source_b", "target_instance_key": "merge"},
                {"source_instance_key": "source_a", "target_instance_key": "branch"},
            ],
            "port_mappings": [
                {
                    "source_instance_key": "source_a",
                    "source_output_key": "result",
                    "target_instance_key": "merge",
                    "target_input_key": "left",
                },
                {
                    "source_instance_key": "source_b",
                    "source_output_key": "result",
                    "target_instance_key": "merge",
                    "target_input_key": "right",
                },
                {
                    "source_instance_key": "source_a",
                    "source_output_key": "result",
                    "target_instance_key": "branch",
                    "target_input_key": "input",
                },
            ],
        },
    )
    assert created_flow.status_code == 201, created_flow.text
    flow = created_flow.json()
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()

    def execute_and_accept(node_key, attempt):
        execution = client.post(
            f"/api/v1/node-attempts/{attempt['id']}/confirm-start",
            json={
                "expected_state_version": attempt["state_version"],
                "startup_mode": "PROMPT",
                "prompt": f"执行 {node_key}",
            },
            headers={"Idempotency-Key": f"execute-{node_key}"},
        )
        assert execution.status_code == 200, execution.text
        executed = execution.json()
        assert executed["state"] == "WAITING_ACCEPTANCE"
        accepted = client.post(
            f"/api/v1/node-attempts/{attempt['id']}/accept",
            json={"expected_state_version": executed["state_version"]},
            headers={"Idempotency-Key": f"accept-{node_key}"},
        )
        assert accepted.status_code == 200, accepted.text
        return executed, accepted.json()

    root_run = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/root/runs",
        json=prompt_node_start(artifact_ids={}),
    )
    assert root_run.status_code == 201, root_run.text
    _, after_root = execute_and_accept("root", root_run.json()["attempts"][0])
    reached = {
        item["flow_node_snapshot_key"]: item
        for item in after_root["node_runs"]
        if item["flow_node_snapshot_key"] in {"source_a", "source_b"}
    }
    assert set(reached) == {"source_a", "source_b"}
    assert all(item["attempts"][0]["state"] == "WAITING_INPUT" for item in reached.values())

    source_attempts = {}
    for node_key in ("source_a", "source_b"):
        activated = client.post(
            f"/api/v1/flow-runs/{run['id']}/nodes/{node_key}/runs",
            json=prompt_node_start(artifact_ids={}),
        )
        assert activated.status_code == 201, activated.text
        assert activated.json()["id"] == reached[node_key]["id"]
        source_attempts[node_key] = activated.json()["attempts"][0]

    source_a_execution, after_source_a = execute_and_accept("source_a", source_attempts["source_a"])
    merge_run = next(
        item for item in after_source_a["node_runs"] if item["flow_node_snapshot_key"] == "merge"
    )
    branch_run = next(
        item for item in after_source_a["node_runs"] if item["flow_node_snapshot_key"] == "branch"
    )
    assert merge_run["attempts"][0]["state"] == "WAITING_INPUT"
    assert [item["input_field_key"] for item in merge_run["attempts"][0]["input_bindings"]] == [
        "left"
    ]
    assert branch_run["attempts"][0]["state"] == "WAITING_INPUT"
    assert (
        branch_run["attempts"][0]["input_bindings"][0]["artifact_version_id"]
        == source_a_execution["artifacts"][0]["id"]
    )

    source_b_execution, after_source_b = execute_and_accept("source_b", source_attempts["source_b"])
    merge_runs = [
        item for item in after_source_b["node_runs"] if item["flow_node_snapshot_key"] == "merge"
    ]
    assert len(merge_runs) == 1
    merge_attempt = merge_runs[0]["attempts"][0]
    assert merge_attempt["state"] == "WAITING_INPUT"
    assert {
        item["input_field_key"]: item["artifact_version_id"]
        for item in merge_attempt["input_bindings"]
    } == {
        "left": source_a_execution["artifacts"][0]["id"],
        "right": source_b_execution["artifacts"][0]["id"],
    }
    configured_merge = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/merge/runs",
        json=prompt_node_start(
            artifact_ids={
                item["input_field_key"]: item["artifact_version_id"]
                for item in merge_attempt["input_bindings"]
            }
        ),
    )
    assert configured_merge.status_code == 201, configured_merge.text
    assert configured_merge.json()["id"] == merge_runs[0]["id"]
    assert configured_merge.json()["attempts"][0]["state"] == "WAITING_START_CONFIRMATION"

    refreshed = client.get(f"/api/v1/flow-runs/{run['id']}")
    assert refreshed.status_code == 200, refreshed.text
    node_keys = [item["flow_node_snapshot_key"] for item in refreshed.json()["node_runs"]]
    assert len(node_keys) == len(set(node_keys)) == 5


def test_manual_flow_definition_rejects_a_cycle_before_a_run_can_revisit_a_node(client):
    asset = client.post(
        "/api/v1/node-assets",
        json={
            "name": "循环节点",
            "inputs": [],
            "outputs": [],
            "executor": {"startup_prompt": "执行"},
        },
    ).json()
    flow = client.post(
        "/api/v1/flows",
        json={
            "name": "循环流程",
            "nodes": [
                {"instance_key": "first", "node_asset_id": asset["id"]},
                {"instance_key": "second", "node_asset_id": asset["id"]},
            ],
            "edges": [
                {"source_instance_key": "first", "target_instance_key": "second"},
                {"source_instance_key": "second", "target_instance_key": "first"},
            ],
        },
    )
    assert flow.status_code == 422, flow.text
    assert flow.json()["error"]["code"] == "FLOW_GRAPH_INVALID"
    assert flow.json()["error"]["message"] == "Flow direction graph cannot contain cycles"


def test_public_reads_and_writes_require_no_human_token(public_client):
    assert public_client.get("/api/v1/node-assets").status_code == 200
    created = public_client.post("/api/v1/node-directories", json={"name": "公开写入"})
    assert created.status_code == 201, created.text
    assert created.json()["name"] == "公开写入"


def test_flow_name_conflict_is_explicit_and_deleted_name_can_be_reused(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, "流程重名节点")
    original = create_flow(client, asset["id"])

    duplicate = client.post(
        "/api/v1/flows",
        json=flow_payload(
            asset["id"],
            name=original["name"],
            environment_version_id=client.environment_version_id,
        ),
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "FLOW_NAME_CONFLICT"
    assert "流程名称" in duplicate.json()["error"]["message"]

    assert client.delete(f"/api/v1/flows/{original['id']}").status_code == 204
    with db_session_factory() as db:
        assert db.get(FlowDefinition, original["id"]) is None

    recreated = client.post(
        "/api/v1/flows",
        json=flow_payload(
            asset["id"],
            name=original["name"],
            environment_version_id=client.environment_version_id,
        ),
    )
    assert recreated.status_code == 201, recreated.text


def test_flow_hard_delete_is_blocked_until_runs_are_deleted(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, "有关联运行流程节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()

    blocked = client.delete(f"/api/v1/flows/{flow['id']}")
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["code"] == "FLOW_IN_USE"
    assert blocked.json()["error"]["details"]["run_ids"] == [run["id"]]

    assert client.delete(f"/api/v1/flow-runs/{run['id']}").status_code == 204
    assert client.delete(f"/api/v1/flows/{flow['id']}").status_code == 204
    with db_session_factory() as db:
        assert db.get(FlowDefinition, flow["id"]) is None


def test_node_asset_delete_is_blocked_by_active_flow(client, skill_capability):
    asset = create_asset(client, skill_capability, "被流程引用节点")
    flow = create_flow(client, asset["id"])

    rejected = client.delete(f"/api/v1/node-assets/{asset['id']}")

    assert rejected.status_code == 409, rejected.text
    error = rejected.json()["error"]
    assert error["code"] == "NODE_ASSET_IN_USE"
    assert error["details"]["assets"] == [
        {
            "id": asset["id"],
            "name": asset["name"],
            "relation": "FLOW_NODE",
            "flows": [
                {
                    "id": flow["id"],
                    "name": flow["name"],
                    "reference_count": 2,
                }
            ],
        }
    ]
    assert any(item["id"] == asset["id"] for item in client.get("/api/v1/node-assets").json())
    persisted_flow = client.get(f"/api/v1/flows/{flow['id']}")
    assert persisted_flow.status_code == 200, persisted_flow.text
    assert {node["node_asset_id"] for node in persisted_flow.json()["nodes"]} == {asset["id"]}

    assert client.delete(f"/api/v1/flows/{flow['id']}").status_code == 204
    assert client.delete(f"/api/v1/node-assets/{asset['id']}").status_code == 204


def test_deleted_node_asset_name_can_be_reused_in_the_same_directory(
    client, skill_capability, db_session_factory
):
    directory = client.post(
        "/api/v1/node-directories",
        json={"name": "技术方案设计", "position": 0},
    ).json()
    payload = asset_payload("需求拆分", skill_capability)
    payload["directory_id"] = directory["id"]

    original = client.post("/api/v1/node-assets", json=payload)
    assert original.status_code == 201, original.text

    duplicate = client.post("/api/v1/node-assets", json=payload)
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "NODE_ASSET_NAME_CONFLICT"
    assert duplicate.json()["error"]["message"] == ("当前目录已存在同名节点资产，请使用其他名称。")

    original_id = original.json()["id"]
    assert client.delete(f"/api/v1/node-assets/{original_id}").status_code == 204

    recreated = client.post("/api/v1/node-assets", json=payload)
    assert recreated.status_code == 201, recreated.text
    assert recreated.json()["id"] != original_id
    with db_session_factory() as db:
        assert db.get(NodeAsset, original_id) is None


def test_node_asset_bulk_delete_deletes_unreferenced_and_reports_blocked(client, skill_capability):
    referenced = create_asset(client, skill_capability, "批删被引用节点")
    unreferenced = create_asset(client, skill_capability, "批删未引用节点")
    flow = create_flow(client, referenced["id"])

    deleted = client.request(
        "DELETE",
        "/api/v1/node-assets",
        json={"ids": [unreferenced["id"], referenced["id"]]},
    )

    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {
        "deleted_ids": [unreferenced["id"]],
        "blocked": [
            {
                "id": referenced["id"],
                "name": referenced["name"],
                "relation": "FLOW_NODE",
                "flows": [
                    {
                        "id": flow["id"],
                        "name": flow["name"],
                        "reference_count": 2,
                    }
                ],
            }
        ],
    }
    listed_ids = {item["id"] for item in client.get("/api/v1/node-assets").json()}
    assert referenced["id"] in listed_ids
    assert unreferenced["id"] not in listed_ids


def test_catalog_model_provider_and_optimistic_concurrency(client, skill_capability):
    directory = client.post(
        "/api/v1/node-directories", json={"name": "产品与需求", "position": 0}
    ).json()
    payload = asset_payload(skill=skill_capability)
    payload["directory_id"] = directory["id"]
    created = client.post("/api/v1/node-assets", json=payload).json()
    assert created["inputs"][0]["field_key"] == "prd"

    stale = deepcopy(payload)
    stale["row_version"] = 99
    conflict = client.put(f"/api/v1/node-assets/{created['id']}", json=stale)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "VERSION_CONFLICT"

    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "OpenAI 内部网关",
            "base_url": "https://models.example.test/v1",
            "api_key": "secret-value-1234",
            "models": [
                {"model_name": "gpt-5", "enabled": True, "is_default": True},
                {"model_name": "o4-mini", "enabled": True, "is_default": False},
            ],
        },
    ).json()
    assert provider["has_api_key"] is True
    assert provider["api_key_hint"] == "••••1234"
    assert "secret-value" not in str(provider)
    detail = client.get(f"/api/v1/model-providers/{provider['id']}")
    assert detail.status_code == 200
    assert detail.json()["row_version"] == provider["row_version"]


def test_models_frozen_by_agent_conversations_cannot_be_disabled(client, db_session_factory):
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "受控模型服务",
            "base_url": "https://models.example.test/v1",
            "api_key": "secret-key",
            "models": [
                {"model_name": "gpt-enabled", "enabled": True, "is_default": True},
                {"model_name": "gpt-disabled", "enabled": False, "is_default": False},
            ],
        },
    ).json()
    with db_session_factory() as db:
        from flowweave.modules.model_providers.application import service as model_providers

        model_providers.mark_provider_connection_state(db, provider["id"], "CONNECTED")
        db.commit()
    provider = client.get("/api/v1/model-providers").json()[0]
    assert provider["available_for_nodes"] is True
    assert provider["reference_node_count"] == 0

    binding_id = str(uuid4())
    with db_session_factory() as db:
        db.add(
            AgentConversationBinding(
                id=binding_id,
                runtime_session_id=str(uuid4()),
                host_kind="FLOW_NODE",
                host_id=str(uuid4()),
                conversation_scope_id=str(uuid4()),
                model_provider_id=provider["id"],
                model_name="gpt-enabled",
                openhands_conversation_id=str(uuid4()),
                display_title="冻结模型会话",
                create_idempotency_key=f"test-binding:{binding_id}",
            )
        )
        db.commit()

    listed = client.get("/api/v1/model-providers").json()[0]
    assert listed["reference_node_count"] == 1

    update = {
        "name": provider["name"],
        "base_url": provider["base_url"],
        "row_version": provider["row_version"],
        "models": [
            {"model_name": "gpt-enabled", "enabled": False, "is_default": False},
            {"model_name": "gpt-disabled", "enabled": True, "is_default": True},
        ],
    }
    conflict = client.put(f"/api/v1/model-providers/{provider['id']}", json=update)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "MODEL_PROVIDER_MODEL_IN_USE"
    assert "FlowRun 节点会话或自动运行" in conflict.json()["error"]["message"]
    assert "gpt-enabled" in conflict.json()["error"]["message"]

    with db_session_factory() as db:
        binding = db.get(AgentConversationBinding, binding_id)
        assert binding is not None
        db.delete(binding)
        db.commit()
    listed = client.get("/api/v1/model-providers").json()[0]
    assert listed["reference_node_count"] == 0


def test_removed_provider_model_repoints_workspace_sessions_to_primary_default(
    client, db_session_factory
):
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "被清理的模型服务",
            "base_url": "https://models.example.test/v1",
            "api_key": "secret-key",
            "models": [
                {"model_name": "gpt-keep", "enabled": True, "is_default": True},
                {"model_name": "gpt-remove", "enabled": True, "is_default": False},
            ],
        },
    ).json()
    replacement = client.post(
        "/api/v1/model-providers",
        json={
            "name": "主要模型服务",
            "base_url": "https://primary.example.test/v1",
            "api_key": "secret-key",
            "models": [{"model_name": "gpt-main", "enabled": True, "is_default": True}],
        },
    ).json()
    with db_session_factory() as db:
        from flowweave.modules.model_providers.application import service as model_providers

        model_providers.mark_provider_connection_state(db, replacement["id"], "CONNECTED")
        db.commit()
    assert client.post(f"/api/v1/model-providers/{replacement['id']}/primary").status_code == 200

    binding_id = str(uuid4())
    with db_session_factory() as db:
        db.add(
            AgentConversationBinding(
                id=binding_id,
                runtime_session_id=str(uuid4()),
                host_kind="AGENT_WORKSPACE",
                host_id=str(uuid4()),
                conversation_scope_id=str(uuid4()),
                model_provider_id=provider["id"],
                model_name="gpt-remove",
                reasoning_effort="high",
                fallback_models_json=[
                    {"model_provider_id": provider["id"], "model_name": "gpt-remove"},
                    {"model_provider_id": replacement["id"], "model_name": "gpt-main"},
                ],
                openhands_conversation_id=str(uuid4()),
                display_title="引用被移除模型的会话",
                create_idempotency_key=f"test-binding:{binding_id}",
            )
        )
        db.commit()

    update = {
        "name": provider["name"],
        "base_url": provider["base_url"],
        "row_version": provider["row_version"],
        "api_key": "secret-key",
        "models": [{"model_name": "gpt-keep", "enabled": True, "is_default": True}],
    }
    saved = client.put(f"/api/v1/model-providers/{provider['id']}", json=update)
    assert saved.status_code == 200, saved.text
    assert saved.json()["session_reconfigured"] >= 1

    with db_session_factory() as db:
        binding = db.get(AgentConversationBinding, binding_id)
        assert binding is not None
        assert binding.model_provider_id == replacement["id"]
        assert binding.model_name == "gpt-main"
        assert binding.reasoning_effort is None
        assert binding.fallback_models_json == [
            {"model_provider_id": replacement["id"], "model_name": "gpt-main"}
        ]


def test_removed_provider_model_clears_workspace_sessions_without_replacement(
    client, db_session_factory
):
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "唯一模型服务",
            "base_url": "https://models.example.test/v1",
            "api_key": "secret-key",
            "models": [
                {"model_name": "gpt-keep", "enabled": True, "is_default": True},
                {"model_name": "gpt-remove", "enabled": True, "is_default": False},
            ],
        },
    ).json()
    binding_id = str(uuid4())
    with db_session_factory() as db:
        db.add(
            AgentConversationBinding(
                id=binding_id,
                runtime_session_id=str(uuid4()),
                host_kind="AGENT_WORKSPACE",
                host_id=str(uuid4()),
                conversation_scope_id=str(uuid4()),
                model_provider_id=provider["id"],
                model_name="gpt-remove",
                openhands_conversation_id=str(uuid4()),
                display_title="无替代模型的会话",
                create_idempotency_key=f"test-binding:{binding_id}",
            )
        )
        db.commit()

    update = {
        "name": provider["name"],
        "base_url": provider["base_url"],
        "row_version": provider["row_version"],
        "api_key": "secret-key",
        "models": [{"model_name": "gpt-keep", "enabled": True, "is_default": True}],
    }
    saved = client.put(f"/api/v1/model-providers/{provider['id']}", json=update)
    assert saved.status_code == 200, saved.text

    with db_session_factory() as db:
        binding = db.get(AgentConversationBinding, binding_id)
        assert binding is not None
        assert binding.model_provider_id is None
        assert binding.model_name is None
        assert binding.reasoning_effort is None


def _create_model_provider(client, name: str) -> dict:
    response = client.post(
        "/api/v1/model-providers",
        json={
            "name": name,
            "base_url": "https://models.example.test/v1",
            "api_key": "secret-key",
            "models": [{"model_name": "gpt-delete", "enabled": True, "is_default": True}],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_api_key_runtime_provider_preserves_reasoning_effort(client, db_session_factory, settings):
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "推理强度运行时供应商",
            "base_url": "https://models.example.test/v1",
            "api_key": "secret-key",
            "models": [
                {
                    "model_name": "gpt-reasoning",
                    "enabled": True,
                    "is_default": True,
                }
            ],
        },
    )
    assert provider.status_code == 201, provider.text

    from flowweave.runtime.request import runtime_provider
    from flowweave.shared.models import ProviderModel
    from flowweave.shared.settings import settings_context

    node = {
        "asset": {
            "executor": {
                "model_provider_id": provider.json()["id"],
            }
        }
    }
    with settings_context(settings), db_session_factory() as db:
        model = db.scalar(
            select(ProviderModel).where(
                ProviderModel.provider_id == provider.json()["id"],
                ProviderModel.model_name == "gpt-reasoning",
            )
        )
        assert model is not None
        model.supported_reasoning_efforts = ["medium", "high"]
        db.commit()
        selected = runtime_provider(db, node, "gpt-reasoning", "high")

    assert selected.reasoning_effort == "high"


def test_model_provider_single_and_bulk_delete(client):
    first = _create_model_provider(client, "待单删模型服务")
    second = _create_model_provider(client, "待批删模型服务 A")
    third = _create_model_provider(client, "待批删模型服务 B")

    assert client.delete(f"/api/v1/model-providers/{first['id']}").status_code == 204
    assert {item["id"] for item in client.get("/api/v1/model-providers").json()} == {
        second["id"],
        third["id"],
    }

    deleted = client.request(
        "DELETE",
        "/api/v1/model-providers",
        json={"ids": [second["id"], third["id"]]},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {
        "deleted_ids": [second["id"], third["id"]],
        "blocked": [],
        "session_reconfigured": 0,
        "automatic_reconfigured": 0,
        "automatic_needs_model_configuration": 0,
    }
    assert client.get("/api/v1/model-providers").json() == []


def test_model_provider_bulk_delete_unbinds_referenced_sessions(client, db_session_factory):
    referenced = _create_model_provider(client, "被引用模型服务")
    unreferenced = _create_model_provider(client, "未引用模型服务")
    binding_id = str(uuid4())
    with db_session_factory() as db:
        db.add(
            AgentConversationBinding(
                id=binding_id,
                runtime_session_id=str(uuid4()),
                host_kind="FLOW_NODE",
                host_id=str(uuid4()),
                conversation_scope_id=str(uuid4()),
                model_provider_id=referenced["id"],
                model_name="gpt-delete",
                openhands_conversation_id=str(uuid4()),
                display_title="冻结供应商会话",
                create_idempotency_key=f"test-binding:{binding_id}",
            )
        )
        db.commit()

    deleted = client.request(
        "DELETE",
        "/api/v1/model-providers",
        json={"ids": [referenced["id"], unreferenced["id"]]},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {
        "deleted_ids": [referenced["id"], unreferenced["id"]],
        "blocked": [],
        "session_reconfigured": 1,
        "automatic_reconfigured": 0,
        "automatic_needs_model_configuration": 0,
    }
    assert client.get("/api/v1/model-providers").json() == []

    with db_session_factory() as db:
        binding = db.get(AgentConversationBinding, binding_id)
        assert binding is not None
        assert binding.model_provider_id is None
        assert binding.model_name is None
        assert binding.reasoning_effort is None


def test_api_key_provider_responses_protocol_reaches_runtime_and_title_snapshot(
    client, db_session_factory
):
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "Responses API Key 服务",
            "base_url": "https://models.example.test/v1",
            "api_key": "test-responses-key",
            "api_protocol": "RESPONSES",
            "models": [{"model_name": "gpt-responses", "enabled": True, "is_default": True}],
        },
    )
    assert provider.status_code == 201, provider.text
    assert provider.json()["api_protocol"] == "RESPONSES"

    from flowweave.modules.model_providers.application.service import title_provider_snapshot
    from flowweave.runtime.request import runtime_provider

    with db_session_factory() as db:
        snapshot = title_provider_snapshot(db, provider.json()["id"], "gpt-responses")
        runtime = runtime_provider(
            db,
            {"asset": {"executor": {"model_provider_id": provider.json()["id"]}}},
            "gpt-responses",
        )

    assert snapshot.protocol == "RESPONSES"
    assert runtime.api_protocol == "RESPONSES"


@pytest.mark.asyncio
async def test_model_discovery_performs_network_io_outside_database_transaction(
    monkeypatch, client, container
):
    import httpx

    from flowweave.modules.model_providers.presentation import router as provider_router
    from flowweave.shared.application.transactions import mark_uow_owned

    response = client.post(
        "/api/v1/model-providers",
        json={
            "name": "短事务模型服务",
            "base_url": "https://models.example.test/v1",
            "models": [{"model_name": "gpt-probe", "enabled": True, "is_default": True}],
        },
    )
    assert response.status_code == 201, response.text
    provider = response.json()
    transaction_states: list[bool] = []

    async with container.database.sessions() as session:
        mark_uow_owned(session.sync_session)

        async def probe(
            _client: httpx.AsyncClient,
            _snapshot: provider_router.service.ProviderConnectionSnapshot,
        ) -> list[str]:
            transaction_states.append(session.in_transaction())
            return ["gpt-probe"]

        monkeypatch.setattr(provider_router, "discover_provider_models", probe)
        models = await provider_router._discover(provider["id"], session, container)

    assert models == ["gpt-probe"]
    assert transaction_states == [False]


def test_model_provider_connection_test_reports_result_and_persists_failure(monkeypatch, client):
    from flowweave.modules.model_providers.presentation import router as provider_router
    from flowweave.shared.errors import DomainError

    provider = _create_model_provider(client, "连接测试模型服务")

    async def successful_probe(*_args):
        return ["gpt-one", "gpt-two"]

    monkeypatch.setattr(provider_router, "_discover", successful_probe)
    connected = client.post(f"/api/v1/model-providers/{provider['id']}/test")
    assert connected.status_code == 200, connected.text
    assert connected.json() == {"connection_state": "CONNECTED", "model_count": 2}
    assert client.get("/api/v1/model-providers").json()[0]["connection_state"] == "CONNECTED"

    async def failed_probe(*_args):
        raise DomainError("EXECUTOR_UNAVAILABLE", "model discovery failed", 503)

    monkeypatch.setattr(provider_router, "_discover", failed_probe)
    failed = client.post(f"/api/v1/model-providers/{provider['id']}/test")
    assert failed.status_code == 503, failed.text
    assert failed.json()["error"]["code"] == "EXECUTOR_UNAVAILABLE"
    assert client.get("/api/v1/model-providers").json()[0]["connection_state"] == "FAILED"


@pytest.mark.asyncio
async def test_model_provider_discovery_reports_expired_subscription_without_upstream_body():
    import httpx

    from flowweave.modules.model_providers.application.service import ProviderConnectionSnapshot
    from flowweave.modules.model_providers.infrastructure.client import discover_provider_models
    from flowweave.shared.errors import DomainError

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            text="Account subscription expired for account private-account-123",
        )

    snapshot = ProviderConnectionSnapshot(
        provider_id="provider-1",
        base_url="https://models.example.test/v1",
        headers={"Authorization": "Bearer configured-secret"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as upstream:
        with pytest.raises(DomainError) as caught:
            await discover_provider_models(upstream, snapshot)

    assert caught.value.code == "MODEL_PROVIDER_ENTITLEMENT_UNAVAILABLE"
    assert caught.value.status == 402
    assert "private-account-123" not in caught.value.message


@pytest.mark.asyncio
async def test_model_provider_discovery_distinguishes_bad_credentials_and_timeouts():
    import httpx

    from flowweave.modules.model_providers.application.service import ProviderConnectionSnapshot
    from flowweave.modules.model_providers.infrastructure.client import discover_provider_models
    from flowweave.shared.errors import DomainError

    snapshot = ProviderConnectionSnapshot(
        provider_id="provider-1",
        base_url="https://models.example.test/v1",
        headers={"Authorization": "Bearer configured-secret"},
    )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(401))
    ) as upstream:
        with pytest.raises(DomainError) as caught:
            await discover_provider_models(upstream, snapshot)
    assert (caught.value.code, caught.value.status) == ("MODEL_PROVIDER_CREDENTIAL_REJECTED", 422)

    async def timed_out(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("upstream timed out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timed_out)) as upstream:
        with pytest.raises(DomainError) as caught:
            await discover_provider_models(upstream, snapshot)
    assert caught.value.code == "MODEL_PROVIDER_CONNECTION_TIMEOUT"


@pytest.mark.asyncio
async def test_model_provider_budget_probe_supports_litellm_root_after_v1():
    import httpx

    from flowweave.modules.model_providers.application.service import ProviderConnectionSnapshot
    from flowweave.modules.model_providers.infrastructure.client import read_provider_budget

    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path == "/v1/key/info":
            return httpx.Response(404)
        assert request.headers["Authorization"] == "Bearer configured-secret"
        return httpx.Response(200, json={"info": {"spend": 300, "max_budget": 500}})

    snapshot = ProviderConnectionSnapshot(
        provider_id="provider-1",
        base_url="https://models.example.test/v1",
        headers={"Authorization": "Bearer configured-secret"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as upstream:
        result = await read_provider_budget(upstream, snapshot)

    assert requests == [
        "https://models.example.test/v1/key/info",
        "https://models.example.test/key/info",
    ]
    assert result == {
        "status": "AVAILABLE",
        "spend": 300.0,
        "max_budget": 500.0,
        "remaining": 200.0,
    }


def test_model_provider_budget_endpoint_is_read_only_and_safe(monkeypatch, client):
    from flowweave.modules.model_providers.presentation import router as provider_router

    provider = _create_model_provider(client, "预算模型服务")

    async def budget_probe(*_args):
        return {"status": "AVAILABLE", "spend": 300.0, "max_budget": 500.0, "remaining": 200.0}

    monkeypatch.setattr(provider_router, "_budget", budget_probe)
    response = client.get(f"/api/v1/model-providers/{provider['id']}/usage")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "AVAILABLE",
        "spend": 300.0,
        "max_budget": 500.0,
        "remaining": 200.0,
    }


def test_model_provider_preview_discovery_uses_unsaved_connection_without_persisting(
    monkeypatch, client
):
    from flowweave.modules.model_providers.presentation import router as provider_router

    captured = {}

    async def discover(_client, snapshot):
        captured["snapshot"] = snapshot
        return ["gpt-alpha", "gpt-beta"]

    monkeypatch.setattr(provider_router, "discover_provider_models", discover)
    response = client.post(
        "/api/v1/model-providers/discover-models",
        json={
            "base_url": "https://preview.example.test/v1/",
            "api_key": "preview-secret",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "models": ["gpt-alpha", "gpt-beta"],
        "protocols": {"gpt-alpha": "CHAT_COMPLETIONS", "gpt-beta": "CHAT_COMPLETIONS"},
    }
    snapshot = captured["snapshot"]
    assert snapshot.base_url == "https://preview.example.test/v1"
    assert snapshot.headers["Authorization"] == "Bearer preview-secret"
    assert client.get("/api/v1/model-providers").json() == []
    assert "preview-secret" not in response.text


def test_model_provider_preview_discovery_can_reuse_saved_api_key(monkeypatch, client):
    from flowweave.modules.model_providers.presentation import router as provider_router

    provider = _create_model_provider(client, "复用凭据模型服务")
    captured = {}

    async def discover(_client, snapshot):
        captured["snapshot"] = snapshot
        return ["gpt-reused"]

    monkeypatch.setattr(provider_router, "discover_provider_models", discover)
    response = client.post(
        "/api/v1/model-providers/discover-models",
        json={
            "base_url": "https://changed.example.test/v1",
            "provider_id": provider["id"],
        },
    )

    assert response.status_code == 200, response.text
    snapshot = captured["snapshot"]
    assert snapshot.base_url == "https://changed.example.test/v1"
    assert snapshot.headers["Authorization"] == "Bearer secret-key"


def test_codex_oauth_device_flow_encrypts_tokens_and_never_returns_them(
    monkeypatch, client, db_session_factory
):
    from flowweave.modules.model_providers.infrastructure.codex_oauth import (
        CodexModelProfile,
        DeviceAuthorization,
        OAuthTokens,
    )
    from flowweave.modules.model_providers.presentation import router as provider_router
    from flowweave.shared.models import ModelProvider

    created = client.post(
        "/api/v1/model-providers",
        json={
            "name": "Codex 订阅",
            "auth_type": "CODEX_OAUTH",
            "base_url": "",
            "models": [],
        },
    )
    assert created.status_code == 201, created.text
    provider = created.json()
    assert provider["auth_type"] == "CODEX_OAUTH"
    assert provider["oauth_connected"] is False

    async def start_device(_client):
        return DeviceAuthorization(
            device_auth_id="internal-device-id",
            user_code="ABCD-EFGH",
            interval=5,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )

    monkeypatch.setattr(provider_router, "request_device_authorization", start_device)
    started = client.post(f"/api/v1/model-providers/{provider['id']}/oauth/device/start")
    assert started.status_code == 200, started.text
    assert started.json()["user_code"] == "ABCD-EFGH"
    assert "internal-device-id" not in started.text

    async def finish_device(_client, device_auth_id, user_code):
        assert device_auth_id == "internal-device-id"
        assert user_code == "ABCD-EFGH"
        return OAuthTokens(
            access_token="secret-access-token",
            refresh_token="secret-refresh-token",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            account_id="account-123",
            email="developer@example.test",
        )

    monkeypatch.setattr(provider_router, "poll_device_authorization", finish_device)

    async def discover_account_models(*_args):
        return [
            CodexModelProfile("gpt-5.4", "medium", ("low", "medium", "high")),
            CodexModelProfile("gpt-5.6-sol", "high", ("low", "medium", "high", "xhigh")),
            CodexModelProfile("gpt-5.6-terra", "medium", ("low", "medium", "high")),
        ]

    monkeypatch.setattr(provider_router, "discover_codex_model_profiles", discover_account_models)
    completed = client.post(f"/api/v1/model-providers/{provider['id']}/oauth/device/poll")
    assert completed.status_code == 200, completed.text
    assert completed.json() == {
        "state": "CONNECTED",
        "connected": True,
        "account_email": "developer@example.test",
        "model_count": 3,
        "model_sync_error": None,
    }
    assert "secret-access-token" not in completed.text
    assert "secret-refresh-token" not in completed.text

    listed = client.get("/api/v1/model-providers").json()[0]
    assert listed["oauth_connected"] is True
    assert listed["available_for_nodes"] is True
    assert listed["available_for_prompt_gates"] is True
    assert [model["model_name"] for model in listed["models"]] == [
        "gpt-5.4",
        "gpt-5.6-sol",
        "gpt-5.6-terra",
    ]
    sol = next(model for model in listed["models"] if model["model_name"] == "gpt-5.6-sol")
    assert sol["default_reasoning_effort"] == "high"
    assert sol["supported_reasoning_efforts"] == ["low", "medium", "high", "xhigh"]
    assert "secret-access-token" not in str(listed)
    assert "secret-refresh-token" not in str(listed)

    with db_session_factory() as db:
        stored = db.get(ModelProvider, provider["id"])
        assert stored is not None
        assert stored.encrypted_oauth_access_token != b"secret-access-token"
        assert stored.encrypted_oauth_refresh_token != b"secret-refresh-token"

    monkeypatch.setattr(provider_router, "_discover_codex", discover_account_models)
    discovered = client.post(f"/api/v1/model-providers/{provider['id']}/discover-models")
    assert discovered.status_code == 200, discovered.text
    discovered_payload = discovered.json()
    assert discovered_payload["models"] == [
        "gpt-5.4",
        "gpt-5.6-sol",
        "gpt-5.6-terra",
    ]
    assert discovered_payload["provider"]["row_version"] > listed["row_version"]

    tested = client.post(f"/api/v1/model-providers/{provider['id']}/test")
    assert tested.status_code == 200, tested.text
    assert tested.json() == {"connection_state": "CONNECTED", "model_count": 3}


@pytest.mark.asyncio
async def test_codex_model_discovery_uses_account_headers_and_parses_slugs():
    from flowweave.modules.model_providers.infrastructure.codex_oauth import (
        discover_codex_models,
    )

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization")
        captured["account_id"] = request.headers.get("ChatGPT-Account-ID")
        captured["originator"] = request.headers.get("Originator")
        return httpx.Response(
            200,
            json={
                "models": [
                    {"slug": "gpt-5.6-sol"},
                    {"id": "gpt-5.4"},
                    {"slug": "codex-auto-review"},
                    {"name": "gpt-5.5"},
                    {"slug": "gpt-5.6-sol"},
                    {"slug": "future-codex-model"},
                    {"display_name": "ignored-without-id"},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as upstream:
        models = await discover_codex_models(upstream, "access-token", "account-123")

    assert models == ["gpt-5.4", "gpt-5.5", "gpt-5.6-sol"]
    assert captured["url"] == (
        "https://chatgpt.com/backend-api/codex/models?client_version=0.144.1"
    )
    assert captured["authorization"] == "Bearer access-token"
    assert captured["account_id"] == "account-123"
    assert captured["originator"] == "codex_cli_rs"


def test_api_key_provider_rejects_codex_oauth_endpoints(client):
    provider = _create_model_provider(client, "普通 API Key 服务")
    status = client.get(f"/api/v1/model-providers/{provider['id']}/oauth/status")
    assert status.status_code == 409
    disconnected = client.delete(f"/api/v1/model-providers/{provider['id']}/oauth")
    assert disconnected.status_code == 409


def test_full_product_run_attempt_revision_snapshot_and_lineage(client, skill_capability):
    asset = create_asset(client, skill_capability)
    flow = create_flow(client, asset["id"])
    started = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "environment_version_id": client.environment_version_id,
            "name": "Run #验收",
        },
    )
    assert started.status_code == 201, started.text
    run = started.json()
    input_artifact = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.feishu.cn/docx/prd-v1",
        },
    )
    assert input_artifact.status_code == 201, input_artifact.text
    activated = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(
            artifact_ids={"prd": input_artifact.json()["id"]},
        ),
    )
    assert activated.status_code == 201, activated.text
    first = activated.json()
    run = client.get(f"/api/v1/flow-runs/{run['id']}").json()
    attempt1 = first["attempts"][0]
    assert attempt1["state"] == "WAITING_START_CONFIRMATION"
    assert attempt1["gate_evaluations"] == []
    assert attempt1["input_bindings"][0]["artifact_version_id"] == run["artifacts"][0]["id"]

    summary = client.get("/api/v1/flow-runs").json()[0]
    assert summary["active_snapshot_version"] == 1
    assert "has_pending_action" not in summary
    assert "progress" not in summary
    assert "runtime_resource" not in summary
    assert summary["runtime_status"] == "STARTING"
    assert summary["runtime_write_available"] is False
    assert summary["runtime_message"] is None
    assert summary["updated_at"] >= summary["started_at"]
    resource = client.get(f"/api/v1/flow-runs/{run['id']}/runtime/resource")
    assert resource.status_code == 200, resource.text
    assert resource.json() == {"flow_run_id": run["id"], "resource": None}

    execution = client.post(
        f"/api/v1/node-attempts/{attempt1['id']}/confirm-start",
        json={
            "expected_state_version": attempt1["state_version"],
            "startup_mode": "PROMPT",
            "prompt": "生成首轮方案",
        },
        headers={"Idempotency-Key": "confirm-first"},
    )
    assert execution.status_code == 200, execution.text
    attempt1 = execution.json()
    assert attempt1["state"] == "WAITING_ACCEPTANCE"
    assert attempt1["startup_mode"] == "PROMPT"
    assert attempt1["startup_capability_key"] is None
    assert attempt1["artifacts"][0]["field_key"] == "design"
    assert attempt1["artifacts"][0]["artifact_type"] == "URL"
    assert attempt1["artifacts"][0]["uri"] == "https://example.test/outputs/design"
    assert "url" not in attempt1["output_targets"]["design"]
    assert attempt1["artifacts"][0]["inline_content"] is None
    assert attempt1["gate_evaluations"] == []

    rejected = client.post(
        f"/api/v1/node-attempts/{attempt1['id']}/reject",
        json={
            "reason": "补充恢复策略",
            "copy_input_bindings": True,
            "expected_state_version": attempt1["state_version"],
        },
        headers={"Idempotency-Key": "reject-first"},
    )
    assert rejected.status_code == 200, rejected.text
    attempt2 = rejected.json()
    assert attempt2["attempt_no"] == 2
    assert attempt2["state"] == "WAITING_START_CONFIRMATION"
    assert attempt2["snapshot_id"] == attempt1["snapshot_id"]
    assert (
        attempt2["input_bindings"][0]["artifact_version_id"]
        == attempt1["input_bindings"][0]["artifact_version_id"]
    )

    # Edit definition, then sync creates v2 without changing existing attempts.
    changed = flow_payload(asset["id"], environment_version_id=client.environment_version_id)
    changed["row_version"] = flow["row_version"]
    changed["description"] = "同步后的流程定义"
    updated = client.put(f"/api/v1/flows/{flow['id']}", json=changed)
    assert updated.status_code == 200, updated.text
    synced = client.post(
        f"/api/v1/flow-runs/{run['id']}/sync-snapshot",
        json={"expected_active_version": 1},
        headers={"Idempotency-Key": "sync-v2"},
    ).json()
    assert synced["active_snapshot_version"] == 2
    preserved = next(x for x in synced["node_runs"][0]["attempts"] if x["attempt_no"] == 1)
    assert preserved["snapshot_id"] == attempt1["snapshot_id"]

    second_execution = client.post(
        f"/api/v1/node-attempts/{attempt2['id']}/confirm-start",
        json={"expected_state_version": attempt2["state_version"]},
        headers={"Idempotency-Key": "confirm-second"},
    ).json()
    assert second_execution["state"] == "WAITING_ACCEPTANCE"
    accepted = client.post(
        f"/api/v1/node-attempts/{attempt2['id']}/accept",
        json={"expected_state_version": second_execution["state_version"]},
        headers={"Idempotency-Key": "accept-second"},
    )
    assert accepted.status_code == 200, accepted.text
    run = accepted.json()
    assert len(run["node_runs"]) == 2
    downstream = run["node_runs"][1]
    assert downstream["flow_node_snapshot_key"] == "design_b"
    assert downstream["attempts"][0]["state"] == "WAITING_INPUT"
    assert downstream["attempts"][0]["snapshot_id"] == synced["active_snapshot_id"]
    assert (
        downstream["attempts"][0]["input_bindings"][0]["artifact_version_id"]
        == second_execution["artifacts"][0]["id"]
    )
    replayed = client.post(
        f"/api/v1/node-attempts/{attempt2['id']}/accept",
        json={"expected_state_version": second_execution["state_version"]},
        headers={"Idempotency-Key": "accept-second"},
    )
    assert replayed.status_code == 200, replayed.text
    assert len(replayed.json()["node_runs"]) == 2
    assert [item["flow_node_snapshot_key"] for item in replayed.json()["node_runs"]].count(
        "design_b"
    ) == 1

    events = client.get(f"/api/v1/flow-runs/{run['id']}/event-history").json()
    assert [x["cursor"] for x in events] == sorted(x["cursor"] for x in events)
    expected_events = {
        "SNAPSHOT_SYNCED",
        "NODE_RUN_COMPLETED",
        "DOWNSTREAM_NODE_AVAILABLE",
        "ARTIFACT_VERSION_CREATED",
    }
    assert expected_events <= {x["event_type"] for x in events}


def test_any_node_can_start_without_upstream_completion(client, skill_capability):
    asset = create_asset(client, skill_capability)
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    manual = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_b/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.feishu.cn/docx/manual-input",
        },
    ).json()
    activated = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_b/runs",
        json=prompt_node_start(artifact_ids={"prd": manual["id"]}),
    )
    assert activated.status_code == 201, activated.text
    assert activated.json()["attempts"][0]["state"] == "WAITING_START_CONFIRMATION"
    assert activated.json()["flow_node_snapshot_key"] == "design_b"
    assert run["node_runs"] == []


def test_node_input_bindings_reject_unknown_ports_and_other_run_artifacts(client, skill_capability):
    asset = create_asset(client, skill_capability)
    flow = create_flow(client, asset["id"])
    first_run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    second_run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    artifact = client.post(
        f"/api/v1/flow-runs/{first_run['id']}/nodes/design_a/input-artifacts",
        json={
            "field_key": "prd",
            "artifact_type": "URL",
            "uri": "https://example.feishu.cn/docx/strict-input",
        },
    ).json()

    unknown = client.post(
        f"/api/v1/flow-runs/{first_run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"unknown": artifact["id"]}),
    )
    assert unknown.status_code == 422, unknown.text
    assert unknown.json()["error"]["code"] == "INPUT_BINDING_INVALID"
    assert unknown.json()["error"]["details"]["fields"] == ["unknown"]

    cross_node = client.post(
        f"/api/v1/flow-runs/{first_run['id']}/nodes/design_b/runs",
        json=prompt_node_start(artifact_ids={"prd": artifact["id"]}),
    )
    assert cross_node.status_code == 422, cross_node.text
    assert cross_node.json()["error"]["code"] == "INPUT_BINDING_INVALID"

    cross_run = client.post(
        f"/api/v1/flow-runs/{second_run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"prd": artifact["id"]}),
    )
    assert cross_run.status_code == 422, cross_run.text
    assert cross_run.json()["error"]["code"] == "INPUT_BINDING_INVALID"
    assert cross_run.json()["error"]["details"]["field"] == "prd"


def test_lark_artifact_content_redirects_to_external_document(client, skill_capability):
    asset = create_asset(client, skill_capability, "产物内容节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    external = client.post(
        f"/api/v1/flow-runs/{run['id']}/artifacts",
        json={
            "field_key": "notes",
            "artifact_type": "URL",
            "uri": "https://example.feishu.cn/docx/manual-notes",
        },
    ).json()
    preview = client.get(f"/api/v1/artifact-versions/{external['id']}/content")
    assert preview.status_code == 409
    assert preview.json()["error"]["code"] == "ARTIFACT_EXTERNAL"
    assert preview.json()["error"]["details"]["uri"] == external["uri"]


def test_human_artifact_can_be_named_and_removed_until_bound(client, skill_capability):
    asset = create_asset(client, skill_capability, "人工文档管理节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    first = client.post(
        f"/api/v1/flow-runs/{run['id']}/artifacts",
        json={
            "field_key": "prd",
            "uri": "https://example.feishu.cn/docx/named-input",
            "metadata": {"display_name": "支付改版需求文档", "source": "HUMAN_INPUT"},
        },
    )
    assert first.status_code == 201, first.text
    artifact = first.json()
    assert artifact["metadata"]["display_name"] == "支付改版需求文档"
    removed = client.delete(f"/api/v1/flow-runs/{run['id']}/artifacts/{artifact['id']}")
    assert removed.status_code == 204, removed.text
    assert artifact["id"] not in {
        item["id"] for item in client.get(f"/api/v1/flow-runs/{run['id']}").json()["artifacts"]
    }

    bound = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/input-artifacts",
        json={"field_key": "prd", "uri": "https://example.feishu.cn/docx/bound-input"},
    ).json()
    activated = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json=prompt_node_start(artifact_ids={"prd": bound["id"]}),
    )
    assert activated.status_code == 201, activated.text
    blocked = client.delete(f"/api/v1/flow-runs/{run['id']}/artifacts/{bound['id']}")
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["code"] == "ARTIFACT_DELETE_BLOCKED"
    assert blocked.json()["error"]["details"]["binding_count"] == 1


def test_resource_deletion_preserves_history_and_hard_deletes_run_dependencies(
    client, skill_capability, db_session_factory, settings, container
):
    asset = create_asset(client, skill_capability, "删除语义节点")
    flow = create_flow(client, asset["id"])
    started = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "environment_version_id": client.environment_version_id,
            "name": "待删除运行",
            "flow_node_key": "design_a",
            "artifacts": [
                {
                    "field_key": "prd",
                    "artifact_type": "URL",
                    "uri": "https://example.feishu.cn/docx/deletion-input",
                }
            ],
        },
    )
    assert started.status_code == 201, started.text
    run = started.json()
    attempt = run["node_runs"][0]["attempts"][0]
    artifact = next(item for item in run["artifacts"] if item["field_key"] == "prd")
    assert artifact["storage_key"] is None
    assert artifact["uri"] == "https://example.feishu.cn/docx/deletion-input"

    workspace = Path(attempt["workspace_ref"])
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "execution.log").write_text("temporary workspace")
    task_id = "delete-run-task"
    with db_session_factory() as db:
        runtime_session_id = db.scalar(
            select(FlowRunRuntime.id).where(FlowRunRuntime.flow_run_id == run["id"])
        )
        assert runtime_session_id is not None
        directory = AgentWorkDirectory(
            flow_run_id=run["id"],
            node_attempt_id=attempt["id"],
            display_name="删除测试工作目录",
        )
        db.add(directory)
        db.flush()
        directory_version = AgentWorkDirectoryVersion(
            work_directory_id=directory.id,
            version=1,
            working_path=".",
        )
        db.add(directory_version)
        db.flush()
        db.add(
            AgentWorkDirectoryPath(
                version_id=directory_version.id,
                relative_path=".",
                position=0,
            )
        )
        conversation = AgentConversationBinding(
            runtime_session_id=runtime_session_id,
            host_kind="FLOW_NODE",
            host_id=run["id"],
            conversation_scope_id=run["id"],
            flow_run_id=run["id"],
            node_run_id=attempt["node_run_id"],
            node_attempt_id=attempt["id"],
            work_directory_version_id=directory_version.id,
            working_directory="/runtime/workspace/project",
            openhands_conversation_id=str(uuid4()),
            lifecycle="ACTIVE",
            create_idempotency_key=f"delete-run-binding:{attempt['id']}",
        )
        db.add(conversation)
        db.flush()
        conversation_id = conversation.id
        db.add_all(
            [
                AgentConversationCapability(
                    binding_id=conversation_id,
                    capability_version_id=skill_capability["capability_id"],
                    capability_type=skill_capability["capability_type"],
                    capability_key=skill_capability["capability_key"],
                    digest="d" * 64,
                    position=0,
                ),
                AgentConversationMessageAttachment(
                    binding_id=conversation_id,
                    event_id="deletion-test-event",
                    content="删除时清理",
                    filename="deletion-test.txt",
                    mime_type="text/plain",
                    byte_size=18,
                    path="/runtime/workspace/project/deletion-test.txt",
                ),
                AgentConversationCommand(
                    workspace_id=None,
                    host_kind="FLOW_NODE",
                    host_id=run["id"],
                    binding_id=conversation_id,
                    command_type="RENAME",
                    idempotency_key=f"delete-run-command:{conversation_id}",
                    state="SUCCEEDED",
                    attempt_count=1,
                ),
            ]
        )
        confirmation_id = str(uuid4())
        db.add(
            RuntimeConfirmationApproval(
                id=confirmation_id,
                flow_run_conversation_binding_id=conversation_id,
                attempt_id=attempt["id"],
                pending_actions_digest="e" * 64,
                pending_actions_json=[{"tool_name": "shell"}],
                risk_summary_json=[],
                action_count=1,
                state="CANCELLED",
                state_version=1,
            )
        )
        db.add(
            BackgroundTask(
                id=task_id,
                task_type="POLL_RUNTIME",
                aggregate_type="ATTEMPT",
                aggregate_id=attempt["id"],
                idempotency_key=f"delete-run-task:{attempt['id']}",
            )
        )
        db.commit()

    blocked_flow = client.delete(f"/api/v1/flows/{flow['id']}")
    assert blocked_flow.status_code == 409, blocked_flow.text
    assert blocked_flow.json()["error"]["code"] == "FLOW_IN_USE"
    assert blocked_flow.json()["error"]["details"]["run_ids"] == [run["id"]]
    assert client.delete(f"/api/v1/node-assets/{asset['id']}").status_code == 409

    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}")
    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/v1/flow-runs/{run['id']}").status_code == 404
    assert all(item["id"] != run["id"] for item in client.get("/api/v1/flow-runs").json())
    assert not workspace.exists()
    assert client.delete(f"/api/v1/flows/{flow['id']}").status_code == 204
    assert client.delete(f"/api/v1/node-assets/{asset['id']}").status_code == 204

    with db_session_factory() as db:
        assert db.get(FlowDefinition, flow["id"]) is None
        assert db.get(NodeAsset, asset["id"]) is None
        assert db.get(FlowRun, run["id"]) is None
        assert db.get(BackgroundTask, task_id) is None
        assert (
            db.scalars(select(RunSnapshot).where(RunSnapshot.flow_run_id == run["id"])).all() == []
        )
        assert db.scalars(select(NodeRun).where(NodeRun.flow_run_id == run["id"])).all() == []
        assert (
            db.scalars(
                select(ArtifactVersion).where(ArtifactVersion.flow_run_id == run["id"])
            ).all()
            == []
        )
        assert (
            db.scalars(select(HumanAction).where(HumanAction.flow_run_id == run["id"])).all() == []
        )
        assert db.scalars(select(RunEvent).where(RunEvent.flow_run_id == run["id"])).all() == []
        assert db.get(NodeAttempt, attempt["id"]) is None
        assert db.get(AgentWorkDirectory, directory.id) is None
        assert db.get(AgentWorkDirectoryVersion, directory_version.id) is None
        assert (
            db.scalars(
                select(AgentWorkDirectoryPath).where(
                    AgentWorkDirectoryPath.version_id == directory_version.id
                )
            ).all()
            == []
        )
        assert db.get(AgentConversationBinding, conversation_id) is None
        assert db.get(RuntimeConfirmationApproval, confirmation_id) is None
        assert (
            db.scalars(
                select(AgentConversationCapability).where(
                    AgentConversationCapability.binding_id == conversation_id
                )
            ).all()
            == []
        )
        assert (
            db.scalars(
                select(AgentConversationMessageAttachment).where(
                    AgentConversationMessageAttachment.binding_id == conversation_id
                )
            ).all()
            == []
        )
        assert (
            db.scalars(
                select(AgentConversationCommand).where(
                    AgentConversationCommand.binding_id == conversation_id
                )
            ).all()
            == []
        )
        assert (
            db.scalars(
                select(AttemptInputBinding).where(AttemptInputBinding.attempt_id == attempt["id"])
            ).all()
            == []
        )
        assert (
            db.scalars(
                select(GateEvaluation).where(GateEvaluation.attempt_id == attempt["id"])
            ).all()
            == []
        )


def test_hard_delete_uses_flow_run_runtime_lifecycle_not_attempt_cancel(
    client, skill_capability, db_session_factory, monkeypatch
):
    asset = create_asset(client, skill_capability, "运行时清理容错节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "flow_node_key": "design_a",
            "environment_version_id": client.environment_version_id,
        },
    ).json()
    attempt = run["node_runs"][0]["attempts"][0]
    cancelled = client.post(f"/api/v1/flow-runs/{run['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text

    with db_session_factory() as db:
        stored_attempt = db.get(NodeAttempt, attempt["id"])
        assert stored_attempt is not None
        stored_attempt.runtime_job_id = "unavailable-runtime-job"
        stored_attempt.conversation_id = "unavailable-runtime-conversation"
        stored_attempt.runtime_adapter = "mock"
        db.commit()

    cleanup_calls = []

    def unavailable(handle):
        cleanup_calls.append(handle)
        raise DomainError("EXECUTOR_UNAVAILABLE", "Runtime is unavailable", 503)

    monkeypatch.setattr(client.app.state.container.runtime, "cancel", unavailable)
    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}")

    assert deleted.status_code == 204, deleted.text
    assert cleanup_calls == []
    assert client.get(f"/api/v1/flow-runs/{run['id']}").status_code == 404


def test_hard_delete_ignores_stale_node_conversation_without_active_runtime(
    client, skill_capability, db_session_factory, monkeypatch
):
    asset = create_asset(client, skill_capability, "失效会话删除节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "flow_node_key": "design_a",
            "environment_version_id": client.environment_version_id,
        },
    ).json()
    attempt = run["node_runs"][0]["attempts"][0]

    with db_session_factory() as db:
        runtime_session_id = db.scalar(
            select(FlowRunRuntime.id).where(FlowRunRuntime.flow_run_id == run["id"])
        )
        assert runtime_session_id is not None
        binding = AgentConversationBinding(
            runtime_session_id=runtime_session_id,
            host_kind="FLOW_NODE",
            host_id=run["id"],
            conversation_scope_id=attempt["id"],
            flow_run_id=run["id"],
            node_run_id=attempt["node_run_id"],
            node_attempt_id=attempt["id"],
            openhands_conversation_id=str(uuid4()),
            lifecycle="ACTIVE",
            create_idempotency_key=f"stale-runtime-binding:{attempt['id']}",
        )
        db.add(binding)
        db.commit()
        binding_id = binding.id

    def stale_runtime(*_args, **_kwargs):
        raise DomainError(
            "RUNTIME_SESSION_NOT_ACTIVE",
            "The Node Attempt has no active Agent Server generation",
            409,
        )

    monkeypatch.setattr(
        "flowweave.modules.agent_sessions.application.flow_node_conversations.active_runtime_handle",
        stale_runtime,
    )

    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}")

    assert deleted.status_code == 204, deleted.text
    assert client.get(f"/api/v1/flow-runs/{run['id']}").status_code == 404
    with db_session_factory() as db:
        assert db.get(AgentConversationBinding, binding_id) is None


def test_cancelled_manual_node_run_keeps_parent_active_and_allows_fresh_same_node(
    client, skill_capability
):
    asset = create_asset(client, skill_capability, "取消后重新运行节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    first = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={
            "startup_mode": "CHAT",
            "agent_preset": {
                "capability_version_ids": [],
                "node_context_enabled": False,
            },
        },
    ).json()
    attempt = first["attempts"][0]

    cancelled = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/cancel",
        json={"expected_state_version": attempt["state_version"]},
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["runtime_phase"] == "CANCELLED"
    assert client.get(f"/api/v1/flow-runs/{run['id']}").json()["state"] == "ACTIVE"

    second = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={
            "startup_mode": "CHAT",
            "agent_preset": {
                "capability_version_ids": [],
                "node_context_enabled": False,
            },
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["id"] != first["id"]


def test_delete_unstarted_manual_node_run_preserves_runtime_and_restores_neutral_graph(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, "删除单节点运行记录")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    created = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_a/runs",
        json={
            "startup_mode": "CHAT",
            "agent_preset": {
                "capability_version_ids": [],
                "node_context_enabled": False,
            },
        },
    ).json()
    assert created["attempts"][0]["state"] == "WAITING_START_CONFIRMATION"
    assert created["attempts"][0]["runtime_phase"] is None
    record_workspace = Path(created["attempts"][0]["workspace_ref"])
    nested_output = record_workspace / "nested" / "outputs" / "report.txt"
    nested_output.parent.mkdir(parents=True)
    nested_output.write_text("record-owned output", encoding="utf-8")
    assert nested_output.is_file()

    with db_session_factory() as db:
        runtime_id = db.scalar(
            select(FlowRunRuntime.id).where(FlowRunRuntime.flow_run_id == run["id"])
        )
        assert runtime_id is not None

    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}/nodes/{created['id']}")
    assert deleted.status_code == 202, deleted.text
    app_container = client.app.state.container
    with (
        settings_context(app_container.settings),
        runtime_context(app_container.runtime),
        artifact_store_context(app_container.artifact_store),
        db_session_factory() as db,
    ):
        orchestration_service.process_delete_node_run_record(db, created["id"], run["id"])
    assert not record_workspace.exists()
    detail = client.get(f"/api/v1/flow-runs/{run['id']}").json()
    assert detail["state"] == "ACTIVE"
    assert detail["node_runs"] == []
    with db_session_factory() as db:
        assert (
            db.scalar(select(FlowRunRuntime.id).where(FlowRunRuntime.flow_run_id == run["id"]))
            == runtime_id
        )

    other = client.post(
        f"/api/v1/flow-runs/{run['id']}/nodes/design_b/runs",
        json={
            "startup_mode": "CHAT",
            "agent_preset": {
                "capability_version_ids": [],
                "node_context_enabled": False,
            },
        },
    )
    assert other.status_code == 201, other.text
    assert other.json()["flow_node_snapshot_key"] == "design_b"


def test_delete_waiting_input_manual_node_run_without_cancellation(
    client, skill_capability, db_session_factory
):
    asset = create_asset(client, skill_capability, "删除待输入记录")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()
    waiting_record = run["node_runs"][0]
    waiting_attempt = waiting_record["attempts"][0]
    assert waiting_attempt["state"] == "WAITING_INPUT"
    assert waiting_attempt["runtime_phase"] is None

    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}/nodes/{waiting_record['id']}")
    assert deleted.status_code == 202, deleted.text
    app_container = client.app.state.container
    with (
        settings_context(app_container.settings),
        runtime_context(app_container.runtime),
        artifact_store_context(app_container.artifact_store),
        db_session_factory() as db,
    ):
        orchestration_service.process_delete_node_run_record(db, waiting_record["id"], run["id"])

    detail = client.get(f"/api/v1/flow-runs/{run['id']}").json()
    assert detail["state"] == "ACTIVE"
    assert detail["node_runs"] == []


def test_hard_delete_detaches_active_runtime_generation(
    client, skill_capability, db_session_factory, monkeypatch
):
    asset = create_asset(client, skill_capability, "活跃运行时删除节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={"environment_version_id": client.environment_version_id},
    ).json()

    with db_session_factory() as db:
        runtime = db.scalar(select(FlowRunRuntime).where(FlowRunRuntime.flow_run_id == run["id"]))
        allocation = db.scalar(
            select(FlowRunRuntimeAllocation).where(
                FlowRunRuntimeAllocation.flow_run_id == run["id"]
            )
        )
        assert runtime is not None and allocation is not None
        sandbox = ManagedSandbox(
            kind="AGENT_RUNTIME",
            owner_type="FLOW_RUN",
            owner_id=run["id"],
            backend="docker",
            backend_resource_name=f"fw-sbx-delete-{run['id'][:8]}",
            desired_state="RUNNING",
            observed_state="RUNNING",
            generation=1,
            image_reference="runtime:locked",
            runtime_allocation_id=allocation.id,
            spec_json={},
            hard_expires_at=datetime.now(UTC) + timedelta(hours=1),
            next_reconcile_at=datetime.now(UTC),
        )
        db.add(sandbox)
        db.flush()
        db.add(
            RuntimeGeneration(
                runtime_session_id=runtime.id,
                generation=1,
                managed_runtime_id=sandbox.id,
                runtime_image_digest=runtime.runtime_image_digest,
                state="READY",
                fence_token=str(uuid4()),
                row_version=1,
                started_at=datetime.now(UTC),
                ready_at=datetime.now(UTC),
            )
        )
        db.flush()
        runtime.active_generation = 1
        runtime.status = "ACTIVE"
        db.commit()
        sandbox_id = sandbox.id

    deleted_sandboxes: list[str] = []
    monkeypatch.setattr(
        DockerSandboxProvider,
        "delete",
        lambda _provider, resource: deleted_sandboxes.append(resource.id),
    )

    deleted = client.delete(f"/api/v1/flow-runs/{run['id']}")

    assert deleted.status_code == 204, deleted.text
    assert deleted_sandboxes == [sandbox_id]
    assert client.get(f"/api/v1/flow-runs/{run['id']}").status_code == 404
    with db_session_factory() as db:
        assert db.get(ManagedSandbox, sandbox_id) is None


def test_failed_runtime_cancel_is_visible_and_can_be_retried(
    client, skill_capability, db_session_factory
):
    from flowweave.modules.tasks.application.handlers import record_terminal_failure

    asset = create_asset(client, skill_capability, "取消失败重试节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "flow_node_key": "design_a",
            "environment_version_id": client.environment_version_id,
        },
    ).json()
    attempt = run["node_runs"][0]["attempts"][0]
    cancelled = client.post(f"/api/v1/flow-runs/{run['id']}/cancel").json()
    version = cancelled["node_runs"][0]["attempts"][0]["state_version"]

    with db_session_factory() as db:
        stored_attempt = db.get(NodeAttempt, attempt["id"])
        assert stored_attempt is not None
        stored_attempt.runtime_phase = "CANCELLING"
        task = BackgroundTask(
            task_type="CANCEL_RUNTIME",
            aggregate_type="ATTEMPT",
            aggregate_id=stored_attempt.id,
            idempotency_key=f"failed-cancel:{stored_attempt.id}",
            state=TaskState.DEAD,
            attempts=3,
            max_attempts=3,
        )
        db.add(task)
        db.flush()
        record_terminal_failure(db, task.id, "OpenHands unavailable")
        db.commit()

    failed = client.get(f"/api/v1/flow-runs/{run['id']}").json()
    failed_attempt = failed["node_runs"][0]["attempts"][0]
    assert failed_attempt["runtime_phase"] == "CANCEL_FAILED"
    assert failed_attempt["error_code"] == "EXECUTOR_CANCEL_FAILED"
    assert failed_attempt["state_version"] == version + 1

    retried = client.post(
        f"/api/v1/node-attempts/{attempt['id']}/retry-runtime-cancel",
        json={"expected_state_version": failed_attempt["state_version"]},
        headers={"Idempotency-Key": "retry-failed-runtime-cancel"},
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["runtime_phase"] == "CANCELLING"
    assert retried.json()["error_code"] is None
    with db_session_factory() as db:
        retry_task = db.scalar(
            select(BackgroundTask).where(
                BackgroundTask.aggregate_id == attempt["id"],
                BackgroundTask.task_type == "CANCEL_RUNTIME",
                BackgroundTask.state == TaskState.PENDING,
            )
        )
    assert retry_task is not None


def test_manual_runtime_output_projection_failure_becomes_visible_block(
    client, skill_capability, db_session_factory
):
    from flowweave.modules.tasks.application.handlers import record_terminal_failure

    asset = create_asset(client, skill_capability, "逐步运行产物投影失败节点")
    flow = create_flow(client, asset["id"])
    run = client.post(
        f"/api/v1/flows/{flow['id']}/runs",
        json={
            "flow_node_key": "design_a",
            "environment_version_id": client.environment_version_id,
        },
    ).json()
    attempt_id = run["node_runs"][0]["attempts"][0]["id"]

    with db_session_factory() as db:
        attempt = db.get(NodeAttempt, attempt_id)
        assert attempt is not None
        attempt.state = "EXECUTING"
        attempt.runtime_phase = "RUNNING"
        task = BackgroundTask(
            task_type="POLL_RUNTIME",
            aggregate_type="ATTEMPT",
            aggregate_id=attempt.id,
            idempotency_key=f"failed-output-projection:{attempt.id}",
            state=TaskState.DEAD,
            attempts=1,
            max_attempts=1,
        )
        db.add(task)
        db.flush()
        record_terminal_failure(
            db, task.id, "ARTIFACT_FILE_TOO_LARGE: Artifact file must be between 1 byte and 100 MiB"
        )
        db.commit()

    detail = client.get(f"/api/v1/flow-runs/{run['id']}").json()
    assert detail["state"] == "WAITING_HUMAN"
    attempt = detail["node_runs"][0]["attempts"][0]
    assert attempt["state"] == "END_BLOCKED"
    assert attempt["runtime_phase"] == "FAILED"
    assert attempt["error_code"] == "RUNTIME_OUTPUT_PROJECTION_FAILED"
    assert attempt["error_detail"].startswith("ARTIFACT_FILE_TOO_LARGE:")


def test_one_api_key_provider_serves_each_model_with_its_own_protocol(
    client, db_session_factory, settings
):
    provider = client.post(
        "/api/v1/model-providers",
        json={
            "name": "单配置多协议",
            "base_url": "https://gateway.example.test",
            "api_key": "shared-key",
            "models": [
                {"model_name": "claude-sonnet-5-5", "enabled": True, "is_default": True},
                {"model_name": "gpt-5.5", "enabled": True, "is_default": False},
                {"model_name": "deepseek-chat", "enabled": True, "is_default": False},
                {
                    "model_name": "gpt-5-mini",
                    "enabled": True,
                    "is_default": False,
                    "protocol": "CHAT_COMPLETIONS",
                },
            ],
        },
    )
    assert provider.status_code == 201, provider.text
    body = provider.json()
    effective = {item["model_name"]: item["effective_protocol"] for item in body["models"]}
    assert effective == {
        "claude-sonnet-5-5": "ANTHROPIC",
        "gpt-5.5": "RESPONSES",
        "deepseek-chat": "CHAT_COMPLETIONS",
        "gpt-5-mini": "CHAT_COMPLETIONS",
    }
    assert body["protocols"] == ["ANTHROPIC", "CHAT_COMPLETIONS", "RESPONSES"]

    from flowweave.modules.model_providers.application import service
    from flowweave.runtime.request import runtime_provider
    from flowweave.shared.settings import settings_context

    node = {"asset": {"executor": {"model_provider_id": body["id"]}}}
    with settings_context(settings), db_session_factory() as db:
        service.mark_provider_connection_state(db, body["id"], "CONNECTED")
        claude = runtime_provider(db, node, "claude-sonnet-5-5")
        gpt = runtime_provider(db, node, "gpt-5.5")
        chat = runtime_provider(db, node, "deepseek-chat")
        with pytest.raises(ValueError, match="Anthropic"):
            service.prompt_provider_snapshot(db, body["id"], "claude-sonnet-5-5")
        with pytest.raises(ValueError, match="Anthropic"):
            service.title_provider_snapshot(db, body["id"], "claude-sonnet-5-5")
        gate = service.prompt_provider_snapshot(db, body["id"], "gpt-5.5")

    assert (claude.api_protocol, claude.base_url) == ("ANTHROPIC", "https://gateway.example.test")
    assert (gpt.api_protocol, gpt.base_url) == ("RESPONSES", "https://gateway.example.test/v1")
    assert (chat.api_protocol, chat.base_url) == (
        "CHAT_COMPLETIONS",
        "https://gateway.example.test/v1",
    )
    assert gate.protocol == "RESPONSES"
    assert gate.base_url == "https://gateway.example.test/v1"


def test_legacy_anthropic_provider_payload_maps_to_per_model_protocol(client):
    created = client.post(
        "/api/v1/model-providers",
        json={
            "name": "旧版 Anthropic 载荷",
            "auth_type": "ANTHROPIC_API_KEY",
            "base_url": "https://models.example.test",
            "api_key": "legacy-key",
            "models": [{"model_name": "custom-model", "enabled": True, "is_default": True}],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["auth_type"] == "API_KEY"
    assert created.json()["models"][0]["effective_protocol"] == "ANTHROPIC"


def test_primary_provider_is_exclusive_and_orders_first(client, db_session_factory):
    from flowweave.modules.model_providers.application import service

    ids = []
    for name in ("乙供应商", "甲供应商"):
        created = client.post(
            "/api/v1/model-providers",
            json={
                "name": name,
                "base_url": "https://gateway.example.test",
                "api_key": "k",
                "models": [{"model_name": "gpt-5.5", "enabled": True, "is_default": True}],
            },
        )
        assert created.status_code == 201, created.text
        ids.append(created.json()["id"])
    first, second = ids
    # An unconnected provider cannot become the default.
    assert client.post(f"/api/v1/model-providers/{first}/primary").status_code == 409
    with db_session_factory() as db:
        for provider_id in ids:
            service.mark_provider_connection_state(db, provider_id, "CONNECTED")

    assert client.post(f"/api/v1/model-providers/{first}/primary").json()["is_primary"] is True
    listing = client.get("/api/v1/model-providers").json()
    assert [item["id"] for item in listing][0] == first
    # Choosing another provider moves the mark instead of keeping two.
    assert client.post(f"/api/v1/model-providers/{second}/primary").json()["is_primary"] is True
    listing = client.get("/api/v1/model-providers").json()
    assert {item["id"]: item["is_primary"] for item in listing} == {first: False, second: True}
    assert client.delete(f"/api/v1/model-providers/{second}/primary").json()["is_primary"] is False
    assert not any(item["is_primary"] for item in client.get("/api/v1/model-providers").json())


def test_model_change_divider_is_recorded_only_when_the_sent_model_differs(db_session_factory):
    from sqlalchemy import select

    from flowweave.modules.agent_sessions.application import conversations
    from flowweave.modules.agent_sessions.infrastructure.models import (
        AgentConversationBinding,
        AgentMessageModelChange,
    )

    with db_session_factory() as db:
        binding = AgentConversationBinding(
            workspace_id=None,
            runtime_session_id="runtime-1",
            host_id="host-1",
            conversation_scope_id="scope-1",
            openhands_conversation_id="22222222-2222-4222-8222-222222222222",
            create_idempotency_key="model-change-divider",
            lifecycle="ACTIVE",
            model_provider_id="provider-a",
            model_name="alpha-1",
        )
        db.add(binding)
        db.flush()

        # The first send only seeds the baseline.
        conversations.record_model_change(db, binding, "event-1")
        assert db.scalars(select(AgentMessageModelChange)).all() == []
        assert binding.last_sent_model_name == "alpha-1"

        # Same model: still no divider.
        conversations.record_model_change(db, binding, "event-2")
        assert db.scalars(select(AgentMessageModelChange)).all() == []

        # A different model produces exactly one divider on that user event.
        binding.model_provider_id, binding.model_name = "provider-b", "beta-1"
        conversations.record_model_change(db, binding, "event-3")
        conversations.record_model_change(db, binding, "event-4")
        rows = db.scalars(select(AgentMessageModelChange)).all()
        assert [(row.event_id, row.from_model_name, row.to_model_name) for row in rows] == [
            ("event-3", "alpha-1", "beta-1")
        ]
        assert isinstance(rows[0].to_label, str) and "beta-1" in rows[0].to_label

        # Switching only the model inside the same provider also produces a divider.
        binding.model_name = "beta-2"
        conversations.record_model_change(db, binding, "event-5")
        rows = db.scalars(
            select(AgentMessageModelChange).order_by(AgentMessageModelChange.event_id)
        ).all()
        assert [(row.event_id, row.from_model_name, row.to_model_name) for row in rows][-1] == (
            "event-5",
            "beta-1",
            "beta-2",
        )
