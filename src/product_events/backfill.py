from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.agent_runs import TERMINAL_STATUSES
from src.audit_events import names_owner_only_tool
from src.observability.llm_context import OWNER_ONLY_PURPOSES
from src.product_events.emit import STUB_ID_PREFIX, person_id_for, record
from src.product_events.schema import client_kind_for_surface
from src.service_accounts import HUMAN_KIND

Event = dict[str, Any]
Builder = Callable[[Connection, datetime, datetime], Iterator[Event]]

MCP_TOOL_CALL_ACTION = "mcp.tool_call"

READ_BUCKET_SECONDS = 900

DEFAULT_SESSION_CLIENT = "claude_code"

_USERS_BY_EMAIL = (
    "(SELECT DISTINCT ON (lower(email)) lower(email) AS email_lc, kind FROM users ORDER BY lower(email), id)"
)

_RUN_CLIENT_KINDS = {
    "api": "api",
    "schedule": "scheduler",
    "webhook": "webhook",
    "delegation": "agent",
    "manual": "web",
}

_RUN_ACTOR_KINDS = {"schedule": "schedule", "delegation": "agent"}


class BackfillRefused(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _within(moment: datetime | None, start: datetime, end: datetime) -> bool:
    return moment is not None and start <= moment < end


def _elapsed_ms(begin: datetime | None, finish: datetime | None) -> int | None:
    if begin is None or finish is None:
        return None
    return max(0, int((finish - begin).total_seconds() * 1000))


def _attrs(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _rows(conn: Connection, sql: str, **params: Any) -> Iterator[Mapping[str, Any]]:
    result = conn.execution_options(stream_results=True).execute(sa.text(sql), params)
    yield from result.mappings().yield_per(500)


def _person(email: str | None, kind: str | None) -> Event:
    if email and "@" in email and kind in (None, HUMAN_KIND):
        return {"actor": email}
    return {"actor": None, "actor_kind": "system"}


def _agent(agent_id: str, slug: str | None) -> Event:
    return {"actor": None, "actor_kind": "agent", "agent_slug": slug or agent_id}


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def users_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT id, email, created_at, setup_token_created, deactivated_at, deactivated_by
        FROM users
        WHERE kind = :human AND NOT (starts_with(id, :stub) AND NOT active)
          AND ((created_at >= :start AND created_at < :end)
            OR (setup_token_created >= :start AND setup_token_created < :end)
            OR (deactivated_at >= :start AND deactivated_at < :end))
        ORDER BY created_at, id
        """,
        human=HUMAN_KIND,
        stub=STUB_ID_PREFIX,
        start=start,
        end=end,
    )
    for row in rows:
        subject: Event = {
            "object_id": person_id_for(row["email"]),
            "client_kind": "web",
            "source_ref": ("user", row["id"]),
            **_person(row["email"], HUMAN_KIND),
        }
        if _within(row["created_at"], start, end):
            yield {"event": "user.created", "occurred_at": row["created_at"], **subject}
        if _within(row["setup_token_created"], start, end):
            yield {"event": "user.invited", "occurred_at": row["setup_token_created"], **subject}
        if _within(row["deactivated_at"], start, end):
            yield {
                "event": "user.deactivated",
                "occurred_at": row["deactivated_at"],
                "attrs": {"by_admin": row["deactivated_by"] is not None},
                **subject,
            }


def account_activated_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    from app.auth.login_audit import ACCOUNT_ACTIVATED

    rows = _rows(
        conn,
        """
        SELECT a.timestamp, a.user_id, a.client_kind, u.email
        FROM audit_log a JOIN users u ON u.id = a.user_id
        WHERE a.action = :action AND u.kind = :human AND NOT (starts_with(u.id, :stub) AND NOT u.active)
          AND a.timestamp >= :start AND a.timestamp < :end
        ORDER BY a.timestamp, a.id
        """,
        action=ACCOUNT_ACTIVATED,
        human=HUMAN_KIND,
        stub=STUB_ID_PREFIX,
        start=start,
        end=end,
    )
    for row in rows:
        yield {
            "event": "user.activated",
            "occurred_at": row["timestamp"],
            "object_id": person_id_for(row["email"]),
            "client_kind": row["client_kind"] or "web",
            "source_ref": ("user", row["user_id"]),
            **_person(row["email"], HUMAN_KIND),
        }


def _chat_messages(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        f"""
        SELECT m.id, m.session_id, m.turn_id, m.created_at, length(m.content) AS chars, s.surface,
               coalesce(nullif(m.sender_email, ''), s.user_email) AS email, u.kind
        FROM chat_messages m
        JOIN chat_sessions s ON s.id = m.session_id
        LEFT JOIN {_USERS_BY_EMAIL} u ON u.email_lc = lower(coalesce(nullif(m.sender_email, ''), s.user_email))
        WHERE m.role = 'user' AND m.created_at >= :start AND m.created_at < :end
          AND m.copied_from_message_id IS NULL
        ORDER BY m.created_at, m.id
        """,
        start=start,
        end=end,
    )
    for row in rows:
        yield {
            "event": "chat.message_sent",
            "occurred_at": row["created_at"],
            "object_id": row["session_id"],
            "client_kind": client_kind_for_surface(row["surface"]),
            "source_ref": ("chat_message", row["id"]),
            "attrs": _attrs(chat_surface=row["surface"], chars=row["chars"], turn_id=row["turn_id"]),
            **_person(row["email"], row["kind"]),
        }


_TURNS_IN_HISTORY = """
    SELECT DISTINCT session_id, turn_id FROM chat_messages
    WHERE turn_id IS NOT NULL AND copied_from_message_id IS NULL AND created_at >= :start AND created_at < :end
"""

_TURNS_WITHOUT_ANSWER_EVENT = """
    SELECT DISTINCT e.object_id AS session_id, e.attrs->>'turn_id' AS turn_id
    FROM product_events e
    WHERE e.event = 'chat.message_sent' AND e.attrs->>'turn_id' IS NOT NULL
      AND e.occurred_at >= :start AND e.occurred_at < :end
      AND NOT EXISTS (
          SELECT 1 FROM product_events a
          WHERE a.event = 'chat.answer_ended' AND a.occurred_at >= :start
            AND a.object_id = e.object_id AND a.attrs->>'turn_id' = e.attrs->>'turn_id')
"""

_OWNER_ONLY_PURPOSES = ", ".join(f"'{purpose}'" for purpose in sorted(OWNER_ONLY_PURPOSES))

_ANSWERED_IN_WINDOW = "AND coalesce(t.answered_at, t.asked_at) >= :start AND coalesce(t.answered_at, t.asked_at) < :end"


def chat_answers(conn: Connection, start: datetime, end: datetime, *, only_unrecorded: bool = False) -> Iterator[Event]:
    rows = _rows(
        conn,
        f"""
        WITH touched AS (
            {_TURNS_WITHOUT_ANSWER_EVENT if only_unrecorded else _TURNS_IN_HISTORY}
        ), turn AS (
            SELECT t.session_id, t.turn_id,
                   min(m.created_at) FILTER (WHERE m.role = 'user') AS asked_at,
                   max(m.created_at) FILTER (
                       WHERE m.role = 'assistant'
                         AND NOT coalesce(m.tool_calls @> '[{{"interrupted": true}}]'::jsonb, false)
                   ) AS answered_at,
                   (array_agg(nullif(m.sender_email, '') ORDER BY m.created_at, m.id)
                       FILTER (WHERE m.role = 'user'))[1] AS sender_email
            FROM touched t
            JOIN chat_messages m ON m.session_id = t.session_id AND m.turn_id = t.turn_id
            GROUP BY t.session_id, t.turn_id
        )
        SELECT t.session_id, t.turn_id, t.asked_at, t.answered_at, s.surface,
               coalesce(t.sender_email, s.user_email) AS email, u.kind,
               a.model, a.tokens_in, a.tokens_out, f.errors, f.error_type
        FROM turn t
        JOIN chat_sessions s ON s.id = t.session_id
        LEFT JOIN LATERAL (
            SELECT model, tokens_in, tokens_out FROM chat_messages
            WHERE session_id = t.session_id AND turn_id = t.turn_id AND role = 'assistant'
            ORDER BY created_at DESC, id DESC LIMIT 1
        ) a ON TRUE
        LEFT JOIN LATERAL (
            SELECT count(*) AS errors,
                   (array_agg(error_type ORDER BY created_at) FILTER (WHERE error_type IS NOT NULL))[1] AS error_type
            FROM llm_calls WHERE turn_id = t.turn_id AND status = 'error'
              AND (purpose IS NULL OR purpose NOT IN ({_OWNER_ONLY_PURPOSES}))
        ) f ON TRUE
        LEFT JOIN {_USERS_BY_EMAIL} u ON u.email_lc = lower(coalesce(t.sender_email, s.user_email))
        WHERE t.asked_at IS NOT NULL
          {"" if only_unrecorded else _ANSWERED_IN_WINDOW}
        ORDER BY coalesce(t.answered_at, t.asked_at), t.turn_id
        """,
        start=start,
        end=end,
    )
    for row in rows:
        answered = row["answered_at"] is not None
        failed = (row["errors"] or 0) > 0
        ok = answered and not failed
        if ok:
            outcome, error_type = "completed", None
        elif failed:
            outcome, error_type = "error", row["error_type"] or "error"
        else:
            outcome, error_type = "not_answered", "not_answered"
        yield {
            "event": "chat.answer_ended",
            "occurred_at": row["answered_at"] or row["asked_at"],
            "object_id": row["session_id"],
            "ok": ok,
            "error_type": error_type,
            "duration_ms": _elapsed_ms(row["asked_at"], row["answered_at"]),
            "client_kind": client_kind_for_surface(row["surface"]),
            "source_ref": ("chat_turn", row["turn_id"]),
            "attrs": _attrs(
                outcome=outcome,
                chat_surface=row["surface"],
                turn_id=row["turn_id"],
                tokens_in=row["tokens_in"],
                tokens_out=row["tokens_out"],
                model=row["model"],
            ),
            **_person(row["email"], row["kind"]),
        }


def chat_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    yield from _chat_messages(conn, start, end)
    yield from chat_answers(conn, start, end)


def chat_feedback_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT f.id, f.session_id, f.turn_id, f.verdict, f.updated_at, u.email, u.kind
        FROM chat_message_feedback f
        LEFT JOIN users u ON u.id = f.user_id
        WHERE f.source = 'user' AND f.updated_at >= :start AND f.updated_at < :end
        ORDER BY f.updated_at, f.id
        """,
        start=start,
        end=end,
    )
    for row in rows:
        yield {
            "event": "chat.answer_rated",
            "occurred_at": row["updated_at"],
            "object_id": row["session_id"],
            "client_kind": "web",
            "source_ref": ("chat_feedback", row["id"]),
            "upsert": True,
            "attrs": _attrs(verdict=row["verdict"], turn_id=row["turn_id"]),
            **_person(row["email"], row["kind"]),
        }


def agents_created_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT a.id, COALESCE(c.params ->> 'slug', a.slug) AS slug, a.created_at, u.email, u.kind,
               c.params ->> 'created_via' AS created_via
        FROM agents a
        LEFT JOIN LATERAL (
            SELECT user_id, params FROM audit_log
            WHERE action = 'agent.create' AND resource = 'agent:' || a.id
            ORDER BY timestamp, id LIMIT 1
        ) c ON TRUE
        LEFT JOIN users u ON u.id = COALESCE(c.user_id, a.owner_user_id)
        WHERE NOT a.is_default AND a.status IS DISTINCT FROM 'scratch'
          AND NOT EXISTS (SELECT 1 FROM personal_agents p WHERE p.agent_id = a.id)
          AND a.created_at >= :start AND a.created_at < :end
        ORDER BY a.created_at, a.id
        """,
        start=start,
        end=end,
    )
    for row in rows:
        yield {
            "event": "agent.created",
            "occurred_at": row["created_at"],
            "object_id": row["id"],
            "agent_slug": row["slug"],
            "client_kind": "web",
            "source_ref": ("agent", row["id"]),
            "attrs": {"origin": row["created_via"]},
            **_person(row["email"], row["kind"]),
        }


def artifacts_created_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT a.id, a.created_at, a.data_mode, a.created_by_agent_id, ag.slug, u.email, u.kind
        FROM artifacts a
        LEFT JOIN users u ON u.id = a.owner_user_id
        LEFT JOIN agents ag ON ag.id = a.created_by_agent_id
        WHERE a.created_at >= :start AND a.created_at < :end
        ORDER BY a.created_at, a.id
        """,
        start=start,
        end=end,
    )
    for row in rows:
        if row["created_by_agent_id"]:
            actor = _agent(row["created_by_agent_id"], row["slug"])
        else:
            actor = _person(row["email"], row["kind"])
        yield {
            "event": "artifact.created",
            "occurred_at": row["created_at"],
            "object_id": row["id"],
            "client_kind": "web",
            "source_ref": ("artifact", row["id"]),
            "attrs": _attrs(data_mode=row["data_mode"]),
            **actor,
        }


