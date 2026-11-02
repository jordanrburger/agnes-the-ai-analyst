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

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from src.artifacts.errors import ArtifactError, TooLarge

FORMAT_NAME = "agnes-artifact-export"
SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
MAX_MANIFEST_BYTES = 128 * 1024 * 1024
MAX_JSON_DEPTH = 64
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
    trashed_at: AwareDatetime | None = None
    latest_version: int | None = None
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
    version_number: int | None = None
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
    created_at: AwareDatetime | None = None
    cover: FileRef | None = None
    cover_sha256: str | None = None
    imported_from: ImportedFrom | None = None


class Manifest(_Model):
    format: Literal["agnes-artifact-export"] = "agnes-artifact-export"
    schema_version: Literal[1] = Field(default=1, alias="schema")
    export_id: str
    exported_at: AwareDatetime
    source: SourceInfo
    complete: bool = True
    omissions: list[str] = Field(default_factory=list)
    artifact: ArtifactEntry
    versions: list[VersionEntry]
    pages: list[PageEntry] = Field(default_factory=list)
    comments: list[CommentEntry] = Field(default_factory=list)
    decisions: list[DecisionEntry] = Field(default_factory=list)
    related_links: list[RelatedLink] = Field(default_factory=list)
    excluded: list[str] = Field(default_factory=lambda: list(EXCLUDED))

    def file_entries(self) -> Iterator[tuple[str, FileRef]]:
        if self.artifact.cover is not None:
            yield "cover", self.artifact.cover
        for version in self.versions:
            yield "html", version.files.html
            for role, ref in (
                ("source", version.files.source),
                ("queries", version.files.queries),
                ("cover", version.files.cover),
            ):
                if ref is not None:
                    yield role, ref
        for page in self.pages:
            for page_version in page.versions:
                yield "html", page_version.files.html
                yield "source", page_version.files.source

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


