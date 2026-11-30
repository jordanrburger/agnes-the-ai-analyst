from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from services.session_processors.telemetry_merge import adopt_uploaded_file
from services.session_processors.usage_lib import TOKEN_COLUMNS, USAGE_PROCESSOR_VERSION, MarketplaceItemLookup
from src.product_events.sessions import record_session_summary
from src.repositories import client_sessions_repo, usage_repo, usage_turns_repo, users_repo
from src.session_telemetry.account import account_kind
from src.session_telemetry.projection_window import (
    CHECKPOINT_MARGIN,
    STATE_VERSION,
    Fallback,
    ProjectionPass,
    project_rows,
)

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


def _assemble(
    session: Mapping[str, Any],
    projected: ProjectionPass,
    *,
    session_file: str,
    username: str | None,
    user_id: str | None,
) -> dict[str, Any]:
    client_session_id = session["client_session_id"]
    summary = dict(projected.summary)
    summary.update(
        session_file=session_file,
        session_id=client_session_id,
        username=username,
        user_id=user_id,
        origin=MERGED_ORIGIN if session.get("has_file") else ORIGIN,
        claude_account=account_kind(session),
        uploaded_at=session.get("first_received_at"),
    )
    surface = "codex" if session["client"] == "codex" else "claude_code"
    agent_by_uuid = {line.get("uuid"): line.get("agent") for line in projected.lines}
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
        for turn in projected.turns
    ]
    events = projected.event_rows if username else []
    return {"summary": summary, "events": events, "turns": turn_rows, "surface": surface, "client": session["client"]}


def _build(
    session: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    session_file: str,
    username: str | None,
    user_id: str | None,
    lookup: Any,
    prior: Mapping[str, Any] | None = None,
    cut: datetime | None = None,
    carry_cwds: bool = False,
) -> tuple[dict[str, Any], ProjectionPass]:
    projected = project_rows(
        session,
        rows,
        session_file=session_file,
        username=username,
        user_id=user_id,
        lookup=lookup,
        prior=prior,
        cut=cut,
        carry_cwds=carry_cwds,
    )
    return _assemble(session, projected, session_file=session_file, username=username, user_id=user_id), projected


def build_projection(
    session: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    session_file: str,
    username: str | None,
    user_id: str | None,
    lookup: Any,
) -> dict[str, Any]:
    return _build(session, rows, session_file=session_file, username=username, user_id=user_id, lookup=lookup)[0]


def _subtract(summary: dict, turns: Iterable[Mapping[str, Any]]) -> None:
    for row in turns:
        for column in TOKEN_COLUMNS:
            summary[column] = (summary.get(column) or 0) - (row.get(column) or 0)


def _excluded(turns: Sequence[Mapping[str, Any]], elsewhere: set[str], cut: datetime) -> dict[str, dict[str, int]]:
    return {
        row["turn_uuid"]: {column: row.get(column) or 0 for column in TOKEN_COLUMNS}
        for row in turns
        if row["turn_uuid"] in elsewhere and row["occurred_at"] is not None and row["occurred_at"] < cut
    }


@dataclass(frozen=True)
class _Checkpoint:
    state: dict | None
    cut: datetime | None
    inputs: Mapping[str, Any]
    excluded: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    since: datetime | None = None
    reopened: Sequence[str] = ()
    reattribute: MarketplaceItemLookup | None = None

    def row(self, revision: int, turns: Sequence[Mapping[str, Any]], elsewhere: set[str]) -> dict | None:
        if self.state is None or self.cut is None:
            return None
        state = {**self.state, "excluded": {**self.excluded, **_excluded(turns, elsewhere, self.cut)}}
        text = json.dumps(state, ensure_ascii=False)
        try:
            text.encode()
        except UnicodeEncodeError:
            return None
        if "\\u0000" in text:
            return None
        return {**self.inputs, "revision": revision, "checkpoint_at": self.cut, "state": text}


def _marks(session: Mapping[str, Any]) -> tuple[Any, bool]:
    return session.get("projection_dirty_from"), bool(session.get("projection_full"))


def _write(
    store: Any,
    session: Mapping[str, Any],
    session_file: str,
    projection: dict,
    user_id: str | None,
    checkpoint: _Checkpoint | None = None,
) -> dict | None:
    summary = projection["summary"]
    since = checkpoint.since if checkpoint else None
    excluded = checkpoint.excluded if checkpoint else {}
    reattribute = checkpoint.reattribute if checkpoint else None
    with store.engine.begin() as conn:
        marks = _marks(session) if checkpoint else None
        if not store.claim_projection_in(conn, session["id"], session["revision"], marks=marks):
            return None
        written = usage_turns_repo().replace_for_session_file_in(
            conn,
            session_file,
            projection["turns"],
            surface=projection["surface"],
            user_id=user_id,
            since=since,
            recheck=sorted(excluded),
        )
        elsewhere = set(written["elsewhere"])
        if not set(excluded) <= elsewhere:
            raise Fallback("elsewhere_changed")
        _subtract(summary, [row for row in projection["turns"] if row["turn_uuid"] in elsewhere])
        _subtract(summary, excluded.values())
        usage = usage_repo()
        usage.replace_events_in(
            conn,
            session_file,
            projection["events"],
            processor_version=USAGE_PROCESSOR_VERSION,
            since=since,
            event_uuids=checkpoint.reopened if checkpoint else (),
        )
        reattributed = usage.reattribute_in(conn, session_file, reattribute) if reattribute is not None else 0
        previous_owner = usage.session_owner_in(conn, session_file)
        usage.upsert_summary_in(conn, summary, processor_version=USAGE_PROCESSOR_VERSION)
        record_session_summary(summary, client_name=projection["client"], conn=conn)
        if checkpoint is not None:
            saved = checkpoint.row(session["revision"], projection["turns"], elsewhere)
            if saved is None:
                store.drop_projection_checkpoint_in(conn, session["id"])
            else:
                store.save_projection_checkpoint_in(conn, session["id"], saved)
        store.mark_projected_in(conn, session["id"], session["revision"], clean=checkpoint is not None)
    from app.services.activity_summary import drop_user_activity_cache

    for owner in {previous_owner, user_id}:
        drop_user_activity_cache(owner)
    return {**written, "events": len(projection["events"]), "reattributed": reattributed}


