from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from services.session_processors.telemetry_merge import adopt_uploaded_file
from services.session_processors.usage_lib import (
    TOKEN_COLUMNS,
    USAGE_PROCESSOR_VERSION,
    MarketplaceItemLookup,
    compute_summary,
    iter_events,
    iter_turn_usage,
    usage_event_rows,
)
from src.product_events.sessions import record_session_summary
from src.repositories import client_sessions_repo, usage_repo, usage_turns_repo, users_repo
from src.session_telemetry.legacy_turns import legacy_turns

ORIGIN = "telemetry"
MERGED_ORIGIN = "telemetry+upload"
_KEY_DIR = "telemetry"
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,150}$")
_CHAT_PREFIX = "chat-"
_ATTEMPTS = 3


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def session_file_for(client_session_id: str) -> str:
    safe = _SAFE_ID.match(client_session_id) and not client_session_id.startswith(_CHAT_PREFIX)
    return f"{_KEY_DIR}/{client_session_id if safe else _digest(client_session_id)}.jsonl"


def fallback_session_file_for(client: str, client_session_id: str) -> str:
    return f"{_KEY_DIR}/{_digest(f'{client}:{client_session_id}')}.jsonl"


def _owner(session: Mapping[str, Any]) -> tuple[str | None, str | None]:
    user_id = session.get("owner_user_id")
    if not user_id:
        return None, None
    user = users_repo().get_by_id(user_id)
    return (user.get("email") if user else None), user_id


def build_projection(
    session: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    session_file: str,
    username: str | None,
    user_id: str | None,
    lookup: Any,
) -> dict[str, Any]:
    client_session_id = session["client_session_id"]
    turns = legacy_turns(rows, client_session_id=client_session_id, client=session["client"])
    event_rows = usage_event_rows(
        list(iter_events(turns)),
        session_id=client_session_id,
        session_file=session_file,
        username=username,
        user_id=user_id,
        lookup=lookup,
    )
    events = event_rows if username else []
    summary = compute_summary(turns, event_rows)
    summary.update(
        session_file=session_file,
        session_id=client_session_id,
        username=username,
        user_id=user_id,
        origin=MERGED_ORIGIN if session.get("has_file") else ORIGIN,
        uploaded_at=session.get("first_received_at"),
    )
    surface = "codex" if session["client"] == "codex" else "claude_code"
    agent_by_uuid = {line.get("uuid"): line.get("agent") for line in turns}
    turn_rows = [
        {
            **turn,
            "session_file": session_file,
            "session_id": client_session_id,
            "user_id": user_id,
            "surface": surface,
            "processor_version": USAGE_PROCESSOR_VERSION,
            "agent": agent_by_uuid.get(turn["turn_uuid"]),
        }
        for turn in iter_turn_usage(turns)
    ]
    return {"summary": summary, "events": events, "turns": turn_rows, "surface": surface, "client": session["client"]}


def _write(
    store: Any, session_id: str, revision: int, session_file: str, projection: dict, user_id: str | None
) -> dict | None:
    summary = projection["summary"]
    with store.engine.begin() as conn:
        if not store.claim_projection_in(conn, session_id, revision):
            return None
        written = usage_turns_repo().replace_for_session_file_in(
            conn, session_file, projection["turns"], surface=projection["surface"], user_id=user_id
        )
        elsewhere = set(written["elsewhere"])
        for row in projection["turns"]:
            if row["turn_uuid"] in elsewhere:
                for column in TOKEN_COLUMNS:
                    summary[column] = (summary.get(column) or 0) - (row.get(column) or 0)
        usage = usage_repo()
        usage.replace_events_in(conn, session_file, projection["events"], processor_version=USAGE_PROCESSOR_VERSION)
        usage.upsert_summary_in(conn, summary, processor_version=USAGE_PROCESSOR_VERSION)
        record_session_summary(summary, client_name=projection["client"], conn=conn)
        store.mark_projected_in(conn, session_id, revision)
    return written


def project_session(session_id: str) -> dict[str, Any]:
    store = client_sessions_repo()
    first = store.get(session_id)
    if first is not None and first["legacy_key"] is None:
        adopt_uploaded_file(first)
    for _ in range(_ATTEMPTS):
        session = store.get(session_id)
        if session is None:
            return {"skipped": "session_gone"}
        if session.get("projected_revision") == session["revision"]:
            return {"skipped": "up_to_date", "session_file": session.get("legacy_key")}
        session_file = session["legacy_key"] or store.reserve_legacy_key(
            session_id,
            session_file_for(session["client_session_id"]),
            fallback_session_file_for(session["client"], session["client_session_id"]),
        )
        if session_file is None:
            return {"skipped": "session_gone"}
        username, user_id = _owner(session)
        projection = build_projection(
            session,
            store.events(session_id),
            session_file=session_file,
            username=username,
            user_id=user_id,
            lookup=MarketplaceItemLookup(),
        )
        written = _write(store, session_id, session["revision"], session_file, projection, user_id)
        if written is not None:
            return {
                "session_file": session_file,
                "turns": written["inserted"],
                "events": len(projection["events"]),
                "skipped": None,
            }
    return {"skipped": "revision_moved"}
