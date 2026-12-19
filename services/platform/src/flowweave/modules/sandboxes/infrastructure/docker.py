from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import cast

from flowweave.bootstrap.settings import Settings
from flowweave.modules.sandboxes.infrastructure.models import ManagedSandbox
from flowweave.runtime.auth import derive_runtime_session_key
from flowweave.shared.errors import DomainError
from flowweave.shared.infrastructure.docker_control import (
    DockerControlError,
    DockerOwnershipError,
    FlowWeaveNetworkPlan,
    docker_network_pool_conflict,
    docker_resource_is_absent,
    remove_owned_container,
    remove_owned_network,
    remove_owned_volume,
    run_docker_with_storage_quota_fallback,
)
from flowweave.shared.infrastructure.docker_controller import (
    DockerControllerClient,
    DockerControllerError,
    controller_is_remote,
)

_NPM_CACHE_MOUNT = "/tmp/flowweave-package-cache"
_NPM_CACHE_ENV = f"NPM_CONFIG_CACHE={_NPM_CACHE_MOUNT}/npm"


def _npm_cache_tmpfs(uid: int) -> str:
    # npx runs package binaries directly from the cache. Keep exec scoped to
    # this disposable mount and leave the rest of /tmp non-executable.
    return f"{_NPM_CACHE_MOUNT}:rw,nosuid,nodev,exec,size=1g,uid={uid},gid={uid},mode=0700"


_RUNTIME_SPEC_FIELDS = frozenset(
    {
        "workspace_relative",
        "port",
        "environment_id",
        "environment_version_id",
        "environment_version_no",
        "flow_run_id",
        "node_attempt_id",
        "agent_workspace_id",
        "agent_user_id",
        "runtime_allocation_id",
        "runtime_allocation_relative",
        "runtime_secret_reference_id",
        "project_flow_run_id",
        "project_allocation_id",
        "project_allocation_relative",
        "project_record_id",
        "cpu_limit",
        "memory_limit",
        "storage_limit",
        "runtime_openhands_version",
        "runtime_source_commit",
        "runtime_source_ref",
    }
)
_PRE_SHARED_PROJECT_RUNTIME_SPEC_FIELDS = _RUNTIME_SPEC_FIELDS - {
    "project_flow_run_id",
    "project_allocation_id",
    "project_allocation_relative",
    "project_record_id",
}
_PRE_NODE_ATTEMPT_RUNTIME_SPEC_FIELDS = _PRE_SHARED_PROJECT_RUNTIME_SPEC_FIELDS - {
    "node_attempt_id"
}



_LIST_LISTENING_PROCESSES = r'''
import json
import os
from pathlib import Path


def listen_inodes(path):
    found = {}
    try:
        lines = Path(path).read_text().splitlines()[1:]
    except OSError:
        return found
    for line in lines:
        fields = line.split()
        if len(fields) < 10 or fields[3] != "0A":
            continue
        try:
            port = int(fields[1].rsplit(":", 1)[1], 16)
        except ValueError:
            continue
        if port not in {8000}:
            found[fields[9]] = port
    return found


inodes = {**listen_inodes("/proc/net/tcp"), **listen_inodes("/proc/net/tcp6")}
clock_ticks = os.sysconf("SC_CLK_TCK")
uptime_seconds = float(Path("/proc/uptime").read_text().split()[0])
services = []
for entry in os.listdir("/proc"):
    if not entry.isdigit() or entry == "1":
        continue
    pid = int(entry)
    try:
        fd_dir = Path(f"/proc/{pid}/fd")
        ports = sorted({
            inodes[target[8:-1]]
            for fd in fd_dir.iterdir()
            if (target := os.readlink(fd)).startswith("socket:[") and target.endswith("]")
            and target[8:-1] in inodes
        })
        if not ports:
            continue
        stat_fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        cmdline = [
            value.decode(errors="replace")
            for value in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            if value
        ]
        if not cmdline:
            continue
        cwd = os.readlink(f"/proc/{pid}/cwd")
        services.append({
            "pid": pid,
            "started_ticks": stat_fields[19],
            "age_seconds": max(0, int(uptime_seconds - int(stat_fields[19]) / clock_ticks)),
            "process_group_id": int(stat_fields[2]),
            "command": " ".join(cmdline)[:2000],
            "working_directory": cwd if cwd.startswith("/runtime/workspace/project") else None,
            "ports": ports,
        })
    except (
        FileNotFoundError, PermissionError, ProcessLookupError, OSError, ValueError, IndexError
    ):
        continue
print(json.dumps(services, separators=(",", ":")))
'''

_STOP_LISTENING_PROCESS = r'''
import json
import os
import signal
import sys
import time

pid = int(sys.argv[1])
expected_started = sys.argv[2]
stopped = False
try:
    fields = open(f"/proc/{pid}/stat", encoding="utf-8").read().rsplit(")", 1)[1].split()
    if fields[19] != expected_started:
        raise ProcessLookupError
    parents = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            parts = open(f"/proc/{entry}/stat", encoding="utf-8").read().rsplit(")", 1)[1].split()
            parents.setdefault(int(parts[1]), []).append(int(entry))
        except (OSError, ValueError, IndexError):
            continue
    descendants = []
    pending = [pid]
    while pending:
        current = pending.pop()
        children = parents.get(current, [])
        descendants.extend(children)
        pending.extend(children)
    targets = [*reversed(descendants), pid]
    for target in targets:
        try:
            os.kill(target, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if not any(os.path.exists(f"/proc/{target}") for target in targets):
            stopped = True
            break
        time.sleep(0.1)
    if not stopped:
        for target in targets:
            try:
                os.kill(target, signal.SIGKILL)
            except ProcessLookupError:
                pass
        stopped = True
except (FileNotFoundError, PermissionError, ProcessLookupError, OSError, ValueError, IndexError):
    pass
print(json.dumps({"stopped": stopped}))
'''


@dataclass(frozen=True, slots=True)
class DockerObservation:
    resource_id: str
    resource_name: str
    resource_identifier: str
    state: str
    labels: dict[str, str]
    resource_type: str = "container"


@dataclass(frozen=True, slots=True)
class DockerResourceUsage:
    """A point-in-time usage observation for one owned Runtime container."""

    cpu_usage_percent: float
    memory_usage_bytes: int
    storage_usage_bytes: int | None
    storage_limit: str | None


@dataclass(frozen=True, slots=True)
class DockerDrainResult:
    """Physical fencing result for one old Agent Server generation."""

    graceful: bool
    stopped: bool


class DockerSandboxProvider:
    """Narrow Docker adapter. Callers cannot supply arbitrary flags or mounts."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.network_plan = FlowWeaveNetworkPlan(
            settings.flowweave_runtime_network_pool,
            settings.flowweave_runtime_network_prefix,
        )

    def require_enabled(self) -> None:
        if self.settings.terminal_environment_backend != "docker":
            raise DomainError(
                "ENVIRONMENT_BACKEND_DISABLED",
                "Terminal environment management is not enabled on this server",
                503,
            )

    def _run(self, command: list[str], *, timeout: int = 60) -> str:
        try:
            completed = run_docker_with_storage_quota_fallback(
                command,
                timeout=timeout,
                runner=subprocess.run,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DomainError(
                "SANDBOX_BACKEND_UNAVAILABLE",
                "The Docker sandbox backend is unavailable",
                503,
            ) from exc
        if completed.returncode:
            detail = (completed.stderr or completed.stdout)[-4000:]
            raise DomainError(
                "SANDBOX_DOCKER_FAILED",
                "The Docker sandbox operation failed",
                502,
                {"detail": detail},
            )
        return completed.stdout.strip()

    @staticmethod
    def _absent(exc: DomainError, resource: str = "container") -> bool:
        detail = str(exc.details.get("detail") or "").lower()
        return exc.code == "SANDBOX_DOCKER_FAILED" and docker_resource_is_absent(detail, resource)

    @staticmethod
    def _hash_spec(spec: Mapping[str, object]) -> str:
        encoded = json.dumps(
            spec, ensure_ascii=True, separators=(",", ":"), sort_keys=True
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    @classmethod
    def _spec_hash(cls, resource: ManagedSandbox) -> str:
        # The bound flag is a mutable lease marker. All remaining fields are
        # part of the immutable Docker contract. Runtime Provider request
        # models may grow nullable optional fields over time; absence and None
        # have the same validated meaning, so neither may rotate a physical
        # container's identity hash.
        immutable = dict(resource.spec_json or {})
        immutable.pop("bound", None)
        if resource.kind == "AGENT_RUNTIME":
            immutable = {key: value for key, value in immutable.items() if value is not None}
        return cls._hash_spec(immutable)

    @classmethod
    def _compatible_spec_hashes(cls, resource: ManagedSandbox) -> frozenset[str]:
        """Return exact hashes emitted by recognized historical Runtime schemas."""

        accepted = {cls._spec_hash(resource)}
        if resource.kind != "AGENT_RUNTIME":
            return frozenset(accepted)
        spec = dict(resource.spec_json or {})
        spec.pop("bound", None)
        if not set(spec).issubset(_RUNTIME_SPEC_FIELDS):
            return frozenset(accepted)

        # Old ledgers can include OpenHands provenance fields that were once
        # added to the immutable Docker label. Preserve both historical hash
        # forms, but never treat those metadata fields as an admission check.
        without_server_metadata = {
            key: value
            for key, value in spec.items()
            if key
            not in {
                "runtime_openhands_version",
                "runtime_source_commit",
                "runtime_source_ref",
            }
        }
        accepted.add(cls._hash_spec(without_server_metadata))
        accepted.add(
            cls._hash_spec(
                {
                    key: spec.get(key)
                    for key in _RUNTIME_SPEC_FIELDS
                    if key
                    not in {
                        "runtime_openhands_version",
                        "runtime_source_commit",
                        "runtime_source_ref",
                    }
                }
            )
        )

        # RuntimeProviderSpec historically serialized every optional field,
        # including None. Keep accepting the schema shipped with
        # node_attempt_id so containers created by that release remain valid.
        expanded = {key: spec.get(key) for key in _RUNTIME_SPEC_FIELDS}
        accepted.add(cls._hash_spec(expanded))
        project_fields = (
            spec.get("project_flow_run_id"),
            spec.get("project_allocation_id"),
            spec.get("project_allocation_relative"),
            spec.get("project_record_id"),
        )
        if not any(value is not None for value in project_fields):
            historical_project = {
                key: spec.get(key) for key in _PRE_SHARED_PROJECT_RUNTIME_SPEC_FIELDS
            }
            accepted.add(cls._hash_spec(historical_project))

        # Containers created before node_attempt_id existed carry the same
        # expanded model dump without that one field. This compatibility is
        # valid only when the current contract has no Attempt identity; an
        # actual Attempt owner can never be erased from the immutable hash.
        if spec.get("node_attempt_id") is None and not any(
            value is not None for value in project_fields
        ):
            legacy = {key: spec.get(key) for key in _PRE_NODE_ATTEMPT_RUNTIME_SPEC_FIELDS}
            accepted.add(cls._hash_spec(legacy))
        return frozenset(accepted)

    @staticmethod
    def environment_credential_volume_name(environment_id: str) -> str:
        token = hashlib.sha256(environment_id.encode()).hexdigest()[:32]
        return f"fw-env-auth-{token}"

    def _inspect_environment_credential_volume(
        self, environment_id: str
    ) -> dict[str, object] | None:
        name = self.environment_credential_volume_name(environment_id)
        try:
            raw = self._run([self.settings.docker_binary, "volume", "inspect", name], timeout=30)
        except DomainError as exc:
            if self._absent(exc, "volume"):
                return None
            raise
        try:
            value = cast(object, json.loads(raw))
            if not isinstance(value, list):
                raise ValueError("volume inspect must contain one object")
            items = cast(list[object], value)
            if len(items) != 1 or not isinstance(items[0], dict):
                raise ValueError("volume inspect must contain one object")
            data = cast(dict[str, object], items[0])
            labels_value = data.get("Labels")
            labels = (
                {
                    str(key): str(item)
                    for key, item in cast(dict[object, object], labels_value).items()
                }
                if isinstance(labels_value, dict)
                else {}
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR",
                "Docker returned invalid environment credential volume metadata",
                502,
            ) from exc
        if (
            str(data.get("Name") or "") != name
            or labels.get("flowweave.managed") != "true"
            or labels.get("flowweave.resource-type") != "environment-credential-volume"
            or labels.get("flowweave.environment-id") != environment_id
            or labels.get("flowweave.manager-scope") != self.settings.sandbox_manager_scope
        ):
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The environment credential volume does not match its ownership contract",
                409,
                {"resource_name": name, "environment_id": environment_id},
            )
        return data

    def _ensure_environment_credential_volume(self, environment_id: str) -> str:
        name = self.environment_credential_volume_name(environment_id)
        if self._inspect_environment_credential_volume(environment_id) is None:
            try:
                self._run(
                    [
                        self.settings.docker_binary,
                        "volume",
                        "create",
                        "--label",
                        "flowweave.managed=true",
                        "--label",
                        "flowweave.resource-type=environment-credential-volume",
                        "--label",
                        f"flowweave.manager-scope={self.settings.sandbox_manager_scope}",
                        "--label",
                        f"flowweave.environment-id={environment_id}",
                        name,
                    ],
                    timeout=30,
                )
            except DomainError:
                # A concurrent creator may have won. The ownership re-read is
                # authoritative and rejects any hostile same-name volume.
                if self._inspect_environment_credential_volume(environment_id) is None:
                    raise
            self._inspect_environment_credential_volume(environment_id)
        return name

    def _prepare_environment_home(self, volume_name: str, *, verified_image_reference: str) -> None:
        """Prepare one environment-owned HOME for the unprivileged Runtime.

        Environment setup containers intentionally run as root so operators can
        install system packages. Agent Runtimes run as uid/gid 10001. Both use
        this volume as their HOME, and this short, networkless helper bridges
        those identities without making the Runtime itself root.

        Older FlowWeave releases mounted this same volume directly at
        ``/root/.lark-cli``. Their Lark files therefore live at the volume root;
        migrate that recognizable layout into ``~/.lark-cli`` before the volume
        becomes a complete HOME. Files already present in the published image's
        root HOME (for example ``.ssh`` or ``.config/gh`` from an old release)
        are copied only when absent, preserving newer volume state. Download
        caches are excluded; browser installations under .cache remain usable.
        """

        script = r"""