def artifact_versions_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT v.artifact_id, v.number, v.finalized_at, v.author_agent_id, ag.slug, a.data_mode, u.email, u.kind
        FROM artifact_versions v
        JOIN artifacts a ON a.id = v.artifact_id
        LEFT JOIN users u ON u.id = v.author_user_id
        LEFT JOIN agents ag ON ag.id = v.author_agent_id
        WHERE v.number > 1 AND v.finalized_at >= :start AND v.finalized_at < :end
        ORDER BY v.finalized_at, v.artifact_id, v.number
        """,
        start=start,
        end=end,
    )
    for row in rows:
        if row["author_agent_id"]:
            actor = _agent(row["author_agent_id"], row["slug"])
        else:
            actor = _person(row["email"], row["kind"])
        yield {
            "event": "artifact.edited",
            "occurred_at": row["finalized_at"],
            "object_id": row["artifact_id"],
            "client_kind": "web",
            "source_ref": ("artifact_version", f"{row['artifact_id']}:{row['number']}"),
            "attrs": _attrs(version_number=row["number"], data_mode=row["data_mode"]),
            **actor,
        }


def artifact_shares_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT e.artifact_id, date_trunc('second', e.created_at) AS shared_at, e.actor_user_id,
               e.actor_agent_id, ag.slug, count(DISTINCT e.target_user_id) AS people, u.email, u.kind
        FROM artifact_events e
        LEFT JOIN users u ON u.id = e.actor_user_id
        LEFT JOIN agents ag ON ag.id = e.actor_agent_id
        WHERE e.kind = 'share' AND e.created_at >= :start AND e.created_at < :end
        GROUP BY e.artifact_id, date_trunc('second', e.created_at), e.actor_user_id, e.actor_agent_id,
                 ag.slug, u.email, u.kind
        ORDER BY shared_at, e.artifact_id
        """,
        start=start,
        end=end,
    )
    for row in rows:
        if row["actor_agent_id"]:
            actor = _agent(row["actor_agent_id"], row["slug"])
        else:
            actor = _person(row["email"], row["kind"])
        actor_key = row["actor_user_id"] or row["actor_agent_id"] or "anon"
        share_key = f"{row['artifact_id']}:{actor_key}:{int(row['shared_at'].timestamp())}"
        yield {
            "event": "artifact.shared",
            "occurred_at": row["shared_at"],
            "object_id": row["artifact_id"],
            "client_kind": "web",
            "source_ref": ("artifact_share", share_key),
            "attrs": _attrs(share_kind="people", people_count=row["people"]),
            **actor,
        }


