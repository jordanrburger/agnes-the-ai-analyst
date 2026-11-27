from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, NoReturn

from src.workflows import data_sources
from src.workflows.actions.errors import ActionRefused
from src.workflows.dsl import DEFAULT_STEP_QUERIES, DEFAULT_STEP_ROWS

logger = logging.getLogger(__name__)

ENV = "AGNES_STEP_DATA"
QUERY_TOOL = "query_tables"
SEARCH_TOOL = "search_collection"
READ_TOOL = "read_collection_file"
TOOLS = (QUERY_TOOL, SEARCH_TOOL, READ_TOOL)
LOG_KEY = "_agnes_data_reads"
MAX_QUERY_ROWS = 1000
MAX_QUERY_BYTES = 256 * 1024
MAX_SEARCH_RESULTS = 10
MAX_READ_CHARS = 20_000
MAX_LOGGED_TEXT = 4000
_BINDING = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")


class StepDataRefused(Exception):
    def __init__(self, message: str, code: str, status: int = 403):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def declared(body: Mapping[str, Any]) -> dict[str, Any] | None:
    data = body.get("data")
    if not isinstance(data, Mapping):
        return None
    tables = [str(t) for t in data.get("tables") or [] if isinstance(t, str)]
    collections = [m.group(1) for c in data.get("collections") or [] if (m := _BINDING.match(str(c)))]
    if not tables and not collections:
        return None
    return {"tables": tables, "collections": collections}


def limits(body: Mapping[str, Any]) -> dict[str, int]:
    raw = body.get("budget")
    budget: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    queries = budget.get("queries")
    rows = budget.get("rows")
    return {
        "queries": int(queries) if isinstance(queries, int) and not isinstance(queries, bool) else DEFAULT_STEP_QUERIES,
        "rows": int(rows) if isinstance(rows, int) and not isinstance(rows, bool) else DEFAULT_STEP_ROWS,
    }


def pinned_scope(body: Mapping[str, Any], step: str, pins: Mapping[str, Any]) -> dict[str, Any] | str | None:
    wanted = declared(body)
    if wanted is None:
        return None
    tables: list[str] = []
    if wanted["tables"]:
        pinned = (pins.get("tables") or {}).get(step)
        if not isinstance(pinned, list):
            return f"the tables of step {step} were not pinned when the workflow was activated; activate it again"
        by_id = {data_sources.table_id_of(str(identity)): str(identity) for identity in pinned}
        missing = sorted(set(wanted["tables"]) - set(by_id))
        if missing:
            return (
                f"{', '.join(missing)} of step {step} was not pinned when the workflow was activated; activate it again"
            )
        tables = [by_id[table] for table in wanted["tables"]]
    collections: dict[str, str] = {}
    pinned_collections = pins.get("collections") or {}
    for binding in wanted["collections"]:
        value = pinned_collections.get(binding)
        if not isinstance(value, str) or not value:
            return f"the collection {binding} was not pinned when the workflow was activated; activate it again"
        collections[binding] = value
    return {"tables": tables, "collections": collections, **limits(body)}


def changed_tables(scope: Mapping[str, Any]) -> list[str]:
    from src.repositories import table_registry_repo
    from src.table_registry_read_scope import table_registry_read_scope

    changed: list[str] = []
    with table_registry_read_scope():
        registry = table_registry_repo()
        for identity in scope.get("tables") or []:
            table_id = data_sources.table_id_of(str(identity))
            row = registry.get(table_id)
            if row is None or data_sources._identity(table_id, row) != identity:
                changed.append(table_id)
    return changed


def sandbox_env(scope: Mapping[str, Any] | None) -> dict[str, str]:
    if not scope:
        return {}
    try:
        described = describe(scope)
    except Exception:
        logger.warning("workflow step data: the step's tables and collections could not be described", exc_info=True)
        described = {
            "tables": [{"name": data_sources.table_id_of(str(t))} for t in scope.get("tables") or []],
            "collections": [{"id": c, "binding": b} for b, c in (scope.get("collections") or {}).items()],
            "limits": {"queries": int(scope.get("queries") or 0), "rows": int(scope.get("rows") or 0)},
        }
    return {ENV: json.dumps(described, separators=(",", ":"))}


