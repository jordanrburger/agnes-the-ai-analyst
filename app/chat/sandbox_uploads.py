"""Getting a chat workspace's ``uploads/`` into an engine-backed sandbox.

``POST /api/chat/uploads`` writes what the user hands in — a pasted
screenshot, a CSV from the "+" menu, a deck — into the caller's workspace
``uploads/`` (``app/chat/workdir.py``), and the composer then names the file
in the message it sends: *"[Attached file: uploads/<name> …]"*. Making that
path true in the sandbox is the provider's job, and the two providers do it
very differently:

* the **docker** provider bind-mounts the session dir, whose ``uploads``
  entry is a symlink to the live workspace directory, so a file is there the
  moment it lands — including one pasted mid-session;
* the **kai-agent engine** provider mounts nothing. Its sandbox is filled
  from the host over exactly two channels, and NEITHER of them carried
  ``uploads/`` before #2589: the upload succeeded, the toast was reassuring,
  and the model correctly reported that the path in its own prompt did not
  exist.

This module is the shared, side-effect-free half of filling both channels.
They are complementary, not alternatives, because of where each one is
bounded:

``GET /api/kai/workspace`` (the per-session tarball)
    Carries whole files — its cap is 100 MiB — but the engine fetches it
    only on a turn that starts a FRESH SDK process (``fetchPayload`` is
    spawn-scoped; a turn that reconnects to the running process does no
    workspace work at all). So it delivers every upload that exists when a
    sandbox is built or rebuilt, and nothing that appears afterwards.

the turn's own ``file`` message parts
    Written into ``<workspace>/uploads/<name>`` by the engine on EVERY turn,
    spawn or reconnect, and ordered after workspace materialization so the
    user's own file always wins a name collision. This is the only channel
    that reaches a live sandbox mid-conversation — but the engine caps
    ``/api/*`` request bodies at 1 MiB, and a data URL is base64, so only a
    small attachment fits.

Hence :data:`MAX_TURN_UPLOAD_BYTES` (what may ride a turn) and
:data:`MAX_ARCHIVE_UPLOAD_BYTES` (what may ride the tarball) are different
numbers for different reasons, and an upload too big for the first and
arriving after the second is delivered by neither — which is what
:func:`undeliverable_note` exists to say out loud rather than let the model
be blamed for a missing file.

Saying it, though, requires knowing which files the tarball took, and the
turn cannot infer that: the engine alone decides whether a turn materializes
a payload or reconnects to a process that already read one — a pre-warm
(``KaiEngineProvider.prepare``) can even have done it before Agnes holds a
handle for the chat at all. So the side that DOES know records it:
:func:`record_archive_uploads` is called where the payload is built
(``app/api/kai.py``) and :func:`archive_uploads` reads it back at turn time,
through the coordination backend so an api-role process and a gateway-role
process share one answer. ``None`` means "no record" — never "nothing was
delivered" — and nothing is claimed undeliverable on a guess.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Collection, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

logger = logging.getLogger(__name__)

#: Raw bytes of attachments allowed to ride ONE turn as ``file`` parts.
#:
#: The engine caps ``/api/*`` request bodies at 1 MiB (``API_BODY_LIMIT_BYTES``)
#: and a data URL inflates by 4/3, so 640 KiB of file leaves ~875 KiB of
#: base64 plus room for the message text and the JSON envelope. Deliberately
#: not derived from ``MAX_CHAT_UPLOAD_BYTES`` (20 MiB): that is what an upload
#: may WEIGH, this is what one turn may CARRY, and they are set by different
#: systems.
MAX_TURN_UPLOAD_BYTES = 640 * 1024

#: The engine's own cap on an ``/api/*`` request body (``API_BODY_LIMIT_BYTES``)
#: and what :func:`turn_upload_budget` holds back from it for everything on a
#: turn that is not file bytes — the JSON envelope, two uuids, the message
#: text's own framing, one data-URL prefix and filename per attachment.
_ENGINE_REQUEST_LIMIT_BYTES = 1024 * 1024
_ENGINE_REQUEST_RESERVE_BYTES = 32 * 1024

#: Raw bytes of uploads allowed into one workspace tarball.
#:
#: Well under ``_MAX_WORKSPACE_ARCHIVE_BYTES`` (100 MiB, the engine's own cap,
#: enforced on the wire AND on the summed member sizes before extraction): the
#: rest of the archive is the workspace template plus overlays, and the engine
#: re-fetches the whole thing on every SDK spawn, so uploads must leave room
#: for the tree rather than crowd it out. A workspace that has accumulated
#: more than this ships its newest uploads and logs what it dropped.
MAX_ARCHIVE_UPLOAD_BYTES = 48 * 1024 * 1024

#: Files under ``uploads/`` that Agnes wrote itself and no sandbox here can
#: use. ``extract.duckdb`` is the workspace-local table registration
#: ``POST /api/chat/uploads`` builds for ``agnes query`` — and the engine's
#: sandbox has no ``agnes`` CLI at all (the workspace prompt is rendered with
#: ``has_cli=False``), so shipping it would spend megabytes of every spawn's
#: archive on a file nothing there can open. The CSV it was built FROM still
#: ships; that is the file the user attached.
#:
#: Exact names, never a prefix: the upload endpoint's filename rule admits
#: ``extract.duckdb.csv``, and a prefix test would classify a user's own file
#: as Agnes bookkeeping and drop it from BOTH channels — silently, since a
#: file nothing considers deliverable also never reaches the undeliverable
#: note. The set is finite because only ``_register_workspace_table`` writes
#: here: the database and the write-ahead log DuckDB keeps beside it (its
#: ``.tmp`` companion is a directory, which is skipped as a non-file anyway).
_DERIVED_NAMES = frozenset({"extract.duckdb", "extract.duckdb.wal"})

#: How long a chat's archive record outlives the fetch that wrote it.
#:
#: Long enough to outlive the sandbox it describes, which is the only thing
#: that makes it wrong to forget: the engine PAUSES an idle sandbox rather
#: than destroying it (`E2B_SANDBOX_TIMEOUT_MS`, `lifecycle: onTimeout:
#: 'pause'`) and the next turn resumes it, so a chat picked up a week later
#: can still be holding the files this record describes. Expiry is not a
#: failure — an expired record reads as "no record", which suppresses the
#: undeliverable note and costs one idempotent re-send of what fits a turn —
#: but it is pure waste, and the record is a few hundred bytes per chat.
_ARCHIVE_RECORD_TTL_S = 30 * 24 * 3600


@dataclass(frozen=True)
class UploadEntry:
    """One file in a workspace's ``uploads/``, as the delivery paths see it."""

    name: str
    path: Path
    size: int
    mtime_ns: int
    inode: int

    @property
    def stamp(self) -> tuple[int, int, int]:
        """Identity for "has this exact file already been delivered?".

        Not the name alone: re-uploading under the same name is how a user
        corrects a file, and a delivery path that remembered names would
        leave the sandbox holding the superseded one.

        Size, mtime AND inode. The first two miss a same-size replacement
        landing inside one timestamp tick, which is only improbable rather
        than impossible on a filesystem with coarse timestamps; the upload
        endpoint moves each file in from a temp path, so a replacement is a
        different inode whatever the clock did. Inode numbers are reused over
        time, which is why it is a third component and not the identity.
        """
        return (self.size, self.mtime_ns, self.inode)


