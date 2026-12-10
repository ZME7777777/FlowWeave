from __future__ import annotations

import base64
import difflib
import hashlib
import io
import json
import re
import zipfile
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from secrets import token_urlsafe
from typing import Any, cast

import yaml
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from flowweave.modules.catalog.application.capability_collections import (
    refresh_skill_collection_members,
)
from flowweave.modules.catalog.application.capability_repository import (
    PublishedCapability,
    is_builtin_capability,
    list_user_configurable_versions,
    list_versions,
    publish_dependency_build,
    publish_import,
    require_user_managed,
    resolve_version,
)
from flowweave.modules.catalog.application.platform_capabilities import (
    PLATFORM_MCP_SECRET_REFERENCES,
    is_platform_managed_capability,
    require_user_configurable_capability,
)
from flowweave.modules.tasks.public import enqueue
from flowweave.shared.application.transactions import (
    finish,
    register_commit_action,
    register_rollback_action,
)
from flowweave.shared.artifact_store import get_artifact_store
from flowweave.shared.dependency_builder import get_dependency_builder
from flowweave.shared.domain.agent_definition import (
    parse_agent_definition_markdown,
)
from flowweave.shared.domain.openhands import OPENHANDS_SOURCE_COMMIT, OPENHANDS_VERSION
from flowweave.shared.domain.runtime_policy import (
    normalize_agent_profile_document,
    normalize_context_policy_document,
    normalize_critic_policy_document,
    normalize_memory_policy_document,
)
from flowweave.shared.errors import DomainError
from flowweave.shared.models import (
    AgentConversationBinding,
    AgentConversationCapability,
    AgentConversationSchedule,
    AgentWorkDirectory,
    AgentWorkspace,
    AgentWorkspaceCapability,
    CapabilityBlob,
    CapabilityCollection,
    CapabilityCollectionItem,
    CapabilityImport,
    CapabilityPackage,
    CapabilityVersion,
    FlowRun,
    MCPOAuthAuthorization,
    MCPOAuthSecretReference,
    NodeAsset,
    NodeContextCapability,
    PluginSourceResolution,
)
from flowweave.shared.schemas import CapabilityValidateWrite, MCPScriptWrite
from flowweave.shared.settings import get_settings

SENSITIVE = {"api_key", "apikey", "token", "secret", "password", "authorization"}
ZIP_MAX_COMPRESSED_BYTES = 25 * 1024 * 1024
ZIP_MAX_EXPANDED_BYTES = 100 * 1024 * 1024
ZIP_MAX_FILE_BYTES = 25 * 1024 * 1024
# Keep a generous raw-entry ceiling so harmless macOS metadata does not make a
# valid package fail, while still bounding the work needed to inspect an
# archive. The stricter limit applies after ignored metadata is removed.
ZIP_MAX_RAW_ENTRIES = 5000
ZIP_MAX_FILES = 1000
ZIP_MAX_DEPTH = 8
CONFIG_MAX_BYTES = 1024 * 1024
CONTEXT_ALLOWED_SUFFIXES = {".txt", ".md", ".markdown"}
CONTEXT_BUNDLE_MANIFEST_NAMES = {
    "flowweave-context.yaml",
    "flowweave-context.yml",
    "flowweave-context.json",
}
CONTEXT_BUNDLE_MAX_FILES = 100
CONTEXT_SECRET_ASSIGNMENT = re.compile(
    r"\b(?:api[_-]?key|token|secret|password|authorization)\b\s*[:=]", re.IGNORECASE
)
CONFIG_MAX_ALIASES = 20
CONFIG_MAX_DEPTH = 20
CONFIG_MAX_NODES = 10_000
MCP_SCRIPT_MAX_FILES = 20
MCP_SCRIPT_MAX_FILE_BYTES = 1024 * 1024
MCP_SCRIPT_MAX_TOTAL_BYTES = 10 * 1024 * 1024
MCP_SCRIPT_ALLOWED_SUFFIXES = {
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".sh",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".txt",
}
HOOK_SCRIPT_MAX_FILES = MCP_SCRIPT_MAX_FILES
HOOK_SCRIPT_MAX_FILE_BYTES = MCP_SCRIPT_MAX_FILE_BYTES
HOOK_SCRIPT_MAX_TOTAL_BYTES = MCP_SCRIPT_MAX_TOTAL_BYTES
HOOK_SCRIPT_ALLOWED_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".sh"}
SIMPLE_HOOK_PROMPT_SUFFIXES = {".md", ".markdown", ".txt"}
SIMPLE_HOOK_SCRIPT_SUFFIXES = {".sh"}
NESTED_ARCHIVE_SUFFIXES = {
    ".zip",
    ".tar",
    ".gz",
    ".tgz",
    ".bz2",
    ".xz",
    ".7z",
    ".rar",
    ".jar",
    ".whl",
}
SKILL_ALLOWED_SUFFIXES = {
    ".md",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".xml",
    ".css",
    ".csv",
    ".lock",
    ".sh",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
}
SKILL_ALLOWED_EXTENSIONLESS = {"license", "notice"}
DEPENDENCY_ECOSYSTEMS = {"python", "node", "cli"}
PLATFORM_CLI_VERSIONS = {
    "lark-cli": "1.0.84",
    "uv": "0.7.8",
}
DEPENDENCY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,127}$")
EXACT_VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}(?:[-+][A-Za-z0-9.-]+)?$")
MCP_SERVER_KEYS = {
    "url",
    "transport",
    "type",
    "command",
    "args",
    "env",
    "cwd",
    "description",
    "icon",
    "timeout",
    "sse_read_timeout",
    "keep_alive",
    "headers",
    "auth",
    "enabled",
}
MCP_TRANSPORTS = {"stdio", "http", "streamable-http", "sse"}
MCP_COMMON_FIELDS = {"transport", "description", "icon", "timeout", "enabled"}
MCP_LOCAL_FIELDS = MCP_COMMON_FIELDS | {"command", "args", "env", "cwd"}
MCP_REMOTE_FIELDS = MCP_COMMON_FIELDS | {
    "url",
    "sse_read_timeout",
    "keep_alive",
    "headers",
    "auth",
}
HOOK_EVENTS = {
    "PreToolUse": "pre_tool_use",
    "PostToolUse": "post_tool_use",
    "UserPromptSubmit": "user_prompt_submit",
    "SessionStart": "session_start",
    "SessionEnd": "session_end",
    "Stop": "stop",
}
HOOK_EVENT_KEYS = frozenset(HOOK_EVENTS.values())
HOOK_SET_SCHEMA_VERSION = 1
HOOK_OPENHANDS_VERSION = OPENHANDS_VERSION
HOOK_SOURCE_COMMIT = OPENHANDS_SOURCE_COMMIT
HOOK_TYPES = {"command", "script", "prompt", "agent"}
HOOK_DEFINITION_KEYS = {
    "type",
    "name",
    "command",
    "script",
    "prompt",
    "system_prompt",
    "tools",
    "timeout",
    "max_iterations",
    "async",
}
CODEX_OPENAI_YAML = PurePosixPath("agents/openai.yaml")
CODEX_INTERFACE_FIELDS = {
    "display_name",
    "short_description",
    "default_prompt",
    "icon_small",
    "icon_large",
    "brand_color",
}
CODEX_POLICY_FIELDS = {"allow_implicit_invocation"}


def _ignored_archive_entry(path: PurePosixPath) -> bool:
    return "__MACOSX" in path.parts or path.name == ".DS_Store" or path.name.startswith("._")


def _reject(message: str, **details: Any) -> DomainError:
    return DomainError("IMPORT_REJECTED", message, 422, details)


def _reject_sensitive(
    value: object, path: str = "$", *, mcp_secret_references: bool = False
) -> None:
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        for key, child in mapping.items():
            if str(key).lower() in SENSITIVE:
                if (
                    mcp_secret_references
                    and key == "Authorization"
                    and any(
                        path == f"$.mcpServers.{name}.headers" and child == reference
                        for name, reference in PLATFORM_MCP_SECRET_REFERENCES.items()
                    )
                ):
                    # These exact built-in references contain no credential.
                    # OpenHands expands them from the target's Secret Registry.
                    continue
                raise _reject("Capability config contains a secret field", path=f"{path}.{key}")
            _reject_sensitive(child, f"{path}.{key}", mcp_secret_references=mcp_secret_references)
    elif isinstance(value, list):
        sequence = cast(list[object], value)
        for index, child in enumerate(sequence):
            _reject_sensitive(
                child, f"{path}[{index}]", mcp_secret_references=mcp_secret_references
            )


