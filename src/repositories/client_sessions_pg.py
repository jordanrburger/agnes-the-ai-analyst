from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine

from src.instance_mirror.gate import own_sql
from src.repositories.usage_turns_pg import delete_turns_in
from src.session_telemetry.account import merge_organization_id
from src.session_telemetry.clients import STORED_CLIENTS
from src.session_telemetry.events import SessionEvent
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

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
_PARTITION_FORMAT = {"client_session_events": "%Y_%m", "telemetry_batches": "%Y_%m_%d"}
_DROP_LOCK_TIMEOUT = "5s"
_IDENTITY_SEEN_REFRESH = timedelta(minutes=5)
_CLAIM_SESSIONS = 100
_NEWER_HINT = (
    "case when excluded.hint_seen_at is not null and (client_identities.hint_seen_at is null "
    "or excluded.hint_seen_at >= client_identities.hint_seen_at) then "
)
_PURGE_LOCK_TIMEOUT_SECONDS = 5
_PURGE_LOCK_TIMEOUT_MAX_SECONDS = 600
_LOCK_NOT_AVAILABLE = "55P03"
_PURGE_DELETE_CHUNK = 500
_MERGE_CHUNK = 1000
_HASHED_MATCH_WINDOW = timedelta(hours=1)
_UNTIMED = datetime(1970, 1, 2, tzinfo=UTC)
_OWN_SESSION = own_sql("s", source="'analyst'", thread="s.client_session_id")
_ANALYSIS_PENDING = (
    "from client_sessions s left join session_processor_state p "
    "on p.processor_name = :ledger and p.session_file = s.legacy_key "
    "where s.has_telemetry and s.legacy_key is not null and s.owner_user_id is not null "
    f"and {_OWN_SESSION} "
    "and not exists (select 1 from private_client_sessions pc "
    "where pc.client_session_id = s.client_session_id and pc.user_id = s.owner_user_id) "
    "and s.last_received_at < :settled and not coalesce("
    "substring(p.file_hash from '^v[0-9]+:([^#]*)') = ('r' || s.revision || ':' || s.owner_user_id) "
    "and cast(substring(p.file_hash from '^v([0-9]+):') as integer) >= :version, false) "
)
_BEHIND = "revision > coalesce(projected_revision, 0)"
_REPROJECTION_START_LOCK = "client-session-reprojection-start"
_PRIVATE_LOCK_NAMESPACE = 7_301_301
_PRIVATE_BATCH_PURGE_LOCK_NAMESPACE = 7_301_302
_CONVERSATION_KINDS = ("prompt", "response", "thinking")
_PRIVATE_SCRUBBED_KINDS = (*_CONVERSATION_KINDS, "tool_call", "tool_result", "error", "note")
_TOOL_IDENTITY_KEYS = {"Skill": ("skill", "name"), "Task": ("subagent_type",), "Agent": ("subagent_type",)}
_CONTENT_ATTRS = ("command", "cwd")
VERIFIED_SOURCES = frozenset({"token", "upload"})
SESSION_ID_ONLY_SOURCE = "token"
CLAIMED_SOURCES = frozenset({"management", "client"})
ASSIGNED_SOURCES = frozenset({"admin"})
_USAGE_ROW_TABLES = ("usage_events", "usage_session_summary")
_ADOPTION_CLEARED_TABLES = (*_USAGE_ROW_TABLES, "session_processor_state")
_PROJECTION_KEY_PREFIX = "telemetry/"
_PROJECTED_TABLES = (
    "usage_events",
    "usage_session_summary",
    "session_annotations",
    "session_processor_state",
)
_DUPLICATE_SUMMARIES_SQL = """
with candidates as (
    select session_file, session_id as match_key from usage_session_summary
    where regexp_replace(session_file, '^.*/', '') is distinct from 'chat-' || session_id || '.jsonl'
    union all
    select session_file, regexp_replace(regexp_replace(session_file, '^.*/', ''), '\\.jsonl$', '')
    from usage_session_summary
    where regexp_replace(session_file, '^.*/', '') is distinct from 'chat-' || session_id || '.jsonl'
)
select count(distinct s.id) from client_sessions s
join candidates c on c.match_key = s.client_session_id
where c.session_file is distinct from s.legacy_key
and not exists (select 1 from client_sessions o where o.legacy_key = c.session_file)
"""


@dataclass(frozen=True)
class Owner:
    user_id: str | None
    source: str | None
    identity_id: str | None = None


@dataclass(frozen=True)
class IdentityHint:
    user_email: str | None
    agnes_user: str | None
    seen_at: datetime


@dataclass(frozen=True)
class AppendResult:
    session_id: str
    inserted: int
    replaced: int
    created: bool
    changed: bool
    revision: int
    private: bool = False


@dataclass(frozen=True)
class PrivateMark:
    sessions: int
    events: int
    batches_since: date | None = None
    legacy_keys: tuple[str, ...] = ()


class SessionOwnerConflict(Exception):
    def __init__(self, client: str, client_session_id: str, current_user_id: str | None, new_user_id: str | None):
        super().__init__(f"session {client}/{client_session_id} is owned by {current_user_id!r}, not {new_user_id!r}")
        self.client = client
        self.client_session_id = client_session_id
        self.current_user_id = current_user_id
        self.new_user_id = new_user_id


@dataclass(frozen=True)
class GroupEntry:
    client: str
    client_session_id: str
    events: tuple[SessionEvent, ...]
    owner: Owner | None
    claimant: str | None
    os_type: str | None
    folder: str | None
    received_at: datetime
    organization_id: str | None = None


@dataclass(frozen=True)
class PrivateMarksLock:
    client_session_ids: frozenset[str]


@dataclass(frozen=True)
class GroupOutcome:
    session_id: str | None
    private: bool
    conflict: bool


@dataclass
class _GroupSession:
    id: str
    part: date
    owner: Owner
    folder: str | None
    awaiting_creation: bool
    os_type: str | None = None
    organization_id: str | None = None
    received_at: datetime | None = None
    owner_changed: bool = False
    appended: bool = False
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    refs: set[str] = field(default_factory=set)


def _month(day: date) -> tuple[date, date]:
    lower = day.replace(day=1)
    upper = date(lower.year + (lower.month == 12), lower.month % 12 + 1, 1)
    return lower, upper


def _utc(received_at: datetime | None) -> datetime:
    return (received_at or datetime.now(UTC)).astimezone(UTC)


def _partition_name(table: str, lower: date) -> str:
    return f"{table}_{lower.strftime(_PARTITION_FORMAT[table])}"


def _partition_lower(table: str, name: str) -> date | None:
    try:
        lower = (
            datetime.strptime(name.removeprefix(f"{table}_"), _PARTITION_FORMAT[table]).replace(tzinfo=UTC).date()
        )
    except ValueError:
        return None
    return lower if _partition_name(table, lower) == name else None