def _commenter(
    author_user_id: str | None, email: str | None, kind: str | None, author_guest_id: str | None = None
) -> Event:
    if author_user_id is None:
        return {"actor": None, "actor_kind": "guest" if author_guest_id else "anonymous"}
    return _person(email, kind)


def artifact_comments_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    threads = _rows(
        conn,
        """
        SELECT t.id, t.artifact_id, t.created_at, t.author_user_id, t.author_guest_id, u.email, u.kind
        FROM artifact_comment_threads t
        LEFT JOIN users u ON u.id = t.author_user_id
        WHERE t.created_at >= :start AND t.created_at < :end
        ORDER BY t.created_at, t.id
        """,
        start=start,
        end=end,
    )
    for row in threads:
        yield {
            "event": "artifact.commented",
            "occurred_at": row["created_at"],
            "object_id": row["artifact_id"],
            "client_kind": "web",
            "source_ref": ("artifact_comment", row["id"]),
            "attrs": {"comment_action": "create"},
            **_commenter(row["author_user_id"], row["email"], row["kind"], row["author_guest_id"]),
        }
    replies = _rows(
        conn,
        """
        SELECT r.id, t.artifact_id, r.created_at, r.author_user_id, r.author_guest_id, u.email, u.kind
        FROM artifact_comment_replies r
        JOIN artifact_comment_threads t ON t.id = r.thread_id
        LEFT JOIN users u ON u.id = r.author_user_id
        WHERE r.created_at >= :start AND r.created_at < :end
        ORDER BY r.created_at, r.id
        """,
        start=start,
        end=end,
    )
    for row in replies:
        yield {
            "event": "artifact.commented",
            "occurred_at": row["created_at"],
            "object_id": row["artifact_id"],
            "client_kind": "web",
            "source_ref": ("artifact_comment", row["id"]),
            "attrs": {"comment_action": "reply"},
            **_commenter(row["author_user_id"], row["email"], row["kind"], row["author_guest_id"]),
        }


