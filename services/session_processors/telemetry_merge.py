from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.session_pipeline.lib import parse_jsonl
from src import repositories
from src.repositories.client_sessions_pg import VERIFIED_SOURCES, Owner, SessionOwnerConflict
from src.session_purge import session_roots
from src.session_telemetry.transcript import events_from_transcript

logger = logging.getLogger(__name__)

_ROLLOUT_PREFIX = "rollout-"
_EPOCH = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Merged:
    session_id: str
    events: int


def own_session(file_name: str, turns: Sequence[Mapping[str, Any]]) -> tuple[str, str] | None:
    session_id = next(
        (
            t["sessionId"]
            for t in turns
            if isinstance(t, dict) and isinstance(t.get("sessionId"), str) and t["sessionId"]
        ),
        None,
    )
    if session_id is None:
        return None
    if any(isinstance(t, dict) and t.get("client") == "codex" for t in turns):
        own = file_name.startswith(_ROLLOUT_PREFIX) and file_name.endswith(f"-{session_id}.jsonl")
        return ("codex", session_id) if own else None
    return ("claude_code", session_id) if file_name == f"{session_id}.jsonl" else None


def store_owns_file(session_key: str, file_name: str, turns: Sequence[Mapping[str, Any]]) -> bool:
    if not repositories.use_pg():
        return False
    own = own_session(file_name, turns)
    if own is None:
        return False
    session = repositories.client_sessions_repo().find(*own)
    if session is None:
        return False
    return bool(session["has_telemetry"] and session["has_file"] and session["legacy_key"] == session_key)


def held_by_another_owner(client_session_id: str, user_id: str | None) -> bool:
    if not repositories.use_pg():
        return False
    owners = repositories.client_sessions_repo().owners_by_client_session_id([client_session_id])
    return any(owner is not None and owner != user_id for owner in owners.get(client_session_id, ()))


def marked_private(user_id: str | None, session_ids: Sequence[str | None]) -> bool:
    ids = [session_id for session_id in session_ids if session_id]
    if not user_id or not ids or not repositories.use_pg():
        return False
    return repositories.client_sessions_repo().private_session_of(user_id, ids) is not None


def uploaded_file_path(session_key: str) -> Path | None:
    directory, _, name = session_key.rpartition("/")
    if not directory or "/" in directory or not name:
        return None
    for root in session_roots():
        candidate = (root / directory / name).resolve()
        if candidate.is_file() and candidate.is_relative_to(root):
            return candidate
    return None


def merge_file_into_store(session_key: str, file_name: str, user_id: str | None, turns: list[dict]) -> Merged | None:
    if user_id is None:
        return None
    own = own_session(file_name, turns)
    if own is None:
        return None
    client, session_id = own
    store = repositories.client_sessions_repo()
    if store.find(client, session_id) is None:
        return None
    _, _, events = events_from_transcript(turns, client=client)
    if not events:
        return None
    result = store.append_adopting_key(
        events,
        legacy_key=session_key,
        source="file",
        owner=Owner(user_id, "upload"),
        received_at=datetime.now(UTC),
        replace_source="telemetry" if client == "codex" else None,
        drop_hashed_usage=client != "codex",
    )
    if result is None:
        return None
    return Merged(result.session_id, len(events))


def _project(session_id: str) -> bool:
    try:
        from src.session_telemetry import projection

        projection.project_session(session_id)
    except Exception:
        logger.warning("session merge: inline projection of %s failed, queueing it", session_id, exc_info=True)
        try:
            from app.worker.kinds_client_session_projection import enqueue_projection

            enqueue_projection(session_id)
        except Exception:
            logger.exception("session merge: could not queue the projection of %s", session_id)
            return False
    return True


def hand_off_to_store(session_key: str, file_name: str, user_id: str | None, turns: list[dict]) -> int:
    if user_id is None or not repositories.use_pg():
        return 0
    try:
        merged = merge_file_into_store(session_key, file_name, user_id, turns)
    except SessionOwnerConflict:
        logger.info("session merge: %s belongs to another verified owner than its telemetry session", session_key)
        return 0
    except Exception:
        logger.warning("session merge: could not hand %s to the session store", session_key, exc_info=True)
        return 0
    if merged is None:
        return 0
    if not _project(merged.session_id):
        return 0
    return merged.events


def adopt_uploaded_file(session: Mapping[str, Any]) -> bool:
    if not repositories.use_pg():
        return False
    try:
        owner_source = session.get("owner_source")
        verified_owner = session.get("owner_user_id") if owner_source in VERIFIED_SOURCES else None
        candidates = repositories.usage_repo().own_file_summaries(session["client"], session["client_session_id"])
        owned = [row for row in candidates if not verified_owner or verified_owner == row["user_id"]]
        present = [(row, path) for row in owned if (path := uploaded_file_path(row["session_file"])) is not None]
        if len(present) > 1 and verified_owner:
            present = [max(present, key=lambda item: (item[0].get("uploaded_at") or _EPOCH, item[0]["session_file"]))]
        if len(present) != 1:
            return False
        row, path = present[0]
        merged = merge_file_into_store(row["session_file"], path.name, row["user_id"], parse_jsonl(path))
        return merged is not None
    except Exception:
        logger.warning("session merge: could not adopt an uploaded file for %s", session.get("id"), exc_info=True)
    return False