class ExportTooLarge(ArtifactError):
    """The metadata of the artifact alone is over the manifest budget."""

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

    @classmethod
    def from_config(cls) -> TransferLimits:
        from app.instance_config import artifacts_limits

        limits = artifacts_limits()
        return cls(
            max_transfer_bytes=int(limits["max_transfer_bytes"]),
            max_file_bytes=int(limits["max_html_bytes"]),
            max_manifest_bytes=int(limits["max_transfer_manifest_bytes"]),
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


def _corrupt(name: str, why: str = "cannot be read from the archive") -> ArchiveInvalid:
    return ArchiveInvalid(f"{name} {why}", reason="corrupt", member=name)


def _entry_chunks(fh: BinaryIO, info: zipfile.ZipInfo, archive_size: int) -> Iterator[bytes]:
    """The entry's content, decompressed by our own bounded loop.

    The compressed stream must end exactly where the central directory says
    and produce exactly the declared size and CRC, so nothing in a header is
    taken on trust.
    """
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
                    f"{name} is over the {file_cap} byte file limit", reason="file_too_large", member=name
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
    """Count the real central-directory records before ``ZipFile`` allocates them.

    The entry counts in the end record are only a claim: the records are
    walked with bounded reads and must agree with it.
    """
    tail_len = min(size, 65535 + 22 + 20)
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
        if entries == 0xFFFF or cd_size == 0xFFFFFFFF or _cd_offset == 0xFFFFFFFF:
            loc = tail[pos - 20 : pos] if pos >= 20 else b""
            if len(loc) != 20 or loc[:4] != b"PK\x06\x07":
                raise ArchiveInvalid("the ZIP64 end record is missing", reason="bad_directory")
            z64_offset = struct.unpack("<4sLQL", loc)[2]
            if z64_offset + 56 > size:
                raise ArchiveInvalid("the ZIP64 end record is missing", reason="bad_directory")
            fh.seek(z64_offset)
            rec = fh.read(56)
            if len(rec) != 56 or rec[:4] != b"PK\x06\x06":
                raise ArchiveInvalid("the ZIP64 end record is missing", reason="bad_directory")
            entries, cd_size = struct.unpack("<QQ", rec[32:48])
            directory_end = z64_offset
        if entries > limits.max_entries or cd_size > limits.max_entries * 1024:
            raise ArchiveInvalid(f"the archive holds more than {limits.max_entries} entries", reason="too_many_entries")
        if cd_size > directory_end:
            raise ArchiveInvalid("the ZIP central directory is damaged", reason="bad_directory")
        actual = _count_directory_records(fh, directory_end - cd_size, cd_size, limits.max_entries)
    if actual > limits.max_entries:
        raise ArchiveInvalid(f"the archive holds more than {limits.max_entries} entries", reason="too_many_entries")
    if actual != entries:
        raise ArchiveInvalid("the ZIP entry count does not match its directory", reason="bad_directory")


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
        if type(schema) is not int or schema != SCHEMA_VERSION:
            raise ArchiveInvalid(
                f"unsupported export schema {schema!r}; this server reads schema {SCHEMA_VERSION}",
                reason="unsupported_schema",
                member=MANIFEST_NAME,
            )
        _scan_json(raw, MANIFEST_NAME)
        return Manifest.model_validate(raw)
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


def _canonical(ref: FileRef | None, path: str) -> None:
    if ref is not None and ref.path != path:
        raise ArchiveInvalid(f"{ref.path} is not at its canonical path", reason="bad_path", member=ref.path)


def _canonical_cover(ref: FileRef | None, prefix: str) -> None:
    if ref is not None and not re.fullmatch(f"{prefix}{_COVER_PATH}", ref.path):
        raise ArchiveInvalid(f"{ref.path} is not at its canonical path", reason="bad_path", member=ref.path)


def check_consistency(manifest: Manifest) -> None:
    """Identities are unique, references resolve, and every file sits at its canonical path."""
    numbers = _unique("version number", [v.number for v in manifest.versions])
    art = manifest.artifact
    if art.head_version is not None and art.head_version not in numbers:
        raise _inconsistent("the artifact head_version is not one of its versions")
    _canonical_cover(art.cover, "")
    for version in manifest.versions:
        base = f"versions/v{version.number}"
        files = version.files
        _canonical(files.html, f"{base}/index.html")
        _canonical(files.source, f"{base}/source.md")
        _canonical(files.queries, f"{base}/queries.json")
        _canonical_cover(files.cover, f"{base}/")
        if version.base_version is not None and version.base_version not in numbers:
            raise _inconsistent(f"version {version.number} is based on a version the archive does not hold")
    _unique("page id", [p.id for p in manifest.pages])
    for page in manifest.pages:
        if not _SAFE_ID.match(page.id):
            raise _inconsistent("a page id is not a plain identifier")
        page_numbers = _unique(f"page {page.id} version number", [v.number for v in page.versions])
        if page.head_version is not None and page.head_version not in page_numbers:
            raise _inconsistent(f"page {page.id} head_version is not one of its versions")
        for pv in page.versions:
            base = f"pages/{page.id}/v{pv.number}"
            _canonical(pv.files.html, f"{base}/index.html")
            _canonical(pv.files.source, f"{base}/source.md")
            if pv.base_version is not None and pv.base_version not in page_numbers:
                raise _inconsistent(f"page {page.id} version {pv.number} is based on a version the archive lacks")
    thread_ids = _unique("comment id", [c.id for c in manifest.comments])
    _unique("reply id", [r.id for c in manifest.comments for r in c.replies])
    for comment in manifest.comments:
        for number in (comment.version_number, comment.addressed_in_version):
            if number is not None and number not in numbers:
                raise _inconsistent(f"comment {comment.id} points at a version the archive does not hold")
    decision_ids = _unique("decision id", [d.id for d in manifest.decisions])
    supersedes: dict[str, str] = {}
    for decision in manifest.decisions:
        if decision.version_number is not None and decision.version_number not in numbers:
            raise _inconsistent(f"decision {decision.id} points at a version the archive does not hold")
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


def validate_archive(path: str | Path, limits: TransferLimits) -> Manifest:
    """Fully validate an artifact ZIP on disk and return its manifest.

    Nothing is trusted from headers: entries are decompressed by a bounded
    loop that must end exactly at the declared size and CRC, every declared
    file is hashed, and the archive must hold exactly the files its manifest
    declares at their canonical paths.
    """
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
        by_name: dict[str, zipfile.ZipInfo] = {}
        collisions: set[str] = set()
        declared_total = 0
        listed = zf.infolist()
        if len(listed) > limits.max_entries:
            raise ArchiveInvalid(f"the archive holds more than {limits.max_entries} entries", reason="too_many_entries")
        for info in listed:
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
        for file_path, (role, ref) in refs.items():
            digest, read_size, _data = _stream_member(
                fh,
                by_name[file_path],
                size,
                file_cap=limits.max_file_bytes,
                budget=budget,
                text=role in _TEXT_ROLES,
                keep=False,
            )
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
    return manifest
