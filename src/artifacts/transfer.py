from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, BinaryIO, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_serializer,
)

from src.artifacts.errors import ArtifactError, TooLarge

FORMAT_NAME = "agnes-artifact-export"
SCHEMA_VERSION = 3
LEGACY_SCHEMA_VERSION = 2
_LEGACY_LINK_KINDS = {"collection_member": "space_member", "collection_member_of": "space_member_of"}
MANIFEST_NAME = ".agnes/manifest.json"
LEGACY_MANIFEST_NAME = "manifest.json"
HISTORY_ROOT = ".agnes/history"
TRASH_ROOT = ".agnes/trash"
HOME_PAGE_ID = "home"
README_NAME = "README.md"
COMMENTS_NAME = "Comments.md"
DECISIONS_NAME = "Decisions.md"
SCOPES = ("history", "current")
KNOWN_CAPABILITIES: frozenset[str] = frozenset(
    {"properties", "assets", "asset_names", "page_tree", "original_dates", "origin", "next_version", "open_as"}
)
ASSET_ROOT = "assets"
ASSET_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "audio/mpeg": "mp3",
    "audio/ogg": "ogg",
}
DEFAULT_MAX_ASSET_BYTES = 209715200
MAX_HTML_BYTES_CEILING = 104857600
PAGE_SIZE_HINT = "split the document, or ask an admin to raise artifacts.limits.max_html_bytes in /admin/server-config"
_ASSET_PATH = re.compile(r"assets/([0-9a-f]{64})\.[a-z0-9]{1,5}")
MAX_MANIFEST_BYTES = 128 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_ENTRIES = 100_000
MAX_PATH_CHARS = 255
MAX_PATH_BYTES = 512
MAX_COMPONENT_BYTES = 255
JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
READ_CHUNK = 1 << 20

EXCLUDED: tuple[str, ...] = (
    "sharing_grants",
    "share_link",
    "password",
    "webhooks",
    "reads",
    "visits",
    "follows",
    "watches",
    "events",
    "notifications",
    "mentions",
    "data_snapshots",
    "working_copies",
    "access_requests",
    "invitations",
    "agent_content_grants",
    "user_tags",
    "code_review_state",
    "metric_usage",
    "report_actions",
    "agent_bindings",
    "action_seals",
    "action_runs",
    "chat_agent",
    "expiry_reminder_agent",
    "creator_context",
    "data_identity",
    "remote_query_permission",
    "refresh_config",
    "publish_tokens",
    "share_generations",
    "user_group_agent_ids_and_emails",
    "queries_metrics",
    "actions",
    "expires_at",
    "expiry_reminder_days",
    "chat_enabled",
    "chat_suggested_questions",
    "public_snapshot_allowed",
    "readership_enabled",
    "data_mode",
    "certified_usage",
    "data_generations",
)

_TEXT_ROLES = ("html", "source", "queries")
_COVER_PATH = r"cover\.[a-z0-9]{1,5}"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
ALIAS_FORMAT = re.compile(r"ap_[0-9a-f]{32}")
MAX_PAGE_ALIASES = 256
_ALLOWED_COMPRESSION = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)

Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ArchiveInvalid(ArtifactError):
    def __init__(
        self, message: str, *, reason: str = "invalid", member: str | None = None, hint: str | None = None
    ) -> None:
        extra: dict[str, Any] = {"reason": reason}
        if member is not None:
            extra["member"] = member
        super().__init__("archive_invalid", 422, message, hint=hint, extra=extra)
        self.reason = reason
        self.member = member


class UnsupportedSchema(ArchiveInvalid):
    def __init__(self, message: str) -> None:
        ArtifactError.__init__(
            self,
            "unsupported_schema",
            422,
            message,
            hint="re-export from the source instance",
            extra={"reason": "unsupported_schema", "member": MANIFEST_NAME},
        )
        self.reason = "unsupported_schema"
        self.member = MANIFEST_NAME


class EditedProjection(ArchiveInvalid):
    def __init__(self, paths: list[str]) -> None:
        ArtifactError.__init__(
            self,
            "edited_projection",
            422,
            "the reading files were edited; Agnes restores from the history, re-export or remove the edits",
            hint="re-export the artifact, or put the listed files back as the export wrote them",
            extra={"reason": "edited_projection", "paths": paths[:50], "count": len(paths)},
        )
        self.reason = "edited_projection"
        self.member = paths[0] if paths else None
        self.paths = paths


class ExportIncomplete(ArtifactError):
    def __init__(self, message: str, *, reason: str, hint: str | None = None) -> None:
        super().__init__("export_incomplete", 409, message, hint=hint, extra={"reason": reason})
        self.reason = reason


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class FileRef(_Model):
    path: str
    sha256: Sha256
    size: int = Field(ge=0)


class Provenance(_Model):
    author_name: str | None = None
    created_at: AwareDatetime | None = None
    original_id: str | None = None


class ImportedFrom(_Model):
    export_id: str
    base_url: str
    artifact_id: str
    exported_at: AwareDatetime


class SourceInfo(_Model):
    base_url: str
    artifact_id: str
    agnes_version: str


class RevisionFiles(_Model):
    html: FileRef
    source: FileRef | None = None
    queries: FileRef | None = None
    cover: FileRef | None = None
    parts: dict[str, FileRef] | None = None


