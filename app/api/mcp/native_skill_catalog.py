from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from yaml.events import AliasEvent

from app.auth.pat_resolver import resolve_token_to_user
from app.instance_config import get_value
from app.switches import switch_value
from app.utils import get_marketplaces_dir, get_store_dir
from src.audit_helpers import identity_for_audit
from src.marketplace_filter import (
    STORE_MARKETPLACE_ID,
    _entries_for_grant_keys,
    resolve_user_marketplace,
)
from src.repositories import store_entities_repo

_SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_COMPONENT = re.compile(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,127}")
_REVISION = re.compile(r"[a-f0-9]{64}")
_FILE_LIMIT = 100_000
_SKILL_LIMIT = 400_000
_HEADER_LIMIT = 16_384
_ENTRY_LIMIT = 64
_MAX_DEPTH = 6
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

SKILL_URI_PREFIX = "skill://agnes/"

SkillIdentity = tuple[str, str, str]
_PackageRoot = tuple[str, str, Path, Path]


@dataclass(frozen=True)
class NativeSkillFile:
    uri: str
    digest: str
    text: str
    size: int


@dataclass(frozen=True)
class NativeSkill:
    marketplace: str
    plugin: str
    name: str
    revision: str
    uri: str
    frontmatter: dict[str, Any]
    files: tuple[NativeSkillFile, ...]

    @property
    def approval_key(self) -> str:
        return f"{self.marketplace}/{self.plugin}/{self.name}@{self.revision}"


def _valid_name(name: str) -> bool:
    return len(name) <= 64 and _SKILL_NAME.fullmatch(name) is not None


def _approval_identity(key: str) -> SkillIdentity | None:
    namespace, separator, revision = key.rpartition("@")
    parts = namespace.split("/")
    if not separator or _REVISION.fullmatch(revision) is None or len(parts) != 3:
        return None
    marketplace, plugin, name = parts
    if not (_COMPONENT.fullmatch(marketplace) and _COMPONENT.fullmatch(plugin) and _valid_name(name)):
        return None
    return marketplace, plugin, name


def valid_native_skill_approval(key: str) -> bool:
    return _approval_identity(key) is not None


def native_skill_approvals() -> frozenset[str]:
    value = get_value("mcp", "native_skill_approvals", default=[])
    if not isinstance(value, list):
        return frozenset()
    return frozenset(key for key in value if isinstance(key, str) and valid_native_skill_approval(key))


