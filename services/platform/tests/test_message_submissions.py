from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text

from flowweave.modules.agent_sessions.application import message_submissions as submissions
from flowweave.modules.agent_sessions.infrastructure.models import (
    AgentConversationBinding,
    AgentMessageSubmission,
)
from flowweave.modules.users.application.security import (
    FLOWWEAVE_USER_ID,
    Principal,
    bind_principal,
    reset_principal,
)
from flowweave.runtime.base import RuntimeHandle
from flowweave.shared.errors import DomainError


@pytest.fixture
def submission_scope(db_session_factory):
    token = bind_principal(Principal(FLOWWEAVE_USER_ID, "flowweave", "USER", True))
    identity = str(uuid4())
    with db_session_factory() as db:
        db.add(
            AgentConversationBinding(
                id=identity,
                runtime_session_id=str(uuid4()),
                host_id=str(uuid4()),
                conversation_scope_id=str(uuid4()),
                openhands_conversation_id=str(uuid4()),
                create_idempotency_key=str(uuid4()),
                lifecycle="ACTIVE",
            )
        )
        db.commit()
    try:
        yield identity, db_session_factory
    finally:
        reset_principal(token)


def test_cancel_before_send_reaches_worker_is_a_durable_tombstone(submission_scope):
    binding, sessions = submission_scope
    with sessions() as db:
        assert submissions.cancel(db, binding, "early") == {"cancelled": True}
        db.commit()
    with sessions() as db, pytest.raises(DomainError, match="已取消") as raised:
        submissions.begin(db, binding, "early")
    assert raised.value.code == "AGENT_MESSAGE_CANCELLED"


def test_cancel_preparation_prevents_any_native_send(submission_scope):
    binding, sessions = submission_scope
    with sessions() as db:
        submissions.begin(db, binding, "preparing")
        db.commit()
    with sessions() as other_worker:
        assert submissions.cancel(other_worker, binding, "preparing")["cancelled"]
        other_worker.commit()
    calls = []
    runtime = SimpleNamespace(send_message=lambda *_: calls.append("send"))
    fence = submissions.DispatchFence(sessions, binding, "preparing")
    with submissions.fenced(fence), pytest.raises(DomainError) as raised:
        submissions.dispatch(runtime, object(), "must not send")
    assert raised.value.code == "AGENT_MESSAGE_CANCELLED"
    assert calls == []


def test_cancel_during_native_dispatch_interrupts_after_append(submission_scope):
    binding, sessions = submission_scope
    with sessions() as db:
        submissions.begin(db, binding, "native")
        db.commit()
    entered, release = Event(), Event()
    calls = []

    def send(*_args):
        entered.set()
        assert release.wait(5)
        calls.append("append")
        return "formal-result"

    runtime = SimpleNamespace(send_message=send, interrupt=lambda *_: calls.append("interrupt"))
    fence = submissions.DispatchFence(sessions, binding, "native")

    def dispatch():
        with submissions.fenced(fence):
            return submissions.dispatch(runtime, object(), "message")

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(copy_context().run, dispatch)
        try:
            assert entered.wait(5)
            with sessions() as other_worker:
                assert submissions.cancel(other_worker, binding, "native") == {"cancelled": False}
                other_worker.commit()
        finally:
            release.set()
        assert future.result(timeout=5) == "formal-result"
    assert calls == ["append", "interrupt"]
    # No retry with the same request identity may append a second event.
    with sessions() as db, pytest.raises(DomainError) as raised:
        submissions.begin(db, binding, "native")
    assert raised.value.code == "AGENT_MESSAGE_SUBMISSION_EXISTS"


def test_cancellation_tenant_and_binding_boundaries_and_cascade(submission_scope):
    binding, sessions = submission_scope
    with sessions() as db:
        submissions.begin(db, binding, "scope")
        db.commit()
    other_token = bind_principal(Principal(str(uuid4()), "other", "USER", True))
    try:
        with sessions() as db:
            assert db.scalar(select(AgentMessageSubmission)) is None
        with pytest.raises(DomainError):
            submissions.DispatchFence(sessions, binding, "scope").claim()
    finally:
        reset_principal(other_token)
    with sessions() as db:
        assert db.scalar(select(AgentMessageSubmission)).phase == "PREPARING"
        # Native DB RLS, not just the ORM filter, is installed and forced.
        policy = db.execute(
            text(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                "WHERE relname='agent_message_submissions'"
            )
        ).one()
        assert tuple(policy) == (True, True)
        db.execute(delete(AgentConversationBinding).where(AgentConversationBinding.id == binding))
        db.commit()
    with sessions() as db:
        assert db.scalar(select(AgentMessageSubmission)) is None


