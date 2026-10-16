"""Cross-runtime conversation handoff — the pure helpers.

Agnes runs a chat's sandbox through one of two providers, chosen per
instance by ``chat.provider``: the embedded kai-agent engine (sandbox refs
``kai-engine:<chat id>``) or native Docker (``agnes-chatsbx-<slug>-<hash>``).
The ref prefix is the only durable record of which runtime last ran a
conversation — ``chat_sessions`` has no provider column, and adding one to
that frozen DuckDB↔Postgres pair is exactly what the A3 ratchet forbids.

When an admin switches the provider, every existing conversation keeps its
id, its persisted transcript (``chat_messages``) and its uploads; what it
loses is the old sandbox. ``ChatManager`` notices the foreign ref on the next
resume, hands the conversation over (``_handoff_from_foreign_runtime``) and
spawns fresh on the current runtime. These helpers are the provider-neutral
pieces of that: recognising the ref, putting the files Agnes already
harvested from the old sandbox back where the new one looks for them, and
rendering the complete transcript the bounded system-prompt excerpt cannot
carry. None of them write to the database, and ``restore_harvested_outputs``
never raises — a handoff degrades to "history only", it never blocks the
conversation.
"""

from __future__ import annotations

import hashlib
import logging
import os
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

Runtime = Literal["kai-agent", "docker"]

#: Sandbox-ref prefixes, one per provider (``app/chat/kai_engine_provider.py``
#: ``_SANDBOX_ID_PREFIX`` and ``app/chat/docker_provider.py``'s container
#: name scheme). Mirrored in ``app/api/chat_session_files.py::_files_source``,
#: which routes the Files panel by the same prefixes.
ENGINE_REF_PREFIX = "kai-engine:"
DOCKER_REF_PREFIX = "agnes-chatsbx-"

#: Where restored outputs land inside the host session dir — the docker
#: sandbox mounts that dir at ``/work``, and the harvest reads ``/work/outputs``.
OUTPUTS_DIRNAME = "outputs"

#: Namespace for the engine alias of a chat id the engine cannot key directly.
#: Fixed for ever: the alias must be derivable by every process, every time.
_ENGINE_KEY_NAMESPACE = uuid.UUID("9f1d2a40-6b7c-4e1a-9d3f-2c5b8e7a1f04")


def engine_chat_key(chat_id: str) -> str:
    """The id the kai-agent engine keys this conversation by.

    The engine stores ``body.id`` in a uuid column, so a session the engine
    minted (``engine_session_id``) is used as is. A conversation born on the
    docker provider carries the repo's ``chat_<hex>`` id instead; after a
    switch to the engine it continues under a uuid5 alias derived from that
    id — stable without a stored mapping, so the alias the first turn used is
    the one every later turn, file listing and close request uses too. The
    host keeps keying everything else (session row, tickets, JWT ``scope_id``)
    by the Agnes id; only what the engine sees is aliased.
    """
    try:
        return str(uuid.UUID(str(chat_id)))
    except (ValueError, TypeError, AttributeError):
        return str(uuid.uuid5(_ENGINE_KEY_NAMESPACE, str(chat_id)))


#: Durable per-chat markers under ``<DATA_DIR>/chat_runtime/<chat id>/``.
#: The decisions a handoff makes must survive a process restart and a
#: conversation whose old ref was already reaped, so they are read from
#: these facts rather than from per-process memory.
MARK_ENGINE_SEEDED = "engine_seeded"  # the engine has answered this docker-born chat once
MARK_OUTPUTS_RESTORED = "outputs_restored"  # the docker workspace received the harvested outputs
MARK_HANDOFF_FROM_ENGINE = "handoff_from_engine"  # a kai→docker handoff happened (restore outputs on spawn)
_MARKERS_DIRNAME = "chat_runtime"


def _marker_dir(chat_id: str) -> Path | None:
    from app.chat.types import validate_chat_session_id
    from app.utils import get_data_dir

    try:
        validate_chat_session_id(chat_id)
    except (ValueError, TypeError):
        return None
    root = get_data_dir() / _MARKERS_DIRNAME
    target = root / chat_id
    if target.resolve().parent != root.resolve():
        return None
    return target


def marked(chat_id: str, name: str) -> bool:
    directory = _marker_dir(chat_id)
    try:
        return directory is not None and (directory / name).is_file()
    except OSError:
        return False


def mark(chat_id: str, name: str) -> None:
    directory = _marker_dir(chat_id)
    if directory is None:
        logger.warning("runtime handoff: refusing to mark %r for an invalid chat id", name)
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).touch()
    except OSError:
        logger.warning("runtime handoff: could not write marker %s for %s", name, chat_id, exc_info=True)


def unmark(chat_id: str, name: str) -> None:
    directory = _marker_dir(chat_id)
    if directory is None:
        return
    try:
        (directory / name).unlink(missing_ok=True)
    except OSError:
        logger.warning("runtime handoff: could not remove marker %s for %s", name, chat_id, exc_info=True)


def is_engine_born(chat_id: str) -> bool:
    """True for a chat id the engine provider minted (a uuid —
    ``engine_session_id``); the docker provider's ids are ``chat_<hex>``."""
    try:
        return str(uuid.UUID(str(chat_id))) == str(chat_id)
    except (ValueError, TypeError, AttributeError):
        return False


