"""Listing, scoping and bounding the files a chat workspace's ``uploads/`` holds.

``POST /api/chat/uploads`` writes what the user hands in — a pasted
screenshot, a CSV from the "+" menu, a deck — into the caller's workspace
``uploads/`` (``app/chat/workdir.py``), and the composer then names the file
in the message it sends: *"[Attached file: uploads/<name> …]"*. This module is
the shared, side-effect-free half: which uploads a chat may see, and how many
bytes of them may ride one turn.
"""

from __future__ import annotations

import base64
import logging
import re
import subprocess
import sys
import threading
from collections import OrderedDict
from collections.abc import Collection, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass
from pathlib import Path
from typing import Self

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


def visible_upload_paths(user_email: str, chat_id: str) -> dict[str, Path]:
    """Display name -> storage path of ``user_email``'s uploads visible in
    ``chat_id`` (TEAG-212).

    The one place delivery decides "which files may this chat see, and where
    their bytes are" — every caller in this module, the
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


CONVERTIBLE_EXTENSIONS = frozenset({".docx", ".pptx", ".potx", ".odt", ".odp", ".rtf", ".doc", ".ppt"})

EXTRACTION_TIMEOUT_S = 120

_MAX_NAMES_IN_NOTE = 5

DEFAULT_SIDECAR_MAX_PARTS = 40

_EXTRACTION_WORKERS = 2

_FINISHED_EXTRACTIONS_KEPT = 8

_extraction_pool = ThreadPoolExecutor(max_workers=_EXTRACTION_WORKERS, thread_name_prefix="sidecar-extract")
_extractions: OrderedDict[tuple[str, int, int, int, int], Future] = OrderedDict()
_extractions_lock = threading.Lock()


def has_convertible_extension(filename: str) -> bool:
    return Path(filename).suffix.lower() in CONVERTIBLE_EXTENSIONS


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


def _listed_names(names: list[str]) -> str:
    shown = names[:_MAX_NAMES_IN_NOTE]
    listed = ", ".join(shown)
    if len(names) > len(shown):
        listed += f" and {len(names) - len(shown)} more"
    return listed