def describe(scope: Mapping[str, Any]) -> dict[str, Any]:
    from src.repositories import file_corpora_repo, table_registry_repo
    from src.table_registry_read_scope import table_registry_read_scope

    tables: list[dict[str, Any]] = []
    with table_registry_read_scope():
        registry = table_registry_repo()
        for identity in scope.get("tables") or []:
            table_id = data_sources.table_id_of(str(identity))
            row = registry.get(table_id) or {}
            entry: dict[str, Any] = {"name": table_id}
            if row.get("name") and row.get("name") != table_id:
                entry["label"] = str(row["name"])[:200]
            if row.get("description"):
                entry["description"] = str(row["description"])[:300]
            tables.append(entry)
    collections: list[dict[str, Any]] = []
    corpora = file_corpora_repo()
    for binding, collection_id in (scope.get("collections") or {}).items():
        row = corpora.get(collection_id) or {}
        entry = {"id": collection_id, "binding": binding}
        if row.get("name"):
            entry["label"] = str(row["name"])[:200]
        collections.append(entry)
    return {
        "tables": tables,
        "collections": collections,
        "limits": {"queries": int(scope.get("queries") or 0), "rows": int(scope.get("rows") or 0)},
    }


@dataclass(frozen=True)
class StepSession:
    session_id: str
    owner_user_id: str
    scope: dict[str, Any]


def session_for(principal: Any) -> StepSession:
    from app.auth.session_principal import AgentPrincipal
    from src.workflows.agent_claims import StepClaimRevoked, claim_for_session_id, live_refusal

    if not isinstance(principal, AgentPrincipal) or not principal.action_mode or not principal.session_id:
        raise StepDataRefused("only the agent of a running workflow step reads its data here", "not_a_workflow_step")
    try:
        claim = claim_for_session_id(principal.session_id)
    except StepClaimRevoked as exc:
        raise StepDataRefused(f"this workflow step can no longer read data ({exc.code})", exc.code) from exc
    if claim is None:
        raise StepDataRefused("only the agent of a running workflow step reads its data here", "not_a_workflow_step")
    refusal = live_refusal(claim)
    if refusal is not None:
        raise StepDataRefused(f"this workflow step can no longer read data ({refusal})", refusal)
    if not claim.data:
        raise StepDataRefused("this workflow step names no Agnes data", "no_step_data")
    return StepSession(principal.session_id, claim.owner_user_id, dict(claim.data))


def usage(session: StepSession) -> dict[str, int]:
    from src.repositories import agent_runs_repo

    reads = agent_runs_repo().step_data_reads(session.session_id)
    if reads is None:
        raise StepDataRefused("the run of this step could not be found", "step_run_missing", 409)
    return {"queries_used": len(reads), "rows_used": sum(int(read.get("rows") or 0) for read in reads)}


def _limits_view(session: StepSession, used: Mapping[str, int]) -> dict[str, int]:
    return {"queries": int(session.scope["queries"]), "rows": int(session.scope["rows"]), **used}


def _room(session: StepSession) -> dict[str, int]:
    used = usage(session)
    if used["queries_used"] >= int(session.scope["queries"]):
        raise StepDataRefused(
            f"this step has run all {session.scope['queries']} queries and searches it may; answer with what you have",
            "query_limit_reached",
            429,
        )
    left = int(session.scope["rows"]) - used["rows_used"]
    if left <= 0:
        raise StepDataRefused(
            f"this step has read all {session.scope['rows']} rows it may; answer with what you have",
            "row_limit_reached",
            429,
        )
    return {**used, "rows_left": left}


def _record(session: StepSession, entry: dict[str, Any]) -> dict[str, int]:
    from src.repositories import agent_runs_repo

    entry = {**entry, "at": datetime.now(UTC).isoformat()}
    recorded = agent_runs_repo().record_step_data_read(
        session.session_id,
        entry,
        max_queries=int(session.scope["queries"]),
        max_rows=int(session.scope["rows"]),
    )
    if recorded is None:
        raise StepDataRefused("the run of this step could not be found", "step_run_missing", 409)
    if not recorded:
        raise StepDataRefused("this step reached its limit of queries or rows", "query_limit_reached", 429)
    return usage(session)


def _refuse_logged(
    session: StepSession, entry: dict[str, Any], message: str, code: str, status: int = 403, outcome: str = "refused"
) -> NoReturn:
    _record(session, {**entry, "rows": 0, "outcome": outcome, "error": message[:500]})
    raise StepDataRefused(message, code, status)