#: Upper bound on the staged full-transcript file. Newest turns win when the
#: bound bites, as in the system-prompt excerpt.
FULL_HISTORY_MAX_CHARS = 2 * 1024 * 1024


def runtime_of_ref(sandbox_id: str | None) -> Runtime | None:
    """The runtime a sandbox ref belongs to, or ``None`` for an unknown shape
    (a test double's ``parked-sandbox``, a NULL ref)."""
    if not isinstance(sandbox_id, str):
        return None
    if sandbox_id.startswith(ENGINE_REF_PREFIX):
        return "kai-agent"
    if sandbox_id.startswith(DOCKER_REF_PREFIX):
        return "docker"
    return None


def is_foreign_runtime_ref(sandbox_id: str | None, *, current: str) -> bool:
    """True when ``sandbox_id`` names a runtime other than ``current``.

    Only a ref whose runtime is KNOWN counts: an unrecognised ref is left to
    the provider's own ``resume`` (which raises, and the existing fallback
    spawns fresh), never guessed at.
    """
    previous = runtime_of_ref(sandbox_id)
    return previous is not None and previous != current


def _safe_output_name(filename: str) -> str | None:
    """A bare file name, or ``None`` when the harvested name cannot be placed
    under ``outputs/`` without escaping it."""
    from app.chat.artifact_harvest import sanitize_filename

    name = sanitize_filename(str(filename or ""))
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        return None
    return name


def restore_harvested_outputs(
    session_id: str,
    session_dir: Path,
    *,
    rows: Iterable[dict[str, Any]],
    store: Any,
    report_failures: bool = False,
) -> Any:
    """Write the session's harvested artifacts into ``<session_dir>/outputs``.

    ``rows`` are ``agent_artifacts`` rows in creation order (``filename``,
    ``object_key``, ``md5``); for a name harvested more than once the newest
    version wins, matching what the Files panel serves. A file already present
    with the same digest is left untouched, so a plain crash respawn of a
    docker session (whose host dir already holds everything) costs one stat
    per row and writes nothing. Returns the names written. Never raises: a
    missing object or a failing store skips that file and is logged.
    """
    newest: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = _safe_output_name(row.get("filename", ""))
        if name is None or not row.get("object_key"):
            continue
        newest[name] = row
    if not newest:
        return []
    # The session dir is the sandbox's own /work: everything under it may
    # have been planted by agent code, including a symlink where the host
    # is about to write. Nothing below follows one — the outputs dir must
    # be a real directory (or absent), every destination is opened with
    # O_NOFOLLOW, and a name that is not a bare file name was dropped above.
    outputs = session_dir / OUTPUTS_DIRNAME
    if outputs.is_symlink() or (outputs.exists() and not outputs.is_dir()):
        logger.warning(
            "runtime handoff: %s/outputs is not a real directory — restoring nothing for %s", session_dir, session_id
        )
        return []
    written: list[str] = []
    failed: list[str] = []
    for name, row in newest.items():
        dest = outputs / name
        try:
            if dest.is_symlink():
                logger.warning("runtime handoff: %s is a symlink — not restoring it for %s", dest, session_id)
                continue
            if dest.is_file() and row.get("md5") and hashlib.md5(dest.read_bytes()).hexdigest() == row["md5"]:
                continue
            data = store.get_bytes(row["object_key"])
            if data is None:
                logger.warning(
                    "runtime handoff: harvested object %s for %s is gone — skipping", row["object_key"], session_id
                )
                failed.append(name)
                continue
            outputs.mkdir(parents=True, exist_ok=True)
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)
            written.append(name)
        except Exception:
            logger.warning("runtime handoff: restoring %s for %s failed — skipping", name, session_id, exc_info=True)
            failed.append(name)
    return (written, failed) if report_failures else written


def full_history_markdown(messages: Iterable[Any], *, max_chars: int = FULL_HISTORY_MAX_CHARS) -> str:
    """The complete persisted transcript as Markdown, oldest first, bounded.

    ``messages`` are ``chat_messages`` rows in chronological order (only
    ``user``/``assistant`` roles are rendered). When the bound bites the
    OLDEST turns are dropped and the file says so, so the agent knows the
    excerpt it reads is the tail, not the whole.
    """
    blocks: list[str] = []
    for msg in messages:
        role = getattr(msg, "role", None)
        if role not in ("user", "assistant"):
            continue
        content = (getattr(msg, "content", "") or "").strip()
        if not content:
            continue
        author = getattr(msg, "sender_email", None)
        label = f"User ({author})" if role == "user" and author else ("User" if role == "user" else "Assistant")
        blocks.append(f"**{label}:**\n{content}")
    if not blocks:
        return ""
    kept: list[str] = []
    total = 0
    for block in reversed(blocks):
        if total + len(block) > max_chars and kept:
            break
        total += len(block)
        kept.append(block)
    kept.reverse()
    header = "## Complete conversation transcript\n\n"
    if len(kept) < len(blocks):
        header += f"({len(blocks) - len(kept)} older turn(s) omitted to stay within the size bound.)\n\n"
    return header + "\n\n".join(kept) + "\n"
