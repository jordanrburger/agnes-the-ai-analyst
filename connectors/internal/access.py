"""Per-request scoped query execution for the ``internal`` data source.

Architecture: open ``system.duckdb`` read-only, build a temporary view per
referenced internal table with RBAC applied as a WHERE clause, execute the
user's SQL inside that scope, return rows.

RBAC model:
- Admin (per ``is_user_admin``) sees the table unscoped — no WHERE clause.
- Everyone else gets a single-row-filter projection. The filter column is
  hard-coded per table (``INTERNAL_TABLES``) and the filter value comes
  from the auth-resolved user object — never from user-supplied SQL.

SQL-injection considerations:
- The temp-view DDL interpolates a literal string for the filter value.
- ``username`` for ``usage_*`` is the local-part of an email; we enforce
  the same regex used by the session-file path (alnums + ``._-``) before
  interpolation.
- ``user_id`` for ``audit_log`` is a UUID; we validate the regex before
  interpolation.
- The user's SELECT itself is gated by the same SELECT-only validator the
  ``/api/query`` endpoint uses (denylist of write/DDL keywords + file
  functions). That validator runs in the API layer.
"""

from __future__ import annotations

import logging
import math
import re
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import duckdb

from src.duckdb_sql_lexer import duckdb_lex
from src.issue_participants import participants_on
from src.issue_privacy import AUDIT_RIGHT, TRANSCRIPT_RIGHT, restricted_page_sql
from src.observability.llm_error_reason import REASONS as LLM_ERROR_REASONS
from src.query_deadline import arm_query_deadline, interrupted_reason, query_cancelled
from src.request_memo import without_request_memo
from src.result_rows import cursor_rows
from src.session_analysis.failure_issues import SOURCE_SURFACE as SESSION_ANALYSIS_SURFACE
from src.sql_ident import quote_ident
from src.sql_masking import strip_one_trailing_semicolon, terminate_subquery_body

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Internal-table registry — single source of truth
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InternalTable:
    """One internal table mapping.

    Fields:
        registry_id:    the value used in ``table_registry.id`` and what
                        analysts type in SQL (``SELECT * FROM <registry_id>``)
        source_table:   the underlying physical table in ``system.duckdb``
        filter_column:  the column on ``source_table`` carrying the per-row
                        owner. Used for the non-admin scoping clause. ``None``
                        when ``filter_kind='admin_only'`` — there is no
                        per-row owner column on that table at all.
        filter_kind:    how to resolve the filter value from the auth user
                        dict — ``'username'`` (email local-part), ``'user_id'``
                        (UUID), or ``'admin_only'``: the table carries no
                        per-row owner (it is operational/operator data, e.g.
                        an extraction run keyed on a connection or an ingest
                        batch keyed on a set of collections, never on a
                        person), so every non-admin caller gets zero rows —
                        see :func:`build_filter_clause`. Do not invent a
                        per-user filter a table's own columns cannot honestly
                        support; admin-only is the deliberate alternative.
        display_name:   human-readable name (also goes into ``table_registry.name``)
        description:    short blurb (catalog UI + ``agnes catalog`` output)
    """

    registry_id: str
    source_table: str
    filter_column: str | None
    filter_kind: str
    display_name: str
    description: str
    legacy_username_column: str | None = None  # backward-compat OR fallback
    # Per-column descriptions served by /api/v2/schema (and therefore
    # `agnes schema`). This text is the ONLY column documentation an LLM
    # gets before writing SQL against the table — keep it factual and
    # disambiguating, not decorative.
    column_descriptions: dict[str, str] = field(default_factory=dict)
    owner_only_rows: str | None = None
    conversation_rows: str | None = None
    conversation_readable: str | None = None
    transcript_derived_rows: str | None = None
    private_rows: str | None = None
    transcript_derived_columns: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()
    participant_rows: str | None = None


_RESTRICTED_ISSUE_PAGES = restricted_page_sql((TRANSCRIPT_RIGHT, AUDIT_RIGHT))
_PARTICIPANT = "<participant>"
_PARTICIPANT_ISSUES = (
    "(SELECT p.issue_id FROM issue_participants p JOIN issue_reports r ON r.id = p.issue_id "
    f"WHERE p.user_id = '{_PARTICIPANT}' AND r.source_surface <> '{SESSION_ANALYSIS_SURFACE}' "
    f"AND NOT COALESCE({restricted_page_sql((TRANSCRIPT_RIGHT, AUDIT_RIGHT), 'r.page_url')}, FALSE))"
)


def _personal_purpose_rows() -> str:
    from src.observability.llm_context import PERSONAL_PURPOSES

    listed = ", ".join("'" + purpose.replace("'", "''") + "'" for purpose in sorted(PERSONAL_PURPOSES))
    return f"CAST(purpose AS VARCHAR) IN ({listed})"


def _owner_only_purpose_rows() -> str:
    from src.observability.llm_context import OWNER_ONLY_PURPOSES

    listed = ", ".join("'" + purpose.replace("'", "''") + "'" for purpose in sorted(OWNER_ONLY_PURPOSES))
    return f"CAST(purpose AS VARCHAR) IN ({listed})"


def _owner_only_audit_rows() -> str:
    from src.audit_events import OWNER_ONLY_ACTIONS

    listed = ", ".join("'" + action.replace("'", "''") + "'" for action in sorted(OWNER_ONLY_ACTIONS))
    return f"CAST(action AS VARCHAR) IN ({listed})"


def _ops_table(name: str, display_name: str, summary: str, columns: dict[str, str]) -> InternalTable:
    return InternalTable(
        registry_id=f"agnes_ops_{name}",
        source_table=f"ops_{name}",
        filter_column=None,
        filter_kind="aggregate",
        display_name=display_name,
        description=(
            f"{summary} Not scoped to the caller; the agnes-ops grant decides who reads it. "
            "Postgres-backed instances only. Server-side only; query with `agnes query`."
        ),
        column_descriptions=columns,
    )


