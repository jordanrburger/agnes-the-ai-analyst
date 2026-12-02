from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import uuid
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

Runtime = Literal["kai-agent", "docker", "copilot-gateway"]

ENGINE_REF_PREFIX = "kai-engine:"
DOCKER_REF_PREFIX = "agnes-chatsbx-"

_ENGINE_KEY_NAMESPACE = uuid.UUID("9f1d2a40-6b7c-4e1a-9d3f-2c5b8e7a1f04")


def engine_chat_key(chat_id: str) -> str:
    state = runtime_state(chat_id)
    if state.get("engine_generation"):
        return str(uuid.uuid5(_ENGINE_KEY_NAMESPACE, f"{chat_id}:{state['engine_generation']}"))
    try:
        return str(uuid.UUID(str(chat_id)))
    except (ValueError, TypeError, AttributeError):
        return str(uuid.uuid5(_ENGINE_KEY_NAMESPACE, str(chat_id)))


MARK_OUTPUTS_RESTORED = "outputs_restored"
MARK_HANDOFF_FROM_ENGINE = "handoff_from_engine"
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


@contextmanager
def _locked_runtime_state(chat_id: str):
    directory = _marker_dir(chat_id)
    if directory is None:
        raise ValueError("Invalid chat id for runtime history state")
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "history.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        path = directory / "history.json"
        state = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(state, dict):
            raise TypeError("Invalid runtime history state")
        original = dict(state)
        yield state
        if state != original:
            fd, temporary = tempfile.mkstemp(dir=directory, prefix=".history-")
            try:
                with os.fdopen(fd, "w") as stream:
                    json.dump(state, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)


def runtime_state(chat_id: str) -> dict[str, Any]:
    directory = _marker_dir(chat_id)
    if directory is None or not (directory / "history.json").exists():
        return {}
    state = json.loads((directory / "history.json").read_text())
    if not isinstance(state, dict):
        raise TypeError("Invalid runtime history state")
    return state


def note_native_runtime_entry(chat_id: str) -> None:
    with _locked_runtime_state(chat_id) as state:
        if state.get("runtime") != "docker":
            state.update(runtime="docker", engine_generation=str(uuid.uuid4()), seed_pending=True)


def history_messages(repo: Any, session: Any, *, through_turn_id: str | None = None) -> list[Any]:
    from app.chat.steering_state import steering_of

    from src.repositories import chat_turns_repo, use_pg

    result = []
    after_id = None
    while True:
        page = repo.list_messages(session.id, after_id=after_id, limit=500)
        for msg in page:
            steering = steering_of(msg)
            if steering is not None and steering.status != "delivered":
                continue
            result.append(msg)
        if len(page) < 500:
            break
        cursor = page[-1].id
        if cursor == after_id:
            raise ValueError("Transcript pagination did not advance")
        after_id = cursor
    from app.chat.context_clear import since_last_clear

    excluded = chat_turns_repo().managed_user_message_ids(session.id) if use_pg() else set()
    kept = [msg for msg in result if msg.id not in excluded]
    if through_turn_id is not None:
        last = max((i for i, msg in enumerate(kept) if msg.turn_id == through_turn_id), default=-1)
        kept = kept[: last + 1]
    return since_last_clear(kept)


def history_archive(repo: Any, session: Any) -> str:
    return full_history_markdown(history_messages(repo, session))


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


def runtime_of_ref(sandbox_id: str | None) -> Runtime | None:
    """The runtime a sandbox ref belongs to, or ``None`` for an unknown shape
    (a test double's ``parked-sandbox``, a NULL ref)."""
    if not isinstance(sandbox_id, str):
        return None
    from app.chat.copilot_gateway_authority import gateway_reference

    if gateway_reference(sandbox_id):
        return "copilot-gateway"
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


def full_history_markdown(messages: Iterable[Any], *, max_chars: int | None = None) -> str:
    from app.chat.steering_state import steering_of

    blocks: list[str] = []
    for msg in messages:
        steering = steering_of(msg)
        if steering is not None and steering.status != "delivered":
            continue
        role = getattr(msg, "role", None)
        if role not in ("user", "assistant", "tool"):
            continue
        content = getattr(msg, "content", "") or ""
        parts = getattr(msg, "parts", None) or getattr(msg, "tool_calls", None)
        if parts:
            content += "\n\nPersisted message parts:\n```json\n" + json.dumps(parts, ensure_ascii=False) + "\n```"
        if not content:
            continue
        author = getattr(msg, "sender_email", None)
        label = f"User ({author})" if role == "user" and author else role.title()
        if steering is not None:
            label = "User update (delivered)"
        blocks.append(f"**{label}:**\n{content}")
    if not blocks:
        return ""
    text = (
        "## Conversation context transcript\n\n"
        "This is persisted prior context. Do not re-answer or execute earlier requests; "
        "respond only to the current new message. Unaccepted steering updates are omitted.\n\n"
        + "\n\n".join(blocks)
        + "\n"
    )
    if max_chars is not None and len(text) > max_chars:
        raise ValueError("Complete conversation transcript exceeds the explicit size limit")
    return text