def artifact_reads_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT r.artifact_id, r.read_at, r.source, r.anonymous, r.guest_id, u.email, u.kind
        FROM artifact_reads r
        LEFT JOIN users u ON u.id = r.user_id
        WHERE r.read_at >= :start AND r.read_at < :end
        ORDER BY r.read_at, r.id
        """,
        start=start,
        end=end,
    )
    for row in rows:
        known = not row["anonymous"] and row["email"] is not None
        guest_id = row["guest_id"]
        reader_key = person_id_for(row["email"]) if known else f"guest-{guest_id}" if guest_id else "anon"
        bucket = int(row["read_at"].timestamp() // READ_BUCKET_SECONDS)
        yield {
            "event": "artifact.opened",
            "occurred_at": row["read_at"],
            "object_id": row["artifact_id"],
            "client_kind": "web",
            "source_ref": ("artifact_read", f"{row['artifact_id']}:{reader_key}:{bucket}"),
            "attrs": _attrs(route=row["source"]),
            **(
                _person(row["email"], row["kind"])
                if known
                else {"actor": None, "actor_kind": "guest" if guest_id else "anonymous"}
            ),
        }


def _run_actor(row: Mapping[str, Any]) -> Event:
    if row["triggered_by_user_id"]:
        return _person(row["email"], row["kind"])
    actor_kind = _RUN_ACTOR_KINDS.get(row["trigger_kind"], "system")
    return {"actor": None, "actor_kind": actor_kind}


def _run_client_kind(row: Mapping[str, Any]) -> str:
    if row["trigger_kind"] == "chat":
        return client_kind_for_surface(row["surface"]) if row["surface"] else "web"
    return _RUN_CLIENT_KINDS.get(row["trigger_kind"], "system")


def agent_runs_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT r.id, r.agent_id, ag.slug, r.trigger_kind, r.status, r.error_code, r.duration_ms,
               r.tokens_input, r.tokens_output, r.cost_usd, r.triggered_by_user_id, r.session_id,
               coalesce(r.finished_at, r.started_at) AS ended_at, s.surface, u.email, u.kind
        FROM agent_runs r
        LEFT JOIN agents ag ON ag.id = r.agent_id
        LEFT JOIN users u ON u.id = r.triggered_by_user_id
        LEFT JOIN chat_sessions s ON s.id = r.session_id
        WHERE r.status = ANY(:terminal)
          AND coalesce(r.finished_at, r.started_at) >= :start AND coalesce(r.finished_at, r.started_at) < :end
        ORDER BY ended_at, r.id
        """,
        terminal=sorted(TERMINAL_STATUSES),
        start=start,
        end=end,
    )
    for row in rows:
        ok = row["status"] == "succeeded"
        yield {
            "event": "agent.run_ended",
            "occurred_at": row["ended_at"],
            "object_id": row["id"],
            "ok": ok,
            "error_type": row["error_code"] or (None if ok else row["status"]),
            "duration_ms": row["duration_ms"],
            "agent_slug": row["slug"] or row["agent_id"],
            "trigger": row["trigger_kind"],
            "client_kind": _run_client_kind(row),
            "source_ref": ("agent_run", row["id"]),
            "attrs": _attrs(
                agent_id=row["agent_id"],
                status=row["status"],
                tokens_in=row["tokens_input"],
                tokens_out=row["tokens_output"],
                cost_usd=None if row["cost_usd"] is None else float(row["cost_usd"]),
            ),
            **_run_actor(row),
        }


