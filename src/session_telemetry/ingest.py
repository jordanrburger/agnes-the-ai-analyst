from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.engine import Connection

from src.repositories import client_sessions_repo
from src.repositories.client_sessions_pg import Owner, SessionOwnerConflict
from src.service_accounts import is_service_account
from src.session_telemetry import claude_code, codex
from src.session_telemetry.otlp import decode_logs, decode_traces
from src.session_telemetry.ownership import SessionClaims, claims_from_logs, claims_from_spans, resolve_owner

SIGNALS = ("logs", "traces", "metrics")


@dataclass(frozen=True)
class IngestResult:
    stored: int
    sessions: int
    changed_sessions: tuple[str, ...]
    conflicts: int
    private: int = 0


_EMPTY = IngestResult(0, 0, (), 0)


def _decode(signal: str, body: bytes):
    if signal == "logs":
        records = decode_logs(body)
        return claude_code.events_from_logs(records) + codex.events_from_logs(records), claims_from_logs(records)
    spans = decode_traces(body)
    return claude_code.events_from_spans(spans), claims_from_spans(spans)


def _no_claim(key: tuple[str, str]) -> SessionClaims:
    return SessionClaims(key[0], key[1], None, None, None)


def ingest(
    signal: str,
    body: bytes,
    *,
    token_user: dict,
    token_id: str | None,
    received_at: datetime | None = None,
    folder: str | None = None,
    settle: Callable[[Connection], None] | None = None,
) -> IngestResult:
    if signal not in SIGNALS:
        raise ValueError(f"unknown signal {signal!r}")
    if signal == "metrics":
        return _EMPTY
    events, claims = _decode(signal, body)
    if not events:
        return _EMPTY
    repo = client_sessions_repo()
    shared = is_service_account(token_user)
    at = (received_at or datetime.now(UTC)).astimezone(UTC)
    repo.ensure_month(at)
    repo.ensure_day(at)
    by_session = defaultdict(list)
    for event in events:
        by_session[(event.client, event.client_session_id)].append(event)
    keys = sorted({*by_session, *claims})
    stored = conflicts = private = 0
    refs: list[str] = []
    unreferenced = False
    changed: list[str] = []
    session_folder = None if shared else folder
    with repo.engine.begin() as conn:
        conn.exec_driver_sql("set local synchronous_commit = off")
        if settle is not None:
            conn.exec_driver_sql("set local lock_timeout = '60s'")
        repo.lock_private_marks_in(conn, [sid for _, sid in keys])
        identities: dict = {}
        if shared:
            wanted = {claims[key].identity for key in keys if key in claims and claims[key].identity}
            for identity in sorted(wanted, key=lambda i: (i.kind, i.value)):
                identities[identity] = repo.upsert_identity_in(conn, identity, at)
        for key in keys:
            claim = claims.get(key) or _no_claim(key)
            identity_id, assigned = identities.get(claim.identity, (None, None)) if claim.identity else (None, None)
            resolved = resolve_owner(
                token_user,
                claim,
                user_by_email=lambda email: repo.user_by_email_in(conn, email),
                user_by_id=lambda user_id: repo.user_by_id_in(conn, user_id),
                assigned_user_id=assigned,
            )
            group = by_session.get(key)
            if not group:
                private += repo.is_private_to_any_in(conn, key[0], key[1], (resolved.user_id,))
                row_id = repo.session_row_id_in(conn, *key)
                if row_id:
                    refs.append(row_id)
                else:
                    unreferenced = True
                continue
            owner = Owner(resolved.user_id, resolved.source, identity_id) if resolved.user_id or identity_id else None
            savepoint = conn.begin_nested()
            try:
                [result] = repo.append_in(
                    conn,
                    group,
                    source="telemetry",
                    owner=owner,
                    received_at=at,
                    os_type=claim.os_type,
                    folder=session_folder,
                )
            except SessionOwnerConflict as conflict:
                savepoint.rollback()
                conflicts += 1
                private += repo.is_private_to_any_in(
                    conn, key[0], key[1], (conflict.current_user_id, conflict.new_user_id)
                )
                row_id = repo.session_row_id_in(conn, *key)
                if row_id:
                    refs.append(row_id)
                else:
                    unreferenced = True
                continue
            savepoint.commit()
            refs.append(result.session_id)
            private += result.private
            stored += result.inserted + result.replaced
            if result.changed:
                changed.append(result.session_id)
        if not private and not unreferenced:
            repo.insert_batch_in(
                conn,
                received_at=at,
                signal=signal,
                token_id=token_id,
                owner_user_id=None if shared else token_user["id"],
                body=body,
                session_refs=refs,
            )
        if settle is not None:
            settle(conn)
    return IngestResult(stored, len(by_session), tuple(changed), conflicts, private)
