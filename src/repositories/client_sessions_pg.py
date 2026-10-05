from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine

from src.session_telemetry.events import SessionEvent
from src.sql_ident import quote_ident

_EVENT_COLUMNS = (
    "occurred_at",
    "rank",
    "seq",
    "kind",
    "model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "agent",
    "tool_name",
    "ref",
    "is_error",
    "attrs",
    "content",
)
_FILLABLE = (
    "model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "agent",
    "tool_name",
    "ref",
    "is_error",
    "content",
)
_PARTITIONED = frozenset({"client_session_events", "telemetry_batches"})
_ROW_KEY = "part = :part and session_id = :session_id and event_key = :event_key"
VERIFIED_SOURCES = frozenset({"token", "upload"})
CLAIMED_SOURCES = frozenset({"management", "client"})
ASSIGNED_SOURCES = frozenset({"admin"})


@dataclass(frozen=True)
class Owner:
    user_id: str | None
    source: str | None
    identity_id: str | None = None


@dataclass(frozen=True)
class AppendResult:
    session_id: str
    inserted: int
    replaced: int
    created: bool
    changed: bool
    revision: int


class SessionOwnerConflict(Exception):
    def __init__(self, client: str, client_session_id: str, current_user_id: str | None, new_user_id: str | None):
        super().__init__(f"session {client}/{client_session_id} is owned by {current_user_id!r}, not {new_user_id!r}")
        self.client = client
        self.client_session_id = client_session_id
        self.current_user_id = current_user_id
        self.new_user_id = new_user_id


def _month(day: date) -> tuple[date, date]:
    lower = day.replace(day=1)
    upper = date(lower.year + (lower.month == 12), lower.month % 12 + 1, 1)
    return lower, upper


def _utc(received_at: datetime | None) -> datetime:
    return (received_at or datetime.now(UTC)).astimezone(UTC)


def _resolve_owner(client: str, client_session_id: str, current: Owner, new: Owner | None) -> Owner:
    if new is None or (new.user_id is None and new.source is None):
        return current
    if current.user_id is None and current.source is None:
        return new
    current_verified = current.source in VERIFIED_SOURCES
    new_verified = new.source in VERIFIED_SOURCES
    if not current_verified and new_verified:
        return new
    if current_verified and new_verified and new.user_id != current.user_id:
        raise SessionOwnerConflict(client, client_session_id, current.user_id, new.user_id)
    return current


def _with_attrs(statement: sa.TextClause) -> sa.TextClause:
    return statement.bindparams(sa.bindparam("attrs", type_=JSONB))


def _validate(events: Sequence[SessionEvent], source: str, replace_source: str | None) -> None:
    if source not in ("telemetry", "file"):
        raise ValueError(f"unknown source {source!r}")
    if source == "telemetry" and replace_source == "file":
        raise ValueError("telemetry never replaces file events")
    for event in events:
        if not event.client_session_id:
            raise ValueError(f"event {event.event_key!r} has no client session id")


class ClientSessionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def ensure_partition(self, conn: Connection, table: str, lower: date, upper: date) -> None:
        if table not in _PARTITIONED:
            raise ValueError(f"not a partitioned table: {table!r}")
        suffix = lower.strftime("%Y_%m") if table == "client_session_events" else lower.strftime("%Y_%m_%d")
        name = f"{table}_{suffix}"
        if conn.execute(sa.text("select to_regclass(:n)"), {"n": name}).scalar() is not None:
            return
        conn.execute(sa.text("select pg_advisory_xact_lock(hashtext(:n))"), {"n": name})
        conn.execute(
            sa.text(
                f"create table if not exists {quote_ident(name)} partition of {quote_ident(table)} "
                f"for values from ('{lower.isoformat()}') to ('{upper.isoformat()}')"
            )
        )

    def ensure_month(self, received_at: datetime) -> date:
        lower, upper = _month(_utc(received_at).date())
        with self._engine.begin() as conn:
            self.ensure_partition(conn, "client_session_events", lower, upper)
        return lower

    def ensure_day(self, received_at: datetime) -> date:
        day = _utc(received_at).date()
        with self._engine.begin() as conn:
            self.ensure_partition(conn, "telemetry_batches", day, day + timedelta(days=1))
        return day

    def append(
        self,
        events: Sequence[SessionEvent],
        *,
        source: str,
        owner: Owner | None = None,
        received_at: datetime | None = None,
        replace_source: str | None = None,
    ) -> list[AppendResult]:
        now = _utc(received_at)
        _validate(events, source, replace_source)
        if not events:
            return []
        self.ensure_month(now)
        with self._engine.begin() as conn:
            return self.append_in(
                conn, events, source=source, owner=owner, received_at=now, replace_source=replace_source
            )

    def insert_batch_in(
        self,
        conn: Connection,
        *,
        received_at: datetime,
        signal: str,
        token_id: str | None,
        owner_user_id: str | None,
        body: bytes,
    ) -> None:
        at = _utc(received_at)
        conn.execute(
            sa.text(
                "insert into telemetry_batches (received_on, received_at, signal, token_id, owner_user_id, body) "
                "values (:day, :at, :signal, :token, :owner, :body)"
            ),
            {"day": at.date(), "at": at, "signal": signal, "token": token_id, "owner": owner_user_id, "body": body},
        )

    def upsert_identity_in(self, conn: Connection, identity: Any, seen_at: datetime) -> tuple[str, str | None]:
        row = conn.execute(
            sa.text(
                "insert into client_identities (id, kind, value, first_seen_at, last_seen_at) "
                "values (:id, :kind, :value, :at, :at) "
                "on conflict (kind, value) do update set last_seen_at = greatest(client_identities.last_seen_at, excluded.last_seen_at) "
                "returning id, user_id"
            ),
            {"id": str(uuid.uuid4()), "kind": identity.kind, "value": identity.value, "at": _utc(seen_at)},
        ).one()
        return row.id, row.user_id

    def append_in(
        self,
        conn: Connection,
        events: Sequence[SessionEvent],
        *,
        source: str,
        owner: Owner | None = None,
        received_at: datetime,
        replace_source: str | None = None,
    ) -> list[AppendResult]:
        _validate(events, source, replace_source)
        now = _utc(received_at)
        groups: dict[tuple[str, str], list[SessionEvent]] = {}
        for event in events:
            groups.setdefault((event.client, event.client_session_id), []).append(event)
        return [
            self._append_session(conn, client, client_session_id, group, source, owner, now, replace_source)
            for (client, client_session_id), group in sorted(groups.items())
        ]

    def _append_session(
        self,
        conn: Connection,
        client: str,
        client_session_id: str,
        events: list[SessionEvent],
        source: str,
        owner: Owner | None,
        now: datetime,
        replace_source: str | None,
    ) -> AppendResult:
        lower, _ = _month(now.date())
        created_row = conn.execute(
            sa.text(
                "insert into client_sessions (id, client, client_session_id, part, owner_user_id, owner_source, "
                "identity_id, first_received_at, last_received_at) values (:id, :c, :s, :p, :u, :os, :i, :now, :now) "
                "on conflict (client, client_session_id) do nothing returning id"
            ),
            {
                "id": str(uuid.uuid4()),
                "c": client,
                "s": client_session_id,
                "p": lower,
                "now": now,
                "u": owner.user_id if owner else None,
                "os": owner.source if owner else None,
                "i": owner.identity_id if owner else None,
            },
        ).first()
        session = (
            conn.execute(
                sa.text(
                    "select id, part, owner_user_id, owner_source, identity_id from client_sessions "
                    "where client = :c and client_session_id = :s for update"
                ),
                {"c": client, "s": client_session_id},
            )
            .mappings()
            .one()
        )
        sid, part = session["id"], session["part"]
        current = Owner(session["owner_user_id"], session["owner_source"], session["identity_id"])
        resolved = _resolve_owner(client, client_session_id, current, owner)
        removed = 0
        if replace_source:
            removed = conn.execute(
                sa.text("delete from client_session_events where part = :p and session_id = :sid and source = :src"),
                {"p": part, "sid": sid, "src": replace_source},
            ).rowcount
        inserted = replaced = filled = 0
        for event in events:
            row: dict[str, Any] = {
                "part": part,
                "session_id": sid,
                "event_key": event.event_key,
                "source": source,
                "received_at": now,
            }
            row.update({c: getattr(event, c) for c in _EVENT_COLUMNS})
            row["attrs"] = dict(event.attrs)
            outcome = self._upsert_event(conn, row, source)
            inserted += outcome == "inserted"
            replaced += outcome == "replaced"
            filled += outcome == "filled"
        refs = sorted({e.ref for e in events if e.ref})
        if refs:
            self._anchor(conn, part, sid, refs)
        changed = bool(inserted + replaced + filled + removed) or resolved != current
        revision = conn.execute(
            sa.text(
                "update client_sessions set last_received_at = greatest(last_received_at, :now), "
                "revision = revision + :bump, "
                "events = (select count(*) from client_session_events where part = :p and session_id = :sid), "
                "first_event_at = (select min(occurred_at) from client_session_events "
                "where part = :p and session_id = :sid), "
                "last_event_at = (select max(occurred_at) from client_session_events "
                "where part = :p and session_id = :sid), "
                "has_telemetry = has_telemetry or :tel, has_file = has_file or :file, "
                "owner_user_id = :u, owner_source = :os, identity_id = :i where id = :sid returning revision"
            ),
            {
                "now": now,
                "bump": 1 if changed else 0,
                "p": part,
                "sid": sid,
                "tel": source == "telemetry",
                "file": source == "file",
                "u": resolved.user_id,
                "os": resolved.source,
                "i": resolved.identity_id,
            },
        ).scalar_one()
        return AppendResult(
            session_id=sid,
            inserted=inserted,
            replaced=replaced,
            created=created_row is not None,
            changed=changed,
            revision=revision,
        )

    def _upsert_event(self, conn: Connection, row: dict[str, Any], source: str) -> str:
        columns = ", ".join(row)
        values = ", ".join(f":{c}" for c in row)
        statement = _with_attrs(
            sa.text(
                f"insert into client_session_events ({columns}) values ({values}) "
                "on conflict (part, session_id, event_key) do nothing returning 1"
            )
        )
        if conn.execute(statement, row).first() is not None:
            return "inserted"
        existing = conn.execute(
            sa.text(f"select source from client_session_events where {_ROW_KEY} for update"),
            row,
        ).scalar_one()
        if source == "telemetry" and existing == "file":
            return "kept"
        if source == "file" and existing == "telemetry":
            assignments = ", ".join(f"{c} = :{c}" for c in (*_EVENT_COLUMNS, "source", "received_at"))
            conn.execute(
                _with_attrs(sa.text(f"update client_session_events set {assignments} where {_ROW_KEY}")),
                row,
            )
            return "replaced"
        fills = ", ".join(f"{c} = coalesce({c}, :{c})" for c in _FILLABLE)
        differs = " or ".join(f"coalesce({c}, :{c}) is distinct from {c}" for c in _FILLABLE)
        filled = conn.execute(
            _with_attrs(
                sa.text(
                    f"update client_session_events set {fills}, attrs = :attrs || attrs "
                    f"where {_ROW_KEY} and ({differs} or (:attrs || attrs) is distinct from attrs) returning 1"
                )
            ),
            row,
        ).first()
        return "filled" if filled is not None else "kept"

    def _anchor(self, conn: Connection, part: date, sid: str, refs: list[str]) -> None:
        conn.execute(
            sa.text(
                "update client_session_events c set occurred_at = p.occurred_at "
                "from client_session_events p where c.part = :p and p.part = :p and c.session_id = :sid "
                "and p.session_id = :sid and c.ref = p.ref and c.ref = any(:refs) and c.source = 'telemetry' "
                "and c.occurred_at <> p.occurred_at and ((c.kind = 'response' and p.kind = 'usage') "
                "or (c.kind = 'tool_result' and p.kind = 'tool_call'))"
            ),
            {"p": part, "sid": sid, "refs": refs},
        )

    def get(self, session_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("select * from client_sessions where id = :id"), {"id": session_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def find(self, client: str, client_session_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("select * from client_sessions where client = :c and client_session_id = :s"),
                    {"c": client, "s": client_session_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def events(self, session_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            part = conn.execute(sa.text("select part from client_sessions where id = :id"), {"id": session_id}).scalar()
            if part is None:
                return []
            rows = (
                conn.execute(
                    sa.text(
                        "select * from client_session_events where part = :part and session_id = :id "
                        "order by occurred_at, rank, seq, event_key"
                    ),
                    {"part": part, "id": session_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def ingest_status(self) -> dict:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "select max(last_received_at) as last_received_at, count(*) as total, "
                        "count(*) filter (where last_received_at > now() - interval '24 hours') as last_24h, "
                        "count(*) filter (where owner_user_id is null) as unassigned, "
                        "count(*) filter (where owner_source in ('management', 'client')) as claimed "
                        "from client_sessions"
                    )
                )
                .mappings()
                .one()
            )
            batches = conn.execute(
                sa.text(
                    "select count(*) from telemetry_batches where received_on >= current_date - 1 "
                    "and received_at > now() - interval '24 hours'"
                )
            ).scalar_one()
            identities = (
                conn.execute(
                    sa.text(
                        "select count(*) as total, count(*) filter (where user_id is null) as unassigned "
                        "from client_identities"
                    )
                )
                .mappings()
                .one()
            )
        return {
            "last_received_at": row["last_received_at"],
            "sessions": {"total": row["total"], "last_24h": row["last_24h"]},
            "batches_last_24h": batches,
            "unassigned_sessions": row["unassigned"],
            "claimed_sessions": row["claimed"],
            "identities": {"total": identities["total"], "unassigned": identities["unassigned"]},
            "duplicate_summaries": 0,
        }

    def list_identities(self, *, unassigned_only: bool, limit: int) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "select i.*, (select count(*) from client_sessions s where s.identity_id = i.id) as sessions "
                        "from client_identities i where (:all or i.user_id is null) "
                        "order by i.last_seen_at desc, i.id limit :limit"
                    ),
                    {"all": not unassigned_only, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def get_identity(self, identity_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "select i.*, (select count(*) from client_sessions s where s.identity_id = i.id) as sessions "
                        "from client_identities i where i.id = :id"
                    ),
                    {"id": identity_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def assign_identity(self, identity_id: str, user_id: str, by_user_id: str) -> int | None:
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.text(
                    "update client_identities set user_id = :u, assigned_by = :by, assigned_at = now() "
                    "where id = :id returning id"
                ),
                {"u": user_id, "by": by_user_id, "id": identity_id},
            ).first()
            if found is None:
                return None
            return conn.execute(
                sa.text(
                    "update client_sessions set owner_user_id = :u, owner_source = 'admin', revision = revision + 1 "
                    "where identity_id = :id and (owner_source is null or owner_source = 'admin') "
                    "and owner_user_id is distinct from :u"
                ),
                {"u": user_id, "id": identity_id},
            ).rowcount

    def unassign_identity(self, identity_id: str) -> bool:
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.text(
                    "update client_identities set user_id = null, assigned_by = null, assigned_at = null "
                    "where id = :id returning id"
                ),
                {"id": identity_id},
            ).first()
            if found is None:
                return False
            conn.execute(
                sa.text(
                    "update client_sessions set owner_user_id = null, owner_source = null, revision = revision + 1 "
                    "where identity_id = :id and owner_source = 'admin'"
                ),
                {"id": identity_id},
            )
            return True
