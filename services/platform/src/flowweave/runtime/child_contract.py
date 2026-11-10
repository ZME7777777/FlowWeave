"""Immutable V3 child capability, separate from per-binding native authority."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from flowweave.runtime.manifest import runtime_manifest_hash
from flowweave.shared.errors import DomainError

# V3 remains tied to this audited extension even if the build baseline advances.
V3_SOURCE_COMMIT = "3a4f5f1f61082430e8a2ccf8d59e52c9f4eab5dc"
V3_ARCHIVE_SHA256 = "f63ecb0d046c1a6a20e39540c1cb6b37570c105c788916b782bc76c5881b3846"
V3_PACKAGE_VERSION = "1.58.2"
CHILD_TOOL_NAMES = (
    "start_governed_child_conversation",
    "list_child_conversations",
    "read_child_conversation",
    "wait_for_child_conversation",
    "send_child_conversation_message",
    "interrupt_child_conversation",
)
CHILD_HTTP_OPERATIONS = (
    ("POST", "/api/conversations/{conversation_id}/children/launcher/verify"),
    ("POST", "/api/conversations/{conversation_id}/children/preparations/{creation_id}"),
    ("GET", "/api/conversations/{conversation_id}/children/preparations/{creation_id}"),
    ("POST", "/api/conversations/{conversation_id}/children/preparations/{creation_id}/release"),
    ("POST", "/api/conversations/{conversation_id}/children/queries/verify"),
    ("POST", "/api/conversations/{conversation_id}/children/queries"),
    ("POST", "/api/conversations/{conversation_id}/children/commands/verify"),
    ("POST", "/api/conversations/{conversation_id}/children/commands"),
)
# Historical manifest metadata preserves V3/V4/V5 digests. This text never
# reaches the model; the separately versioned V6 policy below is appended to
# the parent system message suffix instead.
CHILD_USAGE_GUIDANCE = (
    "简单查找自行完成。需要子任务结果后继续推理时优先使用 Task；需要独立历史、并行工作或"
    "用户后续介入时使用子会话。提供完整任务、路径、约束和交付物，不重复委派同一任务。"
    "启动只返回身份，不代表完成；未知结果按原创建身份对账。主动 list/read/wait 跟踪直属子会话，"
    "尊重分页和完整性标记。send 不自动打断，busy/429 不代表已排队。子完成不自动唤醒父会话。"
)


# V6 delegation policy. It is appended to the native OpenHands
# ``AgentContext.system_message_suffix`` of parents whose frozen tools include
# the governed child tools (full policy) or only Task delegation tools (Task
# subset). Child conversations have no child tools and receive neither.
CHILD_POLICY_VERSION = "oh-fw-child-policy-v6"
CHILD_POLICY_PROMPT_V6 = """<CHILD_CONVERSATION_POLICY>
你可以把工作委派给直属子会话，但默认自己完成。

## 选择顺序
1. 自己做：查找、读文件、小范围修改、单一步骤的分析，以及任何你接下来马上要用结果继续推理的工作。
2. 用 Task 子 Agent：需要一段独立探索，但结果要立即回到你的推理中，且不需要独立历史或用户介入。
3. 用子会话（start）：只在以下至少一项成立时使用
   - 有 2 个及以上彼此独立、可以并行的子任务；
   - 子任务需要长期保留独立历史，或用户之后可能直接进入该子会话介入；
   - 子任务耗时较长，而你在此期间有其他实质工作要做。

## 禁止模式
- 只启动 1 个子会话，然后反复 wait 等它完成。这等同于串行执行，请改为自己做或用 Task。
- 把你自己的整个任务原样转交给子会话。
- 重复委派同一任务；结果未知时，按原创建身份 list/read 对账，不要重新 start。

## 委派说明必须包含
目标、相关路径、约束（禁止修改的范围、风格、依赖）、交付物格式、完成判定标准。子会话看不到你的历史，缺什么它就不知道什么。