class RevisionEntry(_Model):
    page_id: str
    number: int = Field(ge=1)
    base_revision: int | None = None
    source_type: str
    title: str
    note: str | None = None
    summary: str | None = None
    keywords: list[str] | None = None
    summary_source: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)

    @field_validator("properties")
    @classmethod
    def _properties_valid(cls, value: dict[str, Any]) -> dict[str, Any]:
        from src.artifacts.errors import InvalidContent
        from src.artifacts.properties import validate_properties

        try:
            return validate_properties(value) or {}
        except InvalidContent as exc:
            raise ValueError(str(exc)) from exc

    cover_sha256: str | None = None
    design_system_ref: str | None = None
    design_system_ref_state: str | None = None
    content_system_ref: str | None = None
    content_system_digest: str | None = None
    writing_style_ref: str | None = None
    writing_style_digest: str | None = None
    author_name: str | None = None
    reserved_at: AwareDatetime | None = None
    finalized_at: AwareDatetime | None = None
    provenance: Provenance | None = None
    files: RevisionFiles


DATE_FIELDS = ("original_created_at", "original_updated_at", "last_edited_at")


def _drop_none(data: Any, keys: tuple[str, ...]) -> Any:
    if isinstance(data, dict):
        for key in keys:
            if data.get(key) is None:
                data.pop(key, None)
    return data


class PageEntry(_Model):
    id: str
    title: str
    position: int
    trashed: bool
    trashed_at: AwareDatetime | None = None
    displayed_revision: int | None = None
    latest_revision: int | None = None
    head_mode: Literal["latest", "pinned"] | None = None
    projection: FileRef | None = None
    aliases: list[str] = Field(default_factory=list, max_length=MAX_PAGE_ALIASES)
    parent_id: str | None = Field(default=None, max_length=100)
    original_created_at: AwareDatetime | None = None
    original_updated_at: AwareDatetime | None = None
    last_edited_at: AwareDatetime | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_optionals(self, handler: Any) -> Any:
        return _drop_none(handler(self), ("parent_id", *DATE_FIELDS))


class RevisionTarget(_Model):
    page_id: str
    revision: int | None = None


class CommentTarget(RevisionTarget):
    selector: dict[str, Any] | None = None


class ReplyEntry(_Model):
    id: str
    body: str
    author_name: str | None = None
    created_at: AwareDatetime | None = None
    provenance: Provenance | None = None


class CommentEntry(_Model):
    id: str
    target: CommentTarget
    title: str | None = None
    body: str
    origin: Literal["comment", "form"]
    status: Literal["open", "addressed", "dismissed"]
    addressed_in_revision: int | None = None
    status_note: str | None = None
    status_by_name: str | None = None
    status_at: AwareDatetime | None = None
    author_name: str | None = None
    created_at: AwareDatetime | None = None
    provenance: Provenance | None = None
    replies: list[ReplyEntry] = Field(default_factory=list)


class DecisionEntry(_Model):
    id: str
    title: str
    statement: str = ""
    rationale: str = ""
    outcome: Literal["accepted", "rejected", "deferred"]
    decided_by_name: str | None = None
    decided_at: AwareDatetime
    target: RevisionTarget | None = None
    source_thread_ids: list[str] = Field(default_factory=list)
    supersedes: str | None = None
    recorded_by_name: str | None = None
    created_at: AwareDatetime | None = None
    provenance: Provenance | None = None


class RelatedLink(_Model):
    target_id: str
    title: str
    url: str
    kind: Literal["related", "space_member_of", "space_member"] = "related"


def asset_path(sha256: str, media_type: str) -> str:
    return f"{ASSET_ROOT}/{sha256}.{ASSET_EXTENSIONS.get(media_type, 'bin')}"


class AssetEntry(_Model):
    id: Sha256
    media_type: str = Field(max_length=100)
    size: int = Field(ge=0)
    path: str
    referenced_by: list[RevisionTarget] = Field(default_factory=list)
    filename: str | None = Field(default=None, max_length=255)

    @model_serializer(mode="wrap")
    def _omit_empty_filename(self, handler: Any) -> Any:
        return _drop_none(handler(self), ("filename",))


class ProjectionEntry(FileRef):
    kind: Literal["page", "readme", "trash", "comments", "decisions"]
    page_id: str | None = None


class SpaceSettings(_Model):
    home_mode: str
    index_layout: str
    navigation_enabled: bool
    map_initially_open: bool


class ArtifactEntry(_Model):
    title: str
    home_page_id: Literal["home"] = "home"
    status: str
    summary: str | None = None
    keywords: list[str] | None = None
    presentation: str
    open_as: str = "viewer"
    comments_open: bool
    comments_visible: bool
    reader_menu: bool
    reader_menu_hidden: list[str] = Field(default_factory=list)
    form_responses: bool
    live_cursors: bool = True
    design_system_ref: str | None = None
    content_system_ref: str | None = None
    writing_style_ref: str | None = None
    space: SpaceSettings | None = None
    created_at: AwareDatetime | None = None
    cover: FileRef | None = None
    cover_sha256: str | None = None
    imported_from: ImportedFrom | None = None
    original_created_at: AwareDatetime | None = None
    original_updated_at: AwareDatetime | None = None
    last_edited_at: AwareDatetime | None = None
    origin: str = Field(default="person", pattern=r"^[a-z][a-z0-9_]{0,31}$")
    next_version: int | None = Field(default=None, ge=2)

    @model_serializer(mode="wrap")
    def _omit_empty_dates(self, handler: Any) -> Any:
        data = _drop_none(handler(self), (*DATE_FIELDS, "next_version"))
        if isinstance(data, dict) and data.get("origin") == "person":
            data.pop("origin", None)
        if isinstance(data, dict) and data.get("open_as") == "viewer":
            data.pop("open_as", None)
        return data


