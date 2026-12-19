from __future__ import annotations

import asyncio
import contextvars
import logging
import signal
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from flowweave.bootstrap.container import Container, build_container
from flowweave.bootstrap.settings import Settings
from flowweave.modules.agent_sessions.application import schedules as conversation_schedules
from flowweave.modules.agent_sessions.application import usage_reconciliation
from flowweave.modules.agent_workspaces.application.service import (
    ensure_default_agent_workspace,
    recover_default_agent_workspace_runtime_task,
    recover_response_agent_workspace_runtime_task,
)
from flowweave.modules.cases.application.feedback import recover_feedback
from flowweave.modules.environments.public import (
    expire_setup_sessions,
    recover_environment_cleanup_tasks,
)
from flowweave.modules.orchestration.public import (
    recover_runtime_deliveries,
    scan_due_flow_run_schedules,
)
from flowweave.modules.personal_assistant.application import hindsight as personal_hindsight
from flowweave.modules.personal_assistant.application import memory_sync, proactive_evaluation
from flowweave.modules.response_spaces.application.scan import (
    prepare_pending_issue_work,
    recover_completed_batch_polls,
    recover_completed_work_polls,
    recover_missing_dispatches,
    recover_missing_handler_dispatches,
    scan_pending_spaces,
)
from flowweave.modules.sandboxes.public import reconcile_managed_sandboxes
from flowweave.modules.tasks.application.handlers import handle, record_terminal_failure
from flowweave.modules.tasks.application.service import (
    Lease,
    TaskDeferred,
    claim,
    cleanup_terminal,
    defer,
    fail,
    heartbeat,
    recover_expired,
    succeed,
)
from flowweave.modules.users.application.security import tenant_bypass, tenant_user
from flowweave.runtime.dependencies import runtime_context
from flowweave.shared.application.transactions import (
    mark_uow_owned,
    run_commit_actions,
    run_rollback_actions,
)
from flowweave.shared.artifact_store import artifact_store_context
from flowweave.shared.dependency_builder import dependency_builder_context
from flowweave.shared.errors import DomainError
from flowweave.shared.plugin_resolver import plugin_resolver_context
from flowweave.shared.sandbox import sandbox_context
from flowweave.shared.settings import settings_context

logger = logging.getLogger(__name__)

_POLL_TASK_TYPES = frozenset({"POLL_RUNTIME", "POLL_RESPONSE_HANDLER", "POLL_RESPONSE_TRIAGE"})
_RUNTIME_CONTROL_TASK_TYPES = frozenset(
    {
        "START_RUNTIME",
        "PROVISION_FLOW_RUN_RUNTIME",
        "PAUSE_FLOW_RUN_RUNTIME",
        "PROVISION_AGENT_WORKSPACE_RUNTIME",
        "CONDENSE_AGENT_CONVERSATION",
        "WAIT_RUNTIME_WAKEUP",
        "RESUME_RUNTIME",
        "RESPOND_RUNTIME_CONFIRMATION",
        "CANCEL_RUNTIME",
        "REPLACE_FLOW_RUN_RUNTIME",
        "STOP_FLOW_RUN_RUNTIMES",
    }
)
_RUNTIME_TASK_TYPES = _RUNTIME_CONTROL_TASK_TYPES | _POLL_TASK_TYPES
# Auxiliary work may call a model provider, scan native history, fetch a
# plugin, or run a dependency builder. It must not borrow delivery capacity
# needed to advance or recover a FlowRun.
_AUXILIARY_TASK_TYPES = frozenset(
    {
        "GENERATE_AGENT_CONVERSATION_TITLE",
        "SEARCH_AGENT_CONVERSATIONS",
        "BUILD_CAPABILITY_DEPENDENCIES",
        "RESOLVE_PLUGIN_SOURCE",
    }
)
_MAINTENANCE_TASK_TYPES = frozenset(
    {
        "MATERIALIZE_FLOW_RUN_SCHEDULE",
        "DELETE_AGENT_CONVERSATION_FAMILY",
        "CLEANUP_DELETED_CONVERSATION_ATTACHMENTS",
        "DELETE_NODE_RUN_RECORD",
        "DELETE_AUTOMATIC_RUN_RECORD",
        "DELETE_FLOW_RUN_SCHEDULE",
        "PUBLISH_ENVIRONMENT_VERSION",
        "CLEANUP_SETUP_CONTAINER",
        "CLEANUP_ENVIRONMENT_IMAGE",
        "CLEANUP_ENVIRONMENT_CREDENTIALS",
        "CLEANUP_CAPABILITY_IMPORT",
        "CLEANUP_DRAFT_ATTACHMENT",
        "CLEANUP_AGENT_WORK_DIRECTORY",
        "DELETE_MANAGED_AGENT_CONVERSATIONS",
        "EXPIRE_PLUGIN_SOURCE",
        "EXPIRE_AGENT_SIDEBAR_CONVERSATION",
    }
)
_DELIVERY_TASK_TYPES = frozenset(
    {
        "EVALUATE_READINESS",
        "RUN_GATE_POLICY",
        "START_AUTOMATIC_RUN",
        "START_AUTOMATIC_ATTEMPT",
        "ADVANCE_AUTOMATIC_ATTEMPT",
        "DISPATCH_RESPONSE_HANDLER",
        "DISPATCH_RESPONSE_TRIAGE",
        "DELIVER_AGENT_CONVERSATION_SCHEDULE",
        "DELIVER_PERSONAL_ASSISTANT_PROPOSAL",
        "BOOTSTRAP_CASE_CONTROL_ROUND",
        "DELIVER_CASE_FEEDBACK",
        "WATCH_AGENT_TASK_TIMEOUT",
        "CONFIRM_AGENT_TASK_TIMEOUT",
        "RESUME_AGENT_TASK_TIMEOUT",
    }
)