def _session_actor(row: Mapping[str, Any]) -> Event:
    if row["user_id"]:
        return _person(row["user_email"], row["user_kind"])
    username = row["username"]
    if username and "@" in username:
        return _person(username, row["username_kind"])
    return {"actor": None, "actor_kind": "system"}


def sessions_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        f"""
        SELECT s.session_file, s.session_id, s.username, s.user_id, coalesce(s.ended_at, s.started_at) AS ended_at,
               s.active_seconds, s.user_messages, s.tool_calls, s.tool_errors, s.mcp_calls, s.primary_model,
               s.origin, s.input_tokens, s.output_tokens, uid.email AS user_email, uid.kind AS user_kind,
               ue.kind AS username_kind,
               (SELECT c.client FROM client_sessions c WHERE c.client_session_id = s.session_id
                ORDER BY c.last_received_at DESC LIMIT 1) AS client
        FROM usage_session_summary s
        LEFT JOIN users uid ON uid.id = s.user_id
        LEFT JOIN {_USERS_BY_EMAIL} ue ON ue.email_lc = lower(s.username)
        WHERE coalesce(s.ended_at, s.started_at) >= :start AND coalesce(s.ended_at, s.started_at) < :end
          AND regexp_replace(s.session_file, '^.*/', '') IS DISTINCT FROM 'chat-' || s.session_id || '.jsonl'
        ORDER BY ended_at, s.session_file
        """,
        start=start,
        end=end,
    )
    for row in rows:
        yield {
            "event": "session.ended",
            "occurred_at": row["ended_at"],
            "object_id": row["session_id"],
            "duration_ms": (row["active_seconds"] or 0) * 1000,
            "client_kind": "cli",
            "client_name": row["client"] or DEFAULT_SESSION_CLIENT,
            "source_ref": ("usage_session", row["session_file"]),
            "upsert": True,
            "attrs": _attrs(
                turns=row["user_messages"],
                tool_calls=row["tool_calls"],
                tool_errors=row["tool_errors"],
                mcp_calls=row["mcp_calls"],
                model=row["primary_model"],
                origin=row["origin"],
                tokens_in=row["input_tokens"],
                tokens_out=row["output_tokens"],
            ),
            **_session_actor(row),
        }