def _lock_unavailable(exc: sa.exc.DBAPIError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE


def _delete_session_events(conn: Connection, sessions: Sequence[Any]) -> None:
    by_part: dict[date, list[str]] = {}
    for sid, part in sessions:
        by_part.setdefault(part, []).append(sid)
    for part, ids in by_part.items():
        conn.execute(
            sa.text("delete from client_session_events where part = :p and session_id = any(:ids)"),
            {"p": part, "ids": ids},
        )


def _delete_projection(
    conn: Connection, legacy_keys: Sequence[str | None], *, keep_annotations_of: Sequence[str] = ()
) -> None:
    keys = [key for key in dict.fromkeys(legacy_keys) if key]
    if not keys:
        return
    kept = set(keep_annotations_of)
    delete_turns_in(conn, keys)
    for table in _PROJECTED_TABLES:
        if table == "session_annotations":
            annotated = [key for key in keys if key not in kept]
            if annotated:
                conn.execute(
                    sa.text(f"delete from {quote_ident(table)} where session_file = any(:keys)"), {"keys": annotated}
                )
            continue
        conn.execute(sa.text(f"delete from {quote_ident(table)} where session_file = any(:keys)"), {"keys": keys})


_UNASSIGNED_SESSIONS = (
    "select identity_id, count(*) as n from client_sessions "
    "where owner_user_id is null and identity_id is not null group by identity_id"
)


def identity_of(owner_source: str | None, owner_user_id: str | None) -> str:
    if owner_user_id is None:
        return "unassigned"
    if owner_source in VERIFIED_SOURCES:
        return "verified"
    if owner_source in CLAIMED_SOURCES:
        return "claimed"
    if owner_source in ASSIGNED_SOURCES:
        return "assigned"
    return "unassigned"


def _hint_is_news(known: Any, hint: IdentityHint) -> bool:
    if known.hint_seen_at is not None and hint.seen_at < known.hint_seen_at:
        return False
    if not (hint.user_email or hint.agnes_user):
        return bool(known.hint_user_email or known.hint_agnes_user)
    changed = (hint.user_email, hint.agnes_user) != (known.hint_user_email, known.hint_agnes_user)
    return changed or known.hint_seen_at is None or known.hint_seen_at < hint.seen_at - _IDENTITY_SEEN_REFRESH


def _lock_identities(conn: Connection, identity_ids: Sequence[str]) -> None:
    conn.execute(
        sa.text("select id from client_identities where id = any(:ids) order by kind, value, id for update"),
        {"ids": list(identity_ids)},
    ).all()


def _email_identities(conn: Connection, email: str) -> list[str]:
    return list(
        conn.execute(
            sa.text(
                "select id from client_identities where kind = 'email' and value = lower(:e) order by id for update"
            ),
            {"e": email.strip()},
        ).scalars()
    )


def _identity_is_theirs(conn: Connection, identity_id: str | None, user_id: str | None) -> bool:
    if not identity_id or not user_id:
        return False
    return (
        conn.execute(
            sa.text(
                "select 1 from client_identities i where i.id = :i and (i.user_id = :u or "
                "(i.kind = 'email' and i.value = (select lower(email) from users where id = :u)))"
            ),
            {"i": identity_id, "u": user_id},
        ).first()
        is not None
    )


def _resolve_owner(
    client: str,
    client_session_id: str,
    current: Owner,
    new: Owner | None,
    *,
    created: bool = False,
    identity_is_theirs: bool = False,
) -> Owner:
    if new is None or (new.user_id is None and new.source is None):
        return current
    unowned = current.user_id is None and current.source is None and current.identity_id is None
    if new.source == SESSION_ID_ONLY_SOURCE and new.user_id != current.user_id and not created:
        if not (current.user_id is None and identity_is_theirs):
            raise SessionOwnerConflict(client, client_session_id, current.user_id, new.user_id)
    if unowned:
        return new
    new_verified = new.source in VERIFIED_SOURCES
    if not new_verified:
        return new if current.user_id is None and current.source is None else current
    if current.source in VERIFIED_SOURCES and new.user_id != current.user_id:
        raise SessionOwnerConflict(client, client_session_id, current.user_id, new.user_id)
    return new if current.source not in VERIFIED_SOURCES else current


def _purge_lock_seconds() -> int:
    from app.instance_config import get_value

    seconds = get_value("session_telemetry", "purge_lock_timeout_seconds", default=_PURGE_LOCK_TIMEOUT_SECONDS)
    try:
        return min(max(int(seconds), 1), _PURGE_LOCK_TIMEOUT_MAX_SECONDS)
    except (TypeError, ValueError, OverflowError):
        return _PURGE_LOCK_TIMEOUT_SECONDS


def _purge_lock_timeout() -> str:
    return f"{_purge_lock_seconds()}s"


def _purge_statement_timeout() -> str:
    return f"{2 * _purge_lock_seconds()}s"


def _lock_private_mark(conn: Connection, client_session_id: str) -> None:
    conn.execute(
        sa.text("select pg_advisory_xact_lock(:ns, hashtext(:s))"),
        {"ns": _PRIVATE_LOCK_NAMESPACE, "s": client_session_id},
    )


def _private_markers(conn: Connection, client_session_id: str) -> set[str]:
    return set(
        conn.execute(
            sa.text("select user_id from private_client_sessions where client_session_id = :s"),
            {"s": client_session_id},
        ).scalars()
    )


def _tool_identity(tool_name: str | None, content: str | None) -> str | None:
    keys = _TOOL_IDENTITY_KEYS.get(tool_name or "")
    if not keys or not content:
        return None
    try:
        value = json.loads(content)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    kept = {key: value[key] for key in keys if isinstance(value.get(key), str)}
    return json.dumps(kept) if kept else None


def _private_payload(kind: str, tool_name: str | None, content: str | None, attrs: Any) -> tuple[str | None, dict]:
    kept_attrs = {key: value for key, value in dict(attrs or {}).items() if key not in _CONTENT_ATTRS}
    if kind not in _PRIVATE_SCRUBBED_KINDS:
        return content, kept_attrs
    return (_tool_identity(tool_name, content) if kind == "tool_call" else None), kept_attrs


def _private_telemetry_row(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    content, attrs = _private_payload(row["kind"], row.get("tool_name"), row.get("content"), row.get("attrs"))
    return {**row, "content": content, "attrs": attrs}


def _private_event(event: SessionEvent) -> SessionEvent:
    content, attrs = _private_payload(event.kind, event.tool_name, event.content, event.attrs)
    return replace(event, content=content, attrs=attrs)


def _with_attrs(statement: sa.TextClause) -> sa.TextClause:
    return statement.bindparams(sa.bindparam("attrs", type_=JSONB))


_ROW_COLUMNS = ("part", "session_id", "event_key", "source", "received_at", *_EVENT_COLUMNS)
_INSERT_EVENT = _with_attrs(
    sa.text(
        f"insert into client_session_events ({', '.join(_ROW_COLUMNS)}) "
        f"values ({', '.join(f':{c}' for c in _ROW_COLUMNS)}) "
        "on conflict (part, session_id, event_key) do nothing"
    )
)
_EXISTING_EVENT_KEYS = sa.text(
    "select event_key from client_session_events "
    "where part = :part and session_id = :session_id and event_key = any(cast(:keys as text[]))"
)
_RECEPTION_SQL = (
    "with tokens as (select t.user_id, min(t.created_at) as token_minted_at from personal_access_tokens t "
    "where t.scopes = :scope and t.revoked_at is null and t.agent_id is null "
    "and (t.expires_at is null or t.expires_at > :now) group by t.user_id), "
    "received as (select s.owner_user_id as user_id, max(s.last_telemetry_at) as last_received_at "
    "from client_sessions s where s.owner_user_id is not null {sessions_of} group by s.owner_user_id), "
    "uploads as (select a.user_id, max(a.timestamp) as last_upload_at from audit_log a "
    "cross join lateral (select a.user_id || '/' || (a.params ->> 'filename') as session_file) n "
    "where a.action = 'session.upload' and a.timestamp >= :since {uploads_of} and coalesce(greatest("
    "(select f.ended_at from usage_session_summary f where f.session_file = n.session_file), "
    "(select c.last_event_at from client_sessions c where c.legacy_key = n.session_file)), a.timestamp) >= :since "
    "group by a.user_id) "
    "select u.id as user_id, u.email, u.name, k.token_minted_at, r.last_received_at, p.last_upload_at "
    "from users u left join tokens k on k.user_id = u.id left join received r on r.user_id = u.id "
    "left join uploads p on p.user_id = u.id where {people} order by u.email"
)
_RECEPTION_OF_HOLDERS = sa.text(
    _RECEPTION_SQL.format(
        sessions_of="and s.owner_user_id in (select user_id from tokens)",
        uploads_of="and a.user_id in (select user_id from tokens)",
        people="k.user_id is not null and u.active and u.kind = 'human'",
    )
)
_RECEPTION_OF_USERS = sa.text(
    _RECEPTION_SQL.format(
        sessions_of="and s.owner_user_id = any(cast(:ids as text[]))",
        uploads_of="and a.user_id = any(cast(:ids as text[]))",
        people="u.id = any(cast(:ids as text[]))",
    )
)
_ROW_TYPES = {
    "part": "date",
    "session_id": "text",
    "event_key": "text",
    "source": "text",
    "received_at": "timestamptz",
    "occurred_at": "timestamptz",
    "rank": "smallint",
    "seq": "bigint",
    "kind": "text",
    "model": "text",
    "input_tokens": "bigint",
    "output_tokens": "bigint",
    "cache_read_tokens": "bigint",
    "cache_write_tokens": "bigint",
    "agent": "text",
    "tool_name": "text",
    "ref": "text",
    "is_error": "boolean",
    "attrs": "jsonb",
    "content": "text",
}
_EVENT_RECORD = ", ".join(f"{c} {_ROW_TYPES[c]}" for c in _ROW_COLUMNS)
_SCRUB_EVENT = _with_attrs(
    sa.text(
        "update client_session_events set content = :content, attrs = :attrs, telemetry_row = :telemetry_row "
        "where part = :part and session_id = :session_id and event_key = :event_key"
    )
).bindparams(sa.bindparam("telemetry_row", type_=JSONB(none_as_null=True)))
_RESTORE_TELEMETRY_ROWS = sa.text(
    f"insert into client_session_events ({', '.join(_ROW_COLUMNS)}) "
    f"select {', '.join(_ROW_COLUMNS)} "
    "from jsonb_populate_recordset(null::client_session_events, cast(:rows as jsonb)) "
    "on conflict (part, session_id, event_key) do nothing"
)
_MERGE_ROWS = f"from jsonb_to_recordset(cast(:rows as jsonb)) as v({_EVENT_RECORD}) "
_MERGE_KEY = "e.part = cast(:part as date) and e.session_id = :session_id and e.event_key = v.event_key"
_REPLACE_EVENTS = sa.text(
    "update client_session_events e set "
    + ", ".join(f"{c} = v.{c}" for c in (*_EVENT_COLUMNS, "source", "received_at"))
    + ", telemetry_row = to_jsonb(e) - 'telemetry_row'"
    + f" {_MERGE_ROWS}where {_MERGE_KEY} and e.source = 'telemetry' returning e.event_key"
)
_KEPT_TELEMETRY = (
    "jsonb_set(to_jsonb(v) || jsonb_strip_nulls(coalesce(e.telemetry_row, '{}')), '{attrs}', "
    "v.attrs || coalesce(e.telemetry_row -> 'attrs', '{}'))"
)
_KEEPS_TELEMETRY = f"e.source = 'file' and {_KEPT_TELEMETRY} is distinct from e.telemetry_row"
_KEEP_TELEMETRY_ROW = sa.text(
    f"update client_session_events e set telemetry_row = {_KEPT_TELEMETRY} {_MERGE_ROWS}"
    f"where {_MERGE_KEY} and {_KEEPS_TELEMETRY}"
)
_MAIN_HASHED_USAGE = sa.text(
    "select event_key, input_tokens, cache_read_tokens, cache_write_tokens, occurred_at "
    "from client_session_events where part = :part and session_id = :session_id and source = 'telemetry' "
    "and kind = 'usage' and starts_with(event_key, 'u:h:') and (agent is null or agent = '')"
)
_KEYS_HOLDING_TELEMETRY = sa.text(
    _EXISTING_EVENT_KEYS.text + " and (source = 'telemetry' or telemetry_row is not null)"
)
_TAKE_TELEMETRY_ROWS = sa.text(
    "delete from client_session_events where part = :part and session_id = :session_id "
    "and source = 'telemetry' and event_key = any(cast(:keys as text[])) "
    "returning event_key, to_jsonb(client_session_events) - 'telemetry_row' as telemetry_row"
)
_KEPT_HASHED_KEYS = sa.text(
    "select telemetry_row ->> 'event_key' from client_session_events "
    "where part = :part and session_id = :session_id and source = 'file' "
    "and starts_with(telemetry_row ->> 'event_key', 'u:h:')"
)
_ATTACH_TELEMETRY_ROWS = sa.text(
    "update client_session_events e set telemetry_row = v.telemetry_row "
    "from jsonb_to_recordset(cast(:rows as jsonb)) as v(event_key text, telemetry_row jsonb) "
    f"where {_MERGE_KEY} and e.source = 'file' and e.telemetry_row is null"
)
_DELETE_FILE_ROWS = sa.text(
    "delete from client_session_events where part = :p and session_id = :sid and source = 'file' "
    "returning telemetry_row"
)
_FILL_EVENTS = sa.text(
    "update client_session_events e set "
    + ", ".join(f"{c} = coalesce(e.{c}, v.{c})" for c in _FILLABLE)
    + f", attrs = v.attrs || e.attrs {_MERGE_ROWS}where {_MERGE_KEY} and e.source <> :kept_source and ("
    + " or ".join(f"coalesce(e.{c}, v.{c}) is distinct from e.{c}" for c in _FILLABLE)
    + " or (v.attrs || e.attrs) is distinct from e.attrs) returning e.event_key"
)
_GROUP_UPSERT_EVENTS = sa.text(
    f"with v as materialized (select * from jsonb_to_recordset(cast(:rows as jsonb)) as x({_EVENT_RECORD})), "
    f"inserted as (insert into client_session_events ({', '.join(_ROW_COLUMNS)}) "
    f"select {', '.join(_ROW_COLUMNS)} from v order by session_id, event_key "
    "on conflict (part, session_id, event_key) do nothing returning session_id), "
    "filled as (update client_session_events e set "
    + ", ".join(f"{c} = coalesce(e.{c}, v.{c})" for c in _FILLABLE)
    + ", attrs = v.attrs || e.attrs from v where e.part = cast(:part as date) and e.session_id = v.session_id "
    "and e.event_key = v.event_key and e.source <> 'file' and ("
    + " or ".join(f"coalesce(e.{c}, v.{c}) is distinct from e.{c}" for c in _FILLABLE)
    + " or (v.attrs || e.attrs) is distinct from e.attrs) returning e.session_id), "
    f"kept as (update client_session_events e set telemetry_row = {_KEPT_TELEMETRY} from v "
    "where e.part = cast(:part as date) and e.session_id = v.session_id and e.event_key = v.event_key "
    f"and {_KEEPS_TELEMETRY}) "
    "select 'inserted', session_id from inserted union all select 'filled', session_id from filled"
)
_GROUP_ANCHOR = sa.text(
    "update client_session_events c set occurred_at = p.occurred_at "
    "from jsonb_to_recordset(cast(:items as jsonb)) as v(session_id text, refs text[]), client_session_events p "
    "where c.part = cast(:part as date) and p.part = cast(:part as date) and c.session_id = v.session_id "
    "and p.session_id = v.session_id and c.ref = p.ref and c.ref = any(v.refs) and p.ref = any(v.refs) "
    "and c.source = 'telemetry' and c.occurred_at <> p.occurred_at and ((c.kind = 'response' and p.kind = 'usage') "
    "or (c.kind = 'tool_result' and p.kind = 'tool_call')) returning c.session_id"
)
_GROUP_INSERT_SESSIONS = sa.text(
    "insert into client_sessions (id, client, client_session_id, part, owner_user_id, owner_source, "
    "identity_id, os_type, organization_id, first_received_at, last_received_at) "
    "select id, client, client_session_id, part, owner_user_id, owner_source, identity_id, os_type, "
    "organization_id, now, now "
    "from jsonb_to_recordset(cast(:rows as jsonb)) as x(id text, client text, client_session_id text, part date, "
    "owner_user_id text, owner_source text, identity_id text, os_type text, organization_id text, now timestamptz) "
    "order by client, client_session_id on conflict (client, client_session_id) do nothing "
    "returning client, client_session_id"
)
_GROUP_SESSIONS = (
    "select s.id, s.client, s.client_session_id, s.part, s.owner_user_id, s.owner_source, s.identity_id, s.folder "
    "from client_sessions s "
    "join unnest(cast(:clients as text[]), cast(:ids as text[])) as k(client, client_session_id) "
    "on s.client = k.client and s.client_session_id = k.client_session_id "
    "order by s.client, s.client_session_id"
)
_GROUP_UPDATE_SESSIONS = sa.text(
    "update client_sessions s set last_received_at = greatest(s.last_received_at, v.now), "
    "revision = s.revision + v.bump, events = s.events + v.delta, "
    "first_event_at = (select min(e.occurred_at) from client_session_events e "
    "where e.part = s.part and e.session_id = s.id), "
    "last_event_at = (select max(e.occurred_at) from client_session_events e "
    "where e.part = s.part and e.session_id = s.id), "
    "has_telemetry = true, last_telemetry_at = greatest(s.last_telemetry_at, v.now), "
    "owner_user_id = v.owner_user_id, owner_source = v.owner_source, identity_id = v.identity_id, "
    "os_type = coalesce(s.os_type, v.os_type), organization_id = coalesce(nullif(s.organization_id, ''), v.organization_id, s.organization_id), "
    "folder = v.folder, projection_full = s.projection_full or v.rebuild "
    "from jsonb_to_recordset(cast(:rows as jsonb)) as v(id text, now timestamptz, bump int, delta int, "
    "owner_user_id text, owner_source text, identity_id text, os_type text, organization_id text, "
    "folder text, rebuild boolean) "
    "where s.id = v.id"
)
_INSERT_BATCH = sa.text(
    "insert into telemetry_batches (received_on, received_at, signal, token_id, owner_user_id, body, session_refs) "
    "values (:day, :at, :signal, :token, :owner, :body, :refs)"
)


def _jsonb(rows: Sequence[Mapping[str, Any]]) -> str:
    def encode(value: Any) -> str:
        if isinstance(value, datetime | date):
            return value.isoformat()
        raise TypeError(f"{type(value).__name__} has no jsonb form")

    return json.dumps(list(rows), default=encode)


def _fold_event(rows: dict[str, dict[str, Any]], row: dict[str, Any]) -> None:
    prior = rows.get(row["event_key"])
    if prior is None:
        rows[row["event_key"]] = row
        return
    for column in _FILLABLE:
        if prior[column] is None:
            prior[column] = row[column]
    prior["attrs"] = {**row["attrs"], **prior["attrs"]}


def _batch_params(batch: Mapping[str, Any]) -> dict[str, Any]:
    at = _utc(batch["received_at"])
    return {
        "day": at.date(),
        "at": at,
        "signal": batch["signal"],
        "token": batch["token_id"],
        "owner": batch["owner_user_id"],
        "body": batch["body"],
        "refs": sorted(set(batch["session_refs"])),
    }


def _claim_outcome(
    entry: GroupEntry, marks: set[str], session: _GroupSession | None, row: Mapping[str, Any] | None
) -> GroupOutcome:
    if session is not None and not session.awaiting_creation:
        holder, session_id = session.owner.user_id, session.id
    elif session is None and row is not None:
        holder, session_id = row["owner_user_id"], row["id"]
    else:
        holder, session_id = None, None
    return GroupOutcome(session_id, bool(marks & ({entry.claimant, holder} - {None})), False)


def _event_row(event: SessionEvent, part: date, sid: str, source: str, now: datetime) -> dict[str, Any]:
    row: dict[str, Any] = {
        "part": part,
        "session_id": sid,
        "event_key": event.event_key,
        "source": source,
        "received_at": now,
    }
    row.update({c: getattr(event, c) for c in _EVENT_COLUMNS})
    row["attrs"] = dict(event.attrs)
    return row


def _usage_signature(usage: Mapping[str, Any]) -> tuple[int, int, int]:
    return (usage["input_tokens"] or 0, usage["cache_read_tokens"] or 0, usage["cache_write_tokens"] or 0)


def _replaced_hashed_usage(
    hashed: Sequence[Mapping[str, Any]], usage: Sequence[Mapping[str, Any]], latest: datetime | None
) -> dict[str, str]:
    pool: dict[tuple[int, int, int], list[Mapping[str, Any]]] = {}
    for row in hashed:
        pool.setdefault(_usage_signature(row), []).append(row)
    replaced: dict[str, str] = {}
    for event in sorted(usage, key=lambda e: e["occurred_at"]):
        timed = event["occurred_at"] > _UNTIMED
        anchor = event["occurred_at"] if timed else latest
        rows = [
            row
            for row in pool.get(_usage_signature(event), [])
            if anchor is None
            or (abs(row["occurred_at"] - anchor) if timed else row["occurred_at"] - anchor) <= _HASHED_MATCH_WINDOW
        ]
        if not rows:
            continue
        row = min(rows, key=lambda r: abs(r["occurred_at"] - anchor)) if anchor else rows[0]
        pool[_usage_signature(event)].remove(row)
        replaced[row["event_key"]] = event["event_key"]
    return replaced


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
        name = _partition_name(table, lower)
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
        drop_hashed_usage: bool = False,
        os_type: str | None = None,
        organization_id: str | None = None,
    ) -> list[AppendResult]:
        now = _utc(received_at)
        _validate(events, source, replace_source)
        if not events:
            return []
        self.ensure_month(now)
        with self._engine.begin() as conn:
            return self.append_in(
                conn,
                events,
                source=source,
                owner=owner,
                received_at=now,
                replace_source=replace_source,
                drop_hashed_usage=drop_hashed_usage,
                os_type=os_type,
                organization_id=organization_id,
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
        session_refs: Sequence[str],
    ) -> None:
        conn.execute(
            _INSERT_BATCH,
            _batch_params(
                {
                    "received_at": received_at,
                    "signal": signal,
                    "token_id": token_id,
                    "owner_user_id": owner_user_id,
                    "body": body,
                    "session_refs": session_refs,
                }
            ),
        )

    def insert_batches_in(self, conn: Connection, batches: Sequence[Mapping[str, Any]]) -> None:
        if batches:
            conn.execute(_INSERT_BATCH, [_batch_params(batch) for batch in batches])

    def lock_private_marks_in(self, conn: Connection, client_session_ids: Sequence[str]) -> PrivateMarksLock:
        ids = frozenset(client_session_ids)
        conn.execute(
            sa.text(
                "select pg_advisory_xact_lock(:ns, k) from "
                "(select distinct hashtext(s) as k from unnest(cast(:ids as text[])) as s) as keys order by k"
            ),
            {"ns": _PRIVATE_LOCK_NAMESPACE, "ids": sorted(ids)},
        )
        return PrivateMarksLock(ids)

    def user_by_email_in(self, conn: Connection, email: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "select * from users where lower(email) = lower(:email) order by created_at nulls last, id limit 1"
                ),
                {"email": email},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def user_by_id_in(self, conn: Connection, user_id: str) -> dict[str, Any] | None:
        row = conn.execute(sa.text("select * from users where id = :id"), {"id": user_id}).mappings().first()
        return dict(row) if row else None

    def session_row_id_in(self, conn: Connection, client: str, client_session_id: str) -> str | None:
        return conn.execute(
            sa.text("select id from client_sessions where client = :c and client_session_id = :s"),
            {"c": client, "s": client_session_id},
        ).scalar()

    def session_owner_in(self, conn: Connection, client: str, client_session_id: str) -> str | None:
        return conn.execute(
            sa.text("select owner_user_id from client_sessions where client = :c and client_session_id = :s"),
            {"c": client, "s": client_session_id},
        ).scalar()

    def is_private_to_any_in(
        self,
        conn: Connection,
        client: str,
        client_session_id: str,
        user_ids: Sequence[str | None],
    ) -> bool:
        _lock_private_mark(conn, client_session_id)
        markers = _private_markers(conn, client_session_id)
        if not markers:
            return False
        return bool(markers & ({*user_ids, self.session_owner_in(conn, client, client_session_id)} - {None}))

    def upsert_identity_in(
        self,
        conn: Connection,
        identity: Any,
        seen_at: datetime,
        later: Sequence[datetime] = (),
        hint: IdentityHint | None = None,
    ) -> tuple[str, str | None]:
        at = _utc(seen_at)
        hinted = dict.fromkeys(("hu", "ha", "hat"))
        if hint is not None:
            hinted = {
                "hu": hint.user_email,
                "ha": hint.agnes_user,
                "hat": _utc(hint.seen_at),
            }
        known = conn.execute(
            sa.text(
                "select id, user_id, last_seen_at, hint_user_email, hint_agnes_user, hint_seen_at "
                "from client_identities where kind = :kind and value = :value for key share"
            ),
            {"kind": identity.kind, "value": identity.value},
        ).first()
        if known is None:
            known = conn.execute(
                sa.text(
                    "insert into client_identities (id, kind, value, first_seen_at, last_seen_at, "
                    "hint_user_email, hint_agnes_user, hint_seen_at) values (:id, :kind, :value, :at, :at, :hu, :ha, :hat) "
                    "on conflict (kind, value) do update set "
                    "last_seen_at = greatest(client_identities.last_seen_at, excluded.last_seen_at), "
                    f"hint_user_email = {_NEWER_HINT}excluded.hint_user_email else client_identities.hint_user_email end, "
                    f"hint_agnes_user = {_NEWER_HINT}excluded.hint_agnes_user else client_identities.hint_agnes_user end, "
                    f"hint_seen_at = {_NEWER_HINT}excluded.hint_seen_at else client_identities.hint_seen_at end "
                    "returning id, user_id, last_seen_at"
                ),
                {"id": str(uuid.uuid4()), "kind": identity.kind, "value": identity.value, "at": at, **hinted},
            ).one()
            sightings = [_utc(when) for when in later]
            news = False
        else:
            sightings = [at, *(_utc(when) for when in later)]
            news = hint is not None and _hint_is_news(known, hint)
        seen = known.last_seen_at
        for when in sightings:
            if seen is None or seen < when - _IDENTITY_SEEN_REFRESH:
                seen = when if seen is None else max(seen, when)
        if seen != known.last_seen_at or news:
            hint_sets = ", hint_user_email = :hu, hint_agnes_user = :ha, hint_seen_at = :hat" if news else ""
            conn.execute(
                sa.text(
                    f"update client_identities set last_seen_at = greatest(last_seen_at, :at){hint_sets} "
                    "where id = (select id from client_identities where id = :id for no key update skip locked)"
                ),
                {"id": known.id, "at": seen, **hinted},
            )
        return known.id, known.user_id

    def append_in(
        self,
        conn: Connection,
        events: Sequence[SessionEvent],
        *,
        source: str,
        owner: Owner | None = None,
        received_at: datetime,
        replace_source: str | None = None,
        drop_hashed_usage: bool = False,
        os_type: str | None = None,
        folder: str | None = None,
        organization_id: str | None = None,
    ) -> list[AppendResult]:
        _validate(events, source, replace_source)
        now = _utc(received_at)
        groups: dict[tuple[str, str], list[SessionEvent]] = {}
        for event in events:
            groups.setdefault((event.client, event.client_session_id), []).append(event)
        self.lock_private_marks_in(conn, [key[1] for key in groups])
        return [
            self._append_session(
                conn,
                client,
                client_session_id,
                group,
                source,
                owner,
                now,
                replace_source,
                drop_hashed_usage,
                os_type,
                folder,
                organization_id,
            )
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
        drop_hashed_usage: bool = False,
        os_type: str | None = None,
        folder: str | None = None,
        organization_id: str | None = None,
    ) -> AppendResult:
        lower, _ = _month(now.date())
        _lock_private_mark(conn, client_session_id)
        markers = _private_markers(conn, client_session_id)
        created_row = conn.execute(
            sa.text(
                "insert into client_sessions (id, client, client_session_id, part, owner_user_id, owner_source, "
                "identity_id, os_type, organization_id, first_received_at, last_received_at) "
                "values (:id, :c, :s, :p, :u, :os, :i, :ot, :org, :now, :now) "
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
                "ot": os_type,
                "org": organization_id,
            },
        ).first()
        session = (
            conn.execute(
                sa.text(
                    "select id, part, owner_user_id, owner_source, identity_id, has_file from client_sessions "
                    "where client = :c and client_session_id = :s for update"
                ),
                {"c": client, "s": client_session_id},
            )
            .mappings()
            .one()
        )
        sid, part = session["id"], session["part"]
        current = Owner(session["owner_user_id"], session["owner_source"], session["identity_id"])
        resolved = _resolve_owner(
            client,
            client_session_id,
            current,
            owner,
            created=created_row is not None,
            identity_is_theirs=current.user_id is None
            and _identity_is_theirs(conn, current.identity_id, owner.user_id if owner else None),
        )
        private = resolved.user_id is not None and resolved.user_id in markers
        if private:
            events = [_private_event(event) for event in events]
        removed = 0
        if replace_source:
            removed = conn.execute(
                sa.text("delete from client_session_events where part = :p and session_id = :sid and source = :src"),
                {"p": part, "sid": sid, "src": replace_source},
            ).rowcount
        inserted = replaced = filled = 0
        rows: dict[str, dict[str, Any]] = {}
        for event in events:
            _fold_event(rows, _event_row(event, part, sid, source, now))
        taken: list[dict[str, Any]] = []
        if drop_hashed_usage:
            dropped, taken = self._take_replaced_hashed_usage(conn, part, sid, rows)
            removed += dropped + len(taken)
        existing = {
            key
            for (key,) in conn.execute(
                _EXISTING_EVENT_KEYS, {"part": part, "session_id": sid, "keys": list(rows)}
            ).all()
        }
        fresh = [row for key, row in rows.items() if key not in existing]
        if fresh:
            inserted = self._insert_events(conn, fresh)
        known = [row for key, row in rows.items() if key in existing]
        for start in range(0, len(known), _MERGE_CHUNK):
            chunk = {"part": part, "session_id": sid, "rows": _jsonb(known[start : start + _MERGE_CHUNK])}
            if source == "file":
                replaced += len(conn.execute(_REPLACE_EVENTS, chunk).all())
            kept_source = "file" if source == "telemetry" else "telemetry"
            filled += len(conn.execute(_FILL_EVENTS, {**chunk, "kept_source": kept_source}).all())
            if source == "telemetry" and session["has_file"]:
                conn.execute(_KEEP_TELEMETRY_ROW, chunk)
        if taken:
            conn.execute(_ATTACH_TELEMETRY_ROWS, {"part": part, "session_id": sid, "rows": _jsonb(taken)})
        refs = sorted({e.ref for e in events if e.ref})
        anchored = self._anchor(conn, part, sid, refs) if refs else 0
        changed = bool(inserted + replaced + filled + removed + anchored) or resolved != current
        rebuild = changed and (source == "file" or bool(replaced or removed) or resolved != current)
        revision = conn.execute(
            sa.text(
                "update client_sessions set last_received_at = greatest(last_received_at, :now), "
                "revision = revision + :bump, "
                "events = events + :delta, "
                "first_event_at = (select min(occurred_at) from client_session_events "
                "where part = :p and session_id = :sid), "
                "last_event_at = (select max(occurred_at) from client_session_events "
                "where part = :p and session_id = :sid), "
                "has_telemetry = has_telemetry or :tel, has_file = has_file or :file, "
                "last_telemetry_at = greatest(last_telemetry_at, cast(:tel_now as timestamptz)), "
                "owner_user_id = :u, owner_source = :os, identity_id = :i, os_type = coalesce(os_type, :ot), "
                "organization_id = coalesce(nullif(organization_id, ''), :org, organization_id), "
                "folder = case when :priv then null else coalesce(folder, :fd) end, "
                "projection_full = projection_full or :rebuild "
                "where id = :sid returning revision"
            ),
            {
                "now": now,
                "bump": 1 if changed else 0,
                "delta": inserted - removed,
                "rebuild": rebuild,
                "p": part,
                "sid": sid,
                "tel": source == "telemetry",
                "tel_now": now if source == "telemetry" else None,
                "file": source == "file",
                "u": resolved.user_id,
                "os": resolved.source,
                "i": resolved.identity_id,
                "ot": os_type,
                "org": organization_id,
                "fd": folder,
                "priv": private,
            },
        ).scalar_one()
        return AppendResult(
            session_id=sid,
            inserted=inserted,
            replaced=replaced,
            created=created_row is not None,
            changed=changed,
            revision=revision,
            private=private,
        )

    def _take_replaced_hashed_usage(
        self, conn: Connection, part: date, sid: str, rows: Mapping[str, Mapping[str, Any]]
    ) -> tuple[int, list[dict[str, Any]]]:
        usage = {key: row for key, row in rows.items() if row["kind"] == "usage" and not row["agent"]}
        if not usage:
            return 0, []
        where = {"part": part, "session_id": sid}
        hashed = [dict(row) for row in conn.execute(_MAIN_HASHED_USAGE, where).mappings()]
        if not hashed:
            return 0, []
        kept = set(conn.execute(_KEPT_HASHED_KEYS, where).scalars())
        duplicates = [row["event_key"] for row in hashed if row["event_key"] in kept]
        dropped = len(conn.execute(_TAKE_TELEMETRY_ROWS, {**where, "keys": duplicates}).all()) if duplicates else 0
        hashed = [row for row in hashed if row["event_key"] not in kept]
        if not hashed:
            return dropped, []
        held = set(conn.execute(_KEYS_HOLDING_TELEMETRY, {**where, "keys": list(usage)}).scalars())
        latest = max((row["occurred_at"] for row in rows.values() if row["occurred_at"] > _UNTIMED), default=None)
        replaced = _replaced_hashed_usage(hashed, [row for key, row in usage.items() if key not in held], latest)
        if not replaced:
            return dropped, []
        gone = conn.execute(_TAKE_TELEMETRY_ROWS, {**where, "keys": list(replaced)}).all()
        return dropped, [{"event_key": replaced[row.event_key], "telemetry_row": row.telemetry_row} for row in gone]

    def _insert_events(self, conn: Connection, rows: list[dict[str, Any]]) -> int:
        return conn.execute(_INSERT_EVENT, rows).rowcount

    def _anchor(self, conn: Connection, part: date, sid: str, refs: list[str]) -> int:
        return conn.execute(
            sa.text(
                "update client_session_events c set occurred_at = p.occurred_at "
                "from client_session_events p where c.part = :p and p.part = :p and c.session_id = :sid "
                "and p.session_id = :sid and c.ref = p.ref and c.ref = any(:refs) and p.ref = any(:refs) "
                "and c.source = 'telemetry' "
                "and c.occurred_at <> p.occurred_at and ((c.kind = 'response' and p.kind = 'usage') "
                "or (c.kind = 'tool_result' and p.kind = 'tool_call'))"
            ),
            {"p": part, "sid": sid, "refs": refs},
        ).rowcount

    def append_group_in(
        self, conn: Connection, marks: PrivateMarksLock, entries: Sequence[GroupEntry]
    ) -> tuple[list[GroupOutcome], list[str]]:
        keys = sorted({(entry.client, entry.client_session_id) for entry in entries})
        unlocked = {client_session_id for _, client_session_id in keys} - marks.client_session_ids
        if unlocked:
            raise ValueError(f"private marks of {sorted(unlocked)} are not locked in this transaction")
        markers = self._private_markers_of(conn, sorted({client_session_id for _, client_session_id in keys}))
        creators: dict[tuple[str, str], GroupEntry] = {}
        for entry in entries:
            if entry.events:
                creators.setdefault((entry.client, entry.client_session_id), entry)
        created = self._insert_group_sessions(conn, creators)
        sessions = {
            key: _GroupSession(
                id=row["id"],
                part=row["part"],
                owner=Owner(row["owner_user_id"], row["owner_source"], row["identity_id"]),
                folder=row["folder"],
                awaiting_creation=key in created,
            )
            for key, row in self._group_sessions(conn, sorted(creators), lock=True).items()
        }
        others = self._group_sessions(conn, [key for key in keys if key not in creators], lock=False)
        theirs: dict[tuple[str, str], bool] = {}
        outcomes = []
        for entry in entries:
            key = (entry.client, entry.client_session_id)
            marks = markers.get(entry.client_session_id, set())
            if entry.events:
                outcomes.append(self._append_group_entry(conn, entry, marks, sessions[key], theirs))
            else:
                outcomes.append(_claim_outcome(entry, marks, sessions.get(key), others.get(key)))
        active = sorted((session for session in sessions.values() if session.appended), key=lambda s: s.id)
        inserted, touched = self._upsert_group_events(conn, active)
        touched.update(self._anchor_group(conn, active))
        changed = [session.id for session in active if touched[session.id] or session.owner_changed]
        if active:
            conn.execute(
                _GROUP_UPDATE_SESSIONS,
                {
                    "rows": _jsonb(
                        [
                            {
                                "id": session.id,
                                "now": session.received_at,
                                "bump": 1 if session.id in changed else 0,
                                "delta": inserted[session.id],
                                "owner_user_id": session.owner.user_id,
                                "owner_source": session.owner.source,
                                "identity_id": session.owner.identity_id,
                                "os_type": session.os_type,
                                "organization_id": session.organization_id,
                                "folder": session.folder,
                                "rebuild": session.owner_changed,
                            }
                            for session in active
                        ]
                    )
                },
            )
        return outcomes, changed

    def _append_group_entry(
        self,
        conn: Connection,
        entry: GroupEntry,
        marks: set[str],
        session: _GroupSession,
        theirs: dict[tuple[str, str], bool],
    ) -> GroupOutcome:
        current = session.owner
        created = session.awaiting_creation
        session.awaiting_creation = False
        claimant = entry.owner.user_id if entry.owner else None
        identity_is_theirs = False
        if current.user_id is None and current.identity_id and claimant:
            pair = (current.identity_id, claimant)
            if pair not in theirs:
                theirs[pair] = _identity_is_theirs(conn, *pair)
            identity_is_theirs = theirs[pair]
        try:
            resolved = _resolve_owner(
                entry.client,
                entry.client_session_id,
                current,
                entry.owner,
                created=created,
                identity_is_theirs=identity_is_theirs,
            )
        except SessionOwnerConflict as conflict:
            involved = {conflict.current_user_id, conflict.new_user_id, current.user_id} - {None}
            return GroupOutcome(session.id, bool(marks & involved), True)
        private = resolved.user_id is not None and resolved.user_id in marks
        events = [_private_event(event) for event in entry.events] if private else list(entry.events)
        received_at = _utc(entry.received_at)
        session.owner_changed = session.owner_changed or resolved != current
        session.owner = resolved
        session.folder = None if private else (session.folder if session.folder is not None else entry.folder)
        session.os_type = session.os_type if session.os_type is not None else entry.os_type
        session.organization_id = merge_organization_id(session.organization_id, entry.organization_id)
        session.received_at = received_at if session.received_at is None else max(session.received_at, received_at)
        for event in events:
            _fold_event(session.rows, _event_row(event, session.part, session.id, "telemetry", received_at))
        session.refs.update(event.ref for event in events if event.ref)
        session.appended = True
        return GroupOutcome(session.id, private, False)

    def _private_markers_of(self, conn: Connection, client_session_ids: Sequence[str]) -> dict[str, set[str]]:
        markers: dict[str, set[str]] = {}
        for client_session_id, user_id in conn.execute(
            sa.text(
                "select client_session_id, user_id from private_client_sessions "
                "where client_session_id = any(cast(:ids as text[]))"
            ),
            {"ids": list(client_session_ids)},
        ).all():
            markers.setdefault(client_session_id, set()).add(user_id)
        return markers

    def _insert_group_sessions(
        self, conn: Connection, creators: Mapping[tuple[str, str], GroupEntry]
    ) -> set[tuple[str, str]]:
        if not creators:
            return set()
        rows = [
            {
                "id": str(uuid.uuid4()),
                "client": client,
                "client_session_id": client_session_id,
                "part": _month(_utc(entry.received_at).date())[0],
                "owner_user_id": entry.owner.user_id if entry.owner else None,
                "owner_source": entry.owner.source if entry.owner else None,
                "identity_id": entry.owner.identity_id if entry.owner else None,
                "os_type": entry.os_type,
                "organization_id": entry.organization_id,
                "now": _utc(entry.received_at),
            }
            for (client, client_session_id), entry in sorted(creators.items())
        ]
        return {
            (row.client, row.client_session_id)
            for row in conn.execute(_GROUP_INSERT_SESSIONS, {"rows": _jsonb(rows)}).all()
        }

    def _group_sessions(
        self, conn: Connection, keys: Sequence[tuple[str, str]], *, lock: bool
    ) -> dict[tuple[str, str], Mapping[str, Any]]:
        if not keys:
            return {}
        rows = (
            conn.execute(
                sa.text(_GROUP_SESSIONS + (" for update of s" if lock else "")),
                {"clients": [client for client, _ in keys], "ids": [sid for _, sid in keys]},
            )
            .mappings()
            .all()
        )
        return {(row["client"], row["client_session_id"]): row for row in rows}

    def _upsert_group_events(
        self, conn: Connection, sessions: Sequence[_GroupSession]
    ) -> tuple[Counter[str], Counter[str]]:
        inserted: Counter[str] = Counter()
        touched: Counter[str] = Counter()
        by_part: dict[date, list[dict[str, Any]]] = {}
        for session in sessions:
            by_part.setdefault(session.part, []).extend(session.rows.values())
        for part, rows in sorted(by_part.items()):
            for outcome, session_id in conn.execute(_GROUP_UPSERT_EVENTS, {"part": part, "rows": _jsonb(rows)}).all():
                touched[session_id] += 1
                if outcome == "inserted":
                    inserted[session_id] += 1
        return inserted, touched

    def _anchor_group(self, conn: Connection, sessions: Sequence[_GroupSession]) -> Counter[str]:
        anchored: Counter[str] = Counter()
        by_part: dict[date, list[dict[str, Any]]] = {}
        for session in sessions:
            if session.refs:
                by_part.setdefault(session.part, []).append({"session_id": session.id, "refs": sorted(session.refs)})
        for part, items in sorted(by_part.items()):
            for (session_id,) in conn.execute(_GROUP_ANCHOR, {"part": part, "items": _jsonb(items)}).all():
                anchored[session_id] += 1
        return anchored

    def get(self, session_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("select * from client_sessions where id = :id"), {"id": session_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def analysis_candidates(self, settled_before: datetime, *, ledger: str, version: int) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "select s.id, s.client, s.client_session_id, s.legacy_key, s.owner_user_id, s.owner_source, "
                        "s.revision, s.has_file, p.file_hash as analysed_as "
                        + _ANALYSIS_PENDING
                        + "order by greatest(s.last_received_at, coalesce(p.processed_at, s.last_received_at)), s.id"
                    ),
                    {"settled": settled_before, "ledger": ledger, "version": version},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def analysis_backlog(self, settled_before: datetime, *, ledger: str, version: int) -> dict[str, Any]:
        with self._engine.connect() as conn:
            count, oldest = conn.execute(
                sa.text("select count(*), min(s.last_received_at) " + _ANALYSIS_PENDING),
                {"settled": settled_before, "ledger": ledger, "version": version},
            ).one()
        return {"count": int(count), "oldest": oldest}

    def owners_by_client_session_id(self, client_session_ids: Sequence[str]) -> dict[str, set[str | None]]:
        ids = [i for i in dict.fromkeys(client_session_ids) if i]
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select client_session_id, owner_user_id from client_sessions "
                    "where client = any(:clients) and client_session_id = any(:ids)"
                ),
                {"clients": list(STORED_CLIENTS), "ids": ids},
            ).all()
        owners: dict[str, set[str | None]] = {}
        for client_session_id, owner in rows:
            owners.setdefault(client_session_id, set()).add(owner)
        return owners

    def private_session_of(self, user_id: str, client_session_ids: Sequence[str]) -> str | None:
        ids = [i for i in dict.fromkeys(client_session_ids) if i]
        if not ids:
            return None
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "select client_session_id from private_client_sessions "
                    "where user_id = :u and client_session_id = any(:ids) "
                    'order by client_session_id collate "C" limit 1'
                ),
                {"u": user_id, "ids": ids},
            ).scalar()

    def private_pairs(self, pairs: Sequence[tuple[str, str]]) -> set[tuple[str, str]]:
        wanted = {(user_id, session_id) for user_id, session_id in pairs if user_id and session_id}
        if not wanted:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select user_id, client_session_id from private_client_sessions "
                    "where user_id = any(:u) and client_session_id = any(:s)"
                ),
                {"u": sorted({u for u, _ in wanted}), "s": sorted({s for _, s in wanted})},
            ).all()
        return {(row.user_id, row.client_session_id) for row in rows} & wanted

    def private_sessions_revision(self) -> str:
        with self._engine.connect() as conn:
            return str(
                conn.execute(
                    sa.text(
                        "select md5(coalesce(string_agg(client_session_id || ':' || user_id, ',' "
                        "order by client_session_id, user_id), '')) from private_client_sessions"
                    )
                ).scalar_one()
            )

    @contextmanager
    def private_mark_held(self, client_session_id: str, user_id: str) -> Iterator[bool]:
        with self._engine.begin() as conn:
            _lock_private_mark(conn, client_session_id)
            yield user_id in _private_markers(conn, client_session_id)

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

    def events(self, session_id: str, *, since: datetime | None = None) -> list[dict]:
        with self._engine.connect() as conn:
            part = conn.execute(sa.text("select part from client_sessions where id = :id"), {"id": session_id}).scalar()
            if part is None:
                return []
            rows = (
                conn.execute(
                    sa.text(
                        f"select {', '.join(_ROW_COLUMNS)} from client_session_events "
                        "where part = :part and session_id = :id "
                        + ("and occurred_at >= :since " if since is not None else "")
                        + "order by occurred_at, rank, seq, event_key"
                    ),
                    {"part": part, "id": session_id, "since": since},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def find_by_legacy_key(self, legacy_key: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("select * from client_sessions where legacy_key = :k"), {"k": legacy_key})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def _legacy_key(self, session_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("select legacy_key from client_sessions where id = :id"), {"id": session_id}
            ).scalar()

    def adopt_legacy_key(self, session_id: str, legacy_key: str) -> str | None:
        with self._engine.begin() as conn:
            return self.adopt_legacy_key_in(conn, session_id, legacy_key)

    def adopt_legacy_key_in(self, conn: Connection, session_id: str, legacy_key: str) -> str | None:
        row = conn.execute(
            sa.text("select legacy_key from client_sessions where id = :id for update"), {"id": session_id}
        ).first()
        if row is None:
            return None
        held = row.legacy_key
        if held == legacy_key or (held is not None and not held.startswith(_PROJECTION_KEY_PREFIX)):
            return held
        taken = conn.execute(
            sa.text("select 1 from client_sessions where legacy_key = :k and id <> :id"),
            {"k": legacy_key, "id": session_id},
        ).first()
        if taken is not None:
            return None
        conn.execute(
            sa.text(
                "update client_sessions set legacy_key = :k, projected_revision = null, projection_full = true "
                "where id = :id"
            ),
            {"k": legacy_key, "id": session_id},
        )
        if held is not None:
            for table in _ADOPTION_CLEARED_TABLES:
                conn.execute(sa.text(f"delete from {quote_ident(table)} where session_file = :old"), {"old": held})
            delete_turns_in(conn, [held])
            conn.execute(
                sa.text(
                    "update session_annotations set session_file = :new where session_file = :old "
                    "and not exists (select 1 from session_annotations where session_file = :new)"
                ),
                {"new": legacy_key, "old": held},
            )
        return legacy_key

    def append_adopting_key(
        self,
        events: Sequence[SessionEvent],
        *,
        legacy_key: str,
        source: str,
        owner: Owner | None = None,
        received_at: datetime | None = None,
        replace_source: str | None = None,
        drop_hashed_usage: bool = False,
    ) -> AppendResult | None:
        now = _utc(received_at)
        _validate(events, source, replace_source)
        if not events:
            return None
        self.ensure_month(now)
        with self._engine.connect() as conn:
            transaction = conn.begin()
            try:
                results = self.append_in(
                    conn,
                    events,
                    source=source,
                    owner=owner,
                    received_at=now,
                    replace_source=replace_source,
                    drop_hashed_usage=drop_hashed_usage,
                )
                adopted = (
                    self.adopt_legacy_key_in(conn, results[0].session_id, legacy_key) if len(results) == 1 else None
                )
                if adopted != legacy_key:
                    transaction.rollback()
                    return None
                transaction.commit()
                return results[0]
            except BaseException:
                transaction.rollback()
                raise

    def reserve_legacy_key(self, session_id: str, preferred: str, fallback: str) -> str | None:
        for key in (preferred, fallback):
            try:
                with self._engine.begin() as conn:
                    conn.execute(
                        sa.text(
                            "update client_sessions set legacy_key = :k where id = :id and legacy_key is null "
                            "and not exists (select 1 from client_sessions o where o.legacy_key = :k)"
                        ),
                        {"k": key, "id": session_id},
                    )
            except sa.exc.IntegrityError:
                continue
            current = self._legacy_key(session_id)
            if current is not None:
                return current
        return self._legacy_key(session_id)

    def retract_files(self, legacy_keys: Sequence[str]) -> tuple[int, list[str]]:
        keys = [key for key in dict.fromkeys(legacy_keys) if key and not key.startswith(_PROJECTION_KEY_PREFIX)]
        if not keys:
            return 0, []
        survivors: list[str] = []
        with self._engine.begin() as conn:
            sessions = conn.execute(
                sa.text(
                    "select id, part, legacy_key from client_sessions "
                    "where legacy_key = any(:keys) and has_file for update"
                ),
                {"keys": keys},
            ).all()
            for row in sessions:
                gone = conn.execute(_DELETE_FILE_ROWS, {"p": row.part, "sid": row.id}).scalars()
                restored = [kept for kept in gone if kept is not None]
                if restored:
                    conn.execute(_RESTORE_TELEMETRY_ROWS, {"rows": _jsonb(restored)})
                remaining = conn.execute(
                    sa.text("select count(*) from client_session_events where part = :p and session_id = :sid"),
                    {"p": row.part, "sid": row.id},
                ).scalar_one()
                if not remaining:
                    conn.execute(sa.text("delete from client_sessions where id = :id"), {"id": row.id})
                    continue
                conn.execute(
                    sa.text(
                        "update client_sessions set has_file = false, has_telemetry = true, legacy_key = null, "
                        "projected_revision = null, revision = revision + 1, projection_full = true, events = :n, "
                        "first_event_at = (select min(occurred_at) from client_session_events "
                        "where part = :p and session_id = :sid), "
                        "last_event_at = (select max(occurred_at) from client_session_events "
                        "where part = :p and session_id = :sid) where id = :sid"
                    ),
                    {"n": remaining, "p": row.part, "sid": row.id},
                )
                survivors.append(row.id)
            _delete_projection(conn, [row.legacy_key for row in sessions])
        return len(sessions), survivors

    def mark_private(self, client_session_id: str, user_id: str, *, at: datetime | None = None) -> PrivateMark | None:
        with self._engine.begin() as conn:
            _lock_private_mark(conn, client_session_id)
            sessions = conn.execute(
                sa.text(
                    "select id, part, legacy_key, owner_user_id, first_received_at from client_sessions "
                    "where client_session_id = :s for update"
                ),
                {"s": client_session_id},
            ).all()
            if any(row.owner_user_id != user_id for row in sessions):
                return None
            conn.execute(
                sa.text(
                    "insert into private_client_sessions (client_session_id, user_id, marked_at) "
                    "values (:s, :u, :at) on conflict (client_session_id, user_id) do nothing"
                ),
                {"s": client_session_id, "u": user_id, "at": _utc(at)},
            )
            if not sessions:
                return PrivateMark(0, 0)
            stripped = 0
            scrubbed: list[str] = []
            for row in sessions:
                events = conn.execute(
                    sa.text(
                        "select event_key, kind, tool_name, content, attrs, telemetry_row from client_session_events "
                        "where part = :p and session_id = :sid and (content is not null "
                        "or jsonb_exists_any(attrs, :attrs) or telemetry_row is not null)"
                    ),
                    {"p": row.part, "sid": row.id, "attrs": list(_CONTENT_ATTRS)},
                ).all()
                for event in events:
                    content, attrs = _private_payload(event.kind, event.tool_name, event.content, event.attrs)
                    telemetry_row = _private_telemetry_row(event.telemetry_row)
                    if (content, attrs, telemetry_row) == (event.content, dict(event.attrs or {}), event.telemetry_row):
                        continue
                    conn.execute(
                        _SCRUB_EVENT,
                        {
                            "content": content,
                            "attrs": attrs,
                            "telemetry_row": telemetry_row,
                            "part": row.part,
                            "session_id": row.id,
                            "event_key": event.event_key,
                        },
                    )
                    stripped += 1
                    scrubbed.append(row.id)
                if row.legacy_key:
                    conn.execute(
                        sa.text("update usage_events set cwd = null where session_file = :k and cwd is not null"),
                        {"k": row.legacy_key},
                    )
            conn.execute(
                sa.text("update client_sessions set folder = null where id = any(:ids) and folder is not null"),
                {"ids": [row.id for row in sessions]},
            )
            if scrubbed:
                conn.execute(
                    sa.text("update client_sessions set projection_full = true where id = any(:ids)"),
                    {"ids": sorted(set(scrubbed))},
                )
            since = min(row.first_received_at for row in sessions).astimezone(UTC).date()
        keys = tuple(row.legacy_key for row in sessions if row.legacy_key)
        return PrivateMark(len(sessions), stripped, since, keys)

    def purge_private_batches(self, client_session_id: str, user_id: str, since: date) -> int | None:
        with self._engine.connect() as conn:
            released = False
            try:
                claimed = conn.execute(
                    sa.text("select pg_try_advisory_lock(:ns, 0)"), {"ns": _PRIVATE_BATCH_PURGE_LOCK_NAMESPACE}
                ).scalar()
                conn.commit()
                if not claimed:
                    released = True
                    return None
                try:
                    return self._purge_private_batches_holding_slot(conn, client_session_id, user_id, since)
                except sa.exc.DBAPIError as exc:
                    if not _lock_unavailable(exc):
                        raise
                    return None
                finally:
                    conn.rollback()
                    released = bool(
                        conn.execute(
                            sa.text("select pg_advisory_unlock(:ns, 0)"), {"ns": _PRIVATE_BATCH_PURGE_LOCK_NAMESPACE}
                        ).scalar()
                    )
                    conn.commit()
            finally:
                if not released:
                    conn.invalidate()

    def _purge_private_batches_holding_slot(
        self, conn: Connection, client_session_id: str, user_id: str, since: date
    ) -> int | None:
        timeout = _purge_lock_timeout()
        with conn.begin():
            conn.execute(sa.text(f"set local lock_timeout = '{timeout}'"))
            purged, watermark = conn.execute(
                sa.text(
                    "select (select batches_purged_at from private_client_sessions "
                    "where client_session_id = :s and user_id = :u), clock_timestamp()"
                ),
                {"s": client_session_id, "u": user_id},
            ).one()
        legacy_since = max(since, purged.astimezone(UTC).date()) if purged else since
        with conn.begin():
            conn.execute(sa.text(f"set local lock_timeout = '{timeout}'"))
            deleted = conn.execute(
                sa.text(
                    "delete from telemetry_batches where received_on >= :since "
                    "and (cast(:after as timestamptz) is null or received_at >= :after) and session_refs is null "
                    "and owner_user_id = :u and position(:needle in body) > 0"
                ),
                {"since": legacy_since, "after": purged, "u": user_id, "needle": client_session_id.encode()},
            ).rowcount
        with conn.begin():
            conn.execute(sa.text(f"set local lock_timeout = '{timeout}'"))
            refs = self._owned_session_row_ids(conn, client_session_id, user_id, lock=False)
            candidates = conn.execute(
                sa.text(
                    "select received_on, id from telemetry_batches where received_on >= :since "
                    "and session_refs && cast(:refs as varchar[])"
                ),
                {"since": since, "refs": refs},
            ).all()
        by_day: dict[date, list[int]] = {}
        for row in candidates:
            by_day.setdefault(row.received_on, []).append(row.id)
        chunks = [
            (day, ordered[start : start + _PURGE_DELETE_CHUNK])
            for day, ordered in ((day, sorted(ids)) for day, ids in sorted(by_day.items()))
            for start in range(0, len(ordered), _PURGE_DELETE_CHUNK)
        ]
        for day, ids in chunks:
            with conn.begin():
                conn.execute(sa.text(f"set local lock_timeout = '{timeout}'"))
                if self._owned_session_row_ids(conn, client_session_id, user_id, lock=True) != refs:
                    return None
                conn.execute(sa.text(f"set local statement_timeout = '{_purge_statement_timeout()}'"))
                deleted += conn.execute(
                    sa.text(
                        "delete from telemetry_batches where received_on = :day "
                        "and id = any(cast(:ids as bigint[])) and session_refs && cast(:refs as varchar[])"
                    ),
                    {"day": day, "ids": ids, "refs": refs},
                ).rowcount
        with conn.begin():
            conn.execute(sa.text(f"set local lock_timeout = '{timeout}'"))
            conn.execute(
                sa.text(
                    "update private_client_sessions set batches_purged_at = :watermark "
                    "where client_session_id = :s and user_id = :u"
                ),
                {"s": client_session_id, "u": user_id, "watermark": watermark},
            )
        return deleted

    def _owned_session_row_ids(self, conn: Connection, client_session_id: str, user_id: str, *, lock: bool) -> list:
        return list(
            conn.execute(
                sa.text(
                    "select id from client_sessions where client_session_id = :s and owner_user_id = :u "
                    "order by client" + (" for share nowait" if lock else "")
                ),
                {"s": client_session_id, "u": user_id},
            ).scalars()
        )

    def claim_projection_in(
        self, conn: Connection, session_id: str, revision: int, *, marks: tuple[datetime | None, bool] | None = None
    ) -> bool:
        current = conn.execute(
            sa.text(
                "select revision, projection_dirty_from, projection_full from client_sessions where id = :id for update"
            ),
            {"id": session_id},
        ).first()
        if current is None or current.revision != revision:
            return False
        return marks is None or (current.projection_dirty_from, current.projection_full) == marks

    def mark_projected_in(self, conn: Connection, session_id: str, revision: int, *, clean: bool = False) -> None:
        conn.execute(
            sa.text(
                "update client_sessions set projected_revision = :r"
                + (", projection_dirty_from = null, projection_full = false" if clean else "")
                + " where id = :id"
            ),
            {"r": revision, "id": session_id},
        )

    def projection_checkpoint(self, session_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("select * from client_session_projections where session_id = :id"), {"id": session_id}
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def save_projection_checkpoint_in(self, conn: Connection, session_id: str, checkpoint: Mapping[str, Any]) -> None:
        conn.execute(
            sa.text(
                "insert into client_session_projections (session_id, revision, checkpoint_at, session_file, "
                "owner_user_id, username, processor_version, lookup_fingerprint, state, updated_at) "
                "values (:id, :revision, :checkpoint_at, :session_file, :owner_user_id, :username, "
                ":processor_version, :lookup_fingerprint, cast(:state as jsonb), now()) "
                "on conflict (session_id) do update set revision = excluded.revision, "
                "checkpoint_at = excluded.checkpoint_at, session_file = excluded.session_file, "
                "owner_user_id = excluded.owner_user_id, username = excluded.username, "
                "processor_version = excluded.processor_version, lookup_fingerprint = excluded.lookup_fingerprint, "
                "state = excluded.state, updated_at = now()"
            ),
            {**checkpoint, "id": session_id},
        )

    def drop_projection_checkpoint_in(self, conn: Connection, session_id: str) -> None:
        conn.execute(sa.text("delete from client_session_projections where session_id = :id"), {"id": session_id})

    def has_events_before(self, session_id: str, part: date, event_keys: Iterable[str], before: datetime) -> bool:
        event_keys = sorted(set(event_keys))
        if not event_keys:
            return False
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "select 1 from client_session_events where part = :part and session_id = :id "
                        "and event_key = any(cast(:keys as text[])) and occurred_at < :before limit 1"
                    ),
                    {"part": part, "id": session_id, "keys": event_keys, "before": before},
                ).first()
                is not None
            )

    @contextmanager
    def exclusive_reprojection_start(self) -> Iterator[bool]:
        conn = self._engine.connect()
        try:
            acquired = bool(
                conn.execute(
                    sa.text("select pg_try_advisory_lock(hashtext(:name))"), {"name": _REPROJECTION_START_LOCK}
                ).scalar()
            )
            conn.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(
                        sa.text("select pg_advisory_unlock(hashtext(:name))"), {"name": _REPROJECTION_START_LOCK}
                    )
                    conn.commit()
        finally:
            conn.close()

    def forget_projections(self) -> list[str]:
        with self._engine.begin() as conn:
            return list(
                conn.execute(
                    sa.text("update client_sessions set projected_revision = null, projection_full = true returning id")
                ).scalars()
            )

    def owners_by_legacy_key(self, legacy_keys: Sequence[str]) -> dict[str, dict]:
        keys = [key for key in dict.fromkeys(legacy_keys) if key]
        if not keys:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "select s.legacy_key, s.client, s.owner_user_id, s.owner_source, s.os_type, s.identity_id, "
                        "i.kind as identity_kind from client_sessions s "
                        "left join client_identities i on i.id = s.identity_id where s.legacy_key = any(:keys)"
                    ),
                    {"keys": keys},
                )
                .mappings()
                .all()
            )
        return {row["legacy_key"]: dict(row) for row in rows}

    def last_telemetry_by_owner(self, user_ids: Sequence[str]) -> dict[str, datetime]:
        ids = [user_id for user_id in dict.fromkeys(user_ids) if user_id]
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select owner_user_id, max(last_telemetry_at) from client_sessions "
                    "where owner_user_id = any(:ids) and last_telemetry_at is not null group by owner_user_id"
                ),
                {"ids": ids},
            ).all()
        return {row[0]: row[1] for row in rows}

    def telemetry_reception(
        self,
        *,
        since: datetime,
        now: datetime,
        telemetry_scope: str,
        user_ids: Sequence[str] | None = None,
    ) -> list[dict]:
        params: dict[str, Any] = {
            "since": since,
            "now": now,
            "scope": telemetry_scope,
        }
        statement = _RECEPTION_OF_HOLDERS
        if user_ids is not None:
            params["ids"] = [user_id for user_id in dict.fromkeys(user_ids) if user_id]
            if not params["ids"]:
                return []
            statement = _RECEPTION_OF_USERS
        with self._engine.connect() as conn:
            rows = conn.execute(statement, params).mappings().all()
        return [dict(row) for row in rows]

    def search_content(self, legacy_keys: Sequence[str], term: str) -> dict[str, tuple[str, str]]:
        keys = [key for key in dict.fromkeys(legacy_keys) if key]
        if not keys or not term:
            return {}
        pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select distinct on (s.legacy_key) s.legacy_key, e.kind, "
                    "case when e.content ilike :pattern escape '\\' then e.content "
                    "else e.attrs->>'command' end as content from client_sessions s "
                    "join client_session_events e on e.part = s.part and e.session_id = s.id "
                    "where s.legacy_key = any(:keys) and (e.content ilike :pattern escape '\\' "
                    "or e.attrs->>'command' ilike :pattern escape '\\') "
                    "order by s.legacy_key, e.occurred_at, e.rank, e.seq, e.event_key"
                ),
                {"keys": keys, "pattern": pattern},
            ).all()
        return {row.legacy_key: (row.kind, row.content) for row in rows}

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
            duplicates = conn.execute(sa.text(_DUPLICATE_SUMMARIES_SQL)).scalar_one()
        return {
            "last_received_at": row["last_received_at"],
            "sessions": {"total": row["total"], "last_24h": row["last_24h"]},
            "batches_last_24h": batches,
            "unassigned_sessions": row["unassigned"],
            "claimed_sessions": row["claimed"],
            "identities": {"total": identities["total"], "unassigned": identities["unassigned"]},
            "duplicate_summaries": duplicates,
        }

    def projection_backlog(self) -> dict:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "select count(*) as sessions, min(last_received_at) as oldest_received_at "
                        f"from client_sessions where {_BEHIND}"
                    )
                )
                .mappings()
                .one()
            )
        return {"sessions": row["sessions"], "oldest_received_at": row["oldest_received_at"]}

    def sessions_behind_after(self, after: str, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(f"select id from client_sessions where id > :after and {_BEHIND} order by id limit :limit"),
                    {"after": after, "limit": limit},
                ).scalars()
            )

    def count_sessions_behind_after(self, after: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(f"select count(*) from client_sessions where id > :after and {_BEHIND}"),
                    {"after": after},
                ).scalar_one()
            )

    def senders(self, since: datetime, until: datetime) -> dict:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "select count(*) filter (where last_sent >= :since and last_sent < :until) as sent, "
                        "count(*) filter (where first_seen >= :since and first_seen < :until) as new_senders "
                        "from (select owner_user_id, max(last_telemetry_at) as last_sent, "
                        "min(first_received_at) filter (where has_telemetry) as first_seen "
                        "from client_sessions where owner_user_id is not null group by owner_user_id) owners"
                    ),
                    {"since": since, "until": until},
                )
                .mappings()
                .one()
            )
        return {"sent": row["sent"], "new_senders": row["new_senders"]}

    def sessions_without_account(self, since: datetime, until: datetime, limit: int) -> dict:
        window = "last_received_at >= :since and last_received_at < :until"
        with self._engine.connect() as conn:
            counts = (
                conn.execute(
                    sa.text(
                        f"select count(*) filter (where {window}) as in_period, count(*) as total, "
                        f"count(*) filter (where {window} and identity_id is null) as in_period_no_identity "
                        "from client_sessions where owner_user_id is null"
                    ),
                    {"since": since, "until": until},
                )
                .mappings()
                .one()
            )
            identities = (
                conn.execute(
                    sa.text(
                        "select i.id, i.kind, i.value, i.last_seen_at, i.hint_user_email, i.hint_agnes_user, "
                        "count(*) as sessions "
                        "from client_identities i join client_sessions s on s.identity_id = i.id "
                        "where i.user_id is null and s.owner_user_id is null "
                        "and s.last_received_at >= :since and s.last_received_at < :until "
                        "group by i.id order by sessions desc, i.last_seen_at desc "
                        "limit :limit"
                    ),
                    {"since": since, "until": until, "limit": limit},
                )
                .mappings()
                .all()
            )
        return {
            "sessions_in_period": counts["in_period"],
            "sessions_total": counts["total"],
            "sessions_in_period_without_identity": counts["in_period_no_identity"],
            "identities": [dict(row) for row in identities],
        }

    def hint_accounts(self, emails: list[str], *, named: bool) -> list[dict]:
        if not emails and not named:
            return []
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "select id, email, name from users where active and kind = 'human' "
                        "and (lower(email) = any(cast(:emails as varchar[])) or (:named and name is not null))"
                    ),
                    {"emails": emails, "named": named},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def identities_to_announce(self, since: datetime, threshold: int, *, hints: bool) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "select i.id from client_identities i join (select identity_id, count(*) as sessions "
                        "from client_sessions where owner_user_id is null and last_received_at >= :since "
                        "and identity_id is not null group by identity_id) s on s.identity_id = i.id "
                        "where i.user_id is null and i.admin_notified_at is null and (s.sessions >= :threshold "
                        "or (:hints and (i.hint_user_email is not null or i.hint_agnes_user is not null))) "
                        "order by i.id"
                    ),
                    {"since": since, "threshold": threshold, "hints": hints},
                ).scalars()
            )

    def announced_identities_waiting(self, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "select count(*) from client_identities i where i.user_id is null "
                        "and i.admin_notified_at is not null and exists (select 1 from client_sessions s "
                        "where s.identity_id = i.id and s.owner_user_id is null and s.last_received_at >= :since)"
                    ),
                    {"since": since},
                ).scalar_one()
            )

    def mark_identities_announced(self, identity_ids: list[str]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "update client_identities set admin_notified_at = now() "
                    "where id = any(cast(:ids as varchar[])) and admin_notified_at is null"
                ),
                {"ids": identity_ids},
            )

    def list_identities(
        self,
        *,
        unassigned_only: bool,
        unassigned_sessions_only: bool = False,
        limit: int,
        after: tuple | None = None,
        paged: bool = False,
    ) -> tuple[list[dict], int | None]:
        params: dict[str, Any] = {"all": not unassigned_only, "limit": limit}
        scope = "where (:all or i.user_id is null)"
        sessions = "(select count(*) from client_sessions s where s.identity_id = i.id) as sessions"
        if not paged:
            with self._engine.connect() as conn:
                rows = (
                    conn.execute(
                        sa.text(
                            f"select i.*, {sessions} from client_identities i {scope} "
                            "order by i.last_seen_at desc, i.id limit :limit"
                        ),
                        params,
                    )
                    .mappings()
                    .all()
                )
            return [dict(r) for r in rows], None
        later = "i.last_seen_at < :ts or (i.last_seen_at = :ts and i.id > :id)"
        if unassigned_sessions_only:
            join, order = "join", "w.n desc, i.last_seen_at desc, i.id"
            keyset = f"w.n < :n or (w.n = :n and ({later}))"
            keys: tuple[str, ...] = ("n", "ts", "id")
        else:
            join, order, keyset, keys = "left join", "i.last_seen_at desc, i.id", later, ("ts", "id")
        page_filter = ""
        if after:
            params.update(zip(keys, after, strict=True))
            page_filter = f" and ({keyset})"
        source = f"from client_identities i {join} ({_UNASSIGNED_SESSIONS}) w on w.identity_id = i.id {scope}"
        with self._engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"select i.*, {sessions}, coalesce(w.n, 0) as unassigned_sessions "
                        f"{source}{page_filter} order by {order} limit :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            counted = source if unassigned_sessions_only else f"from client_identities i {scope}"
            total = conn.execute(sa.text(f"select count(*) {counted}"), {"all": not unassigned_only}).scalar_one()
        return [dict(r) for r in rows], int(total)

    def get_identity(self, identity_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "select i.*, c.sessions, c.unassigned_sessions from client_identities i, "
                        "(select count(*) as sessions, count(*) filter (where owner_user_id is null) "
                        "as unassigned_sessions from client_sessions where identity_id = :id) c where i.id = :id"
                    ),
                    {"id": identity_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def identity_batches(self, identity_id: str, *, since: date, limit: int) -> tuple[set[str], list[dict]]:
        with self._engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            refs = list(
                conn.execute(
                    sa.text(
                        "select id from client_sessions where identity_id = :id "
                        "order by last_received_at desc, id limit :sessions"
                    ),
                    {"id": identity_id, "sessions": _CLAIM_SESSIONS},
                ).scalars()
            )
            if not refs:
                return set(), []
            rows: list[dict] = []
            day = datetime.now(UTC).date()
            days = "received_on >= :day"
            while day >= since and len(rows) < limit:
                rows.extend(
                    dict(row)
                    for row in conn.execute(
                        sa.text(
                            f"select received_at, signal, body, session_refs from telemetry_batches where {days} "
                            "and session_refs && cast(:refs as varchar[]) order by received_at desc, id desc "
                            "limit :limit"
                        ),
                        {"day": day, "refs": refs, "limit": limit - len(rows)},
                    ).mappings()
                )
                day -= timedelta(days=1)
                days = "received_on = :day"
            if not rows:
                return set(), []
            in_batches = sorted({ref for row in rows for ref in row.pop("session_refs") or ()})
            session_ids = set(
                conn.execute(
                    sa.text(
                        "select client_session_id from client_sessions where identity_id = :id "
                        "and id = any(cast(:refs as varchar[]))"
                    ),
                    {"id": identity_id, "refs": in_batches},
                ).scalars()
            )
        return session_ids, rows

    def assign_identity(self, identity_id: str, user_id: str, by_user_id: str) -> int | None:
        moved = self.assign_identity_sessions(identity_id, user_id, by_user_id)
        return None if moved is None else len(moved)

    def assign_identity_sessions(self, identity_id: str, user_id: str, by_user_id: str) -> list[str] | None:
        with self._engine.begin() as conn:
            _lock_identities(conn, [identity_id])
            found = conn.execute(
                sa.text(
                    "update client_identities set user_id = :u, assigned_by = :by, assigned_at = now() "
                    "where id = :id returning id"
                ),
                {"u": user_id, "by": by_user_id, "id": identity_id},
            ).first()
            if found is None:
                return None
            return list(
                conn.execute(
                    sa.text(
                        "update client_sessions set owner_user_id = :u, owner_source = 'admin', "
                        "revision = revision + 1, projection_full = true, "
                        "folder = case when exists (select 1 from private_client_sessions p "
                        "where p.client_session_id = client_sessions.client_session_id and p.user_id = :u) "
                        "then null else folder end "
                        "where identity_id = :id and (owner_source is null or owner_source = 'admin') "
                        "and owner_user_id is distinct from :u returning id"
                    ),
                    {"u": user_id, "id": identity_id},
                ).scalars()
            )

    def unassign_identity(self, identity_id: str) -> bool:
        return self.unassign_identity_sessions(identity_id) is not None

    def unassign_identity_sessions(self, identity_id: str) -> list[str] | None:
        with self._engine.begin() as conn:
            _lock_identities(conn, [identity_id])
            found = conn.execute(
                sa.text(
                    "update client_identities set user_id = null, assigned_by = null, assigned_at = null, "
                    "admin_notified_at = null where id = :id returning id"
                ),
                {"id": identity_id},
            ).first()
            if found is None:
                return None
            return list(
                conn.execute(
                    sa.text(
                        "update client_sessions set owner_user_id = null, owner_source = null, "
                        "revision = revision + 1, projection_full = true "
                        "where identity_id = :id and owner_source = 'admin' returning id"
                    ),
                    {"id": identity_id},
                ).scalars()
            )

    def purge_owner(self, user_id: str, email: str | None = None, *, removed: list[str] | None = None) -> int:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "select id from client_identities where user_id = :u "
                    "or (kind = 'email' and value = lower(:e)) order by kind, value, id for update"
                ),
                {"u": user_id, "e": (email or "").strip()},
            )
            conn.execute(
                sa.text(
                    "update client_identities set user_id = null, assigned_by = null, assigned_at = null "
                    "where user_id = :u"
                ),
                {"u": user_id},
            )
            conn.execute(
                sa.text("update client_identities set assigned_by = null where assigned_by = :u"), {"u": user_id}
            )
            if email:
                hinted = (
                    conn.execute(
                        sa.text(
                            "update client_identities set hint_user_email = null, hint_agnes_user = null, "
                            "hint_seen_at = null where hint_user_email = lower(:e) or hint_agnes_user = lower(:e) "
                            "returning id"
                        ),
                        {"e": email.strip()},
                    )
                    .scalars()
                    .all()
                )
                if hinted:
                    conn.execute(
                        sa.text(
                            "delete from telemetry_batches where owner_user_id is null and session_refs && "
                            "array(select id::varchar from client_sessions where identity_id = any(:ids))"
                        ),
                        {"ids": hinted},
                    )
            personal = _email_identities(conn, email) if email else []
            if personal:
                conn.execute(
                    sa.text("update client_sessions set identity_id = null where identity_id = any(:ids)"),
                    {"ids": personal},
                )
            sessions = conn.execute(
                sa.text(
                    "delete from client_sessions where owner_user_id = :u "
                    "returning id, part, legacy_key, client_session_id"
                ),
                {"u": user_id},
            ).all()
            _delete_session_events(conn, [(row.id, row.part) for row in sessions])
            _delete_projection(conn, [row.legacy_key for row in sessions])
            if personal:
                conn.execute(sa.text("delete from client_identities where id = any(:ids)"), {"ids": personal})
            conn.execute(sa.text("delete from telemetry_batches where owner_user_id = :u"), {"u": user_id})
            conn.execute(sa.text("delete from otlp_inbox where user_id = :u"), {"u": user_id})
            conn.execute(sa.text("delete from private_client_sessions where user_id = :u"), {"u": user_id})
        if removed is not None:
            removed.extend(row.client_session_id for row in sessions)
        return len(sessions)

    def prune_sessions(
        self, retention_days: int, *, now: datetime | None = None, removed: list[str] | None = None
    ) -> int:
        if retention_days <= 0:
            return 0
        cutoff = _utc(now) - timedelta(days=retention_days)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "update client_identities set hint_user_email = null, hint_agnes_user = null, "
                    "hint_seen_at = null where hint_seen_at < :cutoff"
                ),
                {"cutoff": cutoff},
            )
        with self._engine.connect() as conn:
            months = conn.execute(
                sa.text("select distinct part from client_sessions where last_received_at < :cutoff order by part"),
                {"cutoff": cutoff},
            ).scalars()
            parts = list(months)
        pruned: list[str] = []
        for part in parts:
            pruned.extend(self._prune_month(part, cutoff))
        self._drop_months_ended_before(cutoff.date())
        if removed is not None:
            removed.extend(pruned)
        return len(pruned)

    def drop_batches_before(self, day: date) -> int:
        return sum(
            self._drop_partition("telemetry_batches", lower, None)
            for lower in self._partitions("telemetry_batches")
            if lower < day
        )

    def _prune_month(self, part: date, cutoff: datetime) -> list[str]:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text(
                    "delete from client_sessions where part = :p and last_received_at < :cutoff "
                    "returning id, legacy_key, has_file, client_session_id"
                ),
                {"p": part, "cutoff": cutoff},
            ).all()
            ids = [row.id for row in deleted]
            _delete_projection(
                conn,
                [row.legacy_key for row in deleted],
                keep_annotations_of=[row.legacy_key for row in deleted if row.has_file and row.legacy_key],
            )
            remaining = conn.execute(
                sa.text("select exists (select 1 from client_sessions where part = :p)"), {"p": part}
            ).scalar_one()
            if remaining or _month(part)[1] > cutoff.date():
                _delete_session_events(conn, [(sid, part) for sid in ids])
        return [row.client_session_id for row in deleted]

    def _drop_months_ended_before(self, day: date) -> None:
        for lower in self._partitions("client_session_events"):
            if _month(lower)[1] <= day:
                self._drop_partition("client_session_events", lower, "client_sessions")

    def _partitions(self, table: str) -> list[date]:
        with self._engine.connect() as conn:
            names = conn.execute(
                sa.text(
                    "select c.relname from pg_inherits i join pg_class c on c.oid = i.inhrelid "
                    "where i.inhparent = to_regclass(:t)"
                ),
                {"t": table},
            ).scalars()
            return sorted(lower for lower in (_partition_lower(table, name) for name in names) if lower)

    def _drop_partition(self, table: str, lower: date, owner_table: str | None) -> int:
        name = _partition_name(table, lower)
        try:
            with self._engine.begin() as conn:
                conn.execute(sa.text(f"set local lock_timeout = '{_DROP_LOCK_TIMEOUT}'"))
                conn.execute(sa.text("select pg_advisory_xact_lock(hashtext(:n))"), {"n": name})
                if (
                    owner_table
                    and conn.execute(
                        sa.text(f"select exists (select 1 from {quote_ident(owner_table)} where part = :p)"),
                        {"p": lower},
                    ).scalar_one()
                ):
                    return 0
                conn.execute(sa.text(f"drop table if exists {quote_ident(name)}"))
        except sa.exc.DBAPIError as exc:
            if not _lock_unavailable(exc):
                raise
            logger.warning("session telemetry retention: %s is busy, dropping it on the next run", name)
            return 0
        return 1