def list_uploads(
    uploads_dir: Path | None, *, visible_names: Collection[str] | Mapping[str, Path] | None = None
) -> list[UploadEntry]:
    """Every deliverable file in ``uploads_dir``, newest first.

    Top-level regular files only. A symlink is skipped whatever it points at
    (the engine rejects the whole tarball on a non-file member, and nothing
    writes one here); a subdirectory is skipped because the engine's uploads
    namespace is flat — it sanitizes separators out of the name it writes.

    Newest first is the budget order: when a workspace holds more than a
    channel may carry, what the user just attached is what they are asking
    about. Ties break on name so the result is deterministic for a given
    directory state — the tarball's byte-stability promise depends on it.

    ``visible_names`` is the per-chat scoping gate (TEAG-212): a user has ONE
    flat uploads directory shared by every chat, and without this every file
    in it would be delivered into every chat's sandbox, including a running
    one unrelated to where the file was attached. ``None`` means "no scoping
    known" (e.g. the PG-only visibility table is unavailable on a DuckDB
    backend) and degrades to "list nothing" — never to "list everything" —
    because failing OPEN here is exactly the leak this parameter exists to
    close. Pass the empty frozenset explicitly for "this chat has no visible
    uploads", which reads identically for this function but lets a caller
    that computed the set at all still be told apart from one that could not.
    """
    if uploads_dir is None or not visible_names:
        return []
    entries: list[UploadEntry] = []
    for name in sorted(visible_names):
        if name in _DERIVED_NAMES or name != Path(name).name or name in (".", ".."):
            continue
        child = visible_names[name] if isinstance(visible_names, Mapping) else uploads_dir / name
        try:
            if child.is_symlink() or not child.is_file():
                continue
            stat = child.stat()
        except (OSError, ValueError):
            continue
        entries.append(
            UploadEntry(name=name, path=child, size=stat.st_size, mtime_ns=stat.st_mtime_ns, inode=stat.st_ino)
        )
    entries.sort(key=lambda e: (-e.mtime_ns, e.name))
    return entries


def within_budget(entries: list[UploadEntry], budget_bytes: int) -> tuple[list[UploadEntry], list[UploadEntry]]:
    """Split ``entries`` into (fits, dropped) against a raw-byte budget.

    Order is preserved, so a caller that passed :func:`list_uploads`'s output
    keeps newest-first. A single file larger than the whole budget is dropped
    rather than truncated — half a spreadsheet is not a smaller answer, it is
    a wrong one — and the walk CONTINUES past it, so one oversized file does
    not shadow the small ones behind it.
    """
    fits: list[UploadEntry] = []
    dropped: list[UploadEntry] = []
    used = 0
    for entry in entries:
        if used + entry.size <= budget_bytes:
            fits.append(entry)
            used += entry.size
        else:
            dropped.append(entry)
    return fits, dropped


def is_refused_ooxml(entry: UploadEntry) -> bool:
    from src.ingest.convert import oversized_ooxml_reason

    try:
        return oversized_ooxml_reason(entry.path) is not None
    except Exception:
        logger.warning("sandbox_uploads: size guard failed for %s; treating it as allowed", entry.name, exc_info=True)
        return False