def _owner(session: StepSession) -> dict[str, Any]:
    try:
        return data_sources.owner_user(session.owner_user_id)
    except ActionRefused as exc:
        raise StepDataRefused(exc.message, exc.code) from exc


def _http_text(exc: Any) -> str:
    detail = getattr(exc, "detail", exc)
    if isinstance(detail, Mapping):
        return str(detail.get("message") or detail.get("reason") or detail)[:300]
    return str(detail)[:300]


def run_query(session: StepSession, sql: str) -> dict[str, Any]:
    from fastapi import HTTPException

    room = _room(session)
    entry: dict[str, Any] = {"kind": "query", "sql": str(sql or "")[:MAX_LOGGED_TEXT], "sources": []}
    problem = data_sources.static_sql_problem(sql)
    if problem is not None:
        _refuse_logged(session, entry, problem, "sql_refused", 400)
    max_rows = min(MAX_QUERY_ROWS, room["rows_left"])
    try:
        result, table_ids = data_sources.run_named_query(
            str(sql).strip(),
            list(session.scope.get("tables") or []),
            _owner(session),
            max_rows=max_rows,
            max_bytes=MAX_QUERY_BYTES,
        )
    except ActionRefused as exc:
        _refuse_logged(session, entry, exc.message, exc.code)
    except HTTPException as exc:
        _refuse_logged(session, entry, f"the query was refused: {_http_text(exc)}", "query_refused", 400)
    except StepDataRefused:
        raise
    except Exception:
        logger.warning("workflow step data: a query of session %s failed", session.session_id, exc_info=True)
        _refuse_logged(session, entry, "the query could not run", "query_failed", 502, "failed")
    shaped = data_sources.shape_query_result(result, table_ids, max_rows=max_rows, max_bytes=MAX_QUERY_BYTES)
    used = _record(
        session,
        {
            **entry,
            "sources": shaped["sources"],
            "rows": shaped["row_count"],
            "truncated": shaped["truncated"],
            "outcome": "ok",
        },
    )
    return {**shaped, "limits": _limits_view(session, used)}


def _collection(session: StepSession, given: str) -> str:
    collections: Mapping[str, str] = session.scope.get("collections") or {}
    if given in collections.values():
        return given
    if given in collections:
        return collections[given]
    named = ", ".join(sorted(collections.values())) or "none"
    raise StepDataRefused(f"{given!r} is not a collection this step names; it names {named}", "collection_not_named")


def search(session: StepSession, collection: str, query: str, top_k: int) -> dict[str, Any]:
    from app.auth.elevation import run_unnarrowed
    from src.ingest.retrieval import SearchQueryTooBroad

    collection_id = _collection(session, collection)
    room = _room(session)
    text = str(query or "").strip()
    entry: dict[str, Any] = {
        "kind": "search",
        "collection": collection_id,
        "query": text[:MAX_LOGGED_TEXT],
        "sources": [f"collection:{collection_id}"],
    }
    if not text or len(text) > data_sources.MAX_SEARCH_CHARS:
        _refuse_logged(
            session, entry, f"give search words, at most {data_sources.MAX_SEARCH_CHARS} characters", "bad_search", 400
        )
    k = max(1, min(int(top_k or data_sources.DEFAULT_TOP_K), MAX_SEARCH_RESULTS, room["rows_left"]))
    owner = _owner(session)
    if not data_sources.owner_can_read_collection(owner["id"], collection_id):
        _refuse_logged(
            session, entry, "the workflow owner can no longer read this collection", "collection_not_readable"
        )
    try:
        results = run_unnarrowed(
            lambda: data_sources.search_collection(owner["id"], collection_id, text, k, with_file_id=True)
        )
    except ActionRefused as exc:
        _refuse_logged(session, entry, exc.message, exc.code)
    except SearchQueryTooBroad as exc:
        _refuse_logged(
            session, entry, f"the search is too broad ({exc.reason}); use more specific words", "search_too_broad", 400
        )
    used = _record(session, {**entry, "rows": len(results), "outcome": "ok"})
    return {"results": results, "sources": entry["sources"], "limits": _limits_view(session, used)}