class Manifest(_Model):
    format: Literal["agnes-artifact-export"] = "agnes-artifact-export"
    schema_version: Literal[3] = Field(default=3, alias="schema")
    scope: Literal["history", "current"] = "history"
    export_id: str
    exported_at: AwareDatetime
    source: SourceInfo
    required_capabilities: list[str] = Field(default_factory=list)
    link_rewrite: Literal["none", "projections"] = "none"
    complete: bool = True
    omissions: list[str] = Field(default_factory=list)
    artifact: ArtifactEntry
    pages: list[PageEntry]
    revisions: list[RevisionEntry]
    assets: list[AssetEntry] = Field(default_factory=list)
    comments: list[CommentEntry] = Field(default_factory=list)
    decisions: list[DecisionEntry] = Field(default_factory=list)
    links: list[RelatedLink] = Field(default_factory=list)
    projections: list[ProjectionEntry] = Field(default_factory=list)
    excluded: list[str] = Field(default_factory=lambda: list(EXCLUDED))

    def file_entries(self) -> Iterator[tuple[str, FileRef]]:
        if self.artifact.cover is not None:
            yield "cover", self.artifact.cover
        for revision in self.revisions:
            yield "html", revision.files.html
            for role, ref in (
                ("source", revision.files.source),
                ("queries", revision.files.queries),
                ("cover", revision.files.cover),
            ):
                if ref is not None:
                    yield role, ref
            for ref in (revision.files.parts or {}).values():
                yield "part", ref
        for asset in self.assets:
            yield "asset", FileRef(path=asset.path, sha256=asset.id, size=asset.size)
        for projection in self.projections:
            yield "projection", projection

    def home_revisions(self) -> list[RevisionEntry]:
        return [r for r in self.revisions if r.page_id == HOME_PAGE_ID]

    def page_revisions(self) -> list[RevisionEntry]:
        return [r for r in self.revisions if r.page_id != HOME_PAGE_ID]

    def counts(self) -> dict[str, int]:
        return {
            "versions": len(self.home_revisions()),
            "pages": sum(1 for p in self.pages if p.id != HOME_PAGE_ID),
            "page_versions": len(self.page_revisions()),
            "comments": len(self.comments),
            "replies": sum(len(c.replies) for c in self.comments),
            "decisions": len(self.decisions),
        }

    def dump_json(self) -> bytes:
        return self.model_dump_json(by_alias=True, indent=2).encode("utf-8")


class ExportTooLarge(ArtifactError):
    def __init__(self, message: str) -> None:
        super().__init__(
            "export_too_large",
            413,
            message,
            hint="raise artifacts.limits.max_transfer_manifest_bytes in /admin/server-config",
        )


@dataclass(frozen=True)
class TransferLimits:
    max_transfer_bytes: int
    max_file_bytes: int
    max_manifest_bytes: int = MAX_MANIFEST_BYTES
    max_entries: int = MAX_ENTRIES
    max_asset_bytes: int = DEFAULT_MAX_ASSET_BYTES

    @classmethod
    def from_config(cls) -> TransferLimits:
        from app.instance_config import artifacts_limits

        limits = artifacts_limits()
        return cls(
            max_transfer_bytes=int(limits["max_transfer_bytes"]),
            max_file_bytes=int(limits["max_html_bytes"]),
            max_manifest_bytes=int(limits["max_transfer_manifest_bytes"]),
            max_asset_bytes=int(limits["max_asset_bytes"]),
        )


def check_member_path(name: str) -> str:
    if not name or len(name) > MAX_PATH_CHARS or len(name.encode("utf-8", "replace")) > MAX_PATH_BYTES:
        raise ArchiveInvalid("an entry has an empty or over-long path", reason="bad_path", member=name[:80])
    if name.startswith("/") or "\\" in name or ":" in name:
        raise ArchiveInvalid("an entry has an absolute or non-portable path", reason="bad_path", member=name)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ArchiveInvalid("an entry path holds control characters", reason="bad_path", member=name)
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ArchiveInvalid("an entry path escapes or is not normalised", reason="bad_path", member=name)
    if any(len(part.encode("utf-8", "replace")) > MAX_COMPONENT_BYTES for part in parts):
        raise ArchiveInvalid("an entry has an over-long path component", reason="bad_path", member=name[:80])
    return name


def _collision_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