INTERNAL_TABLES: tuple[InternalTable, ...] = (
    InternalTable(
        registry_id="agnes_sessions",
        source_table="usage_session_summary",
        filter_column="user_id",
        filter_kind="user_id",
        display_name="Agnes sessions",
        description=(
            "One row per Claude Code or chat session with activity counters and "
            "summed token usage. You see your own sessions only (an admin sees all from the browser or `agnes init --as-admin`). "
            "Server-side only — query with `agnes query`; there is no local copy."
        ),
        legacy_username_column="username",
        column_descriptions={
            "session_file": "Storage key of the session transcript (`<dir>/<file>.jsonl`; chat sessions use `chat-<id>.jsonl`). Joins to agnes_turns.session_file by basename.",
            "session_id": "The session's UUID as assigned by Claude Code / the chat runtime.",
            "username": "Display identity — the user's full email (legacy rows may carry other key forms). For joins and filters prefer user_id.",
            "user_id": "Canonical owner key (users.id). The row-level filter and all dashboards key on this.",
            "started_at": "Timestamp of the first event in the session.",
            "ended_at": "Timestamp of the last event in the session.",
            "active_seconds": "Seconds with actual activity (gaps between events capped), i.e. hands-on time.",
            "wall_seconds": "ended_at minus started_at — elapsed wall-clock time including idle gaps.",
            "user_messages": "Count of user prompts in the session.",
            "assistant_messages": "Count of assistant turns.",
            "tool_calls": "Total tool invocations.",
            "tool_errors": "Tool invocations that returned an error.",
            "skill_invocations": "Skill (slash-command package) invocations.",
            "subagent_dispatches": "Sub-agent (Task tool) dispatches.",
            "mcp_calls": "MCP tool calls.",
            "slash_commands": "Slash-command invocations.",
            "distinct_tools": "Number of distinct tools used.",
            "distinct_skills": "Number of distinct skills used.",
            "primary_model": "Model that served most of the session's turns.",
            "input_tokens": "Summed uncached input tokens across assistant turns (excludes cache reads/writes).",
            "output_tokens": "Summed output tokens across assistant turns.",
            "cache_read_tokens": "Summed prompt-cache READ tokens (input served from cache; billed far below input_tokens).",
            "cache_creation_tokens": "Summed prompt-cache WRITE tokens (input written into cache; billed above input_tokens).",
            "processor_version": "Version of the usage processor that produced this row (bumps trigger reprocessing).",
            "extracted_at": "When the usage processor last (re)computed this row.",
            "uploaded_at": "When the session file arrived on the server (upload or collector).",
        },
    ),
    InternalTable(
        registry_id="agnes_sessions_everyone",
        source_table="usage_session_summary",
        filter_column="user_id",
        filter_kind="user_id",
        display_name="Agnes sessions of everyone",
        description=(
            "Everyone's Claude Code and chat sessions on this instance, one row per session: who ran it, when, "
            "active time, message and tool counts, main model and summed tokens. Sessions their owner marked "
            "private are left out, except your own. Available only while the `usage_visible_to_everyone` switch "
            "is on; `agnes_sessions` stays your own sessions. "
            "Server-side only — query with `agnes query`; there is no local copy."
        ),
        legacy_username_column="username",
        private_rows=(
            "EXISTS (SELECT 1 FROM private_client_sessions WHERE private_client_sessions.client_session_id IN "
            "(usage_session_summary.session_id, "
            "regexp_replace(regexp_replace(usage_session_summary.session_file, '^.*/', ''), '[.]jsonl$', '')))"
        ),
        columns=(
            "session_id",
            "user_id",
            "username",
            "origin",
            "started_at",
            "ended_at",
            "active_seconds",
            "wall_seconds",
            "user_messages",
            "assistant_messages",
            "tool_calls",
            "tool_errors",
            "skill_invocations",
            "subagent_dispatches",
            "mcp_calls",
            "slash_commands",
            "distinct_tools",
            "distinct_skills",
            "primary_model",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_creation_tokens",
        ),
        column_descriptions={
            "session_id": "The session's UUID as assigned by Claude Code / the chat runtime.",
            "username": "Display identity — the user's full email (legacy rows may carry other key forms). For joins and filters prefer user_id.",
            "user_id": "Who ran the session (users.id). Group and join on this.",
            "origin": "Where the session ran: claude_code, web, slack, …",
            "started_at": "Timestamp of the first event in the session.",
            "ended_at": "Timestamp of the last event in the session.",
            "active_seconds": "Seconds with actual activity (gaps between events capped), i.e. hands-on time.",
            "wall_seconds": "ended_at minus started_at — elapsed wall-clock time including idle gaps.",
            "user_messages": "Count of user prompts in the session.",
            "assistant_messages": "Count of assistant turns.",
            "tool_calls": "Total tool invocations.",
            "tool_errors": "Tool invocations that returned an error.",
            "skill_invocations": "Skill (slash-command package) invocations.",
            "subagent_dispatches": "Sub-agent (Task tool) dispatches.",
            "mcp_calls": "MCP tool calls.",
            "slash_commands": "Slash-command invocations.",
            "distinct_tools": "Number of distinct tools used.",
            "distinct_skills": "Number of distinct skills used.",
            "primary_model": "Model that served most of the session's turns.",
            "input_tokens": "Summed uncached input tokens across assistant turns (excludes cache reads/writes).",
            "output_tokens": "Summed output tokens across assistant turns.",
            "cache_read_tokens": "Summed prompt-cache READ tokens (input served from cache; billed far below input_tokens).",
            "cache_creation_tokens": "Summed prompt-cache WRITE tokens (input written into cache; billed above input_tokens).",
        },
    ),
    InternalTable(
        registry_id="agnes_telemetry",
        source_table="usage_events",
        filter_column="user_id",
        filter_kind="user_id",
        transcript_derived_columns=("cwd", "friction_tags"),
        display_name="Agnes telemetry events",
        description=(
            "One row per tool/skill/sub-agent/MCP/slash-command event from your own "
            "sessions (an admin sees all users from the browser or `agnes init --as-admin`). No token columns — token usage lives "
            "in agnes_sessions (per session) and agnes_turns (per turn). "
            "Server-side only; query with `agnes query`."
        ),
        legacy_username_column="username",
        column_descriptions={
            "session_file": "Storage key of the originating session; join to agnes_sessions.session_file.",
            "session_id": "UUID of the originating session.",
            "username": "Display identity (full email). Prefer user_id for joins and filters.",
            "user_id": "Canonical owner key (users.id); the row-level filter keys on this.",
            "event_uuid": "UUID of the transcript event this row was extracted from.",
            "parent_uuid": "UUID of the parent transcript event (threading).",
            "event_type": "Kind of event: tool_use, slash_command, subagent, mcp_call, chat.message, …",
            "tool_name": "Tool invoked, when event_type is a tool use.",
            "skill_name": "Skill invoked, when applicable.",
            "subagent_type": "Sub-agent type, when the event is a Task dispatch.",
            "command_name": "Slash command, when applicable.",
            "is_error": "True when the invocation returned an error.",
            "source": "Where the invoked item came from: curated | flea | builtin | server.",
            "ref_id": "Marketplace/item reference for the invoked tool or skill, when known.",
            "model": "Model active at the time of the event, when known.",
            "cwd": "Working directory of the session at event time.",
            "occurred_at": "Event timestamp.",
            "friction_tags": "JSON list of detected friction signals for the event (e.g. retries), when any.",
            "processor_version": "Version of the usage processor that produced this row.",
            "extracted_at": "When the usage processor last (re)computed this row.",
        },
    ),
    InternalTable(
        registry_id="agnes_audit",
        source_table="audit_log",
        filter_column="user_id",
        filter_kind="user_id",
        display_name="Agnes audit log",
        description=(
            "Server-side audit trail of your own actions against this Agnes "
            "instance — API calls, queries, syncs, admin operations. You see "
            "your own rows; everyone's rows need the audit log access right on "
            "a full-surface credential (an admin holds it unless the instance "
            "reserves it to named people), except the rows recording what went into "
            "another person's own memory, which only that person sees. "
            "Server-side only; query with `agnes query`."
        ),
        owner_only_rows=_owner_only_audit_rows(),
        column_descriptions={
            "timestamp": "When the action happened.",
            "user_id": "Who performed it (users.id); the row-level filter keys on this.",
            "action": "Dotted action name from the audit catalog (e.g. query.local, session.upload).",
            "resource": "Entity the action touched (e.g. table:<id>, data_package:<id>), when any.",
            "params": "JSON parameters recorded for the action (sanitized).",
            "result": "Outcome: success, denied, error, …",
            "duration_ms": "Server-side duration of the action in milliseconds, when measured.",
            "params_before": "JSON snapshot of the previous state for mutating actions, when recorded.",
            "client_ip": "Caller IP as derived from trusted proxy hops.",
            "client_kind": "Kind of caller credential: web session, PAT, scheduler, …",
            "correlation_id": "Request correlation id for joining related audit rows.",
        },
    ),
    # Postgres-only: `usage_turns` landed after the A3 freeze (Alembic
    # revision 0094, no `src/db.py` ladder step), so it exists on the
    # Postgres app-state backend alone. The tuple is static — the derived
    # constants below are built at import time — and the BACKEND decides
    # whether the id is registered, in
    # `connectors.internal.registry.ensure_internal_tables_registered`. No
    # `legacy_username_column`: `usage_turns` has no `username` column, so
    # the OR fallback the older tables carry would be a Binder error here.
    InternalTable(
        registry_id="agnes_turns",
        source_table="usage_turns",
        filter_column="user_id",
        filter_kind="user_id",
        display_name="Agnes turns",
        description=(
            "One row per assistant turn with its exact token usage incl. prompt "
            "cache, across Claude Code and every chat surface — your own rows only "
            "(an admin sees all from the browser or `agnes init --as-admin`). The finest token granularity available; sums roll up "
            "to agnes_sessions. Postgres-backed instances only. "
            "Server-side only; query with `agnes query`."
        ),
        column_descriptions={
            "session_file": "Basename key of the owning session (`<file>.jsonl`; chat turns use `chat-<id>.jsonl`). Join to agnes_sessions.session_file by basename.",
            "session_id": "UUID of the owning session.",
            "user_id": "Canonical owner key (users.id); the row-level filter keys on this.",
            "surface": "Where the turn happened: claude_code, web, slack_dm, slack_thread, telegram, …",
            "turn_uuid": (
                "Unique id of the turn within its session file (idempotency key with session_file). "
                "A Claude Code message written over several transcript lines is one turn, "
                "keyed by the uuid of its first line. A message copied into a forked session "
                "is recorded once, under the session file that was recorded first."
            ),
            "parent_uuid": "UUID of the parent transcript event, when known.",
            "model": "Model that served this turn.",
            "input_tokens": "Uncached input tokens for this turn.",
            "output_tokens": "Output tokens for this turn.",
            "cache_read_tokens": "Prompt-cache READ tokens (input served from cache; billed far below input_tokens).",
            "cache_creation_tokens": "Prompt-cache WRITE tokens (input written into cache; billed above input_tokens).",
            "occurred_at": "Turn timestamp.",
            "processor_version": "Usage-processor version for processor-written rows (0 for live chat writes).",
            "extracted_at": "When the row was written.",
        },
    ),
    # Postgres-only, same reasoning as `agnes_turns` above: `extraction_runs`
    # landed after the A3 freeze (Alembic revision 0094, no `src/db.py`
    # ladder step), so it exists on Postgres alone.
    #
    # `filter_kind='admin_only'`: this table has NO per-row owner column. A
    # run is keyed on a `connection_id` (a data-source connection, an
    # admin-managed entity with no per-user access model of its own — every
    # route that reads or writes it, e.g. `app/api/admin_extraction.py`, is
    # already admin-gated) — never on the person who happened to trigger it.
    # Treating it as own-rows-per-caller would be inventing a scoping
    # guarantee the columns cannot back up; treating it as admin/operator
    # data (every non-admin caller sees zero rows, regardless of package
    # grant) is the honest model and matches how every other surface over
    # this table already gates it.
    InternalTable(
        registry_id="agnes_extraction_runs",
        source_table="extraction_runs",
        filter_column=None,
        filter_kind="admin_only",
        display_name="Agnes extraction runs",
        description=(
            "One row per built-in extraction (crawl) run: status, phase, "
            "progress counters, the final run report and LLM token usage "
            "(`usage`) that run spent. Admin/operator data, not a per-user "
            "table — a run belongs to a data-source connection, never to a "
            "person, so there is no per-caller row scoping: non-admins see "
            "zero rows here even with the agnes-usage grant, admins see "
            "every run. `report`/`progress`/`skips` are JSON — for a wide scan "
            "prefer `json_extract(report, '$.key')` over pulling the whole "
            "blob for many rows at once. Postgres-backed instances only. "
            "Server-side only; query with `agnes query`."
        ),
        column_descriptions={
            "id": "Run id.",
            "connection_id": "The source_connections row this run crawled.",
            "job_id": "The owning jobs row's id, when the caller recorded one (nullable).",
            "status": "running | done | interrupted | failed. interrupted is its own outcome, not a flavour of failure.",
            "phase": "Last observed phase at checkpoint_at: crawl | convert | anonymize | ingest | plan | finalizing.",
            "started_at": "When the run began.",
            "finished_at": "When the run ended; NULL while running.",
            "checkpoint_at": "Last time this run wrote progress — the 'as of' timestamp, never re-derived at read time.",
            "files_seen": "Files enumerated so far.",
            "files_done": "Files processed so far.",
            "enumeration_done": "Whether delta enumeration has finished (files_seen can still rise until true). Never a fraction with files_done — absolute counters only.",
            "report": "Final run report (large JSON) — {} while the run is live. Prefer json_extract over SELECT * at scale.",
            "progress": "Live counters as of checkpoint_at — a subset of report's own shape.",
            "usage": "LLM token usage this run spent, when a detector used one: {model, calls, input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens}. {} means no tokens spent — a different claim from $0.00.",
            "skips": "Capped list of {path, reason, detail} plus a total, so a truncated list stays visibly truncated.",
            "error": "Error message, when the run failed.",
            "parent_run_id": "For a shard child: the planner run it was enqueued from. NULL for every non-sharded run.",
            "shard_key": "This shard's own delta-unit key (e.g. a drive id), when this run is a shard child.",
            "shard_label": "Human-facing folder path for this shard.",
            "shards_total": "Parent-only: how many children the plan enqueued. NULL on a non-parent row.",
            "shards_done": "Parent-only: how many children have finished so far.",
        },
    ),
    # Postgres-only, same reasoning as `agnes_turns`/`agnes_extraction_runs`
    # above: `graph_ingest_runs` landed after the A3 freeze (Alembic revision
    # 0078, no `src/db.py` ladder step).
    #
    # `filter_kind='admin_only'`, for the same reason as `agnes_extraction_
    # runs`: there is no per-row owner column. `caller` names who triggered
    # the batch, but `POST /api/graph/ingest` is itself admin-only
    # (`app/api/graph.py`), so every row's caller is already an admin —
    # scoping "your own" against it would filter admins against each other,
    # not protect analysts from each other. `corpus_ids` names the
    # collections a batch touched, not an owner; building a collection-
    # membership filter through this table's generic single-column-equality
    # mechanism would need one identical WHERE clause valid as both native
    # Postgres SQL over the JSONB column (source-table materialization) AND
    # DuckDB SQL over the same column already cast to text (the CTE
    # re-application over the materialized copy, see
    # `_select_list_with_json_as_text`) — no single expression satisfies
    # both cleanly, and a subtly-wrong array-containment filter here would
    # be a silent over- or under-disclosure of ingest history, not a loud
    # failure. Admin-only sidesteps that risk entirely: every non-admin
    # caller sees zero rows, admins see every run.
    InternalTable(
        # DELIBERATELY still `agnes_facts_ingest_runs` after the 2026-09-22
        # vocabulary alignment renamed the table underneath it. `registry_id`
        # is what an analyst TYPES IN SQL, and this dataclass has no alias
        # field — so unlike the REST paths, MCP tools and CLI verbs, a rename
        # here has no one-release grace available: every saved query, notebook
        # and data app referencing it would break on the deploy, with no
        # period in which both spellings work. Where no alias mechanism
        # exists, stability IS the grace. Rename it only alongside an alias
        # mechanism, or never.
        registry_id="agnes_facts_ingest_runs",
        source_table="graph_ingest_runs",
        filter_column=None,
        filter_kind="admin_only",
        display_name="Agnes graph ingest runs",
        description=(
            "One row per POST /api/graph/ingest batch — the node graph's "
            "ingest history, including the real LLM spend ledger "
            "(`llm_usage`). Admin/operator data, not a per-user table — "
            "ingest is admin-only and a run's corpus_ids name collections "
            "touched, not an owner, so there is no per-caller row scoping: "
            "non-admins see zero rows here even with the agnes-usage "
            "grant, admins see every run. `claims_rejected`/`review_items`/"
            "`deferred` are JSON — for a wide scan prefer "
            "`json_extract(claims_rejected, '$[0].reason')` over pulling "
            "the whole blob for many rows at once. Postgres-backed "
            "instances only. Server-side only; query with `agnes query`."
        ),
        column_descriptions={
            "id": "Run id.",
            "created_at": "When the batch was ingested.",
            "corpus_ids": "Collection ids this batch's documents belonged to — not an owner.",
            "caller": "Who triggered the ingest (email or id). Always an admin identity, since the route is admin-only.",
            "documents_seen": "Documents in the batch.",
            "claims_written": "Claims written by this batch.",
            "claims_rejected_count": "Claims rejected — the itemized list is claims_rejected.",
            "claims_rejected": "Itemized rejected claims (large JSON). Prefer json_extract at scale.",
            "deferred": "Claims deferred pending a subject that did not exist yet at ingest time.",
            "subjects_created": "New subjects created by this batch.",
            "subjects_deleted": "Subjects deleted (merged away) by this batch.",
            "review_items": "Itemized review-queue items this batch created (large JSON). Prefer json_extract at scale.",
            "anonymization": "Producer's declaration that (some of) this batch went through anonymize-in-front, when reported. {} means not declared.",
            "source_urls_rejected_count": "documents[].source_url values dropped as invalid — the claim itself still wrote, only its citation link is missing.",
            "source_urls_rejected": "Itemized {doc_id, reason} for source_urls_rejected_count.",
            "llm_usage": "Per-run LLM token/cost tally, when reported — the cost ledger for fact extraction: {models, input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens, ...}. NULL means this run reported no usage figure, never a fabricated zero.",
            "edges_skipped_missing_endpoint": "Edges not written because their src/dst fact was gone by INSERT time — a race between concurrent extraction passes, never a producer mistake.",
        },
    ),
    # Postgres-only, same reasoning as `agnes_turns` above: `issue_reports` /
    # `issue_comments` (issue reporting, step 1) landed after the A3 freeze
    # (Alembic revision 0114, no `src/db.py` ladder step), so they exist on
    # Postgres alone.
    InternalTable(
        registry_id="agnes_issues",
        source_table="issue_reports",
        filter_column="created_by",
        filter_kind="user_id",
        transcript_derived_rows=f"source_surface = '{SESSION_ANALYSIS_SURFACE}' OR {_RESTRICTED_ISSUE_PAGES}",
        participant_rows=f"id IN {_PARTICIPANT_ISSUES}",
        display_name="My issue reports",
        description=(
            "Problems, wrong answers, missing things and questions reported through "
            "'Report a problem', `agnes issue report` or the report_issue tool. "
            "Own rows only — a reporter sees the issues they filed, and, with participants on, the issues they take part "
            "in as a participant (except the restricted ones below); an admin sees all from the browser or "
            "`agnes init --as-admin`, "
            "except the issues session analysis filed with conversation links (source_surface session_analysis) and "
            "reports filed from a transcript or audit log page, which need the transcript access right. "
            "Inside a chat sandbox this table is empty by design — an agent's "
            "restricted identity matches no reporter; use the report_issue / "
            "list_my_issues tools there instead. "
            "Server-side only (Postgres backend); not synced by agnes pull."
        ),
        column_descriptions={
            "id": "Issue id (iss_…); every command also accepts the number.",
            "number": "Human id shown as #N.",
            "title": "One-line summary as typed by the reporter.",
            "body": "What happened, as typed by the reporter (may be empty).",
            "kind": (
                "Legacy classification, effectively always 'bug': no reporting surface offers a "
                "picker any more, so nothing sets it except a programmatic caller. Use "
                "external_category for what a report actually is."
            ),
            "external_key": (
                "The support tracker's own key (e.g. the ticket id), set once the outbound filing "
                "lands. NULL means no ticket exists yet — never assume one from the row alone."
            ),
            "external_category": (
                "How the support tracker classified it at triage. NULL = no verdict yet: filed "
                "but not triaged, or older than the tracker sending categories at all. It is not "
                "a default, so do not substitute one."
            ),
            "status": (
                "open | awaiting_customer | resolved. awaiting_customer is set by the support "
                "tracker and means support is waiting on the reporter, not the other way round; "
                "it is not resolved, so count it with open when asking what is outstanding."
            ),
            "external_replies_closed": (
                "TRUE once the support tracker has closed the report for good: it takes no more "
                "comments, so a follow-up needs a new report. The tracker sets it together with resolved."
            ),
            "created_by": "Reporter's user id (the row filter).",
            "created_by_email": "Reporter's email for display.",
            "source_surface": "web | cli | mcp — where the report was filed from.",
            "page_url": "Page the reporter was on (web) or the URL they passed (cli/mcp).",
            "context_json": "Auto-captured context as JSON text: app version, commit, browser, chat session id, recent client errors.",
            "screenshot_path": "Relative path of the PNG when one was attached; fetch it via GET /api/issues/{id}/screenshot.",
            "created_at": "When it was filed.",
            "updated_at": "Last change of any field.",
            "last_activity_at": "Last comment or status change — the column to sort by for 'what is new'.",
            "resolved_at": "When it was resolved, on this instance or on the support tracker.",
            "resolved_by": (
                "Who resolved it on this instance. NULL when the support tracker resolved it: see external_resolved_by."
            ),
            "external_resolved_by": (
                "Who resolved it on the support tracker, as the tracker names them: a person's name, "
                "or 'Automation' for a tracker automation. NULL when the report is not resolved there "
                "or the tracker did not say."
            ),
            "resolution_note": "What the admin wrote when resolving.",
            "webhook_delivered_at": "When the operator webhook accepted the summary; NULL means not configured or delivery failed.",
        },
    ),
    InternalTable(
        registry_id="agnes_issue_comments",
        source_table="issue_comments",
        filter_column="issue_owner_id",
        filter_kind="user_id",
        participant_rows=f"issue_id IN {_PARTICIPANT_ISSUES}",
        transcript_derived_rows=(
            f"issue_id IN (SELECT id FROM issue_reports WHERE source_surface = '{SESSION_ANALYSIS_SURFACE}' "
            f"OR {_RESTRICTED_ISSUE_PAGES})"
        ),
        display_name="Comments on my issue reports",
        description=(
            "Public replies on issue reports — by the reporter, a participant, a responder or an admin. Own rows only: "
            "a reporter sees every comment on the issues they filed, and a participant every comment on the issues they "
            "take part in; an admin sees all from the browser or `agnes init --as-admin`, "
            "except the comments on issues session analysis filed with conversation links (source_surface "
            "session_analysis) and on issues filed from a transcript or audit log page, which need the transcript access "
            "right. "
            "Empty inside a chat sandbox for the same reason as `agnes_issues`. "
            "Server-side only (Postgres backend); not synced by agnes pull."
        ),
        column_descriptions={
            "id": "Comment id (isc_…).",
            "issue_id": "The issue this comment belongs to (join to agnes_issues.id).",
            "issue_owner_id": "Reporter's user id, copied from the issue (the row filter).",
            "author_id": "Who wrote it (user id).",
            "author_email": "Who wrote it (email).",
            "author_kind": (
                "reporter | admin | participant | support. reporter filed the issue; admin is an "
                "admin of this instance or a member of the group that responds to the issue; "
                "participant is another person who takes part in the issue (a user of this instance, "
                "or someone on the support tracker's ticket, whose rows have no author_id); support "
                "wrote it on the external support tracker and it was synced in (those rows have no "
                "author_id or author_email)."
            ),
            "body": "The comment text.",
            "created_at": "When it was written.",
        },
    ),
    # Postgres-only, same reasoning as `agnes_turns`/`agnes_extraction_runs`/
    # `agnes_facts_ingest_runs` above: `llm_calls` landed after the A3 freeze
    # (Alembic revision 0117, no `src/db.py` ladder step), so it exists on
    # Postgres alone.
    InternalTable(
        registry_id="agnes_llm_calls",
        source_table="llm_calls",
        filter_column="user_id",
        filter_kind="user_id",
        display_name="Agnes LLM calls",
        description=(
            "One row per LLM call across every workload — chat, agent API, "
            "builders, extraction, corporate memory and the rest — with the "
            "four token kinds, the USD cost as priced at write time and the "
            "ids that join it to a chat turn, a worker job or an exported "
            "trace. Your own rows only (an admin sees all from the browser or `agnes init --as-admin`, except the calls made "
            "for another person's own memory, which only that person sees, and the call that captures a person's standing "
            "instruction, which only that person and whoever may read that conversation see). "
            "Postgres-backed instances only. Server-side only; query with `agnes query`."
        ),
        owner_only_rows=_personal_purpose_rows(),
        conversation_rows=_owner_only_purpose_rows(),
        conversation_readable=(
            "EXISTS (SELECT 1 FROM chat_sessions WHERE chat_sessions.id = llm_calls.session_id "
            "AND chat_sessions.knowledge_repository_touched_at IS NULL)"
        ),
        column_descriptions={
            "id": "Call id (uuid).",
            "created_at": "When the call ended (when the row was written).",
            "kind": "completion (chat broker forward) or generation (server-side trace_generation call).",
            "workload": "Coarse kind of work: chat, agent_api, builder, extraction, corporate_memory, knowledge, semantic_layer, anonymization, ocr, vision, auto_title, readiness, store_guardrails, verification.",
            "purpose": "Fine-grained call-site label, e.g. entity_builder_turn, facts_extraction, digest, tagger.",
            "session_id": "Chat session id, when the call happened inside one.",
            "turn_id": "Chat turn id (same id chat_messages.turn_id and usage_turns.turn_uuid carry), when known.",
            "user_id": "Canonical caller id (users.id); the row-level filter keys on this. Never an email.",
            "agent_id": "Owning agent profile id, when the call ran under one.",
            "job_id": "Worker job id, when the call ran inside a background job.",
            "subject_id": "What the call is about: an entity id for a builder, a document id for extraction, a session id for auto-title. A call made for a person's own memory carries an opaque personal:<random> id that leads nowhere.",
            "trace_id": "Exported span's trace id (hex), when OTLP export is on. NULL when export is off.",
            "span_id": "Exported span's own id (hex), when OTLP export is on. NULL when export is off.",
            "provider": "LLM SDK provider, e.g. anthropic, openai.",
            "upstream": "Upstream label the broker forwarded to, or the provider name for a server-side generation.",
            "model_requested": "Model the caller asked for.",
            "model_response": "Model the provider actually reported serving, when different from model_requested (e.g. an alias resolved).",
            "input_tokens": "Uncached input tokens for this call.",
            "output_tokens": "Output tokens for this call.",
            "cache_read_tokens": "Prompt-cache READ tokens (input served from cache; billed far below input_tokens).",
            "cache_creation_tokens": "Prompt-cache WRITE tokens (input written into cache; billed above input_tokens).",
            "cost_usd": "USD cost as priced at write time (src.llm_pricing), using priced_as's rates.",
            "priced_as": "The rates this row was priced with: {price_key, input_per_mtok, output_per_mtok, cache_read_per_mtok, cache_write_per_mtok, batch_multiplier}. price_key='default' means the model was unknown and priced at the most expensive general-purpose tier.",
            "latency_ms": "Call duration in milliseconds, when measured.",
            "status": "ok or error.",
            "error_type": "Error classification, when status=error.",
            "error_reason": f"Why the call failed, from a closed list ({', '.join(LLM_ERROR_REASONS)}); never the provider's message. A failure with no message to read (a stream that broke after it started) is `other` unless the status says more. NULL when status is ok and on calls recorded before this column existed.",
            "http_status": "Upstream HTTP status code, when the call went through the broker or the SDK exposed one.",
            "prompt_chars": "Character length of the prompt content, when captured.",
            "completion_chars": "Character length of the completion content, when captured.",
            "stop_reason": "Model's own stop/finish reason, when reported.",
            "stream_complete": "Whether a streamed completion reached its terminal event, when known.",
            "response_truncated": "True when this row's usage was recovered from bounded head/tail buffers after an oversized stream overflowed the full-body mirror — tokens and cost are still real, only the content summary was cut short.",
            "route_hop": "How a model route reached this call: cascade (a malformed answer rerun on the route's stronger model) or fallback (the call moved to a fallback model after the route's model failed). NULL for a call on the route's own model, an unrouted call, and calls recorded before this column existed.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_llm_daily",
        source_table="ops_llm_daily",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: LLM calls per day",
        description=(
            "Instance-wide LLM spend and errors, one row per UTC day, workload, purpose, model, "
            "status and error type, over the last 90 days. An aggregate over every user: no "
            "per-user, per-session or per-call row and no account, session or trace id column; text labels pass a short identifier-like filter. Not scoped to the "
            "caller; the agnes-ops grant decides who reads it. Postgres-backed instances only. "
            "Server-side only; query with `agnes query`."
        ),
        column_descriptions={
            "day": "UTC day the calls ended.",
            "workload": "Coarse kind of work: chat, agent_api, builder, extraction, corporate_memory, …",
            "purpose": "Fine-grained call-site label. Calls made for a person's own memory are folded into one `personal_memory` bucket.",
            "model": "Model the caller asked for.",
            "status": "ok or error.",
            "error_type": "Error classification when status is error; NULL otherwise. `other` replaces any value that is not a short label.",
            "calls": "Number of LLM calls in the bucket.",
            "input_tokens": "Summed uncached input tokens.",
            "output_tokens": "Summed output tokens.",
            "cost_usd": "Summed USD cost as priced at write time.",
            "p50_ms": "Median call latency in milliseconds; NULL when no call in the bucket measured it.",
            "p95_ms": "95th percentile call latency in milliseconds; NULL when no call in the bucket measured it.",
            "cache_read_tokens": "Summed prompt-cache READ tokens (input served from cache, billed far below input_tokens).",
            "cache_creation_tokens": "Summed prompt-cache WRITE tokens (input written into the cache, billed above input_tokens).",
            "provider": "Provider the bucket's calls went through; `mixed` when the bucket spans more than one.",
            "batch_calls": "Calls in the bucket priced at a batch discount.",
            "cache_cost_usd": "Estimated USD share of cost_usd that came from cache reads and writes, derived from each call's recorded rates.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_sessions_daily",
        source_table="ops_sessions_daily",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: sessions per day",
        description=(
            "Instance-wide Claude Code and chat session outcomes, one row per UTC day, origin and "
            "primary model, over the last 90 days. An aggregate over every user: no per-user or "
            "per-session row and no id or path column. Not scoped to the caller; the agnes-ops grant "
            "decides who reads it. Postgres-backed instances only. Server-side only; query with "
            "`agnes query`."
        ),
        column_descriptions={
            "day": "UTC day the sessions started.",
            "origin": "Where the session ran: claude_code, web, slack, … `other` replaces any value that is not a short label.",
            "model": "Model that served most of each session's turns.",
            "sessions": "Number of sessions in the bucket.",
            "user_messages": "Summed user prompts.",
            "tool_calls": "Summed tool invocations.",
            "tool_errors": "Summed tool invocations that returned an error.",
            "mcp_calls": "Summed MCP tool calls.",
            "input_tokens": "Summed uncached input tokens.",
            "output_tokens": "Summed output tokens.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_actions_daily",
        source_table="ops_actions_daily",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: audited actions per day",
        description=(
            "Instance-wide audit-trail counts, one row per UTC day, action, result, client kind "
            "and MCP target, over the last 90 days. An aggregate over every user: counts, a "
            "distinct-person count and a latency percentile only. No account, "
            "parameter, IP or correlation id. Not scoped to the caller; the agnes-ops grant "
            "decides who reads it. Postgres-backed instances only. Server-side only; query with "
            "`agnes query`."
        ),
        column_descriptions={
            "day": "UTC day the actions happened.",
            "action": "Dotted action name from the audit catalog (e.g. query.local, mcp.tool_call).",
            "result": "Outcome: success, denied, error:<type>, … `other` replaces any value that is not a short label.",
            "client_kind": "Kind of caller credential: web session, PAT, scheduler, mcp, …",
            "mcp_target": "For mcp.* actions, the tool the call targeted (`mcp_tool:<name>`) or `mcp_source` for a passthrough source call; NULL for every other action.",
            "n": "Number of audited actions in the bucket.",
            "distinct_users": "Number of distinct people (human accounts) behind those actions; service accounts and Agnes's own identities are not counted.",
            "p95_ms": "95th percentile server-side duration in milliseconds; NULL when none was measured.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_active_users_daily",
        source_table="ops_active_users_daily",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: active users per day",
        description=(
            "Instance-wide daily activity, one row per UTC day and client kind, over the last 90 "
            "days: how many distinct accounts did something and how many audited actions they "
            "did. Counts only; no account is named. Not scoped to the caller; the agnes-ops grant "
            "decides who reads it. Postgres-backed instances only. Server-side only; query with "
            "`agnes query`."
        ),
        column_descriptions={
            "day": "UTC day.",
            "client_kind": "Kind of caller credential: web session, PAT, scheduler, mcp, …",
            "active_users": "Distinct people (human accounts) with at least one audited action that day; service accounts and Agnes's own identities are not counted.",
            "n": "Audited actions in the bucket.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_mcp_errors_daily",
        source_table="ops_mcp_errors_daily",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: tool events and errors per day",
        description=(
            "Instance-wide tool, skill, sub-agent and MCP event counts with their errors, one row "
            "per UTC day, event type, tool and source, over the last 90 days. Chat messages are "
            "excluded. Counts only: no session, user, path or argument. Not scoped to the "
            "caller; the agnes-ops grant decides who reads it. Postgres-backed instances only. "
            "Server-side only; query with `agnes query`."
        ),
        column_descriptions={
            "day": "UTC day of the event.",
            "event_type": "Kind of event: tool_use, slash_command, subagent, mcp_call, …",
            "tool_name": "Tool invoked, when the event is a tool use; `other` replaces any value that is not a short label.",
            "source": "Where the invoked item came from: curated | flea | builtin | server.",
            "n": "Number of events in the bucket.",
            "errors": "Events that returned an error.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_extraction_runs_daily",
        source_table="ops_extraction_runs_daily",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: extraction runs per day",
        description=(
            "Instance-wide extraction (crawl) run outcomes, one row per UTC day, status and phase, "
            "over the last 90 days. Counts only: no connection, report, path or error text. Not "
            "scoped to the caller; the agnes-ops grant decides who reads it. Postgres-backed "
            "instances only. Server-side only; query with `agnes query`."
        ),
        column_descriptions={
            "day": "UTC day the runs started.",
            "status": "running | done | interrupted | failed.",
            "phase": "Last observed phase: crawl | convert | anonymize | ingest | plan | finalizing.",
            "runs": "Number of runs in the bucket.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_issues_daily",
        source_table="ops_issues_daily",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: reported issues per day",
        description=(
            "Instance-wide issue-report counts, one row per UTC day, status, surface and triage "
            "category, over the last 90 days. Counts only: no title, body, reporter or page. Not "
            "scoped to the caller; the agnes-ops grant decides who reads it. Postgres-backed "
            "instances only. Server-side only; query with `agnes query`."
        ),
        column_descriptions={
            "day": "UTC day the reports were filed.",
            "status": "open | awaiting_customer | resolved.",
            "source_surface": "web | cli | mcp — where the report was filed from.",
            "external_category": "How the support tracker classified it at triage; NULL means no verdict yet. `other` replaces any value that is not a short label.",
            "n": "Number of reports in the bucket.",
        },
    ),
    InternalTable(
        registry_id="agnes_ops_users_summary",
        source_table="ops_users_summary",
        filter_column=None,
        filter_kind="aggregate",
        display_name="Ops: account counts",
        description=(
            "One row of instance-wide account counts as of now: accounts, people, how many are "
            "active, admins, newly created and recently pulled. Counts only; no account is named. "
            "People means accounts people sign in as: service accounts and Agnes's own identities "
            "are excluded from every figure except accounts_total. Not scoped to the caller; the "
            "agnes-ops grant decides who reads it. Postgres-backed instances only. Server-side "
            "only; query with `agnes query`."
        ),
        column_descriptions={
            "accounts_total": "Every account row, service accounts and Agnes's own identities included.",
            "persons": "Accounts a person signs in as.",
            "active": "People whose account is active.",
            "inactive": "People whose account is deactivated.",
            "admins": "People in the Admin group.",
            "new_7d": "People whose account was created in the last 7 days.",
            "new_30d": "People whose account was created in the last 30 days.",
            "pulled_7d": "People who ran `agnes pull` in the last 7 days.",
            "with_data_packages": "People whose groups hold at least one data package grant.",
        },
    ),
    _ops_table(
        "llm_errors_recent",
        "Ops: recent failed LLM calls",
        "The 200 most recent failed LLM calls of the last 90 days, one row per call, with the opaque ids that join "
        "one to an exported trace or a worker job. No account, prompt or response; calls made for a person's own "
        "memory are left out.",
        {
            "id": "Call id (uuid).",
            "created_at": "When the call ended.",
            "workload": "Coarse kind of work: chat, agent_api, builder, extraction, corporate_memory, …",
            "purpose": "Fine-grained call-site label.",
            "model": "Model the caller asked for.",
            "error_type": "Error classification; `other` replaces any value that is not a short label.",
            "http_status": "Upstream HTTP status code, when the call went through the broker or the SDK exposed one.",
            "latency_ms": "Call duration in milliseconds, when measured.",
            "trace_id": "Exported span's trace id (hex), when OTLP export is on.",
            "span_id": "Exported span's own id (hex), when OTLP export is on.",
            "job_id": "Worker job id, when the call ran inside a background job.",
            "error_reason": f"Why the call failed, from a closed list: {', '.join(LLM_ERROR_REASONS)}. Never the provider's message.",
        },
    ),
    _ops_table(
        "llm_error_links_recent",
        "Ops: how each recent failed LLM call relates to its chat turn",
        "One row per failed call of `llm_errors_recent` (the same 200 calls, same `id`): the chat turn and session "
        "it ran in and how many calls of the same purpose that turn made, so a failure that a later call recovered "
        "can be told from one that ended the turn. No account, prompt or response; calls made for a person's own "
        "memory are left out.",
        {
            "id": "Call id (uuid); joins `llm_errors_recent.id`.",
            "created_at": "When the call ended.",
            "turn_id": "Chat turn the call ran in; empty for background work and for a call in a conversation marked private. Joins `turn_outcomes_recent.turn_id`.",
            "session_id": "Chat session the call ran in; empty when there is none or the conversation is marked private.",
            "calls_same_purpose_in_turn": "Calls of the same purpose the turn made, failures included; empty without a turn.",
            "ok_after": "Of those, calls that succeeded after this failure; empty without a turn.",
        },
    ),
    _ops_table(
        "turn_outcomes_recent",
        "Ops: recent chat turns with their outcome and cost",
        "The 2000 most recent chat turns of the last 90 days, one row per turn, with how it ended and what its LLM "
        "calls cost in total, retries included. Turns of a conversation marked private are left out, as are calls "
        "made for a person's own memory. No account, prompt or answer.",
        {
            "turn_id": "Chat turn id; joins `llm_calls_recent.turn_id` and `llm_error_links_recent.turn_id`.",
            "session_id": "Chat session the turn belongs to; joins `llm_calls_recent.session_id`.",
            "started_at": "When the turn was reserved.",
            "ended_at": "When the outcome was recorded; empty while the turn is open.",
            "exec_state": "reserved, delivered, ambiguous, ended or quiesced.",
            "outcome": "How the turn ended, as recorded; empty while it is open.",
            "outcome_reason": "Why, from the recorded reason; `other` replaces any value that is not a short label.",
            "duration_ms": "Milliseconds from reservation to the recorded outcome.",
            "calls": "LLM calls attributed to the turn, failures included.",
            "failed_calls": "Of those, calls that did not succeed.",
            "unpriced_calls": "Of those, calls the ledger could not price, so `cost_usd` is a lower bound when above 0.",
            "cost_usd": "Summed USD cost of the turn's calls.",
            "model": "Model the turn's calls asked for; `mixed` when they asked for more than one; empty without calls.",
            "input_tokens": "Input tokens of the turn's calls.",
            "output_tokens": "Output tokens of the turn's calls.",
            "cache_read_tokens": "Prompt-cache read tokens of the turn's calls.",
            "cache_creation_tokens": "Prompt-cache write tokens of the turn's calls.",
        },
    ),
    _ops_table(
        "turn_outcomes_daily",
        "Ops: chat turns per day by how they ended",
        "One row per UTC day of the last 90 days and outcome of a chat turn, with the turns, how many of them "
        "had a failed LLM call, and what their calls cost in total, retries included. Totals do not depend on the "
        "window of `turn_outcomes_recent`. Turns of a conversation marked private are left out, as are calls made "
        "for a person's own memory. No account, prompt or answer.",
        {
            "day": "UTC day the turn was reserved.",
            "outcome": "How the turn ended, as recorded: completed, failed, interrupted or not_answered; `n/a` while it is open.",
            "outcome_reason": "Why, from the recorded reason; `other` replaces any value that is not a short label.",
            "turns": "Turns with this day and outcome.",
            "turns_with_failed_calls": "Of those, turns in which at least one LLM call did not succeed. A completed turn here recovered.",
            "calls": "LLM calls attributed to those turns, failures included.",
            "failed_calls": "Of those, calls that did not succeed.",
            "unpriced_calls": "Of those, calls the ledger could not price, so `cost_usd` is a lower bound when above 0.",
            "cost_usd": "Summed USD cost of those turns' calls.",
        },
    ),
    _ops_table(
        "llm_calls_recent",
        "Ops: recent LLM calls",
        "The 2000 most recent LLM calls of the last 90 days, one row per call, with tokens, cost, latency and the "
        "opaque ids that join one to a trace, a turn, a session or a worker job. No account, prompt or response; "
        "calls made for a person's own memory are left out.",
        {
            "id": "Call id (uuid).",
            "created_at": "When the call ended.",
            "workload": "Coarse kind of work: chat, agent_api, builder, extraction, corporate_memory, …",
            "purpose": "Fine-grained call-site label.",
            "model": "Model the caller asked for.",
            "status": "ok or error.",
            "error_type": "Error classification when status is error; NULL otherwise.",
            "latency_ms": "Call duration in milliseconds, when measured.",
            "cost_usd": "USD cost as priced at write time.",
            "input_tokens": "Uncached input tokens.",
            "output_tokens": "Output tokens.",
            "trace_id": "Exported span's trace id (hex), when OTLP export is on.",
            "span_id": "Exported span's own id (hex), when OTLP export is on.",
            "turn_id": "Chat turn id, when known.",
            "session_id": "Chat session id, when the call happened inside one.",
            "job_id": "Worker job id, when the call ran inside a background job.",
            "cache_read_tokens": "Prompt-cache READ tokens (input served from cache, billed far below input_tokens).",
            "cache_creation_tokens": "Prompt-cache WRITE tokens (input written into the cache, billed above input_tokens).",
            "provider": "Provider the call went through.",
            "batch": "Whether the call was priced at a batch discount.",
        },
    ),
    _ops_table(
        "audit_errors_recent",
        "Ops: recent failed or denied actions",
        "The 200 most recent audited actions of the last 90 days that ended in an error or a denial, one row per "
        "action, with the correlation id that joins one to the request logs. No account, IP, parameter or resource "
        "id: only the kind of resource.",
        {
            "timestamp": "When the action happened.",
            "action": "Dotted action name from the audit catalog.",
            "result": "Outcome: denied, error:<type>, … `other` replaces any value that is not a short label.",
            "client_kind": "Kind of caller credential: web session, PAT, scheduler, mcp, …",
            "duration_ms": "Server-side duration of the action in milliseconds, when measured.",
            "correlation_id": "Request correlation id for joining the request logs.",
            "resource": "Kind of resource the action touched (the part before the colon, e.g. `table`), or `mcp_tool:<name>` for an MCP tool call; NULL when none.",
        },
    ),
    _ops_table(
        "sessions_recent",
        "Ops: recent sessions",
        "The 1000 most recent Claude Code and chat sessions of the last 90 days, one row per session, with its "
        "activity counters and tokens. The session id is the only identifier; no account, path, title or content.",
        {
            "started_at": "Timestamp of the first event in the session.",
            "session_id": "The session's UUID.",
            "origin": "Where the session ran: claude_code, web, slack, … `other` replaces any value that is not a short label.",
            "model": "Model that served most of the session's turns.",
            "user_messages": "Count of user prompts.",
            "tool_calls": "Total tool invocations.",
            "tool_errors": "Tool invocations that returned an error.",
            "mcp_calls": "MCP tool calls.",
            "input_tokens": "Summed uncached input tokens.",
            "output_tokens": "Summed output tokens.",
        },
    ),
    _ops_table(
        "facets_daily",
        "Ops: analysed conversations per day",
        "Conversations that session analysis has analysed, one row per UTC day over the last 30 days, with how "
        "many succeeded. Probes are excluded. Counts only: no conversation, summary, label or account.",
        {
            "day": "UTC day the conversations started.",
            "total": "Conversations analysed that day.",
            "succeeded": "Of those, conversations the task succeeded in.",
        },
    ),
    _ops_table(
        "facets_by_category",
        "Ops: analysed conversations by task category",
        "Conversations analysed over the last 30 days, one row per task category from session analysis's fixed "
        "vocabulary, with tokens, cost and tool errors. Probes are excluded. Counts and sums only.",
        {
            "task_category": "The category the conversation was classified into. `other` replaces any value that is not a short label.",
            "total": "Conversations in the category.",
            "succeeded": "Of those, conversations the task succeeded in.",
            "tokens": "Summed tokens across them.",
            "cost": "Summed USD cost across them.",
            "tool_errors": "Summed tool errors across them.",
        },
    ),
    _ops_table(
        "facets_by_failure_type",
        "Ops: failed conversations by failure type",
        "Failed conversations over the last 30 days, one row per failure type from session analysis's fixed "
        "vocabulary. Probes are excluded. Counts only.",
        {
            "failure_type": "Why the task failed. `other` replaces any value that is not a short label.",
            "total": "Failed conversations of that type.",
        },
    ),
    _ops_table(
        "facets_by_sentiment",
        "Ops: conversations by user sentiment",
        "Multi-turn conversations over the last 30 days, one row per user sentiment from session analysis's fixed "
        "vocabulary. Probes are excluded. Counts only.",
        {
            "user_sentiment": "The user's sentiment across the conversation. `other` replaces any value that is not a short label.",
            "total": "Conversations with that sentiment.",
        },
    ),
    _ops_table(
        "facets_by_source",
        "Ops: analysed conversations by source",
        "Conversations analysed over the last 30 days, one row per corpus (chat or analyst sessions), with how many "
        "succeeded. Probes are excluded. Counts only.",
        {
            "source": "The corpus the conversation came from.",
            "total": "Conversations analysed.",
            "succeeded": "Of those, conversations the task succeeded in.",
        },
    ),
    _ops_table(
        "signal_counts",
        "Ops: memory signals by kind",
        "Organisation-wide memory signals from the current version of session analysis, one row per signal kind. "
        "Personal and agent-notebook signals are excluded. Counts only: no statement, subject or quote.",
        {
            "signal_kind": "What the signal is: a correction, a missing piece of knowledge, a suggested fact, …",
            "n": "Signals of that kind.",
        },
    ),
    _ops_table(
        "signals_recent",
        "Ops: recent memory signals",
        "The 200 most recent organisation-wide memory signals, one row per signal. Personal and agent-notebook "
        "signals are excluded. Ids, kinds and flags only: no statement, subject, quote or account.",
        {
            "id": "Signal id.",
            "created_at": "When the signal was stored.",
            "signal_kind": "What the signal is.",
            "origin": "How the signal arrived: session_analysis, explicit_capture, external_kb, open_question, item_report.",
            "source": "The corpus or system the signal came from.",
            "confirmed_by_user": "Whether the person confirmed it, when asked.",
            "consumed_by_proposal_id": "The proposal that used the signal, when one did.",
        },
    ),
    _ops_table(
        "proposals_recent",
        "Ops: recent memory proposals",
        "The 200 most recent organisation-wide memory proposals, one row per proposal, with its status, how many "
        "people and pieces of evidence back it and the latest memory-check result. Personal and agent-notebook "
        "proposals are excluded. No title, statement, subject or account.",
        {
            "id": "Proposal id.",
            "created_at": "When the proposal was created.",
            "status": "Where the proposal is: drafted, evaluating, unverified, verified, applied, rejected.",
            "action": "What it proposes: create, update, retire, resolve_conflict.",
            "target_kind": "What it targets; always memory here.",
            "scope": "`all` or `group`; the group itself is not named.",
            "audience": "Same as scope.",
            "policy_decision": "What the approval policy decided, when it did.",
            "support_distinct_users": "How many distinct people back it.",
            "evidence_count": "Live evidence rows behind it.",
            "decided_at": "When it was decided, when it was.",
            "check_status": "Latest memory-check result: verified or unverified; NULL when none.",
            "baseline_rate": "Share of check runs that passed without the proposal.",
            "candidate_rate": "Share of check runs that passed with the proposal.",
            "check_evaluations": "How many memory-check evaluations have run for the proposal.",
            "check_runs_per_arm": "Runs per arm of the latest evaluation; the sample size behind both rates.",
            "check_attempts": "Check attempts the latest evaluation's runs made, both arms together.",
            "check_cost_usd": "USD cost of the latest evaluation, drafting included, recorded when it finishes; NULL while it runs.",
            "check_samples_baseline": "Check attempts behind baseline_rate: the sample size of the arm without the proposal.",
            "check_samples_candidate": "Check attempts behind candidate_rate: the sample size of the arm with the proposal.",
        },
    ),
    _ops_table(
        "memory_items_recent",
        "Ops: recently updated memory items",
        "The 200 most recently updated organisation-wide memory items, one row per item. Personal and "
        "agent-notebook items are excluded. No title, statement or account.",
        {
            "id": "Item id.",
            "updated_at": "When the item last changed.",
            "status": "active, retired, …",
            "revision": "Current revision number.",
            "provenance": "How the item came to exist.",
            "verification": "Whether a memory check verified it.",
            "scope": "`all` or `group`; the group itself is not named.",
            "audience": "Same as scope.",
            "disputed": "Whether an open proposal contests it.",
            "proposal_id": "The proposal behind the current revision.",
        },
    ),
    _ops_table(
        "memory_checks_active",
        "Ops: active memory checks",
        "The 200 oldest active memory checks that belong to an organisation-wide proposal or item, one row per "
        "check. No question, title or expectation.",
        {
            "id": "Check id.",
            "created_at": "When the check was created.",
            "status": "active.",
            "origin": "from_proposal or authored.",
            "proposal_id": "The proposal the check belongs to, when one.",
            "item_id": "The item the check belongs to, when one.",
            "runs_per_check": "How many runs each arm of the check makes.",
        },
    ),
    _ops_table(
        "memory_jobs_daily",
        "Ops: memory pipeline runs per day",
        "Runs of the four memory pipeline stages (session facets, improve, check, recheck) per UTC day and "
        "outcome over the last 90 days. Counts only: no payload, result or error text.",
        {
            "day": "UTC day the run was queued.",
            "kind": "Pipeline stage: session-facets, corporate-memory-improve, corporate-memory-check, corporate-memory-recheck.",
            "status": "queued, running, succeeded, failed, …",
            "runs": "Runs in the bucket.",
        },
    ),
    _ops_table(
        "memory_checks_daily",
        "Ops: memory check evaluations per day",
        "Memory-check evaluations of organisation-wide proposals and items per UTC day, trigger and status over the "
        "last 90 days, with how many ended with both arms at 0 %, the attempts they made and what those cost. "
        "Counts and cost only.",
        {
            "day": "UTC day the evaluation started.",
            "trigger_kind": "What started it: proposal, manual or recheck.",
            "status": "running, verified, unverified or abandoned.",
            "evaluations": "Evaluations in the bucket.",
            "no_signal": "Of those, evaluations whose baseline and candidate rate were both 0.",
            "attempts": "Summed check attempts the evaluations' runs made.",
            "cost_usd": "Summed USD cost of the finished evaluations, drafting included.",
        },
    ),
    _ops_table(
        "memory_signals_daily",
        "Ops: memory signals per day",
        "Organisation-wide memory signals per UTC day, kind and origin over the last 90 days. Counts only.",
        {
            "day": "UTC day the signal was stored.",
            "signal_kind": "What the signal is.",
            "origin": "How the signal arrived.",
            "n": "Signals in the bucket.",
        },
    ),
    _ops_table(
        "memory_judgement_daily",
        "Ops: how reviewers judged memory signals",
        "Organisation-wide memory proposals per UTC day, backing signal kind and outcome over the last 90 days: "
        "applied as proposed, applied after edits, rejected, or still open (dated by creation). Counts only.",
        {
            "day": "UTC day the proposal was decided, or created while it is open.",
            "signal_kind": "Kind of the signal evidence backing the proposal.",
            "outcome": "approved_as_is, approved_edited, rejected or open.",
            "proposals": "Distinct proposals in the bucket.",
        },
    ),
    _ops_table(
        "memory_proposals_daily",
        "Ops: memory proposals per day",
        "Organisation-wide memory proposals per UTC day of creation over the last 90 days, with how many are open, "
        "applied, decided, checked and verified. Counts only.",
        {
            "day": "UTC day the proposals were created.",
            "proposals_created": "Proposals created that day.",
            "proposals_open": "Of those, proposals still open.",
            "proposals_applied": "Of those, proposals applied.",
            "proposals_decided": "Of those, proposals applied or rejected.",
            "proposals_checked": "Of those, proposals whose latest memory check ended verified or unverified.",
            "proposals_verified": "Of those, proposals whose latest memory check ended verified.",
        },
    ),
    _ops_table(
        "memory_captures_daily",
        "Ops: knowledge references found per day",
        "What happened to the knowledge references session analysis found in conversations, per UTC day, capture "
        "status, outcome and kind over the last 90 days. Counts only: no conversation id or statement.",
        {
            "day": "UTC day the capture was last updated.",
            "status": "Capture status: pending, complete, abandoned, …",
            "outcome": "stored, dropped:<reason>, or NULL when untracked.",
            "ref_kind": "Kind of knowledge reference.",
            "refs": "References in the bucket.",
        },
    ),
    _ops_table(
        "memory_capture_status_daily",
        "Ops: analysed conversations by capture status per day",
        "Conversations whose knowledge capture was last updated per UTC day and status over the last 90 days. "
        "Counts only.",
        {
            "day": "UTC day the capture was last updated.",
            "status": "Capture status: pending, complete, abandoned, …",
            "conversations": "Conversations in the bucket.",
        },
    ),
    _ops_table(
        "memory_delivered_daily",
        "Ops: memory items delivered per day",
        "Distinct memory items first delivered to a conversation per UTC day over the last 90 days. Counts only.",
        {
            "day": "UTC day the item was first delivered in a conversation.",
            "items_delivered": "Distinct items first delivered that day.",
        },
    ),
    _ops_table(
        "memory_health",
        "Ops: memory loop health",
        "One row: open organisation-wide proposals whose signal evidence no stored signal backs, and active and "
        "withdrawn signals from the external knowledge base. Counts only.",
        {
            "unbacked_evidence": "Open proposals with signal evidence no stored signal backs.",
            "kai_active": "Active signals from the external knowledge base.",
            "kai_withdrawn": "Withdrawn signals from the external knowledge base.",
        },
    ),
)

INTERNAL_TABLES_BY_ID: dict[str, InternalTable] = {t.registry_id: t for t in INTERNAL_TABLES}

SHARED_USAGE_TABLE_IDS: frozenset[str] = frozenset({"agnes_sessions_everyone"})


def is_internal_table(table_id: str) -> bool:
    return table_id in INTERNAL_TABLES_BY_ID


def is_aggregate_table(table_id: str) -> bool:
    table = INTERNAL_TABLES_BY_ID.get(table_id)
    return table is not None and table.filter_kind == "aggregate"


def is_switch_gated(table_id: str) -> bool:
    return is_aggregate_table(table_id) or table_id in SHARED_USAGE_TABLE_IDS


def internal_table_ids() -> tuple[str, ...]:
    return tuple(INTERNAL_TABLES_BY_ID)


def _visible_columns(table: InternalTable, physical_columns: list[str]) -> list[str]:
    if not table.columns:
        return physical_columns
    visible = [column for column in physical_columns if column in table.columns]
    if not visible:
        raise InternalAccessError(f"{table.registry_id!r} has none of its columns on this backend")
    return visible


def _local_table(table: InternalTable) -> str:
    return f"{table.registry_id}_rows"


# ---------------------------------------------------------------------------
# RBAC filter resolution
# ---------------------------------------------------------------------------

# `+` allowed in both regexes — RFC 5321 local-parts (e.g. alice+test@x)
# resolve to filesystem usernames with a `+`, and the session-data-dir
# layout already supports the same character class.
_USERNAME_RE = re.compile(r"^[A-Za-z0-9._+-]{1,200}$")
_USER_ID_RE = re.compile(r"^[A-Za-z0-9._@:+-]{1,200}$")


class InternalAccessError(Exception):
    """Raised when the caller cannot be safely resolved to a filter value
    or when an internal table is misconfigured."""


def _filter_value(user: dict[str, Any], kind: str) -> str:
    """Derive the per-row filter value from the authenticated user.

    For ``username`` we mirror the session-data-dir convention: the
    local-part of the email. This is the same value the UsageProcessor
    writes into ``usage_events.username`` / ``usage_session_summary``.

    For ``user_id`` we use the ``users.id`` UUID directly — same value
    audit_log writes carry.
    """
    if kind == "username":
        email = (user or {}).get("email", "") or ""
        username = email.split("@")[0] if "@" in email else email
        if not _USERNAME_RE.match(username):
            raise InternalAccessError(f"user email {email!r} does not yield a safe username for scoping")
        return username
    if kind == "user_id":
        uid = (user or {}).get("id", "") or ""
        if not _USER_ID_RE.match(uid):
            raise InternalAccessError(f"user_id {uid!r} fails the safe-identifier check")
        return uid
    raise InternalAccessError(f"unknown filter_kind: {kind!r}")


def build_filter_clause(
    table: InternalTable,
    user: dict[str, Any],
    is_admin: bool,
    *,
    withhold_transcript_derived: bool = False,
    shared: bool = False,
    reads_transcripts: bool = False,
) -> str:
    """Return the WHERE clause for one internal table.

    Admins get an empty string (unscoped view), or, on a table with
    ``owner_only_rows``, every row but the ones that predicate marks as
    private to another person. Everyone else get
    ``WHERE <col> = '<value>'`` where value has been regex-validated —
    except an ``admin_only`` table (``filter_kind='admin_only'``), which has
    no per-row owner column at all: every non-admin gets the unconditional
    ``WHERE FALSE`` (zero rows), regardless of what value ``_filter_value``
    could resolve for them. The package grant still decides whether the
    TABLE is visible at all (``agnes catalog`` / ``/api/query`` 403); this
    is the separate, independent decision of which ROWS a visible table
    yields, same division of labor as every own-rows table below.

    ``agnes_sessions`` and ``agnes_telemetry`` filter primarily on
    ``user_id`` (stable UUID) but include an OR fallback on
    ``username`` (email local-part) for rows that pre-date the v45
    backfill.  Once all rows carry a non-NULL ``user_id`` the
    ``legacy_username_column`` field can be removed.

    ``withhold_transcript_derived`` takes the rows ``transcript_derived_rows``
    marks out of an unscoped read.
    """
    if table.filter_kind == "aggregate":
        return ""
    from src.source_access.principal import is_view_as

    hidden = [rows for rows in (table.owner_only_rows, table.conversation_rows) if rows is not None]
    viewing_as = bool(hidden) and is_view_as(user)
    if is_admin:
        conditions = []
        if viewing_as:
            conditions.extend(f"NOT COALESCE({rows}, FALSE)" for rows in hidden)
        else:
            own = _filter_value(user, table.filter_kind).replace("'", "''") if hidden else ""
            if table.owner_only_rows is not None:
                conditions.append(f"(NOT COALESCE({table.owner_only_rows}, FALSE) OR {table.filter_column} = '{own}')")
            if table.conversation_rows is not None:
                readable = (
                    f" OR COALESCE({table.conversation_readable}, FALSE)"
                    if reads_transcripts and table.conversation_readable
                    else ""
                )
                conditions.append(
                    f"(NOT COALESCE({table.conversation_rows}, FALSE) OR {table.filter_column} = '{own}'{readable})"
                )
        if withhold_transcript_derived and table.transcript_derived_rows is not None:
            conditions.append(f"NOT COALESCE({table.transcript_derived_rows}, FALSE)")
        return f"WHERE {' AND '.join(conditions)}" if conditions else ""
    if table.filter_kind == "admin_only":
        return "WHERE FALSE"
    value = _filter_value(user, table.filter_kind)
    safe = value.replace("'", "''")

    if table.legacy_username_column:
        legacy = _filter_value(user, "username").replace("'", "''")
        own = f"({table.filter_column} = '{safe}' OR {table.legacy_username_column} = '{legacy}')"
    else:
        own = f"{table.filter_column} = '{safe}'"
    if table.participant_rows is not None and participants_on():
        own = f"({own} OR {table.participant_rows.replace(_PARTICIPANT, safe)})"
    if shared:
        return _shared_filter_clause(table, own)
    if viewing_as:
        return f"WHERE {own} AND " + " AND ".join(f"NOT COALESCE({rows}, FALSE)" for rows in hidden)
    return f"WHERE {own}"


def _shared_filter_clause(table: InternalTable, own: str) -> str:
    from src.repositories import use_pg

    if table.private_rows is None or not use_pg():
        return ""
    return f"WHERE {own} OR NOT COALESCE({table.private_rows}, FALSE)"


def transcript_column_masks(table: InternalTable, user: dict[str, Any]) -> dict[str, str]:
    if not table.transcript_derived_columns or not table.filter_column:
        return {}
    own = _filter_value(user, table.filter_kind).replace("'", "''") if (user or {}).get("id") else ""
    return {column: f"{quote_ident(table.filter_column)} = '{own}'" for column in table.transcript_derived_columns}


def withhold_transcript_columns(table: InternalTable, user: dict[str, Any], rows: list[dict]) -> list[dict]:
    if not table.transcript_derived_columns or not table.filter_column:
        return rows
    own = (user or {}).get("id")
    return [
        row
        if own and row.get(table.filter_column) == own
        else {key: (None if key in table.transcript_derived_columns else value) for key, value in row.items()}
        for row in rows
    ]


def sample_internal_rows(table: InternalTable, where_clause: str, n: int) -> list[dict[str, Any]]:
    """Read up to ``n`` rows from an internal table's physical source on the
    ACTIVE state backend (DuckDB or Postgres), applying the RBAC ``where_clause``.

    Internal-table rows live in the state backend; reading them off a raw
    DuckDB connection returns nothing on a Postgres instance (the catalog
    ``/sample`` preview then shows an empty table). Dispatching on ``use_pg()``
    keeps the preview correct on either backend.

    ``where_clause`` comes from :func:`build_filter_clause` — an ANSI
    ``WHERE col = '<escaped>'`` (single quotes doubled, value regex-validated),
    so the same statement runs unchanged on DuckDB and Postgres. The Postgres
    path uses ``exec_driver_sql`` (raw DBAPI) so SQLAlchemy never reinterprets a
    ``:token`` in the literal as a bind parameter.
    """
    n = max(1, int(n))
    sql = f"SELECT * FROM {table.source_table} {where_clause} LIMIT {int(n)}"

    from src.repositories import use_pg

    if use_pg():
        from src.db_pg import get_engine

        with get_engine().connect() as conn:
            return _rows_in_visible_columns(table, [dict(r) for r in conn.exec_driver_sql(sql).mappings().all()])

    from src.db import get_system_db

    cur = get_system_db().cursor()
    try:
        return _rows_in_visible_columns(table, cur.execute(sql).fetchdf().to_dict(orient="records"))
    finally:
        cur.close()


def _rows_in_visible_columns(table: InternalTable, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not table.columns:
        return rows
    return [{key: value for key, value in row.items() if key in table.columns} for row in rows]


# ---------------------------------------------------------------------------
# Query execution
# ---------------------------------------------------------------------------

_TABLE_REF_RE = re.compile(
    r"\b(" + "|".join(re.escape(t.registry_id) for t in INTERNAL_TABLES) + r")\b",
    re.IGNORECASE,
)


def _strip_sql_noise(sql: str) -> str:
    lexed = duckdb_lex(sql)
    out: list[str] = []
    copied = 0
    for span in lexed.spans:
        if span.kind == "identifier" or not span.closed:
            continue
        out.append(lexed.text[copied : span.start])
        out.append("''" if span.kind == "literal" else " ")
        copied = span.end
    out.append(lexed.text[copied:])
    return "".join(out)


_INTERNAL_ALIAS_NAMES: frozenset[str] = frozenset(t.registry_id.lower() for t in INTERNAL_TABLES)


def _state_table_denylist() -> list[str]:
    """Backend-aware set of state-table names a non-admin internal query must
    not reference directly (everything except the ``agnes_*`` aliases).

    On DuckDB the names come from ``information_schema.tables`` in the
    system.duckdb main schema. On Postgres the system DuckDB must never be
    opened, so the names come from the SQLAlchemy model metadata (the Alembic
    source of truth) — the same tables live in PG. Adding a new sensitive
    table in a future migration is automatically covered on both backends
    without re-editing this module.
    """
    from src.repositories import use_pg

    if use_pg():
        import src.models  # noqa: F401 — registers every model on Base.metadata
        from src.db_pg import Base

        return list(Base.metadata.tables.keys())
    from src.db import get_system_db

    # get_system_db() returns a fresh cursor on the shared singleton — store it
    # and close it in a finally so a non-admin internal query doesn't leak one
    # handle per call (matches the sibling get_schema() below).
    cursor = get_system_db()
    try:
        rows = cursor.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'").fetchall()
    finally:
        cursor.close()
    return [name for (name,) in rows if name is not None]


def _sensitive_table_reference(stripped_sql: str, table_names) -> str | None:
    """Return the first non-allowlisted state table name that appears in
    ``stripped_sql``, or None if clean.

    Allowlist = the registered ``agnes_*`` internal-table IDs. ``table_names``
    is the backend-aware denylist (see :func:`_state_table_denylist`).

    ``stripped_sql`` MUST already have string literals and comments
    stripped (see ``_strip_sql_noise``). Identifier scan is
    case-insensitive word-boundary; schema-prefixed (`main.users`) and
    double-quoted (`"users"`) forms both match because the bare name
    still sits between word boundaries.
    """
    for name in table_names:
        if name is None:
            continue
        if name.lower() in _INTERNAL_ALIAS_NAMES:
            continue
        if re.search(rf"\b{re.escape(name)}\b", stripped_sql, re.IGNORECASE):
            return name
    return None


def find_internal_refs(sql: str) -> list[str]:
    """Word-boundary scan of `sql` for the registered internal table IDs.

    Returns the matched IDs (lowercase, deduped) in declaration order.
    String literals AND comments are stripped first so a literal /
    commented mention of `agnes_sessions` doesn't route the request
    into the privileged internal-query path (review #278 R2 / R3).
    """
    stripped = _strip_sql_noise(sql)
    found = {m.group(1).lower() for m in _TABLE_REF_RE.finditer(stripped)}
    # Preserve declaration order so reasoning about the resulting set is stable.
    return [t.registry_id for t in INTERNAL_TABLES if t.registry_id.lower() in found]


# Safety cap on how many rows a single internal source table may materialise
# into the ephemeral DuckDB on the Postgres path. Non-admin queries are
# RBAC-scoped to the caller's own rows (tiny); only an admin's unscoped query
# over a high-volume table (usage_events) can approach this. Exceeding it
# raises rather than risking an OOM — the one accepted behavioural divergence
# from DuckDB, and only at extreme scale.
_PG_MATERIALIZE_ROW_CAP = 1_000_000
_PG_QUERY_CANCELED_SQLSTATE = "57014"
_PG_COPY_FETCH_ROWS = 200
_PG_COPY_BATCH_ROWS = 20_000
_PG_COPY_BATCH_BYTES = 64 * 1024 * 1024
_INTERNAL_COPY_MEMORY_MB_DEFAULT = 768
_INTERNAL_COPY_MAX_CONCURRENT_DEFAULT = 2
_INTERNAL_COPY_MAX_QUEUED_DEFAULT = 8
_INTERNAL_COPY_QUEUE_TIMEOUT_S_DEFAULT = 60.0
_INTERNAL_COPY_WAIT_POLL_S = 1.0


class InternalQueryBusy(Exception):
    def __init__(self, retry_after_s: int) -> None:
        super().__init__("too many queries over built-in tables are running; retry shortly")
        self.retry_after_s = retry_after_s


def _positive_query_setting(key: str, default, kind):
    from app.instance_config import get_value

    try:
        raw = get_value("query", key, default=default)
        if isinstance(raw, bool | bytes):
            return default
        value = kind(raw)
        return value if math.isfinite(value) and value > 0 else default
    except (TypeError, ValueError, OverflowError):
        return default


def _raise_if_query_cancelled() -> None:
    if query_cancelled():
        raise duckdb.InterruptException(interrupted_reason())


class _InternalCopySlots:
    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._active = 0
        self._waiting = 0

    def acquire(self, query_timeout_s: float | None = None) -> None:
        def limit() -> int:
            with without_request_memo():
                return _positive_query_setting("internal_max_concurrent", _INTERNAL_COPY_MAX_CONCURRENT_DEFAULT, int)

        timeout_s = _positive_query_setting("internal_queue_timeout_s", _INTERNAL_COPY_QUEUE_TIMEOUT_S_DEFAULT, float)
        retry_after_s = math.ceil(timeout_s)
        if query_timeout_s and query_timeout_s > 0:
            timeout_s = min(timeout_s, query_timeout_s)
        with self._changed:
            if self._active < limit():
                self._active += 1
                return
            if self._waiting >= _positive_query_setting("internal_max_queued", _INTERNAL_COPY_MAX_QUEUED_DEFAULT, int):
                raise InternalQueryBusy(retry_after_s)
            self._waiting += 1
            give_up_at = time.monotonic() + timeout_s
            try:
                while True:
                    _raise_if_query_cancelled()
                    remaining = give_up_at - time.monotonic()
                    if remaining <= 0:
                        raise InternalQueryBusy(retry_after_s)
                    if self._active < limit():
                        self._active += 1
                        return
                    self._changed.wait(min(remaining, _INTERNAL_COPY_WAIT_POLL_S))
            finally:
                self._waiting -= 1

    def release(self) -> None:
        with self._changed:
            self._active -= 1
            self._changed.notify()


_internal_copy_slots = _InternalCopySlots()


def _open_internal_copy_duckdb():
    from src.db import _apply_memory_caps, _open_duckdb

    memory_mb = _positive_query_setting("internal_memory_limit_mb", _INTERNAL_COPY_MEMORY_MB_DEFAULT, int)
    conn = _open_duckdb(":memory:")
    _apply_memory_caps(conn, f"{memory_mb}MB", label="internal-query")
    conn.execute("SET preserve_insertion_order=true")
    return conn


def _select_list_with_json_as_text(
    source_table: str, physical_columns: list[str] | None, masks: Mapping[str, str] | None = None
) -> str:
    """Column list for ``SELECT <list> FROM source_table`` that casts every
    JSON-family column (per the SQLAlchemy model's declared type) to text.

    Issue #1310: a heterogeneous JSON column — one row a dict, another a
    list, another a scalar or NULL — arrives from the DBAPI as a
    mixed-shape Python object column. The materialise step's
    ``CREATE TABLE AS SELECT`` over that then lets DuckDB infer the column
    type per result set: a ``STRUCT`` for uniformly-shaped dict rows, a
    ``MAP`` for differently-shaped ones, and otherwise a best-effort
    ``VARCHAR`` holding Python's ``repr()`` of the value (single-quoted —
    not valid JSON). Any of those makes ``agnes_audit`` unqueryable as JSON,
    and the exact outcome silently depends on which rows happen to be in a
    given caller's RBAC-filtered result set.

    Casting each JSON column to text in the SOURCE SELECT — on BOTH
    backends, so the fix does not quietly depend on DuckDB's own
    JSON-to-pandas conversion already stringifying it — makes the
    materialised column type always a deterministic VARCHAR holding the
    engine's own canonical JSON text (Postgres' ``jsonb::text`` / DuckDB's
    ``JSON`` cast), which is queryable with ``json_extract`` / ``->>`` on
    either backend exactly like before, just now unconditionally.

    The projection is built from ``physical_columns`` — the columns the
    source table ACTUALLY has, as introspected by the caller — in physical
    order, so it selects exactly what ``SELECT *`` would have. The model
    metadata (``Base.metadata`` — PG's Alembic source of truth, mirrored by
    the DuckDB ``_vN_to_v(N+1)`` ladder in ``src/db.py``) only decides
    *which* of those columns get the JSON→text cast, so a future JSON/JSONB
    column added to a model inherits the fix with no edit here. Deriving
    the column *list* itself from the model instead would turn any
    one-sided drift between the two schema ladders (or a system.duckdb
    that hasn't finished migrating) into a hard Binder error naming a
    column the analyst never referenced — the projection must degrade like
    ``SELECT *`` did, never fail harder than it. Falls back to ``"*"``
    when the caller has no introspected columns to offer.
    """
    import sqlalchemy as sa

    import src.models  # noqa: F401 — registers every model on Base.metadata
    from src.db_pg import Base

    if not physical_columns:
        return "*"
    masks = masks or {}
    table = Base.metadata.tables.get(source_table)
    # `sa.JSON` is the generic base of both the dialect-agnostic and the
    # Postgres-specific `JSON`/`JSONB` column types, so one isinstance check
    # covers every JSON-family column regardless of which subtype a model
    # uses.
    json_cols = {c.name for c in table.columns if isinstance(c.type, sa.JSON)} if table is not None else set()
    parts = []
    for name in physical_columns:
        ident = quote_ident(name)
        expr = f"CAST({ident} AS VARCHAR)" if name in json_cols else ident
        if name in masks:
            expr = f"CASE WHEN {masks[name]} THEN {expr} END"
        parts.append(f"{expr} AS {ident}" if expr != ident else ident)
    return ", ".join(parts)


_PG_INTEGER_OIDS = frozenset({20, 21, 23})
_DUCKDB_TYPE_BY_PG_OID = {
    16: "BOOLEAN",
    20: "BIGINT",
    21: "BIGINT",
    23: "BIGINT",
    25: "VARCHAR",
    700: "DOUBLE",
    701: "DOUBLE",
    1043: "VARCHAR",
    1082: "DATE",
    1114: "TIMESTAMP",
    1184: "TIMESTAMP WITH TIME ZONE",
}
_DUCKDB_TYPE_OF_EMPTY_PG_COLUMN = {**_DUCKDB_TYPE_BY_PG_OID, 1009: "VARCHAR[]", 1700: "DOUBLE"}


def _materialisation_cap_error(table: InternalTable) -> InternalAccessError:
    return InternalAccessError(
        f"{table.registry_id!r} holds more than {_PG_MATERIALIZE_ROW_CAP} rows readable by this caller, "
        f"which is too many to query this way"
    )


def _raise_if_over_materialisation_cap(pg, table: InternalTable, where_clause: str) -> None:
    source = f"{quote_ident(table.source_table)} {where_clause}"
    rows = pg.exec_driver_sql(
        f"SELECT count(*) FROM (SELECT 1 FROM {source} LIMIT {_PG_MATERIALIZE_ROW_CAP + 1}) AS capped"
    ).scalar_one()
    if rows > _PG_MATERIALIZE_ROW_CAP:
        raise _materialisation_cap_error(table)


def _internal_copy_error(exc: Exception) -> Exception:
    if getattr(getattr(exc, "orig", None), "sqlstate", None) == _PG_QUERY_CANCELED_SQLSTATE:
        return duckdb.InterruptException(interrupted_reason())
    logger.warning("copy of built-in tables failed", exc_info=exc)
    return InternalAccessError("the built-in table copy failed; retry the query")


def _duckdb_type_of_copied_column(pg_oid: int, non_null: int, rows: int) -> str | None:
    if not non_null:
        return "INTEGER"
    if pg_oid in _PG_INTEGER_OIDS and non_null < rows:
        return "DOUBLE"
    return _DUCKDB_TYPE_BY_PG_OID.get(pg_oid)


def _create_empty_copy_from_pg(
    pg, conn, table: InternalTable, columns: list[str], masks: Mapping[str, str], select_list: str, where_clause: str
) -> bool:
    if not columns:
        return False
    source = f"{quote_ident(table.source_table)} {where_clause}"
    counts = ", ".join(
        f"count(CASE WHEN {masks[name]} THEN {quote_ident(name)} END)"
        if name in masks
        else f"count({quote_ident(name)})"
        for name in columns
    )
    rows, *non_null = pg.exec_driver_sql(
        f"SELECT count(*), {counts} FROM (SELECT * FROM {source} LIMIT {_PG_MATERIALIZE_ROW_CAP + 1}) AS capped"
    ).one()
    if rows > _PG_MATERIALIZE_ROW_CAP:
        raise _materialisation_cap_error(table)
    if not rows:
        return False
    described = pg.exec_driver_sql(f"SELECT {select_list} FROM {source} LIMIT 0")
    types = [
        _duckdb_type_of_copied_column(column[1], count, rows)
        for column, count in zip(described.cursor.description, non_null, strict=True)
    ]
    described.close()
    if None in types:
        return False
    definitions = ", ".join(
        f"{quote_ident(name)} {column_type}" for name, column_type in zip(columns, types, strict=True)
    )
    conn.execute(f"CREATE TABLE {quote_ident(_local_table(table))} ({definitions})")
    return True


def _held_bytes(value: Any) -> int:
    if isinstance(value, list):
        return sys.getsizeof(value) + sum(_held_bytes(item) for item in value)
    return sys.getsizeof(value)


def _copy_give_up_at(timeout_s: float | None) -> float | None:
    return time.monotonic() + timeout_s if timeout_s and timeout_s > 0 else None


def _raise_if_copy_stopped(give_up_at: float | None) -> None:
    _raise_if_query_cancelled()
    if give_up_at is not None and give_up_at <= time.monotonic():
        raise duckdb.InterruptException(interrupted_reason())


def _seconds_until(give_up_at: float | None) -> float | None:
    if give_up_at is None:
        return None
    remaining = give_up_at - time.monotonic()
    if remaining <= 0:
        raise duckdb.InterruptException(interrupted_reason())
    return remaining


def _bound_pg_statements(pg, give_up_at: float | None) -> None:
    remaining = _seconds_until(give_up_at)
    if remaining is not None:
        pg.exec_driver_sql(f"SET LOCAL statement_timeout = {max(1, int(remaining * 1000))}")


def _execute_copy_statement(conn, statement: str, give_up_at: float | None) -> None:
    _raise_if_query_cancelled()
    deadline = arm_query_deadline(conn, _seconds_until(give_up_at))
    try:
        conn.execute(statement)
    finally:
        if deadline is not None:
            deadline.cancel()


def _copy_rows_from_pg(pg, conn, table: InternalTable, query: str, give_up_at: float | None = None) -> None:
    import pandas as pd

    target = quote_ident(_local_table(table))
    batches: list[tuple[str, set[str]]] = []
    copied = 0

    def stage(rows: list) -> None:
        frame = pd.DataFrame(rows)
        batch = quote_ident(f"_pg_batch_{len(batches)}")
        conn.register("_pg_src_df", frame)
        _execute_copy_statement(conn, f"CREATE TABLE {batch} AS SELECT * FROM _pg_src_df", give_up_at)
        conn.unregister("_pg_src_df")
        batches.append((batch, {name for name in col_names if all(row[name] is None for row in rows)}))

    with pg.exec_driver_sql(
        query, execution_options={"stream_results": True, "max_row_buffer": _PG_COPY_FETCH_ROWS}
    ) as result:
        col_names = list(result.keys())
        description = result.cursor.description
        integer_cols = {column[0] for column in description if column[1] in _PG_INTEGER_OIDS}
        pending: list = []
        pending_bytes = 0
        for row in result.mappings():
            _raise_if_copy_stopped(give_up_at)
            copied += 1
            if copied > _PG_MATERIALIZE_ROW_CAP:
                raise _materialisation_cap_error(table)
            pending.append(row)
            pending_bytes += sum(_held_bytes(value) for value in row.values())
            if len(pending) >= _PG_COPY_BATCH_ROWS or pending_bytes >= _PG_COPY_BATCH_BYTES:
                stage(pending)
                pending = []
                pending_bytes = 0
        if pending:
            stage(pending)
    _raise_if_copy_stopped(give_up_at)
    if not batches:
        definitions = ", ".join(
            f"{quote_ident(column[0])} {_DUCKDB_TYPE_OF_EMPTY_PG_COLUMN.get(column[1], 'VARCHAR')}"
            for column in description
        )
        conn.execute(f"CREATE TABLE {target} ({definitions})")
        return
    always_null = set.intersection(*(nulls for _, nulls in batches))

    def projected(name: str, nulls: set[str]) -> str:
        if name not in nulls:
            return quote_ident(name)
        null_type = "DOUBLE" if name in integer_cols and name not in always_null else '"NULL"'
        return f"CAST(NULL AS {null_type}) AS {quote_ident(name)}"

    selects = [
        f"SELECT {', '.join(projected(name, nulls) for name in col_names)} FROM {batch}" for batch, nulls in batches
    ]
    _execute_copy_statement(conn, f"CREATE TABLE {target} AS {' UNION ALL '.join(selects)}", give_up_at)
    for batch, _ in batches:
        conn.execute(f"DROP TABLE {batch}")


def _materialized_internal_duckdb(
    refs,
    where_clauses: Mapping[str, str],
    column_masks: Mapping[str, Mapping[str, str]] | None = None,
    *,
    empty_copy: bool = False,
    give_up_at: float | None = None,
):
    """Build a fresh in-memory DuckDB holding ONLY the referenced internal
    source tables, each populated with the caller's RBAC-filtered rows read
    from Postgres. Returns ``(connection, close_callable)``.

    Security by construction: the postgres extension is NOT loaded and nothing
    is ATTACHed, so the postgres TVFs (``postgres_query`` / ``postgres_scan`` /
    ``postgres_execute``) that would bypass the string-stripping guards are
    simply unavailable. Only the (already-filtered) ``agnes_*`` source tables
    exist — base tables like ``users`` are absent (a bare reference errors), and
    because the filter is applied during materialisation, a user CTE that
    shadows an ``agnes_*`` alias still reads only the caller's rows.
    """
    from sqlalchemy.exc import SQLAlchemyError

    from src.db_pg import get_engine

    def source_of(pg, table_id: str):
        _bound_pg_statements(pg, give_up_at)
        table = INTERNAL_TABLES_BY_ID[table_id]
        phys_cols = [
            r[0]
            for r in pg.exec_driver_sql(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                f"AND table_name = '{table.source_table}' "
                "ORDER BY ordinal_position"
            ).fetchall()
        ]
        masks = (column_masks or {}).get(table_id)
        columns = _visible_columns(table, phys_cols)
        return table, columns, masks, _select_list_with_json_as_text(table.source_table, columns, masks)

    holds_slot = False
    conn = None

    def release() -> None:
        try:
            if conn is not None:
                conn.close()
        finally:
            if holds_slot:
                _internal_copy_slots.release()

    try:
        engine = get_engine()
        conn = _open_internal_copy_duckdb()
        to_copy = list(refs)
        if empty_copy:
            with engine.connect() as pg:
                to_copy = []
                for table_id in refs:
                    table, columns, masks, select_list = source_of(pg, table_id)
                    if not _create_empty_copy_from_pg(
                        pg, conn, table, columns, masks or {}, select_list, where_clauses[table_id]
                    ):
                        to_copy.append(table_id)
        if to_copy:
            _internal_copy_slots.acquire(_seconds_until(give_up_at))
            holds_slot = True
            with engine.connect() as pg:
                if not empty_copy:
                    for table_id in to_copy:
                        _bound_pg_statements(pg, give_up_at)
                        _raise_if_over_materialisation_cap(pg, INTERNAL_TABLES_BY_ID[table_id], where_clauses[table_id])
                for table_id in to_copy:
                    table, _, _, select_list = source_of(pg, table_id)
                    _copy_rows_from_pg(
                        pg,
                        conn,
                        table,
                        f"SELECT {select_list} FROM {quote_ident(table.source_table)} "
                        f"{where_clauses[table_id]} LIMIT {_PG_MATERIALIZE_ROW_CAP + 1}",
                        give_up_at,
                    )
    except (SQLAlchemyError, ValueError) as exc:
        release()
        raise _internal_copy_error(exc) from exc
    except BaseException:
        release()
        raise
    return conn, release


def _materialized_internal_duckdb_from_duckdb(
    refs,
    where_clauses: Mapping[str, str],
    column_masks: Mapping[str, Mapping[str, str]] | None = None,
    give_up_at: float | None = None,
):
    """DuckDB-backend analog of :func:`_materialized_internal_duckdb`.

    Reads the caller's RBAC-filtered rows from the shared ``system.duckdb`` and
    copies them into a FRESH ``:memory:`` DuckDB holding ONLY the referenced
    ``agnes_*`` source tables. Returns ``(connection, close_callable)``.

    Security by construction (used for NON-admin queries): base state tables
    (``users``, ``personal_access_tokens``, ``audit_log``, ``resource_grants``,
    …) simply do not exist in this connection, so any reference to them fails to
    resolve — no string-stripping / denylist is load-bearing, and the SQL-lexer
    desync bypasses (dollar-quoted ``$$…$$`` or ``E'\\''`` escape strings that
    can smuggle a base-table reference past a regex scanner) are structurally
    impossible. Admins keep the shared read path (they are authorised to read
    the raw tables and their unscoped queries should not be row-capped here).

    We do NOT open a second (read-only) handle to the system.duckdb FILE: DuckDB
    serialises file handles process-wide, so a second handle/ATTACH to the
    already-open system.duckdb is rejected (see the handle-conflict history in
    ``execute_internal_query``'s docstring). Copying rows via the existing shared
    connection into an independent ``:memory:`` db sidesteps that entirely.
    """
    from src.db import get_system_db

    _internal_copy_slots.acquire(_seconds_until(give_up_at))
    mem = None
    try:
        src = get_system_db()
        try:
            mem = _open_internal_copy_duckdb()
            for table_id in refs:
                table = INTERNAL_TABLES_BY_ID[table_id]
                where_clause = where_clauses[table_id]
                phys_cols = [
                    r[0]
                    for r in src.execute(
                        "SELECT column_name FROM information_schema.columns WHERE table_name = ? ORDER BY ordinal_position",
                        [table.source_table],
                    ).fetchall()
                ]
                masks = (column_masks or {}).get(table_id)
                select_list = _select_list_with_json_as_text(
                    table.source_table, _visible_columns(table, phys_cols), masks
                )
                q = f"SELECT {select_list} FROM {table.source_table} {where_clause} LIMIT {_PG_MATERIALIZE_ROW_CAP + 1}"
                deadline = arm_query_deadline(src, _seconds_until(give_up_at))
                try:
                    fetched = src.execute(q)
                    column_types = [(column[0], str(column[1])) for column in fetched.description]
                    src_df = fetched.fetch_df()
                finally:
                    if deadline is not None:
                        deadline.cancel()
                if len(src_df) > _PG_MATERIALIZE_ROW_CAP:
                    raise _materialisation_cap_error(table)
                if src_df.empty:
                    definitions = ", ".join(f"{quote_ident(name)} {column_type}" for name, column_type in column_types)
                    mem.execute(f"CREATE TABLE {quote_ident(_local_table(table))} ({definitions})")
                    continue
                mem.register("_src_df", src_df)
                _execute_copy_statement(
                    mem, f"CREATE TABLE {quote_ident(_local_table(table))} AS SELECT * FROM _src_df", give_up_at
                )
                mem.unregister("_src_df")
        finally:
            src.close()
    except BaseException:
        try:
            if mem is not None:
                mem.close()
        finally:
            _internal_copy_slots.release()
        raise

    def close() -> None:
        try:
            mem.close()
        finally:
            _internal_copy_slots.release()

    return mem, close


def execute_internal_query(
    system_db_path: str,
    user: dict[str, Any],
    is_admin: bool,
    sql: str,
    limit: int = 1000,
    timeout_s: float | None = None,
    *,
    max_bytes: int = 0,
    unscoped_tables: frozenset[str] | None = None,
    shared_tables: frozenset[str] = frozenset(),
    withhold_transcript_derived: bool = False,
    withhold_transcript_columns: bool = False,
    reads_transcripts: bool = False,
    plan_only: bool = False,
) -> tuple[list[str], list[tuple], bool]:
    """Run a SELECT against per-request-scoped internal views.

    ``unscoped_tables`` names the tables read without the row filter; left out,
    that is every table for an admin and none otherwise. A statement that names
    any other table runs with the non-admin guards. ``withhold_transcript_derived``
    is passed on to :func:`build_filter_clause`.

    ``timeout_s`` arms the same wall-clock deadline the analytics path uses
    (:func:`src.query_deadline.arm_query_deadline`) on this statement's own
    cursor: past it the statement raises ``duckdb.InterruptException``.
    Interrupting the cursor, not the connection, matters on the admin path,
    where the connection is the shared system-DuckDB singleton.

    Approach: wrap the user SQL in a CTE prefix that defines one
    ``agnes_*`` alias per referenced internal table, each scoped to the
    caller's rows (admin → unscoped). We then ``SELECT * FROM (<user_sql>)``
    inside the wrapper. DuckDB resolves the CTE aliases when it parses
    the user_sql; the caller never sees the real ``usage_*`` tables.

    Why a CTE wrapper instead of TEMP VIEW or ATTACH:

      - ``duckdb.connect(path, read_only=True)`` from a fresh handle is
        rejected when the app's main connection already holds
        ``system.duckdb`` open RW: "Can't open a connection to same
        database file with a different configuration than existing
        connections".
      - ``ATTACH '<path>' AS sys (READ_ONLY)`` from a :memory: handle is
        rejected with "Binder Error: Unique file handle conflict — the
        database file is already attached by …": DuckDB serialises file
        handles process-wide, so two connections can't reach the same
        ``.duckdb`` file even at different attach points.
      - ``TEMP VIEW`` on the shared singleton connection bleeds across
        concurrent requests (TEMP VIEWS are connection-scoped, and the
        request-handler pool reuses the same handle).

      CTE wrap leaves no residual state on the connection and isolates
      naturally per request. The SQL stays in SELECT space; existing
      keyword-denylist + sanitised-username defenses still apply.
    """
    # The SELECT-only guard upstream (_assert_select_only) tolerates one
    # trailing semicolon, but it would terminate the CTE-wrapped subquery
    # below early; strip the same single trailing semicolon here.
    # Raw (not comment-aware) is enough HERE, and only here: the single
    # caller is `/api/query`'s `execute_query`, which already normalized the
    # real terminator away against a comments-masked copy before routing an
    # internal-source statement to this function. What reaches this strip is
    # therefore at most a `;` left inside a trailing comment, where removing
    # it changes comment text and nothing else. This stays as a second,
    # defensive pass rather than being deleted — the wrap below must never
    # embed a terminator, whatever a future caller hands in.
    sql = strip_one_trailing_semicolon(sql)

    refs = find_internal_refs(sql)
    if not refs:
        raise InternalAccessError("no internal-table references in SQL")

    # Lazy import to avoid a hard cycle (src.db imports go via repositories
    # which then end up importing access in some test paths).
    from src.db import get_system_db
    from src.repositories import use_pg

    # On a Postgres-backed instance the internal source tables live in PG, not
    # the DuckDB system file. To keep the analyst's arbitrary DuckDB SQL behaving
    # identically on both backends we still execute it in DuckDB, but over a
    # fresh in-memory handle into which the caller's RBAC-filtered rows have been
    # materialised from PG (see _materialized_internal_duckdb). The postgres
    # extension is deliberately NOT loaded / nothing is ATTACHed, so its
    # string-arg table functions can't be used to bypass the identifier guards.
    # ``pg`` selects that path.
    pg = use_pg()

    # Non-admins are NOT allowed to reference any state table outside the
    # registered agnes_* aliases. The CTE wrapper only scopes those aliases;
    # a direct FROM on the base table (`usage_session_summary`, `audit_log`,
    # `users`, `personal_access_tokens`, etc.) would bypass row-level RBAC and
    # leak other users' data. The denylist comes from `_state_table_denylist()`,
    # which is backend-aware — DuckDB `information_schema.tables` on DuckDB,
    # SQLAlchemy model metadata on Postgres (the system DuckDB is never opened
    # there) — so every state table that is NOT one of the agnes_* aliases is
    # sensitive. This is future-proof on both backends: new tables added by
    # later migrations are automatically covered without re-editing this module.
    #
    # Admin path is unaffected — admins have legitimate need to read
    # raw rows, and the filter clause is empty for them anyway.
    if unscoped_tables is None:
        unscoped_tables = frozenset(refs) if is_admin else frozenset()
    unscoped_tables = unscoped_tables - SHARED_USAGE_TABLE_IDS
    column_masks = (
        {table_id: transcript_column_masks(INTERNAL_TABLES_BY_ID[table_id], user) for table_id in refs}
        if withhold_transcript_columns
        else {}
    )
    restricted = not is_admin or any(table_id not in unscoped_tables for table_id in refs) or any(column_masks.values())
    if restricted:
        stripped = _strip_sql_noise(sql)
        # Backend-aware denylist — never opens the system DuckDB on Postgres.
        sensitive = _sensitive_table_reference(stripped, _state_table_denylist())
        if sensitive is not None:
            raise InternalAccessError(
                f"non-admin SQL cannot reference table {sensitive!r}; query one of the agnes_* aliases instead"
            )
    where_clauses = {
        table_id: build_filter_clause(
            INTERNAL_TABLES_BY_ID[table_id],
            user,
            table_id in unscoped_tables,
            withhold_transcript_derived=withhold_transcript_derived,
            shared=table_id in shared_tables,
            reads_transcripts=reads_transcripts,
        )
        for table_id in refs
    }
    cte_parts = []
    for table_id in refs:
        table = INTERNAL_TABLES_BY_ID[table_id]
        where_clause = "" if pg or table_id in shared_tables else where_clauses[table_id]
        source = quote_ident(_local_table(table)) if pg or restricted else table.source_table
        # Identical on both backends: the agnes_* alias selects from the source
        # table. On PG that table is a per-request DuckDB copy holding only the
        # caller's RBAC-filtered rows (built by _materialized_internal_duckdb),
        # so the boundary is the materialisation, not this CTE.
        cte_parts.append(f"{table.registry_id} AS (SELECT * FROM {source} {where_clause})")
    cte_prefix = "WITH " + ", ".join(cte_parts)
    # `terminate_subquery_body` guards a trailing line comment (left behind
    # once the `;` above is stripped) from swallowing the closing paren.
    wrapper_prefix = f"{cte_prefix} SELECT * FROM (\n"
    body = terminate_subquery_body(sql)
    wrapped = f"{wrapper_prefix}{body}) AS _agnes_user_query"

    give_up_at = _copy_give_up_at(timeout_s)
    if pg:
        conn, _close = _materialized_internal_duckdb(
            refs, where_clauses, column_masks, empty_copy=plan_only, give_up_at=give_up_at
        )
    elif restricted:
        # DuckDB backend, non-admin: allowlist-by-construction. Materialise ONLY
        # the RBAC-filtered agnes_* source tables into a fresh :memory: DuckDB so
        # a reference to any non-agnes_* state table cannot resolve. This is the
        # PRIMARY defense against the SQL-lexer desync class (dollar-quoted / E''
        # escape strings smuggling a base-table reference past the regex
        # denylist above, which is kept only as defense-in-depth).
        conn, _close = _materialized_internal_duckdb_from_duckdb(refs, where_clauses, column_masks, give_up_at)
    else:
        # DuckDB backend, admin: read directly against the shared system.duckdb
        # singleton (authorised to read raw rows; no row-cap materialisation).
        conn = get_system_db()
        _close = conn.close
    try:
        cursor = conn.cursor()
    except BaseException:
        if _close is not None:
            _close()
        raise

    def _cleanup() -> None:
        try:
            cursor.close()
        finally:
            if _close is not None:
                _close()

    from src.sql_error_context import error_without_prefix, explain

    deadline = None
    try:
        deadline = arm_query_deadline(cursor, _seconds_until(give_up_at))
        if plan_only:
            explain(cursor, wrapped)
            return [], [], False
        rows, truncated = cursor_rows(cursor.execute(wrapped), limit, max_bytes)
        cols = [d[0] for d in cursor.description] if cursor.description else []
        return cols, rows, truncated
    except duckdb.Error as exc:
        unwrapped = error_without_prefix(exc, wrapper_prefix, body)
        if unwrapped is exc:
            raise
        raise unwrapped from exc
    finally:
        if deadline is not None:
            deadline.cancel()
        try:
            _cleanup()
        except Exception:
            logger.exception("close() failed on internal-query cursor")


# ---------------------------------------------------------------------------
# Schema introspection — feeds /api/v2/schema/{id} for internal tables
# ---------------------------------------------------------------------------


def get_schema(system_db_path: str, table_id: str) -> list[dict]:
    """Return the underlying physical schema for an internal table.

    Used by ``/api/v2/schema/<id>`` so ``agnes schema <table>`` works
    against internal sources.

    Backend-aware: on DuckDB the columns come from the shared
    ``system.duckdb`` handle's ``information_schema`` (same rationale as
    ``execute_internal_query``: opening a parallel handle to the same file is
    process-wide blocked). On Postgres the system DuckDB must never be opened
    (``get_system_db()`` raises there), so the same physical tables are read
    from Postgres' ``information_schema.columns`` via the SQLAlchemy engine.
    Both paths return the same ``[{name, type, nullable}]`` shape and are
    read-only.

    ``system_db_path`` is kept in the signature for API symmetry with the
    earlier draft, but is unused — the singleton handle already knows the
    path.
    """
    if table_id not in INTERNAL_TABLES_BY_ID:
        return []
    table = INTERNAL_TABLES_BY_ID[table_id]
    from src.repositories import use_pg

    if use_pg():
        import sqlalchemy as sa

        from src.db_pg import get_engine

        with get_engine().connect() as pg_conn:
            rows = pg_conn.execute(
                sa.text(
                    "SELECT column_name, data_type, is_nullable "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = :t "
                    "ORDER BY ordinal_position"
                ),
                {"t": table.source_table},
            ).fetchall()
        return _schema_in_visible_columns(
            table, [{"name": r[0], "type": r[1], "nullable": r[2] == "YES"} for r in rows]
        )

    from src.db import get_system_db

    cursor = get_system_db().cursor()
    try:
        rows = cursor.execute(
            "SELECT column_name, data_type, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_name = ? ORDER BY ordinal_position",
            [table.source_table],
        ).fetchall()
        return _schema_in_visible_columns(
            table, [{"name": r[0], "type": r[1], "nullable": r[2] == "YES"} for r in rows]
        )
    finally:
        try:
            cursor.close()
        except Exception:
            pass


def _schema_in_visible_columns(table: InternalTable, columns: list[dict]) -> list[dict]:
    if not table.columns:
        return columns
    return [column for column in columns if column["name"] in table.columns]