def _inputs(session_file: str, username: str | None, user_id: str | None, lookup: Any) -> dict[str, Any]:
    return {
        "session_file": session_file,
        "owner_user_id": user_id,
        "username": username,
        "processor_version": USAGE_PROCESSOR_VERSION,
        "lookup_fingerprint": lookup.fingerprint,
    }


def _stale_reason(
    session: Mapping[str, Any],
    checkpoint: Mapping[str, Any] | None,
    inputs: Mapping[str, Any],
    *,
    reattribution: bool,
    merged_upload: bool,
) -> str | None:
    dirty_from, full = _marks(session)
    if merged_upload:
        return "merged_upload"
    if checkpoint is None:
        return "no_checkpoint"
    if checkpoint["revision"] != session.get("projected_revision"):
        return "stale_checkpoint"
    if (checkpoint["state"] or {}).get("version") != STATE_VERSION:
        return "state_version"
    if full:
        return "flagged"
    if dirty_from is None:
        return "unmarked"
    for key, value in inputs.items():
        if reattribution and key == "lookup_fingerprint":
            continue
        if checkpoint[key] != value:
            return f"changed_{key}"
    if dirty_from < checkpoint["checkpoint_at"]:
        return "late"
    return None


def _cut(rows: Sequence[Mapping[str, Any]]) -> datetime:
    return min(rows[-1]["occurred_at"], max(row["received_at"] for row in rows)) - CHECKPOINT_MARGIN


def _project_checkpointed(
    store: Any,
    session: Mapping[str, Any],
    *,
    session_file: str,
    username: str | None,
    user_id: str | None,
    reattribution: bool,
    merged: bool,
) -> tuple[dict | None, str | None]:
    lookup = MarketplaceItemLookup()
    inputs = _inputs(session_file, username, user_id, lookup)
    stored = store.projection_checkpoint(session["id"])
    merged_upload = bool(session.get("has_file")) and not merged
    reason = _stale_reason(session, stored, inputs, reattribution=reattribution, merged_upload=merged_upload)
    if reason is None and stored is not None:
        since = stored["checkpoint_at"]
        prior = stored["state"]
        try:
            rows = store.events(session["id"], since=since)
            cut = max(since, _cut(rows)) if rows else since
            projection, projected = _build(
                session,
                rows,
                session_file=session_file,
                username=username,
                user_id=user_id,
                lookup=lookup,
                prior=prior,
                cut=cut,
                carry_cwds=merged,
            )
            if store.has_events_before(session["id"], session["part"], projected.probe_keys, since):
                raise Fallback("crosses_checkpoint")
            checkpoint = _Checkpoint(
                projected.state,
                cut,
                inputs,
                excluded=prior.get("excluded") or {},
                since=since,
                reopened=projected.reopened,
                reattribute=lookup if stored["lookup_fingerprint"] != inputs["lookup_fingerprint"] else None,
            )
            return _write(store, session, session_file, projection, user_id, checkpoint), None
        except Fallback as exc:
            reason = exc.reason
        except ValueError:
            reason = "fold_order"
    rows = store.events(session["id"])
    cut = _cut(rows) if rows and not merged_upload else None
    projection, projected = _build(
        session,
        rows,
        session_file=session_file,
        username=username,
        user_id=user_id,
        lookup=lookup,
        cut=cut,
        carry_cwds=merged,
    )
    return _write(store, session, session_file, projection, user_id, _Checkpoint(projected.state, cut, inputs)), reason


def project_session(session_id: str) -> dict[str, Any]:
    from app.switches import switch_value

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
        path: dict[str, Any] = {}
        if switch_value("session_projection_incremental"):
            reattribution = bool(switch_value("session_projection_reattribution"))
            written, reason = _project_checkpointed(
                store,
                session,
                session_file=session_file,
                username=username,
                user_id=user_id,
                reattribution=reattribution,
                merged=bool(switch_value("session_projection_merged_incremental")),
            )
            path = {"projection": "full" if reason else "incremental", "fallback": reason}
            if reattribution and written is not None:
                path["reattributed"] = written["reattributed"]
        else:
            projection = build_projection(
                session,
                store.events(session_id),
                session_file=session_file,
                username=username,
                user_id=user_id,
                lookup=MarketplaceItemLookup(),
            )
            written = _write(store, session, session_file, projection, user_id)
        if written is not None:
            return {
                "session_file": session_file,
                "turns": written["inserted"],
                "events": written["events"],
                "skipped": None,
                **path,
            }
    return {"skipped": "revision_moved"}