class ArchiveWriter:
    def __init__(
        self,
        fileobj: BinaryIO,
        *,
        max_bytes: int,
        max_file_bytes: int,
        max_manifest_bytes: int = MAX_MANIFEST_BYTES,
    ) -> None:
        self._zip = zipfile.ZipFile(fileobj, "w", allowZip64=True)
        self._max_bytes = max_bytes
        self._max_file_bytes = max_file_bytes
        self._max_manifest_bytes = max_manifest_bytes
        self._written = 0
        self._seen: set[str] = set()

    def add_stream(
        self, path: str, chunks: Iterable[bytes], *, compress: bool = True, file_cap: int | None = None
    ) -> FileRef:
        check_member_path(path)
        collision = _collision_key(path)
        if collision in self._seen:
            raise ExportIncomplete(f"two archive paths collide: {path}", reason="path_collision")
        self._seen.add(collision)
        info = zipfile.ZipInfo(path, date_time=_FIXED_TIME)
        info.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
        info.external_attr = (stat.S_IFREG | 0o644) << 16
        info.create_system = 3
        digest = hashlib.sha256()
        size = 0
        cap = self._max_file_bytes if file_cap is None else file_cap
        with self._zip.open(info, "w", force_zip64=True) as out:
            for chunk in chunks:
                size += len(chunk)
                if size > cap:
                    raise TooLarge(
                        f"{path} is over the {cap} byte file limit",
                        hint=PAGE_SIZE_HINT,
                    )
                self._written += len(chunk)
                if self._written > self._max_bytes:
                    raise TooLarge(
                        f"the export is over the {self._max_bytes} byte limit",
                        hint="raise artifacts.limits.max_transfer_bytes in /admin/server-config",
                    )
                digest.update(chunk)
                out.write(chunk)
        return FileRef(path=path, sha256=digest.hexdigest(), size=size)

    @property
    def max_file_bytes(self) -> int:
        return self._max_file_bytes

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def add_bytes(self, path: str, data: bytes, *, compress: bool = True, file_cap: int | None = None) -> FileRef:
        return self.add_stream(path, (data,), compress=compress, file_cap=file_cap)

    def add_manifest(self, manifest: Manifest) -> None:
        data = manifest.dump_json()
        if len(data) > self._max_manifest_bytes:
            raise ExportTooLarge(f"the manifest is {len(data)} bytes, over the {self._max_manifest_bytes} byte limit")
        self.add_bytes(MANIFEST_NAME, data, file_cap=self._max_manifest_bytes)

    def close(self) -> None:
        self._zip.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _scan_json(value: Any, where: str, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise ArchiveInvalid("the manifest is nested too deeply", reason="too_deep", member=where)
    if isinstance(value, str):
        if "\x00" in value:
            raise ArchiveInvalid("the manifest holds a NUL character", reason="nul_character", member=where)
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ArchiveInvalid(
                "the manifest holds an unpaired surrogate", reason="invalid_unicode", member=where
            ) from exc
    elif isinstance(value, dict):
        for key, item in value.items():
            _scan_json(key, where, depth + 1)
            _scan_json(item, where, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _scan_json(item, where, depth + 1)


def _reject_constant(name: str) -> Any:
    raise ArchiveInvalid(
        f"the manifest holds {name}, which is not valid JSON", reason="manifest_json", member=MANIFEST_NAME
    )


def _entry_mode_error(info: zipfile.ZipInfo) -> str | None:
    if info.flag_bits & 0x1:
        return "encrypted"
    if info.compress_type not in _ALLOWED_COMPRESSION:
        return "compression"
    if info.is_dir() or info.filename.endswith("/"):
        return "directory"
    mode = (info.external_attr >> 16) & 0xFFFF
    if mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG):
        return "special_file"
    return None


def _entry_name(info: zipfile.ZipInfo) -> str:
    name = info.orig_filename
    if not info.flag_bits & 0x800:
        try:
            return name.encode("cp437").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return name
    return name


def _is_junk(name: str) -> bool:
    parts = name.rstrip("/").split("/")
    return parts[0] == "__MACOSX" or parts[-1].casefold() in JUNK_NAMES


def archive_index(listed: list[zipfile.ZipInfo]) -> dict[str, zipfile.ZipInfo]:
    kept: list[tuple[str, zipfile.ZipInfo]] = []
    for info in listed:
        name = _entry_name(info)
        if name.endswith("/"):
            check_member_path(name.rstrip("/"))
            if info.file_size or info.flag_bits & 0x1:
                raise ArchiveInvalid(f"{name} is not a plain file", reason="directory", member=name)
            continue
        check_member_path(name)
        if _is_junk(name):
            continue
        problem = _entry_mode_error(info)
        if problem is not None:
            raise ArchiveInvalid(f"{name} is not a plain stored or deflated file", reason=problem, member=name)
        kept.append((name, info))
    names = [n for n, _ in kept]
    if MANIFEST_NAME not in names and LEGACY_MANIFEST_NAME not in names and names and all("/" in n for n in names):
        tops = {n.split("/", 1)[0] for n in names}
        top = next(iter(tops))
        if len(tops) == 1 and (f"{top}/{MANIFEST_NAME}" in names or f"{top}/{LEGACY_MANIFEST_NAME}" in names):
            kept = [(n[len(top) + 1 :], i) for n, i in kept]
    by_name: dict[str, zipfile.ZipInfo] = {}
    collisions: set[str] = set()
    for name, info in kept:
        key = _collision_key(name)
        if key in collisions:
            raise ArchiveInvalid(
                f"{name} duplicates or case-collides with another entry", reason="duplicate", member=name
            )
        collisions.add(key)
        by_name[unicodedata.normalize("NFC", name)] = info
    return by_name


def _corrupt(name: str, why: str = "cannot be read from the archive") -> ArchiveInvalid:
    return ArchiveInvalid(f"{name} {why}", reason="corrupt", member=name)


def _entry_chunks(fh: BinaryIO, info: zipfile.ZipInfo, archive_size: int) -> Iterator[bytes]:
    name = info.filename
    fh.seek(info.header_offset)
    head = fh.read(30)
    if len(head) < 30:
        raise _corrupt(name)
    sig, _ver, flags, method, _t, _d, _crc, _cs, _us, name_len, extra_len = struct.unpack("<4s5H3L2H", head)
    if sig != b"PK\x03\x04" or method != info.compress_type:
        raise _corrupt(name)
    local_name = fh.read(name_len).decode("utf-8" if flags & 0x800 else "cp437", "replace")
    if local_name != info.orig_filename:
        raise _corrupt(name, "has a different name in its local header")
    start = info.header_offset + 30 + name_len + extra_len
    if start + info.compress_size > archive_size:
        raise _corrupt(name)
    fh.seek(start)
    remaining = info.compress_size
    produced = 0
    crc = 0

    def account(out: bytes) -> None:
        nonlocal produced, crc
        produced += len(out)
        if produced > info.file_size:
            raise ArchiveInvalid(f"{name} expands past its declared size", reason="size_mismatch", member=name)
        crc = zlib.crc32(out, crc)

    if info.compress_type == zipfile.ZIP_STORED:
        if info.compress_size != info.file_size:
            raise ArchiveInvalid(
                f"{name} stored size differs from its declared size", reason="size_mismatch", member=name
            )
        while remaining > 0:
            raw = fh.read(min(READ_CHUNK, remaining))
            if not raw:
                raise _corrupt(name)
            remaining -= len(raw)
            account(raw)
            yield raw
    else:
        inflater = zlib.decompressobj(-15)
        try:
            while remaining > 0 and not inflater.eof:
                raw = fh.read(min(READ_CHUNK, remaining))
                if not raw:
                    raise _corrupt(name)
                remaining -= len(raw)
                buf = raw
                while buf and not inflater.eof:
                    out = inflater.decompress(buf, READ_CHUNK)
                    buf = inflater.unconsumed_tail
                    if out:
                        account(out)
                        yield out
            if not inflater.eof:
                raise _corrupt(name, "ends before its compressed stream does")
            tail = inflater.flush()
            if tail:
                account(tail)
                yield tail
        except zlib.error as exc:
            raise _corrupt(name) from exc
        if remaining > 0 or inflater.unused_data:
            raise ArchiveInvalid(
                f"{name} compressed data does not end where its header says", reason="size_mismatch", member=name
            )
    if produced != info.file_size:
        raise ArchiveInvalid(f"{name} is shorter than its declared size", reason="size_mismatch", member=name)
    if crc & 0xFFFFFFFF != info.CRC:
        raise _corrupt(name, "fails its CRC check")


def _stream_member(
    fh: BinaryIO,
    info: zipfile.ZipInfo,
    archive_size: int,
    *,
    file_cap: int,
    budget: list[int],
    text: bool,
    keep: bool,
    size_hint: str | None = None,
) -> tuple[str, int, bytes | None]:
    name = info.filename
    digest = hashlib.sha256()
    size = 0
    parts: list[bytes] = []
    decoder = codecs.getincrementaldecoder("utf-8")() if text else None
    try:
        for chunk in _entry_chunks(fh, info, archive_size):
            size += len(chunk)
            budget[0] -= len(chunk)
            if size > file_cap:
                raise ArchiveInvalid(
                    f"{name} is over the {file_cap} byte file limit",
                    reason="file_too_large",
                    member=name,
                    hint=size_hint,
                )
            if budget[0] < 0:
                raise ArchiveInvalid(
                    "the archive expands past the transfer limit", reason="expanded_too_large", member=name
                )
            if decoder is not None:
                decoder.decode(chunk)
            digest.update(chunk)
            if keep:
                parts.append(chunk)
        if decoder is not None:
            decoder.decode(b"", final=True)
    except UnicodeDecodeError as exc:
        raise ArchiveInvalid(f"{name} is not valid UTF-8", reason="invalid_utf8", member=name) from exc
    return digest.hexdigest(), size, b"".join(parts) if keep else None


def _find_end_record(tail: bytes) -> int:
    pos = tail.rfind(b"PK\x05\x06")
    while pos >= 0:
        if len(tail) - pos >= 22 and len(tail) - pos - 22 == int.from_bytes(tail[pos + 20 : pos + 22], "little"):
            return pos
        pos = tail.rfind(b"PK\x05\x06", 0, pos)
    return -1


def _count_directory_records(fh: BinaryIO, start: int, cd_size: int, limit: int) -> int:
    offset, end, count = start, start + cd_size, 0
    while offset < end:
        fh.seek(offset)
        head = fh.read(46)
        if len(head) < 46 or head[:4] != b"PK\x01\x02":
            raise ArchiveInvalid("the ZIP central directory is damaged", reason="bad_directory")
        name_len, extra_len, comment_len = struct.unpack("<3H", head[28:34])
        offset += 46 + name_len + extra_len + comment_len
        count += 1
        if count > limit:
            return count
    if offset != end:
        raise ArchiveInvalid("the ZIP central directory is damaged", reason="bad_directory")
    return count


def _check_directory(path: str | Path, size: int, limits: TransferLimits) -> None:
    tail_len = min(size, 65535 + 22 + 20 + 56)
    with open(path, "rb") as fh:
        fh.seek(size - tail_len)
        tail = fh.read(tail_len)
        pos = _find_end_record(tail)
        if pos < 0:
            raise ArchiveInvalid("this is not a readable ZIP archive", reason="not_a_zip")
        end_abs = size - tail_len + pos
        _sig, _disk, _cd_disk, _n_disk, entries, cd_size, _cd_offset, _clen = struct.unpack(
            "<4s4H2LH", tail[pos : pos + 22]
        )
        directory_end = end_abs
        if pos >= 20 and tail[pos - 20 : pos - 16] == b"PK\x06\x07":
            _loc_sig, loc_disk, loc_offset, loc_disks = struct.unpack("<4sLQL", tail[pos - 20 : pos])
            record = tail[pos - 76 : pos - 20] if pos >= 76 else b""
            if (
                loc_disk != 0
                or loc_disks > 1
                or len(record) != 56
                or record[:4] != b"PK\x06\x06"
                or struct.unpack("<Q", record[4:12])[0] != 44
                or loc_offset != end_abs - 76
            ):
                raise ArchiveInvalid("the ZIP64 end record is not in the plain form", reason="bad_directory")
            entries, cd_size = struct.unpack("<QQ", record[32:48])
            directory_end = end_abs - 76
        if entries > limits.max_entries or cd_size > limits.max_entries * 1024:
            raise ArchiveInvalid(f"the archive holds more than {limits.max_entries} entries", reason="too_many_entries")
        if cd_size > directory_end:
            raise ArchiveInvalid("the ZIP central directory is damaged", reason="bad_directory")
        actual = _count_directory_records(fh, directory_end - cd_size, cd_size, limits.max_entries)
    if actual > limits.max_entries:
        raise ArchiveInvalid(f"the archive holds more than {limits.max_entries} entries", reason="too_many_entries")
    if actual != entries:
        raise ArchiveInvalid("the ZIP entry count does not match its directory", reason="bad_directory")


def _upgrade_legacy_manifest(raw: dict[str, Any]) -> None:
    raw["schema"] = SCHEMA_VERSION
    artifact = raw.get("artifact")
    if isinstance(artifact, dict) and "collection" in artifact and "space" not in artifact:
        artifact["space"] = artifact.pop("collection")
    links = raw.get("links")
    if isinstance(links, list):
        for link in links:
            kind = link.get("kind") if isinstance(link, dict) else None
            if isinstance(kind, str) and kind in _LEGACY_LINK_KINDS:
                link["kind"] = _LEGACY_LINK_KINDS[kind]


def _load_manifest(fh: BinaryIO, info: zipfile.ZipInfo, archive_size: int, limits: TransferLimits) -> Manifest:
    if info.file_size > limits.max_manifest_bytes:
        raise ArchiveInvalid(
            f"{MANIFEST_NAME} is over the {limits.max_manifest_bytes} byte limit",
            reason="manifest_too_large",
            member=MANIFEST_NAME,
        )
    _digest, _size, data = _stream_member(
        fh,
        info,
        archive_size,
        file_cap=limits.max_manifest_bytes,
        budget=[limits.max_manifest_bytes],
        text=True,
        keep=True,
    )
    try:
        raw = json.loads(data or b"", parse_constant=_reject_constant)
        if not isinstance(raw, dict) or raw.get("format") != FORMAT_NAME:
            raise ArchiveInvalid("this is not an Agnes artifact export", reason="wrong_format", member=MANIFEST_NAME)
        schema = raw.get("schema")
        if type(schema) is int and schema == LEGACY_SCHEMA_VERSION:
            _upgrade_legacy_manifest(raw)
            schema = SCHEMA_VERSION
        if type(schema) is not int or schema != SCHEMA_VERSION:
            raise UnsupportedSchema(
                f"unsupported export schema {schema!r}; this server reads schema {SCHEMA_VERSION}. "
                "Re-export from the source instance."
            )
        _scan_json(raw, MANIFEST_NAME)
        manifest = Manifest.model_validate(raw)
        unknown = sorted(set(manifest.required_capabilities) - KNOWN_CAPABILITIES)
        if unknown:
            raise ArchiveInvalid(
                f"the archive needs capabilities this server lacks: {', '.join(unknown)[:200]}",
                reason="unsupported_capability",
                member=MANIFEST_NAME,
            )
        return manifest
    except RecursionError as exc:
        raise ArchiveInvalid("the manifest is nested too deeply", reason="too_deep", member=MANIFEST_NAME) from exc
    except ValidationError as exc:
        found = exc.errors()
        where = ".".join(str(p) for p in found[0]["loc"]) if found else ""
        raise ArchiveInvalid(
            f"{MANIFEST_NAME} does not match the export schema at {where or 'the top level'}",
            reason="manifest_schema",
            member=MANIFEST_NAME,
        ) from exc
    except ValueError as exc:
        raise ArchiveInvalid(
            f"{MANIFEST_NAME} is not valid JSON", reason="manifest_json", member=MANIFEST_NAME
        ) from exc


def _inconsistent(message: str) -> ArchiveInvalid:
    return ArchiveInvalid(message, reason="inconsistent_manifest", member=MANIFEST_NAME)


def _unique(kind: str, values: list[Any]) -> set[Any]:
    seen: set[Any] = set()
    for value in values:
        if value in seen:
            raise _inconsistent(f"{kind} {value!r} appears more than once")
        seen.add(value)
    return seen


_PART_LABEL = re.compile(r"manifest|design|behaviour|content|data-[a-z][a-z0-9_-]{0,63}")


def _canonical(ref: FileRef | None, path: str) -> None:
    if ref is not None and ref.path != path:
        raise ArchiveInvalid(f"{ref.path} is not at its canonical path", reason="bad_path", member=ref.path)


def _canonical_cover(ref: FileRef | None, prefix: str) -> None:
    if ref is not None and not re.fullmatch(f"{re.escape(prefix)}{_COVER_PATH}", ref.path):
        raise ArchiveInvalid(f"{ref.path} is not at its canonical path", reason="bad_path", member=ref.path)


def _check_projection(projection: ProjectionEntry, pages: dict[str, PageEntry]) -> None:
    path = projection.path
    page = pages.get(projection.page_id or "")
    if projection.kind == "readme":
        ok = path == README_NAME
    elif projection.kind == "comments":
        ok = path == COMMENTS_NAME
    elif projection.kind == "decisions":
        ok = path == DECISIONS_NAME
    elif projection.kind == "page":
        ok = "/" not in path and not path.startswith(".") and path not in (README_NAME, COMMENTS_NAME, DECISIONS_NAME)
        ok = ok and page is not None and not page.trashed
    else:
        head, _, leaf = path.rpartition("/")
        ok = head == TRASH_ROOT and bool(leaf) and page is not None and page.trashed
    if not ok:
        raise ArchiveInvalid(f"{path} is not a valid reading file", reason="bad_path", member=path)


def _dangling(kind: str, owner: str, revision: int | None, present: set[int], declared: set[str]) -> None:
    if revision is None or revision in present:
        return
    if f"unavailable_reference:{kind}:{owner}:{revision}" not in declared:
        raise _inconsistent(f"{owner} points at a revision the archive does not hold")


def _check_aliases(pages: list[PageEntry]) -> None:
    page_ids = {p.id for p in pages}
    seen: set[str] = set()
    for page in pages:
        for alias in page.aliases:
            where = f"pages[{page.id}].aliases"
            if not ALIAS_FORMAT.fullmatch(alias):
                raise ArchiveInvalid("a page alias is not a page id", reason="inconsistent_manifest", member=where)
            if alias in page_ids or alias in seen:
                raise ArchiveInvalid(
                    "a page alias collides with a page id or another alias",
                    reason="inconsistent_manifest",
                    member=where,
                )
            seen.add(alias)


def _check_page_tree(manifest: Manifest, pages: dict[str, PageEntry], numbers: dict[str, set[int]]) -> None:
    from src.artifacts import page_tree

    links = {p.id: p.parent_id for p in manifest.pages if p.parent_id is not None}
    if bool(links) != ("page_tree" in manifest.required_capabilities):
        raise _inconsistent("the archive's page tree does not match its declared page_tree capability")
    problem = page_tree.check_archive_links(
        links,
        {page_id: page.trashed for page_id, page in pages.items()},
        {page_id for page_id, found in numbers.items() if found},
        HOME_PAGE_ID,
    )
    if problem is not None:
        raise _inconsistent(problem)


def _check_original_dates(manifest: Manifest) -> None:
    entries: list[ArtifactEntry | PageEntry] = [manifest.artifact, *manifest.pages]
    present = any(getattr(e, f) is not None for e in entries for f in DATE_FIELDS)
    if present != ("original_dates" in manifest.required_capabilities):
        raise _inconsistent("the archive's original dates do not match its declared original_dates capability")
    for entry in entries:
        if entry.last_edited_at is not None and entry.original_updated_at is None:
            raise _inconsistent("last_edited_at needs original_updated_at")
    for page in manifest.pages:
        if page.id == HOME_PAGE_ID and any(getattr(page, f) is not None for f in DATE_FIELDS):
            raise _inconsistent("the home page takes the artifact's dates")


def _check_origin(manifest: Manifest) -> None:
    if manifest.artifact.origin == "brain":
        raise ArtifactError("origin_not_allowed", 403, "An archive cannot create a Brain page.")
    if (manifest.artifact.origin != "person") != ("origin" in manifest.required_capabilities):
        raise _inconsistent("the archive's origin does not match its declared origin capability")


def _check_open_as(manifest: Manifest) -> None:
    if (manifest.artifact.open_as != "viewer") != ("open_as" in manifest.required_capabilities):
        raise _inconsistent("the archive's open_as does not match its declared open_as capability")


def check_consistency(manifest: Manifest) -> None:
    pages = {p.id: p for p in manifest.pages}
    _unique("page id", [p.id for p in manifest.pages])
    _check_aliases(manifest.pages)
    for page in manifest.pages:
        if not _SAFE_ID.fullmatch(page.id):
            raise _inconsistent("a page id is not a plain identifier")
    home = pages.get(HOME_PAGE_ID)
    if home is None or home.trashed:
        raise _inconsistent("the archive has no live home page")
    _unique("asset id", [a.id for a in manifest.assets])
    if manifest.assets and "assets" not in manifest.required_capabilities:
        raise _inconsistent("the archive carries assets but does not declare the assets capability")
    if any(a.filename is not None for a in manifest.assets) != ("asset_names" in manifest.required_capabilities):
        raise _inconsistent("the archive's asset names do not match its declared asset_names capability")
    for asset in manifest.assets:
        found = _ASSET_PATH.fullmatch(asset.path)
        if found is None or found.group(1) != asset.id:
            raise ArchiveInvalid(
                f"{asset.path} is not the canonical path of asset {asset.id[:12]}", reason="bad_path", member=asset.path
            )
    _canonical_cover(manifest.artifact.cover, ".agnes/")
    numbers: dict[str, set[int]] = {page_id: set() for page_id in pages}
    for revision in manifest.revisions:
        if revision.page_id not in pages:
            raise _inconsistent(f"revision {revision.number} belongs to a page the archive does not list")
        if revision.number in numbers[revision.page_id]:
            raise _inconsistent(f"revision {revision.page_id}:{revision.number} appears more than once")
        numbers[revision.page_id].add(revision.number)
    _check_page_tree(manifest, pages, numbers)
    _check_original_dates(manifest)
    _check_origin(manifest)
    _check_open_as(manifest)
    for revision in manifest.revisions:
        base = f"{HISTORY_ROOT}/{revision.page_id}/v{revision.number:06d}"
        files = revision.files
        _canonical(files.html, f"{base}/index.html")
        _canonical(files.source, f"{base}/source.md")
        _canonical(files.queries, f"{base}/queries.json")
        _canonical_cover(files.cover, f"{base}/")
        for label, ref in (files.parts or {}).items():
            if not _PART_LABEL.fullmatch(label):
                raise ArchiveInvalid(f"{ref.path} names an unknown part", reason="bad_path", member=ref.path)
            _canonical(ref, f"{base}/parts/{label}")
        if revision.base_revision is not None and revision.base_revision not in numbers[revision.page_id]:
            raise _inconsistent(
                f"revision {revision.page_id}:{revision.number} is based on a revision the archive does not hold"
            )
    for page in manifest.pages:
        if page.displayed_revision is not None and page.displayed_revision not in numbers[page.id]:
            raise _inconsistent(f"page {page.id} displays a revision the archive does not hold")
    declared = set(manifest.omissions)
    thread_ids = _unique("comment id", [c.id for c in manifest.comments])
    _unique("reply id", [r.id for c in manifest.comments for r in c.replies])
    for comment in manifest.comments:
        target = comment.target
        if target.page_id not in pages:
            raise _inconsistent(f"comment {comment.id} points at a page the archive does not list")
        _dangling("comment_version", comment.id, target.revision, numbers[target.page_id], declared)
        _dangling("comment_addressed_in", comment.id, comment.addressed_in_revision, numbers[target.page_id], declared)
    decision_ids = _unique("decision id", [d.id for d in manifest.decisions])
    supersedes: dict[str, str] = {}
    for decision in manifest.decisions:
        evidence = decision.target
        if evidence is not None:
            if evidence.page_id not in pages:
                raise _inconsistent(f"decision {decision.id} points at a page the archive does not list")
            _dangling("decision_version", decision.id, evidence.revision, numbers[evidence.page_id], declared)
        if any(t not in thread_ids for t in decision.source_thread_ids):
            raise _inconsistent(f"decision {decision.id} cites a comment the archive does not hold")
        if decision.supersedes is not None:
            if decision.supersedes not in decision_ids:
                raise _inconsistent(f"decision {decision.id} supersedes a decision the archive does not hold")
            supersedes[decision.id] = decision.supersedes
    finished: set[str] = set()
    for start in supersedes:
        walked: set[str] = set()
        node: str | None = start
        while node is not None and node not in finished:
            if node in walked:
                raise _inconsistent("decisions supersede each other in a cycle")
            walked.add(node)
            node = supersedes.get(node)
        finished |= walked
    by_path = {p.path: p for p in manifest.projections}
    if len(by_path) != len(manifest.projections):
        raise _inconsistent("a reading file is listed more than once")
    for projection in manifest.projections:
        _check_projection(projection, pages)
    for page in manifest.pages:
        if page.projection is None:
            continue
        listed = by_path.get(page.projection.path)
        if (
            listed is None
            or listed.kind not in ("page", "trash")
            or listed.page_id != page.id
            or (listed.sha256, listed.size) != (page.projection.sha256, page.projection.size)
        ):
            raise _inconsistent(f"page {page.id} names a reading file the archive does not list")


def _is_reading_path(name: str) -> bool:
    return not name.startswith((".agnes/", "assets/"))


def validate_archive(path: str | Path, limits: TransferLimits) -> Manifest:
    size = os.path.getsize(path)
    if size > limits.max_transfer_bytes:
        raise TooLarge(
            f"the archive is {size} bytes, over the {limits.max_transfer_bytes} byte limit",
            hint="raise artifacts.limits.max_transfer_bytes in /admin/server-config",
        )
    _check_directory(path, size, limits)
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise ArchiveInvalid("this is not a readable ZIP archive", reason="not_a_zip") from exc
    with zf, open(path, "rb") as fh:
        listed = zf.infolist()
        if len(listed) > limits.max_entries:
            raise ArchiveInvalid(f"the archive holds more than {limits.max_entries} entries", reason="too_many_entries")
        by_name = archive_index(listed)
        declared_total = sum(info.file_size for info in listed)
        if declared_total > limits.max_transfer_bytes:
            raise ArchiveInvalid(
                "the archive declares more expanded bytes than the transfer limit", reason="expanded_too_large"
            )
        if MANIFEST_NAME not in by_name:
            if LEGACY_MANIFEST_NAME in by_name:
                _load_manifest(fh, by_name[LEGACY_MANIFEST_NAME], size, limits)
            raise ArchiveInvalid(f"{MANIFEST_NAME} is missing", reason="no_manifest", member=MANIFEST_NAME)
        manifest = _load_manifest(fh, by_name[MANIFEST_NAME], size, limits)
        check_consistency(manifest)
        refs: dict[str, tuple[str, FileRef]] = {}
        for role, ref in manifest.file_entries():
            check_member_path(ref.path)
            if ref.path == MANIFEST_NAME:
                raise ArchiveInvalid("the manifest cannot declare itself", reason="bad_path", member=ref.path)
            if ref.path in refs:
                raise ArchiveInvalid(f"{ref.path} is declared twice", reason="duplicate", member=ref.path)
            refs[ref.path] = (role, ref)
        normalized: dict[str, tuple[str, FileRef]] = {}
        seen_keys: set[str] = set()
        for declared, value in refs.items():
            key = _collision_key(declared)
            if key in seen_keys:
                raise ArchiveInvalid(
                    f"{declared} is declared twice under another Unicode form or case",
                    reason="duplicate",
                    member=declared,
                )
            seen_keys.add(key)
            normalized[unicodedata.normalize("NFC", declared)] = value
        refs = normalized
        present = set(by_name) - {MANIFEST_NAME}
        undeclared = sorted(present - set(refs))
        added = [name for name in undeclared if _is_reading_path(name)]
        hidden = [name for name in undeclared if not _is_reading_path(name)]
        if hidden:
            raise ArchiveInvalid(
                f"{hidden[0]} is not declared in the manifest", reason="undeclared_file", member=hidden[0]
            )
        missing = sorted(set(refs) - present)
        for name in missing:
            if refs[name][0] != "projection":
                raise ArchiveInvalid(f"{name} is declared but missing", reason="missing_file", member=name)
        edited = set(added) | set(missing)
        budget = [limits.max_transfer_bytes]
        for file_path, (role, ref) in refs.items():
            if file_path in missing:
                continue
            digest, read_size, _data = _stream_member(
                fh,
                by_name[file_path],
                size,
                file_cap=limits.max_asset_bytes if role == "asset" else limits.max_file_bytes,
                budget=budget,
                text=role in _TEXT_ROLES,
                keep=False,
                size_hint=PAGE_SIZE_HINT if role in ("html", "source") else None,
            )
            if role == "projection":
                if read_size != ref.size or digest != ref.sha256:
                    edited.add(file_path)
                continue
            if read_size != ref.size:
                raise ArchiveInvalid(
                    f"{file_path} has a different size than the manifest says",
                    reason="size_mismatch",
                    member=file_path,
                )
            if digest != ref.sha256:
                raise ArchiveInvalid(
                    f"{file_path} does not match its checksum", reason="checksum_mismatch", member=file_path
                )
        if edited:
            raise EditedProjection(sorted(edited))
    return manifest