async def read_file(session: StepSession, collection: str, file_id: str, offset: int) -> dict[str, Any]:
    from fastapi import HTTPException
    from starlette.concurrency import run_in_threadpool

    from app.api.collections import preview_file
    from app.auth.elevation import run_unnarrowed_async

    collection_id = _collection(session, collection)
    await run_in_threadpool(_room, session)
    entry: dict[str, Any] = {
        "kind": "read",
        "collection": collection_id,
        "file": str(file_id or "")[:200],
        "sources": [f"collection:{collection_id}"],
    }
    owner = await run_in_threadpool(_owner, session)
    readable = await run_in_threadpool(data_sources.owner_can_read_collection, owner["id"], collection_id)
    if not readable:
        await run_in_threadpool(
            _refuse_logged,
            session,
            entry,
            "the workflow owner can no longer read this collection",
            "collection_not_readable",
        )
    try:
        page = await run_unnarrowed_async(
            lambda: preview_file(
                collection_id, str(file_id), offset=max(0, int(offset or 0)), limit=MAX_READ_CHARS, user=owner
            )
        )
    except HTTPException as exc:
        await run_in_threadpool(
            _refuse_logged, session, entry, f"the file cannot be read: {_http_text(exc)}", "file_not_readable", 404
        )
        raise
    shown = {
        key: page.get(key)
        for key in (
            "file_id",
            "filename",
            "kind",
            "text",
            "truncated",
            "offset",
            "next_offset",
            "total_chars",
            "reason",
        )
    }
    used = await run_in_threadpool(_record, session, {**entry, "rows": 1, "outcome": "ok"})
    return {**shown, "sources": entry["sources"], "limits": _limits_view(session, used)}


def logged_reads(outcome: Any) -> list[dict[str, Any]]:
    if isinstance(outcome, str):
        try:
            outcome = json.loads(outcome)
        except ValueError:
            return []
    reads = outcome.get(LOG_KEY) if isinstance(outcome, Mapping) else None
    if not isinstance(reads, list):
        return []
    return [dict(read) for read in reads if isinstance(read, Mapping)]


def _found_something(read: Mapping[str, Any]) -> bool:
    rows = read.get("rows")
    return read.get("outcome") == "ok" and isinstance(rows, int) and rows > 0


def _counted(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def nothing_found(step: str, body: Mapping[str, Any], outcome: Any) -> tuple[str, dict[str, int]] | None:
    wanted = declared(body)
    if wanted is None:
        return None
    reads = logged_reads(outcome)
    if any(_found_something(read) for read in reads):
        return None
    kinds = {kind: sum(1 for read in reads if read.get("kind") == kind) for kind in ("search", "query", "read")}
    refused = sum(1 for read in reads if read.get("outcome") != "ok")
    counts = {"searches": kinds["search"], "queries": kinds["query"], "file_reads": kinds["read"], "refused": refused}
    if not reads and body.get("tools"):
        return None
    if not reads:
        return (
            f"The agent of step {step} answered without reading any of the step's data, so the run stopped here "
            "instead of going on as if it had data. Check that the step's tables and collections hold what the "
            "task needs.",
            counts,
        )
    found = []
    if kinds["search"]:
        found.append(_counted(kinds["search"], "search found no passages", "searches found no passages"))
    if kinds["query"]:
        found.append(_counted(kinds["query"], "query returned no rows", "queries returned no rows"))
    if kinds["read"]:
        found.append(_counted(kinds["read"], "file could not be read", "files could not be read"))
    refusal = f" ({_counted(refused, 'read was', 'reads were')} refused)" if refused else ""
    hint = (
        " A collection of CSV, XLSX or Parquet files has no passages to search: Agnes turns those files into tables, "
        "so list them under the step's data.tables instead."
        if kinds["search"] and wanted["collections"]
        else " Check that the step reads the right data."
    )
    return (
        f"The agent of step {step} found nothing in its data: {', '.join(found)}{refusal}. The run stopped here "
        f"instead of going on as if it had data.{hint}",
        counts,
    )


def run_view(outcome: Any, scope_limits: Mapping[str, int] | None) -> dict[str, Any] | None:
    entries = logged_reads(outcome)
    if not entries:
        return None
    view: dict[str, Any] = {"data_reads": entries}
    if scope_limits:
        view["data_limits"] = {
            "queries": int(scope_limits["queries"]),
            "rows": int(scope_limits["rows"]),
            "queries_used": len(entries),
            "rows_used": sum(int(read.get("rows") or 0) for read in entries),
        }
    return view