def _is_permanent_task_failure(task: Any, exception: Exception) -> bool:
    """Classify only deterministic task failures that cannot improve on retry."""

    if task.task_type == "CONDENSE_AGENT_CONVERSATION":
        return True
    if not isinstance(exception, DomainError):
        return False
    if (
        task.task_type == "DISPATCH_RESPONSE_HANDLER"
        and exception.code == "RESPONSE_HANDLER_CONVERSATION_FINISHED"
    ):
        # Native finished conversations cannot be resumed by retrying delivery.
        return True
    if task.task_type == "PUBLISH_ENVIRONMENT_VERSION" and exception.code in {
        "ENVIRONMENT_PUBLISH_BASELINE_MISMATCH",
        "ENVIRONMENT_RUNTIME_CONTRACT_FAILED",
        "ENVIRONMENT_RUNTIME_INCOMPATIBLE",
        "ENVIRONMENT_IMAGE_TAG_CONFLICT",
    }:
        return True
    if task.task_type == "POLL_RUNTIME" and exception.code in {
        "RUNTIME_OUTPUT_MISSING",
        "RUNTIME_OUTPUT_INVALID",
        "RUNTIME_OUTPUT_FILE_NOT_FOUND",
        "ARTIFACT_FILE_INVALID",
        "ARTIFACT_FILE_TOO_LARGE",
    }:
        # OpenHands has already completed this turn. Re-reading the same
        # formal completion cannot change its output contract or file bytes,
        # so the Attempt must become visibly blocked instead of retrying the
        # identical projection indefinitely.
        return True
    return (
        task.task_type == "CLEANUP_ENVIRONMENT_IMAGE"
        and exception.code
        in {
            "ENVIRONMENT_IMAGE_OWNERSHIP_MISMATCH",
            "ENVIRONMENT_IMAGE_TAG_CONFLICT",
        }
    ) or (
        task.task_type == "CLEANUP_ENVIRONMENT_CREDENTIALS"
        and exception.code == "SANDBOX_RESOURCE_CONFLICT"
    )


_ALL_TASK_TYPES = (
    _RUNTIME_TASK_TYPES | _AUXILIARY_TASK_TYPES | _MAINTENANCE_TASK_TYPES | _DELIVERY_TASK_TYPES
)


async def _await_settled(task: asyncio.Future[Any]) -> bool:
    """Wait through repeated caller cancellation without cancelling owned work."""

    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            # The caller reads the final exception after resource cleanup.
            break
    return cancelled


class LeaseHeartbeat:
    """Renew one task lease through independent AsyncSession transactions."""

    def __init__(
        self,
        settings: Settings,
        lease: Lease,
        *,
        interval_seconds: int,
        lease_seconds: int,
        slots: threading.BoundedSemaphore | None = None,
    ) -> None:
        self.settings = settings
        self.lease = lease
        self.interval_seconds = interval_seconds
        self.lease_seconds = lease_seconds
        self.slots = slots or threading.BoundedSemaphore(1)
        self.lost = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"lease-heartbeat-{lease.task_id}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self.interval_seconds + 1)

    def _run(self) -> None:
        asyncio.run(self._run_async())

    async def _run_async(self) -> None:
        # A heartbeat updates exactly one lease row. It must not construct the
        # Worker container's async, blocking, history, poll and control pools
        # for every running task; a single isolated connection is enough.
        engine = create_async_engine(
            self.settings.database_url,
            pool_pre_ping=True,
            poolclass=NullPool,
            connect_args={"options": f"-c statement_timeout={self.settings.statement_timeout_ms}"},
        )
        sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        try:
            while not self._stop.wait(self.interval_seconds):
                try:
                    # The slot covers only the one-row renewal transaction;
                    # it never serializes the task's external Runtime work.
                    with self.slots:
                        async with sessions() as session:
                            renewed = await session.run_sync(
                                lambda db: heartbeat(
                                    db,
                                    self.lease,
                                    lease_seconds=self.lease_seconds,
                                    commit=False,
                                )
                            )
                            if renewed:
                                await session.commit()
                            else:
                                await session.rollback()
                except Exception:
                    self.lost.set()
                    return
                if not renewed:
                    self.lost.set()
                    return
        finally:
            await engine.dispose()