@contextmanager
def _directory(path: str, parent: int) -> Iterator[int]:
    fd = os.open(path, _DIRECTORY_FLAGS, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _package_directory(base: Path, plugin: Path) -> Iterator[int]:
    relative = plugin.relative_to(base) / "skills"
    if ".." in relative.parts:
        raise ValueError("Invalid skill source")
    fd = os.open(base.resolve(), _DIRECTORY_FLAGS)
    try:
        for directory in relative.parts:
            child = os.open(directory, _DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _read_markdown(parent: int, name: str) -> bytes:
    if not name.lower().endswith(".md"):
        raise ValueError("Native MCP skills only support Markdown files")
    fd = os.open(name, _FILE_FLAGS, dir_fd=parent)
    try:
        metadata = os.fstat(fd)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o111:
            raise ValueError("Expected a non-executable regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(_FILE_LIMIT + 1)
    finally:
        os.close(fd)
    if len(data) > _FILE_LIMIT or b"\0" in data:
        raise ValueError("Invalid Markdown file")
    return data


def _collect_files(directory: int) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    count = total = 0

    def visit(parent: int, components: tuple[str, ...]) -> None:
        nonlocal count, total
        with os.scandir(parent) as entries:
            for entry in entries:
                count += 1
                path = (*components, entry.name)
                if count > _ENTRY_LIMIT or len(path) > _MAX_DEPTH or not _COMPONENT.fullmatch(entry.name):
                    raise ValueError("Unsupported skill directory")
                if entry.is_dir(follow_symlinks=False):
                    with _directory(entry.name, parent) as child:
                        visit(child, path)
                    continue
                if entry.name.lower() == "skill.md" and path != ("SKILL.md",):
                    raise ValueError("Nested skill packages are unsupported")
                data = _read_markdown(parent, entry.name)
                total += len(data)
                if total > _SKILL_LIMIT:
                    raise ValueError("Skill exceeds size limit")
                files["/".join(path)] = data

    visit(directory, ())
    return files


def _metadata(markdown: str, name: str) -> dict[str, Any]:
    opening, _, remainder = markdown.partition("\n")
    if opening.rstrip("\r") != "---":
        raise ValueError("Missing YAML frontmatter")
    prefix = remainder[:_HEADER_LIMIT]
    closing = re.search(r"^---\r?$", prefix, re.MULTILINE)
    if closing is None or not _valid_name(name):
        raise ValueError("Invalid YAML frontmatter or skill name")
    header = prefix[: closing.start()]
    if any(isinstance(event, AliasEvent) for event in yaml.parse(header)):
        raise ValueError("YAML aliases are unsupported")
    metadata = yaml.safe_load(header)
    if not isinstance(metadata, dict) or metadata.get("name") != name:
        raise ValueError("Skill name must match its directory")
    description = metadata.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise ValueError("An Agent Skills description is required")
    if {"allowed-tools", "hooks"} & metadata.keys():
        raise ValueError("Skill frontmatter may not grant permissions or define hooks")
    encoded = json.dumps(metadata, allow_nan=False, sort_keys=True)
    if json.loads(encoded) != metadata:
        raise ValueError("Frontmatter must preserve its JSON values")
    return metadata


def _read_release(marketplace: str, plugin: str, parent: int, name: str) -> NativeSkill | None:
    if not _valid_name(name):
        return None
    try:
        with _directory(name, parent) as directory:
            files = _collect_files(directory)
        metadata = _metadata(files["SKILL.md"].decode("utf-8"), name)
        digests = {path: hashlib.sha256(raw).hexdigest() for path, raw in sorted(files.items())}
        revision = hashlib.sha256(json.dumps(digests, separators=(",", ":")).encode()).hexdigest()
        prefix = f"{SKILL_URI_PREFIX}{marketplace}/{plugin}/{revision}/{name}"
        resources = tuple(
            NativeSkillFile(
                uri=f"{prefix}/{path}",
                digest=f"sha256:{digest}",
                text=files[path].decode("utf-8"),
                size=len(files[path]),
            )
            for path, digest in digests.items()
        )
    except (OSError, KeyError, ValueError, TypeError, RecursionError, yaml.YAMLError):
        return None
    return NativeSkill(marketplace, plugin, name, revision, f"{prefix}/SKILL.md", metadata, resources)


def _package_roots(entries: list[dict]) -> Iterator[_PackageRoot]:
    marketplaces = get_marketplaces_dir()
    store = get_store_dir()
    for entry in entries:
        source = entry.get("source", "marketplace")
        directory = entry.get("plugin_dir")
        if source == "store-bundle":
            for entity_id, bundle in zip(entry["bundle_entity_ids"], entry["bundle_dirs"], strict=True):
                if _COMPONENT.fullmatch(entity_id):
                    yield STORE_MARKETPLACE_ID, entity_id, store, bundle
        elif source == "store" and directory is not None and _COMPONENT.fullmatch(entry["entity_id"]):
            yield STORE_MARKETPLACE_ID, entry["entity_id"], store, directory
        elif source == "marketplace" and directory is not None:
            marketplace, plugin = entry["marketplace_id"], entry["original_name"]
            if _COMPONENT.fullmatch(marketplace) and _COMPONENT.fullmatch(plugin):
                yield marketplace, plugin, marketplaces, directory


def _releases(entries: list[dict], identities: set[SkillIdentity]) -> Iterator[NativeSkill]:
    by_plugin: dict[tuple[str, str], list[str]] = {}
    for marketplace, plugin, name in sorted(identities):
        by_plugin.setdefault((marketplace, plugin), []).append(name)
    for marketplace, plugin, base, directory in _package_roots(entries):
        names = by_plugin.get((marketplace, plugin))
        if names is None:
            continue
        try:
            with _package_directory(base, directory) as parent:
                for name in names:
                    skill = _read_release(marketplace, plugin, parent, name)
                    if skill is not None:
                        yield skill
        except (OSError, ValueError):
            continue


def native_skill_release(principal: Any, identity: SkillIdentity) -> NativeSkill | None:
    entries = resolve_user_marketplace(
        None, principal, fingerprint_bundle=False, materialize_required_store_installs=False
    )
    return next(_releases(entries, {identity}), None)


def native_skill_release_for_admin(marketplace: str, plugin: str, name: str, *, admin: dict) -> NativeSkill | None:
    if not (_COMPONENT.fullmatch(marketplace) and _COMPONENT.fullmatch(plugin) and _valid_name(name)):
        return None
    if marketplace == STORE_MARKETPLACE_ID:
        from app.api.store import _entity_review_blocked, admin_reads_entity
        from app.services.library_sharing import current_share_group_ids

        entity = store_entities_repo().get(plugin)
        if entity is None:
            return None
        visibility = entity.get("visibility_status")
        if visibility != "approved" and not (
            visibility == "hidden"
            and admin_reads_entity(entity, admin)
            and current_share_group_ids("store_entity", plugin)
            and not _entity_review_blocked(entity)
        ):
            return None
        entries = [{"source": "store", "entity_id": plugin, "plugin_dir": get_store_dir() / plugin / "plugin"}]
    else:
        entries = _entries_for_grant_keys(frozenset({f"{marketplace}/{plugin}"}))
    return next(_releases(entries, {(marketplace, plugin, name)}), None)


def _resource_approval_key(uri: str) -> str | None:
    if not uri.startswith(SKILL_URI_PREFIX):
        return None
    parts = uri.removeprefix(SKILL_URI_PREFIX).split("/", 4)
    if len(parts) != 5:
        return None
    marketplace, plugin, revision, name, path = parts
    components = path.split("/")
    if len(components) > _MAX_DEPTH or not all(_COMPONENT.fullmatch(component) for component in components):
        return None
    return f"{marketplace}/{plugin}/{name}@{revision}"


def resolve_native_skills(token: str, *, uri: str | None = None) -> tuple[str | None, tuple[NativeSkill, ...]]:
    principal, _ = resolve_token_to_user(None, token)
    if principal is None:
        return None, ()
    actor, _ = identity_for_audit(principal)
    approvals = native_skill_approvals()
    if uri is not None:
        approval = _resource_approval_key(uri)
        approvals = frozenset({approval}) if approval and approval in approvals else frozenset()
    if not approvals or not switch_value("mcp_native_skills"):
        return actor, ()
    identities = {identity for key in approvals if (identity := _approval_identity(key)) is not None}
    entries = resolve_user_marketplace(
        None, principal, fingerprint_bundle=False, materialize_required_store_installs=False
    )
    approved = {skill.uri: skill for skill in _releases(entries, identities) if skill.approval_key in approvals}
    return actor, tuple(approved[uri] for uri in sorted(approved))
