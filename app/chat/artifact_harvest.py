"""Harvest agent-written output files from a session's REMOTE sandbox into
the object store + ``agent_artifacts`` registry (V1b Task 5).

**Where artifacts actually live.** The chat sandbox is a remote container,
not a host directory — there is no ``workdir/outputs`` on the Agnes host to
scan. The agent writes under ``SANDBOX_WORKDIR`` = ``/work``
(``app/chat/provider.py``) inside the sandbox, so harvesting means reading
files back OUT of the live sandbox over the provider's file API
(``handle.files.list`` / ``handle.files.read``), not walking a local
``Path``.

**Why a dedicated ``outputs/`` subdir, not all of ``/work``.** ``/work``
also contains the uploaded workspace tree (``CLAUDE.md``, ``.claude/``,
whatever the operator's workspace template staged). Scanning all of
``/work`` would re-harvest that as if the agent had produced it. Instead,
only ``{SANDBOX_WORKDIR}/outputs`` (``/work/outputs``) is scanned — the
agent must write deliverables there for them to become artifacts. This is a
convention this module documents and enforces by scope (not by refusing
writes elsewhere): files written directly under ``/work`` still flow back to
the user's persistent workspace via ``download_workspace`` at session end,
they are simply not treated as harvestable "artifacts".

**Filenames are attacker-controlled input.** An in-VM filename is chosen by
whatever the agent's tool calls did — nothing stops a compromised or
adversarial run from writing a file named ``../../etc/passwd``,
``evil\\r\\nX-Injected: true``, or ``a".txt``. Every filename is sanitized
to a bare, CR/LF/quote-free basename (:func:`sanitize_filename`) before it
is used to build the object-store key or served back in a
``Content-Disposition`` header — this defeats path-traversal-into-the-key,
HTTP header injection, and quote-breakout of the header's ``filename="..."``
value.

**Callers, never the runner itself.** This module is invoked from:

- ``app.chat.headless`` — after a one-shot turn's ``"done"`` frame lands,
  while the sandbox handle is still live (before the sink's detach starts
  the pause/linger countdown).
- ``app.api.agent_sessions`` — on ``DELETE /api/v1/sessions/{id}``, before
  ``manager.kill()`` tears the sandbox down.
- ``app.chat.manager`` — at the end of EVERY interactive chat turn (#2268),
  as a background task off the ``done`` frame. A chat deliverable used to
  exist only inside the engine's ephemeral sandbox, so ~30 min after the
  last turn the idle reaper paused the session, the sandbox went, and the
  Files panel answered "No files here yet" for a conversation that had just
  produced a document. Harvesting per turn is what decouples the Files panel
  from a live sandbox; it is affordable because an already-harvested file
  costs one directory listing and is never re-read (see the dedupe below),
  and it is bounded per session by :func:`chat_session_budget`.

**Best-effort, always.** ``object_store()`` returning ``None`` (signed-URL
distribution not configured), a missing/absent outputs dir, or a single
file's read/put failing are all non-fatal: this function never raises into
the run/teardown path it piggybacks on. Worst case it harvests fewer files
than were actually written; it never blocks or crashes the caller.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from src.object_store import object_store
from src.repositories import agent_artifacts_repo

logger = logging.getLogger(__name__)

#: Sandbox-relative directory (under SANDBOX_WORKDIR) the agent must write
#: deliverables to for them to be harvested. See module docstring for why
#: this is not all of /work.
OUTPUTS_SUBDIR = "outputs"

#: Defaults mirror `agent_api.artifact_max_bytes` / `agent_api.artifact_max_files`
#: in `app/chat/config.py` (ChatConfig.agent_api_artifact_max_bytes /
#: agent_api_artifact_max_files) — duplicated here as the function's own
#: defaults so `harvest_session_artifacts` is independently testable/callable
#: without requiring a ChatConfig instance; call sites normally pass the
#: configured values explicitly.
DEFAULT_ARTIFACT_MAX_BYTES = 25 * 1024 * 1024
DEFAULT_ARTIFACT_MAX_FILES = 20

#: Caps for an INTERACTIVE chat session (#2268), deliberately its own pair
#: rather than the agent-API numbers above: a chat is long-lived and harvests
#: at the end of every turn, where the agent API harvests once at the end of a
#: one-shot run, so the same 25 MB / 20 files would start refusing a normal
#: working conversation's deliverables. Plain module constants, not config
#: knobs — there is no `chat.artifact_*` surface these would obviously join,
#: and a speculative knob is a maintenance cost with no asked-for use.
CHAT_ARTIFACT_MAX_BYTES = 100 * 1024 * 1024
CHAT_ARTIFACT_MAX_FILES = 100

#: Object-store key prefix every harvested artifact is written under —
#: `agent-artifacts/{session_id}/{safe_filename}`. This is the REAL prefix
#: (not the `artifacts/` prefix an earlier contract test guessed at).
OBJECT_KEY_PREFIX = "agent-artifacts"


def sanitize_filename(raw: str) -> str:
    """Collapse an agent-chosen in-VM filename to a safe, flat basename.

    Three attacks defeated:
    - path traversal into the object-store key / a served download header
      (``../../etc/passwd`` -> ``passwd`` via ``os.path.basename``, which
      also collapses any embedded path separators regardless of depth);
    - HTTP response-header injection via embedded CR/LF (stripped before
      ``os.path.basename`` runs, so a name like ``evil\\r\\nX-Injected:
      true`` becomes a single flat token, not a header-splitting payload);
    - quote-breakout in a ``Content-Disposition: ...; filename="..."``
      header (``"`` is stripped too, so a name like ``a".txt`` can't close
      the quoted string early and inject trailing header syntax).

    An empty result (``""``, ``"."``, or ``".."`` after stripping) falls
    back to ``"unnamed"`` rather than producing a hidden or root-referring
    object key.
    """
    cleaned = raw.replace("\r", "").replace("\n", "").replace('"', "")
    name = os.path.basename(cleaned)
    if not name or name in (".", ".."):
        name = "unnamed"
    return name


#: Below this, a file is always read back and hashed; above it, an unchanged
#: size AND mtime are taken as proof enough and the bytes stay off the wire
#: (the harvest runs every turn — see `harvest_session_artifacts`). 256 KiB
#: covers the deliverables that get edited in place (CSV, JSON, Markdown, a
#: small XLSX) while keeping a multi-megabyte export cheap.
_CHEAP_REREAD_BYTES = 256 * 1024

#: Allowance on the mtime comparison, because the file's mtime comes from the
#: SANDBOX's clock and the harvest timestamp from this server's. Applied in the
#: direction that re-reads: a file whose mtime lands within this window of the
#: last harvest is treated as possibly rewritten.
_MTIME_SKEW_S = 5.0


def _newer(candidate: datetime | None, current: datetime | None) -> bool:
    """Whether `candidate` is a later instant than `current` (None = older)."""
    if candidate is None:
        return False
    if current is None:
        return True
    left = candidate if candidate.tzinfo is not None else candidate.replace(tzinfo=UTC)
    right = current if current.tzinfo is not None else current.replace(tzinfo=UTC)
    return left > right


#: How much more than the LIVE cap a session may accumulate across superseded
#: versions before harvesting stops entirely. The live cap is what a session
#: can have; this is what its whole history may cost, so "only live versions
#: count" cannot become an unbounded store for a session that rewrites a large
#: file every turn (Devin review round 8).
_HISTORY_CAP_MULTIPLIER = 3


def _clamped_to_history(
    remaining_bytes: int,
    remaining_files: int,
    rows: list,
    history_bytes: int,
) -> tuple[int, int]:
    """Never hand out more than the version history can still absorb.

    The live remainder says what the session may HOLD; the history ceiling
    says what it may have written in total. Returning the live remainder
    unclamped let one harvest near the ceiling overshoot it by a whole
    live budget before the next call noticed (Devin review round 9).
    """
    history_files_left = CHAT_ARTIFACT_MAX_FILES * _HISTORY_CAP_MULTIPLIER - len(rows)
    history_bytes_left = CHAT_ARTIFACT_MAX_BYTES * _HISTORY_CAP_MULTIPLIER - history_bytes
    return (
        max(min(remaining_bytes, history_bytes_left), 0),
        max(min(remaining_files, history_files_left), 0),
    )


def _row_created_at(row: dict) -> datetime | None:
    value = row.get("created_at")
    return value if isinstance(value, datetime) else None


def _sorts_after(row: dict, other: dict) -> bool:
    """Whether `row` comes after `other` in the repository's `(created_at, id)`
    order — the same total order `list_for_session` and the paged listing use,
    so "the live version" means one thing everywhere."""
    left, right = _row_created_at(row), _row_created_at(other)
    if left is not None and right is not None and left != right:
        return _newer(left, right)
    if (left is None) != (right is None):
        return right is None
    return str(row.get("id") or "") > str(other.get("id") or "")


def _touched_since(entry_mtime: float, harvested_at: datetime | None) -> bool:
    """Whether the file was modified at or after `harvested_at`.

    An unknown harvest time means "assume touched": there is nothing to
    compare against, and the safe answer is to read the bytes.
    """
    if harvested_at is None:
        return True
    stamp = harvested_at if harvested_at.tzinfo is not None else harvested_at.replace(tzinfo=UTC)
    return float(entry_mtime) >= stamp.timestamp() - _MTIME_SKEW_S


_HELPER_SCRIPT_SUFFIXES = frozenset({".py", ".sh", ".bash", ".js", ".mjs", ".ts", ".rb", ".pl", ".ps1", ".bat"})


def _is_helper_script(entry: Any) -> bool:
    name = (getattr(entry, "name", "") or "").lower()
    return os.path.splitext(name)[1] in _HELPER_SCRIPT_SUFFIXES


def _drop_helper_scripts(entries: list[Any]) -> list[Any]:
    files = [e for e in entries if _entry_type(e) == "FILE"]
    if all(_is_helper_script(e) for e in files):
        return entries
    return [e for e in entries if _entry_type(e) != "FILE" or not _is_helper_script(e)]


def _entry_type(entry: Any) -> str:
    """Normalize an EntryInfo-shaped object's `.type` — mirrors
    the provider file-API shim's entry shape (str or enum across
    implementations)."""
    t = getattr(entry, "type", None)
    if t is None:
        return "FILE"
    return "DIR" if "DIR" in str(t).upper() else "FILE"


async def _read_bytes(files_api: Any, remote_path: str) -> bytes:
    try:
        data = await files_api.read(remote_path, format="bytes")
    except TypeError:
        # Older file-API shape without a format= kwarg.
        data = await files_api.read(remote_path)
    if isinstance(data, str):
        data = data.encode("utf-8")
    return data


def caps_from_manager(manager: Any) -> dict:
    """Resolve ``{max_bytes, max_files}`` kwargs for
    :func:`harvest_session_artifacts` from a live ``ChatManager``'s
    ``ChatConfig`` (``agent_api_artifact_max_bytes`` /
    ``agent_api_artifact_max_files``) — so an operator's `instance.yaml`
    override actually takes effect at both call sites
    (``app.chat.headless``, ``app.api.agent_sessions``) instead of only the
    function's own hardcoded defaults. Reaches into ``ChatManager._config``
    (private) rather than a public accessor, same documented-adaptation
    pattern ``headless._last_assistant_message`` uses for ``_repo`` — falls
    back to an empty dict (i.e. the function's own defaults) when the
    manager has no ``_config`` (a fake/test manager) or the config lacks
    these attributes."""
    config = getattr(manager, "_config", None)
    if config is None:
        return {}
    kwargs: dict = {}
    max_bytes = getattr(config, "agent_api_artifact_max_bytes", None)
    if max_bytes is not None:
        kwargs["max_bytes"] = max_bytes
    max_files = getattr(config, "agent_api_artifact_max_files", None)
    if max_files is not None:
        kwargs["max_files"] = max_files
    return kwargs


def chat_session_budget(session_id: str) -> tuple[int, int] | None:
    """``(max_bytes, max_files)`` still available to an interactive chat
    session's harvest, or ``None`` when the session is already at its cap.

    ``harvest_session_artifacts``'s own caps are PER CALL. A chat harvests at
    the end of every turn, so passing the session cap straight in would let
    one conversation harvest ``CHAT_ARTIFACT_MAX_FILES`` files per turn,
    forever. The already-harvested rows are what make the cap a per-SESSION
    budget: this subtracts them, and the caller passes the remainder.

    Counted per LIVE version, not per row (Devin review round 8). Every
    corrected deliverable adds a row — that is how a rewritten file reaches
    the listing at all — so counting rows meant a session that kept fixing
    ONE report ran out of budget after a hundred corrections and silently
    stopped harvesting the very file it was working on. The newest row for
    each filename is what counts against the cap; superseded versions stay
    downloadable and stop spending it.

    The history a session can accumulate is still bounded, just more loosely:
    ``_HISTORY_CAP_MULTIPLIER`` times the live cap, after which the harvest
    stops whatever the live count says. Without it "count live versions only"
    would be an unbounded store for a session that rewrites a large file every
    turn.

    Overflow policy (deliberate, #2268): at the cap NEW files stop being
    harvested and it is logged, while a rewrite of a file the session already
    has is still taken — it replaces its predecessor in the live set instead
    of growing it (round 9). Nothing already harvested is ever deleted,
    evicted or rolled — a deliverable the user can see in the Files panel must
    not disappear because a later turn wrote something else. The only hard
    stop is the history ceiling below.

    Never raises: a failed budget read degrades to the full caps (the harvest
    itself then dedupes against whatever it can read) rather than dropping a
    turn's deliverables on the floor.
    """
    try:
        rows = agent_artifacts_repo().list_for_session(session_id)
    except Exception:
        logger.exception(
            "chat_session_budget: list_for_session failed for session %s — assuming a full budget",
            session_id,
        )
        return (CHAT_ARTIFACT_MAX_BYTES, CHAT_ARTIFACT_MAX_FILES)

    # The newest row per filename is the live version; older ones are history.
    # Ordered by `(created_at, id)` — the repository's own total order — not by
    # the timestamp alone: one harvest writes several rows with the same
    # `created_at`, and picking a different "newest" than the listing does
    # would make the budget disagree with what a download serves (Devin review
    # round 9).
    live: dict[str, dict] = {}
    for row in rows:
        name = str(row.get("filename") or "")
        current = live.get(name)
        if current is None or _sorts_after(row, current):
            live[name] = row

    used_bytes = sum(int(row.get("size_bytes") or 0) for row in live.values())
    history_bytes = sum(int(row.get("size_bytes") or 0) for row in rows)
    remaining_bytes = CHAT_ARTIFACT_MAX_BYTES - used_bytes
    remaining_files = CHAT_ARTIFACT_MAX_FILES - len(live)
    if remaining_bytes <= 0 or remaining_files <= 0:
        # AT the cap, not past usefulness: a REWRITE of a file this session
        # already has replaces its predecessor rather than growing the live
        # set, so it stays harvestable — returning `None` here stranded the
        # one deliverable the user was still correcting (Devin review round
        # 9). The remainders are handed over as-is: `harvest_session_
        # artifacts` spends a file slot only on a NEW name and charges a
        # replacement the DIFFERENCE against the version it supersedes, so a
        # zero (or negative) remainder admits exactly the replacements and
        # refuses exactly the new files.
        logger.info(
            "chat artifact harvest: session %s is at its cap (%d/%d live files, %d/%d bytes) — "
            "only rewrites of files it already has will be harvested from here",
            session_id,
            len(live),
            CHAT_ARTIFACT_MAX_FILES,
            used_bytes,
            CHAT_ARTIFACT_MAX_BYTES,
        )
        return _clamped_to_history(max(remaining_bytes, 0), max(remaining_files, 0), rows, history_bytes)
    if (
        len(rows) >= CHAT_ARTIFACT_MAX_FILES * _HISTORY_CAP_MULTIPLIER
        or history_bytes >= CHAT_ARTIFACT_MAX_BYTES * _HISTORY_CAP_MULTIPLIER
    ):
        logger.warning(
            "chat artifact harvest: session %s is at its HISTORY cap (%d rows, %d bytes across all "
            "versions) — not harvesting anything further; already-harvested artifacts are kept",
            session_id,
            len(rows),
            history_bytes,
        )
        return None
    return _clamped_to_history(remaining_bytes, remaining_files, rows, history_bytes)


#: Closed vocabulary for :attr:`HarvestSummary.skipped` — why a harvest read
#: nothing out of the sandbox. A new reason belongs here AND in the caller's
#: branch that produces it; a test asserting on a reason that is not in this
#: tuple is asserting on a typo.
HARVEST_SKIP_REASONS = (
    "no_object_store",
    "no_session_row",
    "no_user_row",
    "not_live",
    "at_cap",
    "no_files_handle",
    "error",
)


@dataclass(frozen=True)
class HarvestSummary:
    """Outcome of one ``ChatManager.harvest_session_now`` call.

    ``skipped`` is ``None`` when the harvest actually ran (``artifacts`` may
    still be empty — an untouched ``outputs/`` dir is the common case);
    otherwise it names the reason from :data:`HARVEST_SKIP_REASONS`. Both
    harvest call sites — turn end and ``DELETE /api/v1/sessions/{id}`` —
    return this same shape, which is what lets a caller (and a test) tell
    "nothing to harvest" from "could not harvest".
    """

    session_id: str
    agent_id: str | None
    owner_user_id: str | None
    artifacts: list[dict] = field(default_factory=list)
    skipped: str | None = None


async def harvest_session_artifacts(
    session_id: str,
    agent_id: str | None,
    owner_user_id: str,
    handle: Any,
    *,
    max_bytes: int = DEFAULT_ARTIFACT_MAX_BYTES,
    max_files: int = DEFAULT_ARTIFACT_MAX_FILES,
    turn_id: str | None = None,
) -> list[dict]:
    """Harvest every file under the sandbox's ``outputs/`` dir.

    Reads back over ``handle.files.list`` / ``handle.files.read`` — the
    live sandbox's file API — NOT a host filesystem scan (see module
    docstring). For each file: sanitize the filename, compute its md5,
    upload to the object store under
    ``agent-artifacts/{session_id}/{safe_filename}``, and insert an
    ``agent_artifacts`` row. Returns the metadata for every artifact
    actually harvested (a subset of what was in the outputs dir if any
    caps were hit or any individual file failed).

    ``turn_id`` is stamped on every row this call writes (PG-only,
    ``agent_artifacts.turn_id``) — every file harvested in one batch is a
    product of the same turn.

    Never raises into the caller:

    - ``object_store()`` returning ``None`` (distribution not configured)
      -> log + return ``[]`` immediately, no listing attempted.
    - Listing the outputs dir failing (most commonly: it doesn't exist —
      the agent never wrote anything this run) -> log + return ``[]``.
    - A single file's read or store-write failing -> log + skip that file,
      keep going.

    Caps are best-effort guardrails, not a promise of exhaustive capture:
    ``max_files`` bounds the NEW filenames one call may add — a rewrite of a
    name the session already has replaces its predecessor in the live set, so
    it is always harvestable and costs no slot; ``max_bytes`` is a **per-session
    cumulative** cap — a running total of bytes harvested so far this call
    — and a file is skipped (but does not abort the scan) once harvesting
    it would push that running total over the cap, even if the individual
    file itself is small.

    Already-harvested CONTENT — same filename AND same md5 as a row this
    session already has — is skipped without re-inserting a row: this
    function is called more than once per session (every turn end, then
    again at `DELETE /api/v1/sessions/{id}` teardown) and must not create
    duplicate rows for files it already harvested.

    Dedup is on the bytes, not on the name (Devin review round 6 on #2489).
    Skipping by ``object_key`` alone meant a later turn that OVERWROTE
    ``outputs/report.csv`` was never harvested at all: the key was already
    recorded, so the new bytes were never read and every download kept
    serving the first version, permanently. The object key carries the digest
    (``…/{session}/{md5}/{name}``), so a new version is stored beside the old
    one rather than over it, and the listing shows both with the newest last.

    Harvesting every turn still has to stay affordable, so a file is only
    read back when it might have changed. The cheap skip needs ALL of: the
    file is larger than :data:`_CHEAP_REREAD_BYTES`, the listing reports a size
    AND an mtime, the size equals the newest stored version's, and the mtime is
    not newer than when that version was harvested (less
    :data:`_MTIME_SKEW_S`, because the sandbox's clock is not the server's).
    Anything else is read and hashed.

    Size alone used to be enough, which meant a same-length rewrite of a large
    file stayed stale forever (Devin review round 7): a rewrite touches the
    mtime even when it preserves the length, which is what makes the pair a
    usable change token and the size alone not one. The cost is that a backend
    whose listing reports no mtime (the engine adapter) re-reads every file
    every turn, bounded by ``max_files`` and the per-file cap — deliberate,
    since serving last week's report as if it were today's is worse.
    """
    from app.chat.provider import SANDBOX_WORKDIR

    store = object_store()
    if store is None:
        logger.info(
            "harvest_session_artifacts: object store not configured — skipping session %s",
            session_id,
        )
        return []

    files_api = getattr(handle, "files", None)
    if files_api is None:
        logger.warning(
            "harvest_session_artifacts: handle has no files API — skipping session %s",
            session_id,
        )
        return []

    outputs_path = f"{SANDBOX_WORKDIR}/{OUTPUTS_SUBDIR}"
    try:
        entries = await files_api.list(outputs_path)
    except Exception:
        # Overwhelmingly the common case: the agent never created an
        # outputs/ dir this run. Not an error condition.
        logger.debug(
            "harvest_session_artifacts: no outputs dir at %s for session %s (or listing failed)",
            outputs_path,
            session_id,
        )
        return []

    entries = _drop_helper_scripts(list(entries))

    existing_digests: set[tuple[str, str]] = set()
    # filename -> (size of the newest stored version, when it was harvested).
    # The harvest time stands in for "when we last saw this file's content":
    # the rows carry no mtime of their own, and `created_at` is the instant we
    # read those bytes.
    stored_state: dict[str, tuple[int, datetime | None]] = {}
    try:
        for row in agent_artifacts_repo().list_for_session(session_id):
            existing_digests.add((row["filename"], row["md5"]))
            created = row.get("created_at") if isinstance(row, dict) else None
            stamp = created if isinstance(created, datetime) else None
            previous = stored_state.get(row["filename"])
            if previous is None or _newer(stamp, previous[1]):
                stored_state[row["filename"]] = (int(row["size_bytes"]), stamp)
    except Exception:
        logger.exception(
            "harvest_session_artifacts: list_for_session failed for session %s — proceeding without dedupe",
            session_id,
        )
        existing_digests = set()
        stored_state = {}

    results: list[dict] = []
    bytes_harvested = 0
    # Only a NEW filename spends one of `max_files` (Devin review round 9).
    # A rewrite of a name this session already has replaces its predecessor
    # rather than adding to the live set, so refusing it at the cap left the
    # corrected deliverable stale forever — the one file the user was working
    # on. The superseded row stays downloadable; it just stops counting.
    new_names_harvested = 0
    for entry in entries:
        if _entry_type(entry) != "FILE":
            continue
        raw_name = getattr(entry, "name", "") or ""
        if not raw_name:
            continue

        safe_name = sanitize_filename(raw_name)

        # The cheap skip, for a LARGE file only, and only when the listing
        # gives BOTH halves of a change token: the size must match the newest
        # stored version AND the file must not have been touched since that
        # version was harvested. Size alone is not identity — a rewrite can
        # preserve length, and skipping on size alone kept such a file stale
        # forever (Devin review round 7). Without an mtime the file is read and
        # hashed however big it is; correctness wins over the listing being
        # free, and `_MTIME_SKEW_S` biases even the comparison toward reading.
        entry_size = getattr(entry, "size", None)
        entry_mtime = getattr(entry, "mtime", None)
        stored = stored_state.get(safe_name)
        if (
            stored is not None
            and isinstance(entry_size, int)
            and isinstance(entry_mtime, (int, float))
            and entry_size > _CHEAP_REREAD_BYTES
            and entry_size == stored[0]
            and not _touched_since(entry_mtime, stored[1])
        ):
            logger.debug(
                "harvest_session_artifacts: %s unchanged (size %d, not modified since the last harvest) "
                "for session %s — not re-read",
                safe_name,
                entry_size,
                session_id,
            )
            continue

        replaces = stored_state.get(safe_name)
        if replaces is None and new_names_harvested >= max_files:
            # Refused on the NAME, before the bytes are read: at the cap a new
            # file costs nothing to decline, and reading it every turn only to
            # refuse it would be the expense this cap exists to avoid.
            logger.info(
                "harvest_session_artifacts: %s is a new file and session %s is at its max_files=%d cap "
                "— skipping it; rewrites of files it already has are still harvested",
                safe_name,
                session_id,
                max_files,
            )
            continue

        remote_path = f"{outputs_path}/{raw_name}"
        try:
            data = await _read_bytes(files_api, remote_path)
        except Exception:
            logger.exception(
                "harvest_session_artifacts: failed to read %s for session %s — skipping",
                remote_path,
                session_id,
            )
            continue

        md5 = hashlib.md5(data).hexdigest()
        if (safe_name, md5) in existing_digests:
            logger.debug(
                "harvest_session_artifacts: %s unchanged since an earlier harvest of session %s — skipping",
                safe_name,
                session_id,
            )
            continue
        # Content-addressed: a later version of the same filename gets its own
        # key, so it never overwrites the bytes an existing row points at.
        object_key = f"{OBJECT_KEY_PREFIX}/{session_id}/{md5}/{safe_name}"

        # A replacement is charged the DIFFERENCE against the version it
        # supersedes, so a rewrite that shrinks a file frees budget and one
        # that keeps its size costs nothing. Same reasoning as the file slot
        # above: what the cap bounds is the LIVE set (round 8), and a rewrite
        # does not grow it.
        charge = len(data) - (replaces[0] if replaces is not None else 0)
        if bytes_harvested + charge > max_bytes:
            logger.warning(
                "harvest_session_artifacts: %s (%d bytes, %+d against the version it replaces) would push "
                "session %s's harvest past the %d byte cap (already at %d bytes) — skipping",
                safe_name,
                len(data),
                charge,
                session_id,
                max_bytes,
                bytes_harvested,
            )
            continue

        content_type = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"

        try:
            # Off the event loop: this is a network round trip to the object
            # store, and the turn-end chat harvest (#2268) runs it on the
            # gateway loop that every live session's frames share — a
            # multi-megabyte upload inline would stall all of them.
            await asyncio.to_thread(store.put_bytes, object_key, data, md5)
        except Exception:
            logger.exception(
                "harvest_session_artifacts: put_bytes failed for %s (session %s) — skipping",
                object_key,
                session_id,
            )
            continue

        artifact_id = uuid.uuid4().hex
        try:
            agent_artifacts_repo().create(
                id=artifact_id,
                session_id=session_id,
                agent_id=agent_id,
                owner_user_id=owner_user_id,
                filename=safe_name,
                object_key=object_key,
                size_bytes=len(data),
                content_type=content_type,
                md5=md5,
                turn_id=turn_id,
            )
        except Exception:
            logger.exception(
                "harvest_session_artifacts: agent_artifacts_repo().create failed for "
                "%s (session %s) — object already stored, row missing",
                object_key,
                session_id,
            )
            continue

        bytes_harvested += charge
        if replaces is None:
            new_names_harvested += 1
        existing_digests.add((safe_name, md5))
        stored_state[safe_name] = (len(data), datetime.now(UTC))
        results.append(
            {
                "id": artifact_id,
                "filename": safe_name,
                "object_key": object_key,
                "size_bytes": len(data),
                "content_type": content_type,
                "md5": md5,
            }
        )

    return results
