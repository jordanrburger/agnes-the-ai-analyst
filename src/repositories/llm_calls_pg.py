"""Postgres repository for ``llm_calls`` — the LLM observability ledger.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no ``src/repositories/llm_calls.py`` DuckDB sibling:
the table landed after the DuckDB app-state backend was frozen, is
registered ``PG``-only in :data:`src.repositories._REGISTRY`, and resolving
it on a DuckDB-backed instance raises
:class:`src.repositories.RequiresPostgresBackend` (translated to a typed
``501`` by ``app/main.py``). See ``docs/migrations.md`` -> "Adding a PG-only
feature (post-A3)". Reach it only through
``src.repositories.llm_calls_repo()``, never by instantiating this class.

Writers (``src/observability/llm_ledger.py``, ``app/api/broker_agent_policy.
py::UsageAccumulator``) call :meth:`insert_batch` from paths that must not
fail because telemetry is unavailable — the write is idempotent on ``id``
rather than transactional, so a retried flush or a duplicate emission both
converge on the same row instead of double-counting a call.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.observability.llm_context import (
    COMPLETION_PURPOSE,
    OWNER_ONLY_PURPOSES,
    PERSONAL_MEMORY_PURPOSE,
    PERSONAL_PURPOSES,
)

#: Columns :meth:`insert_batch` writes, in statement order — exactly
#: ``LlmCallRecord.to_row()``'s keys (``src/observability/llm_record.py``),
#: one to one.
_COLUMNS: Sequence[str] = (
    "id",
    "created_at",
    "kind",
    "workload",
    "purpose",
    "session_id",
    "turn_id",
    "user_id",
    "agent_id",
    "job_id",
    "subject_id",
    "trace_id",
    "span_id",
    "provider",
    "upstream",
    "model_requested",
    "model_response",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "cost_usd",
    "priced_as",
    "latency_ms",
    "status",
    "error_type",
    "http_status",
    "prompt_chars",
    "completion_chars",
    "stop_reason",
    "stream_complete",
    "response_truncated",
    "error_reason",
    "route_hop",
)

#: Rows per INSERT statement — see ``usage_turns_pg.py``'s identical comment
#: on the 65535-bound-parameter Postgres cap; 31 columns * 500 rows keeps
#: comfortably clear of it.
_CHUNK_ROWS = 500

_TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")

_FORMAT_FAILURE_TYPES = ("LLMFormatError", "LLMTruncatedError", "LLMRefusalError")


def _routed_turns_calls(
    conn: Connection, turns: Sequence[tuple[str, str]]
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    from src.routed_usage import MAX_ROUTED_CALLS

    if not turns:
        return {}
    requested = [{"session_id": session, "turn_id": turn} for session, turn in dict.fromkeys(turns)]
    rows = conn.execute(
        sa.text(
            "SELECT r.session_id, r.turn_id, scoped.* FROM jsonb_to_recordset(CAST(:turns AS jsonb)) "
            "AS r(session_id text, turn_id text) JOIN chat_sessions s ON s.id=r.session_id "
            "CROSS JOIN LATERAL (WITH intents AS ("
            "SELECT call_id FROM llm_call_intents WHERE session_id=r.session_id AND turn_id=r.turn_id "
            "UNION SELECT DISTINCT a.params->>'call_id' FROM audit_log a "
            "WHERE a.action='copilot.model_selected' AND a.resource='chat:' || r.session_id "
            "AND a.params->>'schema_version'='1' AND a.params->>'session_id'=r.session_id "
            "AND a.params->>'turn_id'=r.turn_id AND a.params->>'policy_source' IN ('auto','fixed') "
            "AND COALESCE(a.params->>'call_id','') <> '') "
            "SELECT intents.call_id,c.id,c.model_requested,c.model_response, "
            "c.input_tokens,c.output_tokens,c.cache_read_tokens,c.cache_creation_tokens, "
            "c.cost_usd,c.latency_ms,c.status,c.stream_complete,c.response_truncated "
            "FROM intents FULL OUTER JOIN (SELECT * FROM llm_calls "
            "WHERE session_id=r.session_id AND turn_id=r.turn_id) c ON c.id=intents.call_id "
            "WHERE EXISTS (SELECT 1 FROM intents) "
            "ORDER BY COALESCE(intents.call_id,c.id) LIMIT :limit) scoped"
        ),
        {"turns": json.dumps(requested), "limit": MAX_ROUTED_CALLS + 1},
    ).mappings()
    result: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        item = dict(row)
        key = (item.pop("session_id"), item.pop("turn_id"))
        result.setdefault(key, []).append(item)
    return result


def _routed_turn_calls(conn: Connection, session_id: str, turn_id: str) -> list[dict[str, Any]]:
    return _routed_turns_calls(conn, [(session_id, turn_id)]).get((session_id, turn_id), [])


#: ``by`` -> the SQL group-by expression. A fixed lookup table, never a
#: user-supplied string spliced into SQL: an unknown ``by`` raises
#: ``ValueError`` before any query is built.
_PERSONAL_PURPOSES_SQL = ", ".join(f"'{purpose}'" for purpose in sorted(PERSONAL_PURPOSES))

_OWNER_ONLY_PURPOSES_SQL = ", ".join(f"'{purpose}'" for purpose in sorted(OWNER_ONLY_PURPOSES))

_PURPOSE_LABEL = (
    f"CASE WHEN purpose IN ({_PERSONAL_PURPOSES_SQL}) THEN '{PERSONAL_MEMORY_PURPOSE}' "
    f"WHEN purpose IN ({_OWNER_ONLY_PURPOSES_SQL}) THEN '{COMPLETION_PURPOSE}' ELSE purpose END"
)

_ROUTE_PURPOSE = f"CASE WHEN purpose IN ({_OWNER_ONLY_PURPOSES_SQL}) THEN '{COMPLETION_PURPOSE}' ELSE purpose END"

_GROUP_EXPR: dict[str, str] = {
    "workload": "workload",
    "agent": "agent_id",
    "user": "user_id",
    "model": "COALESCE(model_response, model_requested)",
    "purpose": _PURPOSE_LABEL,
}

_TRANSCRIPT_READABLE = (
    "EXISTS (SELECT 1 FROM chat_sessions WHERE chat_sessions.id = llm_calls.session_id "
    "AND chat_sessions.knowledge_repository_touched_at IS NULL AND chat_sessions.private_since IS NULL)"
)


def _decode_priced_as(value: Any) -> dict[str, Any] | None:
    # JSONB deserializes to a Python dict already under psycopg; tolerate a
    # str too (the driver-dependent fallback the chat-messages repo takes).
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None
    return value


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    if out.get("created_at") is not None:
        out["created_at"] = out["created_at"].isoformat()
    out["priced_as"] = _decode_priced_as(out.get("priced_as"))
    if out.get("cost_usd") is not None:
        out["cost_usd"] = float(out["cost_usd"])
    return out


class LlmCallsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # ------------------------------------------------------------------ write

    def insert_batch(self, rows: Iterable[dict[str, Any]]) -> int:
        """Store call rows; returns how many were actually NEW.

        Keys are column names (``LlmCallRecord.to_row()``'s shape); every
        row must carry all of them — the writers always pass a full
        ``to_row()`` dict, so no per-key defaulting happens here.
        ``priced_as`` is written as JSONB. ``ON CONFLICT (id) DO NOTHING``
        makes a retried flush or a duplicate emission a no-op instead of a
        double-counted call, and the return value is the count the database
        actually inserted, not ``len(rows)``.
        """
        materialized = [dict(r) for r in rows]
        if not materialized:
            return 0

        inserted = 0
        columns = ", ".join(_COLUMNS)
        with self._engine.begin() as conn:
            for start in range(0, len(materialized), _CHUNK_ROWS):
                chunk = materialized[start : start + _CHUNK_ROWS]
                params: dict[str, Any] = {}
                tuples: list[str] = []
                for i, row in enumerate(chunk):
                    placeholders = []
                    for column in _COLUMNS:
                        key = f"{column}_{i}"
                        value = row.get(column)
                        if column == "priced_as":
                            placeholders.append(f"CAST(:{key} AS JSONB)")
                            value = json.dumps(value) if value is not None else None
                        else:
                            placeholders.append(f":{key}")
                        params[key] = value
                    tuples.append("(" + ", ".join(placeholders) + ")")
                result = conn.execute(
                    sa.text(
                        f"INSERT INTO llm_calls ({columns}) VALUES {', '.join(tuples)} "
                        "ON CONFLICT (id) DO NOTHING RETURNING id"
                    ),
                    params,
                )
                inserted += len(result.fetchall())
        return inserted

    # ------------------------------------------------------------------- read

    def record_intent(self, call_id: str, session_id: str, turn_id: str, policy_source: str) -> None:
        if policy_source not in {"auto", "fixed"} or any(
            not isinstance(value, str) or not 1 <= len(value) <= 128 for value in (call_id, session_id, turn_id)
        ):
            raise ValueError("Invalid LLM call intent")
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO llm_call_intents (call_id, session_id, turn_id, policy_source) "
                    "VALUES (:call, :session, :turn, :policy) ON CONFLICT (call_id) DO UPDATE "
                    "SET call_id = EXCLUDED.call_id WHERE llm_call_intents.session_id = EXCLUDED.session_id "
                    "AND llm_call_intents.turn_id = EXCLUDED.turn_id "
                    "AND llm_call_intents.policy_source = EXCLUDED.policy_source RETURNING call_id"
                ),
                {"call": call_id, "session": session_id, "turn": turn_id, "policy": policy_source},
            ).first()
            if row is None:
                raise ValueError("Conflicting LLM call intent")

    def routed_turn_ids(self, session_id: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT turn_id FROM llm_call_intents WHERE session_id = :session "
                        "UNION SELECT a.params->>'turn_id' FROM audit_log a "
                        "JOIN chat_sessions s ON s.id = :session WHERE a.action = 'copilot.model_selected' "
                        "AND a.resource = 'chat:' || :session AND a.params->>'schema_version' = '1' "
                        "AND a.params->>'session_id' = :session AND a.params->>'policy_source' IN ('auto', 'fixed') "
                        "AND COALESCE(a.params->>'call_id', '') <> '' AND COALESCE(a.params->>'turn_id', '') <> '' "
                        "ORDER BY turn_id"
                    ),
                    {"session": session_id},
                )
                .scalars()
                .all()
            )
        return list(rows)

    def routed_turn_calls(self, session_id: str, turn_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _routed_turn_calls(conn, session_id, turn_id)

    def routed_session_calls(self, session_id: str) -> dict[str, list[dict[str, Any]]]:
        turns = self.routed_turn_ids(session_id)
        with self._engine.connect() as conn:
            result = _routed_turns_calls(conn, [(session_id, turn) for turn in turns])
        return {turn: calls for (_, turn), calls in result.items()}

    def routed_run_calls(self, run_ids: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
        from src.routed_usage import MAX_ROUTED_CALLS

        if not run_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT r.id AS run_id, scoped.* FROM agent_runs r "
                        "JOIN chat_sessions s ON s.id = r.session_id "
                        "CROSS JOIN LATERAL (WITH intents AS ("
                        "SELECT call_id FROM llm_call_intents WHERE session_id = r.session_id AND turn_id = r.turn_id "
                        "UNION SELECT DISTINCT a.params->>'call_id' AS call_id FROM audit_log a "
                        "WHERE a.action = 'copilot.model_selected' AND a.resource = 'chat:' || r.session_id "
                        "AND a.params->>'schema_version' = '1' AND a.params->>'session_id' = r.session_id "
                        "AND a.params->>'turn_id' = r.turn_id "
                        "AND a.params->>'policy_source' IN ('auto', 'fixed') "
                        "AND COALESCE(a.params->>'call_id', '') <> '') "
                        "SELECT intents.call_id, c.id, c.model_requested, c.model_response, "
                        "c.input_tokens, c.output_tokens, c.cache_read_tokens, c.cache_creation_tokens, "
                        "c.cost_usd, c.latency_ms, c.status, c.stream_complete, c.response_truncated "
                        "FROM intents FULL OUTER JOIN (SELECT * FROM llm_calls "
                        "WHERE session_id = r.session_id AND turn_id = r.turn_id "
                        "AND job_id IS NOT DISTINCT FROM r.job_id AND agent_id = r.agent_id) c "
                        "ON c.id = intents.call_id WHERE EXISTS (SELECT 1 FROM intents) "
                        "ORDER BY COALESCE(intents.call_id, c.id) LIMIT :limit) scoped "
                        "WHERE r.id = ANY(:run_ids) AND r.turn_id IS NOT NULL"
                    ),
                    {"run_ids": list(dict.fromkeys(run_ids)), "limit": MAX_ROUTED_CALLS + 1},
                )
                .mappings()
                .all()
            )
        result: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            result.setdefault(str(row["run_id"]), []).append(dict(row))
        return result

    def turn_usage(self, turn_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) AS calls, "
                        "COALESCE(SUM(cost_usd), 0) AS cost_usd, "
                        "COALESCE(BOOL_AND("
                        "(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) > 0), FALSE) "
                        "AS complete FROM llm_calls WHERE turn_id = :turn_id"
                    ),
                    {"turn_id": turn_id},
                )
                .mappings()
                .one()
            )
        return {"calls": int(row["calls"]), "cost_usd": Decimal(row["cost_usd"]), "complete": bool(row["complete"])}

    def list_calls(
        self,
        *,
        session_id: str | None = None,
        turn_id: str | None = None,
        job_id: str | None = None,
        user_id: str | None = None,
        limit: int = 100,
        before: datetime | None = None,
        before_id: str | None = None,
        viewer_user_id: str | None = None,
        viewer_reads_transcripts: bool = False,
    ) -> list[dict[str, Any]]:
        """Detail rows for one turn/session/job/user, newest first.

        A call made for a person's own memory (``PERSONAL_PURPOSES``) is
        listed only to that person (``viewer_user_id``); every aggregate
        still counts it.

        ``before`` is the pagination cursor: pass the previous page's last
        ``created_at`` (a ``datetime``, not the ISO string this method
        returns) to fetch the next older page. When the caller also passes
        ``before_id`` (the same row's ``id``), the cursor becomes the
        composite keyset ``(created_at, id) < (:before, :before_id)`` — a
        plain ``created_at`` cursor alone can skip or repeat rows that share
        the exact boundary timestamp, which multiple calls legitimately do
        under load. ``before`` without ``before_id`` keeps the old,
        single-column clause for backward compatibility.
        """
        clauses: list[str] = [
            "(purpose IS NULL OR NOT purpose = ANY(:personal_purposes) OR user_id = :viewer)",
            (
                "(purpose IS NULL OR NOT purpose = ANY(:owner_only_purposes) OR user_id = :viewer"
                f" OR (CAST(:reads_transcripts AS BOOLEAN) AND {_TRANSCRIPT_READABLE}))"
            ),
        ]
        params: dict[str, Any] = {
            "limit": limit,
            "personal_purposes": sorted(PERSONAL_PURPOSES),
            "owner_only_purposes": sorted(OWNER_ONLY_PURPOSES),
            "viewer": viewer_user_id,
            "reads_transcripts": viewer_reads_transcripts,
        }
        if session_id is not None:
            clauses.append("session_id = :session_id")
            params["session_id"] = session_id
        if turn_id is not None:
            clauses.append("turn_id = :turn_id")
            params["turn_id"] = turn_id
        if job_id is not None:
            clauses.append("job_id = :job_id")
            params["job_id"] = job_id
        if user_id is not None:
            clauses.append("user_id = :user_id")
            params["user_id"] = user_id
        if before is not None and before_id is not None:
            clauses.append("(created_at, id) < (:before, :before_id)")
            params["before"] = before
            params["before_id"] = before_id
        elif before is not None:
            clauses.append("created_at < :before")
            params["before"] = before
        where = " AND ".join(clauses)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM llm_calls WHERE {where} ORDER BY created_at DESC, id DESC LIMIT :limit"),
                    params,
                )
                .mappings()
                .all()
            )
        return [_decode_row(dict(r)) for r in rows]

    def cost_summary(self, *, since: datetime | None, by: str, workload: str | None = None) -> list[dict[str, Any]]:
        """Grouped totals for the ``llm-cost`` read surface.

        ``by`` must be one of :data:`_GROUP_EXPR`'s keys; anything else
        raises ``ValueError`` before touching the database — the group
        expression is looked up in a fixed dict, never spliced from the
        caller's string, so there is no injection surface here regardless.
        Rows are ordered by ``cost_usd`` descending so the biggest spender
        under the grouping reads first; ``key`` may be ``None`` (an
        ungrouped call, e.g. no ``agent_id``).
        """
        if by not in _GROUP_EXPR:
            raise ValueError(f"unknown cost_summary group: {by!r} (expected one of {sorted(_GROUP_EXPR)})")
        expr = _GROUP_EXPR[by]

        clauses = ["TRUE"]
        params: dict[str, Any] = {}
        if since is not None:
            clauses.append("created_at >= :since")
            params["since"] = since
        if workload is not None:
            clauses.append("workload = :workload")
            params["workload"] = workload
        where = " AND ".join(clauses)

        sql = (
            f"SELECT {expr} AS key, "
            "COUNT(*) FILTER (WHERE status = 'ok') AS calls, "
            "COUNT(*) FILTER (WHERE status = 'error') AS failed_calls, "
            "COUNT(*) FILTER (WHERE status = 'incomplete') AS incomplete_calls, "
            "array_remove(array_agg(DISTINCT error_type) FILTER (WHERE status = 'error'), NULL) AS error_types, "
            "COALESCE(SUM(input_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
            "COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens, "
            "COALESCE(SUM(cache_creation_tokens), 0) AS cache_creation_tokens, "
            "COALESCE(SUM(cost_usd), 0) AS cost_usd, "
            f"array_remove(array_agg(DISTINCT COALESCE(model_response, model_requested)), NULL) AS priced_models "
            f"FROM llm_calls WHERE {where} GROUP BY {expr} ORDER BY cost_usd DESC"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()

        out: list[dict[str, Any]] = []
        for r in rows:
            row = dict(r)
            row["cost_usd"] = float(row["cost_usd"])
            for c in _TOKEN_COLUMNS:
                row[c] = int(row[c])
            row["calls"] = int(row["calls"])
            row["failed_calls"] = int(row["failed_calls"])
            row["incomplete_calls"] = int(row["incomplete_calls"])
            row["error_types"] = sorted(row.get("error_types") or [])
            row["priced_models"] = sorted(row.get("priced_models") or [])
            out.append(row)
        return out

    def route_stats(self, *, since: datetime | None) -> list[dict[str, Any]]:
        clauses = ["workload IS NOT NULL"]
        params: dict[str, Any] = {"format_failure_types": list(_FORMAT_FAILURE_TYPES)}
        if since is not None:
            clauses.append("created_at >= :since")
            params["since"] = since
        where = " AND ".join(clauses)
        sql = (
            f"SELECT workload, {_ROUTE_PURPOSE} AS purpose, model_requested AS requested, "
            "COALESCE(model_response, model_requested) AS model, "
            "COUNT(*) AS calls, "
            "COUNT(*) FILTER (WHERE status = 'ok') AS ok_calls, "
            "COUNT(*) FILTER (WHERE status = 'ok' AND route_hop = 'fallback') AS ok_fallback_calls, "
            "COALESCE(SUM(cost_usd), 0) AS cost_usd, "
            "COALESCE(SUM(cost_usd) FILTER (WHERE route_hop = 'fallback'), 0) AS fallback_cost_usd, "
            "COALESCE(SUM(input_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, "
            "COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens, "
            "COALESCE(SUM(cache_creation_tokens), 0) AS cache_creation_tokens, "
            "COALESCE(SUM(input_tokens) FILTER (WHERE status = 'ok'), 0) AS ok_input_tokens, "
            "COALESCE(SUM(output_tokens) FILTER (WHERE status = 'ok'), 0) AS ok_output_tokens, "
            "COALESCE(SUM(cache_read_tokens) FILTER (WHERE status = 'ok'), 0) AS ok_cache_read_tokens, "
            "COALESCE(SUM(cache_creation_tokens) FILTER (WHERE status = 'ok'), 0) AS ok_cache_creation_tokens, "
            "COALESCE(MAX(input_tokens + cache_read_tokens + cache_creation_tokens), 0) AS max_input_tokens, "
            "COUNT(*) FILTER (WHERE status = 'error' AND error_type = ANY(:format_failure_types)) "
            "AS format_failures "
            f"FROM llm_calls WHERE {where} "
            "GROUP BY 1, 2, 3, 4 "
            "ORDER BY 1, 2, 4"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        folded: dict[tuple[str, str | None], dict[str, Any]] = {}
        for r in rows:
            entry = folded.setdefault(
                (r["workload"], r["purpose"]),
                {
                    "workload": r["workload"],
                    "purpose": r["purpose"],
                    "calls": 0,
                    "ok_calls": 0,
                    "fallbacks": 0,
                    "cost_usd": 0.0,
                    "fallback_cost_usd": 0.0,
                    "max_input_tokens": 0,
                    "format_failures": 0,
                    "models": [],
                    "_by_model": {},
                },
            )
            entry["calls"] += int(r["calls"])
            entry["ok_calls"] += int(r["ok_calls"])
            entry["fallbacks"] += int(r["ok_fallback_calls"])
            entry["cost_usd"] += float(r["cost_usd"])
            entry["fallback_cost_usd"] += float(r["fallback_cost_usd"])
            entry["max_input_tokens"] = max(entry["max_input_tokens"], int(r["max_input_tokens"]))
            entry["format_failures"] += int(r["format_failures"])
            if r["model"] is not None and r["model"] not in entry["models"]:
                entry["models"].append(r["model"])
            requested = r["requested"]
            if requested is not None:
                bucket = entry["_by_model"].setdefault(
                    requested,
                    {
                        "model": requested,
                        "ok_calls": 0,
                        "ok_fallback_calls": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cache_read_tokens": 0,
                        "cache_creation_tokens": 0,
                        "ok_input_tokens": 0,
                        "ok_output_tokens": 0,
                        "ok_cache_read_tokens": 0,
                        "ok_cache_creation_tokens": 0,
                        "cost_usd": 0.0,
                        "fallback_cost_usd": 0.0,
                    },
                )
                bucket["ok_calls"] += int(r["ok_calls"])
                bucket["ok_fallback_calls"] += int(r["ok_fallback_calls"])
                bucket["input_tokens"] += int(r["input_tokens"])
                bucket["output_tokens"] += int(r["output_tokens"])
                bucket["cache_read_tokens"] += int(r["cache_read_tokens"])
                bucket["cache_creation_tokens"] += int(r["cache_creation_tokens"])
                for kind in ("input", "output", "cache_read", "cache_creation"):
                    bucket[f"ok_{kind}_tokens"] += int(r[f"ok_{kind}_tokens"])
                bucket["cost_usd"] += float(r["cost_usd"])
                bucket["fallback_cost_usd"] += float(r["fallback_cost_usd"])
        for entry in folded.values():
            entry["models"].sort()
            entry["by_model"] = list(entry.pop("_by_model").values())
        return list(folded.values())

    def token_mix(
        self, *, workload: str, since: datetime | None, long_prompt_tokens: int | None
    ) -> list[dict[str, Any]]:
        clauses = ["workload = :workload"]
        params: dict[str, Any] = {"workload": workload}
        if since is not None:
            clauses.append("created_at >= :since")
            params["since"] = since
        long_prompt = "FALSE"
        if long_prompt_tokens is not None:
            long_prompt = "input_tokens + cache_read_tokens + cache_creation_tokens > :long_prompt_tokens"
            params["long_prompt_tokens"] = long_prompt_tokens
        batch = (
            "COALESCE(CASE WHEN jsonb_typeof(priced_as->'batch_multiplier') = 'number' "
            "THEN (priced_as->>'batch_multiplier')::numeric END, 1) < 1"
        )
        filters = {
            "": "TRUE",
            "long_prompt_": long_prompt,
            "batch_": batch,
            "batch_long_prompt_": f"({batch}) AND ({long_prompt})",
        }
        sums = ", ".join(
            f"COALESCE(SUM({column}) FILTER (WHERE {condition}), 0) AS {prefix}{column}"
            for prefix, condition in filters.items()
            for column in _TOKEN_COLUMNS
        )
        sql = (
            f"SELECT {_ROUTE_PURPOSE} AS purpose, COUNT(*) AS calls, COUNT(*) FILTER (WHERE status = 'ok') AS ok_calls, "
            f"COALESCE(SUM(cost_usd), 0) AS cost_usd, {sums} "
            f"FROM llm_calls WHERE {' AND '.join(clauses)} GROUP BY 1 ORDER BY 1"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [
            {
                key: value if key == "purpose" else float(value) if key == "cost_usd" else int(value)
                for key, value in row.items()
            }
            for row in rows
        ]

    def scrub_user_identity(self, user_id: str) -> int:
        """Drop the identity columns from every row this user's id appears
        on, keeping the spend itself.

        The account purge (``app/api/users.py``) reaches rows a session
        delete cannot: a builder turn or an extraction run has a
        ``user_id`` and no ``session_id`` at all. Returns the number of
        rows changed.
        """
        if not user_id:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE llm_calls SET user_id = NULL, session_id = NULL, turn_id = NULL WHERE user_id = :uid"),
                {"uid": user_id},
            )
        return result.rowcount or 0

    def prune_older_than(self, days: int) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM llm_calls WHERE created_at < :cutoff"), {"cutoff": cutoff})
        return result.rowcount or 0

    def count(self) -> int:
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text("SELECT COUNT(*) FROM llm_calls")).scalar() or 0)

    def first_span_for_agent_run(self, agent_run_id: str) -> tuple[str, str] | None:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT c.trace_id, c.span_id FROM agent_runs a JOIN llm_calls c ON c.session_id = a.session_id "
                    "WHERE a.id = :id AND c.trace_id IS NOT NULL AND c.span_id IS NOT NULL "
                    "ORDER BY c.created_at LIMIT 1"
                ),
                {"id": agent_run_id},
            ).first()
        return (str(found[0]), str(found[1])) if found is not None else None

    # ------------------------------------------------ per-run spend cap

    def session_cost_usd(self, session_id: str) -> float:
        """Total priced spend recorded for one chat session.

        The broker's per-run budget check (agent execution profiles, §E of
        the 2026-09-23 autonomous-coding-agents design) calls this before
        every completion of a session whose agent sets ``run_budget_usd``,
        so it is one aggregate over ``idx_llm_calls_session_time`` and
        nothing more. Rows still buffered in the broker's accumulator are
        not here yet; the caller adds those.
        """
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls WHERE session_id = :s"),
                {"s": session_id},
            ).scalar()
        return float(value or 0)

    def cost_usd_since(
        self,
        *,
        workload: str,
        purposes: Sequence[str],
        since: datetime,
        subject_id: str | None = None,
        conn: Connection | None = None,
    ) -> float:
        stmt = sa.text(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls "
            "WHERE workload = :workload AND purpose = ANY(:purposes) AND created_at >= :since "
            "AND (CAST(:subject_id AS TEXT) IS NULL OR subject_id = :subject_id)"
        )
        params = {"workload": workload, "purposes": list(purposes), "since": since, "subject_id": subject_id}
        if conn is not None:
            return float(conn.execute(stmt, params).scalar() or 0)
        with self._engine.connect() as own:
            value = own.execute(stmt, params).scalar()
        return float(value or 0)

    def cost_usd_by_job(self, job_ids: Sequence[str], *, since: datetime) -> dict[str, float]:
        if not job_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT job_id, COALESCE(SUM(cost_usd), 0) AS cost FROM llm_calls "
                    "WHERE job_id = ANY(:job_ids) AND created_at >= :since GROUP BY job_id"
                ),
                {"job_ids": list(job_ids), "since": since},
            ).all()
        return {str(job_id): float(cost or 0) for job_id, cost in rows}

    def purpose_totals_since(self, *, workload: str, purpose: str, run_id: str, since: datetime) -> dict[str, Any]:
        stmt = sa.text(
            "SELECT COUNT(*) AS calls, COUNT(*) FILTER (WHERE status <> 'ok') AS failed, "
            "COALESCE(SUM(input_tokens + cache_read_tokens + cache_creation_tokens), 0) AS input_tokens, "
            "COALESCE(SUM(output_tokens), 0) AS output_tokens, COALESCE(SUM(cost_usd), 0) AS cost_usd, "
            "array_remove(array_agg(DISTINCT model_response), NULL) AS models FROM llm_calls "
            "WHERE workload = :workload AND purpose = :purpose AND job_id = :run_id AND created_at >= :since"
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt, {"workload": workload, "purpose": purpose, "run_id": run_id, "since": since}).one()
        return {
            "calls": int(row.calls),
            "failed": int(row.failed),
            "input_tokens": int(row.input_tokens),
            "output_tokens": int(row.output_tokens),
            "cost_usd": float(row.cost_usd),
            "models": list(row.models or []),
        }

    def run_totals(self, *, workload: str, purpose: str, run_id: str, since: datetime) -> dict[str, Any]:
        stmt = sa.text(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(cost_usd), 0) AS cost_usd FROM llm_calls "
            "WHERE workload = :workload AND created_at >= :since AND purpose = :purpose AND job_id = :run_id"
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt, {"workload": workload, "purpose": purpose, "run_id": run_id, "since": since}).one()
        return {"calls": int(row.calls), "cost_usd": float(row.cost_usd)}

    def mean_cost_usd_per_subject_since(
        self, *, workload: str, purposes: Sequence[str], since: datetime
    ) -> float | None:
        stmt = sa.text(
            "SELECT SUM(cost_usd) / NULLIF(COUNT(DISTINCT subject_id), 0) FROM llm_calls "
            "WHERE workload = :workload AND purpose = ANY(:purposes) AND created_at >= :since "
            "AND subject_id IS NOT NULL"
        )
        with self._engine.connect() as conn:
            value = conn.execute(stmt, {"workload": workload, "purposes": list(purposes), "since": since}).scalar()
        return float(value) if value is not None else None

    def cost_usd_for_memory_checks_since(self, *, purposes: Sequence[str], since: datetime) -> float:
        stmt = sa.text(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls "
            "WHERE created_at >= :since AND ("
            "(workload = 'corporate_memory' AND purpose = ANY(:purposes)) "
            "OR session_id IN (SELECT session_id FROM memory_check_attempts WHERE created_at >= :since))"
        )
        with self._engine.connect() as conn:
            value = conn.execute(stmt, {"purposes": list(purposes), "since": since}).scalar()
        return float(value or 0)

    def memory_check_cost_ceilings(self, *, since: datetime, grade_purpose: str) -> dict[str, float]:
        stmt = sa.text(
            "SELECT "
            "(SELECT COALESCE(MAX(per_session.cost), 0) FROM ("
            "SELECT SUM(cost_usd) AS cost FROM llm_calls WHERE created_at >= :since AND session_id IN "
            "(SELECT session_id FROM memory_check_attempts WHERE created_at >= :since AND status <> 'running') "
            "GROUP BY session_id) AS per_session) AS attempt, "
            "(SELECT COALESCE(MAX(cost_usd), 0) FROM llm_calls "
            "WHERE created_at >= :since AND workload = 'corporate_memory' AND purpose = :grade) AS grade"
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt, {"since": since, "grade": grade_purpose}).one()
        return {"attempt": float(row.attempt or 0), "grade": float(row.grade or 0)}

    def memory_check_attempt_mean_cost(self, *, since: datetime) -> float:
        stmt = sa.text(
            "SELECT COALESCE(AVG(per_session.cost), 0) FROM ("
            "SELECT SUM(cost_usd) AS cost FROM llm_calls WHERE created_at >= :since AND session_id IN "
            "(SELECT session_id FROM memory_check_attempts WHERE created_at >= :since AND status <> 'running') "
            "GROUP BY session_id) AS per_session"
        )
        with self._engine.connect() as conn:
            value = conn.execute(stmt, {"since": since}).scalar()
        return float(value or 0)

    def memory_check_costs_finished_since(self, *, since: datetime, skip_reason: str) -> list[float]:
        stmt = sa.text(
            "SELECT COALESCE(SUM(c.cost_usd), 0) AS cost FROM memory_check_attempts a "
            "LEFT JOIN llm_calls c ON c.session_id = a.session_id "
            "WHERE a.finished_at >= :since AND (a.detail ->> 'reason') IS DISTINCT FROM CAST(:skip AS TEXT) "
            "GROUP BY a.session_id"
        )
        with self._engine.connect() as conn:
            return [float(row.cost or 0) for row in conn.execute(stmt, {"since": since, "skip": skip_reason})]

    # ------------------------------------------------ conversation export

    def totals_for_sessions(self, session_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Per-session ledger totals for the conversation-corpus export
        (design 2026-09-08 §3.12) -- one round trip for a whole page of
        sessions. A session absent from the returned dict has NO ``llm_calls``
        row at all; that absence is what tells the export builder to fall back
        to ``chat_messages`` token columns (``cost_status='transcript'``)
        rather than report a silent zero.

        ``primary_model``/``provider`` are the (model, provider) pair with the
        most calls for the session -- a second grouped query rather than
        folding a mode into the first, because Postgres has no built-in mode()
        aggregate and a window-function tiebreak reads far clearer as its own
        statement.
        """
        if not session_ids:
            return {}
        ids = list(session_ids)
        totals_sql = """
            SELECT session_id,
                   COUNT(*) FILTER (WHERE status = 'ok') AS llm_run_count,
                   COALESCE(SUM(input_tokens), 0) AS total_prompt_tokens,
                   COALESCE(SUM(output_tokens), 0) AS total_completion_tokens,
                   COALESCE(SUM(cache_read_tokens), 0) AS llm_cache_read_tokens,
                   COALESCE(SUM(cache_creation_tokens), 0) AS llm_cache_creation_tokens,
                   COALESCE(SUM(cost_usd), 0) AS total_cost
            FROM llm_calls
            WHERE session_id = ANY(:session_ids)
            GROUP BY session_id
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(totals_sql), {"session_ids": ids}).mappings().all()

        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out[r["session_id"]] = {
                "llm_run_count": int(r["llm_run_count"]),
                "total_prompt_tokens": int(r["total_prompt_tokens"]),
                "total_completion_tokens": int(r["total_completion_tokens"]),
                "llm_cache_read_tokens": int(r["llm_cache_read_tokens"]),
                "llm_cache_creation_tokens": int(r["llm_cache_creation_tokens"]),
                "total_cost": float(r["total_cost"]),
                "primary_model": None,
                "provider": None,
            }
        if not out:
            return out

        primary_sql = """
            SELECT session_id, model, provider FROM (
                SELECT session_id,
                       COALESCE(model_response, model_requested) AS model,
                       provider,
                       COUNT(*) AS n,
                       ROW_NUMBER() OVER (
                           PARTITION BY session_id ORDER BY COUNT(*) DESC
                       ) AS rn
                FROM llm_calls
                WHERE session_id = ANY(:session_ids) AND status = 'ok'
                GROUP BY session_id, COALESCE(model_response, model_requested), provider
            ) ranked WHERE rn = 1
        """
        with self._engine.connect() as conn:
            primary_rows = conn.execute(sa.text(primary_sql), {"session_ids": ids}).mappings().all()
        for r in primary_rows:
            if r["session_id"] in out:
                out[r["session_id"]]["primary_model"] = r["model"]
                out[r["session_id"]]["provider"] = r["provider"]
        return out

    def statuses_for_sessions(self, session_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """Per-session run status for the conversation-corpus export: the
        most recent call's ``status`` and the distinct ``error_type``s seen,
        for sessions that have at least one ``llm_calls`` row.

        ``has_error`` is every status that is not ``ok`` -- an ``error`` row
        and an ``incomplete`` one (a stream the model never finished) are
        both answers something went wrong with, which is the question the
        corpus's ``has_error`` exists to answer.

        ``error_count`` and ``incomplete_count`` come back beside it because
        one caller has to tell the two apart: a CANCELLED conversation ends
        with an incomplete call BY CONSTRUCTION (the person stopped the
        stream), and calling that an error would file every cancel as a
        failure -- while a real error earlier in the same session still has
        to survive (#2365 review).
        """
        if not session_ids:
            return {}
        sql = """
            SELECT session_id,
                   (array_agg(status ORDER BY created_at DESC))[1] AS last_run_status,
                   bool_or(status <> 'ok') AS has_error,
                   COUNT(*) FILTER (WHERE status = 'error') AS error_count,
                   COUNT(*) FILTER (WHERE status = 'incomplete') AS incomplete_count,
                   array_remove(array_agg(DISTINCT error_type), NULL) AS error_types
            FROM llm_calls
            WHERE session_id = ANY(:session_ids)
            GROUP BY session_id
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"session_ids": list(session_ids)}).mappings().all()
        return {
            r["session_id"]: {
                "last_run_status": r["last_run_status"],
                "has_error": bool(r["has_error"]),
                "error_count": int(r["error_count"] or 0),
                "incomplete_count": int(r["incomplete_count"] or 0),
                "error_types": sorted(r["error_types"] or []),
            }
            for r in rows
        }

    def latest_turn_model(self, *, workload: str, without_agent: bool = False) -> dict[str, Any] | None:
        clauses = [
            "workload = :workload",
            "status = 'ok'",
            "turn_id IS NOT NULL",
            f"(purpose IS NULL OR purpose NOT IN ({_OWNER_ONLY_PURPOSES_SQL}))",
        ]
        if without_agent:
            clauses.append("agent_id IS NULL")
        where = " AND ".join(clauses)
        sql = f"""
            WITH latest AS (
                SELECT turn_id FROM llm_calls WHERE {where}
                ORDER BY created_at DESC, id DESC LIMIT 1
            )
            SELECT COALESCE(model_response, model_requested) AS model,
                   COUNT(*) AS calls,
                   MAX(created_at) AS created_at
            FROM llm_calls
            WHERE {where} AND turn_id = (SELECT turn_id FROM latest)
            GROUP BY 1
            ORDER BY SUM(
                COALESCE(input_tokens, 0) + COALESCE(cache_read_tokens, 0)
                + COALESCE(cache_creation_tokens, 0) + COALESCE(output_tokens, 0)
            ) DESC, calls DESC, model
            LIMIT 1
        """
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(sql), {"workload": workload}).mappings().first()
        if not row:
            return None
        out = dict(row)
        out["calls"] = int(out["calls"])
        if out.get("created_at") is not None:
            out["created_at"] = out["created_at"].astimezone(UTC).isoformat()
        return out