def _context_capability(
    content: bytes,
    filename: str,
    *,
    title: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """Validate a text Context that is safe to append to an OpenHands system prompt."""

    if Path(filename).suffix.lower() not in CONTEXT_ALLOWED_SUFFIXES:
        raise _reject("Context must be a UTF-8 .txt or Markdown file")
    if len(content) > CONFIG_MAX_BYTES:
        raise _reject("Context exceeds 1 MiB")
    try:
        text = content.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise _reject("Context must be UTF-8 text") from exc
    if not text:
        raise _reject("Context cannot be blank")
    if CONTEXT_SECRET_ASSIGNMENT.search(text):
        raise _reject("Context must not contain plaintext secrets")
    key = (title or Path(filename).stem).strip()
    if not key or len(key) > 200:
        raise _reject("Context title must be between 1 and 200 characters")
    inferred_description = next(
        (line.strip().lstrip("#").strip() for line in text.splitlines() if line.strip()), ""
    )
    resolved_description = (
        description if description is not None else inferred_description
    ).strip()
    return {
        "capability_key": key,
        "normalized_config": {
            "schema_version": 1,
            "text": text,
            "description": resolved_description[:2000],
        },
    }


def _natural_path_key(path: str) -> tuple[tuple[int, int | str], ...]:
    """Sort document paths predictably without putting 10 before 2."""

    return tuple(
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", path)
    )


def _context_document_title(path: str, text: str) -> str:
    for line in text.splitlines():
        match = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if match:
            heading = match.group(1).strip()
            if heading:
                return heading[:200]
    return PurePosixPath(path).stem[:200] or PurePosixPath(path).name[:200]


def _context_bundle_entry_name(item: zipfile.ZipInfo) -> str:
    """Recover Unicode names from legacy ZIPs that omitted bit 11.

    Python correctly follows the ZIP specification and decodes an unflagged name
    as CP437. Some ZIP writers nevertheless store UTF-8 or Windows GBK/GB18030
    bytes without setting the UTF-8 flag, which would otherwise surface as
    mojibake in the immutable Manifest. A strict UTF-8 decode is trusted on its
    own because genuine CP437 text practically never forms valid multi-byte
    UTF-8. GB18030 accepts almost any byte sequence, so it is only attempted for
    names with CP437 box-drawing characters, retaining valid legacy CP437 names.
    """

    name = item.filename
    if item.flag_bits & 0x800 or name.isascii():
        return name
    try:
        raw_name = name.encode("cp437")
    except UnicodeError:
        return name
    try:
        return raw_name.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if any("\u2500" <= character <= "\u259f" for character in name):
        try:
            return raw_name.decode("gb18030")
        except UnicodeDecodeError:
            pass
    return name


def _normalize_legacy_zip_names(content: bytes) -> bytes:
    """Rewrite unflagged UTF-8/GB18030 member names as flagged UTF-8.

    Freezing the recovered names once keeps file listings, edits, exports and
    Runtime extraction consistent. Archives without recoverable names are
    returned unchanged so their digest and blob reuse stay stable. Call only
    after the archive passed size and entry-count validation.
    """

    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        entries = archive.infolist()
        names = [_context_bundle_entry_name(item) for item in entries]
        if all(name == item.filename for name, item in zip(names, entries, strict=True)):
            return content
        if len(set(names)) != len(names):
            raise _reject("ZIP contains duplicate paths after filename decoding")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as rewritten:
            for item, name in zip(entries, names, strict=True):
                renamed = copy(item)
                renamed.filename = name
                renamed.orig_filename = name
                rewritten.writestr(renamed, b"" if item.is_dir() else archive.read(item))
    return output.getvalue()


def _bundle_root(paths: list[PurePosixPath]) -> str | None:
    """Remove the conventional single top-level folder created by ZIP tools."""

    if not paths or any(len(path.parts) < 2 for path in paths):
        return None
    roots = {path.parts[0] for path in paths}
    return next(iter(roots)) if len(roots) == 1 else None


def _compile_context_bundle(
    title: str,
    manifest: dict[str, Any],
    documents: list[tuple[dict[str, str], str]],
) -> str:
    lines = [
        f"[{title} · 关联资料包]",
        "",
        "本资料包由以下关联文档组成；所有文档均已加载，应作为同一套约束和背景共同理解。",
    ]
    entrypoint = manifest.get("entrypoint")
    if isinstance(entrypoint, str) and entrypoint:
        lines.extend(("", f"资料入口：{entrypoint}"))
    lines.extend(
        (
            "",
            "冲突规则：后面的文档覆盖前面的文档。",
            "",
            "## 文档目录",
        )
    )
    for position, (document, _) in enumerate(documents, start=1):
        lines.append(f"{position}. {document['path']}")
    for document, text in documents:
        lines.extend(
            (
                "",
                f"## 文档：{document['title']}",
                f"<!-- source: {document['path']} -->",
                text,
            )
        )
    return "\n".join(lines).strip()


def _apply_context_bundle_manifest(
    documents: list[tuple[dict[str, str], str]],
    manifest: dict[str, Any],
    requested: object,
) -> list[tuple[dict[str, str], str]]:
    """Apply only safe presentation choices to the validated document set."""

    if not isinstance(requested, dict):
        return documents
    requested_documents = requested.get("documents")
    if not isinstance(requested_documents, list):
        raise _reject("Context Bundle manifest documents are invalid")
    by_path = {document["path"]: (document, text) for document, text in documents}
    requested_paths: list[str] = []
    ordered: list[tuple[dict[str, str], str]] = []
    for raw_document in requested_documents:
        if not isinstance(raw_document, dict):
            raise _reject("Context Bundle manifest documents are invalid")
        path = raw_document.get("path")
        title = raw_document.get("title")
        if not isinstance(path, str) or not isinstance(title, str):
            raise _reject("Context Bundle manifest documents are invalid")
        normalized_title = title.strip()
        if not normalized_title or len(normalized_title) > 200:
            raise _reject("Context Bundle document titles must be between 1 and 200 characters")
        if path in requested_paths or path not in by_path:
            raise _reject(
                "Context Bundle manifest must contain each validated document exactly once"
            )
        requested_paths.append(path)
        document, text = by_path[path]
        ordered.append(({**document, "title": normalized_title}, text))
    if set(requested_paths) != set(by_path):
        raise _reject("Context Bundle manifest must contain each validated document exactly once")
    entrypoint = requested.get("entrypoint")
    if entrypoint is not None and (not isinstance(entrypoint, str) or entrypoint not in by_path):
        raise _reject("Context Bundle entrypoint must be one of its validated documents")
    if requested.get("conflict_policy") != "ORDERED_DOCUMENTS_LATER_WINS":
        raise _reject("Context Bundle conflict policy is invalid")
    manifest["entrypoint"] = entrypoint
    manifest["documents"] = [document for document, _ in ordered]
    return ordered


def _context_bundle_capability(
    content: bytes,
    filename: str,
    *,
    title: str | None = None,
    description: str | None = None,
    manifest_override: object = None,
) -> dict[str, Any]:
    """Validate one related Context document set and build its immutable draft manifest."""

    if len(content) > CONFIG_MAX_BYTES:
        raise _reject("Context Bundle ZIP exceeds 1 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > ZIP_MAX_RAW_ENTRIES:
                raise _reject(
                    f"ZIP contains {len(entries)} raw entries; maximum is {ZIP_MAX_RAW_ENTRIES}",
                    actual_entries=len(entries),
                    max_entries=ZIP_MAX_RAW_ENTRIES,
                )
            total_bytes = 0
            ignored_entries = 0
            file_entries: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
            for item in entries:
                archive_name = _context_bundle_entry_name(item).replace("\\", "/")
                path = PurePosixPath(archive_name)
                if (
                    path.is_absolute()
                    or re.match(r"^[A-Za-z]:/", archive_name)
                    or ".." in path.parts
                ):
                    raise _reject("Unsafe Context Bundle ZIP path", filename=item.filename)
                mode_type = (item.external_attr >> 16) & 0o170000
                if mode_type == 0o120000:
                    raise _reject(
                        "Context Bundle cannot contain symbolic links", filename=item.filename
                    )
                if item.file_size > CONFIG_MAX_BYTES:
                    raise _reject("Context Bundle file exceeds 1 MiB", filename=item.filename)
                total_bytes += item.file_size
                if total_bytes > CONFIG_MAX_BYTES:
                    raise _reject("Context Bundle documents exceed 1 MiB in total")
                if _ignored_archive_entry(path):
                    ignored_entries += 1
                    continue
                if item.is_dir():
                    continue
                if (
                    path.name in {"", ".", ".."}
                    or len(path.parts) > ZIP_MAX_DEPTH
                    or mode_type not in {0, 0o100000}
                ):
                    raise _reject("Context Bundle contains an unsafe file", filename=item.filename)
                file_entries.append((item, path))

            root = _bundle_root(
                [
                    path
                    for _, path in file_entries
                    if not (
                        len(path.parts) == 1
                        and path.name.casefold() in CONTEXT_BUNDLE_MANIFEST_NAMES
                    )
                ]
            )
            documents_by_path: dict[str, tuple[dict[str, str], str]] = {}
            seen_paths: set[str] = set()
            for item, raw_path in file_entries:
                path = PurePosixPath(*raw_path.parts[1:]) if root is not None else raw_path
                normalized_path = path.as_posix()
                if not normalized_path or normalized_path == ".":
                    raise _reject("Context Bundle contains an unsafe file", filename=item.filename)
                if normalized_path in seen_paths:
                    raise _reject(
                        "Context Bundle contains duplicate document paths",
                        filename=normalized_path,
                    )
                seen_paths.add(normalized_path)
                if len(path.parts) == 1 and path.name.casefold() in CONTEXT_BUNDLE_MANIFEST_NAMES:
                    ignored_entries += 1
                    continue
                if path.suffix.lower() not in CONTEXT_ALLOWED_SUFFIXES:
                    raise _reject(
                        "Context Bundle supports only UTF-8 .txt or Markdown documents",
                        filename=normalized_path,
                    )
                if path.suffix.lower() in NESTED_ARCHIVE_SUFFIXES:
                    raise _reject("Nested archives are not allowed", filename=normalized_path)
                try:
                    text = archive.read(item).decode("utf-8").strip()
                except (KeyError, UnicodeDecodeError) as exc:
                    raise _reject(
                        "Context Bundle documents must be UTF-8 text",
                        filename=normalized_path,
                    ) from exc
                if not text:
                    raise _reject(
                        "Context Bundle documents cannot be blank", filename=normalized_path
                    )
                if CONTEXT_SECRET_ASSIGNMENT.search(text):
                    raise _reject(
                        "Context Bundle must not contain plaintext secrets",
                        filename=normalized_path,
                    )
                if len(documents_by_path) >= CONTEXT_BUNDLE_MAX_FILES:
                    raise _reject(
                        f"Context Bundle contains more than {CONTEXT_BUNDLE_MAX_FILES} documents",
                        max_files=CONTEXT_BUNDLE_MAX_FILES,
                    )
                documents_by_path[normalized_path] = (
                    {
                        "path": normalized_path,
                        "title": _context_document_title(normalized_path, text),
                        "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    },
                    text,
                )
    except zipfile.BadZipFile as exc:
        raise _reject("Invalid Context Bundle ZIP") from exc

    documents = [
        documents_by_path[path] for path in sorted(documents_by_path, key=_natural_path_key)
    ]
    if not documents:
        raise _reject("Context Bundle must contain at least one text document")
    entrypoint = "README.md" if "README.md" in documents_by_path else None
    key = (title or Path(filename).stem).strip()
    if not key or len(key) > 200:
        raise _reject("Context title must be between 1 and 200 characters")
    description_source = (
        documents_by_path[entrypoint][1] if entrypoint is not None else documents[0][1]
    )
    inferred_description = next(
        (
            line.strip().lstrip("#").strip()
            for line in description_source.splitlines()
            if line.strip()
        ),
        "",
    )
    resolved_description = (
        description if description is not None else inferred_description
    ).strip()
    manifest: dict[str, Any] = {
        "entrypoint": entrypoint,
        "documents": [document for document, _ in documents],
        "conflict_policy": "ORDERED_DOCUMENTS_LATER_WINS",
    }
    documents = _apply_context_bundle_manifest(documents, manifest, manifest_override)
    compiled_text = _compile_context_bundle(key, manifest, documents)
    if len(compiled_text.encode("utf-8")) > CONFIG_MAX_BYTES:
        raise _reject("Context Bundle compiled text exceeds 1 MiB")
    return {
        "capability_key": key,
        "normalized_config": {
            "schema_version": 2,
            "content_format": "BUNDLE",
            "text": compiled_text,
            "compiled_text": compiled_text,
            "description": resolved_description[:2000],
            "manifest": manifest,
        },
        "document_count": len(documents),
        "ignored_entry_count": ignored_entries,
    }


def _validate_config_structure(value: object) -> None:
    count = 0

    def walk(current: object, depth: int, ancestors: frozenset[int]) -> None:
        nonlocal count
        count += 1
        if count > CONFIG_MAX_NODES:
            raise _reject("Config expands to too many values")
        if depth > CONFIG_MAX_DEPTH:
            raise _reject("Config nesting exceeds limit")
        if isinstance(current, dict):
            mapping = cast(dict[object, object], current)
            identity = id(mapping)
            if identity in ancestors:
                raise _reject("Recursive YAML aliases are not allowed")
            nested_ancestors = ancestors | {identity}
            for key, child in mapping.items():
                walk(key, depth + 1, nested_ancestors)
                walk(child, depth + 1, nested_ancestors)
        elif isinstance(current, list):
            sequence = cast(list[object], current)
            identity = id(sequence)
            if identity in ancestors:
                raise _reject("Recursive YAML aliases are not allowed")
            nested_ancestors = ancestors | {identity}
            for child in sequence:
                walk(child, depth + 1, nested_ancestors)

    walk(value, 0, frozenset())


def _safe_yaml_load(text: str) -> object:
    try:
        aliases = sum(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(text))
    except yaml.YAMLError as exc:
        raise _reject("Invalid JSON or YAML") from exc
    if aliases > CONFIG_MAX_ALIASES:
        raise _reject("YAML alias count exceeds limit")
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise _reject("Invalid JSON or YAML") from exc
    _validate_config_structure(value)
    return value


def _frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        value = _safe_yaml_load(parts[1])
    except DomainError as exc:
        raise _reject("SKILL.md frontmatter is invalid") from exc
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _codex_skill_metadata(
    archive: zipfile.ZipFile, skill_file: str, names: set[str]
) -> dict[str, Any]:
    skill_root = PurePosixPath(skill_file).parent
    metadata_path = (skill_root / CODEX_OPENAI_YAML).as_posix()
    if metadata_path not in names:
        return {}
    try:
        raw = archive.read(metadata_path)
        if len(raw) > CONFIG_MAX_BYTES:
            raise _reject("Codex Skill metadata exceeds size limit", filename=metadata_path)
        parsed = _safe_yaml_load(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise _reject("Codex Skill metadata must be UTF-8", filename=metadata_path) from exc
    if not isinstance(parsed, dict):
        raise _reject("Codex Skill metadata must be an object", filename=metadata_path)
    document = cast(dict[object, object], parsed)
    unknown = sorted(str(key) for key in document if str(key) not in {"interface", "policy"})
    if unknown:
        raise _reject(
            "Codex Skill metadata contains unsupported fields",
            filename=metadata_path,
            fields=unknown,
        )
    raw_interface = document.get("interface", {})
    raw_policy = document.get("policy", {})
    if not isinstance(raw_interface, dict) or not isinstance(raw_policy, dict):
        raise _reject("Codex Skill interface and policy must be objects", filename=metadata_path)
    interface = cast(dict[object, object], raw_interface)
    policy = cast(dict[object, object], raw_policy)
    unknown_interface = sorted(
        str(key) for key in interface if str(key) not in CODEX_INTERFACE_FIELDS
    )
    unknown_policy = sorted(str(key) for key in policy if str(key) not in CODEX_POLICY_FIELDS)
    if unknown_interface or unknown_policy:
        raise _reject(
            "Codex Skill metadata contains unsupported fields",
            filename=metadata_path,
            interface_fields=unknown_interface,
            policy_fields=unknown_policy,
        )
    normalized_interface: dict[str, str] = {}
    limits = {
        "display_name": 200,
        "short_description": 1024,
        "default_prompt": 20_000,
        "icon_small": 500,
        "icon_large": 500,
        "brand_color": 32,
    }
    for field, limit in limits.items():
        value = interface.get(field)
        if value is None:
            continue
        if not isinstance(value, str) or len(value.strip()) > limit:
            raise _reject(
                "Codex Skill interface field is invalid", filename=metadata_path, field=field
            )
        normalized_interface[field] = value.strip()
    normalized_policy: dict[str, bool] = {}
    if "allow_implicit_invocation" in policy:
        value = policy["allow_implicit_invocation"]
        if not isinstance(value, bool):
            raise _reject("Codex Skill invocation policy must be boolean", filename=metadata_path)
        normalized_policy["allow_implicit_invocation"] = value
    return {
        "source": metadata_path,
        "interface": normalized_interface,
        "policy": normalized_policy,
    }


def _ensure_unique_capability_keys(capabilities: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for capability in capabilities:
        key = str(capability.get("capability_key") or "")
        if key in seen:
            duplicates.add(key)
        seen.add(key)
    if duplicates:
        raise _reject(
            "Capability names must be unique within one import",
            capability_keys=sorted(duplicates),
        )


def _dependencies(value: object) -> dict[str, dict[str, str]]:
    """Validate declarative dependencies without accepting executable text."""

    if value in (None, {}):
        return {}
    if not isinstance(value, dict):
        raise _reject("Skill dependencies must be an object")
    raw = cast(dict[object, object], value)
    unknown = sorted(str(key) for key in raw if str(key) not in DEPENDENCY_ECOSYSTEMS)
    if unknown:
        raise _reject("Unsupported dependency ecosystem", ecosystems=unknown)
    result: dict[str, dict[str, str]] = {}
    total = 0
    for ecosystem in ("python", "node", "cli"):
        values = raw.get(ecosystem)
        if values is None:
            continue
        if not isinstance(values, dict):
            raise _reject("Dependency group must be an object", ecosystem=ecosystem)
        entries: dict[str, str] = {}
        for raw_name, raw_version in cast(dict[object, object], values).items():
            name = str(raw_name).strip()
            version = str(raw_version).strip()
            if not DEPENDENCY_NAME.fullmatch(name) or ".." in name or name.startswith(("/", ".")):
                raise _reject("Dependency name is invalid", ecosystem=ecosystem, name=name)
            if not EXACT_VERSION.fullmatch(version):
                raise _reject(
                    "Dependency version must be exactly pinned",
                    ecosystem=ecosystem,
                    name=name,
                )
            if ecosystem == "cli" and PLATFORM_CLI_VERSIONS.get(name) != version:
                raise _reject(
                    "CLI is not in the platform allowlist",
                    name=name,
                    allowed=PLATFORM_CLI_VERSIONS,
                )
            entries[name] = version
            total += 1
        if entries:
            result[ecosystem] = entries
    if total > 50:
        raise _reject("Skill declares too many dependencies", max_dependencies=50)
    return result


def _validate_skill(content: bytes, fallback_name: str) -> dict[str, Any]:
    if len(content) > ZIP_MAX_COMPRESSED_BYTES:
        raise _reject("ZIP exceeds 25 MiB", max_bytes=ZIP_MAX_COMPRESSED_BYTES)
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            files = archive.infolist()
            if len(files) > ZIP_MAX_RAW_ENTRIES:
                raise _reject(
                    f"ZIP contains {len(files)} raw entries; maximum is {ZIP_MAX_RAW_ENTRIES}",
                    actual_entries=len(files),
                    max_entries=ZIP_MAX_RAW_ENTRIES,
                )
            names: list[str] = []
            total = 0
            effective_entries = 0
            ignored_entries = 0
            for item in files:
                name = item.filename.replace("\\", "/")
                path = PurePosixPath(name)
                if path.is_absolute() or ".." in path.parts:
                    raise _reject("Unsafe ZIP path")
                if (item.external_attr >> 16) & 0o170000 == 0o120000:
                    raise _reject("Symbolic links are not allowed")
                if item.file_size > ZIP_MAX_FILE_BYTES:
                    raise _reject(
                        "ZIP file exceeds 25 MiB per-file limit",
                        filename=name,
                        max_bytes=ZIP_MAX_FILE_BYTES,
                    )
                total += item.file_size
                if total > ZIP_MAX_EXPANDED_BYTES:
                    raise _reject("Expanded ZIP exceeds 100 MiB", max_bytes=ZIP_MAX_EXPANDED_BYTES)
                if _ignored_archive_entry(path):
                    ignored_entries += 1
                    continue
                effective_entries += 1
                if effective_entries > ZIP_MAX_FILES:
                    raise _reject(
                        f"ZIP contains {effective_entries} effective entries; maximum is "
                        f"{ZIP_MAX_FILES}",
                        actual_entries=effective_entries,
                        max_entries=ZIP_MAX_FILES,
                        ignored_entries=ignored_entries,
                    )
                if len(path.parts) > ZIP_MAX_DEPTH:
                    raise _reject("ZIP path nesting exceeds limit", filename=name)
                if not item.is_dir():
                    suffix = path.suffix.lower()
                    if suffix in NESTED_ARCHIVE_SUFFIXES:
                        raise _reject("Nested archives are not allowed", filename=name)
                    if (
                        suffix not in SKILL_ALLOWED_SUFFIXES
                        and path.name.lower() not in SKILL_ALLOWED_EXTENSIONLESS
                    ):
                        raise _reject("ZIP file extension is not allowed", filename=name)
                    names.append(name)
            skill_files = sorted(x for x in names if x == "SKILL.md" or x.endswith("/SKILL.md"))
            if not skill_files:
                raise _reject("SKILL.md is required")
            capabilities: list[dict[str, Any]] = []
            archive_names = set(names)
            for skill_file in skill_files:
                try:
                    text = archive.read(skill_file).decode("utf-8")
                except (KeyError, UnicodeDecodeError) as exc:
                    raise _reject("SKILL.md must be UTF-8") from exc
                metadata = _frontmatter(text)
                codex_metadata = _codex_skill_metadata(archive, skill_file, archive_names)
                codex_interface = cast(dict[str, str], codex_metadata.get("interface", {}))
                codex_policy = cast(dict[str, bool], codex_metadata.get("policy", {}))
                parent = PurePosixPath(skill_file).parent.name
                key = str(metadata.get("name") or parent or fallback_name or "skill").strip()
                if not key or len(key) > 200:
                    raise _reject("Skill name is invalid", skill_file=skill_file)
                capabilities.append(
                    {
                        "capability_key": key,
                        "normalized_config": {
                            "entry": skill_file,
                            "description": str(
                                metadata.get("description")
                                or codex_interface.get("short_description")
                                or ""
                            ).strip()[:1024],
                            "version": str(metadata.get("version") or ""),
                            **({"codex_metadata": codex_metadata} if codex_metadata else {}),
                            **(
                                {
                                    "disable_model_invocation": not codex_policy[
                                        "allow_implicit_invocation"
                                    ]
                                }
                                if "allow_implicit_invocation" in codex_policy
                                else {}
                            ),
                            "dependencies": _dependencies(metadata.get("dependencies")),
                            "dependency_build_state": (
                                "PENDING" if metadata.get("dependencies") else "NOT_REQUIRED"
                            ),
                        },
                    }
                )
            _ensure_unique_capability_keys(capabilities)
            return {
                "capabilities": capabilities,
                "skill_files": skill_files,
                "files": names[:50],
                "file_count": len(names),
                "raw_entry_count": len(files),
                "effective_entry_count": effective_entries,
                "ignored_entry_count": ignored_entries,
            }
    except zipfile.BadZipFile as exc:
        raise _reject("Invalid ZIP file") from exc


def _validate_plugin(content: bytes, fallback_name: str) -> dict[str, Any]:
    """Validate one OpenHands Plugin directory without executing its content."""

    if len(content) > ZIP_MAX_COMPRESSED_BYTES:
        raise _reject("ZIP exceeds 25 MiB", max_bytes=ZIP_MAX_COMPRESSED_BYTES)
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > ZIP_MAX_RAW_ENTRIES:
                raise _reject(
                    f"ZIP contains {len(entries)} raw entries; maximum is {ZIP_MAX_RAW_ENTRIES}",
                    actual_entries=len(entries),
                    max_entries=ZIP_MAX_RAW_ENTRIES,
                )
            files: dict[str, bytes] = {}
            total = 0
            for item in entries:
                path = PurePosixPath(item.filename.replace("\\", "/"))
                if path.is_absolute() or ".." in path.parts:
                    raise _reject("Unsafe ZIP path", filename=item.filename)
                mode_type = (item.external_attr >> 16) & 0o170000
                if not item.is_dir() and mode_type not in {0, 0o100000}:
                    raise _reject("Plugin ZIP contains a non-regular file", filename=item.filename)
                if item.is_dir() or _ignored_archive_entry(path):
                    continue
                if len(files) >= ZIP_MAX_FILES:
                    raise _reject(
                        f"ZIP contains more than {ZIP_MAX_FILES} effective entries",
                        max_entries=ZIP_MAX_FILES,
                    )
                if len(path.parts) > ZIP_MAX_DEPTH:
                    raise _reject("ZIP path nesting exceeds limit", filename=item.filename)
                if item.file_size > ZIP_MAX_FILE_BYTES:
                    raise _reject(
                        "ZIP file exceeds 25 MiB per-file limit",
                        filename=item.filename,
                        max_bytes=ZIP_MAX_FILE_BYTES,
                    )
                if path.suffix.lower() in NESTED_ARCHIVE_SUFFIXES:
                    raise _reject("Nested archives are not allowed", filename=item.filename)
                if (
                    path.suffix.lower() not in SKILL_ALLOWED_SUFFIXES
                    and path.name.lower() not in SKILL_ALLOWED_EXTENSIONLESS
                ):
                    raise _reject("ZIP file extension is not allowed", filename=item.filename)
                data = archive.read(item)
                total += len(data)
                if total > ZIP_MAX_EXPANDED_BYTES:
                    raise _reject("Expanded ZIP exceeds 100 MiB", max_bytes=ZIP_MAX_EXPANDED_BYTES)
                normalized_path = path.as_posix()
                if normalized_path in files:
                    raise _reject("ZIP contains duplicate paths", filename=normalized_path)
                files[normalized_path] = data

            manifests = sorted(
                path
                for path in files
                if path.endswith("/.plugin/plugin.json")
                or path.endswith("/.claude-plugin/plugin.json")
                or path in {".plugin/plugin.json", ".claude-plugin/plugin.json"}
            )
            if len(manifests) != 1:
                raise _reject(
                    "Plugin ZIP must contain exactly one .plugin/plugin.json or "
                    ".claude-plugin/plugin.json",
                    manifest_count=len(manifests),
                )
            manifest_path = PurePosixPath(manifests[0])
            plugin_prefix = manifest_path.parent.parent
            prefix = "." if plugin_prefix == PurePosixPath(".") else plugin_prefix.as_posix()
            relative_files: dict[str, bytes] = {}
            for path, data in files.items():
                source = PurePosixPath(path)
                try:
                    relative = source.relative_to(plugin_prefix)
                except ValueError as exc:
                    raise _reject(
                        "Plugin ZIP contains files outside its Plugin root", filename=path
                    ) from exc
                relative_files[relative.as_posix()] = data
            try:
                manifest_object = json.loads(files[manifests[0]].decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise _reject("Plugin manifest must be valid UTF-8 JSON") from exc
            if not isinstance(manifest_object, dict):
                raise _reject("Plugin manifest must be an object")
            manifest = cast(dict[str, Any], manifest_object)
            _validate_config_structure(manifest)
            _reject_sensitive(manifest)
            name = str(manifest.get("name") or fallback_name).strip()
            version = str(manifest.get("version") or "1.0.0").strip()
            if not name or len(name) > 200 or not version or len(version) > 100:
                raise _reject("Plugin name or version is invalid")

            skill_files = sorted(
                path
                for path in relative_files
                if path.startswith("skills/") and path.endswith("/SKILL.md")
            )
            agent_files = sorted(
                path
                for path in relative_files
                if path.startswith("agents/") and path.endswith(".md")
            )
            if agent_files:
                raise _reject(
                    "OpenHands 1.40.0 loads Plugin agents but does not merge them into the "
                    "running Agent; publish Agent Definitions separately",
                    filenames=agent_files,
                )
            command_files = sorted(
                path
                for path in relative_files
                if path.startswith("commands/") and path.endswith(".md")
            )

            skill_names: list[str] = []
            for skill_file in skill_files:
                try:
                    skill_text = relative_files[skill_file].decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise _reject("Plugin Skill files must be UTF-8", filename=skill_file) from exc
                metadata = _frontmatter(skill_text)
                _reject_sensitive(metadata, f"$.{skill_file}.frontmatter")
                skill_name = str(
                    metadata.get("name") or PurePosixPath(skill_file).parent.name
                ).strip()
                if not skill_name or len(skill_name) > 200:
                    raise _reject("Plugin Skill name is invalid", filename=skill_file)
                skill_names.append(skill_name)
            if len(skill_names) != len(set(skill_names)):
                raise _reject("Plugin Skill names must be unique")

            command_names: list[str] = []
            for command_file in command_files:
                try:
                    command_text = relative_files[command_file].decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise _reject(
                        "Plugin Command files must be UTF-8", filename=command_file
                    ) from exc
                metadata = _frontmatter(command_text)
                _reject_sensitive(metadata, f"$.{command_file}.frontmatter")
                command_name = str(metadata.get("name") or PurePosixPath(command_file).stem).strip()
                if not command_name or len(command_name) > 200:
                    raise _reject("Plugin Command name is invalid", filename=command_file)
                command_names.append(command_name)
            if len(command_names) != len(set(command_names)):
                raise _reject("Plugin Command names must be unique")

            mcp_names: list[str] = []
            if ".mcp.json" in relative_files:
                try:
                    mcp_object = json.loads(relative_files[".mcp.json"].decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise _reject("Plugin .mcp.json must be valid UTF-8 JSON") from exc
                if not isinstance(mcp_object, dict):
                    raise _reject("Plugin .mcp.json root must be an object")
                mcp_document = cast(dict[str, Any], mcp_object)
                _validate_config_structure(mcp_document)
                _reject_sensitive(mcp_document, "$.mcp")
                mcp_names = [
                    str(item["capability_key"]) for item in _mcp_capabilities(mcp_document)
                ]

            hook_events: list[str] = []
            if "hooks/hooks.json" in relative_files:
                try:
                    hook_object = json.loads(relative_files["hooks/hooks.json"].decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise _reject("Plugin hooks/hooks.json must be valid UTF-8 JSON") from exc
                if not isinstance(hook_object, dict):
                    raise _reject("Plugin hooks/hooks.json root must be an object")
                hook_document = cast(dict[str, Any], hook_object)
                _validate_config_structure(hook_document)
                _reject_sensitive(hook_document, "$.hooks")
                _hook_name, _hook_description, hook_config = _normalize_hook_config(hook_document)
                hook_events = sorted(event for event in hook_config if event in HOOK_EVENT_KEYS)

            if not any((skill_names, command_names, mcp_names, hook_events)):
                raise _reject("Plugin must contribute at least one Skill, Command, MCP, or Hook")
            contributions = {
                "skills": skill_names,
                "mcp_servers": mcp_names,
                "hook_events": hook_events,
                "commands": command_names,
            }
            file_hashes = {
                path: hashlib.sha256(data).hexdigest()
                for path, data in sorted(relative_files.items())
            }
            normalized = {
                "entry": prefix,
                "manifest": manifest,
                "description": str(manifest.get("description") or "")[:2000],
                "version": version,
                "contributions": contributions,
                "file_hashes": file_hashes,
                "package_format": "openhands-plugin-v1",
            }
            return {
                "capabilities": [{"capability_key": name, "normalized_config": normalized}],
                "plugin_manifest": manifest,
                "contributions": contributions,
                "files": list(file_hashes)[:50],
                "file_count": len(file_hashes),
            }
    except zipfile.BadZipFile as exc:
        raise _reject("Invalid ZIP file") from exc


def validate_plugin_archive(content: bytes, fallback_name: str) -> dict[str, Any]:
    """Public catalog validator shared by upload and isolated Git resolution."""

    return _validate_plugin(content, fallback_name)


def _string_mapping(value: object, *, server: str, field: str) -> dict[str, str]:
    if not isinstance(value, dict) or any(
        not isinstance(key, str) or not isinstance(child, str)
        for key, child in cast(dict[object, object], value).items()
    ):
        raise _reject(f"MCP {field} must be a string map", server=server, field=field)
    return cast(dict[str, str], value)


def _normalize_mcp_server(name: str, value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _reject("MCP server must be an object", server=name)
    server = {str(key): child for key, child in cast(dict[object, object], value).items()}
    unknown = sorted(set(server) - MCP_SERVER_KEYS)
    if unknown:
        raise _reject("MCP server contains unsupported fields", server=name, fields=unknown)

    typed_transport = server.pop("type", None)
    if typed_transport is not None and "transport" in server:
        raise _reject("MCP server cannot declare both type and transport", server=name)
    transport_value = server.get("transport", typed_transport)
    if transport_value == "shttp":
        transport_value = "http"
    if transport_value is None:
        transport_value = "stdio" if server.get("command") else "streamable-http"
    if not isinstance(transport_value, str) or transport_value not in MCP_TRANSPORTS:
        raise _reject(
            "MCP transport is not supported",
            server=name,
            transport=transport_value,
            supported_transports=sorted(MCP_TRANSPORTS),
        )
    server["transport"] = transport_value
    allowed_fields = MCP_LOCAL_FIELDS if transport_value == "stdio" else MCP_REMOTE_FIELDS
    incompatible = sorted(set(server) - allowed_fields)
    if incompatible:
        raise _reject(
            "MCP server fields do not match its transport",
            server=name,
            transport=transport_value,
            fields=incompatible,
        )

    command = server.get("command")
    url = server.get("url")
    if transport_value == "stdio":
        if not isinstance(command, str) or not command.strip():
            raise _reject("stdio MCP server requires command", server=name)
        if url is not None:
            raise _reject("stdio MCP server cannot declare url", server=name)
        server["command"] = command.strip()
    else:
        if not isinstance(url, str) or not url.strip():
            raise _reject("Remote MCP server requires url", server=name)
        if command is not None:
            raise _reject("Remote MCP server cannot declare command", server=name)
        server["url"] = url.strip()

    args = server.get("args")
    if args is not None and (
        not isinstance(args, list)
        or any(not isinstance(argument, str) for argument in cast(list[object], args))
    ):
        raise _reject("MCP args must be a string list", server=name, field="args")
    for field in ("env", "headers"):
        if field in server:
            server[field] = _string_mapping(server[field], server=name, field=field)
    for field in ("cwd", "description", "icon"):
        if field in server and not isinstance(server[field], str):
            raise _reject("MCP field must be a string", server=name, field=field)
    for field in ("timeout", "sse_read_timeout"):
        value = server.get(field)
        if value is not None and (
            not isinstance(value, int | float) or isinstance(value, bool) or value <= 0
        ):
            raise _reject("MCP timeout must be positive", server=name, field=field)
    for field in ("keep_alive", "enabled"):
        if field in server and not isinstance(server[field], bool):
            raise _reject("MCP field must be boolean", server=name, field=field)
    if "auth" in server:
        if not isinstance(server["auth"], dict):
            raise _reject("MCP auth must be an object", server=name, field="auth")
        auth = cast(dict[object, object], server["auth"])
        if "state" in auth:
            raise _reject(
                "MCP OAuth state must use a governed Secret Reference",
                server=name,
                field="auth.state",
            )
    return server


def _mcp_capabilities(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    roots = [key for key in ("mcpServers", "servers") if key in parsed]
    if len(roots) != 1:
        raise _reject("MCP config must contain exactly one mcpServers or servers root")
    raw_servers = parsed[roots[0]]
    if not isinstance(raw_servers, dict) or not raw_servers:
        raise _reject("MCP config must contain at least one named server")
    capabilities: list[dict[str, Any]] = []
    for raw_name, raw_server in cast(dict[object, object], raw_servers).items():
        name = str(raw_name).strip()
        if not name or len(name) > 200:
            raise _reject("MCP server name is invalid", server=str(raw_name))
        capabilities.append(
            {
                "capability_key": name,
                "normalized_config": _normalize_mcp_server(name, raw_server),
            }
        )
    return capabilities


def _mcp_bundle(
    config_content: bytes,
    capabilities: list[dict[str, Any]],
    payload: CapabilityValidateWrite,
) -> tuple[bytes, list[dict[str, Any]]]:
    if not payload.mcp_scripts:
        return config_content, capabilities
    if payload.capability_type != "MCP":
        raise _reject("Only MCP capabilities can include scripts")
    if len(payload.mcp_scripts) > MCP_SCRIPT_MAX_FILES:
        raise _reject(
            "MCP script count exceeds limit",
            actual_files=len(payload.mcp_scripts),
            max_files=MCP_SCRIPT_MAX_FILES,
        )

    capability_by_name = {str(item["capability_key"]): item for item in capabilities}
    server_positions = {
        str(item["capability_key"]): position for position, item in enumerate(capabilities)
    }
    decoded: list[tuple[str, str, bytes]] = []
    seen: set[tuple[str, str]] = set()
    total_bytes = 0
    for script in payload.mcp_scripts:
        server = script.server.strip()
        capability = capability_by_name.get(server)
        if capability is None:
            raise _reject("MCP script references an unknown server", server=server)
        normalized = cast(dict[str, Any], capability["normalized_config"])
        if normalized.get("transport") != "stdio":
            raise _reject("Only stdio MCP servers can include scripts", server=server)

        filename = script.filename.strip()
        path = PurePosixPath(filename.replace("\\", "/"))
        if (
            path.is_absolute()
            or len(path.parts) != 1
            or path.name in {"", ".", ".."}
            or path.suffix.lower() not in MCP_SCRIPT_ALLOWED_SUFFIXES
        ):
            raise _reject(
                "MCP script filename or extension is not supported",
                server=server,
                filename=filename,
                allowed_extensions=sorted(MCP_SCRIPT_ALLOWED_SUFFIXES),
            )
        identity = (server, path.name)
        if identity in seen:
            raise _reject(
                "MCP script filenames must be unique within one server",
                server=server,
                filename=path.name,
            )
        seen.add(identity)
        try:
            content = base64.b64decode(script.content_base64, validate=True)
        except (ValueError, TypeError) as exc:
            raise _reject(
                "MCP script content is not valid base64",
                server=server,
                filename=path.name,
            ) from exc
        if len(content) > MCP_SCRIPT_MAX_FILE_BYTES:
            raise _reject(
                "MCP script exceeds 1 MiB",
                server=server,
                filename=path.name,
                max_bytes=MCP_SCRIPT_MAX_FILE_BYTES,
            )
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _reject(
                "MCP scripts must be UTF-8 text files",
                server=server,
                filename=path.name,
            ) from exc
        total_bytes += len(content)
        if total_bytes > MCP_SCRIPT_MAX_TOTAL_BYTES:
            raise _reject(
                "MCP scripts exceed 10 MiB in total",
                max_bytes=MCP_SCRIPT_MAX_TOTAL_BYTES,
            )
        decoded.append((server, path.name, content))

    scripts_by_server: dict[str, list[str]] = {}
    hashes_by_server: dict[str, dict[str, str]] = {}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("config.json", config_content)
        for server, filename, content in decoded:
            position = server_positions[server]
            archive_path = f"scripts/{position}/{filename}"
            info = zipfile.ZipInfo(archive_path)
            info.external_attr = (0o755 if Path(filename).suffix == ".sh" else 0o644) << 16
            archive.writestr(info, content)
            scripts_by_server.setdefault(server, []).append(filename)
            hashes_by_server.setdefault(server, {})[filename] = hashlib.sha256(content).hexdigest()

    for server, filenames in scripts_by_server.items():
        capability = capability_by_name[server]
        normalized = cast(dict[str, Any], capability["normalized_config"])
        position = server_positions[server]
        normalized["script_files"] = sorted(filenames)
        normalized["script_hashes"] = hashes_by_server[server]
        normalized["script_archive_prefix"] = f"scripts/{position}"
        normalized["package_format"] = "mcp-bundle-v1"
    return output.getvalue(), capabilities


def _normalize_hook_config(parsed: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    name = str(parsed.get("name") or "hook-policy").strip()
    description = str(parsed.get("description") or "").strip()[:2000]
    if not name or len(name) > 200:
        raise _reject("Hook name is invalid")

    raw_config: object = parsed.get("hooks", parsed)
    if raw_config is parsed:
        raw_config = {
            key: value for key, value in parsed.items() if key not in {"name", "description"}
        }
    if not isinstance(raw_config, dict) or not raw_config:
        raise _reject("Hook config must contain at least one lifecycle event")

    normalized: dict[str, Any] = {
        "hook_set_schema_version": HOOK_SET_SCHEMA_VERSION,
        "openhands_version": HOOK_OPENHANDS_VERSION,
        "source_commit": HOOK_SOURCE_COMMIT,
        "allowed_events": sorted(HOOK_EVENT_KEYS),
        "runtime_mutation": "FORBIDDEN",
    }
    for raw_event, raw_matchers in cast(dict[object, object], raw_config).items():
        event_name = str(raw_event)
        event = HOOK_EVENTS.get(event_name, event_name)
        if event not in HOOK_EVENT_KEYS:
            raise _reject(
                "Hook event is not supported by OpenHands",
                event=event_name,
                supported_events=sorted(HOOK_EVENT_KEYS),
            )
        if event in normalized:
            raise _reject("Hook event is declared more than once", event=event)
        if not isinstance(raw_matchers, list) or not raw_matchers:
            raise _reject("Hook event must contain at least one matcher", event=event)

        matchers: list[dict[str, Any]] = []
        for raw_matcher in cast(list[object], raw_matchers):
            if not isinstance(raw_matcher, dict):
                raise _reject("Hook matcher must be an object", event=event)
            matcher = {
                str(key): value for key, value in cast(dict[object, object], raw_matcher).items()
            }
            unknown_matcher = sorted(set(matcher) - {"matcher", "hooks"})
            if unknown_matcher:
                raise _reject(
                    "Hook matcher contains unsupported fields",
                    event=event,
                    fields=unknown_matcher,
                )
            raw_hooks = matcher.get("hooks")
            if not isinstance(raw_hooks, list) or not raw_hooks:
                raise _reject("Hook matcher must contain at least one hook", event=event)

            hooks: list[dict[str, Any]] = []
            for raw_hook in cast(list[object], raw_hooks):
                if not isinstance(raw_hook, dict):
                    raise _reject("Hook definition must be an object", event=event)
                hook = {
                    str(key): value for key, value in cast(dict[object, object], raw_hook).items()
                }
                unknown = sorted(set(hook) - HOOK_DEFINITION_KEYS)
                if unknown:
                    raise _reject(
                        "Hook definition contains unsupported fields",
                        event=event,
                        fields=unknown,
                    )
                hook_type = str(hook.get("type") or "command")
                if hook_type not in HOOK_TYPES:
                    raise _reject("Hook type is not supported", event=event, hook_type=hook_type)
                if hook_type == "command" and not str(hook.get("command") or "").strip():
                    raise _reject("Command Hook requires command", event=event)
                if hook_type == "script":
                    script_name = str(hook.get("script") or "").strip()
                    script_path = PurePosixPath(script_name.replace("\\", "/"))
                    if (
                        script_path.is_absolute()
                        or len(script_path.parts) != 1
                        or script_path.name in {"", ".", ".."}
                        or script_path.suffix.lower() not in HOOK_SCRIPT_ALLOWED_SUFFIXES
                    ):
                        raise _reject(
                            "Script Hook requires a supported uploaded script",
                            event=event,
                            filename=script_name,
                            allowed_extensions=sorted(HOOK_SCRIPT_ALLOWED_SUFFIXES),
                        )
                    if hook.get("command"):
                        raise _reject("Script Hook cannot declare command", event=event)
                    hook["script"] = script_path.name
                if hook_type == "prompt" and not str(hook.get("prompt") or "").strip():
                    raise _reject("Prompt Hook requires prompt", event=event)
                if hook_type == "agent" and hook.get("command"):
                    raise _reject("Agent Hook cannot declare command", event=event)
                if hook_type == "agent" and hook.get("async"):
                    raise _reject("Agent Hook cannot run asynchronously", event=event)
                if event in {"pre_tool_use", "user_prompt_submit", "stop"} and hook.get("async"):
                    raise _reject("Blocking lifecycle Hooks cannot run asynchronously", event=event)

                timeout = hook.get("timeout", 60)
                iterations = hook.get("max_iterations", 3)
                if (
                    not isinstance(timeout, int)
                    or isinstance(timeout, bool)
                    or not 1 <= timeout <= 300
                ):
                    raise _reject("Hook timeout must be between 1 and 300 seconds", event=event)
                if (
                    not isinstance(iterations, int)
                    or isinstance(iterations, bool)
                    or not 1 <= iterations <= 20
                ):
                    raise _reject("Hook max_iterations must be between 1 and 20", event=event)
                raw_tools: object = hook.get("tools", [])
                if not isinstance(raw_tools, list) or any(
                    not isinstance(tool, str) for tool in cast(list[object], raw_tools)
                ):
                    raise _reject("Hook tools must be a string list", event=event)

                normalized_hook = {**hook, "type": hook_type, "timeout": timeout}
                if hook_type == "agent":
                    normalized_hook["max_iterations"] = iterations
                hooks.append(normalized_hook)
            matchers.append(
                {
                    "matcher": str(matcher.get("matcher") or "*"),
                    "hooks": hooks,
                }
            )
        normalized[event] = matchers
    return name, description, normalized


def _hook_capabilities(parsed: dict[str, Any], fallback_name: str) -> list[dict[str, Any]]:
    name, description, normalized = _normalize_hook_config(parsed)
    if name == "hook-policy" and fallback_name:
        name = fallback_name
    return [
        {
            "capability_key": name,
            "normalized_config": {**normalized, "description": description},
        }
    ]


def _validate_hook_matcher(value: str) -> str:
    """Validate the fixed OpenHands HookMatcher syntax without changing it.

    OpenHands treats regex metacharacters as a full-match regex.  The form
    intentionally exposes that exact contract, including ``*`` as the global
    matcher, rather than inventing a FlowWeave-only glob language.
    """

    matcher = value.strip() or "*"
    if matcher == "*":
        return matcher
    pattern = (
        matcher[1:-1]
        if matcher.startswith("/") and matcher.endswith("/") and len(matcher) > 2
        else matcher
    )
    if any(char in matcher for char in "|.*+?[]()^$\\"):
        try:
            re.compile(pattern)
        except re.error as exc:
            raise _reject("Tool matcher is not a valid OpenHands regular expression") from exc
    return matcher


def _simple_hook_capability(payload: CapabilityValidateWrite, content: bytes) -> dict[str, Any]:
    """Compile the single-event Hook form into an OpenHands-native config.

    This intentionally supports exactly one uploaded prompt or shell script.
    No JSON hook definitions, command fields, async execution or user-defined
    timeouts cross the product boundary.
    """

    name = str(payload.hook_name or "").strip()
    description = str(payload.hook_description or "").strip()
    event = payload.hook_event
    mode = payload.hook_mode
    filename = Path(payload.filename).name
    if filename != payload.filename or not filename:
        raise _reject("Invalid Hook file name")
    if not name or len(name) > 200:
        raise _reject("Hook name is required")
    if event not in HOOK_EVENT_KEYS or mode not in {"PROMPT", "SCRIPT"}:
        raise _reject("Hook event and execution mode are required")
    suffix = Path(filename).suffix.lower()
    allowed = SIMPLE_HOOK_PROMPT_SUFFIXES if mode == "PROMPT" else SIMPLE_HOOK_SCRIPT_SUFFIXES
    if suffix not in allowed:
        raise _reject(
            "Hook file type is not supported for the selected execution mode",
            filename=filename,
            allowed_extensions=sorted(allowed),
        )
    if not content or len(content) > CONFIG_MAX_BYTES:
        raise _reject("Hook file must contain at most 1 MiB of UTF-8 text", filename=filename)
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _reject("Hook files must be UTF-8 text", filename=filename) from exc
    if not text.strip():
        raise _reject("Hook file cannot be empty", filename=filename)
    matcher = _validate_hook_matcher(
        str(payload.hook_matcher or "*") if event in {"pre_tool_use", "post_tool_use"} else "*"
    )
    definition: dict[str, Any]
    if mode == "PROMPT":
        definition = {
            "type": "prompt",
            "name": f"flowweave/{name}",
            "command": "",
            "prompt": text,
            "timeout": 30,
        }
    else:
        definition = {
            "type": "script",
            "name": f"flowweave/{name}",
            "script": filename,
            "timeout": 30,
        }
    normalized: dict[str, Any] = {
        "hook_set_schema_version": 2,
        "openhands_version": HOOK_OPENHANDS_VERSION,
        "source_commit": HOOK_SOURCE_COMMIT,
        "runtime_mutation": "FORBIDDEN",
        "execution_mode": mode,
        "event": event,
        "matcher": matcher,
        "description": description,
        event: [{"matcher": matcher, "hooks": [definition]}],
    }
    if mode == "SCRIPT":
        normalized.update(
            {
                "script_filename": filename,
                "script_hash": hashlib.sha256(content).hexdigest(),
                "package_format": "flowweave-hook-v2",
            }
        )
    return {
        "capabilities": [{"capability_key": name, "normalized_config": normalized}],
        "config": normalized,
        "script_count": 1 if mode == "SCRIPT" else 0,
    }


def _hook_bundle(
    config_content: bytes,
    capabilities: list[dict[str, Any]],
    payload: CapabilityValidateWrite,
) -> tuple[bytes, list[dict[str, Any]]]:
    if payload.capability_type != "HOOK":
        raise _reject("Only Hook capabilities can include Hook scripts")
    if len(payload.hook_scripts) > HOOK_SCRIPT_MAX_FILES:
        raise _reject(
            "Hook script count exceeds limit",
            actual_files=len(payload.hook_scripts),
            max_files=HOOK_SCRIPT_MAX_FILES,
        )
    if len(capabilities) != 1:
        raise _reject("A Hook script bundle must contain exactly one Hook policy")

    decoded: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    total_bytes = 0
    for script in payload.hook_scripts:
        filename = script.filename.strip()
        path = PurePosixPath(filename.replace("\\", "/"))
        if (
            path.is_absolute()
            or len(path.parts) != 1
            or path.name in {"", ".", ".."}
            or path.suffix.lower() not in HOOK_SCRIPT_ALLOWED_SUFFIXES
        ):
            raise _reject(
                "Hook script filename or extension is not supported",
                filename=filename,
                allowed_extensions=sorted(HOOK_SCRIPT_ALLOWED_SUFFIXES),
            )
        if path.name in seen:
            raise _reject("Hook script filenames must be unique", filename=path.name)
        seen.add(path.name)
        try:
            content = base64.b64decode(script.content_base64, validate=True)
        except (ValueError, TypeError) as exc:
            raise _reject("Hook script content is not valid base64", filename=path.name) from exc
        if len(content) > HOOK_SCRIPT_MAX_FILE_BYTES:
            raise _reject(
                "Hook script exceeds 1 MiB",
                filename=path.name,
                max_bytes=HOOK_SCRIPT_MAX_FILE_BYTES,
            )
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _reject("Hook scripts must be UTF-8 text files", filename=path.name) from exc
        total_bytes += len(content)
        if total_bytes > HOOK_SCRIPT_MAX_TOTAL_BYTES:
            raise _reject(
                "Hook scripts exceed 10 MiB in total", max_bytes=HOOK_SCRIPT_MAX_TOTAL_BYTES
            )
        decoded.append((path.name, content))

    normalized = cast(dict[str, Any], capabilities[0]["normalized_config"])
    referenced: set[str] = set()
    for event in HOOK_EVENT_KEYS:
        for matcher in cast(list[dict[str, Any]], normalized.get(event, [])):
            for hook in cast(list[dict[str, Any]], matcher.get("hooks", [])):
                if hook.get("type") == "script":
                    referenced.add(str(hook.get("script") or ""))
    missing = sorted(referenced - seen)
    if missing:
        raise _reject("Hook action references an unuploaded script", filenames=missing)
    unused = sorted(seen - referenced)
    if unused:
        raise _reject("Uploaded Hook scripts must be bound to an action", filenames=unused)
    if not decoded:
        return config_content, capabilities

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("config.json", config_content)
        for filename, content in decoded:
            info = zipfile.ZipInfo(f"scripts/0/{filename}")
            info.external_attr = (
                0o755
                if Path(filename).suffix.lower() in {".sh", ".py", ".js", ".mjs", ".cjs"}
                else 0o644
            ) << 16
            archive.writestr(info, content)
    normalized["script_files"] = sorted(seen)
    normalized["script_hashes"] = {
        filename: hashlib.sha256(content).hexdigest() for filename, content in decoded
    }
    normalized["script_archive_prefix"] = "scripts/0"
    normalized["package_format"] = "hook-bundle-v1"
    return output.getvalue(), capabilities


def _decode_and_validate(payload: CapabilityValidateWrite) -> tuple[bytes, dict[str, Any]]:
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
    except (ValueError, TypeError) as exc:
        raise _reject("Invalid base64 content") from exc
    filename = Path(payload.filename).name
    if filename != payload.filename or not filename:
        raise _reject("Invalid filename")
    if payload.capability_type == "HOOK":
        if payload.mcp_scripts or payload.hook_scripts:
            raise _reject("Hook form accepts exactly one uploaded prompt or shell script")
        return content, _simple_hook_capability(payload, content)
    if payload.capability_type in {"SKILL", "PLUGIN"}:
        if not filename.lower().endswith(".zip"):
            raise _reject(f"{payload.capability_type.title()} must be a ZIP")
        if payload.mcp_scripts or payload.hook_scripts:
            raise _reject("ZIP capabilities cannot include detached scripts")
        validator = (
            _validate_skill if payload.capability_type == "SKILL" else validate_plugin_archive
        )
        preview = validator(content, Path(filename).stem)
        try:
            normalized = _normalize_legacy_zip_names(content)
        except (zipfile.BadZipFile, RuntimeError, OSError, ValueError) as exc:
            raise _reject("Invalid ZIP") from exc
        if normalized is content:
            return content, preview
        return normalized, validator(normalized, Path(filename).stem)
    if payload.capability_type == "CONTEXT":
        if payload.mcp_scripts or payload.hook_scripts:
            raise _reject("Context cannot include detached scripts")
        if Path(filename).suffix.lower() == ".zip":
            bundle = _context_bundle_capability(
                content,
                filename,
                title=payload.context_title,
                description=payload.context_description,
                manifest_override=(
                    payload.context_bundle_manifest.model_dump()
                    if payload.context_bundle_manifest is not None
                    else None
                ),
            )
            return content, {
                "capabilities": [
                    {
                        "capability_key": bundle["capability_key"],
                        "normalized_config": bundle["normalized_config"],
                    }
                ],
                "document_count": bundle["document_count"],
                "ignored_entry_count": bundle["ignored_entry_count"],
            }
        if payload.context_bundle_manifest is not None:
            raise _reject("Context Bundle manifest is only valid for ZIP imports")
        return content, {
            "capabilities": [
                _context_capability(
                    content,
                    filename,
                    title=payload.context_title,
                    description=payload.context_description,
                )
            ]
        }
    suffix = Path(filename).suffix.lower()
    if payload.capability_type == "AGENT_DEFINITION":
        if suffix not in {".md", ".markdown"}:
            raise _reject("Agent Definition must be an OpenHands Markdown file")
        if len(content) > CONFIG_MAX_BYTES:
            raise _reject("Agent Definition exceeds 1 MiB")
        if payload.mcp_scripts or payload.hook_scripts:
            raise _reject("Agent Definition cannot include detached scripts")
        try:
            capability_key, normalized = parse_agent_definition_markdown(
                content, fallback_key=Path(filename).stem
            )
        except ValueError as exc:
            raise _reject(str(exc)) from exc
        return content, {
            "capabilities": [{"capability_key": capability_key, "normalized_config": normalized}],
            "config": normalized,
            "script_count": 0,
        }
    if suffix != ".json":
        raise _reject(f"{payload.capability_type} config must be JSON")
    if len(content) > CONFIG_MAX_BYTES:
        raise _reject("Config exceeds 1 MiB")
    try:
        text = content.decode("utf-8")
        parsed_object = cast(object, json.loads(text))
        _validate_config_structure(parsed_object)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise _reject("Invalid JSON") from exc
    if not isinstance(parsed_object, dict):
        raise _reject("Config root must be an object")
    parsed = cast(dict[str, Any], parsed_object)
    _reject_sensitive(parsed, mcp_secret_references=payload.capability_type == "MCP")
    if payload.capability_type == "MCP":
        capabilities = _mcp_capabilities(parsed)
    elif payload.capability_type == "HOOK":
        raise AssertionError("retired Hook import reached JSON validation")
    elif payload.capability_type in {
        "CONTEXT_POLICY",
        "MEMORY_POLICY",
        "CRITIC_POLICY",
        "AGENT_PROFILE",
    }:
        normalizer = {
            "CONTEXT_POLICY": normalize_context_policy_document,
            "MEMORY_POLICY": normalize_memory_policy_document,
            "CRITIC_POLICY": normalize_critic_policy_document,
            "AGENT_PROFILE": normalize_agent_profile_document,
        }[payload.capability_type]
        try:
            capability_key, normalized = normalizer(parsed, fallback_key=Path(filename).stem)
        except ValueError as exc:
            raise _reject(str(exc)) from exc
        capabilities = [{"capability_key": capability_key, "normalized_config": normalized}]
    else:
        raise _reject("Capability type is no longer supported")
    if payload.capability_type == "MCP":
        content, capabilities = _mcp_bundle(content, capabilities, payload)
    elif payload.capability_type == "HOOK":
        content, capabilities = _hook_bundle(content, capabilities, payload)
    elif payload.mcp_scripts:
        raise _reject("Only MCP capabilities can include scripts")
    if payload.capability_type != "MCP" and payload.mcp_scripts:
        raise _reject("Only MCP capabilities can include scripts")
    if payload.capability_type != "HOOK" and payload.hook_scripts:
        raise _reject("Only Hook capabilities can include Hook scripts")
    _ensure_unique_capability_keys(capabilities)
    return content, {
        "capabilities": capabilities,
        "config": parsed,
        "script_count": len(payload.mcp_scripts) + len(payload.hook_scripts),
    }


@dataclass(frozen=True, slots=True)
class PreparedCapabilityImport:
    token: str
    token_digest: str
    capability_type: str
    filename: str
    content: bytes
    content_hash: str
    preview: dict[str, Any]
    expires_at: datetime
    storage_key: str | None = None


@dataclass(frozen=True, slots=True)
class CapabilityCommitPlan:
    import_id: str
    source_key: str
    final_key: str
    expired: bool


@dataclass(frozen=True, slots=True)
class PreparedSkillUpdate:
    capability_id: str
    expected_digest: str
    prepared: PreparedCapabilityImport


def _require_user_importable_entries(prepared: PreparedCapabilityImport) -> None:
    for entry in prepared.preview.get("capabilities", []):
        if is_platform_managed_capability(
            prepared.capability_type, str(entry.get("capability_key") or "")
        ):
            raise DomainError(
                "CAPABILITY_PLATFORM_MANAGED",
                "平台内置能力只能由受管发布流程更新",
                422,
            )


def prepare_validation(
    payload: CapabilityValidateWrite, *, allow_platform_managed: bool = False
) -> PreparedCapabilityImport:
    """Validate and freeze an import before object-store or database work."""

    content, preview = _decode_and_validate(payload)
    token = token_urlsafe(32)
    prepared = PreparedCapabilityImport(
        token=token,
        token_digest=hashlib.sha256(token.encode()).hexdigest(),
        capability_type=payload.capability_type,
        filename=payload.filename,
        content=content,
        content_hash=hashlib.sha256(content).hexdigest(),
        preview=preview,
        expires_at=datetime.now(UTC)
        + timedelta(seconds=get_settings().capability_import_ttl_seconds),
    )
    if not allow_platform_managed:
        _require_user_importable_entries(prepared)
    return prepared


def store_validation_source(prepared: PreparedCapabilityImport) -> PreparedCapabilityImport:
    """Write the validated source while no database transaction is active."""

    from dataclasses import replace

    try:
        key = get_artifact_store().put_temporary("capability-imports", prepared.content)
    except OSError as exc:
        raise DomainError(
            "CAPABILITY_STORAGE_UNAVAILABLE",
            "Capability storage is temporarily unavailable",
            503,
        ) from exc
    return replace(prepared, storage_key=key)


def discard_validation_source(prepared: PreparedCapabilityImport) -> None:
    if prepared.storage_key is not None:
        get_artifact_store().delete(prepared.storage_key)


def register_validation(db: Session, prepared: PreparedCapabilityImport) -> dict[str, Any]:
    """Persist a pre-written source reference in one short transaction."""

    if prepared.storage_key is None:
        raise RuntimeError("Capability import source was not stored")
    source_key = prepared.storage_key
    register_rollback_action(db, lambda: get_artifact_store().delete(source_key))
    item = CapabilityImport(
        token_digest=prepared.token_digest,
        capability_type=prepared.capability_type,
        filename=prepared.filename,
        content_hash=prepared.content_hash,
        storage_key=source_key,
        byte_size=len(prepared.content),
        preview_json=prepared.preview,
        expires_at=prepared.expires_at,
    )
    db.add(item)
    db.flush()
    enqueue(
        db,
        task_type="CLEANUP_CAPABILITY_IMPORT",
        aggregate_type="CAPABILITY_IMPORT",
        aggregate_id=item.id,
        idempotency_key=f"cleanup-capability-import:{item.id}",
        available_at=item.expires_at,
    )
    finish(db)
    return {
        "import_token": prepared.token,
        "content_hash": prepared.content_hash,
        "preview": prepared.preview,
        "warnings": [],
        "errors": [],
        "expires_at": prepared.expires_at.isoformat(),
    }


def cleanup_expired_import(db: Session, import_id: str) -> None:
    stmt = select(CapabilityImport).where(CapabilityImport.id == import_id)
    if db.bind and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    item = db.scalar(stmt)
    if not item or item.state == "COMMITTED":
        return
    current_time = datetime.now(UTC)
    if item.state == "VALIDATED" and _utc(item.expires_at) > current_time:
        return
    item.state = "EXPIRED"
    source_key = item.storage_key
    register_commit_action(db, lambda: get_artifact_store().delete(source_key))
    finish(db)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def prepare_commit(db: Session, token: str) -> CapabilityCommitPlan:
    """Freeze an import source in a short transaction before finalize I/O."""

    token_digest = hashlib.sha256(token.encode()).hexdigest()
    stmt = select(CapabilityImport).where(CapabilityImport.token_digest == token_digest)
    if db.bind and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    item = db.scalar(stmt)
    if not item or item.state != "VALIDATED":
        raise _reject("Import token is invalid, expired, or already consumed")
    if item.capability_type not in {
        "SKILL",
        "PLUGIN",
        "MCP",
        "HOOK",
        "AGENT_DEFINITION",
        "CONTEXT",
        "CONTEXT_POLICY",
        "MEMORY_POLICY",
        "CRITIC_POLICY",
        "AGENT_PROFILE",
    }:
        raise _reject("Capability type is no longer supported")
    expired = _utc(item.expires_at) <= datetime.now(UTC)
    if expired:
        item.state = "EXPIRED"
        source_key = item.storage_key
        register_commit_action(db, lambda: get_artifact_store().delete(source_key))
    final_key = f"capability-imports/{item.content_hash[:2]}/{item.content_hash}-{item.id}"
    plan = CapabilityCommitPlan(item.id, item.storage_key, final_key, expired)
    finish(db)
    return plan


def finalize_commit_source(plan: CapabilityCommitPlan) -> str:
    """Finalize an import object while no database transaction is active."""

    if plan.expired:
        raise _reject("Import token is invalid, expired, or already consumed")
    try:
        return get_artifact_store().finalize(plan.source_key, plan.final_key)
    except FileNotFoundError as exc:
        raise _reject("Imported content is unavailable") from exc
    except OSError as exc:
        raise DomainError(
            "CAPABILITY_STORAGE_UNAVAILABLE",
            "Capability storage is temporarily unavailable",
            503,
        ) from exc


def confirm_commit(
    db: Session, plan: CapabilityCommitPlan, final_key: str, authentication=None
) -> dict[str, Any]:
    """CAS-confirm the finalized object reference and consume the one-time token."""

    consumed_at = datetime.now(UTC)
    claimed_id = db.scalar(
        update(CapabilityImport)
        .where(
            CapabilityImport.id == plan.import_id,
            CapabilityImport.state == "VALIDATED",
            CapabilityImport.storage_key == plan.source_key,
            CapabilityImport.expires_at > consumed_at,
        )
        .values(state="COMMITTED", storage_key=final_key, consumed_at=consumed_at)
        .returning(CapabilityImport.id)
        .execution_options(synchronize_session=False)
    )
    if claimed_id is None:
        db.expire_all()
        current = db.get(CapabilityImport, plan.import_id)
        winner_owns_object = (
            current is not None
            and current.state == "COMMITTED"
            and current.storage_key == final_key
        )
        if not winner_owns_object:
            register_rollback_action(db, lambda: get_artifact_store().delete(final_key))
        raise _reject("Import token is invalid, expired, or already consumed")
    # If the DB commit fails, the finalized object is not referenced and can be reclaimed.
    register_rollback_action(db, lambda: get_artifact_store().delete(final_key))
    db.expire_all()
    item = db.get(CapabilityImport, plan.import_id)
    if item is None:
        raise _reject("Import token is invalid, expired, or already consumed")
    for entry in item.preview_json.get("capabilities", []):
        key = str(entry.get("capability_key") or "")
        if is_builtin_capability(item.capability_type, key):
            installed = db.scalar(
                select(CapabilityPackage)
                .where(
                    CapabilityPackage.capability_type == item.capability_type,
                    CapabilityPackage.capability_key == key,
                )
                .with_for_update()
            )
            if installed is not None:
                require_user_managed(installed)
    published = publish_import(db, item)
    if authentication is not None:
        from flowweave.modules.catalog.application import mcp_authentication

        if len(published) != 1 or item.capability_type != "MCP":
            raise _reject("Authentication binding requires exactly one MCP")
        mcp_authentication.save(db, published[0].version.id, authentication)
    refresh_skill_collection_members(db, published)
    _keep_two_published_skills(db, published)
    if published:
        canonical_storage_key = published[0].blob.storage_key
        if canonical_storage_key != final_key:
            item.storage_key = canonical_storage_key
            register_commit_action(db, lambda: get_artifact_store().delete(final_key))
    for position, entry in enumerate(item.preview_json.get("capabilities", [])):
        normalized = cast(dict[str, Any], entry.get("normalized_config", {}))
        dependencies = normalized.get("dependencies")
        if isinstance(dependencies, dict) and dependencies:
            enqueue(
                db,
                task_type="BUILD_CAPABILITY_DEPENDENCIES",
                aggregate_type="CAPABILITY_IMPORT",
                aggregate_id=item.id,
                idempotency_key=f"build-capability-dependencies:{item.id}:{position}",
                payload={"position": position},
            )
    finish(db)
    capabilities = [
        {
            "capability_id": capability.version.id,
            "capability_type": capability.package.capability_type,
            "capability_key": capability.package.capability_key,
            "normalized_config": capability.runtime_config(),
        }
        for capability in published
    ]
    return {
        "id": item.id,
        "capability_type": item.capability_type,
        "filename": item.filename,
        "content_hash": item.content_hash,
        "storage_key": item.storage_key,
        "byte_size": item.byte_size,
        "preview": item.preview_json,
        "capabilities": capabilities,
        "committed_at": consumed_at.isoformat(),
    }


def _skill_versions(db: Session, package_id: str) -> list[CapabilityVersion]:
    return list(
        db.scalars(
            select(CapabilityVersion)
            .where(CapabilityVersion.package_id == package_id)
            .order_by(CapabilityVersion.version_no.desc())
        )
    )


def _replace_skill_selection_references(
    db: Session, package_id: str, current_version_id: str
) -> None:
    stale_ids = [
        version.id
        for version in _skill_versions(db, package_id)
        if version.id != current_version_id
    ]
    if not stale_ids:
        return
    for reference in db.scalars(
        select(AgentWorkspaceCapability).where(
            AgentWorkspaceCapability.capability_version_id.in_(stale_ids)
        )
    ):
        reference.capability_version_id = current_version_id
        current = db.get(CapabilityVersion, current_version_id)
        if current is not None:
            reference.digest = current.digest
    for schedule in db.scalars(select(AgentConversationSchedule)):
        configured = list(schedule.capability_version_ids_json or [])
        if not any(version_id in stale_ids for version_id in configured):
            continue
        schedule.capability_version_ids_json = [
            current_version_id if version_id in stale_ids else version_id
            for version_id in configured
        ]
    for directory in db.scalars(select(AgentWorkDirectory)):
        configured = list(directory.session_capability_ids_json or [])
        if not any(version_id in stale_ids for version_id in configured):
            continue
        directory.session_capability_ids_json = [
            current_version_id if version_id in stale_ids else version_id
            for version_id in configured
        ]


def _frozen_version_references(db: Session, version_id: str) -> bool:
    return bool(
        _node_context_references(db, version_id)
        or _conversation_references(db, version_id)
        or _automatic_run_references(db, version_id)
        or _governance_references(db, version_id)
    )


def _discard_version(db: Session, version: CapabilityVersion) -> None:
    package_id = version.package_id
    blob_id = version.blob_id
    db.delete(version)
    db.flush()
    if not db.scalar(
        select(func.count(CapabilityVersion.id)).where(CapabilityVersion.package_id == package_id)
    ):
        package = db.get(CapabilityPackage, package_id)
        if package is not None:
            db.delete(package)
    if db.scalar(
        select(func.count(CapabilityVersion.id)).where(CapabilityVersion.blob_id == blob_id)
    ):
        return
    blob = db.get(CapabilityBlob, blob_id)
    if blob is None:
        return
    import_uses_blob = db.scalar(
        select(CapabilityImport.id).where(CapabilityImport.storage_key == blob.storage_key).limit(1)
    )
    if import_uses_blob is not None:
        return
    storage_key = blob.storage_key
    db.delete(blob)
    if not storage_key.startswith("builtin://"):
        register_commit_action(db, lambda key=storage_key: get_artifact_store().delete(key))


def _keep_two_skill_versions(db: Session, package_id: str) -> None:
    versions = _skill_versions(db, package_id)
    if not versions:
        return
    current = next((version for version in versions if version.state == "PUBLISHED"), None)
    if current is None:
        return
    _replace_skill_selection_references(db, package_id, current.id)
    visible = [version for version in versions if version.state == "PUBLISHED"]
    for obsolete in visible[2:]:
        if _frozen_version_references(db, obsolete.id):
            obsolete.state = "RETIRED"
        else:
            _discard_version(db, obsolete)


def _keep_two_published_skills(db: Session, published: list[Any]) -> None:
    package_ids = {
        item.package.id
        for item in published
        if item.package.capability_type in {"SKILL", "CONTEXT"}
    }
    for package_id in package_ids:
        _keep_two_skill_versions(db, package_id)


def compare_skill_versions(db: Session, capability_id: str) -> dict[str, Any]:
    current = resolve_version(db, capability_id)
    if current.package.capability_type != "SKILL":
        raise DomainError("CAPABILITY_NOT_SKILL", "Only Skill versions can be compared", 422)
    previous = db.scalar(
        select(CapabilityVersion)
        .where(
            CapabilityVersion.package_id == current.package.id,
            CapabilityVersion.version_no < current.version.version_no,
            CapabilityVersion.state == "PUBLISHED",
        )
        .order_by(CapabilityVersion.version_no.desc())
        .limit(1)
    )
    if previous is None:
        raise DomainError(
            "SKILL_PREVIOUS_VERSION_UNAVAILABLE", "Skill has no previous version", 409
        )
    previous_source = read_skill_source(db, previous.id)
    current_source = read_skill_source(db, current.version.id)
    return {
        "previous": previous_source,
        "current": current_source,
        "diff": "".join(
            difflib.unified_diff(
                previous_source["content"].splitlines(keepends=True),
                current_source["content"].splitlines(keepends=True),
                fromfile="previous/SKILL.md",
                tofile="current/SKILL.md",
            )
        ),
    }


def rollback_skill_version(db: Session, capability_id: str) -> dict[str, Any]:
    current = resolve_version(db, capability_id)
    if current.package.capability_type not in {"SKILL", "CONTEXT"}:
        raise DomainError(
            "CAPABILITY_NOT_VERSIONED", "Only Skill and Context can be rolled back", 422
        )
    db.scalar(
        select(CapabilityPackage)
        .where(CapabilityPackage.id == current.package.id)
        .with_for_update()
    )
    versions = [
        version
        for version in _skill_versions(db, current.package.id)
        if version.state == "PUBLISHED"
    ]
    if not versions or versions[0].id != current.version.id:
        raise DomainError(
            "SKILL_ROLLBACK_CONFLICT",
            "只能回退当前版本。",
            409,
        )
    previous = next((version for version in versions[1:] if version.state == "PUBLISHED"), None)
    if previous is None:
        raise DomainError("SKILL_PREVIOUS_VERSION_UNAVAILABLE", "暂无上一版本可回退。", 409)
    _replace_skill_selection_references(db, current.package.id, previous.id)
    if _frozen_version_references(db, current.version.id):
        current.version.state = "RETIRED"
    else:
        _discard_version(db, current.version)
    finish(db)
    return next(item for item in list_versions(db) if item["id"] == previous.id)


def list_capabilities(db: Session) -> list[dict[str, Any]]:
    """List immutable repository versions; imports are source audit only."""

    return list_versions(db)


def list_user_configurable_capabilities(db: Session) -> list[dict[str, Any]]:
    """List only capabilities accepted by user-authored configurations."""

    return list_user_configurable_versions(db)


def read_skill_source(db: Session, capability_id: str) -> dict[str, Any]:
    published = resolve_version(db, capability_id)
    if published.package.capability_type != "SKILL":
        raise DomainError("CAPABILITY_NOT_EDITABLE", "Only Skill source can be edited", 422)
    normalized = published.version.normalized_config_json or {}
    skill_file = str(normalized.get("entry") or "")
    try:
        package = get_artifact_store().read(published.blob.storage_key)
        with zipfile.ZipFile(io.BytesIO(package)) as archive:
            content = archive.read(skill_file).decode("utf-8")
    except (FileNotFoundError, KeyError, UnicodeDecodeError, zipfile.BadZipFile) as exc:
        raise DomainError(
            "CAPABILITY_SOURCE_UNAVAILABLE", "Skill source is unavailable", 422
        ) from exc
    return {
        "id": capability_id,
        "capability_key": published.package.capability_key,
        "filename": published.version.source_filename,
        "entry": skill_file,
        "content": content,
    }


def read_skill_package(db: Session, capability_id: str) -> tuple[str, bytes]:
    """Return one Skill version as a standalone ZIP for download.

    A governed blob may be a multi-Skill bundle. Export only the directory
    that owns this version's entry ``SKILL.md`` and root it at the Skill's own
    folder, so editing it locally and uploading it again creates a new
    revision of exactly this Skill and never re-imports its bundle siblings.
    """

    published = resolve_version(db, capability_id)
    if published.package.capability_type == "CONTEXT":
        filename = published.version.source_filename
        suffix = PurePosixPath(filename).suffix or ".txt"
        try:
            content = get_artifact_store().read(published.blob.storage_key)
        except FileNotFoundError as exc:
            raise DomainError(
                "CAPABILITY_SOURCE_UNAVAILABLE", "Context package is unavailable", 422
            ) from exc
        return (
            f"{published.package.capability_key}-v{published.version.version_no}{suffix}",
            content,
        )
    if published.package.capability_type != "SKILL":
        raise DomainError(
            "CAPABILITY_NOT_DOWNLOADABLE", "Only Skill and Context can be downloaded", 422
        )
    normalized = published.version.normalized_config_json or {}
    entry = PurePosixPath(str(normalized.get("entry") or ""))
    if entry.name != "SKILL.md":
        raise DomainError("CAPABILITY_SOURCE_UNAVAILABLE", "Skill package is unavailable", 422)
    skill_root = entry.parent
    folder = skill_root.name or published.package.capability_key or "skill"
    output = io.BytesIO()
    try:
        package = get_artifact_store().read(published.blob.storage_key)
        with (
            zipfile.ZipFile(io.BytesIO(package)) as archive,
            zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as exported,
        ):
            for info in archive.infolist():
                member = PurePosixPath(info.filename)
                if info.is_dir() or (
                    skill_root.parts and member.parts[: len(skill_root.parts)] != skill_root.parts
                ):
                    continue
                relative = PurePosixPath(*member.parts[len(skill_root.parts) :])
                exported_info = copy(info)
                exported_info.filename = str(PurePosixPath(folder) / relative)
                exported.writestr(exported_info, archive.read(info))
    except (FileNotFoundError, KeyError, zipfile.BadZipFile) as exc:
        raise DomainError(
            "CAPABILITY_SOURCE_UNAVAILABLE", "Skill package is unavailable", 422
        ) from exc
    stem = published.package.capability_key or folder
    return f"{stem}-v{published.version.version_no}.zip", output.getvalue()


def read_context_source(db: Session, capability_id: str) -> dict[str, Any]:
    """Return Context text for read-only repository inspection."""

    published = resolve_version(db, capability_id)
    if published.package.capability_type != "CONTEXT":
        raise DomainError("CAPABILITY_NOT_CONTEXT", "Capability is not a Context", 422)
    normalized = published.version.normalized_config_json or {}
    if normalized.get("content_format") == "BUNDLE":
        content = str(normalized.get("text") or "").strip()
        if not content:
            raise DomainError(
                "CAPABILITY_SOURCE_UNAVAILABLE", "Context Bundle source is unavailable", 422
            )
    else:
        try:
            content = get_artifact_store().read(published.blob.storage_key).decode("utf-8")
        except (FileNotFoundError, UnicodeDecodeError) as exc:
            raise DomainError(
                "CAPABILITY_SOURCE_UNAVAILABLE", "Context source is unavailable", 422
            ) from exc
    return {
        "id": capability_id,
        "capability_key": published.package.capability_key,
        "filename": published.version.source_filename,
        "description": str(normalized.get("description") or ""),
        "content_format": str(normalized.get("content_format") or "TEXT"),
        "manifest": (
            normalized.get("manifest") if normalized.get("content_format") == "BUNDLE" else None
        ),
        "content": content,
    }


def read_mcp_source(db: Session, capability_id: str) -> dict[str, Any]:
    """Return one MCP's editable config and its frozen script payloads."""

    published = resolve_version(db, capability_id)
    if published.package.capability_type != "MCP":
        raise DomainError("CAPABILITY_NOT_EDITABLE", "Only MCP source can be edited", 422)
    normalized = dict(published.version.normalized_config_json or {})
    key = published.package.capability_key
    try:
        source = get_artifact_store().read(published.blob.storage_key)
        scripts: list[dict[str, str]] = []
        if zipfile.is_zipfile(io.BytesIO(source)):
            with zipfile.ZipFile(io.BytesIO(source)) as archive:
                raw = archive.read("config.json")
                prefix = str(normalized.get("script_archive_prefix") or "")
                for filename in normalized.get("script_files", []):
                    if not isinstance(filename, str) or not prefix:
                        continue
                    content = archive.read(f"{prefix}/{filename}")
                    scripts.append(
                        {
                            "server": key,
                            "filename": filename,
                            "content_base64": base64.b64encode(content).decode("ascii"),
                        }
                    )
        else:
            raw = source
        document = json.loads(raw.decode("utf-8"))
        roots = [name for name in ("mcpServers", "servers") if isinstance(document.get(name), dict)]
        if len(roots) != 1 or key not in document[roots[0]]:
            raise KeyError(key)
        content = json.dumps(
            {"mcpServers": {key: document[roots[0]][key]}}, ensure_ascii=False, indent=2
        )
    except (
        FileNotFoundError,
        KeyError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        zipfile.BadZipFile,
    ) as exc:
        raise DomainError(
            "CAPABILITY_SOURCE_UNAVAILABLE", "MCP source is unavailable", 422
        ) from exc
    return {
        "id": capability_id,
        "capability_key": key,
        "filename": published.version.source_filename,
        "content": content,
        "mcp_scripts": scripts,
    }


def prepare_skill_update(db: Session, capability_id: str, content: str) -> PreparedSkillUpdate:
    published = resolve_version(db, capability_id)
    return prepare_skill_files_update(
        db, capability_id, {"SKILL.md": content}, published.version.digest
    )


def prepare_skill_files_update(
    db: Session, capability_id: str, files: dict[str, str], expected_digest: str
) -> PreparedSkillUpdate:
    from flowweave.modules.catalog.application.capability_files import (
        PREVIEW_MAX_BYTES,
        package_files,
    )

    published, members = package_files(db, capability_id)
    if published.package.capability_type != "SKILL":
        raise DomainError("CAPABILITY_NOT_EDITABLE", "Only Skill source can be edited", 422)
    if expected_digest != published.version.digest:
        raise DomainError("CAPABILITY_SOURCE_CONFLICT", "能力包已更新，请重新打开后编辑。", 409)
    normalized = published.version.normalized_config_json or {}
    skill_file = str(normalized.get("entry") or "")
    root = PurePosixPath(skill_file).parent
    replacements: dict[str, bytes] = {}
    for path, text in files.items():
        if path not in members:
            raise DomainError("CAPABILITY_FILE_NOT_FOUND", "能力包中没有这个文件。", 404)
        data = members[path]
        try:
            if len(data) > PREVIEW_MAX_BYTES or b"\x00" in data:
                raise ValueError("File is not editable")
            data.decode("utf-8")
        except (UnicodeDecodeError, ValueError) as exc:
            raise DomainError(
                "CAPABILITY_FILE_NOT_EDITABLE", "该文件仅支持下载查看。", 422
            ) from exc
        if len(text.encode("utf-8")) > PREVIEW_MAX_BYTES:
            raise DomainError("CAPABILITY_FILE_TOO_LARGE", "编辑后的文本不能超过 1 MiB。", 422)
        if data != text.encode("utf-8"):
            replacements[str(root / path)] = text.encode("utf-8")
    if not replacements:
        raise DomainError("CAPABILITY_SOURCE_UNCHANGED", "Capability source has not changed", 422)
    try:
        source = get_artifact_store().read(published.blob.storage_key)
        output = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(source)) as archive,
            zipfile.ZipFile(output, "w") as revised,
        ):
            for info in archive.infolist():
                data = archive.read(info) if not info.is_dir() else b""
                data = replacements.get(info.filename.replace("\\", "/"), data)
                revised.writestr(info, data)
    except (FileNotFoundError, KeyError, OSError, zipfile.BadZipFile) as exc:
        raise DomainError(
            "CAPABILITY_SOURCE_UNAVAILABLE", "Skill source is unavailable", 422
        ) from exc
    payload = CapabilityValidateWrite(
        capability_type="SKILL",
        filename=published.version.source_filename,
        content_base64=base64.b64encode(output.getvalue()).decode("ascii"),
    )
    prepared = prepare_validation(payload)
    revised_entries = [
        candidate
        for candidate in cast(list[dict[str, Any]], prepared.preview.get("capabilities", []))
        if cast(dict[str, Any], candidate.get("normalized_config", {})).get("entry") == skill_file
    ]
    if len(revised_entries) != 1:
        raise DomainError(
            "CAPABILITY_SOURCE_INVALID",
            "Edited capability is not present in the validated package",
            422,
        )
    revised_key = str(revised_entries[0].get("capability_key") or "")
    original_key = published.package.capability_key
    if revised_key != original_key:
        raise DomainError(
            "CAPABILITY_IDENTITY_CHANGED",
            "Editing a capability cannot change its name",
            422,
            {"expected": original_key, "actual": revised_key},
        )
    preview = deepcopy(prepared.preview)
    preview["capabilities"] = revised_entries
    return PreparedSkillUpdate(
        capability_id=capability_id,
        expected_digest=published.version.digest,
        prepared=replace(prepared, preview=preview),
    )


def _require_current_mcp(
    db: Session, published: PublishedCapability, *, lock: bool = False
) -> None:
    require_user_managed(published.package)
    if lock:
        db.scalar(
            select(CapabilityPackage)
            .where(CapabilityPackage.id == published.package.id)
            .with_for_update()
        )
    latest = db.scalar(
        select(func.max(CapabilityVersion.version_no)).where(
            CapabilityVersion.package_id == published.package.id,
            CapabilityVersion.state == "PUBLISHED",
        )
    )
    if latest != published.version.version_no:
        raise DomainError("CAPABILITY_SOURCE_CONFLICT", "MCP 已有新版本，请重新打开后再编辑", 409)


def prepare_mcp_update(
    db: Session, capability_id: str, content: str, scripts: list[MCPScriptWrite]
) -> PreparedSkillUpdate:
    """Validate a revised single-server MCP and keep its immutable identity."""

    published = resolve_version(db, capability_id)
    require_user_configurable_capability(published)
    if published.package.capability_type != "MCP":
        raise DomainError("CAPABILITY_NOT_EDITABLE", "Only MCP source can be edited", 422)
    _require_current_mcp(db, published)
    payload = CapabilityValidateWrite(
        capability_type="MCP",
        filename=published.version.source_filename,
        content_base64=base64.b64encode(content.encode("utf-8")).decode("ascii"),
        mcp_scripts=scripts,
    )
    prepared = prepare_validation(payload)
    entries = cast(list[dict[str, Any]], prepared.preview.get("capabilities", []))
    if len(entries) != 1:
        raise DomainError("CAPABILITY_SOURCE_INVALID", "MCP editing requires one Server", 422)
    revised_key = str(entries[0].get("capability_key") or "")
    if revised_key != published.package.capability_key:
        raise DomainError(
            "CAPABILITY_IDENTITY_CHANGED",
            "Editing an MCP cannot change its Server name",
            422,
            {"expected": published.package.capability_key, "actual": revised_key},
        )
    if prepared.content_hash == published.blob.content_hash:
        raise DomainError("CAPABILITY_SOURCE_UNCHANGED", "Capability source has not changed", 422)
    return PreparedSkillUpdate(
        capability_id=capability_id,
        expected_digest=published.version.digest,
        prepared=replace(prepared, preview={**prepared.preview, "capabilities": entries}),
    )


def store_skill_update_source(update_plan: PreparedSkillUpdate) -> PreparedSkillUpdate:
    return replace(update_plan, prepared=store_validation_source(update_plan.prepared))


def finalize_skill_update_source(update_plan: PreparedSkillUpdate) -> str:
    temporary_key = update_plan.prepared.storage_key
    if temporary_key is None:
        raise RuntimeError("Capability update source was not stored")
    final_key = (
        f"capability-imports/{update_plan.prepared.content_hash[:2]}/"
        f"{update_plan.prepared.content_hash}-{update_plan.capability_id}-"
        f"{update_plan.prepared.token_digest[:12]}"
    )
    try:
        return get_artifact_store().finalize(temporary_key, final_key)
    except FileNotFoundError as exc:
        raise DomainError(
            "CAPABILITY_SOURCE_UNAVAILABLE", "Capability source is unavailable", 422
        ) from exc
    except OSError as exc:
        raise DomainError(
            "CAPABILITY_STORAGE_UNAVAILABLE",
            "Capability storage is temporarily unavailable",
            503,
        ) from exc


def confirm_skill_update(
    db: Session, update_plan: PreparedSkillUpdate, final_key: str
) -> dict[str, Any]:
    """Publish a new immutable Skill version without rebinding consumers."""

    register_rollback_action(db, lambda: get_artifact_store().delete(final_key))
    package_id = db.scalar(
        select(CapabilityVersion.package_id).where(
            CapabilityVersion.id == update_plan.capability_id
        )
    )
    if package_id is not None:
        db.scalar(
            select(CapabilityPackage).where(CapabilityPackage.id == package_id).with_for_update()
        )
    baseline = db.scalar(
        select(CapabilityVersion)
        .where(CapabilityVersion.id == update_plan.capability_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        baseline is None
        or baseline.state != "PUBLISHED"
        or baseline.digest != update_plan.expected_digest
    ):
        raise DomainError(
            "CAPABILITY_SOURCE_CONFLICT",
            "Capability source changed while it was being edited",
            409,
        )
    latest = db.scalar(
        select(CapabilityVersion)
        .where(
            CapabilityVersion.package_id == baseline.package_id,
            CapabilityVersion.state == "PUBLISHED",
        )
        .order_by(CapabilityVersion.version_no.desc())
        .limit(1)
    )
    if latest is None or latest.id != baseline.id:
        raise DomainError("CAPABILITY_SOURCE_CONFLICT", "能力包已有新版本，请重新打开后编辑。", 409)
    now = datetime.now(UTC)
    imported = CapabilityImport(
        token_digest=update_plan.prepared.token_digest,
        capability_type="SKILL",
        filename=update_plan.prepared.filename,
        content_hash=update_plan.prepared.content_hash,
        storage_key=final_key,
        byte_size=len(update_plan.prepared.content),
        preview_json=update_plan.prepared.preview,
        state="COMMITTED",
        expires_at=update_plan.prepared.expires_at,
        consumed_at=now,
    )
    db.add(imported)
    db.flush()
    published = publish_import(db, imported)
    refresh_skill_collection_members(db, published)
    _keep_two_published_skills(db, published)
    if len(published) != 1:
        raise DomainError("CAPABILITY_SOURCE_INVALID", "Capability source is invalid", 422)
    revised = published[0]
    if revised.package.id != baseline.package_id:
        raise DomainError(
            "CAPABILITY_IDENTITY_CHANGED",
            "Editing a capability cannot change its identity",
            422,
        )
    normalized = revised.version.normalized_config_json or {}
    if normalized.get("dependencies"):
        enqueue(
            db,
            task_type="BUILD_CAPABILITY_DEPENDENCIES",
            aggregate_type="CAPABILITY_IMPORT",
            aggregate_id=imported.id,
            idempotency_key=f"build-capability-dependencies:{imported.id}:0",
            payload={"position": 0},
        )
    revised_id = revised.version.id
    finish(db)
    return next(item for item in list_versions(db) if item["id"] == revised_id)


def confirm_mcp_update(
    db: Session, update_plan: PreparedSkillUpdate, final_key: str, authentication=None
) -> dict[str, Any]:
    """Publish one revised MCP version without rebinding existing consumers."""

    register_rollback_action(db, lambda: get_artifact_store().delete(final_key))
    _require_current_mcp(db, resolve_version(db, update_plan.capability_id), lock=True)
    baseline = db.scalar(
        select(CapabilityVersion)
        .where(CapabilityVersion.id == update_plan.capability_id)
        .with_for_update()
    )
    if (
        baseline is None
        or baseline.state != "PUBLISHED"
        or baseline.digest != update_plan.expected_digest
    ):
        raise DomainError(
            "CAPABILITY_SOURCE_CONFLICT",
            "Capability source changed while it was being edited",
            409,
        )
    imported = CapabilityImport(
        token_digest=update_plan.prepared.token_digest,
        capability_type="MCP",
        filename=update_plan.prepared.filename,
        content_hash=update_plan.prepared.content_hash,
        storage_key=final_key,
        byte_size=len(update_plan.prepared.content),
        preview_json=update_plan.prepared.preview,
        state="COMMITTED",
        expires_at=update_plan.prepared.expires_at,
        consumed_at=datetime.now(UTC),
    )
    db.add(imported)
    db.flush()
    published = publish_import(db, imported)
    if len(published) != 1 or published[0].package.id != baseline.package_id:
        raise DomainError(
            "CAPABILITY_IDENTITY_CHANGED", "Editing an MCP cannot change its identity", 422
        )
    if published[0].version.version_no <= baseline.version_no:
        raise DomainError(
            "CAPABILITY_SOURCE_UNCHANGED", "配置已存在于历史版本，请修改后再发布", 422
        )
    revised_id = published[0].version.id
    if authentication is not None:
        from flowweave.modules.catalog.application import mcp_authentication

        mcp_authentication.save(db, revised_id, authentication)
    finish(db)
    return next(item for item in list_versions(db) if item["id"] == revised_id)


def process_dependency_build(db: Session, import_id: str, position: int) -> None:
    """Build a pinned dependency bundle without holding a database transaction."""

    source_version = db.scalar(
        select(CapabilityVersion).where(
            CapabilityVersion.source_import_id == import_id,
            CapabilityVersion.source_position == position,
        )
    )
    if source_version is None or source_version.state != "PUBLISHED":
        raise RuntimeError("Capability version is unavailable")
    source = resolve_version(db, source_version.id)
    normalized = dict(source.version.normalized_config_json or {})
    raw_dependencies = normalized.get("dependencies")
    dependencies = (
        cast(dict[str, dict[str, str]], raw_dependencies)
        if isinstance(raw_dependencies, dict)
        else {}
    )
    if not dependencies:
        return
    if normalized.get("dependency_build_state") == "READY":
        return
    source_digest = source.version.digest

    # The builder can access package registries, so close the database transaction first.
    # Its container receives only this validated manifest and never application credentials.
    db.rollback()
    bundle = get_dependency_builder().build(dependencies)
    digest = hashlib.sha256(bundle.content).hexdigest()
    storage_key = f"capability-dependencies/{digest[:2]}/{digest}.zip"
    try:
        get_artifact_store().put(storage_key, bundle.content)
        current_version = db.get(CapabilityVersion, source.version.id)
        if (
            current_version is None
            or current_version.state != "PUBLISHED"
            or current_version.digest != source_digest
        ):
            raise RuntimeError("Capability version disappeared during dependency build")
        current = resolve_version(db, current_version.id)
        current_normalized = dict(current.version.normalized_config_json or {})
        if current_normalized.get("dependencies") != dependencies:
            raise RuntimeError("Capability dependencies changed during build")
        current_normalized.update(
            {
                "dependency_build_state": "READY",
                "dependency_storage_key": storage_key,
                "dependency_content_hash": digest,
                "dependency_manifest": bundle.manifest,
            }
        )
        current_normalized.pop("dependency_build_error", None)
        _derived, created = publish_dependency_build(db, current, current_normalized)
        if created:
            register_rollback_action(db, lambda: get_artifact_store().delete(storage_key))
        finish(db)
    except BaseException:
        if not db.in_transaction():
            get_artifact_store().delete(storage_key)
        raise


def _workspace_references(db: Session, capability_version_id: str) -> list[dict[str, str]]:
    rows = db.execute(
        select(AgentWorkspace.id, AgentWorkspace.display_name)
        .join(
            AgentWorkspaceCapability,
            AgentWorkspaceCapability.workspace_id == AgentWorkspace.id,
        )
        .where(AgentWorkspaceCapability.capability_version_id == capability_version_id)
        .order_by(AgentWorkspace.display_name, AgentWorkspace.id)
    ).all()
    return [{"id": workspace_id, "name": name} for workspace_id, name in rows]


def _node_context_references(db: Session, capability_version_id: str) -> list[dict[str, str]]:
    rows = db.execute(
        select(NodeAsset.id, NodeAsset.name)
        .join(NodeContextCapability, NodeContextCapability.node_asset_id == NodeAsset.id)
        .where(NodeContextCapability.capability_version_id == capability_version_id)
        .order_by(NodeAsset.name, NodeAsset.id)
    ).all()
    return [{"id": node_id, "name": name} for node_id, name in rows]


def _conversation_references(db: Session, capability_version_id: str) -> list[dict[str, str]]:
    from flowweave.modules.agent_sessions.application.capability_snapshots import (
        ensure_snapshot,
        read_snapshot,
    )

    # Freeze/verify every visible session before allowing catalog removal. A
    # missing or corrupt bundle retains the existing protection, never upgrades
    # silently to a newer catalog version.
    registrations = db.scalars(
        select(AgentConversationCapability)
        .where(AgentConversationCapability.capability_version_id == capability_version_id)
        .with_for_update()
    ).all()
    protected_ids = []
    for registration in registrations:
        try:
            ensure_snapshot(db, registration)
        except (DomainError, OSError, ValueError):
            protected_ids.append(registration.binding_id)
    if not protected_ids:
        # Catalog data is shared, sessions are private. Other users' legacy
        # registrations must also be verified before shared bytes disappear.
        # Return no private IDs/titles across the tenant boundary.
        from flowweave.modules.users.application.security import (
            current_user_id,
            tenant_bypass,
        )

        with tenant_bypass():
            other_registrations = db.scalars(
                select(AgentConversationCapability)
                .where(
                    AgentConversationCapability.capability_version_id == capability_version_id,
                    AgentConversationCapability.owner_user_id != current_user_id(),
                )
                .with_for_update()
            ).all()
            for registration in other_registrations:
                try:
                    # Read-only: never backfill or mutate another user's row
                    # inside a catalog request. Missing snapshots fail closed.
                    read_snapshot(registration)
                except (DomainError, OSError, ValueError, TypeError, KeyError):
                    return [{"id": capability_version_id, "name": "能力快照迁移或校验尚未完成"}]
        return []
    rows = db.execute(
        select(AgentConversationBinding.id, AgentConversationBinding.display_title)
        .join(
            AgentConversationCapability,
            AgentConversationCapability.binding_id == AgentConversationBinding.id,
        )
        .where(
            AgentConversationCapability.capability_version_id == capability_version_id,
            AgentConversationBinding.id.in_(protected_ids),
        )
        .order_by(AgentConversationBinding.created_at, AgentConversationBinding.id)
    ).all()
    return [
        {"id": binding_id, "name": title or f"会话 {binding_id[:8]}"} for binding_id, title in rows
    ]


def _automatic_run_references(db: Session, capability_version_id: str) -> list[dict[str, str]]:
    """Find editable or frozen automatic plans that retain this version."""

    references: list[dict[str, str]] = []
    for run in db.scalars(
        select(FlowRun)
        .where(FlowRun.run_mode == "AUTOMATIC")
        .order_by(FlowRun.started_at, FlowRun.id)
    ):
        raw_nodes_value: object = (run.automation_plan_json or {}).get("node_plans") or {}
        if not isinstance(raw_nodes_value, dict):
            continue
        raw_nodes = cast(dict[object, object], raw_nodes_value)
        node_keys: list[str] = []
        for node_key, raw_plan_value in raw_nodes.items():
            if not isinstance(raw_plan_value, dict):
                continue
            raw_plan = cast(dict[str, object], raw_plan_value)
            preset_value = raw_plan.get("agent_preset")
            if not isinstance(preset_value, dict):
                continue
            preset = cast(dict[str, object], preset_value)
            version_ids = preset.get("capability_version_ids")
            if not isinstance(version_ids, list):
                continue
            if capability_version_id in {str(value) for value in cast(list[object], version_ids)}:
                node_keys.append(str(node_key))
        node_keys.sort()
        if node_keys:
            references.append({"id": run.id, "name": run.name, "node_keys": ",".join(node_keys)})
    return references


def _detach_collection_members(
    db: Session, capability_version_ids: list[str]
) -> dict[str, list[str]]:
    """Remove deleted versions from logical Skill collection shortcuts.

    Collections are selection templates, not runtime consumers.  Keeping a
    deleted immutable version in one would turn a harmless Skill deletion into
    a foreign-key conflict and leave an unusable shortcut behind.
    """

    if not capability_version_ids:
        return {"updated": [], "deleted": []}
    collection_rows = db.execute(
        select(CapabilityCollection.id, CapabilityCollection.name)
        .join(
            CapabilityCollectionItem,
            CapabilityCollectionItem.collection_id == CapabilityCollection.id,
        )
        .where(CapabilityCollectionItem.capability_version_id.in_(capability_version_ids))
        .order_by(CapabilityCollection.name, CapabilityCollection.id)
    ).all()
    collection_names = {collection_id: name for collection_id, name in collection_rows}
    if not collection_names:
        return {"updated": [], "deleted": []}

    db.execute(
        delete(CapabilityCollectionItem).where(
            CapabilityCollectionItem.capability_version_id.in_(capability_version_ids)
        )
    )
    db.flush()

    updated: list[str] = []
    deleted: list[str] = []
    for collection_id, name in collection_names.items():
        has_members = db.scalar(
            select(CapabilityCollectionItem.id)
            .where(CapabilityCollectionItem.collection_id == collection_id)
            .limit(1)
        )
        if has_members is None:
            collection = db.get(CapabilityCollection, collection_id)
            if collection is not None:
                db.delete(collection)
            deleted.append(name)
        else:
            updated.append(name)
    return {"updated": updated, "deleted": deleted}


def _governance_references(db: Session, capability_version_id: str) -> list[dict[str, str]]:
    """Return durable governance records that must outlive their capability target."""

    references: list[dict[str, str]] = []
    for model, relation in (
        (MCPOAuthSecretReference, "MCP_OAUTH_SECRET"),
        (MCPOAuthAuthorization, "MCP_OAUTH_AUTHORIZATION"),
        (PluginSourceResolution, "PLUGIN_SOURCE"),
    ):
        ids = db.scalars(
            select(model.id).where(model.capability_version_id == capability_version_id)
        ).all()
        references.extend({"id": item_id, "relation": relation} for item_id in ids)
    return references


def _detach_workspace_defaults(db: Session, version_ids: list[str]) -> None:
    """Remove selection defaults atomically with shared catalog deletion.

    This touches only future-session choices, never frozen conversation inputs.
    Catalog deletion is shared, so remove matching defaults for every owner;
    no private configuration is returned to the requester.
    """
    if not version_ids:
        return
    from flowweave.modules.users.application.security import tenant_bypass

    removed = set(version_ids)
    with tenant_bypass():
        db.execute(
            delete(AgentWorkspaceCapability).where(
                AgentWorkspaceCapability.capability_version_id.in_(version_ids)
            )
        )
        for directory in db.scalars(
            select(AgentWorkDirectory)
            .where(AgentWorkDirectory.workspace_id.is_not(None))
            .with_for_update()
        ):
            configured = directory.session_capability_ids_json
            if configured is not None and removed.intersection(configured):
                directory.session_capability_ids_json = [
                    version for version in configured if version not in removed
                ]
        # Flush under the same privileged scope; normal tenant write guards
        # must remain enabled everywhere else in the request.
        db.flush()


def delete_capabilities(db: Session, capability_ids: list[str]) -> dict[str, Any]:
    from flowweave.modules.agent_sessions.application.capability_snapshots import (
        lock_catalog_version,
    )

    unique_ids = list(dict.fromkeys(capability_ids))
    blocked: list[dict[str, Any]] = []
    deletable: list[CapabilityVersion] = []
    for capability_id in unique_ids:
        lock_catalog_version(db, capability_id)
        published = resolve_version(db, capability_id)
        if is_builtin_capability(
            published.package.capability_type, published.package.capability_key
        ):
            blocked.append(
                {
                    "id": capability_id,
                    "name": published.package.capability_key,
                    "relation": "BUILTIN_CAPABILITY",
                }
            )
            continue
        nodes = _node_context_references(db, capability_id)
        conversations = _conversation_references(db, capability_id)
        automatic_runs = _automatic_run_references(db, capability_id)
        governance = _governance_references(db, capability_id)
        if nodes or conversations or automatic_runs or governance:
            reference: dict[str, Any] = {
                "id": capability_id,
                "name": published.package.capability_key,
                "relation": (
                    "NODE_CONTEXT"
                    if nodes
                    else "AUTOMATIC_RUN"
                    if automatic_runs
                    else "AGENT_CONVERSATION"
                    if conversations
                    else "CAPABILITY_GOVERNANCE"
                ),
                "workspaces": [],
                "nodes": nodes,
                "conversations": conversations,
                "automatic_runs": automatic_runs,
            }
            if governance:
                reference["governance"] = governance
            blocked.append(reference)
        else:
            deletable.append(published.version)

    collection_changes = _detach_collection_members(db, [version.id for version in deletable])
    _detach_workspace_defaults(db, [version.id for version in deletable])
    deleted_ids: list[str] = []
    for version in deletable:
        version_id = version.id
        package_id = version.package_id
        blob_id = version.blob_id
        db.delete(version)
        db.flush()
        deleted_ids.append(version_id)

        if not db.scalar(
            select(func.count(CapabilityVersion.id)).where(
                CapabilityVersion.package_id == package_id
            )
        ):
            package = db.get(CapabilityPackage, package_id)
            if package is not None:
                db.delete(package)

        if not db.scalar(
            select(func.count(CapabilityVersion.id)).where(CapabilityVersion.blob_id == blob_id)
        ):
            blob = db.get(CapabilityBlob, blob_id)
            if blob is not None:
                import_uses_blob = db.scalar(
                    select(CapabilityImport.id)
                    .where(CapabilityImport.storage_key == blob.storage_key)
                    .limit(1)
                )
                if import_uses_blob is None:
                    storage_key = blob.storage_key
                    db.delete(blob)
                    if not storage_key.startswith("builtin://"):
                        register_commit_action(
                            db, lambda key=storage_key: get_artifact_store().delete(key)
                        )
    finish(db)
    return {
        "deleted_ids": deleted_ids,
        "blocked": blocked,
        "collection_changes": collection_changes,
    }