set -eu
target=/flowweave-home
mkdir -p "$target"
mkdir -p "$target/.m2"
if [ -f "$target/config.json" ] && [ ! -e "$target/.lark-cli/config.json" ] \
   && { [ -d "$target/cache" ] || [ -d "$target/logs" ] \
        || [ -f "$target/update-state.json" ]; }; then
  mkdir -p "$target/.lark-cli"
  for entry in config.json cache logs update-state.json skills.stamp; do
    if [ -e "$target/$entry" ] || [ -L "$target/$entry" ]; then
      mv "$target/$entry" "$target/.lark-cli/$entry"
    fi
  done
fi
if [ -d /root ]; then
  for entry in /root/.[!.]* /root/..?* /root/*; do
    [ -e "$entry" ] || [ -L "$entry" ] || continue
    name=${entry##*/}
    case "$name" in
      .npm) continue ;;
      .cache)
        # Playwright browsers and other application assets can live here.
        # Skip only known package download caches, never installed tools.
        [ ! -L "$entry" ] || continue
        [ ! -L "$target/.cache" ] || continue
        mkdir -p "$target/.cache"
        for cache in "$entry"/.[!.]* "$entry"/..?* "$entry"/*; do
          [ -e "$cache" ] || [ -L "$cache" ] || continue
          case "${cache##*/}" in uv|pip|pnpm|node) continue ;; esac
          cp -a -n "$cache" "$target/.cache/"
        done
        ;;
      *) cp -a -n "$entry" "$target/" ;;
    esac
  done