## 跟踪语义
- start 返回只代表已创建，不代表完成。
- wait 每次最多阻塞 30 秒，超时是正常返回，不是失败。
- 子会话完成不会自动唤醒你，必须主动 list/read/wait。
- 等待期间优先做自己的工作，而不是连续 wait。
- read 结果可能被截断或分页，检查完整性标记后再下结论。
- send 不会打断子会话；busy 或 429 表示消息没有排队，需要稍后重试。
- 同时活跃的直属子会话最多 3 个；子会话不能再创建子会话。
</CHILD_CONVERSATION_POLICY>"""
TASK_POLICY_PROMPT_V6 = """<TASK_DELEGATION_POLICY>
你可以把工作委派给 Task 子 Agent，但默认自己完成。

## 选择顺序
1. 自己做：查找、读文件、小范围修改、单一步骤的分析，以及任何你接下来马上要用结果继续推理的工作。
2. 用 Task 子 Agent：需要一段独立探索，但结果要立即回到你的推理中，且不需要独立历史或用户介入。

委派说明必须包含目标、相关路径、约束、交付物格式和完成判定标准；子 Agent 看不到你的历史。
不要把你自己的整个任务原样转交，也不要重复委派同一任务。
</TASK_DELEGATION_POLICY>"""
TASK_TOOL_NAMES = frozenset({"task_tool_set", "workflow_tool_set", "workflow"})
CHILD_POLICY_DIGEST = runtime_manifest_hash(
    {
        "version": CHILD_POLICY_VERSION,
        "child": CHILD_POLICY_PROMPT_V6,
        "task": TASK_POLICY_PROMPT_V6,
    }
)


def child_capability_manifest() -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": 1,
        "version": "oh-fw-child-v1",
        "source_commit": V3_SOURCE_COMMIT,
        "source_archive_sha256": V3_ARCHIVE_SHA256,
        "package_version": V3_PACKAGE_VERSION,
        "tools": list(CHILD_TOOL_NAMES),
        "isolation": "shared",
        "max_depth": 1,
        "max_active_children": 3,
        "wait_timeout_seconds": 30,
        "list_page_size": 50,
        "read_scan_events": 100,
        "read_max_chars": 12000,
        "user_submission_id_required": True,
        "prepare_before_release": True,
        "usage_guidance": CHILD_USAGE_GUIDANCE,
    }
    return {**document, "digest": runtime_manifest_hash(document)}


def require_child_capability_manifest(value: object) -> dict[str, Any]:
    expected = child_capability_manifest()
    try:
        matches = runtime_manifest_hash(value) == runtime_manifest_hash(expected)
    except (TypeError, ValueError):
        matches = False
    if not matches:
        raise DomainError(
            "RUNTIME_CHILD_CAPABILITY_INCOMPATIBLE",
            "The V3 child capability manifest is absent or differs from its frozen contract",
            409,
        )
    return expected


def native_child_tool_entries(
    *,
    manifest: object,
    parent_conversation_id: UUID,
    scope_id: UUID,
    runtime_session_id: UUID,
    generation: int,
    manifest_digest: str,
    launch_url: str,
    query_url: str,
    command_url: str,
) -> list[dict[str, Any]]:
    """Compile formal native tool parameters after the host authorizes a binding.

    The host owns endpoint authorization and active-generation fencing. No
    identity or URL is supplied by the model or stored in the shared capability.
    """

    capability = require_child_capability_manifest(manifest)
    if (
        isinstance(generation, bool)
        or generation < 1
        or len(manifest_digest) != 64
        or any(char not in "0123456789abcdef" for char in manifest_digest)
    ):
        raise ValueError("Invalid native child policy identity")
    policy = {
        "parent_conversation_id": str(parent_conversation_id),
        "scope_id": str(scope_id),
        "runtime_session_id": str(runtime_session_id),
        "generation": generation,
        "manifest_digest": manifest_digest,
        "max_active_children": capability["max_active_children"],
    }
    return [
        {
            "name": name,
            "params": {
                "policy": dict(policy),
                **(
                    {"launch_url": launch_url}
                    if index == 0
                    else {"access_url": query_url if index < 4 else command_url}
                ),
            },
        }
        for index, name in enumerate(CHILD_TOOL_NAMES)
    ]