class TaskWorker:
    """Worker process shell with AsyncSession-owned transactions and graceful stop."""

    def __init__(
        self,
        container: Container,
        *,
        collector_runner: Callable[[threading.Event], None] | None = None,
    ) -> None:
        self.container = container
        self._collector_runner = collector_runner
        self._collector_stopping = threading.Event()
        self.owner = container.settings.worker_id or f"worker-{uuid4()}"
        self._stopping = asyncio.Event()
        self._sync_loop: asyncio.AbstractEventLoop | None = None
        self._next_terminal_task_cleanup_at = datetime.now(UTC)
        self._personal_memory_reconciliations: set[asyncio.Task[bool]] = set()

    def stop(self) -> None:
        self._stopping.set()
        self._collector_stopping.set()

    def _contexts(self):
        return (
            settings_context(self.container.settings),
            runtime_context(self.container.runtime),
            artifact_store_context(self.container.artifact_store),
            dependency_builder_context(self.container.dependency_builder),
            plugin_resolver_context(self.container.plugin_resolver),
            sandbox_context(self.container.sandbox),
        )

    @staticmethod
    def _task_tenant_context(task: Any):
        if task.task_type in {
            "GENERATE_AGENT_CONVERSATION_TITLE",
            "SEARCH_AGENT_CONVERSATIONS",
            "CONDENSE_AGENT_CONVERSATION",
            "CLEANUP_DRAFT_ATTACHMENT",
            "DELETE_AGENT_CONVERSATION_FAMILY",
            "EXPIRE_AGENT_SIDEBAR_CONVERSATION",
            "DELETE_NODE_RUN_RECORD",
            "DELETE_AUTOMATIC_RUN_RECORD",
            "DELETE_FLOW_RUN_SCHEDULE",
            "CLEANUP_DELETED_CONVERSATION_ATTACHMENTS",
            "CLEANUP_AGENT_WORK_DIRECTORY",
            "DELETE_MANAGED_AGENT_CONVERSATIONS",
            "POLL_RESPONSE_HANDLER",
            "POLL_RESPONSE_TRIAGE",
            "DISPATCH_RESPONSE_HANDLER",
            "DISPATCH_RESPONSE_TRIAGE",
            "DELIVER_AGENT_CONVERSATION_SCHEDULE",
            "DELIVER_PERSONAL_ASSISTANT_PROPOSAL",
            "BOOTSTRAP_CASE_CONTROL_ROUND",
            "DELIVER_CASE_FEEDBACK",
            "WATCH_AGENT_TASK_TIMEOUT",
            "CONFIRM_AGENT_TASK_TIMEOUT",
            "RESUME_AGENT_TASK_TIMEOUT",
        }:
            return tenant_user(task.owner_user_id)
        return tenant_bypass()

    async def recover_startup(self) -> None:
        settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox = (
            self._contexts()
        )
        with settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox:
            with tenant_bypass():
                async with self.container.database.session() as session:
                    try:
                        await session.run_sync(
                            lambda db: (
                                mark_uow_owned(db),
                                recover_expired(db, commit=False),
                            )[1]
                        )
                        await session.run_sync(
                            lambda db: (mark_uow_owned(db), recover_runtime_deliveries(db))[1]
                        )
                        await session.run_sync(recover_feedback)
                        await session.run_sync(
                            lambda db: (mark_uow_owned(db), scan_due_flow_run_schedules(db))[1]
                        )
                        await session.run_sync(
                            lambda db: (
                                mark_uow_owned(db),
                                conversation_schedules.scan_due_schedules(db),
                            )[1]
                        )
                        await session.run_sync(recover_missing_dispatches)
                        await session.run_sync(recover_missing_handler_dispatches)
                        await session.run_sync(recover_completed_batch_polls)
                        await session.run_sync(recover_completed_work_polls)
                        await session.run_sync(scan_pending_spaces)
                        await session.run_sync(prepare_pending_issue_work)
                        await session.run_sync(
                            lambda db: (
                                mark_uow_owned(db),
                                recover_environment_cleanup_tasks(db, commit=False),
                            )[1]
                        )
                        await session.run_sync(
                            lambda db: (
                                mark_uow_owned(db),
                                ensure_default_agent_workspace(db),
                            )[1]
                        )
                        await session.commit()
                    except BaseException:
                        await session.rollback()
                        raise

    async def run_once(self, *, task_types: frozenset[str] | None = None) -> bool:
        settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox = (
            self._contexts()
        )
        with settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox:
            async with self.container.database.session() as session:
                with tenant_bypass():
                    claimed = await session.run_sync(
                        lambda db: claim(
                            db,
                            self.owner,
                            lease_seconds=self.container.settings.task_lease_seconds,
                            task_types=task_types,
                            commit=False,
                        )
                    )
                if claimed is None:
                    await session.rollback()
                    return False
                await session.commit()

            task, lease = claimed
            renewer = LeaseHeartbeat(
                self.container.settings,
                lease,
                interval_seconds=self.container.settings.task_heartbeat_seconds,
                lease_seconds=self.container.settings.task_lease_seconds,
                slots=self.container.heartbeat_slots,
            )
            renewer.start()
            execution = asyncio.create_task(self._execute_claimed_task(task, lease))
            cancelled = False
            try:
                # A handler running in an executor cannot be preempted. The
                # heartbeat must cover its commit/rollback and failure record,
                # even if shutdown cancels this coroutine more than once.
                cancelled = await _await_settled(execution)
                try:
                    execution.result()
                except Exception as exc:
                    if not renewer.lost.is_set():
                        error = (
                            f"{exc.code}: {exc.message}"
                            if isinstance(exc, DomainError)
                            else str(exc)
                        )
                        failure = asyncio.create_task(self._fail_task(lease, task, error, exc))
                        cancelled |= await _await_settled(failure)
                        failure.result()
            finally:
                stopping = asyncio.create_task(asyncio.to_thread(renewer.stop))
                cancelled |= await _await_settled(stopping)
                stopping.result()
            if cancelled:
                raise asyncio.CancelledError
            return True

    def _task_execution_resources(
        self, task: Any
    ) -> tuple[Any, asyncio.Semaphore, sessionmaker[Session]]:
        """Return the isolated executor/pool assigned to one claimed task."""

        if task.task_type in _POLL_TASK_TYPES:
            poll_sessions = self.container.database.poll_sessions
            if poll_sessions is None:
                raise RuntimeError("Worker poll execution requires a dedicated poll database pool")
            return (
                self.container.poll_executor,
                self.container.poll_io_slots,
                poll_sessions,
            )
        if task.task_type in _AUXILIARY_TASK_TYPES:
            auxiliary_sessions = self.container.database.auxiliary_sessions
            if auxiliary_sessions is None:
                raise RuntimeError("Worker auxiliary execution requires a dedicated database pool")
            return (
                self.container.auxiliary_executor,
                self.container.auxiliary_io_slots,
                auxiliary_sessions,
            )
        return (
            self.container.blocking_executor,
            self.container.blocking_io_slots,
            self.container.database.blocking_sessions,
        )

    async def _execute_claimed_task(self, task: Any, lease: Lease) -> bool:
        """Run synchronous task work off-loop in its bounded execution lane."""

        executor, slots, session_factory = self._task_execution_resources(task)

        def execute() -> bool:
            with self._task_tenant_context(task):
                with session_factory() as session:
                    mark_uow_owned(session)
                    try:
                        try:
                            handle(session, task, lease)
                        except TaskDeferred as waiting:
                            completed = defer(session, lease, waiting, commit=False)
                        else:
                            completed = succeed(session, lease, commit=False)
                        if not completed:
                            session.rollback()
                            run_rollback_actions(session)
                            return False
                        session.commit()
                    except BaseException:
                        session.rollback()
                        run_rollback_actions(session)
                        raise
                    run_commit_actions(session)
                    return True

        async with slots:
            context = contextvars.copy_context()
            completion = asyncio.get_running_loop().run_in_executor(
                executor,
                context.run,
                execute,
            )
            # Event-loop shutdown may cancel this task directly, bypassing
            # run_once's shield. Retain the slot until the sync transaction and
            # its commit/rollback callbacks have actually finished.
            await _await_settled(completion)
            return completion.result()

    async def _fail_task(
        self,
        lease: Lease,
        task: Any,
        error: str,
        exception: Exception,
    ) -> None:
        permanent = _is_permanent_task_failure(task, exception)
        retry_delay_seconds = getattr(exception, "retry_delay_seconds", None)
        # Claimed tasks are global delivery records, but their terminal effects
        # can target tenant-scoped aggregates.  Failure handling runs outside
        # ``_execute_claimed_task`` and therefore must restore the same
        # privileged worker context before it can transition the aggregate
        # out of an in-flight state.
        with tenant_bypass():
            async with self.container.database.session() as session:
                failed = await session.run_sync(
                    lambda db: fail(
                        db,
                        lease,
                        error,
                        permanent=permanent,
                        retry_delay_seconds=retry_delay_seconds,
                        commit=False,
                    )
                )
                if failed:
                    await session.run_sync(
                        lambda db: record_terminal_failure(db, lease.task_id, error)
                    )
                    await session.commit()
                else:
                    await session.rollback()

    async def run_maintenance(self) -> int:
        settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox = (
            self._contexts()
        )
        with settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox:
            with tenant_bypass():
                async with self.container.database.session() as session:
                    try:
                        # A process can restart in the narrow interval before a
                        # claimed task's lease expires. Startup recovery then sees
                        # it as live, but without this recurring sweep it remains
                        # RUNNING forever once its lease elapses.
                        await session.run_sync(
                            lambda db: (
                                mark_uow_owned(db),
                                recover_expired(db, commit=False),
                            )[1]
                        )
                        expired = await session.run_sync(
                            lambda db: (
                                mark_uow_owned(db),
                                expire_setup_sessions(db, commit=False),
                            )[1]
                        )
                        await session.run_sync(
                            lambda db: recover_environment_cleanup_tasks(db, commit=False)
                        )
                        await session.run_sync(
                            lambda db: recover_default_agent_workspace_runtime_task(db)
                        )
                        await session.run_sync(recover_response_agent_workspace_runtime_task)
                        await session.run_sync(
                            lambda db: (mark_uow_owned(db), recover_runtime_deliveries(db))[1]
                        )
                        await session.run_sync(recover_feedback)
                        await session.run_sync(
                            lambda db: (mark_uow_owned(db), scan_due_flow_run_schedules(db))[1]
                        )
                        await session.run_sync(
                            lambda db: (
                                mark_uow_owned(db),
                                conversation_schedules.scan_due_schedules(db),
                            )[1]
                        )
                        await session.run_sync(recover_missing_dispatches)
                        await session.run_sync(recover_missing_handler_dispatches)
                        await session.run_sync(recover_completed_batch_polls)
                        await session.run_sync(recover_completed_work_polls)
                        await session.run_sync(scan_pending_spaces)
                        await session.run_sync(prepare_pending_issue_work)
                        now = datetime.now(UTC)
                        if now >= self._next_terminal_task_cleanup_at:
                            deleted = await session.run_sync(
                                lambda db: cleanup_terminal(
                                    db,
                                    retention_days=self.container.settings.task_terminal_retention_days,
                                    batch_size=self.container.settings.task_terminal_cleanup_batch_size,
                                    now=now,
                                    commit=False,
                                )
                            )
                            cleanup_delay = (
                                self.container.settings.task_terminal_cleanup_backlog_seconds
                                if deleted
                                == self.container.settings.task_terminal_cleanup_batch_size
                                else self.container.settings.task_terminal_cleanup_seconds
                            )
                            self._next_terminal_task_cleanup_at = now + timedelta(
                                seconds=cleanup_delay
                            )
                            if deleted:
                                logger.info(
                                    "Deleted %s expired terminal background tasks",
                                    deleted,
                                )
                        # Publish maintenance intent before the reconciler opens its
                        # independent short control transactions.
                        await session.commit()
                        await session.run_sync(reconcile_managed_sandboxes)
                        await self.run_usage_reconciliation()
                        return expired
                    except BaseException:
                        await session.rollback()
                        raise

    async def _read_usage_snapshot(self, binding_id: str):
        """Read formal Runtime usage without holding a database transaction."""

        def read():
            with self.container.database.blocking_sessions() as db:
                with tenant_bypass():
                    handle = usage_reconciliation.resolve_handle(db, binding_id)
                    # The locator query opened a transaction. Never retain it
                    # while waiting on the OpenHands Agent Server.
                    db.rollback()
                    return self.container.runtime.read_active_events(handle)

        async with self.container.blocking_io_slots:
            context = contextvars.copy_context()
            return await asyncio.get_running_loop().run_in_executor(
                self.container.blocking_executor, context.run, read
            )

    async def _record_usage_reconciliation_failure(self, binding_id: str) -> None:
        async with self.container.database.session() as session:
            with tenant_bypass():
                await session.run_sync(
                    lambda db: usage_reconciliation.record_failure(
                        db,
                        binding_id,
                        retry_seconds=self.container.settings.usage_reconciliation_retry_seconds,
                    )
                )
            await session.commit()

    async def _record_usage_reconciliation_success(self, binding_id: str, batch: Any) -> None:
        async with self.container.database.session() as session:
            with tenant_bypass():
                await session.run_sync(
                    lambda db: usage_reconciliation.record_success(db, binding_id, batch)
                )
            await session.commit()

    async def run_usage_reconciliation(self) -> int:
        """Reconcile a bounded due page of native cumulative token usage.

        The database claim and projection writes are short transactions. The
        potentially slow OpenHands read occurs outside either transaction and
        uses the existing Worker I/O bound. Failure merely schedules a retry;
        it never changes Conversation state or blocks task delivery.
        """

        async with self.container.database.session() as session:
            with tenant_bypass():
                binding_ids = await session.run_sync(
                    lambda db: usage_reconciliation.claim_due_bindings(
                        db,
                        interval_seconds=self.container.settings.usage_reconciliation_seconds,
                        limit=self.container.settings.usage_reconciliation_batch_size,
                    )
                )
            await session.commit()

        reconciled = 0
        for binding_id in binding_ids:
            try:
                batch = await self._read_usage_snapshot(binding_id)
            except Exception:
                # A reconnecting Runtime must not make the Worker maintenance
                # loop fail. The short retry delay lets a replacement quickly
                # publish its preserved OpenHands counters.
                logger.debug(
                    "OpenHands usage reconciliation deferred binding_id=%s",
                    binding_id,
                    exc_info=True,
                )
                await self._record_usage_reconciliation_failure(binding_id)
                continue
            await self._record_usage_reconciliation_success(binding_id, batch)
            reconciled += 1
        return reconciled

    async def _read_personal_memory_transcript(
        self, claim: memory_sync.MemorySyncClaim
    ) -> memory_sync.MemoryTranscript:
        """Read formal history outside a database transaction and ASGI loop."""

        def read() -> memory_sync.MemoryTranscript:
            with self.container.database.blocking_sessions() as db:
                with tenant_bypass():
                    return memory_sync.read_transcript(db, claim)

        async with self.container.blocking_io_slots:
            context = contextvars.copy_context()
            return await asyncio.get_running_loop().run_in_executor(
                self.container.blocking_executor, context.run, read
            )

    async def _record_personal_memory_result(
        self,
        claim: memory_sync.MemorySyncClaim,
        transcript: memory_sync.MemoryTranscript | None,
        error: Exception | None,
    ) -> bool:
        """Persist a remote retain result in a separate short transaction."""

        def record() -> bool:
            with self.container.database.blocking_sessions() as db:
                with tenant_bypass():
                    if transcript is None or error is not None:
                        code = (
                            error.code if isinstance(error, DomainError) else "MEMORY_SYNC_FAILED"
                        )
                        memory_sync.record_failure(
                            db,
                            claim,
                            retry_seconds=self.container.settings.hindsight_sync_seconds,
                            code=code,
                        )
                        db.commit()
                        return False
                    changed = memory_sync.sync_transcript(
                        db, claim, transcript, self.container.settings
                    )
                    db.commit()
                    return changed

        async with self.container.blocking_io_slots:
            context = contextvars.copy_context()
            return await asyncio.get_running_loop().run_in_executor(
                self.container.blocking_executor, context.run, record
            )

    async def _synchronize_personal_memory_claim(
        self, sync_claim: memory_sync.MemorySyncClaim
    ) -> bool:
        """Synchronize one claim without letting a long history block its peers."""

        try:
            transcript = await self._read_personal_memory_transcript(sync_claim)
        except Exception as exc:
            code = exc.code if isinstance(exc, DomainError) else type(exc).__name__
            logger.warning(
                "Personal memory read deferred code=%s",
                code,
            )
            await self._record_personal_memory_result(sync_claim, None, exc)
            return False
        try:
            return await self._record_personal_memory_result(sync_claim, transcript, None)
        except Exception as exc:
            # Do not log a response body, endpoint, document content, or
            # credentials. The retry ledger contains only a stable code.
            code = exc.code if isinstance(exc, DomainError) else type(exc).__name__
            logger.warning(
                "Personal memory retain deferred code=%s",
                code,
            )
            await self._record_personal_memory_result(sync_claim, None, exc)
            return False

    def _collect_personal_memory_results(self) -> int:
        """Reap completed background claims and propagate no task exception."""

        synchronized = 0
        for task in tuple(self._personal_memory_reconciliations):
            if not task.done():
                continue
            self._personal_memory_reconciliations.remove(task)
            try:
                synchronized += int(task.result())
            except asyncio.CancelledError:
                continue
            except Exception:
                logger.exception("Personal memory claim task failed unexpectedly")
        return synchronized

    async def run_personal_memory_reconciliation(self) -> int:
        """Backfill and maintain every active user's formal conversations.

        A configured Hindsight URL is the explicit feature gate.  Once it is
        enabled, missing synchronization rows are due immediately, so existing
        conversations are backfilled without any browser-driven migration.
        """

        if not personal_hindsight.configured(self.container.settings):
            return 0
        async with self.container.database.session() as session:
            with tenant_bypass():
                await session.run_sync(
                    lambda db: memory_sync.purge_shared_flow_node_memory(
                        db, self.container.settings
                    )
                )
            await session.commit()
        synchronized = self._collect_personal_memory_results()
        capacity = max(
            0,
            self.container.settings.hindsight_sync_batch_size
            - len(self._personal_memory_reconciliations),
        )
        if capacity == 0:
            return synchronized
        async with self.container.database.session() as session:
            with tenant_bypass():
                claims = await session.run_sync(
                    lambda db: memory_sync.claim_due_bindings(
                        db,
                        interval_seconds=self.container.settings.hindsight_sync_seconds,
                        limit=capacity,
                    )
                )
            await session.commit()
        for sync_claim in claims:
            task = asyncio.create_task(
                self._synchronize_personal_memory_claim(sync_claim),
                name="worker-personal-memory-claim",
            )
            self._personal_memory_reconciliations.add(task)
        return synchronized

    async def run_personal_proactive_evaluation(self) -> int:
        """Evaluate claimed outreach signals outside database transactions.

        The provider snapshot, formal event window, and provider call all run
        in the bounded blocking-I/O pool.  A separate short transaction records
        either a validated candidate, a no-contact conclusion, or a retry.
        """

        async with self.container.database.session() as session:
            with tenant_bypass():
                claims = await session.run_sync(proactive_evaluation.claim_due_signals)
            await session.commit()

        async def evaluate(evaluation_claim: proactive_evaluation.EvaluationClaim) -> bool:
            def work() -> bool:
                with self.container.database.blocking_sessions() as db:
                    try:
                        with tenant_bypass():
                            plan = proactive_evaluation.prepare_evaluation(db, evaluation_claim)
                            decision = proactive_evaluation.evaluate_plan(plan)
                            proactive_evaluation.record_evaluation(db, evaluation_claim, decision)
                        db.commit()
                        return True
                    except Exception as exc:
                        db.rollback()
                        configuration_error = isinstance(
                            exc, proactive_evaluation.EvaluationConfigurationError
                        )
                        with tenant_bypass():
                            proactive_evaluation.record_evaluation_failure(
                                db,
                                evaluation_claim,
                                code=(
                                    proactive_evaluation.MODEL_CONFIG_INVALID
                                    if configuration_error
                                    else exc.code
                                    if isinstance(exc, DomainError)
                                    else proactive_evaluation.EVALUATION_UNAVAILABLE
                                ),
                                retryable=not configuration_error,
                            )
                        db.commit()
                        logger.warning(
                            "Personal proactive evaluation deferred signal_id=%s "
                            "error=%s configuration=%s",
                            evaluation_claim.signal_id,
                            type(exc).__name__,
                            configuration_error,
                        )
                        return False

            async with self.container.blocking_io_slots:
                context = contextvars.copy_context()
                return await asyncio.get_running_loop().run_in_executor(
                    self.container.blocking_executor, context.run, work
                )

        completed = 0
        for evaluation_claim in claims:
            if await evaluate(evaluation_claim):
                completed += 1
        return completed

    def _run_sync(self, operation: Coroutine[Any, Any, Any]) -> Any:
        if self._sync_loop is None:
            self._sync_loop = asyncio.new_event_loop()
        return self._sync_loop.run_until_complete(operation)

    def _recover_startup(self) -> None:
        """Synchronous test adapter; production calls ``recover_startup`` directly."""

        self._run_sync(self.recover_startup())

    def _run_once_sync(self) -> bool:
        """Synchronous test adapter backed by the same persistent async event loop."""

        return bool(self._run_sync(self.run_once()))

    def _lane_specs(self) -> tuple[tuple[str, frozenset[str], int], ...]:
        """Partition the configured process capacity into disjoint task classes."""

        concurrency = self.container.settings.worker_concurrency
        if concurrency == 1:
            return (("all", _ALL_TASK_TYPES, 1),)
        if concurrency == 2:
            # A two-slot deployment cannot reserve every class independently.
            # Keep the historical partition instead of silently starving
            # delivery; production defaults to four slots and uses the full
            # poll/control isolation below.
            return (
                ("runtime", _RUNTIME_TASK_TYPES, 1),
                (
                    "delivery",
                    _DELIVERY_TASK_TYPES | _AUXILIARY_TASK_TYPES | _MAINTENANCE_TASK_TYPES,
                    1,
                ),
            )
        if concurrency == 3:
            return (
                ("runtime-control", _RUNTIME_CONTROL_TASK_TYPES, 1),
                ("runtime-poll", _POLL_TASK_TYPES, 1),
                (
                    "delivery-maintenance",
                    _DELIVERY_TASK_TYPES | _AUXILIARY_TASK_TYPES | _MAINTENANCE_TASK_TYPES,
                    1,
                ),
            )
        if concurrency == 4:
            return (
                ("runtime-control", _RUNTIME_CONTROL_TASK_TYPES, 1),
                ("runtime-poll", _POLL_TASK_TYPES, 1),
                ("delivery", _DELIVERY_TASK_TYPES, 1),
                ("auxiliary-maintenance", _AUXILIARY_TASK_TYPES | _MAINTENANCE_TASK_TYPES, 1),
            )
        poll_slots = min(
            self.container.settings.runtime_poll_worker_concurrency,
            concurrency - 4,
        )
        control_slots = max(1, (concurrency - poll_slots - 2) // 2)
        delivery_slots = concurrency - poll_slots - control_slots - 2
        return (
            ("runtime-control", _RUNTIME_CONTROL_TASK_TYPES, control_slots),
            ("runtime-poll", _POLL_TASK_TYPES, poll_slots),
            ("delivery", _DELIVERY_TASK_TYPES, delivery_slots),
            ("auxiliary", _AUXILIARY_TASK_TYPES, 1),
            ("maintenance", _MAINTENANCE_TASK_TYPES, 1),
        )

    async def _run_lane(self, name: str, task_types: frozenset[str]) -> None:
        while not self._stopping.is_set():
            try:
                progressed = await self.run_once(task_types=task_types)
            except Exception:
                logger.exception("Worker %s lane failed while processing a task", name)
                progressed = False
            if not progressed:
                try:
                    await asyncio.wait_for(self._stopping.wait(), timeout=0.5)
                except TimeoutError:
                    pass

    async def _maintenance_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                await asyncio.wait_for(
                    self._stopping.wait(),
                    timeout=self.container.settings.terminal_environment_cleanup_seconds,
                )
                return
            except TimeoutError:
                pass
            try:
                await self.run_maintenance()
            except Exception:
                # A transient Docker failure must not stop task delivery. The
                # setup row retains its container ID, so a later pass can retry.
                logger.exception("Terminal environment maintenance failed")

    async def _personal_memory_loop(self) -> None:
        """Synchronize memory independently of unrelated maintenance work.

        Historical memory backfill can require many slow Runtime reads and
        Hindsight retain calls.  It must neither wait behind nor be prevented
        by terminal, runtime, or schedule maintenance failures.  The
        reconciliation function itself uses short transactions and its durable
        checkpoint makes immediate execution after a Worker restart safe.
        """

        while not self._stopping.is_set():
            try:
                settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox = (
                    self._contexts()
                )
                with settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox:
                    await self.run_personal_memory_reconciliation()
                    await self.run_personal_proactive_evaluation()
                    from flowweave.modules.personal_assistant.application.proactive import (
                        reconcile_event_pool,
                        reconcile_signals,
                        reconcile_weekly_reviews,
                    )

                    async with self.container.database.session() as session:
                        with tenant_bypass():
                            await session.run_sync(reconcile_signals)
                            await session.run_sync(reconcile_weekly_reviews)
                            await session.run_sync(reconcile_event_pool)
                        await session.commit()
            except Exception:
                logger.exception("Personal memory reconciliation failed")
            try:
                await asyncio.wait_for(
                    self._stopping.wait(),
                    timeout=self.container.settings.hindsight_sync_seconds,
                )
                return
            except TimeoutError:
                pass

    async def _run_response_collector(self) -> None:
        """Drain an authorized collector before shared DB/Runtime resources close.

        No source is inferred here. Bootstrap must supply an ownership-verified
        runner; without one this lifecycle is disabled. A separate executor
        keeps a persistent source out of task delivery and polling capacity.
        """
        runner = self._collector_runner
        if runner is None:
            return
        context = contextvars.copy_context()
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="response-collector")

        def execute_collector() -> None:
            # Long-lived collector delivery uses the same explicitly bound
            # settings, artifact store and Runtime adapters as Worker tasks.
            settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox = (
                self._contexts()
            )
            with settings, runtime, artifacts, dependency_builder, plugin_resolver, sandbox:
                runner(self._collector_stopping)

        future = asyncio.get_running_loop().run_in_executor(
            executor, context.run, execute_collector
        )
        cancelled = False
        try:
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                cancelled = True
            finally:
                self._collector_stopping.set()
                cancelled |= await _await_settled(future)
                future.result()
        finally:
            await asyncio.to_thread(executor.shutdown, wait=True, cancel_futures=True)
        if cancelled:
            raise asyncio.CancelledError

    def _observe_response_collector(self, task: asyncio.Task[None]) -> None:
        """Observe collector failure immediately without exposing source details.

        Do not restart here: the Provider may still be fencing a remote process.
        Other delivery lanes remain available for already persisted events.
        """
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error("Response collector failed; source fencing must complete before restart")
            self.container.metrics.gauge("flowweave_response_collector_failed", 1)
        elif self._collector_runner is not None and not self._stopping.is_set():
            logger.warning("Response collector exited before Worker shutdown")
            self.container.metrics.gauge("flowweave_response_collector_failed", 1)

    async def run_until_stopped(self) -> None:
        await self.recover_startup()
        workers = [
            asyncio.create_task(self._run_lane(name, task_types), name=f"worker-{name}")
            for name, task_types, slots in self._lane_specs()
            for _ in range(slots)
        ]
        maintenance = asyncio.create_task(self._maintenance_loop(), name="worker-maintenance")
        personal_memory = asyncio.create_task(
            self._personal_memory_loop(), name="worker-personal-memory"
        )
        collector = asyncio.create_task(
            self._run_response_collector(), name="worker-response-collector"
        )
        collector.add_done_callback(self._observe_response_collector)
        try:
            await self._stopping.wait()
        finally:
            self.stop()
            collector_done = asyncio.gather(collector, return_exceptions=True)
            collector_cancelled = await _await_settled(collector_done)
            collector_results = collector_done.result()
            if any(isinstance(result, BaseException) for result in collector_results):
                logger.error(
                    "Response collector stopped with an error; inspect protected diagnostics"
                )
            # Let claimed work settle and stop its lease heartbeat before the
            # process disposes the bounded executor. The loops see _stopping
            # after the current task and do not claim another one.
            workers_done = asyncio.gather(*workers, return_exceptions=True)
            cancelled = collector_cancelled | await _await_settled(workers_done)
            workers_done.result()
            maintenance.cancel()
            maintenance_done = asyncio.gather(maintenance, return_exceptions=True)
            cancelled |= await _await_settled(maintenance_done)
            maintenance_done.result()
            personal_memory.cancel()
            personal_memory_done = asyncio.gather(personal_memory, return_exceptions=True)
            cancelled |= await _await_settled(personal_memory_done)
            personal_memory_done.result()
            for task in self._personal_memory_reconciliations:
                task.cancel()
            memory_claims_done = asyncio.gather(
                *self._personal_memory_reconciliations, return_exceptions=True
            )
            cancelled |= await _await_settled(memory_claims_done)
            memory_claims_done.result()
            if cancelled:
                raise asyncio.CancelledError


async def run_worker(settings: Settings) -> None:
    container = build_container(settings, role="worker")
    from flowweave.modules.response_spaces.application.collector_worker import build_collector_runner

    worker = TaskWorker(container, collector_runner=build_collector_runner(container))
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signal_name, worker.stop)
    try:
        await worker.run_until_stopped()
    finally:
        closing = asyncio.create_task(container.close())
        cancelled = await _await_settled(closing)
        closing.result()
        if cancelled:
            raise asyncio.CancelledError


def main() -> None:
    asyncio.run(run_worker(Settings()))


if __name__ == "__main__":
    main()