def test_cancel_http_authorizes_host_and_blocks_delayed_post_without_runtime(
    client,
    settings,
    submission_scope,
    monkeypatch,
):
    from flowweave.modules.agent_sessions.application import conversations
    from flowweave.modules.agent_workspaces.application.service import (
        ensure_default_agent_workspace,
    )

    binding, sessions = submission_scope
    from flowweave.shared.settings import settings_context

    with settings_context(settings), sessions() as db:
        workspace = ensure_default_agent_workspace(db)
        item = db.get(AgentConversationBinding, binding)
        item.workspace_id = workspace.id
        item.host_id = workspace.id
        workspace_id = workspace.id
        db.commit()
    monkeypatch.setattr(
        conversations, "get_runtime", lambda: pytest.fail("Cancellation must not read Runtime")
    )
    base = f"/api/v1/agent-workspaces/{workspace_id}/conversations/{binding}"
    response = client.post(base + "/messages/http-request/cancel", json={})
    assert response.status_code == 200, response.text
    assert response.json() == {"cancelled": True}
    response = client.post(
        base + "/messages",
        json={"content": "never delivered"},
        headers={"Idempotency-Key": "http-request"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "AGENT_MESSAGE_CANCELLED"
    wrong = base.replace(workspace_id, str(uuid4()))
    assert client.post(wrong + "/messages/other/cancel", json={}).status_code == 404


def test_failed_preparation_can_retry_but_dispatch_or_cancel_cannot(submission_scope):
    binding, sessions = submission_scope
    with sessions() as db:
        submissions.begin(db, binding, "retry")
        db.commit()
    with sessions() as db:
        submissions.discard_preparation(db, binding, "retry")
        db.commit()
    with sessions() as db:
        submissions.begin(db, binding, "retry")
        db.commit()
    submissions.DispatchFence(sessions, binding, "retry").claim()
    with sessions() as db:
        submissions.discard_preparation(db, binding, "retry")
        assert db.scalar(select(AgentMessageSubmission)).phase == "DISPATCHING"
        db.commit()


def test_http_cancel_wins_during_real_message_worker_preparation(
    submission_scope,
    client,
    settings,
    db_session_factory,
    monkeypatch,
):
    from test_agent_workspaces import _ready_workspace_for_conversation

    from flowweave.modules.agent_sessions.application import conversations
    from flowweave.runtime.dependencies import runtime_context
    from flowweave.shared.settings import settings_context

    runtime = client.app.state.container.runtime
    with settings_context(settings), db_session_factory() as db, runtime_context(runtime):
        workspace = _ready_workspace_for_conversation(db)
        created = conversations.create_conversation(
            db, workspace.id, None, workspace.default_model_provider_id, "worker-cancel-create"
        )
        workspace_id, binding_id = workspace.id, created["id"]
        db.commit()
    entered, release = Event(), Event()
    original = conversations.dispatch_running_message
    sent = []
    original_send = runtime.send_message

    def blocked(prepared):
        entered.set()
        assert release.wait(10)
        return original(prepared)

    def send(*args, **kwargs):
        sent.append(True)
        return original_send(*args, **kwargs)

    monkeypatch.setattr(conversations, "dispatch_running_message", blocked)
    monkeypatch.setattr(runtime, "send_message", send)
    base = f"/api/v1/agent-workspaces/{workspace_id}/conversations/{binding_id}/messages"
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            client.post,
            base,
            json={"content": "cancel at preparation"},
            headers={"Idempotency-Key": "worker-cancel"},
        )
        try:
            assert entered.wait(10)
            response = client.post(base + "/worker-cancel/cancel", json={})
            assert response.status_code == 200, response.text
            assert response.json() == {"cancelled": True}
        finally:
            release.set()
        response = future.result(timeout=15)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "AGENT_MESSAGE_CANCELLED"
    assert sent == []


def test_new_cancellation_routes_match_their_published_contract():
    import json
    from pathlib import Path

    from flowweave.bootstrap.api import create_app

    actual = create_app().openapi()["paths"]
    published = json.loads((Path(__file__).parents[3] / "contracts/openapi-v1.json").read_text())[
        "paths"
    ]
    paths = [path for path in actual if path.endswith("/messages/{submission_id}/cancel")]
    assert len(paths) == 2
    for path in paths:
        assert published[path] == actual[path]


def test_cancellation_migration_roundtrip_preserves_existing_bindings(
    submission_scope,
    settings,
):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    binding, sessions = submission_scope
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.attributes["database_url"] = settings.database_url
    from alembic.script import ScriptDirectory

    expected_head = ScriptDirectory.from_config(config).get_current_head()
    command.downgrade(config, "0184_cascade_directory_archives")
    with sessions() as db:
        assert "agent_message_submissions" not in inspect(db.get_bind()).get_table_names()
        assert (
            db.execute(
                text("SELECT id FROM agent_conversation_bindings WHERE id = :binding"),
                {"binding": binding},
            ).scalar_one()
            == binding
        )
    command.upgrade(config, "head")
    with sessions() as db:
        assert db.get(AgentConversationBinding, binding) is not None
        assert (
            db.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == expected_head
        )


def _dispatching(sessions, binding: str, submission_id: str):
    with sessions() as db:
        submissions.begin(db, binding, submission_id)
        db.commit()
    return submissions.DispatchFence(sessions, binding, submission_id)


def _status(sessions, binding: str, submission_id: str):
    with sessions() as db:
        return submissions.status(db, binding, submission_id)


def test_delivered_submission_records_formal_event_and_rejects_duplicates(submission_scope):
    binding, sessions = submission_scope
    fence = _dispatching(sessions, binding, "delivered")
    runtime = SimpleNamespace(send_message=lambda *_: SimpleNamespace(cursor="formal-user-event"))
    with submissions.fenced(fence):
        submissions.dispatch(runtime, object(), "message")
    assert _status(sessions, binding, "delivered") == {
        "submission_id": "delivered",
        "phase": "DELIVERED",
        "event_id": "formal-user-event",
    }
    with sessions() as db, pytest.raises(DomainError) as raised:
        submissions.begin(db, binding, "delivered")
    assert raised.value.code == "AGENT_MESSAGE_SUBMISSION_EXISTS"
    assert raised.value.details == {
        "submission_id": "delivered",
        "phase": "DELIVERED",
        "event_id": "formal-user-event",
    }


def test_in_flight_submission_reports_dispatching_to_a_reloaded_browser(submission_scope):
    binding, sessions = submission_scope
    fence = _dispatching(sessions, binding, "in-flight")
    fence.claim()
    with sessions() as db, pytest.raises(DomainError) as raised:
        submissions.begin(db, binding, "in-flight")
    assert raised.value.details["phase"] == "DISPATCHING"
    assert raised.value.details["event_id"] is None


@pytest.mark.parametrize(
    "rejection",
    [
        DomainError("AGENT_CONVERSATION_BUSY", "busy", 409),
        DomainError(
            "RUNTIME_MESSAGE_NOT_SUBMITTED",
            "read timed out",
            503,
            {"native_append_started": False},
        ),
    ],
    ids=["conversation-busy", "pre-append-read-timeout"],
)
def test_definite_rejection_releases_identity_but_ambiguous_failure_does_not(
    submission_scope, rejection
):
    binding, sessions = submission_scope

    def reject(*_):
        raise rejection

    fence = _dispatching(sessions, binding, "rejected")
    with submissions.fenced(fence), pytest.raises(DomainError):
        submissions.dispatch(SimpleNamespace(send_message=reject), object(), "message")
    assert _status(sessions, binding, "rejected")["phase"] == "FAILED"
    with sessions() as db:
        # A pause request on the failed dispatch must not interrupt the retry.
        assert submissions.cancel(db, binding, "rejected") == {"cancelled": False}
        db.commit()
    with sessions() as db:
        submissions.begin(db, binding, "rejected")
        db.commit()
    assert _status(sessions, binding, "rejected")["phase"] == "PREPARING"
    with submissions.fenced(fence):
        submissions.dispatch(
            SimpleNamespace(send_message=lambda *_: SimpleNamespace(cursor="retried-event")),
            object(),
            "message",
        )
    assert _status(sessions, binding, "rejected")["event_id"] == "retried-event"

    def lost(*_):
        raise DomainError("EXECUTOR_UNAVAILABLE", "timeout", 503, {"outcome_unknown": True})

    fence = _dispatching(sessions, binding, "lost")
    with submissions.fenced(fence), pytest.raises(DomainError):
        submissions.dispatch(SimpleNamespace(send_message=lost), object(), "message")
    assert _status(sessions, binding, "lost")["phase"] == "AMBIGUOUS"
    with sessions() as db, pytest.raises(DomainError) as raised:
        submissions.begin(db, binding, "lost")
    assert raised.value.details["phase"] == "AMBIGUOUS"


def test_persisted_event_without_run_capacity_is_delivered(submission_scope):
    binding, sessions = submission_scope

    def saved_without_run(*_):
        raise DomainError(
            "AGENT_RUN_CAPACITY_EXCEEDED",
            "saved",
            429,
            {"event_persisted": True, "cursor": "saved-event", "outcome_unknown": False},
        )

    fence = _dispatching(sessions, binding, "saved")
    with submissions.fenced(fence), pytest.raises(DomainError):
        submissions.dispatch(SimpleNamespace(send_message=saved_without_run), object(), "m")
    assert _status(sessions, binding, "saved")["event_id"] == "saved-event"
    assert _status(sessions, binding, "saved")["phase"] == "DELIVERED"


def test_message_preflight_failure_allows_http_retry_with_same_key(
    client, settings, submission_scope, monkeypatch
):
    from flowweave.modules.agent_sessions.application import conversations
    from flowweave.modules.agent_workspaces.application.service import (
        ensure_default_agent_workspace,
    )
    from flowweave.shared.settings import settings_context

    binding, sessions = submission_scope
    with settings_context(settings), sessions() as db:
        workspace_id = ensure_default_agent_workspace(db).id
        item = db.get(AgentConversationBinding, binding)
        item.workspace_id = workspace_id
        item.host_id = workspace_id
        db.commit()

    prepared = conversations.PreparedRunningMessage(
        workspace_id=workspace_id,
        binding_id=binding,
        openhands_conversation_id="native",
        handle=RuntimeHandle("runtime", "native"),
        content="original draft",
        attachments=(),
        references=(),
        workspace_references=(),
        annotations=(),
        git_profile=None,
        history_reference_ready=True,
        answered_question=None,
    )
    monkeypatch.setattr(conversations, "prepare_running_message", lambda *_a, **_k: prepared)
    monkeypatch.setattr(
        conversations,
        "finalize_running_message",
        lambda _db, _prepared, result: {"accepted": True, "event_id": result.cursor},
    )
    attempts = iter(
        (
            DomainError(
                "RUNTIME_MESSAGE_NOT_SUBMITTED",
                "read timeout",
                503,
                {"native_append_started": False},
            ),
            SimpleNamespace(cursor="retried-event"),
        )
    )

    def send(*_args):
        result = next(attempts)
        if isinstance(result, DomainError):
            raise result
        return result

    runtime = SimpleNamespace(
        input_readiness=lambda _: SimpleNamespace(ready=False, execution_status="running"),
        send_message=send,
    )
    monkeypatch.setattr(conversations, "get_runtime", lambda: runtime)
    endpoint = f"/api/v1/agent-workspaces/{workspace_id}/conversations/{binding}/messages"
    headers = {"Idempotency-Key": "preflight-timeout"}
    first = client.post(endpoint, json={"content": prepared.content}, headers=headers)
    assert first.status_code == 503, first.text
    assert first.json()["error"]["code"] == "RUNTIME_MESSAGE_NOT_SUBMITTED"
    assert client.get(f"{endpoint}/preflight-timeout").json()["phase"] == "FAILED"
    retry = client.post(endpoint, json={"content": prepared.content}, headers=headers)
    assert retry.status_code == 202, retry.text
    assert retry.json()["event_id"] == "retried-event"
    duplicate = client.post(endpoint, json={"content": prepared.content}, headers=headers)
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["details"]["event_id"] == "retried-event"


def test_submission_status_http_is_host_authorized(client, settings, submission_scope):
    from flowweave.modules.agent_workspaces.application.service import (
        ensure_default_agent_workspace,
    )
    from flowweave.shared.settings import settings_context

    binding, sessions = submission_scope
    with settings_context(settings), sessions() as db:
        workspace = ensure_default_agent_workspace(db)
        item = db.get(AgentConversationBinding, binding)
        item.workspace_id = workspace.id
        item.host_id = workspace.id
        workspace_id = workspace.id
        db.commit()
    fence = _dispatching(sessions, binding, "http-status")
    fence.claim()
    fence.settle("DELIVERED", "formal-event")
    base = f"/api/v1/agent-workspaces/{workspace_id}/conversations/{binding}/messages"
    response = client.get(base + "/http-status")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "submission_id": "http-status",
        "phase": "DELIVERED",
        "event_id": "formal-event",
    }
    missing = client.get(base + "/unknown")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "AGENT_MESSAGE_SUBMISSION_NOT_FOUND"
    wrong = base.replace(workspace_id, str(uuid4()))
    assert client.get(wrong + "/http-status").status_code == 404
