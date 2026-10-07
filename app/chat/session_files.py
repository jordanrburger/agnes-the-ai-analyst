from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

MAX_DELEGATED_CHILDREN = 10

OUTPUTS_PREFIX = "outputs/"


def deliverables(items: Iterable[T], *, path_of: Callable[[T], str], name_of: Callable[[T], str]) -> list[T]:
    from app.chat.artifact_harvest import is_helper_script_name

    outputs = [item for item in items if path_of(item).startswith(OUTPUTS_PREFIX)]
    kept = [item for item in outputs if not is_helper_script_name(name_of(item))]
    return kept or outputs


def _sandbox_id(repo: Any, chat_id: str) -> str | None:
    if repo is None:
        return None
    session = repo.get_session(chat_id)
    return getattr(session, "sandbox_id", None) if session is not None else None


def delegated_children(repo: Any, chat_id: str, email: str) -> tuple[list[Any], bool]:
    lister = getattr(repo, "list_delegated_children", None)
    if lister is None:
        return [], False
    try:
        children = lister(chat_id, email, limit=MAX_DELEGATED_CHILDREN + 1)
    except Exception:
        logger.warning("delegated child lookup failed for session %s", chat_id, exc_info=True)
        return [], False
    owned = [c for c in children if getattr(c, "user_email", None) == email]
    return owned[:MAX_DELEGATED_CHILDREN], len(owned) > MAX_DELEGATED_CHILDREN


async def list_own_session_files(repo: Any, cfg: Any, user: dict, chat_id: str, *, live: bool = True):
    from app.api.chat_session_files import list_files_for_chat

    return await list_files_for_chat(user, chat_id, cfg, sandbox_id=_sandbox_id(repo, chat_id), live=live)


async def list_session_files(
    repo: Any, cfg: Any, user: dict, chat_id: str, *, live: bool = True, include_delegated: bool = True
):
    from app.api.chat_session_files import SessionFilesResponse

    listing = await list_own_session_files(repo, cfg, user, chat_id, live=live)
    if not include_delegated:
        return listing
    children, more_children = await asyncio.to_thread(delegated_children, repo, chat_id, user["email"])
    if not children:
        return listing
    files = list(listing.files)
    truncated = listing.truncated or more_children
    for child in children:
        try:
            child_listing = await list_own_session_files(repo, cfg, user, child.id, live=live)
        except Exception:
            logger.warning("delegated child file listing failed for session %s", child.id, exc_info=True)
            continue
        files.extend(entry.model_copy(update={"session_id": child.id}) for entry in child_listing.files)
        truncated = truncated or child_listing.truncated
    return SessionFilesResponse(files=files, truncated=truncated, source=listing.source, supported=listing.supported)
