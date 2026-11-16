from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.engine import Connection

from src.repositories import client_sessions_repo
from src.repositories.client_sessions_pg import GroupEntry, IdentityHint, Owner, SessionOwnerConflict
from src.service_accounts import is_service_account
from src.session_telemetry import claude_code, codex
from src.session_telemetry.events import SessionEvent
from src.session_telemetry.otlp import decode_logs, decode_traces
from src.session_telemetry.ownership import (
    SessionClaims,
    claims_from_logs,
    claims_from_spans,
    better_hint,
    hints_enabled,
    resolve_owner,
    unmatched_emails,
)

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
        users_by_email: dict[str, dict | None] = {}

        def user_by_email(email: str) -> dict | None:
            if email not in users_by_email:
                users_by_email[email] = repo.user_by_email_in(conn, email)
            return users_by_email[email]

        if shared:
            hinting = hints_enabled()
            wanted: dict = {}
            for key in keys:
                claim = claims.get(key)
                if claim and claim.identity:
                    emails = unmatched_emails(claim, user_by_email) if hinting else None
                    wanted[claim.identity] = better_hint(wanted.get(claim.identity), emails)
            for identity in sorted(wanted, key=lambda i: (i.kind, i.value)):
                emails = wanted[identity]
                hint = IdentityHint(emails[0], emails[1], at) if emails is not None else None
                identities[identity] = repo.upsert_identity_in(conn, identity, at, hint=hint)
        for key in keys:
            claim = claims.get(key) or _no_claim(key)
            identity_id, assigned = identities.get(claim.identity, (None, None)) if claim.identity else (None, None)
            resolved = resolve_owner(
                token_user,
                claim,
                user_by_email=user_by_email,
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


@dataclass(frozen=True)
class PreparedBatch:
    signal: str
    body: bytes
    token_user: dict
    token_id: str | None
    received_at: datetime
    folder: str | None
    events: tuple[SessionEvent, ...]
    claims: Mapping[tuple[str, str], SessionClaims]


@dataclass(frozen=True)
class GroupResult:
    changed_sessions: tuple[str, ...]
    conflicts: tuple[int, ...]


def prepare_batch(
    signal: str,
    body: bytes,
    *,
    token_user: dict,
    token_id: str | None,
    received_at: datetime | None = None,
    folder: str | None = None,
) -> PreparedBatch:
    if signal not in SIGNALS:
        raise ValueError(f"unknown signal {signal!r}")
    events, claims = ([], {}) if signal == "metrics" else _decode(signal, body)
    at = (received_at or datetime.now(UTC)).astimezone(UTC)
    return PreparedBatch(signal, body, token_user, token_id, at, folder, tuple(events), claims)


def ingest_group(batches: Sequence[PreparedBatch], settle: Callable[[Connection], None]) -> GroupResult:
    repo = client_sessions_repo()
    work = [index for index, batch in enumerate(batches) if batch.events]
    days = {batches[index].received_at.date(): batches[index].received_at for index in work}
    for at in {(at.year, at.month): at for at in days.values()}.values():
        repo.ensure_month(at)
    for at in days.values():
        repo.ensure_day(at)
    conflicts = [0] * len(batches)
    changed: list[str] = []
    with repo.engine.begin() as conn:
        conn.exec_driver_sql("set local synchronous_commit = off")
        conn.exec_driver_sql("set local lock_timeout = '60s'")
        if work:
            changed = _append_group(repo, conn, batches, work, conflicts)
        settle(conn)
    return GroupResult(tuple(changed), tuple(conflicts))


def _append_group(
    repo: Any, conn: Connection, batches: Sequence[PreparedBatch], work: Sequence[int], conflicts: list[int]
) -> list[str]:
    plans = []
    for index in work:
        by_session: dict[tuple[str, str], list[SessionEvent]] = defaultdict(list)
        for event in batches[index].events:
            by_session[(event.client, event.client_session_id)].append(event)
        plans.append((index, by_session, sorted({*by_session, *batches[index].claims})))
    marks = repo.lock_private_marks_in(conn, sorted({sid for _, _, keys in plans for _, sid in keys}))
    users_by_email: dict[str, dict | None] = {}
    users_by_id: dict[str, dict | None] = {}

    def user_by_email(email: str) -> dict | None:
        if email not in users_by_email:
            users_by_email[email] = repo.user_by_email_in(conn, email)
        return users_by_email[email]

    identities = _group_identities(repo, conn, batches, plans, user_by_email)

    def user_by_id(user_id: str) -> dict | None:
        if user_id not in users_by_id:
            users_by_id[user_id] = repo.user_by_id_in(conn, user_id)
        return users_by_id[user_id]

    entries: list[GroupEntry] = []
    spans = []
    for index, by_session, keys in plans:
        batch = batches[index]
        shared = is_service_account(batch.token_user)
        start = len(entries)
        for key in keys:
            claim = batch.claims.get(key) or _no_claim(key)
            identity_id, assigned = identities[claim.identity] if shared and claim.identity else (None, None)
            resolved = resolve_owner(
                batch.token_user,
                claim,
                user_by_email=user_by_email,
                user_by_id=user_by_id,
                assigned_user_id=assigned,
            )
            entries.append(
                GroupEntry(
                    client=key[0],
                    client_session_id=key[1],
                    events=tuple(by_session.get(key, ())),
                    owner=Owner(resolved.user_id, resolved.source, identity_id)
                    if resolved.user_id or identity_id
                    else None,
                    claimant=resolved.user_id,
                    os_type=claim.os_type,
                    folder=None if shared else batch.folder,
                    received_at=batch.received_at,
                )
            )
        spans.append((index, start, len(entries)))
    outcomes, changed = repo.append_group_in(conn, marks, entries)
    stored = []
    for index, start, end in spans:
        mine = outcomes[start:end]
        conflicts[index] = sum(outcome.conflict for outcome in mine)
        if any(outcome.private or outcome.session_id is None for outcome in mine):
            continue
        batch = batches[index]
        stored.append(
            {
                "received_at": batch.received_at,
                "signal": batch.signal,
                "token_id": batch.token_id,
                "owner_user_id": None if is_service_account(batch.token_user) else batch.token_user["id"],
                "body": batch.body,
                "session_refs": [outcome.session_id for outcome in mine if outcome.session_id],
            }
        )
    repo.insert_batches_in(conn, stored)
    return changed


def _group_identities(
    repo: Any,
    conn: Connection,
    batches: Sequence[PreparedBatch],
    plans: Sequence[tuple[int, Mapping[tuple[str, str], list[SessionEvent]], list[tuple[str, str]]]],
    user_by_email: Callable[[str], dict | None],
) -> dict[Any, tuple[str, str | None]]:
    hinting = hints_enabled()
    sightings: dict[Any, list[datetime]] = {}
    hints: dict[Any, IdentityHint] = {}
    for index, _, keys in plans:
        batch = batches[index]
        if not is_service_account(batch.token_user):
            continue
        found: dict[Any, tuple[str | None, str | None] | None] = {}
        for key in keys:
            claim = batch.claims.get(key)
            if claim and claim.identity:
                emails = unmatched_emails(claim, user_by_email) if hinting else None
                found[claim.identity] = better_hint(found.get(claim.identity), emails)
        for identity, emails in found.items():
            sightings.setdefault(identity, []).append(batch.received_at)
            latest = hints.get(identity)
            if emails is not None and (latest is None or latest.seen_at <= batch.received_at):
                hints[identity] = IdentityHint(emails[0], emails[1], batch.received_at)
    return {
        identity: repo.upsert_identity_in(
            conn, identity, sightings[identity][0], sightings[identity][1:], hint=hints.get(identity)
        )
        for identity in sorted(sightings, key=lambda i: (i.kind, i.value))
    }