def _tool_outcome(result: str | None, status: str | None) -> tuple[bool | None, str | None]:
    outcome = result if result is not None else status
    if outcome is None:
        return None, None
    if outcome in ("success", "ok"):
        return True, None
    if outcome.startswith("error"):
        return False, outcome.partition(":")[2].strip() or "error"
    return False, outcome


def _tool_actor(row: Mapping[str, Any]) -> Event:
    if not row["driven_by"]:
        return _person(row["email"], row["kind"])
    if not row["driver_email"]:
        return {"actor": None, "actor_kind": "agent"}
    driver = {
        "id": row["driven_by"],
        "email": row["driver_email"],
        "kind": row["driver_kind"],
        "active": row["driver_active"],
        "token_type": "agent_pat",
    }
    return {"actor": driver}


def mcp_tool_calls_builder(conn: Connection, start: datetime, end: datetime) -> Iterator[Event]:
    rows = _rows(
        conn,
        """
        SELECT a.id, a.timestamp, a.result, a.duration_ms, a.params->>'args_hash' AS args_hash,
               a.params->>'status' AS status, a.params->>'driven_by' AS driven_by,
               coalesce(a.params->>'tool', regexp_replace(a.resource, '^mcp_tool:', '')) AS tool,
               u.email, u.kind, d.email AS driver_email, d.kind AS driver_kind, d.active AS driver_active
        FROM audit_log a
        LEFT JOIN users u ON u.id = a.user_id
        LEFT JOIN users d ON d.id = a.params->>'driven_by'
        WHERE a.action = :action AND a.timestamp >= :start AND a.timestamp < :end
        ORDER BY a.timestamp, a.id
        """,
        action=MCP_TOOL_CALL_ACTION,
        start=start,
        end=end,
    )
    for row in rows:
        if names_owner_only_tool(row["tool"]):
            continue
        ok, error_type = _tool_outcome(row["result"], row["status"])
        yield {
            "event": "tool.called",
            "occurred_at": row["timestamp"],
            "object_id": row["tool"],
            "tool_name": row["tool"],
            "ok": ok,
            "error_type": error_type,
            "duration_ms": row["duration_ms"],
            "client_kind": "mcp",
            "source_ref": ("audit_log", str(row["id"])),
            "attrs": _attrs(
                args_hash=row["args_hash"],
                driven_by=_hash(row["driven_by"]) if row["driven_by"] else None,
            ),
            **_tool_actor(row),
        }


