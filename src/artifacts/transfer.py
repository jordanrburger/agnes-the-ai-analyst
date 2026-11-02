"""The artifact transfer format: one ZIP carrying a whole artifact.

Shared by the exporter and every importer so both sides hold one contract:
the manifest schema (:class:`Manifest`), a bounded writer
(:class:`ArchiveWriter`) and a bounded reader/validator
(:func:`validate_archive`). Checksums prove integrity, never authenticity,
and nothing in a manifest is ever fetched or trusted as an identity.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import stat
import unicodedata
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, BinaryIO, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from src.artifacts.errors import ArtifactError, TooLarge

FORMAT_NAME = "agnes-artifact-export"
SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 100_000
MAX_PATH_CHARS = 255
READ_CHUNK = 1 << 20

EXCLUDED: tuple[str, ...] = (
    "sharing_grants",
    "share_link",
    "password",
    "webhooks",
    "reads",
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
    "collection_membership",
    "user_group_agent_ids_and_emails",
)

_TEXT_SUFFIXES = (".html", ".md", ".json")
_NUL_SUFFIXES = (".md", ".json")
_ALLOWED_COMPRESSION = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
_FIXED_TIME = (1980, 1, 1, 0, 0, 0)

Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ArchiveInvalid(ArtifactError):
    """The archive is not a valid artifact export; ``member`` names the file at fault."""

    def __init__(self, message: str, *, reason: str = "invalid", member: str | None = None) -> None:
        extra: dict[str, Any] = {"reason": reason}
        if member is not None:
            extra["member"] = member
        super().__init__("archive_invalid", 422, message, extra=extra)
        self.reason = reason
        self.member = member


class ExportIncomplete(ArtifactError):
    """The export could not be built completely; nothing partial is ever returned."""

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


class VersionFiles(_Model):
    html: FileRef
    source: FileRef | None = None
    queries: FileRef | None = None
    cover: FileRef | None = None


class VersionEntry(_Model):
    number: int = Field(ge=1)
    title: str
    note: str | None = None
    base_version: int | None = None
    source_type: str
    summary: str | None = None
    keywords: list[str] | None = None
    summary_source: str | None = None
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
    files: VersionFiles


class PageVersionFiles(_Model):
    html: FileRef
    source: FileRef


class PageVersionEntry(_Model):
    number: int = Field(ge=1)
    title: str
    note: str | None = None
    base_version: int | None = None
    source_type: str
    author_name: str | None = None
    reserved_at: AwareDatetime | None = None
    finalized_at: AwareDatetime | None = None
    provenance: Provenance | None = None
    files: PageVersionFiles


class PageEntry(_Model):
    id: str
    title: str
    position: int
    trashed: bool
    head_version: int | None = None
    versions: list[PageVersionEntry]


class ReplyEntry(_Model):
    id: str
    body: str
    author_name: str | None = None
    created_at: AwareDatetime | None = None
    provenance: Provenance | None = None


class CommentEntry(_Model):
    id: str
    version_number: int
    selector: dict[str, Any] | None = None
    title: str | None = None
    body: str
    origin: Literal["comment", "form"]
    status: Literal["open", "addressed", "dismissed"]
    addressed_in_version: int | None = None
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
    version_number: int | None = None
    source_thread_ids: list[str] = Field(default_factory=list)
    supersedes: str | None = None
    recorded_by_name: str | None = None
    created_at: AwareDatetime | None = None
    provenance: Provenance | None = None


class RelatedLink(_Model):
    target_id: str
    title: str
    url: str


class CollectionSettings(_Model):
    home_mode: str
    index_layout: str
    navigation_enabled: bool
    map_initially_open: bool


class ArtifactEntry(_Model):
    title: str
    status: str
    summary: str | None = None
    keywords: list[str] | None = None
    presentation: str
    comments_open: bool
    comments_visible: bool
    reader_menu: bool
    reader_menu_hidden: list[str] = Field(default_factory=list)
    form_responses: bool
    head_mode: str
    head_version: int | None = None
    design_system_ref: str | None = None
    content_system_ref: str | None = None
    writing_style_ref: str | None = None
    collection: CollectionSettings | None = None
    cover: FileRef | None = None
    imported_from: ImportedFrom | None = None


class Manifest(_Model):
    format: Literal["agnes-artifact-export"] = "agnes-artifact-export"
    schema_version: Literal[1] = Field(default=1, alias="schema")
    export_id: str
    exported_at: AwareDatetime
    source: SourceInfo
    complete: Literal[True] = True
    omissions: list[str] = Field(default_factory=list)
    artifact: ArtifactEntry
    versions: list[VersionEntry]
    pages: list[PageEntry] = Field(default_factory=list)
    comments: list[CommentEntry] = Field(default_factory=list)
    decisions: list[DecisionEntry] = Field(default_factory=list)
    related_links: list[RelatedLink] = Field(default_factory=list)
    excluded: list[str] = Field(default_factory=lambda: list(EXCLUDED))

    def file_refs(self) -> Iterator[FileRef]:
        if self.artifact.cover is not None:
            yield self.artifact.cover
        for version in self.versions:
            for ref in (version.files.html, version.files.source, version.files.queries, version.files.cover):
                if ref is not None:
                    yield ref
        for page in self.pages:
            for page_version in page.versions:
                yield page_version.files.html
                yield page_version.files.source

    def counts(self) -> dict[str, int]:
        return {
            "versions": len(self.versions),
            "pages": len(self.pages),
            "comments": len(self.comments),
            "replies": sum(len(c.replies) for c in self.comments),
            "decisions": len(self.decisions),
        }

    def dump_json(self) -> bytes:
        return self.model_dump_json(by_alias=True, indent=2).encode("utf-8")


@dataclass(frozen=True)
class TransferLimits:
    max_transfer_bytes: int
    max_file_bytes: int
    max_manifest_bytes: int = MAX_MANIFEST_BYTES
    max_entries: int = MAX_ENTRIES

    @classmethod
    def from_config(cls) -> TransferLimits:
        from app.instance_config import artifacts_limits

        limits = artifacts_limits()
        return cls(
            max_transfer_bytes=int(limits["max_transfer_bytes"]),
            max_file_bytes=int(limits["max_html_bytes"]),
        )


def check_member_path(name: str) -> str:
    """The path if it is a safe relative archive path, else :class:`ArchiveInvalid`."""
    if not name or len(name) > MAX_PATH_CHARS:
        raise ArchiveInvalid("an entry has an empty or over-long path", reason="bad_path", member=name[:80])
    if name.startswith("/") or "\\" in name or ":" in name:
        raise ArchiveInvalid("an entry has an absolute or non-portable path", reason="bad_path", member=name)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ArchiveInvalid("an entry path holds control characters", reason="bad_path", member=name)
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ArchiveInvalid("an entry path escapes or is not normalised", reason="bad_path", member=name)
    return name


def _collision_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


class ArchiveWriter:
    """Writes files into a ZIP and stops at the byte budget.

    ``max_bytes`` bounds the total uncompressed bytes written, and
    ``max_file_bytes`` any one file, so an export that would not fit fails
    instead of filling the disk.
    """

    def __init__(self, fileobj: BinaryIO, *, max_bytes: int, max_file_bytes: int) -> None:
        self._zip = zipfile.ZipFile(fileobj, "w", allowZip64=True)
        self._max_bytes = max_bytes
        self._max_file_bytes = max_file_bytes
        self._written = 0
        self._seen: set[str] = set()

    def add_stream(self, path: str, chunks: Iterable[bytes], *, compress: bool = True) -> FileRef:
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
        with self._zip.open(info, "w", force_zip64=True) as out:
            for chunk in chunks:
                size += len(chunk)
                if size > self._max_file_bytes:
                    raise TooLarge(
                        f"{path} is over the {self._max_file_bytes} byte file limit",
                        hint="raise artifacts.limits.max_html_bytes in /admin/server-config",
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

    def add_bytes(self, path: str, data: bytes, *, compress: bool = True) -> FileRef:
        return self.add_stream(path, (data,), compress=compress)

    def add_manifest(self, manifest: Manifest) -> None:
        data = manifest.dump_json()
        if len(data) > MAX_MANIFEST_BYTES:
            raise TooLarge(f"the manifest is over the {MAX_MANIFEST_BYTES} byte limit")
        self.add_bytes(MANIFEST_NAME, data)

    def close(self) -> None:
        self._zip.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _scan_nul(value: Any, where: str) -> None:
    if isinstance(value, str):
        if "\x00" in value:
            raise ArchiveInvalid("the manifest holds a NUL character", reason="nul_character", member=where)
    elif isinstance(value, dict):
        for key, item in value.items():
            _scan_nul(key, where)
            _scan_nul(item, where)
    elif isinstance(value, list):
        for item in value:
            _scan_nul(item, where)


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


def _stream_member(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    file_cap: int,
    budget: list[int],
    keep: bool,
) -> tuple[str, int, bytes | None]:
    name = info.filename
    digest = hashlib.sha256()
    size = 0
    parts: list[bytes] = []
    text = name.endswith(_TEXT_SUFFIXES)
    decoder = codecs.getincrementaldecoder("utf-8")() if text else None
    nul = name.endswith(_NUL_SUFFIXES)
    try:
        with zf.open(info) as handle:
            while chunk := handle.read(READ_CHUNK):
                size += len(chunk)
                budget[0] -= len(chunk)
                if size > file_cap:
                    raise ArchiveInvalid(
                        f"{name} is over the {file_cap} byte file limit", reason="file_too_large", member=name
                    )
                if budget[0] < 0:
                    raise ArchiveInvalid(
                        "the archive expands past the transfer limit", reason="expanded_too_large", member=name
                    )
                if nul and b"\x00" in chunk:
                    raise ArchiveInvalid(f"{name} holds a NUL byte", reason="nul_character", member=name)
                if decoder is not None:
                    try:
                        decoder.decode(chunk)
                    except UnicodeDecodeError as exc:
                        raise ArchiveInvalid(f"{name} is not valid UTF-8", reason="invalid_utf8", member=name) from exc
                digest.update(chunk)
                if keep:
                    parts.append(chunk)
            if decoder is not None:
                try:
                    decoder.decode(b"", final=True)
                except UnicodeDecodeError as exc:
                    raise ArchiveInvalid(f"{name} is not valid UTF-8", reason="invalid_utf8", member=name) from exc
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as exc:
        raise ArchiveInvalid(f"{name} cannot be read from the archive", reason="corrupt", member=name) from exc
    return digest.hexdigest(), size, b"".join(parts) if keep else None


def read_manifest_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limits: TransferLimits) -> Manifest:
    if info.file_size > limits.max_manifest_bytes:
        raise ArchiveInvalid(
            f"{MANIFEST_NAME} is over the {limits.max_manifest_bytes} byte limit",
            reason="manifest_too_large",
            member=MANIFEST_NAME,
        )
    _digest, _size, data = _stream_member(
        zf, info, file_cap=limits.max_manifest_bytes, budget=[limits.max_manifest_bytes], keep=True
    )
    try:
        raw = json.loads(data or b"")
    except ValueError as exc:
        raise ArchiveInvalid(
            f"{MANIFEST_NAME} is not valid JSON", reason="manifest_json", member=MANIFEST_NAME
        ) from exc
    if not isinstance(raw, dict) or raw.get("format") != FORMAT_NAME:
        raise ArchiveInvalid("this is not an Agnes artifact export", reason="wrong_format", member=MANIFEST_NAME)
    if raw.get("schema") != SCHEMA_VERSION:
        raise ArchiveInvalid(
            f"unsupported export schema {raw.get('schema')!r}; this server reads schema {SCHEMA_VERSION}",
            reason="unsupported_schema",
            member=MANIFEST_NAME,
        )
    _scan_nul(raw, MANIFEST_NAME)
    try:
        return Manifest.model_validate(raw)
    except ValidationError as exc:
        found = exc.errors()
        where = ".".join(str(p) for p in found[0]["loc"]) if found else ""
        raise ArchiveInvalid(
            f"{MANIFEST_NAME} does not match the export schema at {where or 'the top level'}",
            reason="manifest_schema",
            member=MANIFEST_NAME,
        ) from exc


def validate_archive(path: str | Path, limits: TransferLimits) -> Manifest:
    """Fully validate an artifact ZIP on disk and return its manifest.

    Nothing is trusted from headers: expanded bytes are counted while
    decompressing, every declared file is hashed, and the archive must hold
    exactly the files its manifest declares.
    """
    size = os.path.getsize(path)
    if size > limits.max_transfer_bytes:
        raise TooLarge(
            f"the archive is {size} bytes, over the {limits.max_transfer_bytes} byte limit",
            hint="raise artifacts.limits.max_transfer_bytes in /admin/server-config",
        )
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        raise ArchiveInvalid("this is not a readable ZIP archive", reason="not_a_zip") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > limits.max_entries:
            raise ArchiveInvalid(f"the archive holds more than {limits.max_entries} entries", reason="too_many_entries")
        by_name: dict[str, zipfile.ZipInfo] = {}
        collisions: set[str] = set()
        declared_total = 0
        for info in infos:
            name = check_member_path(info.filename)
            problem = _entry_mode_error(info)
            if problem is not None:
                raise ArchiveInvalid(f"{name} is not a plain stored or deflated file", reason=problem, member=name)
            key = _collision_key(name)
            if key in collisions:
                raise ArchiveInvalid(
                    f"{name} duplicates or case-collides with another entry", reason="duplicate", member=name
                )
            collisions.add(key)
            by_name[name] = info
            declared_total += info.file_size
        if declared_total > limits.max_transfer_bytes:
            raise ArchiveInvalid(
                "the archive declares more expanded bytes than the transfer limit", reason="expanded_too_large"
            )
        if MANIFEST_NAME not in by_name:
            raise ArchiveInvalid(f"{MANIFEST_NAME} is missing", reason="no_manifest", member=MANIFEST_NAME)
        manifest = read_manifest_member(zf, by_name[MANIFEST_NAME], limits)
        refs: dict[str, FileRef] = {}
        for ref in manifest.file_refs():
            check_member_path(ref.path)
            if ref.path == MANIFEST_NAME:
                raise ArchiveInvalid("the manifest cannot declare itself", reason="bad_path", member=ref.path)
            if ref.path in refs:
                raise ArchiveInvalid(f"{ref.path} is declared twice", reason="duplicate", member=ref.path)
            refs[ref.path] = ref
        present = set(by_name) - {MANIFEST_NAME}
        undeclared = sorted(present - set(refs))
        if undeclared:
            raise ArchiveInvalid(
                f"{undeclared[0]} is not declared in the manifest", reason="undeclared_file", member=undeclared[0]
            )
        missing = sorted(set(refs) - present)
        if missing:
            raise ArchiveInvalid(f"{missing[0]} is declared but missing", reason="missing_file", member=missing[0])
        budget = [limits.max_transfer_bytes]
        for file_path, ref in refs.items():
            digest, read_size, _data = _stream_member(
                zf, by_name[file_path], file_cap=limits.max_file_bytes, budget=budget, keep=False
            )
            if read_size != ref.size:
                raise ArchiveInvalid(
                    f"{file_path} has a different size than the manifest says", reason="size_mismatch", member=file_path
                )
            if digest != ref.sha256:
                raise ArchiveInvalid(
                    f"{file_path} does not match its checksum", reason="checksum_mismatch", member=file_path
                )
    return manifest


def open_member(path: str | Path, member: str) -> bytes:
    """One validated archive file's bytes (call after :func:`validate_archive`)."""
    with zipfile.ZipFile(path) as zf:
        return zf.read(member)