def selected_archive_uploads(
    uploads_dir: Path | None,
    *,
    budget_bytes: int = MAX_ARCHIVE_UPLOAD_BYTES,
    visible_names: frozenset[str] | None = None,
) -> list[UploadEntry]:
    """The uploads the workspace tarball may carry, under the archive budget.

    ``budget_bytes`` is what is LEFT for uploads once the rest of the tree is
    counted, so the caller passes the smaller of this module's ceiling and the
    engine's remaining extracted allowance. Uploads are the only member set
    here that a user grows without bound, so they are the ones that yield.

    ``visible_names`` — see :func:`list_uploads`: the per-chat scoping gate.
    """
    entries = list_uploads(uploads_dir, visible_names=visible_names)
    refused = [e for e in entries if is_refused_ooxml(e)]
    if refused:
        logger.warning(
            "kai workspace: %d upload(s) refused by the Office size guard not shipped: %s",
            len(refused),
            ", ".join(e.name for e in refused),
        )
        entries = [e for e in entries if e not in refused]
    fits, dropped = within_budget(entries, budget_bytes)
    if dropped:
        logger.warning(
            "kai workspace: %d upload(s) over the %d-byte archive budget not shipped: %s",
            len(dropped),
            budget_bytes,
            ", ".join(e.name for e in dropped),
        )
    return fits


def archive_arcname(entry: UploadEntry) -> str:
    """``uploads/<name>`` — the same path the composer's message names and
    ``app/chat/workdir.py`` links, so one promise is kept by both providers."""
    return f"uploads/{entry.name}"


def archive_members(uploads_dir: Path | None, *, visible_names: frozenset[str] | None = None) -> dict[str, Path]:
    """``{arcname: path}`` for the workspace tarball, under the archive budget."""
    return {archive_arcname(e): e.path for e in selected_archive_uploads(uploads_dir, visible_names=visible_names)}


def _archive_record_key(chat_id: str) -> str:
    return f"kai:workspace-uploads:{chat_id}"


def record_archive_uploads(chat_id: str, entries: list[UploadEntry]) -> None:
    """Remember which uploads the workspace tarball just served ``chat_id``.

    Written where the payload is BUILT, because that is the only place that
    knows what went into it. The turn path reads it back through
    :func:`archive_uploads` to avoid two opposite mistakes: re-sending a file
    the sandbox was built with, and telling the agent a file is undeliverable
    when the payload carried it.

    Takes the entries as they were SELECTED and re-checks each one against
    disk, recording only those still identical. A file the user replaced
    between selection and this call went into the tarball as its old bytes,
    and a record naming the new stamp would suppress the very re-send that
    fixes it — so an unverifiable entry is left out, which costs one
    idempotent re-send instead. Errs toward delivering twice, never toward
    not delivering.

    Best-effort. A coordination backend that is down costs the note its
    evidence, never a turn.
    """
    if not chat_id:
        return
    stamps: dict[str, list[int]] = {}
    for entry in entries:
        try:
            stat = entry.path.stat()
        except OSError:
            continue
        if (stat.st_size, stat.st_mtime_ns, stat.st_ino) != entry.stamp:
            continue
        stamps[entry.name] = list(entry.stamp)
    entries_payload = stamps
    try:
        from app.coordination.factory import coordination

        coordination().kv_set(_archive_record_key(chat_id), json.dumps(entries_payload), ttl_s=_ARCHIVE_RECORD_TTL_S)
        coordination().kv_set(_workspace_generation_key(chat_id), uuid.uuid4().hex, ttl_s=_ARCHIVE_RECORD_TTL_S)
    except Exception:
        logger.debug("kai workspace: could not record the archive's uploads for %s", chat_id, exc_info=True)


def clear_archive_uploads(chat_id: str) -> None:
    if not chat_id:
        return
    try:
        from app.coordination.factory import coordination

        coordination().kv_delete(_archive_record_key(chat_id))
        coordination().kv_delete(_workspace_generation_key(chat_id))
    except Exception:
        logger.debug("kai workspace: could not clear the archive record for %s", chat_id, exc_info=True)


def archive_uploads(chat_id: str) -> dict[str, tuple[int, int, int]] | None:
    """What the last workspace tarball served to ``chat_id`` carried, or
    ``None`` when this deployment has no record of one.

    ``None`` is load-bearing and is NOT an empty dict: it means the question
    "did the payload carry this file?" has no answer here, which is the cue to
    stay quiet rather than claim anything is undeliverable.
    """
    if not chat_id:
        return None
    try:
        from app.coordination.factory import coordination

        raw = coordination().kv_get(_archive_record_key(chat_id))
    except Exception:
        logger.debug("kai workspace: could not read the archive record for %s", chat_id, exc_info=True)
        return None
    if not raw:
        return None
    try:
        loaded = json.loads(raw)
        return {name: (int(size), int(mtime), int(inode)) for name, (size, mtime, inode) in loaded.items()}
    except (ValueError, TypeError):
        return None


def visible_upload_paths(user_email: str, chat_id: str) -> dict[str, Path]:
    """Display name -> storage path of ``user_email``'s uploads visible in
    ``chat_id`` (TEAG-212).

    The one place delivery decides "which files may this chat see, and where
    their bytes are" — every caller in this module, ``app/api/kai.py``, the
    docker session sync and the session-files API goes through it rather than
    re-resolving ``chat_uploads_repo()`` itself, so a future backend or caching
    change can never leave one delivery path scoped and another wide open.

    Two uploads sharing a display name can both be visible in one chat (an
    attached file and the chat's own upload of the same name); the newest
    whose bytes are still on disk wins, since the sandbox path
    ``uploads/<name>`` can name only one.

    Fails CLOSED: the PG-only visibility table is unavailable on a DuckDB
    app-state backend (``RequiresPostgresBackend``) or any other repository
    error, and both degrade to an empty mapping — no uploads delivered —
    rather than falling back to "show everything", which is the exact leak
    this function exists to close.
    """
    if not user_email or not chat_id:
        return {}
    try:
        from app.chat.workdir import contained_upload_path
        from src.repositories import chat_uploads_repo

        paths: dict[str, Path] = {}
        for row in chat_uploads_repo().visible_uploads(user_email, chat_id):
            name = str(row["filename"])
            if name in paths:
                continue
            path = contained_upload_path(user_email, row)
            if path is not None and path.is_file():
                paths[name] = path
        return paths
    except Exception:
        logger.warning(
            "sandbox_uploads: could not resolve upload visibility for %s/%s; delivering none",
            user_email,
            chat_id,
            exc_info=True,
        )
        return {}