BUILDERS: tuple[Builder, ...] = (
    users_builder,
    account_activated_builder,
    chat_builder,
    chat_feedback_builder,
    artifacts_created_builder,
    artifact_versions_builder,
    artifact_shares_builder,
    artifact_comments_builder,
    artifact_reads_builder,
    agents_created_builder,
    agent_runs_builder,
    sessions_builder,
    mcp_tool_calls_builder,
)


def _windows(begin: datetime, stop: datetime, step: timedelta) -> Iterator[tuple[datetime, datetime]]:
    cursor = begin
    while cursor < stop:
        window_end = min(cursor + step, stop)
        yield cursor, window_end
        cursor = window_end


def run(
    since: datetime,
    until: datetime | None = None,
    *,
    now: datetime | None = None,
    day: timedelta = timedelta(days=1),
) -> dict[str, Any]:
    from src.repositories import product_events_repo

    if day <= timedelta(0):
        raise ValueError("day must be a positive duration")
    repo = product_events_repo()
    live_since = repo.state().get("live_since")
    if live_since is None:
        raise BackfillRefused("not_live_yet")
    live_since = _utc(live_since)
    if until is None:
        stop = min(_utc(now) if now is not None else datetime.now(UTC), live_since)
    else:
        stop = _utc(until)
        if stop > live_since:
            raise BackfillRefused("until_after_live_since")
    begin = _utc(since)
    by_event: Counter[str] = Counter()
    skipped = 0
    for window_start, window_end in _windows(begin, stop, day):
        for builder in BUILDERS:
            with repo.engine.connect() as conn:
                for kwargs in builder(conn, window_start, window_end):
                    if record(**kwargs) is None:
                        skipped += 1
                    else:
                        by_event[kwargs["event"]] += 1
    return {
        "since": begin.isoformat(),
        "until": stop.isoformat(),
        "written": sum(by_event.values()),
        "skipped": skipped,
        "by_event": dict(by_event),
    }