fi
chown -R 10001:10001 "$target"
chmod 0700 "$target"
"""
        self._run(
            [
                self.settings.docker_binary,
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                "--security-opt",
                "no-new-privileges",
                "--cap-drop",
                "ALL",
                "--cap-add",
                "CHOWN",
                "--cap-add",
                "DAC_OVERRIDE",
                "--cap-add",
                "FOWNER",
                "--user",
                "0:0",
                "--mount",
                f"type=volume,src={volume_name},dst=/flowweave-home",
                "--entrypoint",
                "sh",
                verified_image_reference,
                "-c",
                script,
            ],
            timeout=60,
        )

    def delete_environment_credentials(self, environment_id: str) -> None:
        self.require_enabled()
        if controller_is_remote(self.settings):
            try:
                DockerControllerClient(self.settings).post(
                    "/v1/environments/remove-credentials",
                    {"environment_id": environment_id},
                    timeout=30,
                )
                return
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
        name = self.environment_credential_volume_name(environment_id)
        try:
            remove_owned_volume(
                self.settings.docker_binary,
                name,
                expected_environment_id=environment_id,
                expected_manager_scope=self.settings.sandbox_manager_scope,
                timeout=30,
            )
        except DockerOwnershipError as exc:
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The environment credential volume is owned by another environment",
                409,
                {"resource_name": name, "environment_id": environment_id},
            ) from exc
        except DockerControlError as exc:
            raise DomainError(
                "SANDBOX_BACKEND_UNAVAILABLE",
                "The environment credential volume could not be removed",
                503,
            ) from exc

    def _verify_resource_contract(
        self, observation: DockerObservation, resource: ManagedSandbox
    ) -> None:
        expected = {
            "flowweave.managed": "true",
            "flowweave.manager-scope": self.settings.sandbox_manager_scope,
            "flowweave.resource-id": resource.id,
            "flowweave.kind": resource.kind.lower().replace("_", "-"),
            "flowweave.owner-type": resource.owner_type,
            "flowweave.owner-id": resource.owner_id,
            "flowweave.image-reference": resource.image_reference,
        }
        mismatches = {
            key: {"expected": value, "actual": observation.labels.get(key, "")}
            for key, value in expected.items()
            if observation.labels.get(key) != value
        }
        actual_spec_hash = observation.labels.get("flowweave.spec-hash", "")
        canonical_spec_hash = self._spec_hash(resource)
        if actual_spec_hash not in self._compatible_spec_hashes(resource):
            mismatches["flowweave.spec-hash"] = {
                "expected": canonical_spec_hash,
                "actual": actual_spec_hash,
            }
        if mismatches:
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The Docker resource does not match the immutable sandbox contract",
                409,
                {"resource_name": observation.resource_name, "mismatches": mismatches},
            )

    @staticmethod
    def _is_image_digest(value: str) -> bool:
        return re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None

    def _inspect_image(self, reference: str) -> tuple[str, dict[str, str]]:
        raw = self._run(
            [
                self.settings.docker_binary,
                "image",
                "inspect",
                reference,
                "--format",
                "{{json .}}",
            ],
            timeout=30,
        )
        try:
            value = cast(object, json.loads(raw))
            if not isinstance(value, dict):
                raise ValueError("image inspect response must be an object")
            inspection = cast(dict[str, object], value)
            actual_digest = str(inspection.get("Id") or "")
            if not self._is_image_digest(actual_digest):
                raise ValueError("image inspect response omitted an immutable image ID")
            config_value = inspection.get("Config")
            config = cast(dict[str, object], config_value) if isinstance(config_value, dict) else {}
            labels_value = config.get("Labels")
            labels = (
                {
                    str(key): str(item)
                    for key, item in cast(dict[object, object], labels_value).items()
                }
                if isinstance(labels_value, dict)
                else {}
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR",
                "Docker returned invalid environment image metadata",
                502,
            ) from exc
        return actual_digest, labels

    @staticmethod
    def _runtime_home_identity(resource: ManagedSandbox) -> str:
        spec = resource.spec_json or {}
        workspace_id = str(spec.get("agent_workspace_id") or "")
        environment_id = str(spec.get("environment_id") or "")
        if resource.owner_type == "AGENT_WORKSPACE" and environment_id:
            if (
                spec.get("runtime_allocation_relative") != ".agent-workspaces/response-spaces"
                or resource.owner_id != workspace_id
                or not spec.get("environment_version_id")
                or not spec.get("environment_version_no")
            ):
                raise DomainError("SANDBOX_SPEC_INVALID", "响应终端身份绑定无效", 422)
            return environment_id
        return workspace_id or environment_id

    def _verify_image_trust(self, resource: ManagedSandbox) -> str:
        """Return the immutable Docker image ID that may be passed to `docker run`."""

        spec = resource.spec_json or {}
        base_version_id = str(spec.get("base_version_id") or "")
        if resource.kind == "ENVIRONMENT_SETUP" and not base_version_id:
            expected_digest = str(spec.get("base_image_digest") or "")
            base_reference = str(spec.get("base_image_reference") or "")
            if (
                not base_reference
                or not self._is_image_digest(expected_digest)
                or resource.image_reference != expected_digest
            ):
                raise DomainError(
                    "SANDBOX_IMAGE_UNTRUSTED",
                    "The setup sandbox requires a digest-locked user base image",
                    422,
                )
            actual_digest, _labels = self._inspect_image(resource.image_reference)
            if actual_digest != expected_digest:
                raise DomainError(
                    "SANDBOX_IMAGE_UNTRUSTED",
                    "The user base image content digest drifted",
                    409,
                    {"base_image_reference": base_reference},
                )
            return actual_digest

        expected_digest = resource.image_reference
        if not self._is_image_digest(expected_digest):
            raise DomainError(
                "SANDBOX_IMAGE_UNTRUSTED",
                "The sandbox requires an immutable managed environment image",
                422,
            )
        actual_digest, labels = self._inspect_image(expected_digest)

        if (
            resource.kind == "AGENT_RUNTIME"
            and resource.owner_type == "AGENT_WORKSPACE"
            and not spec.get("environment_version_id")
        ):
            if actual_digest != expected_digest:
                raise DomainError(
                    "SANDBOX_IMAGE_UNTRUSTED",
                    "The default Agent Workspace Runtime image content digest drifted",
                    409,
                    {"image_reference": expected_digest},
                )
            return actual_digest

        if resource.kind == "AGENT_RUNTIME":
            version_id = str(spec.get("environment_version_id") or "")
            version_no = str(spec.get("environment_version_no") or "")
        else:
            version_id = base_version_id
            version_no = str(spec.get("base_version_no") or "")
        expected_labels = {
            "flowweave.managed": "environment-image",
            "flowweave.manager-scope": self.settings.sandbox_manager_scope,
            "flowweave.environment-id": str(spec.get("environment_id") or ""),
            "flowweave.environment-version-id": version_id,
            "flowweave.environment-version-no": version_no,
        }
        if actual_digest != expected_digest or any(
            labels.get(key) != expected for key, expected in expected_labels.items()
        ):
            raise DomainError(
                "SANDBOX_IMAGE_UNTRUSTED",
                "The environment image digest or ownership labels do not match",
                409,
                {"image_reference": expected_digest, "version_id": version_id},
            )
        return actual_digest

    def ensure_running(
        self, resource: ManagedSandbox, *, runtime_secret_key: str | None = None
    ) -> DockerObservation:
        self.require_enabled()
        if controller_is_remote(self.settings):
            payload: dict[str, object] = {
                "id": resource.id,
                "kind": resource.kind,
                "owner_type": resource.owner_type,
                "owner_id": resource.owner_id,
                "backend_resource_name": resource.backend_resource_name,
                "image_reference": resource.image_reference,
                "spec": resource.spec_json or {},
                "created_at": resource.created_at.isoformat(),
            }
            if resource.kind == "AGENT_RUNTIME":
                payload["runtime_secret_key"] = runtime_secret_key
            try:
                raw = DockerControllerClient(self.settings).post(
                    "/v1/sandboxes/ensure",
                    payload,
                    timeout=self.settings.terminal_environment_start_timeout_seconds + 30,
                )
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
            return self._observation_from_remote(raw)
        if resource.kind not in {"ENVIRONMENT_SETUP", "AGENT_RUNTIME"}:
            raise DomainError(
                "SANDBOX_KIND_UNSUPPORTED",
                "The Docker provider does not support this sandbox kind yet",
                422,
                {"kind": resource.kind},
            )
        existing = self.inspect(resource.backend_resource_name)
        if existing is not None:
            # A running container retains its image layer even if a later
            # deployment prunes the historical image digest locally. Its
            # immutable labels remain the identity proof for an existing
            # resource, so do not require that old image merely to observe,
            # reattach, or probe an already-owned container.
            self._verify_resource_contract(existing, resource)
            self._ensure_runtime_network(resource)
            if existing.state != "RUNNING":
                self._run(
                    [self.settings.docker_binary, "start", existing.resource_identifier],
                    timeout=30,
                )
                existing = self.inspect(resource.backend_resource_name)
                if existing is None:
                    raise DomainError(
                        "SANDBOX_RESOURCE_MISSING",
                        "The Docker sandbox disappeared while it was starting",
                        503,
                    )
                self._verify_resource_contract(existing, resource)
            self._isolate_runtime_container(resource, existing.resource_identifier)
            # Readiness/provenance admission is a new-generation gate.  An
            # existing owned Runtime can be a live historical OpenHands
            # generation whose immutable container contract remains valid but
            # whose server build predates the currently published baseline.
            # Reconcile must observe and retain that computation, rather than
            # silently treating a baseline upgrade as a failed replacement.
            # New creation (including a concurrent create race below) still
            # performs the strict Agent Server probe before it is admitted.
            return existing

        # No owned container exists. Verify the immutable image identity
        # before any new container can be created from it.
        verified_image_reference = self._verify_image_trust(resource)
        self._ensure_runtime_network(resource)
        runtime_home_id = self._runtime_home_identity(resource)
        if not runtime_home_id:
            raise DomainError(
                "SANDBOX_SPEC_INVALID",
                "The sandbox Runtime home identity is missing",
                422,
            )
        home_volume = self._ensure_environment_credential_volume(runtime_home_id)
        self._prepare_environment_home(
            home_volume, verified_image_reference=verified_image_reference
        )
        command = self._create_command(
            resource,
            verified_image_reference=verified_image_reference,
            runtime_secret_key=runtime_secret_key,
        )
        try:
            self._run(command, timeout=self.settings.terminal_environment_start_timeout_seconds)
        except DomainError as exc:
            detail = str(exc.details.get("detail") or "").lower()
            if "name is already in use" not in detail:
                raise
            # A concurrent retry may have created the same deterministic
            # container after our initial inspect. Ownership labels decide
            # whether this is idempotent success or a real conflict.
            observation = self.inspect(resource.backend_resource_name)
            if observation is None:
                raise
            self._verify_resource_contract(observation, resource)
            self._isolate_runtime_container(resource, observation.resource_identifier)
            if resource.kind == "AGENT_RUNTIME":
                self._wait_for_agent_server(resource)
            return observation
        observation = self.inspect(resource.backend_resource_name)
        if observation is None:
            raise DomainError(
                "SANDBOX_RESOURCE_MISSING",
                "Docker did not retain the newly created sandbox",
                503,
            )
        self._verify_resource_contract(observation, resource)
        self._isolate_runtime_container(resource, observation.resource_identifier)
        if resource.kind == "AGENT_RUNTIME":
            self._wait_for_agent_server(resource)
        return observation

    @staticmethod
    def _runtime_network_name(resource_id: str) -> str:
        return f"fw-net-{resource_id.replace('-', '')}"

    @staticmethod
    def _network_resource_id(resource: ManagedSandbox) -> str:
        """Keep one FlowRun data-plane network across Runtime generations."""

        if resource.kind == "AGENT_RUNTIME" and resource.owner_type == "FLOW_RUN":
            return resource.owner_id
        return resource.id

    def _has_legacy_flow_run_network(self, resource: ManagedSandbox) -> bool:
        """Recognize old per-generation FlowRun networks only during cleanup."""

        if resource.id == self._network_resource_id(resource):
            return False
        try:
            self._run(
                [
                    self.settings.docker_binary,
                    "network",
                    "inspect",
                    self._runtime_network_name(resource.id),
                ],
                timeout=30,
            )
        except DomainError as exc:
            if self._absent(exc, "network"):
                return False
            raise
        return True

    def _inspect_runtime_network(self, resource: ManagedSandbox) -> dict[str, object] | None:
        network_resource_id = self._network_resource_id(resource)
        network_name = self._runtime_network_name(network_resource_id)
        network_mode = (
            self.settings.sandbox_runtime_network_mode
            if resource.kind == "AGENT_RUNTIME"
            else "egress"
        )
        network_purpose = (
            "agent-runtime" if resource.kind == "AGENT_RUNTIME" else "environment-setup"
        )
        expected_internal = network_mode == "isolated"
        try:
            raw = self._run(
                [self.settings.docker_binary, "network", "inspect", network_name],
                timeout=30,
            )
        except DomainError as exc:
            if self._absent(exc, "network"):
                return None
            raise
        try:
            value = cast(object, json.loads(raw))
            if not isinstance(value, list):
                raise ValueError("network inspect must contain one object")
            items = cast(list[object], value)
            if len(items) != 1 or not isinstance(items[0], dict):
                raise ValueError("network inspect must contain one object")
            data = cast(dict[str, object], items[0])
            labels_value = data.get("Labels")
            labels = (
                {
                    str(key): str(item)
                    for key, item in cast(dict[object, object], labels_value).items()
                }
                if isinstance(labels_value, dict)
                else {}
            )
            actual_name = str(data.get("Name") or "")
            driver = str(data.get("Driver") or "")
            internal = data.get("Internal")
            declared_subnet = labels.get("flowweave.network-subnet")
            ipam_value = data.get("IPAM")
            ipam = cast(dict[str, object], ipam_value) if isinstance(ipam_value, dict) else {}
            configs_value = ipam.get("Config")
            configs = cast(list[object], configs_value) if isinstance(configs_value, list) else []
            actual_subnets = {
                str(config.get("Subnet") or "")
                for item in configs
                if isinstance(item, dict)
                for config in (cast(dict[str, object], item),)
            }
        except (json.JSONDecodeError, ValueError) as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR",
                "Docker returned invalid Runtime network metadata",
                502,
            ) from exc
        if (
            actual_name != network_name
            or driver != "bridge"
            or internal is not expected_internal
            or labels.get("flowweave.managed") != "true"
            or labels.get("flowweave.resource-type") != "network"
            or labels.get("flowweave.resource-id") != network_resource_id
            or labels.get("flowweave.manager-scope") != self.settings.sandbox_manager_scope
            or labels.get("flowweave.network-purpose") != network_purpose
            or labels.get("flowweave.network-mode") != network_mode
            or (
                declared_subnet is not None
                and (
                    not self.network_plan.contains_declared_subnet(declared_subnet)
                    or actual_subnets != {declared_subnet}
                )
            )
        ):
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The sandbox network does not match its isolated network contract",
                409,
                {
                    "resource_name": network_name,
                    "expected_resource_id": resource.id,
                    "actual_name": actual_name,
                    "driver": driver,
                    "internal": internal,
                    "expected_network_mode": network_mode,
                    "declared_subnet": declared_subnet,
                },
            )
        return data

    def _trusted_runtime_clients(self) -> list[str]:
        clients: list[str] = []
        for role in ("api", "worker"):
            identifiers = self._run(
                [
                    self.settings.docker_binary,
                    "ps",
                    "--quiet",
                    "--filter",
                    "label=flowweave.runtime-client=true",
                    "--filter",
                    f"label=flowweave.runtime-client-role={role}",
                    "--filter",
                    f"label=flowweave.manager-scope={self.settings.sandbox_manager_scope}",
                ],
                timeout=30,
            ).splitlines()
            clients.extend(item.strip() for item in identifiers if item.strip())
        clients = list(dict.fromkeys(clients))
        if not clients:
            raise DomainError(
                "SANDBOX_RUNTIME_CLIENT_UNAVAILABLE",
                "No trusted Runtime client is available",
                503,
            )
        return clients

    def reconcile_runtime_client_networks(self) -> int:
        """Reconnect current trusted clients to live managed Agent Runtime networks.

        Compose recreates API, Stream API, and Worker containers during a
        platform release. Docker network attachments belong to a container ID,
        so the new trusted container must be reattached to already-running
        Runtime networks without replacing their Agent Server or Conversation.

        A terminal FlowRun retains its network for lifecycle audit, but drain
        detaches and stops its Agent Server.  Those retained, empty networks
        must not regain API/Worker/Stream API data-plane attachments merely
        because a later platform deployment recreates its client containers.
        """

        try:
            clients = self._trusted_runtime_clients()
        except DomainError as exc:
            if exc.code == "SANDBOX_RUNTIME_CLIENT_UNAVAILABLE":
                return 0
            raise
        network_ids = self._run(
            [
                self.settings.docker_binary,
                "network",
                "ls",
                "--quiet",
                "--filter",
                "label=flowweave.managed=true",
                "--filter",
                "label=flowweave.resource-type=network",
                "--filter",
                f"label=flowweave.manager-scope={self.settings.sandbox_manager_scope}",
                "--filter",
                "label=flowweave.network-purpose=agent-runtime",
            ],
            timeout=30,
        ).splitlines()
        attached = 0
        for network_id in dict.fromkeys(item.strip() for item in network_ids if item.strip()):
            raw = self._run(
                [self.settings.docker_binary, "network", "inspect", network_id], timeout=30
            )
            try:
                value = cast(object, json.loads(raw))
                if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
                    raise ValueError("network inspect must contain one object")
                network = cast(dict[str, object], value[0])
                labels_value = network.get("Labels")
                labels = (
                    {
                        str(key): str(item)
                        for key, item in cast(dict[object, object], labels_value).items()
                    }
                    if isinstance(labels_value, dict)
                    else {}
                )
                containers_value = network.get("Containers")
                attached_client_ids = (
                    {str(container_id) for container_id in containers_value}
                    if isinstance(containers_value, dict)
                    else set()
                )
                resource_id = labels.get("flowweave.resource-id", "")
                declared_subnet = labels.get("flowweave.network-subnet")
                ipam_value = network.get("IPAM")
                ipam = cast(dict[str, object], ipam_value) if isinstance(ipam_value, dict) else {}
                configs_value = ipam.get("Config")
                configs = (
                    cast(list[object], configs_value) if isinstance(configs_value, list) else []
                )
                actual_subnets = {
                    str(config.get("Subnet") or "")
                    for item in configs
                    if isinstance(item, dict)
                    for config in (cast(dict[str, object], item),)
                }
                expected_name = self._runtime_network_name(resource_id)
                valid = (
                    re.fullmatch(r"[0-9a-f-]{36}", resource_id) is not None
                    and str(network.get("Name") or "") == expected_name
                    and str(network.get("Driver") or "") == "bridge"
                    and network.get("Internal")
                    is (self.settings.sandbox_runtime_network_mode == "isolated")
                    and labels.get("flowweave.managed") == "true"
                    and labels.get("flowweave.resource-type") == "network"
                    and labels.get("flowweave.manager-scope") == self.settings.sandbox_manager_scope
                    and labels.get("flowweave.network-purpose") == "agent-runtime"
                    and labels.get("flowweave.network-mode")
                    == self.settings.sandbox_runtime_network_mode
                    and (
                        declared_subnet is None
                        or (
                            self.network_plan.contains_declared_subnet(declared_subnet)
                            and actual_subnets == {declared_subnet}
                        )
                    )
                )
            except (json.JSONDecodeError, ValueError) as exc:
                raise DomainError(
                    "SANDBOX_DOCKER_PROTOCOL_ERROR",
                    "Docker returned invalid Runtime network metadata",
                    502,
                ) from exc
            if not valid:
                raise DomainError(
                    "SANDBOX_RESOURCE_CONFLICT",
                    "The sandbox network does not match its isolated network contract",
                    409,
                    {"network_id": network_id},
                )
            # The network label alone is insufficient for reconnection: a
            # terminal Runtime deliberately preserves its network but has no
            # running Agent Server.  Require a container that Docker reports
            # as running and whose immutable ownership labels match this
            # network's resource identity before restoring data-plane clients.
            runtime_filter_prefix = [
                self.settings.docker_binary,
                "ps",
                "--all",
                "--no-trunc",
                "--format",
                "{{.ID}}|{{.State}}",
                "--filter",
                "label=flowweave.managed=true",
                "--filter",
                "label=flowweave.kind=agent-runtime",
                "--filter",
                f"label=flowweave.manager-scope={self.settings.sandbox_manager_scope}",
                "--filter",
            ]
            runtime_states = [
                line
                for identity_label in (
                    f"label=flowweave.network-owner-id={resource_id}",
                    f"label=flowweave.resource-id={resource_id}",
                )
                for line in self._run(
                    runtime_filter_prefix + [identity_label], timeout=30
                ).splitlines()
            ]
            running_runtime_ids: set[str] = set()
            stopped_runtime_ids: set[str] = set()
            for line in runtime_states:
                container_id, separator, state = line.strip().partition("|")
                if not separator or not container_id:
                    raise DomainError(
                        "SANDBOX_DOCKER_PROTOCOL_ERROR",
                        "Docker returned invalid Runtime state metadata",
                        502,
                    )
                if state == "running":
                    running_runtime_ids.add(container_id)
                elif state in {"exited", "dead"}:
                    stopped_runtime_ids.add(container_id)
            has_running_runtime = any(
                attached_id.startswith(runtime_id)
                for attached_id in attached_client_ids
                for runtime_id in running_runtime_ids
            )
            if not has_running_runtime:
                # A retained terminal Runtime has an exited owned container.
                # Remove only current trusted clients from its otherwise
                # preserved network so a prior platform restart does not leave
                # a stale data-plane path behind.  Do not detach from an empty
                # or starting network: that can legitimately be between the
                # network attachment and `docker run` of a new generation.
                has_stopped_runtime = any(
                    attached_id.startswith(runtime_id)
                    for attached_id in attached_client_ids
                    for runtime_id in stopped_runtime_ids
                )
                if has_stopped_runtime:
                    for client_id in clients:
                        if any(
                            attached_id.startswith(client_id) for attached_id in attached_client_ids
                        ):
                            self._disconnect_network(expected_name, client_id)
                continue
            for client_id in clients:
                # `docker ps --quiet` reports a short ID whereas network inspect
                # keys its Containers map by the full ID. Docker guarantees that
                # the short ID is an unambiguous prefix of the full container ID.
                if any(attached_id.startswith(client_id) for attached_id in attached_client_ids):
                    continue
                self._connect_network(expected_name, client_id)
                attached += 1
        return attached

    def _connect_network(self, network_name: str, container_id: str) -> None:
        try:
            self._run(
                [self.settings.docker_binary, "network", "connect", network_name, container_id],
                timeout=30,
            )
        except DomainError as exc:
            detail = str(exc.details.get("detail") or "").lower()
            if "already exists" not in detail and "already connected" not in detail:
                raise

    def _disconnect_network(self, network_name: str, container_id: str) -> None:
        try:
            self._run(
                [
                    self.settings.docker_binary,
                    "network",
                    "disconnect",
                    "--force",
                    network_name,
                    container_id,
                ],
                timeout=30,
            )
        except DomainError as exc:
            detail = str(exc.details.get("detail") or "").lower()
            if "not connected" not in detail and "no such container" not in detail:
                raise

    def _ensure_runtime_network(self, resource: ManagedSandbox) -> str:
        network_resource_id = self._network_resource_id(resource)
        network_name = self._runtime_network_name(network_resource_id)
        if self._inspect_runtime_network(resource) is None:
            network_mode = (
                self.settings.sandbox_runtime_network_mode
                if resource.kind == "AGENT_RUNTIME"
                else "egress"
            )
            network_purpose = (
                "agent-runtime" if resource.kind == "AGENT_RUNTIME" else "environment-setup"
            )
            for subnet in self.network_plan.candidates(network_resource_id):
                command = [
                    self.settings.docker_binary,
                    "network",
                    "create",
                    "--driver",
                    "bridge",
                    "--subnet",
                    str(subnet),
                ]
                if network_mode == "isolated":
                    command.append("--internal")
                command.extend(
                    [
                        "--label",
                        "flowweave.managed=true",
                        "--label",
                        "flowweave.resource-type=network",
                        "--label",
                        f"flowweave.manager-scope={self.settings.sandbox_manager_scope}",
                        "--label",
                        f"flowweave.resource-id={network_resource_id}",
                        "--label",
                        f"flowweave.network-purpose={network_purpose}",
                        "--label",
                        f"flowweave.network-mode={network_mode}",
                        "--label",
                        f"flowweave.network-subnet={subnet}",
                        "--label",
                        f"flowweave.created-at={int(resource.created_at.timestamp())}",
                        network_name,
                    ]
                )
                try:
                    self._run(command, timeout=30)
                    break
                except DomainError as exc:
                    detail = str(exc.details.get("detail") or "").lower()
                    if "already exists" in detail:
                        break
                    if not docker_network_pool_conflict(detail):
                        raise
            else:
                raise DomainError(
                    "SANDBOX_RUNTIME_NETWORK_EXHAUSTED",
                    "No FlowWeave Runtime subnet remains in the configured address pool",
                    503,
                    {"pool": str(self.network_plan.pool), "prefix": self.network_plan.prefix},
                )
            self._inspect_runtime_network(resource)
        if resource.kind == "AGENT_RUNTIME":
            for client_id in self._trusted_runtime_clients():
                self._connect_network(network_name, client_id)
        return network_name

    def _isolate_runtime_container(
        self, resource: ManagedSandbox, container_identifier: str
    ) -> None:
        network_name = self._ensure_runtime_network(resource)
        self._connect_network(network_name, container_identifier)
        raw = self._run(
            [
                self.settings.docker_binary,
                "inspect",
                container_identifier,
                "--format",
                "{{json .NetworkSettings.Networks}}",
            ],
            timeout=30,
        )
        try:
            value = cast(object, json.loads(raw))
            networks = list(cast(dict[object, object], value)) if isinstance(value, dict) else []
        except json.JSONDecodeError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR",
                "Docker returned invalid Runtime attachment metadata",
                502,
            ) from exc
        for attached_name in networks:
            if str(attached_name) == network_name:
                continue
            self._run(
                [
                    self.settings.docker_binary,
                    "network",
                    "disconnect",
                    "--force",
                    str(attached_name),
                    container_identifier,
                ],
                timeout=30,
            )

    def _common_run_command(self, resource: ManagedSandbox) -> list[str]:
        spec = resource.spec_json or {}
        return [
            self.settings.docker_binary,
            "run",
            "--detach",
            "--init",
            "--name",
            resource.backend_resource_name,
            "--log-driver",
            "local",
            "--log-opt",
            "max-size=8m",
            "--log-opt",
            "max-file=2",
            "--storage-opt",
            f"size={spec.get('storage_limit') or self.settings.sandbox_storage_size}",
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--pids-limit",
            str(self.settings.terminal_environment_pids_limit),
            "--memory",
            str(spec.get("memory_limit") or self.settings.terminal_environment_memory),
            "--cpus",
            str(spec.get("cpu_limit") or self.settings.terminal_environment_cpus),
            "--label",
            "flowweave.managed=true",
            "--label",
            f"flowweave.manager-scope={self.settings.sandbox_manager_scope}",
            "--label",
            f"flowweave.resource-id={resource.id}",
            "--label",
            f"flowweave.kind={resource.kind.lower().replace('_', '-')}",
            "--label",
            f"flowweave.owner-type={resource.owner_type}",
            "--label",
            f"flowweave.owner-id={resource.owner_id}",
            "--label",
            f"flowweave.network-owner-id={self._network_resource_id(resource)}",
            "--label",
            f"flowweave.image-reference={resource.image_reference}",
            "--label",
            f"flowweave.spec-hash={self._spec_hash(resource)}",
            "--label",
            f"flowweave.created-at={int(resource.created_at.timestamp())}",
        ]

    def _create_command(
        self,
        resource: ManagedSandbox,
        *,
        verified_image_reference: str,
        runtime_secret_key: str | None = None,
    ) -> list[str]:
        if not self._is_image_digest(verified_image_reference):
            raise DomainError(
                "SANDBOX_IMAGE_UNTRUSTED",
                "The Docker sandbox launch image must be immutable",
                422,
            )
        command = self._common_run_command(resource)
        # Both setup and Runtime supply their own command; published historical
        # images can carry an inherited entrypoint from a disposable stamp.
        command.extend(["--entrypoint", ""])
        runtime_home_id = self._runtime_home_identity(resource)
        if not runtime_home_id:
            raise DomainError(
                "SANDBOX_SPEC_INVALID",
                "The sandbox Runtime home identity is missing",
                422,
            )
        credential_volume = self._ensure_environment_credential_volume(runtime_home_id)
        if resource.kind == "ENVIRONMENT_SETUP":
            shared_maven_mount = self._shared_maven_mount(home_directory="/root")
            command.extend(
                [
                    "--interactive",
                    "--tty",
                    "--tmpfs",
                    "/tmp:rw,nosuid,nodev,size=1g,mode=1777,noexec",
                    "--tmpfs",
                    _npm_cache_tmpfs(0),
                    "--network",
                    self._runtime_network_name(self._network_resource_id(resource)),
                    "--cap-add",
                    "CHOWN",
                    "--cap-add",
                    "DAC_OVERRIDE",
                    "--cap-add",
                    "FOWNER",
                    "--cap-add",
                    "SETGID",
                    "--cap-add",
                    "SETUID",
                    "--mount",
                    f"type=volume,src={credential_volume},dst=/root",
                    *shared_maven_mount,
                    "-e",
                    "HOME=/root",
                    "-e",
                    "NPM_CONFIG_PREFIX=/root/.local",
                    "-e",
                    "UV_NO_CACHE=1",
                    "-e",
                    "PIP_NO_CACHE_DIR=1",
                    "-e",
                    _NPM_CACHE_ENV,
                    "-e",
                    self._maven_args_environment(),
                    verified_image_reference,
                    "sh",
                    "-c",
                    "trap : TERM INT; while :; do sleep 3600; done",
                ]
            )
            return command
        workspace_mounts = self._runtime_workspace_mount(resource)
        shared_maven_mount = self._shared_maven_mount(home_directory="/home/flowweave")
        session_key = derive_runtime_session_key(
            self.settings.openhands_session_api_key,
            self.settings.sandbox_manager_scope,
            resource.backend_resource_name,
        )
        persistent_runtime = resource.owner_type in {
            "FLOW_RUN",
            "FLOW_NODE_ATTEMPT",
            "AGENT_WORKSPACE",
        }
        runtime_tmpfs = [
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=1g,uid=10001,gid=10001,mode=1777,noexec",
            "--tmpfs",
            _npm_cache_tmpfs(10001),
            # OpenHands 1.47 resolves all user state through the explicit
            # OH_PERSISTENCE_DIR below. Older credential volumes can contain a
            # legacy ~/.openhands tree; hide it without deleting operator data
            # so it cannot become a second runtime state source or ambient
            # profile/provider cache.
            "--tmpfs",
            "/home/flowweave/.openhands:rw,nosuid,nodev,size=16m,uid=10001,gid=10001,mode=0700",
        ]
        runtime_environment: list[str] = []
        if persistent_runtime:
            if runtime_secret_key is None or len(runtime_secret_key) < 32:
                raise DomainError(
                    "RUNTIME_SECRET_REFERENCE_INVALID",
                    "The persistent Runtime Secret Reference is unavailable",
                    409,
                )
            record_id = str((resource.spec_json or {}).get("project_record_id") or "")
            agent_user_id = str((resource.spec_json or {}).get("agent_user_id") or "")
            workspace_path = (
                "/runtime/workspace/project/users/" + agent_user_id
                if resource.owner_type == "AGENT_WORKSPACE"
                else (
                    f"/runtime/workspace/{record_id}"
                    if re.fullmatch(r"[0-9a-f-]{36}", record_id)
                    else "/runtime/workspace/project"
                )
            )
            runtime_environment = [
                "-e",
                f"OH_WORKSPACE_PATH={workspace_path}",
                "-e",
                "OH_CONVERSATIONS_PATH=/runtime/state/conversations",
                "-e",
                "OH_BASH_EVENTS_DIR=/runtime/state/bash-events",
                "-e",
                "OH_PERSISTENCE_DIR=/runtime/state/persistence",
                "-e",
                f"OH_SECRET_KEY={runtime_secret_key}",
            ]
        else:
            relative = PurePosixPath(
                str((resource.spec_json or {}).get("workspace_relative") or "")
            )
            runtime_tmpfs.extend(
                [
                    "--tmpfs",
                    "/runtime/ephemeral-state:rw,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=0700",
                ]
            )
            runtime_environment = [
                "-e",
                (
                    "OH_WORKSPACE_PATH="
                    f"{PurePosixPath(str(self.settings.openhands_workspace_root)).joinpath(*relative.parts)}"
                ),
                "-e",
                "OH_CONVERSATIONS_PATH=/runtime/ephemeral-state/conversations",
                "-e",
                "OH_BASH_EVENTS_DIR=/runtime/ephemeral-state/bash-events",
                "-e",
                "OH_PERSISTENCE_DIR=/runtime/ephemeral-state/persistence",
                "-e",
                f"OH_SECRET_KEY={session_key}",
            ]
        command.extend(
            [
                "--network",
                self._runtime_network_name(self._network_resource_id(resource)),
                # Runtime images contain a full developer toolchain and execute
                # model-generated commands. Keep that workload away from root
                # and make the image itself immutable. FlowRun project/state
                # paths are external bind mounts; transient validation Runtime
                # data remains bounded tmpfs. Executable capability assets use
                # a separate read-only mount. UID 10001 matches the platform
                # workspace owner used by the standard deployment.
                "--user",
                "10001:10001",
                "--read-only",
                *runtime_tmpfs,
                "--mount",
                (f"type=volume,src={credential_volume},dst=/home/flowweave"),
                *shared_maven_mount,
                *workspace_mounts,
                "-e",
                "HOME=/home/flowweave",
                "-e",
                "NPM_CONFIG_PREFIX=/home/flowweave/.local",
                "-e",
                "UV_NO_CACHE=1",
                "-e",
                "PIP_NO_CACHE_DIR=1",
                "-e",
                _NPM_CACHE_ENV,
                "-e",
                self._maven_args_environment(),
                "-e",
                "OPENHANDS_SUPPRESS_BANNER=1",
                "-e",
                f"SESSION_API_KEY={session_key}",
                "-e",
                f"OH_SESSION_API_KEYS_0={session_key}",
                *runtime_environment,
                verified_image_reference,
                "sh",
                "-c",
                'export PATH="$NPM_CONFIG_PREFIX/bin:$PATH"; exec agent-server "$@"',
                "--",
                "--host",
                "0.0.0.0",
                "--port",
                "8000",
            ]
        )
        return command

    def _maven_args_environment(self) -> str:
        root = self.settings.maven_shared_host_root
        if str(root) in {"", "."}:
            return "MAVEN_ARGS="
        return f"MAVEN_ARGS=-s {root / 'conf' / 'settings.xml'}"

    def _shared_maven_mount(self, *, home_directory: str = "/home/flowweave") -> list[str]:
        """Return a verified read-only Maven root mount, when enabled.

        The mount source is deliberately the same absolute path in the Docker
        daemon, controller, and generated Runtime. settings.xml can thus
        retain the operator's localRepository value, while Runtime code cannot
        alter repository metadata or configured credentials.
        """

        root = self.settings.maven_shared_host_root
        # Pydantic parses an empty Path environment variable as a dot path.
        # Treat that sentinel as disabled instead of silently sharing the
        # Provider's current working directory.
        if str(root) in {"", "."}:
            return []
        if not root.is_absolute() or any(character in str(root) for character in ",="):
            raise DomainError(
                "SANDBOX_MAVEN_ROOT_INVALID",
                "The shared Maven root must be an unambiguous absolute path",
                503,
            )
        repository = root / "Repository"
        configuration = root / "conf"
        settings_xml = configuration / "settings.xml"
        try:
            root_metadata = root.lstat()
            repository_metadata = repository.lstat()
            configuration_metadata = configuration.lstat()
            settings_metadata = settings_xml.lstat()
            if (
                stat.S_ISLNK(root_metadata.st_mode)
                or not stat.S_ISDIR(root_metadata.st_mode)
                or stat.S_ISLNK(repository_metadata.st_mode)
                or not stat.S_ISDIR(repository_metadata.st_mode)
                or stat.S_ISLNK(configuration_metadata.st_mode)
                or not stat.S_ISDIR(configuration_metadata.st_mode)
                or stat.S_ISLNK(settings_metadata.st_mode)
                or not stat.S_ISREG(settings_metadata.st_mode)
                or not os.access(settings_xml, os.R_OK)
            ):
                raise ValueError("invalid shared Maven root")
        except (OSError, ValueError) as exc:
            raise DomainError(
                "SANDBOX_MAVEN_ROOT_INVALID",
                (
                    "The shared Maven root must contain readable Repository "
                    "and conf/settings.xml paths"
                ),
                503,
            ) from exc
        settings_mount_target = f"{home_directory}/.m2/settings.xml"
        return [
            "--mount",
            f"type=bind,src={root},dst={root},readonly",
            "--mount",
            f"type=bind,src={settings_xml},dst={settings_mount_target},readonly",
        ]

    def _runtime_workspace_mount(self, resource: ManagedSandbox) -> list[str]:
        if (resource.spec_json or {}).get("runtime_allocation_relative"):
            return self._flow_run_runtime_mounts(resource)
        if resource.owner_type not in {
            "CAPABILITY_VALIDATION",
            "MCP_OAUTH_AUTHORIZATION",
        }:
            raise DomainError(
                "RUNTIME_PROVIDER_OWNER_INVALID",
                "Only persistent or explicit temporary owners may start an Agent Runtime",
                422,
                {"owner_type": resource.owner_type, "owner_id": resource.owner_id},
            )
        relative_raw = str((resource.spec_json or {}).get("workspace_relative") or "")
        relative = PurePosixPath(relative_raw)
        if (
            not relative_raw
            or relative.is_absolute()
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise DomainError(
                "SANDBOX_WORKSPACE_INVALID",
                "The Runtime workspace subdirectory is missing or invalid",
                422,
            )
        runtime_root = PurePosixPath(str(self.settings.openhands_workspace_root))
        managed_runtime_root = PurePosixPath(str(self.settings.openhands_managed_assets_root))
        if (
            not runtime_root.is_absolute()
            or not managed_runtime_root.is_absolute()
            or managed_runtime_root == runtime_root
            or managed_runtime_root.is_relative_to(runtime_root)
            or runtime_root.is_relative_to(managed_runtime_root)
            or any(character in str(managed_runtime_root) for character in ",=")
        ):
            raise DomainError(
                "SANDBOX_WORKSPACE_INVALID",
                "The Runtime workspace and managed asset roots must be isolated absolute paths",
                503,
            )
        source, validation_source = self._workspace_source_roots()
        target = runtime_root.joinpath(*relative.parts)
        managed_relative = PurePosixPath(".managed-assets").joinpath(*relative.parts)
        managed_target = managed_runtime_root.joinpath(*relative.parts)
        for candidate in (
            validation_source.joinpath(*relative.parts),
            validation_source.joinpath(*managed_relative.parts),
        ):
            try:
                metadata = candidate.lstat()
            except OSError as exc:
                raise DomainError(
                    "SANDBOX_WORKSPACE_SOURCE_INVALID",
                    "The temporary Runtime workspace is unavailable",
                    409,
                ) from exc
            if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
                raise DomainError(
                    "SANDBOX_WORKSPACE_SOURCE_INVALID",
                    "The temporary Runtime workspace failed integrity validation",
                    409,
                )
        specifications = [
            f"type=bind,src={source.joinpath(*relative.parts)},dst={target}",
            (
                f"type=bind,src={source.joinpath(*managed_relative.parts)},"
                f"dst={managed_target},readonly"
            ),
        ]
        return [item for specification in specifications for item in ("--mount", specification)]

    def _workspace_source_roots(self) -> tuple[Path, Path]:
        source = self.settings.runtime_host_workspace_root
        validation_source = self.settings.flow_run_runtime_validation_root
        if not source.is_absolute() or any(character in str(source) for character in ",="):
            raise DomainError(
                "SANDBOX_WORKSPACE_SOURCE_INVALID",
                "The Runtime host workspace root must be an unambiguous absolute path",
                503,
            )
        if not validation_source.is_absolute():
            validation_source = source
        return source, validation_source

    def _flow_run_runtime_mounts(self, resource: ManagedSandbox) -> list[str]:
        spec = resource.spec_json or {}
        relative_raw = str(spec.get("runtime_allocation_relative") or "")
        flow_run_id = str(spec.get("flow_run_id") or "")
        node_attempt_id = str(spec.get("node_attempt_id") or "")
        agent_workspace_id = str(spec.get("agent_workspace_id") or "")
        agent_user_id = str(spec.get("agent_user_id") or "")
        runtime_allocation_id = str(
            spec.get("runtime_allocation_id") or spec.get("agent_workspace_allocation_id") or ""
        )
        project_flow_run_id = str(spec.get("project_flow_run_id") or "")
        project_allocation_id = str(spec.get("project_allocation_id") or "")
        project_relative_raw = str(spec.get("project_allocation_relative") or "")
        project_record_id = str(spec.get("project_record_id") or "")
        project_relative = PurePosixPath(project_relative_raw)
        relative = PurePosixPath(relative_raw)
        is_flow_run = (
            resource.owner_type == "FLOW_RUN"
            and resource.owner_id == flow_run_id
            and len(relative.parts) == 3
            and relative.parts[0] == ".flow-run-runtimes"
            and relative.parts[-1] == flow_run_id
        )
        is_node_attempt = (
            resource.owner_type == "FLOW_NODE_ATTEMPT"
            and resource.owner_id == node_attempt_id
            and bool(flow_run_id)
            and len(relative.parts) == 3
            and relative.parts[0] == ".flow-run-runtimes"
            and relative.parts[-1] == node_attempt_id
        )
        shared_project_valid = (
            is_node_attempt
            # A nested automatic record executes in its own Attempt Runtime,
            # while its record directory lives under the parent FlowRun
            # allocation.  The allocation identity is carried by
            # ``project_flow_run_id`` and need not equal the child Run ID.
            and re.fullmatch(r"[0-9a-f-]{36}", project_flow_run_id) is not None
            and re.fullmatch(r"[0-9a-f-]{36}", project_allocation_id) is not None
            and re.fullmatch(r"[0-9a-f-]{36}", project_record_id) is not None
            and len(project_relative.parts) == 3
            and project_relative.parts[0] == ".flow-run-runtimes"
            and project_relative.parts[1] == relative.parts[1]
            and project_relative.parts[-1] == project_flow_run_id
            and not project_relative.is_absolute()
            and not any(part in {"", ".", ".."} for part in project_relative.parts)
        )
        is_agent_workspace = (
            resource.owner_type == "AGENT_WORKSPACE"
            and resource.owner_id == agent_workspace_id
            and re.fullmatch(r"[0-9a-f-]{36}", agent_user_id) is not None
            and relative in {
                PurePosixPath(".agent-workspaces/platform-default"),
                PurePosixPath(".agent-workspaces/response-spaces"),
            }
        )
        record_id_valid = re.fullmatch(r"[0-9a-f-]{36}", project_record_id) is not None
        direct_record_valid = record_id_valid and (is_flow_run and project_record_id == flow_run_id)
        legacy_record = not project_record_id and not any(
            (project_flow_run_id, project_allocation_id, project_relative_raw)
        )
        if (
            not (is_flow_run or is_node_attempt or is_agent_workspace)
            or relative.is_absolute()
            or not re.fullmatch(r"[0-9a-f-]{36}", runtime_allocation_id)
            or any(part in {"", ".", ".."} for part in relative.parts)
            or (
                not legacy_record
                and not shared_project_valid
                and not direct_record_valid
                and not is_agent_workspace
            )
        ):
            raise DomainError(
                "SANDBOX_WORKSPACE_INVALID",
                "The persistent Runtime allocation path is invalid",
                422,
            )
        source_root, validation_root = self._workspace_source_roots()
        allocation_root = source_root.joinpath(*relative.parts)
        validation_allocation_root = validation_root.joinpath(*relative.parts)
        project_root = (
            source_root.joinpath(*project_relative.parts)
            if shared_project_valid
            else allocation_root
        )
        validation_project_root = (
            validation_root.joinpath(*project_relative.parts)
            if shared_project_valid
            else validation_allocation_root
        )
        paths = {
            "workspace/project": 0o700,
            "state/conversations": 0o700,
            "state/bash-events": 0o700,
            "state/persistence": 0o700,
            "state/persistence/memory": 0o700,
            # The control-plane root stays owner-writable so immutable digest
            # bundles can be published after a FlowRun Runtime starts. Runtime
            # access is read-only at the bind-mount boundary.
            "capabilities": 0o700,
        }
        if not is_agent_workspace:
            paths["workspace/nodes"] = 0o700
        else:
            # Agent Workspaces have no frozen Snapshot Memory. The Runtime
            # mounts this empty directory over their project loader path,
            # preventing an upstream stored preference from loading mutable
            # user/project Memory when it overrides AgentContext.load_memory.
            paths["state/disabled-project-memory"] = 0o700
        try:
            root_metadata = validation_allocation_root.lstat()
            marker = validation_allocation_root / ".flowweave-allocation"
            marker_metadata = marker.lstat()
            if (
                stat.S_ISLNK(root_metadata.st_mode)
                or not stat.S_ISDIR(root_metadata.st_mode)
                or stat.S_IMODE(root_metadata.st_mode) != 0o700
                or not stat.S_ISREG(marker_metadata.st_mode)
                or stat.S_IMODE(marker_metadata.st_mode) != 0o400
                or marker_metadata.st_uid != root_metadata.st_uid
                or marker_metadata.st_gid != root_metadata.st_gid
                or marker.read_text(encoding="ascii") != runtime_allocation_id
            ):
                raise ValueError("invalid allocation root")
            for path, mode in paths.items():
                metadata = (validation_allocation_root / path).lstat()
                if (
                    stat.S_ISLNK(metadata.st_mode)
                    or not stat.S_ISDIR(metadata.st_mode)
                    or stat.S_IMODE(metadata.st_mode) != mode
                    or metadata.st_uid != root_metadata.st_uid
                    or metadata.st_gid != root_metadata.st_gid
                ):
                    raise ValueError(f"invalid allocation path: {path}")
            if is_agent_workspace:
                user_workspace = str(spec.get("agent_user_id") or "")
                user_workspace_path = (
                    validation_allocation_root / "workspace/project/users" / user_workspace
                )
                user_workspace_metadata = user_workspace_path.lstat()
                if (
                    stat.S_ISLNK(user_workspace_metadata.st_mode)
                    or not stat.S_ISDIR(user_workspace_metadata.st_mode)
                    or stat.S_IMODE(user_workspace_metadata.st_mode) != 0o700
                    or user_workspace_metadata.st_uid != root_metadata.st_uid
                    or user_workspace_metadata.st_gid != root_metadata.st_gid
                ):
                    raise ValueError("invalid Agent Workspace user directory")
            if shared_project_valid:
                project_allocation_metadata = validation_project_root.lstat()
                project_marker = validation_project_root / ".flowweave-allocation"
                project_marker_metadata = project_marker.lstat()
                project_metadata = (
                    validation_project_root / "workspace/project" / project_record_id
                ).lstat()
                if (
                    stat.S_ISLNK(project_allocation_metadata.st_mode)
                    or not stat.S_ISDIR(project_allocation_metadata.st_mode)
                    or stat.S_IMODE(project_allocation_metadata.st_mode) != 0o700
                    or not stat.S_ISREG(project_marker_metadata.st_mode)
                    or stat.S_IMODE(project_marker_metadata.st_mode) != 0o400
                    or project_marker_metadata.st_uid != project_allocation_metadata.st_uid
                    or project_marker_metadata.st_gid != project_allocation_metadata.st_gid
                    or project_marker.read_text(encoding="ascii") != project_allocation_id
                    or stat.S_ISLNK(project_metadata.st_mode)
                    or not stat.S_ISDIR(project_metadata.st_mode)
                    or stat.S_IMODE(project_metadata.st_mode) != 0o700
                    or project_metadata.st_uid != project_allocation_metadata.st_uid
                    or project_metadata.st_gid != project_allocation_metadata.st_gid
                    or project_allocation_metadata.st_uid != root_metadata.st_uid
                    or project_allocation_metadata.st_gid != root_metadata.st_gid
                ):
                    raise ValueError("invalid shared project allocation")
            elif direct_record_valid:
                project_metadata = (
                    validation_allocation_root / "workspace/project" / project_record_id
                ).lstat()
                if (
                    stat.S_ISLNK(project_metadata.st_mode)
                    or not stat.S_ISDIR(project_metadata.st_mode)
                    or stat.S_IMODE(project_metadata.st_mode) != 0o700
                    or project_metadata.st_uid != root_metadata.st_uid
                    or project_metadata.st_gid != root_metadata.st_gid
                ):
                    raise ValueError("invalid record project directory")
        except (FileNotFoundError, OSError, ValueError) as exc:
            raise DomainError(
                "SANDBOX_WORKSPACE_SOURCE_INVALID",
                "The persistent Runtime host directories failed integrity validation",
                409,
            ) from exc
        record_mount = (
            f"type=bind,src={allocation_root / 'workspace/project/users' / agent_user_id},"
            f"dst=/runtime/workspace/project/users/{agent_user_id}"
            if is_agent_workspace
            else (
                f"type=bind,src={project_root / 'workspace/project' / project_record_id},"
                f"dst=/runtime/workspace/{project_record_id}"
                if shared_project_valid or direct_record_valid
                else (
                    f"type=bind,src={project_root / 'workspace/project'},"
                    "dst=/runtime/workspace/project"
                )
            )
        )
        specifications = [
            record_mount,
            (
                f"type=bind,src={allocation_root / 'state/conversations'},"
                "dst=/runtime/state/conversations"
            ),
            (
                f"type=bind,src={allocation_root / 'state/bash-events'},"
                "dst=/runtime/state/bash-events"
            ),
            (
                f"type=bind,src={allocation_root / 'state/persistence'},"
                "dst=/runtime/state/persistence"
            ),
            (
                f"type=bind,src={allocation_root / 'state/persistence/memory'},"
                "dst=/runtime/state/persistence/memory,readonly"
            ),
            (
                f"type=bind,src={allocation_root / 'capabilities'},"
                "dst=/runtime/capabilities,readonly"
            ),
        ]
        if is_agent_workspace:
            specifications.insert(
                1,
                (
                    f"type=bind,src={allocation_root / 'state/disabled-project-memory'},"
                    f"dst=/runtime/workspace/project/users/{agent_user_id}/.openhands/memory,readonly"
                ),
            )
        if not is_agent_workspace:
            specifications.insert(
                1,
                f"type=bind,src={allocation_root / 'workspace/nodes'},dst=/runtime/workspace/nodes",
            )
        return [item for value in specifications for item in ("--mount", value)]

    def _wait_for_agent_server(self, resource: ManagedSandbox) -> None:
        deadline = time.monotonic() + self.settings.terminal_environment_start_timeout_seconds
        session_key = derive_runtime_session_key(
            self.settings.openhands_session_api_key,
            self.settings.sandbox_manager_scope,
            resource.backend_resource_name,
        )
        while time.monotonic() < deadline:
            try:
                # The controller deliberately does not join the untrusted Runtime
                # network. Probe readiness and immutable server capabilities from
                # inside the owned container instead of making the Docker-socket
                # holder reachable from sandboxes. This does not hydrate a
                # Conversation, so N+1 remains a non-writer during prewarm.
                self._run(
                    [
                        self.settings.docker_binary,
                        "exec",
                        resource.backend_resource_name,
                        "/runtime/.venv/bin/python",
                        "-c",
                        (
                            "import json,sys,urllib.request;"
                            "headers={'X-Session-API-Key':sys.argv[1]};"
                            "get=lambda path:json.load(urllib.request.urlopen("
                            "urllib.request.Request('http://127.0.0.1:8000'+path,"
                            "headers=headers),timeout=2));"
                            "ready=get('/ready');info=get('/server_info');"
                            "assert ready.get('status')=='ready';"
                            "assert isinstance(info.get('capabilities'),list);"
                            "assert isinstance(info.get('usable_tools'),list)"
                        ),
                        session_key,
                    ],
                    timeout=3,
                )
                return
            except DomainError:
                time.sleep(0.25)
        raise DomainError(
            "ENVIRONMENT_RUNTIME_UNAVAILABLE",
            "The published environment Agent Server did not become ready",
            503,
        )

    @staticmethod
    def _verify_owner(
        observation: DockerObservation,
        expected_resource_id: str,
        expected_manager_scope: str | None = None,
    ) -> None:
        scope_matches = (
            expected_manager_scope is None
            or observation.labels.get("flowweave.manager-scope") == expected_manager_scope
        )
        if (
            observation.labels.get("flowweave.managed") != "true"
            or observation.resource_id != expected_resource_id
            or not scope_matches
        ):
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The Docker resource name is owned by another sandbox",
                409,
                {
                    "resource_name": observation.resource_name,
                    "expected_resource_id": expected_resource_id,
                    "actual_resource_id": observation.resource_id,
                    "expected_manager_scope": expected_manager_scope,
                    "actual_manager_scope": observation.labels.get("flowweave.manager-scope"),
                },
            )


    def list_listening_processes(
        self, resource_name: str, expected_resource_id: str
    ) -> list[dict[str, object]]:
        """Inspect listeners only after verifying the Runtime ownership contract."""

        if controller_is_remote(self.settings):
            try:
                raw = DockerControllerClient(self.settings).post(
                    "/v1/runtimes/services/list",
                    {"resource_name": resource_name, "resource_id": expected_resource_id},
                    timeout=15,
                ).get("services")
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
            if not isinstance(raw, list):
                raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service scan data", 502)
            return [cast(dict[str, object], item) for item in raw if isinstance(item, dict)]
        observation = self.inspect(resource_name)
        if observation is None:
            return []
        self._verify_owner(observation, expected_resource_id, self.settings.sandbox_manager_scope)
        raw = self._run(
            [
                self.settings.docker_binary,
                "exec",
                observation.resource_identifier,
                "/runtime/.venv/bin/python",
                "-c",
                _LIST_LISTENING_PROCESSES,
            ],
            timeout=15,
        )
        try:
            value = cast(object, json.loads(raw))
        except json.JSONDecodeError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service scan data", 502
            ) from exc
        if not isinstance(value, list):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service scan data", 502)
        return [cast(dict[str, object], item) for item in value if isinstance(item, dict)]

    def stop_listening_process(
        self,
        resource_name: str,
        expected_resource_id: str,
        *,
        pid: int,
        started_ticks: str,
        process_group_id: int | None,
    ) -> bool:
        """Stop an exact listener after its PID identity is re-validated in-container."""

        payload = {
            "resource_name": resource_name,
            "resource_id": expected_resource_id,
            "pid": pid,
            "started_ticks": started_ticks,
            "process_group_id": process_group_id,
        }
        if controller_is_remote(self.settings):
            try:
                raw = DockerControllerClient(self.settings).post(
                    "/v1/runtimes/services/stop", payload, timeout=20
                )
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
            stopped = raw.get("stopped")
            if not isinstance(stopped, bool):
                raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service stop data", 502)
            return stopped
        observation = self.inspect(resource_name)
        if observation is None:
            return False
        self._verify_owner(observation, expected_resource_id, self.settings.sandbox_manager_scope)
        raw = self._run(
            [
                self.settings.docker_binary,
                "exec",
                observation.resource_identifier,
                "/runtime/.venv/bin/python",
                "-c",
                _STOP_LISTENING_PROCESS,
                str(pid),
                started_ticks,
                "" if process_group_id is None else str(process_group_id),
            ],
            timeout=20,
        )
        try:
            value = cast(object, json.loads(raw))
        except json.JSONDecodeError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service stop data", 502
            ) from exc
        if not isinstance(value, dict) or not isinstance(value.get("stopped"), bool):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid service stop data", 502)
        return cast(bool, value["stopped"])

    def inspect(self, resource_name: str) -> DockerObservation | None:
        if controller_is_remote(self.settings):
            try:
                raw = (
                    DockerControllerClient(self.settings)
                    .post("/v1/sandboxes/inspect", {"resource_name": resource_name}, timeout=30)
                    .get("observation")
                )
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
            if raw is None:
                return None
            if not isinstance(raw, dict):
                raise DomainError(
                    "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid controller inspect data", 502
                )
            return self._observation_from_remote(cast(dict[str, object], raw))
        try:
            raw = self._run(
                [
                    self.settings.docker_binary,
                    "inspect",
                    resource_name,
                    "--format",
                    "{{json .}}",
                ],
                timeout=30,
            )
        except DomainError as exc:
            if self._absent(exc):
                return None
            raise
        value = cast(object, json.loads(raw))
        if not isinstance(value, dict):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid Docker inspect data", 502)
        data = cast(dict[str, object], value)
        config_value = data.get("Config")
        config = cast(dict[str, object], config_value) if isinstance(config_value, dict) else {}
        state_value = data.get("State")
        state_data = cast(dict[str, object], state_value) if isinstance(state_value, dict) else {}
        labels_value: object = config.get("Labels")
        labels = (
            {str(key): str(item) for key, item in cast(dict[object, object], labels_value).items()}
            if isinstance(labels_value, dict)
            else {}
        )
        state = str(state_data.get("Status") or "unknown").upper()
        return DockerObservation(
            resource_id=labels.get("flowweave.resource-id", ""),
            resource_name=str(data.get("Name") or resource_name).lstrip("/"),
            resource_identifier=str(data.get("Id") or resource_name),
            state=state,
            labels=labels,
        )

    def usage(self, resource_name: str, expected_resource_id: str) -> DockerResourceUsage | None:
        """Read live usage only after proving that the Runtime is still owned."""

        if controller_is_remote(self.settings):
            try:
                raw = (
                    DockerControllerClient(self.settings)
                    .post(
                        "/v1/sandboxes/usage",
                        {"resource_name": resource_name, "resource_id": expected_resource_id},
                        timeout=30,
                    )
                    .get("usage")
                )
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
            if raw is None:
                return None
            if not isinstance(raw, dict):
                raise DomainError(
                    "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid controller usage data", 502
                )
            return self._usage_from_remote(cast(dict[str, object], raw))

        observation = self.inspect(resource_name)
        if observation is None:
            return None
        self._verify_owner(observation, expected_resource_id, self.settings.sandbox_manager_scope)
        if (
            observation.state != "RUNNING"
            or observation.labels.get("flowweave.kind") != "agent-runtime"
        ):
            return None
        try:
            stats_raw = self._run(
                [
                    self.settings.docker_binary,
                    "stats",
                    "--no-stream",
                    "--format",
                    "{{json .}}",
                    observation.resource_identifier,
                ],
                timeout=30,
            )
            inspect_raw = self._run(
                [
                    self.settings.docker_binary,
                    "inspect",
                    observation.resource_identifier,
                    "--size",
                    "--format",
                    "{{json .}}",
                ],
                timeout=30,
            )
        except DomainError as exc:
            if self._absent(exc):
                return None
            raise
        return self._usage_from_local(stats_raw, inspect_raw)

    def drain_expected(self, resource_name: str, expected_resource_id: str) -> DockerDrainResult:
        """Disconnect writers, invoke OpenHands pause, then stop the old container."""

        if controller_is_remote(self.settings):
            try:
                raw = DockerControllerClient(self.settings).post(
                    "/v1/sandboxes/drain",
                    {
                        "resource_name": resource_name,
                        "resource_id": expected_resource_id,
                    },
                    timeout=60,
                )
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
            graceful = raw.get("graceful")
            stopped = raw.get("stopped")
            if not isinstance(graceful, bool) or not isinstance(stopped, bool):
                raise DomainError(
                    "SANDBOX_DOCKER_PROTOCOL_ERROR",
                    "Invalid controller drain data",
                    502,
                )
            return DockerDrainResult(graceful=graceful, stopped=stopped)

        observation = self.inspect(resource_name)
        if observation is None:
            return DockerDrainResult(graceful=False, stopped=True)
        self._verify_owner(
            observation,
            expected_resource_id,
            self.settings.sandbox_manager_scope,
        )
        if observation.labels.get("flowweave.kind") != "agent-runtime":
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "Only an owned Agent Runtime can be drained",
                409,
                {"resource_name": resource_name},
            )

        # Remove every data-plane attachment before asking the process to
        # release its OpenHands leases. docker exec remains available through
        # the daemon, so no late API/Worker request can reopen a Conversation
        # in the interval between prepare-for-sandbox-pause and stop.
        raw_networks = self._run(
            [
                self.settings.docker_binary,
                "inspect",
                observation.resource_identifier,
                "--format",
                "{{json .NetworkSettings.Networks}}",
            ],
            timeout=30,
        )
        try:
            value = cast(object, json.loads(raw_networks))
            networks = (
                [str(name) for name in cast(dict[object, object], value)]
                if isinstance(value, dict)
                else []
            )
        except json.JSONDecodeError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR",
                "Docker returned invalid Runtime attachment metadata",
                502,
            ) from exc
        for network_name in networks:
            self._run(
                [
                    self.settings.docker_binary,
                    "network",
                    "disconnect",
                    "--force",
                    network_name,
                    observation.resource_identifier,
                ],
                timeout=30,
            )

        session_key = derive_runtime_session_key(
            self.settings.openhands_session_api_key,
            self.settings.sandbox_manager_scope,
            resource_name,
        )
        graceful = True
        try:
            self._run(
                [
                    self.settings.docker_binary,
                    "exec",
                    observation.resource_identifier,
                    "/runtime/.venv/bin/python",
                    "-c",
                    (
                        "import sys,urllib.request;"
                        "request=urllib.request.Request("
                        "'http://127.0.0.1:8000/api/conversations/"
                        "prepare-for-sandbox-pause',method='POST',"
                        "headers={'X-Session-API-Key':sys.argv[1]});"
                        "response=urllib.request.urlopen(request,timeout=30);"
                        "assert response.status==204"
                    ),
                    session_key,
                ],
                timeout=35,
            )
        except DomainError:
            graceful = False
        try:
            self._run(
                [
                    self.settings.docker_binary,
                    "stop",
                    "--time",
                    "30",
                    observation.resource_identifier,
                ],
                timeout=40,
            )
        except DomainError as exc:
            if self.inspect(resource_name) is not None:
                raise exc
        return DockerDrainResult(graceful=graceful, stopped=True)

    def drain(self, resource: ManagedSandbox) -> DockerDrainResult:
        return self.drain_expected(resource.backend_resource_name, resource.id)

    def delete_expected(
        self,
        resource_name: str,
        expected_resource_id: str,
        *,
        network_owner_id: str | None = None,
        remove_network: bool = True,
    ) -> None:
        if controller_is_remote(self.settings):
            try:
                DockerControllerClient(self.settings).post(
                    "/v1/sandboxes/delete",
                    {
                        "resource_name": resource_name,
                        "resource_id": expected_resource_id,
                        **(
                            {"network_owner_id": network_owner_id}
                            if network_owner_id is not None
                            else {}
                        ),
                        "remove_network": remove_network,
                    },
                    timeout=30,
                )
                return
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
        try:
            remove_owned_container(
                self.settings.docker_binary,
                resource_name,
                expected_resource_id,
                expected_manager_scope=self.settings.sandbox_manager_scope,
                timeout=30,
            )
            if remove_network:
                remove_owned_network(
                    self.settings.docker_binary,
                    self._runtime_network_name(network_owner_id or expected_resource_id),
                    network_owner_id or expected_resource_id,
                    expected_manager_scope=self.settings.sandbox_manager_scope,
                    timeout=30,
                )
        except DockerOwnershipError as exc:
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The Docker resource is owned by another sandbox",
                409,
                {
                    "resource_name": resource_name,
                    "expected_resource_id": expected_resource_id,
                },
            ) from exc
        except DockerControlError as exc:
            raise DomainError(
                "SANDBOX_BACKEND_UNAVAILABLE",
                "The Docker sandbox backend is unavailable",
                503,
            ) from exc

    def delete(self, resource: ManagedSandbox) -> None:
        if (
            controller_is_remote(self.settings)
            and resource.kind == "AGENT_RUNTIME"
            and resource.owner_type == "FLOW_RUN"
        ):
            # The API process intentionally has no Docker socket.  Legacy
            # FlowRun generations owned their network by sandbox ID, while
            # current generations share a network owned by FlowRun ID.  Ask
            # the Runtime Provider to remove the legacy candidate first; a
            # missing candidate is idempotent, then the caller removes the
            # current FlowRun-owned network once all generations are gone.
            self.delete_expected(
                resource.backend_resource_name,
                resource.id,
                network_owner_id=resource.id,
                remove_network=True,
            )
            return
        legacy_flow_run_network = (
            resource.kind == "AGENT_RUNTIME"
            and resource.owner_type == "FLOW_RUN"
            and self._has_legacy_flow_run_network(resource)
        )
        self.delete_expected(
            resource.backend_resource_name,
            resource.id,
            network_owner_id=(
                resource.id if legacy_flow_run_network else self._network_resource_id(resource)
            ),
            remove_network=(
                resource.kind != "AGENT_RUNTIME"
                or resource.owner_type != "FLOW_RUN"
                or legacy_flow_run_network
            ),
        )

    def delete_flow_run_runtime_network(self, flow_run_id: str) -> None:
        """Remove a completed FlowRun's shared data-plane network only."""

        if controller_is_remote(self.settings):
            try:
                DockerControllerClient(self.settings).post(
                    "/v1/runtime-networks/delete",
                    {"flow_run_id": flow_run_id},
                    timeout=30,
                )
                return
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
        try:
            remove_owned_network(
                self.settings.docker_binary,
                self._runtime_network_name(flow_run_id),
                flow_run_id,
                expected_manager_scope=self.settings.sandbox_manager_scope,
                timeout=30,
            )
        except DockerOwnershipError as exc:
            raise DomainError(
                "SANDBOX_RESOURCE_CONFLICT",
                "The FlowRun Runtime network is owned by another resource",
                409,
                {"flow_run_id": flow_run_id},
            ) from exc
        except DockerControlError as exc:
            raise DomainError(
                "SANDBOX_BACKEND_UNAVAILABLE",
                "The Docker Runtime network could not be removed",
                503,
            ) from exc

    def delete_orphan(self, observation: DockerObservation) -> None:
        if not observation.resource_id:
            raise DomainError(
                "SANDBOX_RESOURCE_UNOWNED",
                "A Docker resource without a sandbox resource ID cannot be deleted",
                409,
            )
        if observation.resource_type == "network":
            try:
                remove_owned_network(
                    self.settings.docker_binary,
                    observation.resource_name,
                    observation.resource_id,
                    expected_manager_scope=self.settings.sandbox_manager_scope,
                    timeout=30,
                )
            except DockerOwnershipError as exc:
                raise DomainError(
                    "SANDBOX_RESOURCE_CONFLICT",
                    "The Docker network is owned by another sandbox",
                    409,
                ) from exc
            except DockerControlError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker sandbox backend is unavailable",
                    503,
                ) from exc
            return
        # delete_expected performs the final inspect and atomically validates
        # both the resource ID and manager scope immediately before removal.
        self.delete_expected(observation.resource_name, observation.resource_id)

    def list_managed(self) -> list[DockerObservation]:
        if not self.control_enabled():
            return []
        if controller_is_remote(self.settings):
            try:
                raw = (
                    DockerControllerClient(self.settings)
                    .post("/v1/sandboxes/list", {}, timeout=30)
                    .get("observations")
                )
            except DockerControllerError as exc:
                raise DomainError(
                    "SANDBOX_BACKEND_UNAVAILABLE",
                    "The Docker Runtime Provider is unavailable",
                    503,
                ) from exc
            if not isinstance(raw, list):
                raise DomainError(
                    "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid controller list data", 502
                )
            observations: list[DockerObservation] = []
            for item in cast(list[object], raw):
                if isinstance(item, dict):
                    observations.append(
                        self._observation_from_remote(cast(dict[str, object], item))
                    )
            return observations
        identifiers = self._run(
            [
                self.settings.docker_binary,
                "ps",
                "--all",
                "--quiet",
                "--filter",
                "label=flowweave.managed=true",
                "--filter",
                f"label=flowweave.manager-scope={self.settings.sandbox_manager_scope}",
            ],
            timeout=30,
        ).splitlines()
        result: list[DockerObservation] = []
        for identifier in identifiers:
            observation = self.inspect(identifier.strip())
            if observation is not None:
                result.append(observation)
        network_identifiers = self._run(
            [
                self.settings.docker_binary,
                "network",
                "ls",
                "--quiet",
                "--filter",
                "label=flowweave.managed=true",
                "--filter",
                "label=flowweave.resource-type=network",
                "--filter",
                f"label=flowweave.manager-scope={self.settings.sandbox_manager_scope}",
            ],
            timeout=30,
        ).splitlines()
        for identifier in network_identifiers:
            observation = self._inspect_network_observation(identifier.strip())
            if observation is not None:
                result.append(observation)
        return result

    def _inspect_network_observation(self, identifier: str) -> DockerObservation | None:
        try:
            raw = self._run(
                [self.settings.docker_binary, "network", "inspect", identifier], timeout=30
            )
        except DomainError as exc:
            if self._absent(exc, "network"):
                return None
            raise
        try:
            value = cast(object, json.loads(raw))
            if not isinstance(value, list):
                raise ValueError("network inspect must contain one object")
            items = cast(list[object], value)
            if len(items) != 1 or not isinstance(items[0], dict):
                raise ValueError("network inspect must contain one object")
            data = cast(dict[str, object], items[0])
            labels_value = data.get("Labels")
            labels = (
                {
                    str(key): str(item)
                    for key, item in cast(dict[object, object], labels_value).items()
                }
                if isinstance(labels_value, dict)
                else {}
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR",
                "Docker returned invalid managed network metadata",
                502,
            ) from exc
        return DockerObservation(
            resource_id=labels.get("flowweave.resource-id", ""),
            resource_name=str(data.get("Name") or identifier),
            resource_identifier=str(data.get("Id") or identifier),
            state="READY",
            labels=labels,
            resource_type="network",
        )

    def control_enabled(self) -> bool:
        return (
            self.settings.terminal_environment_backend == "docker"
            or self.settings.sandbox_backend == "docker"
            or self.settings.dependency_builder_backend == "docker"
        )

    @staticmethod
    def _usage_from_remote(raw: dict[str, object]) -> DockerResourceUsage:
        cpu_usage_percent = raw.get("cpu_usage_percent")
        memory_usage_bytes = raw.get("memory_usage_bytes")
        storage_usage_bytes = raw.get("storage_usage_bytes")
        storage_limit = raw.get("storage_limit")
        if (
            isinstance(cpu_usage_percent, bool)
            or not isinstance(cpu_usage_percent, int | float)
            or isinstance(memory_usage_bytes, bool)
            or not isinstance(memory_usage_bytes, int)
            or isinstance(storage_usage_bytes, bool)
            or not isinstance(storage_usage_bytes, int)
            or (storage_limit is not None and not isinstance(storage_limit, str))
            or cpu_usage_percent < 0
            or memory_usage_bytes < 0
            or storage_usage_bytes < 0
        ):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid controller usage data", 502)
        return DockerResourceUsage(
            cpu_usage_percent=float(cpu_usage_percent),
            memory_usage_bytes=memory_usage_bytes,
            storage_usage_bytes=storage_usage_bytes,
            storage_limit=storage_limit,
        )

    @staticmethod
    def _docker_byte_size(value: object) -> int | None:
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([kmgt]i?b?)", str(value).strip(), re.I)
        if match is None:
            return None
        magnitude = float(match.group(1))
        if magnitude < 0:
            return None
        unit = match.group(2).lower()
        if unit in ("k", "m", "g", "t"):
            unit += "b"
        multipliers = {
            "b": 1,
            "kb": 1000,
            "mb": 1000**2,
            "gb": 1000**3,
            "tb": 1000**4,
            "kib": 1024,
            "mib": 1024**2,
            "gib": 1024**3,
            "tib": 1024**4,
        }
        return int(magnitude * multipliers[unit])

    @classmethod
    def _usage_from_local(cls, stats_raw: str, inspect_raw: str) -> DockerResourceUsage:
        try:
            stats_value = cast(object, json.loads(stats_raw))
            inspect_value = cast(object, json.loads(inspect_raw))
        except ValueError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid Docker usage data", 502
            ) from exc
        if not isinstance(stats_value, dict) or not isinstance(inspect_value, dict):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid Docker usage data", 502)
        stats = cast(dict[str, object], stats_value)
        inspect = cast(dict[str, object], inspect_value)
        cpu = str(stats.get("CPUPerc") or "").strip()
        memory = str(stats.get("MemUsage") or "").split(" /", 1)[0].strip()
        try:
            cpu_usage_percent = float(cpu.removesuffix("%"))
        except ValueError as exc:
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid Docker CPU usage", 502
            ) from exc
        memory_usage_bytes = cls._docker_byte_size(memory)
        size_rw = inspect.get("SizeRw")
        storage_usage_bytes = (
            int(size_rw)
            if isinstance(size_rw, int) and not isinstance(size_rw, bool) and size_rw >= 0
            else None
        )
        host_config = inspect.get("HostConfig")
        storage_options = (
            cast(dict[str, object], cast(dict[str, object], host_config).get("StorageOpt"))
            if isinstance(host_config, dict)
            and isinstance(cast(dict[str, object], host_config).get("StorageOpt"), dict)
            else {}
        )
        storage_limit = storage_options.get("size")
        if (
            cpu_usage_percent < 0
            or memory_usage_bytes is None
            or (storage_limit is not None and cls._docker_byte_size(storage_limit) is None)
        ):
            raise DomainError("SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid Docker usage data", 502)
        return DockerResourceUsage(
            cpu_usage_percent=cpu_usage_percent,
            memory_usage_bytes=memory_usage_bytes,
            storage_usage_bytes=storage_usage_bytes,
            storage_limit=str(storage_limit) if storage_limit is not None else None,
        )

    @staticmethod
    def _observation_from_remote(raw: dict[str, object]) -> DockerObservation:
        labels_raw = raw.get("labels")
        labels = (
            {str(key): str(value) for key, value in cast(dict[object, object], labels_raw).items()}
            if isinstance(labels_raw, dict)
            else {}
        )
        required = ("resource_name", "resource_identifier", "state")
        if any(not str(raw.get(key) or "") for key in required):
            raise DomainError(
                "SANDBOX_DOCKER_PROTOCOL_ERROR", "Invalid controller observation", 502
            )
        return DockerObservation(
            resource_id=str(raw.get("resource_id") or ""),
            resource_name=str(raw["resource_name"]),
            resource_identifier=str(raw["resource_identifier"]),
            state=str(raw["state"]),
            labels=labels,
            resource_type=str(raw.get("resource_type") or "container"),
        )

    @staticmethod
    def orphan_is_stale(observation: DockerObservation, grace_seconds: int) -> bool:
        raw = observation.labels.get("flowweave.created-at", "")
        try:
            created_at = datetime.fromtimestamp(int(raw), tz=UTC)
        except (ValueError, OSError):
            return False
        return (datetime.now(UTC) - created_at).total_seconds() >= grace_seconds


def backend_name(
    resource_id: str,
    *,
    owner_type: str | None = None,
    owner_id: str | None = None,
) -> str:
    """Build a deterministic Docker name that remains easy to trace to its owner.

    The complete sandbox UUID is retained for uniqueness and ownership checks.
    Calls without owner information keep the legacy name so existing resources
    and older ledger rows remain fully compatible.
    """

    resource_key = resource_id.replace("-", "").lower()
    if not owner_type or not owner_id:
        return f"fw-sbx-{resource_key}"
    owner_kind = {
        "FLOW_RUN": "run",
        "AGENT_WORKSPACE": "agent",
        "SETUP_SESSION": "setup",
        "CAPABILITY_VALIDATION": "probe",
        "MCP_OAUTH_AUTHORIZATION": "oauth",
    }.get(owner_type, "owner")
    owner_key = re.sub(r"[^a-z0-9]", "", owner_id.lower())[:8] or "unknown"
    return f"fw-sbx-{owner_kind}-{owner_key}-{resource_key}"