def visible_upload_names(user_email: str, chat_id: str) -> frozenset[str]:
    return frozenset(visible_upload_paths(user_email, chat_id))


_REFERENCED_UPLOAD_RE = re.compile(r"(?<![\w/])uploads/([A-Za-z0-9][A-Za-z0-9._\-]{0,199})")


def referenced_upload_names(texts: Iterable[str]) -> list[str]:
    seen: list[str] = []
    for text in texts:
        for match in _REFERENCED_UPLOAD_RE.finditer(text or ""):
            if match.group(1) not in seen:
                seen.append(match.group(1))
    return seen


def rescope_referenced_uploads(owner_email: str, texts: Iterable[str], chat_id: str, *, source_chat_id: str) -> int:
    names = referenced_upload_names(texts)
    if not names:
        return 0
    from src.repositories import chat_uploads_repo

    repo = chat_uploads_repo()
    visible: dict[str, dict] = {}
    for row in repo.visible_uploads(owner_email, source_chat_id) or ():
        visible.setdefault(str(row["filename"]), row)
    attached = 0
    for name in names:
        row = visible.get(name)
        if row is not None and repo.attach(owner_email=owner_email, upload_id=str(row["id"]), chat_id=chat_id):
            attached += 1
    return attached


def turn_upload_budget(text: str) -> int:
    """Raw attachment bytes this turn may carry, given the message it carries.

    :data:`MAX_TURN_UPLOAD_BYTES` bounds the FILES; the engine's 1 MiB limit
    bounds the whole request, and the message text shares that allowance. A
    budget that counted only files would let a long question plus a
    just-fitting attachment cross the limit — and the engine refuses the
    request whole, so the user loses their question as well as their file,
    which is a strictly worse failure than one skipped attachment.

    Base64 is 4/3 of the raw bytes; the reserve covers the JSON envelope, the
    message and part ids, the data-URL prefixes and the filenames.
    """
    room = _ENGINE_REQUEST_LIMIT_BYTES - _ENGINE_REQUEST_RESERVE_BYTES - len(text.encode("utf-8"))
    return max(0, min(MAX_TURN_UPLOAD_BYTES, room * 3 // 4))


def pending_turn_uploads(
    uploads_dir: Path | None,
    delivered: dict[str, tuple[int, int, int]],
    *,
    budget_bytes: int = MAX_TURN_UPLOAD_BYTES,
    visible_names: frozenset[str] | None = None,
    priority_names: frozenset[str] = frozenset(),
) -> tuple[list[UploadEntry], list[UploadEntry]]:
    """``(ship_now, too_big)`` for one turn, given what this sandbox already has.

    ``delivered`` maps name → :attr:`UploadEntry.stamp` for files already in
    the sandbox, by either channel. Everything else is new to it and rides
    this turn if it fits ``budget_bytes`` (see :func:`turn_upload_budget`).

    ``too_big`` holds only files over :data:`MAX_TURN_UPLOAD_BYTES` — the
    CHANNEL's ceiling, which no turn can ever carry. A file that merely did
    not fit what was left of THIS turn (a long message, or a newer upload
    ahead of it) is simply deferred and rides a later one, so it must not be
    announced as needing a new conversation: the caller turns ``too_big`` into
    :func:`undeliverable_note`, and that note would be a lie about a file
    arriving two turns from now.

    ``visible_names`` — see :func:`list_uploads`: the per-chat scoping gate.
    """
    fresh = [e for e in list_uploads(uploads_dir, visible_names=visible_names) if delivered.get(e.name) != e.stamp]
    fresh.sort(key=lambda e: e.name not in priority_names)
    too_big = [e for e in fresh if e.size > MAX_TURN_UPLOAD_BYTES]
    small = [e for e in fresh if e.size <= MAX_TURN_UPLOAD_BYTES]
    refused = [e for e in small if is_refused_ooxml(e)]
    too_big.extend(refused)
    ship, _deferred = within_budget([e for e in small if e not in refused], budget_bytes)
    return ship, too_big


def _data_part(name: str, raw: bytes) -> dict[str, str]:
    return {
        "type": "file",
        "filename": name,
        "mediaType": "application/octet-stream",
        "url": "data:application/octet-stream;base64," + base64.b64encode(raw).decode("ascii"),
    }


def file_part(entry: UploadEntry) -> dict[str, str]:
    """One engine ``file`` message part carrying ``entry``'s bytes.

    The media type is ``application/octet-stream`` for every attachment, and
    that is a routing decision rather than a description. The engine
    partitions a turn's files: an ``image/*`` or ``application/pdf`` part
    becomes a native content block in the prompt and is NOT written to disk,
    while everything else is written to ``uploads/<name>``. Only the second
    makes the path in the user's own message true, and only the second matches
    what the docker provider does with the same file — so every attachment
    takes it. Nothing is lost by it: the agent's Read tool renders an image or
    a PDF from disk.
    """
    return _data_part(entry.name, entry.path.read_bytes())


TEXT_SIDECAR_EXTENSIONS = frozenset({".pdf", ".docx", ".pptx"})

CONVERTIBLE_EXTENSIONS = frozenset({".docx", ".pptx", ".potx", ".odt", ".odp", ".rtf", ".doc", ".ppt"})

_MIN_SIDECAR_BYTES = 1024

EXTRACTION_TIMEOUT_S = 120

_NOTE_ALLOWANCE_BYTES = 16 * 1024

_MAX_SIDECARS_PER_TURN = 8

_MAX_NAMES_IN_NOTE = 5

DEFAULT_SIDECAR_MAX_PARTS = 40

_EXTRACTION_WORKERS = 2

_FINISHED_EXTRACTIONS_KEPT = 8

_extraction_pool = ThreadPoolExecutor(max_workers=_EXTRACTION_WORKERS, thread_name_prefix="sidecar-extract")
_extractions: OrderedDict[tuple[str, int, int, int, int], Future] = OrderedDict()
_extractions_lock = threading.Lock()


@dataclass(frozen=True)
class TextSidecar:
    source: UploadEntry
    name: str
    text: str
    truncated: bool
    part: int
    has_more: bool
    sent_bytes: int
    total_bytes: int
    capped: bool = False
    converted_to: str | None = None
    extraction_capped: bool = False


@dataclass(frozen=True)
class SidecarPlan:
    sidecars: list[TextSidecar]
    deferred: list[UploadEntry]
    failed: list[UploadEntry]
    unreadable: list[UploadEntry]
    progress_updates: dict[str, dict | None]
    refused: list[UploadEntry] = field(default_factory=list)
    converting: list[UploadEntry] = field(default_factory=list)


def has_text_sidecar_extension(filename: str) -> bool:
    return Path(filename).suffix.lower() in TEXT_SIDECAR_EXTENSIONS


def has_convertible_extension(filename: str) -> bool:
    return Path(filename).suffix.lower() in CONVERTIBLE_EXTENSIONS


def sidecar_name(entry: UploadEntry) -> str:
    return f"{entry.name}.txt"


def _sidecar_part_name(base_name: str, part: int) -> str:
    return f"{base_name}.part{part}.txt"


DEFAULT_SIDECAR_PROGRESS_TTL_HOURS = 24


def _sidecar_progress_key(chat_id: str) -> str:
    return f"kai:sidecar-progress:{chat_id}"


def load_sidecar_progress(chat_id: str, *, max_age_s: float | None = None) -> dict[str, dict]:
    if not chat_id:
        return {}
    try:
        from app.coordination.factory import coordination

        raw = coordination().kv_get(_sidecar_progress_key(chat_id))
    except Exception:
        logger.debug("kai workspace: could not read sidecar progress for %s", chat_id, exc_info=True)
        return {}
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
        if not isinstance(loaded, dict):
            return {}
    except (ValueError, TypeError):
        return {}
    if max_age_s is None:
        return loaded
    now = time.time()
    fresh: dict[str, dict] = {}
    for name, entry in loaded.items():
        if not isinstance(entry, dict):
            continue
        try:
            saved_at = float(entry["saved_at"])
        except (KeyError, TypeError, ValueError):
            continue
        if now - saved_at <= max_age_s:
            fresh[name] = entry
    return fresh


def save_sidecar_progress(
    chat_id: str, progress: dict[str, dict], *, ttl_s: int = DEFAULT_SIDECAR_PROGRESS_TTL_HOURS * 3600
) -> None:
    if not chat_id:
        return
    try:
        from app.coordination.factory import coordination

        if progress:
            stamped = {name: {**entry, "saved_at": time.time()} for name, entry in progress.items()}
            coordination().kv_set(_sidecar_progress_key(chat_id), json.dumps(stamped), ttl_s=ttl_s)
        else:
            coordination().kv_delete(_sidecar_progress_key(chat_id))
    except Exception:
        logger.debug("kai workspace: could not save sidecar progress for %s", chat_id, exc_info=True)


def _sidecar_terminal_key(chat_id: str) -> str:
    return f"kai:sidecar-terminal:{chat_id}"


def _workspace_generation_key(chat_id: str) -> str:
    return f"kai:workspace-generation:{chat_id}"


def _workspace_generation(chat_id: str) -> str | None:
    try:
        from app.coordination.factory import coordination

        return coordination().kv_get(_workspace_generation_key(chat_id)) or None
    except Exception:
        logger.debug("kai workspace: could not read the workspace generation for %s", chat_id, exc_info=True)
        return None


def load_sidecar_terminal(chat_id: str) -> dict[str, tuple[tuple[int, ...], int | None]]:
    if not chat_id:
        return {}
    try:
        from app.coordination.factory import coordination

        raw = coordination().kv_get(_sidecar_terminal_key(chat_id))
        loaded = json.loads(raw) if raw else {}
    except Exception:
        logger.debug("kai workspace: could not read sidecar terminal record for %s", chat_id, exc_info=True)
        return {}
    if not isinstance(loaded, dict):
        return {}
    generation = _workspace_generation(chat_id)
    now = time.time()
    fresh: dict[str, tuple[tuple[int, ...], int | None]] = {}
    for name, entry in loaded.items():
        try:
            if now - float(entry["saved_at"]) > _ARCHIVE_RECORD_TTL_S or entry.get("generation") != generation:
                continue
            cap = entry.get("cap")
            fresh[name] = (tuple(int(v) for v in entry["stamp"]), int(cap) if cap is not None else None)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return fresh


def record_sidecar_terminal(
    chat_id: str, completed: Iterable[UploadEntry], capped: Iterable[UploadEntry], *, max_parts: int
) -> None:
    completed, capped = list(completed), list(capped)
    if not chat_id or not (completed or capped):
        return
    try:
        from app.coordination.factory import coordination

        raw = coordination().kv_get(_sidecar_terminal_key(chat_id))
        record = json.loads(raw) if raw else {}
        if not isinstance(record, dict):
            record = {}
        now = time.time()
        generation = _workspace_generation(chat_id)
        record = {
            name: entry
            for name, entry in record.items()
            if isinstance(entry, dict)
            and now - float(entry.get("saved_at", 0)) <= _ARCHIVE_RECORD_TTL_S
            and entry.get("generation") == generation
        }
        for entry in completed:
            record[entry.name] = {"stamp": list(entry.stamp), "saved_at": now, "generation": generation}
        for entry in capped:
            record[entry.name] = {
                "stamp": list(entry.stamp),
                "saved_at": now,
                "generation": generation,
                "cap": max_parts,
            }
        coordination().kv_set(_sidecar_terminal_key(chat_id), json.dumps(record), ttl_s=_ARCHIVE_RECORD_TTL_S)
    except Exception:
        logger.debug("kai workspace: could not save sidecar terminal record for %s", chat_id, exc_info=True)


def _cursor_of(state: object, stamp: tuple[int, int, int]) -> tuple[int, int] | None:
    if not isinstance(state, dict):
        return None
    stored_stamp = state.get("stamp")
    if not isinstance(stored_stamp, (list, tuple)) or tuple(stored_stamp) != tuple(stamp):
        return None
    offset, part = state.get("offset"), state.get("part")
    if type(offset) is not int or type(part) is not int or offset < 0 or part < 0:
        return None
    return offset, part


def _starts_inside_character(encoded: bytes, offset: int) -> bool:
    return 0 < offset < len(encoded) and (encoded[offset] & 0xC0) == 0x80


class ExtractedText(str):
    capped: bool

    def __new__(cls, text: str, capped: bool = False) -> Self:
        instance = super().__new__(cls, text)
        instance.capped = capped
        return instance


_MAX_EXTRACTED_TEXT_BYTES = DEFAULT_SIDECAR_MAX_PARTS * MAX_TURN_UPLOAD_BYTES


def _extraction_key(path: Path, max_bytes: int = _MAX_EXTRACTED_TEXT_BYTES) -> tuple[str, int, int, int, int, int]:
    from src.ingest.convert import ooxml_total_limit_mb

    limits = (_child_memory_mb(), ooxml_total_limit_mb())
    try:
        stat = path.stat()
        return (str(path), stat.st_size, stat.st_mtime_ns, *limits, max_bytes)
    except OSError:
        return (str(path), 0, 0, *limits, max_bytes)


_CHILD_KILL_GRACE_S = 5


def _child_command(path: str, memory_bytes: int, max_bytes: int) -> list[str]:
    return [sys.executable, "-m", "src.ingest.extract_cli", path, str(memory_bytes), str(max_bytes)]


_DEFAULT_CHILD_MEMORY_MB = 4096


def _child_memory_mb() -> int:
    from app.instance_config import get_value

    try:
        memory_mb = int(get_value("extraction", "chat_extraction_memory_mb", default=_DEFAULT_CHILD_MEMORY_MB))
    except (TypeError, ValueError):
        return _DEFAULT_CHILD_MEMORY_MB
    return _DEFAULT_CHILD_MEMORY_MB if memory_mb < 0 else memory_mb


def _child_extract(path: str, max_bytes: int = _MAX_EXTRACTED_TEXT_BYTES) -> bytes:
    try:
        result = subprocess.run(
            _child_command(path, _child_memory_mb() * 1024 * 1024, max_bytes),
            capture_output=True,
            timeout=EXTRACTION_TIMEOUT_S + _CHILD_KILL_GRACE_S,
            check=False,
            cwd=str(Path(__file__).resolve().parents[2]),
        )
    except subprocess.TimeoutExpired:
        logger.warning(
            "sandbox_uploads: extraction child for %s timed out and was killed", Path(path).name, exc_info=True
        )
        raise
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")[-500:] or f"exit {result.returncode}"
        logger.warning(
            "sandbox_uploads: extraction child for %s exited with code %s: %s",
            Path(path).name,
            result.returncode,
            detail,
        )
        raise RuntimeError(detail)
    return result.stdout


def _extract_capped_text(path: str, max_bytes: int = _MAX_EXTRACTED_TEXT_BYTES) -> ExtractedText:
    data = _child_extract(path, max_bytes)
    return ExtractedText(data[:max_bytes].decode("utf-8", "ignore"), len(data) > max_bytes)


def _extraction_future(path: Path, max_bytes: int = _MAX_EXTRACTED_TEXT_BYTES) -> Future:
    key = _extraction_key(path, max_bytes)
    with _extractions_lock:
        future = _extractions.get(key)
        if future is None:
            future = _extraction_pool.submit(_extract_capped_text, str(path), max_bytes)
            _extractions[key] = future
            finished = [k for k, f in _extractions.items() if f.done()]
            for k in finished[: max(0, len(finished) - _FINISHED_EXTRACTIONS_KEPT)]:
                del _extractions[k]
        return future


def _document_text(path: Path, max_bytes: int = _MAX_EXTRACTED_TEXT_BYTES) -> str | None:
    future = _extraction_future(path, max_bytes)
    try:
        return future.result(timeout=EXTRACTION_TIMEOUT_S)
    except FuturesTimeout:
        if not future.running():
            logger.info("sandbox_uploads: text extraction of %s is still queued; retrying later", path.name)
            return None
        logger.warning(
            "sandbox_uploads: text extraction of %s exceeded %ss; delivering none", path.name, EXTRACTION_TIMEOUT_S
        )
        return ""
    except Exception:
        logger.warning("sandbox_uploads: no text could be extracted from %s", path.name, exc_info=True)
        return ""


def _utf8_safe_prefix(data: bytes) -> bytes:
    for cut in range(len(data), max(len(data) - 3, 0) - 1, -1):
        try:
            data[:cut].decode("utf-8")
            return data[:cut]
        except UnicodeDecodeError:
            continue
    return b""


def text_sidecars(
    too_big: list[UploadEntry],
    budget_bytes: int,
    taken_names: Collection[str] = frozenset(),
    progress: Mapping[str, dict] | None = None,
    max_parts: int = DEFAULT_SIDECAR_MAX_PARTS,
    conversions: Any = None,
) -> SidecarPlan:
    sidecars: list[TextSidecar] = []
    deferred: list[UploadEntry] = []
    failed: list[UploadEntry] = []
    unreadable: list[UploadEntry] = []
    refused: list[UploadEntry] = []
    converting: list[UploadEntry] = []
    progress_updates: dict[str, dict | None] = {}
    progress = progress or {}
    from src.ingest.convert import oversized_ooxml_reason

    remaining = budget_bytes - _NOTE_ALLOWANCE_BYTES
    channel_has_room = MAX_TURN_UPLOAD_BYTES - _NOTE_ALLOWANCE_BYTES >= _MIN_SIDECAR_BYTES
    max_extracted_bytes = max_parts * MAX_TURN_UPLOAD_BYTES
    for entry in too_big:
        directly_readable = has_text_sidecar_extension(entry.name)
        convertible = conversions is not None and has_convertible_extension(entry.name)
        if not channel_has_room or not (directly_readable or convertible):
            failed.append(entry)
            continue
        state = progress.get(entry.name)
        cursor = _cursor_of(state, entry.stamp)
        resuming = cursor is not None
        offset, part = cursor if cursor is not None else (0, 0)
        saved_digest = state.get("digest") if resuming else None
        if remaining < _MIN_SIDECAR_BYTES or len(sidecars) >= _MAX_SIDECARS_PER_TURN:
            deferred.append(entry)
            if not resuming:
                progress_updates[entry.name] = {"stamp": list(entry.stamp), "offset": 0, "part": 0}
            continue
        if oversized_ooxml_reason(entry.path):
            refused.append(entry)
            continue
        converted_to = None
        extraction_capped = False
        if directly_readable:
            text = _document_text(entry.path, max_extracted_bytes)
            if text is None:
                deferred.append(entry)
                if not resuming:
                    progress_updates[entry.name] = {"stamp": list(entry.stamp), "offset": 0, "part": 0}
                continue
            extraction_capped = getattr(text, "capped", False)
        else:
            text = ""
        if not text and convertible:
            outcome = conversions.resolve(entry)
            if outcome.kind == "pending":
                converting.append(entry)
                continue
            if outcome.kind == "deferred":
                deferred.append(entry)
                if not resuming:
                    progress_updates[entry.name] = {"stamp": list(entry.stamp), "offset": 0, "part": 0}
                continue
            if outcome.kind == "ready" and outcome.derived is not None:
                converted_to = outcome.derived.name
                text = _document_text(outcome.derived.path, max_extracted_bytes)
                if text is None:
                    deferred.append(entry)
                    if not resuming:
                        progress_updates[entry.name] = {"stamp": list(entry.stamp), "offset": 0, "part": 0}
                    continue
                extraction_capped = getattr(text, "capped", False)
            elif outcome.kind == "unsupported" and not directly_readable:
                failed.append(entry)
                continue
        if not text:
            unreadable.append(entry)
            continue
        base_name = converted_to if converted_to else entry.name
        encoded = text.encode("utf-8")
        total_bytes = len(encoded)
        digest = hashlib.sha256(encoded).hexdigest()[:16]
        if (
            offset >= total_bytes
            or _starts_inside_character(encoded, offset)
            or (isinstance(saved_digest, str) and saved_digest != digest)
        ):
            offset, part = 0, 0
        if part > 0 and part >= max_parts:
            failed.append(entry)
            progress_updates[entry.name] = None
            continue
        chunk_bytes = _utf8_safe_prefix(encoded[offset : offset + remaining])
        new_offset = offset + len(chunk_bytes)
        part += 1
        capped = (new_offset < total_bytes and part >= max_parts) or (new_offset >= total_bytes and extraction_capped)
        has_more = new_offset < total_bytes and not capped
        name = f"{base_name}.txt" if part == 1 and not has_more else _sidecar_part_name(base_name, part)
        if name in taken_names or (entry.path.parent / name).exists() or any(s.name == name for s in sidecars):
            failed.append(entry)
            if resuming:
                progress_updates[entry.name] = None
            continue
        sidecars.append(
            TextSidecar(
                source=entry,
                name=name,
                text=chunk_bytes.decode("utf-8"),
                truncated=has_more or capped,
                part=part,
                has_more=has_more,
                sent_bytes=new_offset,
                total_bytes=total_bytes,
                capped=capped,
                converted_to=converted_to,
                extraction_capped=extraction_capped,
            )
        )
        remaining -= len(chunk_bytes)
        progress_updates[entry.name] = (
            {"stamp": list(entry.stamp), "offset": new_offset, "part": part, "digest": digest} if has_more else None
        )
    return SidecarPlan(
        sidecars=sidecars,
        deferred=deferred,
        failed=failed,
        unreadable=unreadable,
        progress_updates=progress_updates,
        refused=refused,
        converting=converting,
    )


def sidecar_part(sidecar: TextSidecar) -> dict[str, str]:
    return _data_part(sidecar.name, sidecar.text.encode("utf-8"))


def sidecar_progress_message(sidecar: TextSidecar) -> str | None:
    source = sidecar.source.name
    if sidecar.capped:
        return (
            f"{source}: stopped after part {sidecar.part} — the document is too large to deliver in full, "
            "so the rest was not sent"
        )
    if sidecar.part == 1 and not sidecar.has_more:
        return None
    if sidecar.extraction_capped or not sidecar.total_bytes:
        return f"{source}: part {sidecar.part} delivered so far"
    return f"{source}: part {sidecar.part}, {sidecar.sent_bytes * 100 // sidecar.total_bytes}% delivered so far"


def sidecar_note(sidecars: list[TextSidecar]) -> str:
    lines = []
    for sidecar in sidecars:
        if sidecar.capped and sidecar.part == 1:
            line = (
                f"uploads/{sidecar.name} carries {sidecar.source.name}'s extracted text, but the document is too "
                "large to deliver in full and the rest was not sent. Tell the user only part of the document "
                "arrived."
            )
        elif sidecar.part == 1 and not sidecar.has_more:
            if sidecar.converted_to:
                line = (
                    f"{sidecar.source.name} could not be read directly, so it was converted to "
                    f"{sidecar.converted_to} and the extracted text of that PDF was delivered as "
                    f"uploads/{sidecar.name}. The original is unchanged. Images, charts and layout are not "
                    "included; say so if they matter to the answer."
                )
            else:
                line = (
                    f"{sidecar.source.name} is too large to attach to a running session, so its extracted text "
                    f"was delivered as uploads/{sidecar.name} instead. Images, charts and layout are not "
                    "included; say so if they matter to the answer."
                )
        elif sidecar.has_more:
            if sidecar.extraction_capped or not sidecar.total_bytes:
                progress = f"part {sidecar.part} delivered so far"
            else:
                progress = f"part {sidecar.part}, {sidecar.sent_bytes * 100 // sidecar.total_bytes}% delivered so far"
            conversion_note = (
                f" (converted from {sidecar.source.name} to {sidecar.converted_to})" if sidecar.converted_to else ""
            )
            line = (
                f"{sidecar.source.name} is too large to attach whole, so its extracted text{conversion_note} is "
                f"arriving as uploads/{sidecar.name} and further parts ({progress}). "
                "More parts will follow on later turns automatically — tell the user delivery is in "
                "progress and do not treat this as the whole document yet."
            )
        elif sidecar.capped:
            line = (
                f"uploads/{sidecar.name} is the last part {sidecar.source.name}'s extracted text will reach — "
                "the document is too large to finish delivering across turns, so the rest was not sent. Tell "
                "the user only part of the document arrived."
            )
        else:
            line = (
                f"uploads/{sidecar.name} is the final part of {sidecar.source.name}'s extracted text — the "
                "whole document has now arrived across several turns. Images, charts and layout are not "
                "included; say so if they matter to the answer."
            )
        lines.append(line)
    return "[Agnes: " + " ".join(lines) + "]"


def _listed_names(names: list[str]) -> str:
    shown = names[:_MAX_NAMES_IN_NOTE]
    listed = ", ".join(shown)
    if len(names) > len(shown):
        listed += f" and {len(names) - len(shown)} more"
    return listed


def converting_note(names: list[str]) -> str:
    return (
        f"[Agnes: {_listed_names(names)} is being converted to PDF and its text will be available in a "
        "following message. Do not claim to have read it yet; tell the user it is on its way.]"
    )


def unreadable_note(names: list[str]) -> str:
    return (
        f"[Agnes: {_listed_names(names)} could not be delivered to this session's sandbox — "
        "too large to send mid-conversation, and its text could not be read (no text layer, "
        "password-protected, damaged, too slow to extract, or the text extractor failed). Do not claim to have read it. "
        "Tell the user the document may be a scan, that a text-based copy would work here, and "
        "that a new conversation loads the original file into the workspace.]"
    )


def refused_note(names: list[str]) -> str:
    return (
        f"[Agnes: {_listed_names(names)} could not be delivered to this session's sandbox — "
        "too large to send mid-conversation, and it expands to far more data than a normal document "
        "of its size, so Agnes did not open it. Do not claim to have read it. "
        "Tell the user a smaller copy would work here.]"
    )


def deferred_note(names: list[str]) -> str:
    return (
        f"[Agnes: {_listed_names(names)} will be delivered with a later message in this "
        "conversation. Do not claim to have read it yet.]"
    )


def undeliverable_note(names: list[str]) -> str:
    """The line appended to a turn whose attachments could not be delivered.

    Addressed to the agent, in the message rather than a log, because the
    alternative is the failure #2589 reported: a prompt that names a path the
    sandbox does not have, and a model that looks like it is lying about its
    own attachments when it says so. Told plainly, it can say what actually
    happened and what the user can do about it.
    """
    shown = names[:_MAX_NAMES_IN_NOTE]
    listed = ", ".join(shown)
    if len(names) > len(shown):
        listed += f" and {len(names) - len(shown)} more"
    return (
        f"[Agnes: {listed} could not be delivered to this session's sandbox — "
        "too large to send mid-conversation. Do not claim to have read it. "
        "Tell the user it will be available in a new conversation, where the "
        "whole workspace is loaded at once.]"
    )
