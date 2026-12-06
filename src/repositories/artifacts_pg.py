"""Artifacts metadata — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0153_artifacts``, models
``src/models/artifacts.py``. Spec:
``docs/superpowers/specs/2026-09-15-publications-design.md`` §5.

**Transaction ownership.** Publishing a version is a two-phase dance across
the database and the object store (reserve a number and a row, upload the
blob, finalize), and promoting or deleting a version has to move the head in
the same breath. So the methods that take a ``conn`` run inside a
transaction the CALLER opened — the service does
``with repo.engine.begin() as conn:`` and passes it down — while the
self-contained reads and settings writes open their own. :attr:`engine` is
public for exactly that reason.
"""

from __future__ import annotations

import json
import time
import unicodedata
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.artifacts import ids, link_words, original_dates, search_mirror
from src.artifacts.grants import GrantDiff
from src.artifacts.ids import prefixed
from src.repositories import artifact_access_ends_pg as _ends
from src.repositories import artifact_data_approvals_pg as data_approvals
from src.artifacts.links import SNIPPET_START, SNIPPET_STOP
from src.artifacts.properties import as_map
from src.artifacts.snippet_text import plain_markdown
from src.artifacts.topics import normalize_topic
from src.repositories.artifact_previews_pg import rendered_lateral
from src.request_memo import memoized_repo_read

_PUB_COLS_BASE = (
    "id, share_id, owner_user_id, created_by_agent_id, created_by_context, title, visibility, instance_audience, "
    "password_hash, password_epoch, status, trashed_at, head_mode, head_version, next_version, comments_open, "
    "comments_visible, reader_menu, form_responses, reader_menu_hidden, design_system_ref, content_system_ref, writing_style_ref, data_mode, data_identity_user_id, "
    "refresh_min_interval_s, "
    "remote_allowed, readership_enabled, share_generation, data_generation, public_snapshot_allowed, expires_at, "
    "presentation, open_as, expiry_reminder_days, expiry_remind_editors, expiry_reminder_agent_id, expiry_revision, "
    "chat_enabled, chat_agent_id, chat_suggested_questions, live_cursors, cover_key, cover_sha256, cover_updated_at, "
    "original_created_at, original_updated_at, last_edited_at, origin, imported_from, content_kind, link_words, "
    "brain_state, brain_changed_at, brain_changed_by, brain_domain_id, "
    "created_at, updated_at"
)

_PUB_COLS = (
    f"{_PUB_COLS_BASE}, {_ends.ended_columns('id')}, {original_dates.CONTENT_EDITED_ROW_SQL} AS content_edited_at"
)

_REFERENCED_KEYS_SQL = (
    "SELECT cover_key AS k FROM artifact_versions WHERE cover_key IS NOT NULL "
    "UNION SELECT cover_key AS k FROM artifacts WHERE cover_key IS NOT NULL "
    "UNION SELECT html_key AS k FROM artifact_versions "
    "UNION SELECT source_key AS k FROM artifact_versions WHERE source_key IS NOT NULL "
    "UNION SELECT queries_key AS k FROM artifact_versions WHERE queries_key IS NOT NULL "
    "UNION SELECT imported_queries_key AS k FROM artifact_versions WHERE imported_queries_key IS NOT NULL "
    "UNION SELECT workbook_key AS k FROM artifact_versions WHERE workbook_key IS NOT NULL "
    "UNION SELECT html_key AS k FROM artifact_page_versions "
    "UNION SELECT source_key AS k FROM artifact_page_versions "
    "UNION SELECT object_key AS k FROM artifact_data_snapshots "
    "UNION SELECT object_key AS k FROM artifact_assets WHERE state IN ('pending', 'ready') "
    "UNION SELECT cover_key AS k FROM artifact_previews WHERE status = 'done' AND cover_key IS NOT NULL"
)

_IMPORT_COLS = f"{_PUB_COLS}, import_state, import_digest, import_lease_until, import_error, import_progress"

#: The data settings that decide WHICH authority produces an artifact's live
#: rows. A write that changes any of them moves ``data_generation``, which
#: retires every stored snapshot (``src.artifacts.live_data``); the other
#: data settings (cadence, readership, public snapshot) do not.
_DATA_PRODUCER_FIELDS = ("data_mode", "data_identity_user_id", "remote_allowed")

#: Wave 2 live-data/readership settings. Kept SEPARATE from
#: ``_SETTINGS_WHITELIST`` rather than folded into it: these are written by a
#: different route with a different authority check (and switching to
#: ``shared`` has an audience precondition), so letting the generic settings
#: patch reach them would route around that check.
_DATA_SETTINGS_WHITELIST = frozenset(
    {
        "data_mode",
        "data_identity_user_id",
        "refresh_min_interval_s",
        "remote_allowed",
        "readership_enabled",
        "public_snapshot_allowed",
    }
)

#: Everything a settings write is allowed to touch. ``next_version`` is
#: deliberately absent: it is the version allocator, and letting a settings
#: call rewind it would hand out a number that already has a blob.
_SETTINGS_WHITELIST = frozenset(
    {
        "title",
        "status",
        "head_mode",
        "head_version",
        "comments_open",
        "comments_visible",
        "reader_menu",
        "form_responses",
        "reader_menu_hidden",
        "visibility",
        "instance_audience",
        "design_system_ref",
        "password_hash",
        "trashed_at",
        "owner_user_id",
        "expires_at",
        "presentation",
        "open_as",
        # Wave 2 Task 5: readership is toggled through the generic settings
        # PATCH (spec §3), unlike the other wave-2 columns in
        # ``_DATA_SETTINGS_WHITELIST`` above — it carries no extra
        # authority precondition (no audience check like `data_mode="shared"`
        # does), so there is no separate-route reason to keep it out of here.
        "readership_enabled",
        # Expiry-reminder settings (migration 0168). ``expiry_revision`` is
        # deliberately absent: it is bumped by the service itself whenever
        # ``expires_at`` or ``expiry_reminder_days`` moves, never set directly
        # by a settings write.
        "expiry_reminder_days",
        "expiry_remind_editors",
        "expiry_reminder_agent_id",
        # "Ask Agnes" chat settings (migration 0170, spec §5.2). Validated
        # by ``ArtifactsService.update_settings`` (instance switch, agent
        # ownership); the service strips both from every returned artifact
        # until the reader-side surfaces ship.
        "chat_enabled",
        "chat_agent_id",
        # Suggested questions (migration 0176): a JSON list the service has
        # already normalised (bounded, trimmed, deduped) or ``None`` to clear.
        "chat_suggested_questions",
        "live_cursors",
    }
)

#: The artifact columns, qualified for the list query's joins (``users``
#: also has ``id``/``created_at``, so the bare list would be ambiguous there).
_PUB_COLS_P = ", ".join(f"p.{c.strip()}" for c in _PUB_COLS_BASE.split(",")) + f", {_ends.ended_columns('p.id')}"

#: Sort keys of :meth:`ArtifactsPgRepository.list_view`. ``opens`` sorts on
#: the VISIBLE count, so an artifact whose readership the caller may not see
#: sorts last rather than leaking its rank.
_LIST_SORT_KEYS = ("updated", "created", "title", "opens", "relevance", "spaces_first")
_BRAIN_ORIGIN = "brain"
_BRAIN_ADDED = "COALESCE(p.brain_state = 'added', FALSE)"
_IS_SPACE = "EXISTS (SELECT 1 FROM artifact_spaces sp WHERE sp.artifact_id = p.id)"


def _list_sort(sort: str) -> str:
    updated = original_dates.content_updated_sql()
    return {
        "updated": f"{updated} DESC",
        "created": f"{original_dates.created_sql()} DESC",
        "title": "lower(p.title) ASC",
        "opens": f"opens_total DESC NULLS LAST, {updated} DESC",
        "relevance": f"search_rank DESC, {_BRAIN_ADDED} DESC, {updated} DESC",
        "spaces_first": f"{_IS_SPACE} DESC, {updated} DESC",
    }[sort]


#: The caller is an Editor of the row: admin, owner, a ``manage`` group
#: grant, or a direct ``manage`` grant (``artifact_user_grants``, spec §1) —
#: a person shared with directly at Editor counts exactly like a group
#: Editor for the "may see every open thread" check.
_EDITS = (
    "(:is_admin OR p.owner_user_id = :uid OR EXISTS ("
    "SELECT 1 FROM artifact_grants mg WHERE mg.artifact_id = p.id "
    "AND mg.group_id = ANY(:groups) AND mg.level = 'manage' "
    f"AND {_ends.group_live('mg.artifact_id', 'mg.group_id')}) OR EXISTS ("
    "SELECT 1 FROM artifact_user_grants mug WHERE mug.artifact_id = p.id "
    f"AND mug.user_id = :uid AND mug.level = 'manage' AND {_ends.user_live('mug.artifact_id', 'mug.user_id')}))"
)
_OPENS_VISIBLE = f"(:opens_for_all OR (p.readership_enabled AND {_EDITS}))"

REVIEW_SORT_KEYS = ("oldest", "newest", "inbound", "opens", "title")
_REVIEW_SORTS = {
    "oldest": "f.effective_updated ASC NULLS LAST",
    "newest": "f.effective_updated DESC NULLS LAST",
    "inbound": "f.inbound_references ASC, f.effective_updated ASC NULLS LAST",
    "opens": "f.opens_total ASC NULLS LAST, f.effective_updated ASC NULLS LAST",
    "title": "lower(f.title) ASC",
}
REVIEW_AGE_BUCKETS = ("under_90_days", "90_to_365_days", "1_to_3_years", "over_3_years", "unknown")
REVIEW_SAME_TITLE_CAP = 5
REVIEW_SPACE_SUMMARY_CAP = 20
REVIEW_LINKED_FROM_CAP = 10


def _review_json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _review_summary(raw: Any) -> dict[str, Any]:
    body = _review_json(raw) or {}
    by_age = {bucket: 0 for bucket in REVIEW_AGE_BUCKETS}
    by_age.update({k: int(v) for k, v in (body.get("by_age") or {}).items()})
    return {
        "total": int(body.get("total") or 0),
        "by_origin": {k: int(v) for k, v in (body.get("by_origin") or {}).items()},
        "owner_active": int(body.get("owner_active") or 0),
        "owner_inactive": int(body.get("owner_inactive") or 0),
        "by_age": by_age,
        "zero_inbound_references": int(body.get("zero_inbound_references") or 0),
        "with_same_title": int(body.get("with_same_title") or 0),
        "by_space": [
            {"id": s["id"], "title": s["title"], "count": int(s["count"])} for s in (body.get("by_space") or [])
        ],
    }


def _review_row(r: Any) -> dict[str, Any]:
    same_count = int(r["same_title_count"] or 0)
    same_ids = list(r["same_title_ids"] or [])
    opens = None
    if r["opens_total"] is not None:
        opens = {"total": int(r["opens_total"]), "unique": int(r["opens_unique"] or 0)}
    return {
        "id": r["id"],
        "title": r["title"],
        "origin": r["origin"],
        "owner": {"id": r["owner_user_id"], "name": r["owner_name"], "active": bool(r["owner_active"])},
        "spaces": [{"id": s["id"], "title": s["title"]} for s in (_review_json(r["spaces"]) or [])],
        "original_updated_at": r["original_updated_at"],
        "last_edit_in_agnes": r["last_edit_in_agnes"],
        "effective_updated_at": r["effective_updated"],
        "age_bucket": r["age_bucket"],
        "inbound_references": int(r["inbound_references"] or 0),
        "related_links": int(r["related_links"] or 0),
        "opens_180d": opens,
        "same_title": {"count": same_count, "ids": same_ids, "truncated": same_count > len(same_ids)},
        "can_trash": bool(r["caller_manages"]),
    }


#: The caller watches this artifact through any of their channels — the list
#: page's "Watching" filter and each row's Watch toggle.
_I_WATCH = "EXISTS (SELECT 1 FROM artifact_watches aw WHERE aw.artifact_id = p.id AND aw.user_id = :uid)"


class ReservationLost(LookupError):
    """``finalize_version`` found no ``reserved`` row to flip.

    The only writer that removes a reservation behind a publish's back is
    the expiry pass (:meth:`ArtifactsPgRepository.claim_expired_reserved`):
    an upload that outlived the grace window lost its claim, and its blobs
    are already on the deletion outbox. Finalizing anyway would publish a
    version whose row no longer exists, so the publish must fail instead.
    """


def _escape_like(value: str) -> str:
    """Make ``value`` a literal inside an ``ILIKE ... ESCAPE '\\'`` pattern."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch))


def _accent_map() -> tuple[str, str]:
    letters = [(ch, _fold(ch)) for ch in map(chr, range(0xC0, 0x250))]
    folded = [(ch, base) for ch, base in letters if len(base) == 1 and base != ch]
    return "".join(ch for ch, _ in folded), "".join(base for _, base in folded)


_ACCENTED, _UNACCENTED = _accent_map()
_FOLD_TABLE = str.maketrans(_ACCENTED, _UNACCENTED)


def _folded(column: str) -> str:
    return f"(CASE WHEN {column} ~ ('[' || :acc || ']') THEN translate({column}, :acc, :unacc) ELSE {column} END)"


#: Ordering for "the strongest level these groups give me".
_LEVEL_RANK = {"contribute": 1, "manage": 2}

#: Ordering for a direct user grant's three stored levels — whether
#: ``replace_user_grants`` reports a level change as a raise or a lowering.
_USER_LEVEL_RANK = {"read": 1, "contribute": 2, "manage": 3}


def _resource_grant_reach(alias: str, include_everyone: bool) -> str:
    prefix = f"{alias}." if alias else ""
    live = _ends.resource_grant_live(alias)
    if include_everyone:
        return f"(({prefix}group_id = ANY(:groups) OR {prefix}scope = 'everyone') AND {live})"
    return f"({prefix}group_id = ANY(:groups) AND {prefix}scope IS DISTINCT FROM 'everyone' AND {live})"


#: Settings columns stored as jsonb: written through ``CAST(... AS jsonb)``
#: and decoded on read (the driver may hand jsonb back as text).
_JSON_SETTINGS = ("chat_suggested_questions", "reader_menu_hidden")


def _settings_update(fields: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """Compile a settings patch into ``(statement, params)``.

    Shared by ``update_settings`` and ``update_settings_in`` so the whitelist
    and the password-epoch coupling below live in exactly one place.

    An unknown key is a ``ValueError``, not a silent drop: the caller is a
    route handler translating user input, and a settings write that quietly
    does nothing is worse than a 400.
    """
    unknown = set(fields) - _SETTINGS_WHITELIST
    if unknown:
        raise ValueError(f"not a settings field: {sorted(unknown)}")
    params = dict(fields)
    assignments = [f"{name} = :{name}" for name in fields if name not in _JSON_SETTINGS]
    # A Python list bound straight to a jsonb column is not adapted by the
    # driver: encode it and CAST, same as ``created_by_context`` on insert.
    # ``None`` (clearing the suggested questions) stays a NULL.
    for name in _JSON_SETTINGS:
        if name in fields:
            value = fields[name]
            assignments.append(f"{name} = CAST(:{name} AS jsonb)")
            params[name] = _json(None if value is None else list(value))
    # Setting AND clearing a password must invalidate every unlock cookie
    # already issued, so the epoch moves on both.
    if "password_hash" in fields:
        assignments.append("password_epoch = password_epoch + 1")
    statement = sa.text(
        f"UPDATE artifacts SET {', '.join(assignments)}, updated_at = current_timestamp WHERE id = :__id"
    )
    return statement, params


#: The head version of ``p`` — where the list reads the summary it shows and
#: searches. ``head_version`` is NULL on an artifact with no live version, and
#: the LEFT JOIN then yields NULLs rather than dropping the row.
_HEAD_VERSION_JOIN = "LEFT JOIN artifact_versions hv ON hv.artifact_id = p.id AND hv.number = p.head_version"
_RENDERED_JOIN = rendered_lateral("p")

_TITLE_MATCH_RANK = 100

_VERIFIABLE_NUMBERS_SQL = (
    "(CASE WHEN hv.state = 'live' THEN COALESCE(jsonb_array_length(hv.queries_metrics), 0) ELSE 0 END)"
)


def _search_tsquery(param: str) -> str:
    base = f"websearch_to_tsquery('simple', :{param})"
    from app.switches import switch_value

    if not switch_value("better_search"):
        return base
    return (
        f"(CASE WHEN {base}::text = '' OR position('!' in {base}::text) > 0 THEN {base} "
        f"ELSE to_tsquery('simple', replace({base}::text, ' & ', ' | ')) END)"
    )


_SEARCH_JOIN = "LEFT JOIN artifact_search_index si ON si.artifact_id = p.id AND si.version_number = p.head_version"

_ACCESS_LABEL_SIGNED_IN_BRANCHES = f"""WHEN p.visibility = 'instance' AND p.instance_audience = 'everyone' AND {_ends.everyone_live("p.id")} THEN 'everyone'
  WHEN EXISTS (SELECT 1 FROM resource_grants eg WHERE eg.resource_type = 'artifact' AND eg.resource_id = p.id AND eg.scope = 'everyone' AND {_ends.resource_grant_live("eg")}) THEN 'everyone'
  WHEN NOT EXISTS (SELECT 1 FROM resource_grants lg WHERE lg.resource_type = 'artifact' AND lg.resource_id = p.id AND {_ends.resource_grant_live("lg")})
   AND NOT EXISTS (SELECT 1 FROM artifact_grants lag WHERE lag.artifact_id = p.id AND {_ends.group_live("lag.artifact_id", "lag.group_id")})
   AND NOT EXISTS (SELECT 1 FROM artifact_user_grants lug WHERE lug.artifact_id = p.id AND {_ends.user_live("lug.artifact_id", "lug.user_id")})
  THEN 'only_owner'
  ELSE 'selected'"""

_ACCESS_LABEL = f"""CASE
  WHEN p.visibility = 'public' AND {_ends.public_link_live("p.id")} THEN 'public'
  {_ACCESS_LABEL_SIGNED_IN_BRANCHES}
END"""

_ACCESS_LABEL_SIGNED_IN = f"""CASE
  {_ACCESS_LABEL_SIGNED_IN_BRANCHES}
END"""

_TOPIC_SQL = "lower(btrim(regexp_replace(kw.k, '\\s+', ' ', 'g')))"


def _keywords(value: Any) -> list[str]:
    """A ``keywords`` jsonb value as a list (the driver may hand back text)."""
    if isinstance(value, str):
        value = json.loads(value)
    return [str(k) for k in value] if isinstance(value, list) else []


def _summary_source(summary: str | None, source: str | None) -> str | None:
    if not summary:
        return None
    return source if source in ("author", "llm") else "author"


def _json(value: Any) -> str | None:
    return json.dumps(value) if value is not None else None


def _json_row(mapping: Any) -> dict[str, Any]:
    """A usage-event row with ``attributes`` decoded (the driver may hand it
    back as text)."""
    row = dict(mapping)
    attrs = row.get("attributes")
    if isinstance(attrs, str):
        row["attributes"] = json.loads(attrs)
    return row


def _row(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    ctx = row.get("created_by_context")
    if isinstance(ctx, str):
        row["created_by_context"] = json.loads(ctx)
    if "reader_menu_hidden" in row:
        row["reader_menu_hidden"] = _keywords(row["reader_menu_hidden"])
    imported = row.get("imported_from")
    if isinstance(imported, str):
        row["imported_from"] = json.loads(imported)
    import_progress = row.get("import_progress")
    if isinstance(import_progress, str):
        row["import_progress"] = json.loads(import_progress)
    questions = row.get("chat_suggested_questions")
    if isinstance(questions, str):
        row["chat_suggested_questions"] = json.loads(questions)
    return row


_ANN_MAX_SECTIONS = 1000
_ANN_MAX_INDEX_SECTIONS = 2000


_MEMORY_SIMS = (
    "unnest(CAST(:v_artifact AS varchar[]), CAST(:v_page AS varchar[]), CAST(:v_ordinal AS bigint[]), "
    "CAST(:v_version AS bigint[]), CAST(:v_generation AS bigint[]), CAST(:v_sim AS float8[]), "
    "CAST(:v_near AS boolean[])) AS v(artifact_id, page_id, ordinal, version_number, generation, sim, near)"
)


_WINDOW_COLUMNS = "s.page_version, s.origin, s.section_id, s.section_sha256, s.parser_version"
_WINDOW_RESULT = "r.ordinal, r.page_version, r.origin, r.section_id, r.section_sha256, r.parser_version"
CANDIDATE_WINDOWS = 2
MAX_CANDIDATE_WINDOWS = 8


def _page_rows_sql(pages: bool) -> str:
    return (
        "(s.page_id = '' OR (ap.id IS NOT NULL AND ap.trashed_at IS NULL AND ap.head_version = s.page_version))"
        if pages
        else "s.page_id = ''"
    )


def _memory_candidates_sql(where: str, *, pages: bool) -> str:
    return f"""
        WITH v AS MATERIALIZED (
          SELECT * FROM {_MEMORY_SIMS}
        ), allowed AS MATERIALIZED (
          SELECT p.id, p.title, p.head_version
            FROM (SELECT DISTINCT artifact_id FROM v) c
            JOIN artifacts p ON p.id = c.artifact_id
            LEFT JOIN users u ON u.id = p.owner_user_id
            {_HEAD_VERSION_JOIN}
           WHERE {where}
             AND p.status <> 'trashed'
        ), scored AS (
          SELECT s.artifact_id, allowed.title, s.page_id, ap.title AS page_title, s.heading_path, s.text, s.ordinal,
                 s.version_number, {_WINDOW_COLUMNS}, v.sim, v.near
            FROM v
            JOIN allowed ON allowed.id = v.artifact_id
            JOIN artifact_search_sections s
              ON s.artifact_id = v.artifact_id AND s.page_id = v.page_id AND s.ordinal = v.ordinal
             AND s.version_number = v.version_number AND s.generation = v.generation
            LEFT JOIN artifact_pages ap ON ap.id = s.page_id AND ap.artifact_id = s.artifact_id AND ap.kind = 'page'
           WHERE {_page_rows_sql(pages)}
             AND s.version_number = allowed.head_version
             AND s.model_fingerprint = :fp
             AND s.embedding IS NOT NULL
        ), ranked AS MATERIALIZED (
          SELECT scored.*, row_number() OVER (PARTITION BY artifact_id ORDER BY sim DESC, page_id, ordinal) AS rn
            FROM scored
        ), top AS (
          SELECT artifact_id FROM ranked WHERE rn = 1 AND near ORDER BY sim DESC, artifact_id LIMIT :limit
        ), counted AS (
          SELECT artifact_id, max(rn) AS found FROM ranked GROUP BY artifact_id
        ), short AS (
          SELECT 1
            FROM unnest(CAST(:v_truncated AS varchar[])) AS t(artifact_id)
            JOIN allowed ON allowed.id = t.artifact_id
            LEFT JOIN counted ON counted.artifact_id = t.artifact_id
           WHERE COALESCE(counted.found, 0) < :windows
        )
        SELECT r.artifact_id, r.title, r.page_id, r.page_title, r.heading_path, r.text, r.version_number,
               {_WINDOW_RESULT}, r.sim, r.rn, r.in_top, f.incomplete
          FROM (SELECT EXISTS (SELECT 1 FROM short) AS incomplete) f
          LEFT JOIN (
            SELECT ranked.*, ranked.artifact_id IN (SELECT artifact_id FROM top) AS in_top
              FROM ranked
             WHERE ranked.rn <= :windows
               AND (ranked.artifact_id IN (SELECT artifact_id FROM top) OR ranked.artifact_id = ANY(:include_ids))
          ) r ON TRUE
         ORDER BY r.artifact_id, r.rn
    """


def _semantic_candidates_sql(
    where: str, dims: int | None, *, pages: bool = True, index_model: str | None = None
) -> str:
    page_rows = _page_rows_sql(pages)
    sim = "1 - (s.embedding <=> CAST(:qv AS vector))"
    if dims is None:
        pool = ""
        source = "artifact_search_sections s"
    else:
        nearest = (
            search_mirror.nearest_section_keys_sql(index_model, dims)
            if index_model
            else f"""SELECT s.artifact_id, s.page_id, s.ordinal
                FROM artifact_search_sections s
               WHERE vector_dims(s.embedding) = {dims} AND s.model_fingerprint = :fp
               ORDER BY s.embedding::vector({dims}) <=> CAST(:qv AS vector({dims}))
               LIMIT :ann"""
        )
        pool = f"""ann AS MATERIALIZED (
              {nearest}
            ), """
        source = (
            "ann a JOIN artifact_search_sections s ON s.artifact_id = a.artifact_id "
            "AND s.page_id = a.page_id AND s.ordinal = a.ordinal"
        )
    return f"""
        WITH {pool}scored AS (
          SELECT s.artifact_id, p.title, s.page_id, ap.title AS page_title, s.heading_path, s.text, s.ordinal,
                 s.version_number, {_WINDOW_COLUMNS}, {sim} AS sim
            FROM {source}
            JOIN artifacts p ON p.id = s.artifact_id
            LEFT JOIN artifact_pages ap ON ap.id = s.page_id AND ap.artifact_id = s.artifact_id AND ap.kind = 'page'
            LEFT JOIN users u ON u.id = p.owner_user_id
            {_HEAD_VERSION_JOIN}
           WHERE {where}
             AND {page_rows}
             AND p.status <> 'trashed'
             AND s.version_number = p.head_version
             AND s.model_fingerprint = :fp
             AND s.embedding IS NOT NULL
        ), ranked AS (
          SELECT scored.*, row_number() OVER (PARTITION BY artifact_id ORDER BY sim DESC, page_id, ordinal) AS rn
            FROM scored
        ), top AS (
          SELECT artifact_id FROM ranked WHERE rn = 1 ORDER BY sim DESC, artifact_id LIMIT :limit
        )
        SELECT r.artifact_id, r.title, r.page_id, r.page_title, r.heading_path, r.text, r.version_number,
               {_WINDOW_RESULT}, r.sim, r.rn, r.artifact_id IN (SELECT artifact_id FROM top) AS in_top
          FROM ranked r
         WHERE r.rn <= :windows
           AND (r.artifact_id IN (SELECT artifact_id FROM top) OR r.artifact_id = ANY(:include_ids))
         ORDER BY r.artifact_id, r.rn
    """


def _semantic_entries(rows: Any) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for r in rows:
        entry = by_id.setdefault(
            r["artifact_id"],
            {
                "id": r["artifact_id"],
                "title": r["title"] or "",
                "version_number": int(r["version_number"]),
                "similarity": float(r["sim"]),
                "sections": [],
            },
        )
        entry["sections"].append(
            {
                "heading": r["heading_path"] or "",
                "text": r["text"],
                "similarity": float(r["sim"]),
                "page_id": r["page_id"] or "",
                "page_title": r["page_title"] or "",
                "ordinal": int(r["ordinal"]),
                "page_version": int(r["page_version"] or 0),
                "origin": r["origin"],
                "section_id": r["section_id"],
                "section_sha256": r["section_sha256"],
                "parser_version": r["parser_version"],
            }
        )
    return sorted(by_id.values(), key=lambda e: (-e["similarity"], e["id"]))


_ITERATIVE_SCAN_VERSION = (0, 8, 0)


def _version_tuple(text: str | None) -> tuple[int, ...]:
    parts = []
    for part in (text or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _supports_iterative_scan(conn: Connection) -> bool:
    version = conn.execute(sa.text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()
    return _version_tuple(version) >= _ITERATIVE_SCAN_VERSION


def _enable_iterative_scan(conn: Connection) -> None:
    if _supports_iterative_scan(conn):
        conn.execute(sa.text("SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true)"))


_NEARBY_JOINS = f"""
      JOIN artifacts p ON p.id = s.artifact_id
      LEFT JOIN users u ON u.id = p.owner_user_id
      {_HEAD_VERSION_JOIN}
      LEFT JOIN artifact_pages ap ON ap.id = s.page_id AND ap.artifact_id = s.artifact_id AND ap.kind = 'page'
"""


def _nearby_queries(dims: int) -> str:
    return (
        f"SELECT q.i, CAST(q.v AS vector({dims})) AS v FROM unnest(CAST(:qi AS int[]), CAST(:qv AS text[])) AS q(i, v)"
    )


def _nearby_live(where: str, pages: bool) -> str:
    return (
        f"{where} AND p.status <> 'trashed' AND s.version_number = p.head_version "
        f"AND s.model_fingerprint = :fp AND s.embedding IS NOT NULL AND s.text <> '' AND {_page_rows_sql(pages)} "
        "AND NOT (CAST(:skip_templates AS boolean) AND s.template)"
    )


def _nearby_ann_sql(where: str, dims: int, pages: bool, index_model: str | None = None) -> str:
    nearest = (
        search_mirror.nearest_sections_sql(index_model, dims)
        if index_model
        else f"""SELECT s.artifact_id, s.page_id, s.ordinal, s.version_number, s.page_version, s.model_fingerprint,
                     1 - (s.embedding::vector({dims}) <=> q.v) AS sim
                FROM artifact_search_sections s
               WHERE vector_dims(s.embedding) = {dims} AND s.artifact_id <> :source
                 AND NOT (CAST(:skip_templates AS boolean) AND s.template)
               ORDER BY s.embedding::vector({dims}) <=> q.v
               LIMIT :ann"""
    )
    return f"""
        WITH q AS MATERIALIZED ({_nearby_queries(dims)}),
        s AS MATERIALIZED (
          SELECT q.i, n.*
            FROM q CROSS JOIN LATERAL (
              {nearest}
            ) n
        )
        SELECT s.i, s.artifact_id, s.page_id, s.sim,
               COALESCE(s.version_number = p.head_version AND s.model_fingerprint = :fp
                        AND {_page_rows_sql(pages)}, FALSE) AS usable,
               CAST(NULL AS bigint) AS listed
          FROM s
          {_NEARBY_JOINS}
         WHERE {where} AND p.status <> 'trashed' AND p.id <> :source
        UNION ALL
        SELECT q.i, CAST(NULL AS varchar), CAST(NULL AS varchar), CAST(NULL AS float8), FALSE, count(s.i)
          FROM q LEFT JOIN s ON s.i = q.i
         GROUP BY q.i
    """


def _nearby_memory_sql(where: str, pages: bool) -> str:
    return f"""
        WITH v AS MATERIALIZED (
          SELECT * FROM unnest(CAST(:v_i AS int[]), CAST(:v_artifact AS varchar[]), CAST(:v_page AS varchar[]),
                               CAST(:v_ordinal AS bigint[]), CAST(:v_version AS bigint[]),
                               CAST(:v_generation AS bigint[]), CAST(:v_sim AS float8[]))
                 AS v(i, artifact_id, page_id, ordinal, version_number, generation, sim)
        )
        SELECT v.i, v.artifact_id, v.page_id, v.sim,
               COALESCE(s.artifact_id IS NOT NULL AND s.version_number = p.head_version
                        AND s.model_fingerprint = :fp AND {_page_rows_sql(pages)}, FALSE) AS usable
          FROM v
          JOIN artifacts p ON p.id = v.artifact_id
          LEFT JOIN users u ON u.id = p.owner_user_id
          {_HEAD_VERSION_JOIN}
          LEFT JOIN artifact_search_sections s
            ON s.artifact_id = v.artifact_id AND s.page_id = v.page_id AND s.ordinal = v.ordinal
           AND s.version_number = v.version_number AND s.generation = v.generation
          LEFT JOIN artifact_pages ap ON ap.id = v.page_id AND ap.artifact_id = v.artifact_id AND ap.kind = 'page'
         WHERE {where} AND p.status <> 'trashed' AND p.id <> :source
           AND NOT (CAST(:skip_templates AS boolean) AND COALESCE(s.template, FALSE))
    """


def _nearby_pool_sql(page_level: bool) -> str:
    pool = "SELECT * FROM unnest(CAST(:pool_artifact AS varchar[]), CAST(:pool_page AS varchar[])) AS c(artifact_id, page_id)"
    match = "c.artifact_id = s.artifact_id" + (" AND c.page_id = s.page_id" if page_level else "")
    return f"EXISTS (SELECT 1 FROM ({pool}) c WHERE {match})"


def _nearby_exact_sql(where: str, dims: int, pages: bool, page_level: bool) -> str:
    group = "s.artifact_id, s.page_id" if page_level else "s.artifact_id"
    return f"""
        WITH q AS MATERIALIZED ({_nearby_queries(dims)}),
        t AS MATERIALIZED (
          SELECT s.artifact_id, s.page_id, s.ordinal, s.heading_path, s.version_number, s.page_version, s.generation,
                 s.embedding::vector({dims}) AS embedding, count(*) OVER (PARTITION BY {group}) AS total
            FROM artifact_search_sections s
            {_NEARBY_JOINS}
           WHERE {_nearby_pool_sql(page_level)} AND p.id <> :source AND vector_dims(s.embedding) = {dims}
             AND {_nearby_live(where, pages)}
        )
        SELECT q.i, t.artifact_id, t.page_id, t.ordinal, t.heading_path, t.version_number, t.page_version,
               t.generation, t.total, d.sim
          FROM t CROSS JOIN q
          CROSS JOIN LATERAL (
            SELECT 1 - (t.embedding <=> q.v) AS sim
          ) d
         WHERE d.sim >= :threshold
    """


def _nearby_valid_sql(where: str, pages: bool) -> str:
    return f"""
        WITH v AS MATERIALIZED (
          SELECT * FROM unnest(CAST(:v_artifact AS varchar[]), CAST(:v_page AS varchar[]),
                               CAST(:v_ordinal AS bigint[]), CAST(:v_generation AS bigint[]))
                 AS v(artifact_id, page_id, ordinal, generation)
        )
        SELECT s.artifact_id, s.page_id, s.ordinal, s.heading_path, s.version_number, s.page_version, s.generation
          FROM v
          JOIN artifact_search_sections s
            ON s.artifact_id = v.artifact_id AND s.page_id = v.page_id AND s.ordinal = v.ordinal
           AND s.generation = v.generation
          {_NEARBY_JOINS}
         WHERE p.id <> :source AND {_nearby_live(where, pages)}
    """


def _nearby_hydrate_sql(where: str, pages: bool) -> str:
    return f"""
        WITH v AS MATERIALIZED (
          SELECT * FROM unnest(CAST(:v_artifact AS varchar[]), CAST(:v_page AS varchar[]),
                               CAST(:v_ordinal AS bigint[]), CAST(:v_version AS bigint[]),
                               CAST(:v_page_version AS bigint[]), CAST(:v_generation AS bigint[]))
                 AS v(artifact_id, page_id, ordinal, version_number, page_version, generation)
        )
        SELECT s.artifact_id, s.page_id, s.ordinal, s.heading_path, s.text, p.title, ap.title AS page_title,
               s.section_id, s.section_sha256
          FROM v
          JOIN artifact_search_sections s
            ON s.artifact_id = v.artifact_id AND s.page_id = v.page_id AND s.ordinal = v.ordinal
           AND s.version_number = v.version_number AND s.page_version = v.page_version
           AND s.generation = v.generation
          {_NEARBY_JOINS}
         WHERE p.id <> :source AND {_nearby_live(where, pages)}
    """


class ArtifactsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        """The SQLAlchemy engine, so a caller can own a multi-step transaction."""
        return self._engine

    def live_guest_count(self, artifact_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM artifact_guests "
                        "WHERE artifact_id = :a AND revoked_at IS NULL AND expires_at > now()"
                    ),
                    {"a": artifact_id},
                ).scalar_one()
            )

    @contextmanager
    def reach_lock(self, artifact_id: str) -> Iterator[None]:
        """Serialize every change to WHO an artifact's data reaches.

        The sharing route (grant rows) and the data-settings / visibility
        writes (backing account, ``data_mode``, public or instance-wide
        reach) each validate the audience rule against the OTHER side's
        stored state. Run concurrently, both can pass against the old state
        and commit a combination neither would accept. Each takes this lock,
        re-reads under it, validates, writes, and releases it only after its
        writes committed — so the second always validates against the first.

        A transaction-scoped advisory lock rather than ``SELECT … FOR
        UPDATE`` on the artifact row: the writes it guards commit through
        their own connections (the generic grants repository, the
        share-generation bump), and a row lock held here would make those
        UPDATEs wait on the very request that holds it.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"artifact-reach:{artifact_id}"},
            )
            yield

    # -- the artifact row ------------------------------------------
    def create(
        self,
        *,
        owner_user_id: str,
        title: str,
        visibility: str,
        instance_audience: str,
        artifact_id: str | None = None,
        comments_open: bool = True,
        comments_visible: bool = True,
        reader_menu: bool,
        reader_menu_hidden: list[str] | None = None,
        created_by_agent_id: str | None = None,
        created_by_context: dict[str, Any] | None = None,
        design_system_ref: str | None = None,
        content_system_ref: str | None = None,
        writing_style_ref: str | None = None,
        origin: str = "person",
        content_kind: str = "document",
    ) -> dict[str, Any]:
        """Create one artifact. ``share_id`` starts life equal to ``id``.

        They are separate columns because ``rotate_share_id`` moves one and
        not the other: the id is the stable handle every internal reference
        uses, the share id is the part of the public URL a rotation burns.
        """
        pub_id = artifact_id or ids.new_id()
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO artifacts
                      (id, share_id, owner_user_id, created_by_agent_id, created_by_context, title,
                       visibility, instance_audience, comments_open, comments_visible, reader_menu,
                       reader_menu_hidden, design_system_ref, content_system_ref, writing_style_ref, origin,
                       content_kind)
                    VALUES
                      (:id, :id, :owner, :agent, CAST(:ctx AS jsonb), :title, :vis, :aud, :avm, :cm, :rm,
                       CAST(:rmh AS jsonb), :ds, :cs, :ws, :origin, :kind)
                    """
                ),
                {
                    "id": pub_id,
                    "owner": owner_user_id,
                    "agent": created_by_agent_id,
                    "ctx": _json(created_by_context),
                    "title": title,
                    "vis": visibility,
                    "aud": instance_audience,
                    "avm": bool(comments_open),
                    "cm": bool(comments_visible),
                    "rm": reader_menu,
                    "rmh": _json(list(reader_menu_hidden or [])),
                    "ds": design_system_ref,
                    "cs": content_system_ref,
                    "ws": writing_style_ref,
                    "origin": origin,
                    "kind": content_kind,
                },
            )
        return self.get(pub_id)  # type: ignore[return-value]

    @memoized_repo_read("artifact")
    def get(self, artifact_id: str) -> dict[str, Any] | None:
        return self._one("id = :v", artifact_id)

    def get_many(self, artifact_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not artifact_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_PUB_COLS} FROM artifacts WHERE id = ANY(:ids) AND import_state IS NULL"),
                {"ids": list(artifact_ids)},
            ).mappings()
            return {r["id"]: _row(r) for r in rows}

    def get_many_with_heads(self, artifact_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not artifact_ids:
            return {}
        if len(artifact_ids) > 1000:
            raise ValueError("Read at most 1000 artifact heads at once")
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT a.*, {_ends.ended_columns('a.id')}, h.state AS index_head_state, "
                    "h.summary AS index_summary, h.cover_key AS index_head_cover_key, "
                    "h.cover_sha256 AS index_head_cover_sha256, "
                    "rendered.* FROM artifacts a "
                    "LEFT JOIN artifact_versions h ON h.artifact_id = a.id AND h.number = a.head_version "
                    f"{rendered_lateral('a')} "
                    "WHERE a.id = ANY(:ids) AND a.import_state IS NULL"
                ),
                {"ids": artifact_ids},
            ).mappings()
            return {row["id"]: _row(row) for row in rows}

    def levels_for_artifacts(
        self,
        artifact_ids: list[str],
        user_id: str,
        group_ids: list[str],
        *,
        include_everyone: bool,
    ) -> dict[str, str]:
        if not artifact_ids:
            return {}
        if len(artifact_ids) > 1000:
            raise ValueError("Read at most 1000 artifact levels at once")
        audience = _resource_grant_reach("", include_everyone)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT resource_id AS artifact_id, 'read' AS level FROM resource_grants "
                    "WHERE resource_type = 'artifact' AND resource_id = ANY(:ids) "
                    f"AND {audience} "
                    "UNION ALL SELECT artifact_id, level FROM artifact_grants "
                    "WHERE artifact_id = ANY(:ids) AND group_id = ANY(:groups) "
                    f"AND {_ends.group_live('artifact_grants.artifact_id', 'artifact_grants.group_id')} "
                    "UNION ALL SELECT artifact_id, level FROM artifact_user_grants "
                    "WHERE artifact_id = ANY(:ids) AND user_id = :uid "
                    f"AND {_ends.user_live('artifact_user_grants.artifact_id', 'artifact_user_grants.user_id')}"
                ),
                {"ids": artifact_ids, "groups": group_ids, "uid": user_id},
            ).mappings()
            levels: dict[str, str] = {}
            for row in rows:
                key, level = row["artifact_id"], row["level"]
                if _USER_LEVEL_RANK.get(level, 0) > _USER_LEVEL_RANK.get(levels.get(key, ""), 0):
                    levels[key] = level
            return levels

    def get_in(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        for_update: bool = False,
        for_share: bool = False,
        include_import: bool = False,
    ) -> dict[str, Any] | None:
        """:meth:`get`, in the caller's transaction.

        The live-data refresh needs it: its fencing check ("is this still the
        head version, and is my generation still the newest?") has to read the
        artifact inside the same transaction that writes the snapshots, or
        the answer is already stale by the time it is acted on.

        ``for_update`` row-locks the artifact until the caller commits. Every
        change of the authority a snapshot answers for (data settings,
        sharing, reach) UPDATEs this row, so the refresh commit and such a
        change are serialized: the change either lands first and the fence
        sees it, or waits for the snapshots and then retires them.
        """
        lock = " FOR UPDATE" if for_update else " FOR SHARE" if for_share else ""
        barrier = "" if include_import else " AND import_state IS NULL"
        columns = f"{_PUB_COLS}, import_state" if include_import else _PUB_COLS
        row = (
            conn.execute(sa.text(f"SELECT {columns} FROM artifacts WHERE id = :v{barrier}{lock}"), {"v": artifact_id})
            .mappings()
            .first()
        )
        return _row(row)

    def get_import_operation(self, artifact_id: str, owner_user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_PUB_COLS}, import_state, import_digest, import_lease_until, import_error, "
                        "import_progress FROM artifacts "
                        "WHERE id = :id AND owner_user_id = :owner "
                        "AND (import_state IS NOT NULL OR imported_from IS NOT NULL)"
                    ),
                    {"id": artifact_id, "owner": owner_user_id},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def list_import_operations_to_recover(self, now: datetime, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, owner_user_id, import_state, import_digest, import_lease_until, import_error "
                        "FROM artifacts WHERE import_state = 'failed' OR "
                        "(import_state = 'importing' AND (import_lease_until IS NULL OR import_lease_until < :now)) "
                        "ORDER BY created_at, id LIMIT :limit"
                    ),
                    {"now": now, "limit": max(1, min(int(limit), 1000))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def import_accept_lock(self, conn: Connection) -> None:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact-import-accept'))"))

    def create_import_operation(
        self,
        conn: Connection,
        *,
        artifact_id: str,
        owner_user_id: str,
        title: str,
        visibility: str,
        instance_audience: str,
        reader_menu: bool,
        digest: str | None,
        lease_seconds: int,
        progress: dict[str, Any],
        imported_from: dict[str, Any] | None,
        origin: str = "person",
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu, import_state, import_digest, import_lease_until, import_progress, imported_from, origin) "
                "VALUES (:id, :id, :owner, :title, :vis, :aud, :rm, 'importing', :digest, "
                "now() + (:lease * interval '1 second'), CAST(:progress AS jsonb), CAST(:origin AS jsonb), :kind)"
            ),
            {
                "id": artifact_id,
                "owner": owner_user_id,
                "title": title,
                "vis": visibility,
                "aud": instance_audience,
                "rm": reader_menu,
                "digest": digest,
                "lease": lease_seconds,
                "progress": json.dumps(progress),
                "origin": _json(imported_from),
                "kind": origin,
            },
        )

    def find_import(
        self,
        conn: Connection,
        *,
        owner_user_id: str,
        digest: str | None = None,
        key: str | None = None,
        export_id: str | None = None,
    ) -> dict[str, Any] | None:
        if digest is not None:
            where = "import_digest = :v AND (import_state IS NULL OR import_state = 'importing')"
            value = digest
        elif key is not None:
            where = "import_progress ->> 'idempotency_key' = :v AND import_state IS DISTINCT FROM 'failed'"
            value = key
        elif export_id is not None:
            where = "import_progress ->> 'export_id' = :v AND import_state IS DISTINCT FROM 'failed'"
            value = export_id
        else:
            raise ValueError("find_import needs a digest, a key or an export id")
        row = (
            conn.execute(
                sa.text(
                    f"SELECT {_IMPORT_COLS} FROM artifacts WHERE owner_user_id = :owner AND {where} "
                    "ORDER BY created_at, id LIMIT 1"
                ),
                {"owner": owner_user_id, "v": value},
            )
            .mappings()
            .first()
        )
        return _row(row)

    def count_importing(self, conn: Connection, *, owner_user_id: str | None = None) -> int:
        where = "import_state = 'importing' AND import_lease_until > now()"
        params: dict[str, Any] = {}
        if owner_user_id is not None:
            where += " AND owner_user_id = :owner"
            params["owner"] = owner_user_id
        return int(conn.execute(sa.text(f"SELECT count(*) FROM artifacts WHERE {where}"), params).scalar_one())

    def get_import_row(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_IMPORT_COLS} FROM artifacts WHERE id = :id AND import_state IS NOT NULL"),
                    {"id": artifact_id},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def take_import_lease(self, artifact_id: str, token: str, ttl_seconds: int) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE artifacts SET import_progress = jsonb_set(coalesce(import_progress, '{}'::jsonb), "
                        "'{lease}', to_jsonb(CAST(:token AS text))), "
                        "import_lease_until = now() + (:ttl * interval '1 second') "
                        "WHERE id = :id AND import_state = 'importing' "
                        "AND (import_progress ->> 'lease' IS NULL OR import_lease_until < now()) "
                        f"RETURNING {_IMPORT_COLS}"
                    ),
                    {"id": artifact_id, "token": token, "ttl": ttl_seconds},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def fence_import(
        self, conn: Connection, artifact_id: str, owner_user_id: str, token: str, ttl_seconds: int
    ) -> str | None:
        renewed = conn.execute(
            sa.text(
                "UPDATE artifacts a SET import_lease_until = now() + (:ttl * interval '1 second') "
                "WHERE a.id = :id AND a.import_state = 'importing' AND a.owner_user_id = :owner "
                "AND a.import_progress ->> 'lease' = :token AND a.import_lease_until > now() "
                "AND EXISTS (SELECT 1 FROM users u WHERE u.id = a.owner_user_id AND u.active IS NOT FALSE) "
                "RETURNING a.id"
            ),
            {"id": artifact_id, "owner": owner_user_id, "token": token, "ttl": ttl_seconds},
        ).first()
        if renewed is not None:
            return None
        state = (
            conn.execute(
                sa.text(
                    "SELECT import_state, import_progress ->> 'lease' AS lease, import_lease_until > now() AS live "
                    "FROM artifacts WHERE id = :id"
                ),
                {"id": artifact_id},
            )
            .mappings()
            .first()
        )
        if state is None:
            return "gone"
        if state["import_state"] != "importing":
            return "not_importing"
        if state["lease"] != token or not state["live"]:
            return "lease_lost"
        return "owner_inactive"

    def record_import_progress(self, conn: Connection, artifact_id: str, path: list[str], value: Any) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET import_progress = jsonb_set(coalesce(import_progress, '{}'::jsonb), "
                "CAST(:path AS text[]), CAST(:value AS jsonb), true) WHERE id = :id AND import_state = 'importing'"
            ),
            {"id": artifact_id, "path": path, "value": json.dumps(value)},
        )

    def fail_import(self, artifact_id: str, token: str, error: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE artifacts SET import_state = 'failed', import_error = :error, "
                    "import_lease_until = now() "
                    "WHERE id = :id AND import_state = 'importing' AND import_progress ->> 'lease' = :token"
                ),
                {"id": artifact_id, "token": token, "error": error[:1000]},
            )
        return bool(result.rowcount)

    def fail_unleased_in(self, conn: Connection, artifact_id: str, error: str) -> bool:
        result = conn.execute(
            sa.text(
                "UPDATE artifacts SET import_state = 'failed', import_error = :error, "
                "import_lease_until = now() WHERE id = :id AND import_state = 'importing' "
                "AND import_progress ->> 'lease' IS NULL"
            ),
            {"id": artifact_id, "error": error[:1000]},
        )
        return bool(result.rowcount)

    def fail_unleased_import(self, artifact_id: str, error: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE artifacts SET import_state = 'failed', import_error = :error, "
                    "import_lease_until = now() WHERE id = :id AND import_state = 'importing' "
                    "AND import_progress ->> 'lease' IS NULL"
                ),
                {"id": artifact_id, "error": error[:1000]},
            )
        return bool(result.rowcount)

    def reset_import_allocator(self, conn: Connection, artifact_id: str) -> list[str]:
        keys: list[str] = []
        reserved = conn.execute(
            sa.text(
                "DELETE FROM artifact_versions WHERE artifact_id = :id AND state = 'reserved' "
                "RETURNING html_key, source_key, queries_key, imported_queries_key, cover_key, workbook_key"
            ),
            {"id": artifact_id},
        ).all()
        pages = conn.execute(
            sa.text(
                "DELETE FROM artifact_page_versions v USING artifact_pages p WHERE v.page_id = p.id "
                "AND p.artifact_id = :id AND v.state = 'reserved' RETURNING v.html_key, v.source_key"
            ),
            {"id": artifact_id},
        ).all()
        for row in (*reserved, *pages):
            keys.extend(k for k in row if k)
        return keys

    def delete_reserved_version(self, conn: Connection, artifact_id: str, number: int) -> bool:
        result = conn.execute(
            sa.text("DELETE FROM artifact_versions WHERE artifact_id = :id AND number = :n AND state = 'reserved'"),
            {"id": artifact_id, "n": number},
        )
        return bool(result.rowcount)

    def referenced_among(self, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT k FROM ({_REFERENCED_KEYS_SQL}) refs WHERE k = ANY(:keys)"), {"keys": list(keys)}
            ).scalars()
            return {k for k in rows if k}

    def set_version_import_meta(
        self,
        conn: Connection,
        artifact_id: str,
        number: int,
        *,
        author_name: str | None,
        created_at: datetime | None,
        original_id: str,
        queries_key: str | None,
        summary_source: str | None,
    ) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET imported_author_name = :author, imported_created_at = :created, "
                "imported_original_id = :original, imported_queries_key = :queries, "
                "summary_source = CASE WHEN summary IS NULL THEN summary_source "
                "ELSE coalesce(:summary_source, summary_source) END "
                "WHERE artifact_id = :id AND number = :n"
            ),
            {
                "id": artifact_id,
                "n": number,
                "author": author_name,
                "created": created_at,
                "original": original_id,
                "queries": queries_key,
                "summary_source": summary_source,
            },
        )

    def mark_imported(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        origin: str,
        imported_from: dict[str, Any],
        progress: dict[str, Any],
    ) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET origin = :origin, imported_from = CAST(:imported AS jsonb), "
                "import_progress = CAST(:progress AS jsonb) WHERE id = :id AND import_state IS NULL"
            ),
            {
                "id": artifact_id,
                "origin": origin,
                "imported": json.dumps(imported_from),
                "progress": json.dumps(progress),
            },
        )

    def set_import_cover(self, conn: Connection, artifact_id: str, key: str, sha256: str) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET cover_key = :key, cover_sha256 = :sha, cover_updated_at = current_timestamp "
                "WHERE id = :id"
            ),
            {"id": artifact_id, "key": key, "sha": sha256},
        )

    def set_import_dates(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        original_created_at: datetime | None,
        original_updated_at: datetime | None,
        last_edited_at: datetime | None,
    ) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET original_created_at = :created, original_updated_at = :updated, "
                "last_edited_at = :edited WHERE id = :id AND import_state = 'importing'"
            ),
            {
                "id": artifact_id,
                "created": original_created_at,
                "updated": original_updated_at,
                "edited": last_edited_at if original_updated_at is not None else None,
            },
        )

    def stamp_edited(self, conn: Connection, artifact_id: str) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET last_edited_at = current_timestamp "
                "WHERE id = :id AND original_updated_at IS NOT NULL AND import_state IS NULL"
            ),
            {"id": artifact_id},
        )

    def finish_import_pages(self, conn: Connection, artifact_id: str, pages: list[dict[str, Any]]) -> None:
        for page in pages:
            conn.execute(
                sa.text(
                    "UPDATE artifact_pages SET title = :title, position = :position, head_version = :head, "
                    "parent_page_id = :parent, tree_position = :tree_position, "
                    "original_created_at = :original_created, original_updated_at = :original_updated, "
                    "last_edited_at = :last_edited, "
                    "trashed_at = :trashed_at, updated_at = current_timestamp "
                    "WHERE id = :page AND artifact_id = :id AND kind = 'page'"
                ),
                {
                    "id": artifact_id,
                    "page": page["id"],
                    "title": page["title"],
                    "position": page["position"],
                    "parent": page.get("parent_page_id"),
                    "tree_position": page.get("tree_position"),
                    "original_created": page.get("original_created_at"),
                    "original_updated": page.get("original_updated_at"),
                    "last_edited": page.get("last_edited_at") if page.get("original_updated_at") is not None else None,
                    "head": page["head_version"],
                    "trashed_at": page["trashed_at"],
                },
            )

    def finish_import(
        self,
        conn: Connection,
        artifact_id: str,
        progress: dict[str, Any],
        *,
        audit: dict[str, Any],
        finalizer_kind: str,
        finalizer_priority: int,
    ) -> bool:
        from src.repositories.audit_pg import insert_audit_row
        from src.repositories.jobs_pg import insert_job_row

        result = conn.execute(
            sa.text(
                "UPDATE artifacts SET import_state = NULL, import_lease_until = NULL, import_error = NULL, "
                "import_progress = CAST(:progress AS jsonb), updated_at = current_timestamp "
                "WHERE id = :id AND import_state = 'importing'"
            ),
            {"id": artifact_id, "progress": json.dumps(progress)},
        )
        if not result.rowcount:
            return False
        insert_audit_row(conn, resource=artifact_id, **audit)
        insert_job_row(
            conn,
            kind=finalizer_kind,
            payload={"artifact_id": artifact_id},
            priority=finalizer_priority,
            run_after=None,
            max_attempts=5,
            idempotency_key=f"{finalizer_kind}:{artifact_id}",
            created_at=datetime.now(UTC),
        )
        return True

    def list_import_recovery(self, now: datetime, failed_before: datetime, *, limit: int = 100) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM artifacts WHERE (import_state = 'failed' AND import_lease_until < :failed) "
                        "OR (import_state = 'importing' AND (import_lease_until IS NULL OR import_lease_until < :now)) "
                        "ORDER BY created_at, id LIMIT :limit"
                    ),
                    {"now": now, "failed": failed_before, "limit": max(1, min(int(limit), 1000))},
                ).scalars()
            )

    def lock_purgeable_import(self, conn: Connection, artifact_id: str, now: datetime, failed_before: datetime) -> bool:
        row = conn.execute(
            sa.text(
                "SELECT id FROM artifacts WHERE id = :id AND import_state IS NOT NULL "
                "AND ((import_state = 'failed' AND import_lease_until < :failed) "
                "OR (import_state = 'importing' AND (import_lease_until IS NULL OR import_lease_until < :now))) "
                "FOR UPDATE"
            ),
            {"id": artifact_id, "now": now, "failed": failed_before},
        ).first()
        return row is not None

    def get_by_share_id(self, share_id: str) -> dict[str, Any] | None:
        return self._one("share_id = :v", share_id)

    def list_for_user(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        include_everyone: bool,
        status: str | None = None,
        q: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Every artifact this user can read — :meth:`list_view` with ``view="all"``."""
        rows, _total = self.list_view(
            user_id, group_ids=group_ids, include_everyone=include_everyone, view="all", status=status, q=q, limit=limit
        )
        return rows

    def reachable_ids_for_user(
        self, user_id: str, group_ids: list[str], include_everyone: bool, brain_ids: Collection[str] = ()
    ) -> list[str]:
        sql = (
            "SELECT p.id FROM artifacts p WHERE p.status <> 'trashed' AND p.import_state IS NULL AND (p.owner_user_id = :uid OR "
            f"{self._reachable_sql(include_everyone)})"
        )
        params = {"uid": user_id, "groups": list(group_ids), "brain_ids": list(brain_ids)}
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).all()
        return [r[0] for r in rows]

    def ids_with_origin(self, origin: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id FROM artifacts WHERE origin = :origin AND import_state IS NULL"), {"origin": origin}
            ).all()
        return [str(r[0]) for r in rows]

    def ids_except(self, hidden: Collection[str]) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id FROM artifacts WHERE import_state IS NULL AND NOT (id = ANY(CAST(:hidden AS text[])))"
                ),
                {"hidden": sorted(set(hidden))},
            ).all()
        return [str(r[0]) for r in rows]

    def owned_by(self, owner_user_ids: list[str]) -> list[dict[str, Any]]:
        ids = sorted({o for o in owner_user_ids if o})
        if not ids:
            return []
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT p.id, p.title, p.owner_user_id FROM artifacts p "
                        "WHERE p.owner_user_id = ANY(:ids) AND p.status <> 'trashed' AND p.import_state IS NULL "
                        "ORDER BY lower(p.title), p.id"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def live_ids_for_principal(
        self, artifact_ids: list[str], agent_id: str | None, owner_user_id: str | None
    ) -> list[str]:
        own = "OR (p.created_by_agent_id = :agent AND p.owner_user_id = :uid)" if agent_id else ""
        sql = f"SELECT p.id FROM artifacts p WHERE p.status <> 'trashed' AND (p.id = ANY(:ids) {own})"
        params: dict[str, Any] = {"ids": list(artifact_ids)}
        if agent_id:
            params.update(agent=agent_id, uid=owner_user_id)
        with self._engine.connect() as conn:
            return [r[0] for r in conn.execute(sa.text(sql), params).all()]

    def list_view(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        include_everyone: bool,
        view: str = "all",
        is_admin: bool = False,
        q: str | None = None,
        tag: str | None = None,
        keyword: str | None = None,
        status: str | None = None,
        include_trashed: bool = True,
        has_live_data: bool | None = None,
        watching: bool = False,
        sort: str = "updated",
        limit: int = 50,
        offset: int = 0,
        principal_ids: Collection[str] | None = None,
        principal_agent_id: str | None = None,
        owner: str | None = None,
        agent: str | None = None,
        artifact_id: str | None = None,
        made_by_agents: bool = False,
        report: bool = False,
        opens_for_all: bool = False,
        space: str | None = None,
        is_space: bool | None = None,
        artifact_ids: Collection[str] | None = None,
        origin: str | None = None,
        brain_ids: Collection[str] = (),
        with_brain: bool = False,
        in_brain: bool | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of the artifacts list, fully decorated, in ONE query.

        ``principal_ids`` (not ``None``) narrows the rows for a restricted
        principal (agent credential acting for ``user_id``):
        only ids in that live intersection, plus — with
        ``principal_agent_id`` — the artifacts that agent created for
        ``user_id``. The same rule as ``app.artifacts.access.effective_level``.
        For such a principal the person's private tags take no part at all:
        ``tag`` matches nothing, ``q`` does not search tags and ``my_tags``
        is empty, so neither a row nor ``total`` can reveal a label.

        ``view`` picks the rows:

        - ``mine`` — the user owns it.
        - ``shared`` — the user does not own it but can read it: a
          ``resource_grants`` read grant to one of their groups (or an
          everyone-scoped one), a ``artifact_grants`` contribute/manage
          level on one of their groups, or instance-wide visibility
          (``instance`` + ``everyone``). The same four ways
          ``app.artifacts.access.effective_level`` answers "read", so the
          list never shows a row the detail page would 404, nor hides one it
          would open.
        - ``all`` — ``mine`` plus ``shared``.
        - ``instance`` — every artifact, no access filter. The CALLER gates
          this to admins; the repository only runs it.

        Wave 3 adds ``head_summary`` / ``head_keywords`` /
        ``head_summary_source`` — the HEAD version's summary (a summary
        belongs to its version; the list shows the one readers get).

        ``q`` matches title, owner name/email, the caller's own tags and the
        head version's summary and keywords, case-insensitively, as a literal
        substring (``%``/``_`` escaped). ``tag`` must already be normalized;
        ``keyword`` (normalized too) keeps rows whose head version carries
        exactly that keyword. ``watching`` keeps only rows the caller watches
        (``artifact_watches``), and every row carries ``i_watch``. ``owner``
        is an exact ``owner_user_id`` filter, applied on top of the
        visibility predicate above -- it never widens what the caller may
        see, only narrows it, exactly like ``view``/``status``/``tag``.
        Returns ``(rows, total)``.
        """
        if sort not in _LIST_SORT_KEYS:
            raise ValueError(f"unknown sort: {sort!r}")
        where, params, personal = self._list_view_where(
            user_id,
            group_ids=group_ids,
            include_everyone=include_everyone,
            view=view,
            is_admin=is_admin,
            q=q,
            tag=tag,
            keyword=keyword,
            status=status,
            include_trashed=include_trashed,
            has_live_data=has_live_data,
            watching=watching,
            principal_ids=principal_ids,
            principal_agent_id=principal_agent_id,
            owner=owner,
            agent=agent,
            artifact_id=artifact_id,
            made_by_agents=made_by_agents,
            report=report,
            space=space,
            is_space=is_space,
            artifact_ids=artifact_ids,
            origin=origin,
            brain_ids=brain_ids,
            with_brain=with_brain,
            in_brain=in_brain,
        )
        params["limit"] = max(1, min(int(limit), 1000))
        params["offset"] = max(0, int(offset))
        search_join = ""
        rank_col = ""
        searching = bool(q and q.strip())
        if sort == "relevance" and not searching:
            sort = "updated"
        if searching:
            search_join = _SEARCH_JOIN
            rank_col = (
                f"COALESCE(ts_rank(si.tsv, {_search_tsquery('qraw')}), 0) "
                f"+ CASE WHEN {_folded('p.title')} ILIKE :q ESCAPE '\\' THEN {_TITLE_MATCH_RANK} ELSE 0 END AS search_rank,"
            )
        via_group_grant = _resource_grant_reach("g", include_everyone)
        via_everyone_instance = (
            "SELECT 'everyone' WHERE p.visibility = 'instance' AND p.instance_audience = 'everyone' "
            f"AND {_ends.everyone_live('p.id')}"
            if include_everyone
            else "SELECT NULL::text WHERE FALSE"
        )
        sql = f"""
            SELECT {_PUB_COLS_P},
                   u.name AS owner_name, u.email AS owner_email,
                   ARRAY(
                     SELECT DISTINCT x FROM (
                       SELECT CASE WHEN g.scope = 'everyone' THEN 'everyone' ELSE g.group_id END AS x
                         FROM resource_grants g
                        WHERE g.resource_type = 'artifact' AND g.resource_id = p.id
                          AND {via_group_grant}
                       UNION
                       SELECT pg.group_id FROM artifact_grants pg
                        WHERE pg.artifact_id = p.id AND pg.group_id = ANY(:groups)
                          AND {_ends.group_live("pg.artifact_id", "pg.group_id")}
                       UNION
                       {via_everyone_instance}
                     ) via ORDER BY x
                   ) AS via_group_ids,
                   EXISTS (
                     SELECT 1 FROM artifact_user_grants ug
                      WHERE ug.artifact_id = p.id AND ug.user_id = :uid
                        AND {_ends.user_live("ug.artifact_id", "ug.user_id")}
                   ) AS shared_directly,
                   EXISTS (
                     SELECT 1 FROM artifact_user_grants ug
                      WHERE ug.artifact_id = p.id AND ug.user_id = :uid AND ug.seen_at IS NULL
                        AND {_ends.user_live("ug.artifact_id", "ug.user_id")}
                   ) AS new_for_me,
                   EXISTS (
                     SELECT 1 FROM artifact_user_grants ug WHERE ug.artifact_id = p.id
                        AND {_ends.user_live("ug.artifact_id", "ug.user_id")}
                   ) AS has_user_grants,
                   ARRAY(
                     SELECT ag.group_id FROM artifact_grants ag WHERE ag.artifact_id = p.id
                        AND {_ends.group_live("ag.artifact_id", "ag.group_id")}
                   ) AS role_group_ids,
                   (SELECT COUNT(*) FROM artifact_comment_threads t
                     WHERE t.artifact_id = p.id AND t.status = 'open'
                       AND (p.comments_visible OR t.author_user_id = :uid OR {_EDITS})) AS open_comments,
                   {_EDITS} AS caller_edits,
                   CASE WHEN {_OPENS_VISIBLE} THEN rd.opens_total END AS opens_total,
                   CASE WHEN {_OPENS_VISIBLE} THEN rd.opens_unique END AS opens_unique,
                   ARRAY(
                     SELECT ut.tag FROM artifact_user_tags ut
                      WHERE {"TRUE" if personal else "FALSE"} AND ut.user_id = :uid
                        AND ut.artifact_id = p.id ORDER BY ut.tag
                   ) AS my_tags,
                   hv.summary AS head_summary,
                   hv.keywords AS head_keywords,
                   hv.summary_source AS head_summary_source,
                   hv.source_type AS head_source_type,
                   hv.cover_key AS head_cover_key,
                   hv.cover_sha256 AS head_cover_sha256,
                   rendered.*,
                   {original_dates.CONTENT_EDITED_SQL} AS content_edited_at,
                   {_VERIFIABLE_NUMBERS_SQL} AS verifiable_numbers,
                   ag.name AS created_by_agent_name,
                   {_ACCESS_LABEL} AS access_label,
                   {_ACCESS_LABEL_SIGNED_IN} AS signed_in_access_label,
                   {_I_WATCH} AS i_watch,
                   (SELECT COUNT(*) FROM artifact_webhooks wh WHERE wh.artifact_id = p.id AND wh.active) AS webhook_count,
                   {rank_col}
                   COUNT(*) OVER () AS total_count
              FROM artifacts p
              LEFT JOIN users u ON u.id = p.owner_user_id
              {_HEAD_VERSION_JOIN}
              LEFT JOIN agents ag ON ag.id = p.created_by_agent_id
              {_RENDERED_JOIN}
              {search_join}
              LEFT JOIN LATERAL (
                SELECT COUNT(*) AS opens_total,
                       COUNT(DISTINCT r.user_id) FILTER (WHERE NOT r.anonymous) AS opens_unique
                  FROM artifact_reads r WHERE r.artifact_id = p.id AND (:opens_for_all OR r.named)
              ) rd ON TRUE
             WHERE {where}
             ORDER BY {_list_sort(sort)}, p.id
             LIMIT :limit OFFSET :offset
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {**params, "opens_for_all": bool(opens_for_all)}).mappings().all()
        out: list[dict[str, Any]] = []
        total = 0
        dates_on = original_dates.enabled()
        for r in rows:
            row = _row(r) or {}
            total = int(row.pop("total_count") or 0)
            row["open_comments"] = int(row["open_comments"] or 0)
            row["shared_directly"] = bool(row.get("shared_directly"))
            row["new_for_me"] = bool(row.get("new_for_me"))
            row["has_user_grants"] = bool(row.get("has_user_grants"))
            row["caller_edits"] = bool(row.get("caller_edits"))
            row["verifiable_numbers"] = int(row.get("verifiable_numbers") or 0)
            for key in ("opens_total", "opens_unique"):
                if row[key] is not None:
                    row[key] = int(row[key])
            row["via_group_ids"] = list(row["via_group_ids"] or [])
            row["role_group_ids"] = list(row.get("role_group_ids") or [])
            row["my_tags"] = list(row["my_tags"] or [])
            row["head_keywords"] = _keywords(row["head_keywords"])
            row.pop("search_rank", None)
            out.append(original_dates.with_effective(row, dates_on))
        if searching and out:
            snippets = self.search_snippets([r["id"] for r in out], q.strip())  # type: ignore[union-attr]
            for row in out:
                row["search_snippet"] = snippets.get(row["id"])
        if not out and params["offset"]:
            # Past the end of the set: the window function had no row to ride
            # on, so ask for the size directly rather than reporting 0.
            with self._engine.connect() as conn:
                total = int(
                    conn.execute(
                        sa.text(
                            "SELECT COUNT(*) FROM artifacts p LEFT JOIN users u ON u.id = p.owner_user_id "
                            f"{_HEAD_VERSION_JOIN} {search_join} WHERE {where}"
                        ),
                        {k: v for k, v in params.items() if k not in ("limit", "offset")},
                    ).scalar_one()
                )
        return out, total

    @staticmethod
    def _candidate_scope(filters: dict[str, Any]) -> dict[str, Any]:
        return {
            "group_ids": [],
            "view": "all",
            "is_admin": False,
            "tag": None,
            "keyword": None,
            "status": None,
            "include_trashed": True,
            "has_live_data": None,
            "watching": False,
            "principal_ids": None,
            "principal_agent_id": None,
            **{k: v for k, v in filters.items() if k != "opens_for_all"},
        }

    def lexical_candidates(self, user_id: str, *, q: str, limit: int = 100, **filters: Any) -> list[dict[str, Any]]:
        if not q.strip():
            return []
        where, params, _personal = self._list_view_where(user_id, q=q, **self._candidate_scope(filters))
        sql = f"""
            SELECT p.id, p.title, hv.summary AS head_summary
              FROM artifacts p
              LEFT JOIN users u ON u.id = p.owner_user_id
              {_HEAD_VERSION_JOIN}
              {_SEARCH_JOIN}
             WHERE {where}
             ORDER BY COALESCE(ts_rank(si.tsv, {_search_tsquery("qraw")}), 0)
                      + CASE WHEN {_folded("p.title")} ILIKE :q ESCAPE '\\' THEN {_TITLE_MATCH_RANK} ELSE 0 END DESC,
                      {_BRAIN_ADDED} DESC, {original_dates.content_updated_sql()} DESC, p.id
             LIMIT :limit
        """
        params["limit"] = max(1, min(int(limit), 1000))
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [{"id": r["id"], "title": r["title"] or "", "head_summary": r["head_summary"]} for r in rows]

    def semantic_candidates(
        self,
        user_id: str,
        *,
        query_vector: str,
        fingerprint: str,
        limit: int = 100,
        include_ids: Collection[str] = (),
        dimensions: int | None = None,
        ann_sections: int = 400,
        ann_enough: int | None = None,
        include_pages: bool = True,
        memory: Callable[[int, bool], dict[str, Any]] | None = None,
        memory_deadline: float | None = None,
        windows: int = CANDIDATE_WINDOWS,
        index_model: str | None = None,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        from src.repositories.artifact_search_sections_pg import (
            HNSW_MAX_DIMENSIONS,
            hnsw_ef_search,
            hnsw_index_state,
        )

        where, params, _personal = self._list_view_where(user_id, q=None, **self._candidate_scope(filters))
        params.update(
            {
                "qv": query_vector,
                "fp": fingerprint,
                "limit": max(1, int(limit)),
                "include_ids": list(include_ids),
                "windows": max(1, min(int(windows), MAX_CANDIDATE_WINDOWS)),
            }
        )
        dims = int(dimensions or 0)
        if memory is not None:
            sql = sa.text(_memory_candidates_sql(where, pages=include_pages))
            with self._engine.connect() as conn:
                pool = max(1, int(ann_sections))
                full = False
                while True:
                    sims = memory(pool, full)
                    exhausted = sims.pop("exhausted")
                    next_best = sims.pop("next_best")
                    rows = conn.execute(sql, {**params, **sims}).mappings().all()
                    if rows[0]["incomplete"]:
                        full = True
                        continue
                    rows = [r for r in rows if r["artifact_id"] is not None]
                    accepted = sorted((float(r["sim"]) for r in rows if r["in_top"] and r["rn"] == 1), reverse=True)
                    if exhausted or (len(accepted) >= params["limit"] and accepted[params["limit"] - 1] > next_best):
                        break
                    if memory_deadline is not None and time.monotonic() >= memory_deadline:
                        break
                    pool *= 4
            return _semantic_entries(rows)
        rows: Sequence[Any] = []
        with self._engine.connect() as conn:
            if index_model or (0 < dims <= HNSW_MAX_DIMENSIONS and hnsw_index_state(conn, dims) is True):
                if index_model:
                    _enable_iterative_scan(conn)
                widest = _ANN_MAX_INDEX_SECTIONS if index_model else _ANN_MAX_SECTIONS
                first = max(1, min(int(ann_sections), widest))
                enough = min(params["limit"], ann_enough or params["limit"])
                for ann in dict.fromkeys((first, widest)):
                    conn.execute(
                        sa.text("SELECT set_config('hnsw.ef_search', :ef, true)"), {"ef": str(hnsw_ef_search(ann))}
                    )
                    statement = _semantic_candidates_sql(where, dims, pages=include_pages, index_model=index_model)
                    rows = conn.execute(sa.text(statement), {**params, "ann": ann}).mappings().all()
                    if sum(1 for r in rows if r["in_top"] and r["rn"] == 1) >= enough:
                        return _semantic_entries(rows)
            if not any(r["in_top"] for r in rows):
                statement = _semantic_candidates_sql(where, None, pages=include_pages)
                rows = conn.execute(sa.text(statement), params).mappings().all()
        return _semantic_entries(rows)

    def _nearby_where(self, user_id: str, scope: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        args = self._candidate_scope(
            {
                "group_ids": list(scope.get("group_ids") or []),
                "include_everyone": bool(scope.get("include_everyone", False)),
                "principal_ids": scope.get("principal_ids"),
                "principal_agent_id": scope.get("principal_agent_id"),
                "brain_ids": list(scope.get("brain_ids") or []),
            }
        )
        args.update(view="all", is_admin=False, include_trashed=False)
        where, params, _personal = self._list_view_where(user_id, q=None, **args)
        return where, params

    def nearby_source(
        self, artifact_id: str, *, fingerprint: str, dimensions: int, pages: bool, page_id: str | None
    ) -> dict[str, Any]:
        from src.repositories.artifact_search_sections_pg import _PAGE_STAMP, INDEX_FORMAT

        params = {
            "id": artifact_id,
            "fp": fingerprint,
            "dims": int(dimensions),
            "format": str(INDEX_FORMAT),
            "pages": bool(pages),
            "page": page_id,
        }
        with self._engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            state = (
                conn.execute(
                    sa.text(
                        "SELECT p.title, "
                        "(CAST(:page AS varchar) IS NULL OR CAST(:page AS varchar) = '' OR EXISTS (SELECT 1 FROM artifact_pages ap "
                        "WHERE ap.id = :page AND ap.artifact_id = p.id AND ap.kind = 'page' "
                        "AND ap.trashed_at IS NULL)) AS page_known, "
                        "EXISTS (SELECT 1 FROM artifact_search_sections s WHERE s.artifact_id = p.id "
                        "AND s.page_id = '' AND s.ordinal = 0 AND s.version_number = p.head_version "
                        f"AND s.model_fingerprint = :fp AND s.index_stamp = {_PAGE_STAMP}) AS fresh, "
                        "EXISTS (SELECT 1 FROM artifact_search_sections s WHERE s.artifact_id = p.id "
                        "AND s.page_id = '' AND s.ordinal = 0 AND s.version_number = p.head_version "
                        "AND s.model_fingerprint NOT IN ('', :fp)) AS other_model "
                        "FROM artifacts p WHERE p.id = :id"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if state is None or not state["page_known"] or not state["fresh"]:
                return {**dict(state or {}), "rows": []}
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT s.page_id, s.ordinal, s.heading_path, s.text, s.page_version, s.template, ap.title AS page_title, "
                        "s.embedding::real[] AS embedding FROM artifact_search_sections s "
                        "JOIN artifacts p ON p.id = s.artifact_id "
                        "LEFT JOIN artifact_pages ap ON ap.id = s.page_id AND ap.artifact_id = s.artifact_id "
                        "AND ap.kind = 'page' "
                        "WHERE s.artifact_id = :id AND s.version_number = p.head_version AND s.model_fingerprint = :fp "
                        "AND s.embedding IS NOT NULL AND s.text <> '' AND cardinality(s.embedding::real[]) = :dims "
                        f"AND {_page_rows_sql(pages)} "
                        "AND (CAST(:page AS varchar) IS NULL OR s.page_id = :page) "
                        "ORDER BY s.page_id <> '', s.page_id, s.ordinal"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return {**dict(state), "rows": [dict(r) for r in rows]}

    def nearby_index_ready(self, dimensions: int) -> bool:
        from src.repositories.artifact_search_sections_pg import HNSW_MAX_DIMENSIONS, hnsw_index_state

        dims = int(dimensions)
        if not 0 < dims <= HNSW_MAX_DIMENSIONS:
            return False
        with self._engine.connect() as conn:
            return hnsw_index_state(conn, dims) is True

    def nearby_neighbours(
        self,
        user_id: str,
        scope: dict[str, Any],
        *,
        source: str,
        fingerprint: str,
        pages: bool,
        dimensions: int,
        queries: list[tuple[int, str]],
        ann: int,
        templates: bool = True,
        index_model: str | None = None,
    ) -> tuple[list[dict[str, Any]], dict[int, int]]:
        if not queries:
            return [], {}
        where, params = self._nearby_where(user_id, scope)
        params["skip_templates"] = bool(templates)
        params.update(
            source=source,
            fp=fingerprint,
            ann=max(1, int(ann)),
            qi=[i for i, _ in queries],
            qv=[v for _, v in queries],
        )
        with self._engine.connect() as conn:
            conn.execute(sa.text("SELECT set_config('hnsw.ef_search', :ef, true)"), {"ef": str(max(100, int(ann)))})
            _enable_iterative_scan(conn)
            sql = _nearby_ann_sql(where, int(dimensions), pages, index_model)
            rows = conn.execute(sa.text(sql), params).mappings().all()
        found = [dict(r) for r in rows if r["listed"] is None]
        listed = {int(r["i"]): int(r["listed"]) for r in rows if r["listed"] is not None}
        return found, listed

    def nearby_memory_neighbours(
        self,
        user_id: str,
        scope: dict[str, Any],
        *,
        source: str,
        fingerprint: str,
        pages: bool,
        found: dict[str, list[Any]],
        templates: bool = True,
    ) -> list[dict[str, Any]]:
        if not found.get("v_i"):
            return []
        where, params = self._nearby_where(user_id, scope)
        params["skip_templates"] = bool(templates)
        params.update(source=source, fp=fingerprint, **found)
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_nearby_memory_sql(where, pages)), params).mappings().all()
        return [dict(r) for r in rows]

    def nearby_exact(
        self,
        user_id: str,
        scope: dict[str, Any],
        *,
        source: str,
        fingerprint: str,
        pages: bool,
        dimensions: int,
        queries: list[tuple[int, str]],
        pool: list[tuple[str, str]],
        page_level: bool,
        threshold: float,
        templates: bool = True,
    ) -> list[dict[str, Any]]:
        if not queries or not pool:
            return []
        where, params = self._nearby_where(user_id, scope)
        params["skip_templates"] = bool(templates)
        params.update(
            source=source,
            fp=fingerprint,
            qi=[i for i, _ in queries],
            qv=[v for _, v in queries],
            pool_artifact=[a for a, _ in pool],
            pool_page=[pg for _, pg in pool],
            threshold=float(threshold),
        )
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(_nearby_exact_sql(where, int(dimensions), pages, page_level)),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def nearby_valid_rows(
        self,
        user_id: str,
        scope: dict[str, Any],
        *,
        source: str,
        fingerprint: str,
        pages: bool,
        found: dict[str, list[Any]],
        templates: bool = True,
    ) -> list[dict[str, Any]]:
        if not found.get("v_artifact"):
            return []
        where, params = self._nearby_where(user_id, scope)
        params["skip_templates"] = bool(templates)
        params.update(source=source, fp=fingerprint, **found)
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_nearby_valid_sql(where, pages)), params).mappings().all()
        return [dict(r) for r in rows]

    def nearby_hydrate(
        self,
        user_id: str,
        scope: dict[str, Any],
        *,
        source: str,
        fingerprint: str,
        pages: bool,
        found: dict[str, list[Any]],
        templates: bool = True,
    ) -> tuple[list[dict[str, Any]], set[str]]:
        if not found.get("v_artifact"):
            return [], set()
        where, params = self._nearby_where(user_id, scope)
        params["skip_templates"] = bool(templates)
        params.update(source=source, fp=fingerprint, **found)
        with self._engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(sa.text(_nearby_hydrate_sql(where, pages)), params).mappings()]
            targets = sorted({r["artifact_id"] for r in rows})
            linked = (
                {
                    r[0]
                    for r in conn.execute(
                        sa.text(
                            "SELECT CASE WHEN l.source_artifact_id = :source THEN l.target_artifact_id "
                            "ELSE l.source_artifact_id END FROM artifact_links l "
                            "WHERE (l.source_artifact_id = :source AND l.target_artifact_id = ANY(:ids)) "
                            "OR (l.target_artifact_id = :source AND l.source_artifact_id = ANY(:ids))"
                        ),
                        {"source": source, "ids": targets},
                    )
                }
                if targets
                else set()
            )
        return rows, linked

    def list_view_facets(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        include_everyone: bool,
        view: str = "all",
        is_admin: bool = False,
        q: str | None = None,
        owner: str | None = None,
        tag: str | None = None,
        keyword: str | None = None,
        status: str | None = None,
        include_trashed: bool = True,
        has_live_data: bool | None = None,
        watching: bool = False,
        agent: str | None = None,
        made_by_agents: bool = False,
        principal_ids: Collection[str] | None = None,
        principal_agent_id: str | None = None,
        report: bool = False,
        space: str | None = None,
        is_space: bool | None = None,
        origin: str | None = None,
        count_spaces: bool = True,
        brain_ids: Collection[str] = (),
    ) -> dict[str, Any]:
        """Counts for the list's sidebar, over exactly the rows :meth:`list_view` would page.

        Every count is taken under the SAME filters as :meth:`list_view`
        (one shared builder), so a value's count equals the total paging
        returns with that value added as a filter. The one exception is the
        ``status`` facet, which ignores ``status`` (and ``include_trashed``)
        so the segmented control can show every state at once.
        ``my_labels`` counts the caller's private tags over the filtered,
        visible ids only and is ``None`` for a restricted principal.
        """
        common: dict[str, Any] = {
            "group_ids": group_ids,
            "include_everyone": include_everyone,
            "view": view,
            "is_admin": is_admin,
            "q": q,
            "owner": owner,
            "tag": tag,
            "keyword": keyword,
            "has_live_data": has_live_data,
            "watching": watching,
            "agent": agent,
            "made_by_agents": made_by_agents,
            "report": report,
            "principal_ids": principal_ids,
            "principal_agent_id": principal_agent_id,
            "is_space": is_space,
            "brain_ids": brain_ids,
        }
        where, params, personal = self._list_view_where(
            user_id, status=status, include_trashed=include_trashed, origin=origin, space=space, **common
        )
        status_where, status_params, _ = self._list_view_where(
            user_id, status=None, include_trashed=True, origin=origin, space=space, **common
        )
        origin_where, origin_params, _ = self._list_view_where(
            user_id, status=status, include_trashed=include_trashed, origin=None, space=space, **common
        )
        space_where, space_params, _ = self._list_view_where(
            user_id, status=status, include_trashed=include_trashed, origin=origin, space=None, **common
        )
        joins = f"""
              FROM artifacts p
              LEFT JOIN users u ON u.id = p.owner_user_id
              {_HEAD_VERSION_JOIN}
              {_SEARCH_JOIN if q and q.strip() else ""}
        """
        with self._engine.connect() as conn:
            status_rows = conn.execute(
                sa.text(f"SELECT p.status AS k, COUNT(*) AS n {joins} WHERE {status_where} GROUP BY p.status"),
                status_params,
            ).all()
            total = int(conn.execute(sa.text(f"SELECT COUNT(*) {joins} WHERE {where}"), params).scalar_one())
            origin_rows = conn.execute(
                sa.text(f"SELECT p.origin AS k, COUNT(*) AS n {joins} WHERE {origin_where} GROUP BY p.origin"),
                origin_params,
            ).all()
            space_rows = (
                conn.execute(
                    sa.text(
                        f"SELECT sm.space_artifact_id AS k, COUNT(DISTINCT p.id) AS n {joins} "
                        "JOIN artifact_space_members sm ON sm.member_artifact_id = p.id "
                        f"WHERE {space_where} GROUP BY sm.space_artifact_id"
                    ),
                    space_params,
                ).all()
                if count_spaces
                else []
            )
            keyword_rows = conn.execute(
                sa.text(
                    f"SELECT p.id AS pid, kw.k AS k {joins} "
                    "CROSS JOIN LATERAL jsonb_array_elements_text(COALESCE(hv.keywords, '[]'::jsonb)) AS kw(k) "
                    f"WHERE {where}"
                ),
                params,
            ).all()
            owner_rows = conn.execute(
                sa.text(
                    "SELECT p.owner_user_id AS user_id, COALESCE(u.name, u.email, p.owner_user_id) AS name, "
                    f"COUNT(*) AS n {joins} WHERE {where} "
                    "GROUP BY p.owner_user_id, u.name, u.email "
                    "ORDER BY COUNT(*) DESC, lower(COALESCE(u.name, u.email, p.owner_user_id)), p.owner_user_id"
                ),
                params,
            ).all()
            agent_rows = conn.execute(
                sa.text(
                    "SELECT p.created_by_agent_id AS agent_id, COALESCE(fa.name, p.created_by_agent_id) AS name, "
                    f"COUNT(*) AS n {joins} "
                    "LEFT JOIN agents fa ON fa.id = p.created_by_agent_id "
                    f"WHERE {where} AND p.created_by_agent_id IS NOT NULL "
                    "GROUP BY p.created_by_agent_id, fa.name "
                    "ORDER BY COUNT(*) DESC, lower(COALESCE(fa.name, p.created_by_agent_id)), p.created_by_agent_id"
                ),
                params,
            ).all()
            made = int(
                conn.execute(
                    sa.text(
                        f"SELECT COUNT(*) {joins} WHERE {where} "
                        "AND p.owner_user_id = :uid AND p.created_by_agent_id IS NOT NULL"
                    ),
                    params,
                ).scalar_one()
            )
            labels: list[dict[str, Any]] | None = None
            if personal:
                label_rows = conn.execute(
                    sa.text(
                        "SELECT ut.tag AS tag, COUNT(DISTINCT ut.artifact_id) AS n FROM artifact_user_tags ut "
                        f"WHERE ut.user_id = :uid AND ut.artifact_id IN (SELECT p.id {joins} WHERE {where}) "
                        "GROUP BY ut.tag ORDER BY COUNT(DISTINCT ut.artifact_id) DESC, ut.tag"
                    ),
                    params,
                ).all()
                labels = [{"tag": r.tag, "count": int(r.n)} for r in label_rows]
        by_status = {r.k: int(r.n) for r in status_rows}
        by_origin = {r.k: int(r.n) for r in origin_rows}
        seen: dict[str, set[str]] = {}
        for r in keyword_rows:
            topic = normalize_topic(r.k)
            if topic:
                seen.setdefault(topic, set()).add(r.pid)
        topics = sorted(
            ({"topic": t, "count": len(ids)} for t, ids in seen.items()), key=lambda x: (-x["count"], x["topic"])
        )
        return {
            "status": {s: by_status.get(s, 0) for s in ("draft", "final", "trashed")},
            "topics": topics[:20],
            "owners": [{"user_id": r.user_id, "name": r.name, "count": int(r.n)} for r in owner_rows],
            "agents": [{"agent_id": r.agent_id, "name": r.name, "count": int(r.n)} for r in agent_rows],
            "made_by_my_agents": made,
            "origins": [{"origin": k, "count": n} for k, n in sorted(by_origin.items(), key=lambda x: (-x[1], x[0]))],
            "spaces": [{"space": r.k, "count": int(r.n)} for r in space_rows],
            "my_labels": labels,
            "total": total,
        }

    def list_view_owners(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        include_everyone: bool,
        view: str = "all",
        is_admin: bool = False,
        tag: str | None = None,
        keyword: str | None = None,
        status: str | None = None,
        include_trashed: bool = True,
        has_live_data: bool | None = None,
        watching: bool = False,
        principal_ids: Collection[str] | None = None,
        principal_agent_id: str | None = None,
        limit: int = 500,
        origin: str | None = None,
        brain_ids: Collection[str] = (),
    ) -> tuple[list[dict[str, Any]], bool]:
        """The distinct owners of the rows :meth:`list_view` would show.

        Feeds the list page's owner typeahead: the SAME visibility predicate
        and the view, principal, status/trash, live-data, watching, tag and
        keyword filters of :meth:`list_view` (not agent, report or space), so it never
        names an owner whose artifacts the caller cannot read. It takes no
        ``q``, ``owner`` or paging on purpose — a text search that matched
        nothing, or an owner filter already in place, must not stop the
        person switching to another owner. Each entry is ``owner_user_id``,
        ``owner_name``, ``owner_email``, ordered by name; at most ``limit``
        entries, and the flag says whether more were cut off. Returns
        ``(owners, truncated)``.
        """
        where, params, _personal = self._list_view_where(
            user_id,
            group_ids=group_ids,
            include_everyone=include_everyone,
            view=view,
            is_admin=is_admin,
            tag=tag,
            keyword=keyword,
            status=status,
            include_trashed=include_trashed,
            has_live_data=has_live_data,
            watching=watching,
            principal_ids=principal_ids,
            principal_agent_id=principal_agent_id,
            origin=origin,
            brain_ids=brain_ids,
        )
        cap = max(1, min(int(limit), 1000))
        params["limit"] = cap + 1
        sql = f"""
            SELECT p.owner_user_id, u.name AS owner_name, u.email AS owner_email
              FROM artifacts p
              LEFT JOIN users u ON u.id = p.owner_user_id
              {_HEAD_VERSION_JOIN}
             WHERE {where}
             GROUP BY p.owner_user_id, u.name, u.email
             ORDER BY lower(COALESCE(u.name, u.email, p.owner_user_id)), p.owner_user_id
             LIMIT :limit
        """
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        owners = [
            {"owner_user_id": r["owner_user_id"], "owner_name": r["owner_name"], "owner_email": r["owner_email"]}
            for r in rows[:cap]
        ]
        return owners, len(rows) > cap

    @staticmethod
    def _reachable_sql(include_everyone: bool) -> str:
        grant = _resource_grant_reach("g", include_everyone)
        instance = (
            f"OR (p.visibility = 'instance' AND p.instance_audience = 'everyone' AND {_ends.everyone_live('p.id')}) "
            if include_everyone
            else ""
        )
        return (
            f"(CASE WHEN p.origin = '{_BRAIN_ORIGIN}' THEN p.id = ANY(CAST(:brain_ids AS text[])) ELSE "
            "(EXISTS (SELECT 1 FROM resource_grants g WHERE g.resource_type = 'artifact' "
            f"AND g.resource_id = p.id AND {grant}) "
            "OR EXISTS (SELECT 1 FROM artifact_grants pg WHERE pg.artifact_id = p.id "
            f"AND pg.group_id = ANY(:groups) AND {_ends.group_live('pg.artifact_id', 'pg.group_id')}) "
            f"{instance}"
            "OR EXISTS (SELECT 1 FROM artifact_user_grants ug WHERE ug.artifact_id = p.id "
            f"AND ug.user_id = :uid AND {_ends.user_live('ug.artifact_id', 'ug.user_id')})) END)"
        )

    @staticmethod
    def _list_view_where(
        user_id: str,
        *,
        group_ids: list[str],
        include_everyone: bool,
        view: str,
        is_admin: bool,
        tag: str | None,
        keyword: str | None,
        status: str | None,
        include_trashed: bool,
        has_live_data: bool | None,
        watching: bool,
        principal_ids: Collection[str] | None,
        principal_agent_id: str | None,
        q: str | None = None,
        owner: str | None = None,
        agent: str | None = None,
        artifact_id: str | None = None,
        made_by_agents: bool = False,
        report: bool = False,
        space: str | None = None,
        is_space: bool | None = None,
        artifact_ids: Collection[str] | None = None,
        origin: str | None = None,
        brain_ids: Collection[str] = (),
        with_brain: bool = False,
        in_brain: bool | None = None,
    ) -> tuple[str, dict[str, Any], bool]:
        """The list's visibility predicate plus its structured filters.

        Shared by :meth:`list_view` and :meth:`list_view_owners` so the
        owner typeahead can never offer an owner the list itself would not
        show. The SQL expects ``p`` (artifacts), ``u`` (users) and ``hv``
        (``_HEAD_VERSION_JOIN``), plus ``si`` (``_SEARCH_JOIN``) when ``q``
        is given. It is the ONE place every list and facet filter is built,
        so a facet count can never disagree with the rows paging returns.
        ``keyword`` matches the normalized topic. Returns ``(where, params, personal)`` —
        ``personal`` is false for a restricted principal, whose person's
        private tags take no part in anything.
        """
        if view not in ("mine", "shared", "all", "instance"):
            raise ValueError(f"unknown view: {view!r}")
        params: dict[str, Any] = {
            "uid": user_id,
            "groups": list(group_ids),
            "is_admin": bool(is_admin),
            "brain_ids": list(brain_ids),
        }
        own = "p.owner_user_id = :uid"
        reachable = ArtifactsPgRepository._reachable_sql(include_everyone)
        where = {
            "mine": own,
            "shared": f"(NOT ({own}) AND {reachable})",
            "all": f"({own} OR {reachable})",
            "instance": f"(p.origin <> '{_BRAIN_ORIGIN}' OR {own} OR p.id = ANY(CAST(:brain_ids AS text[])))",
        }[view]
        where += " AND p.import_state IS NULL"
        if principal_ids is not None:
            # A restricted principal: never wider than its live intersection,
            # plus the artifacts that very agent published for this user.
            where += (
                f" AND ((p.origin <> '{_BRAIN_ORIGIN}' AND p.id = ANY(:principal_ids))"
                f" OR (p.origin = '{_BRAIN_ORIGIN}' AND p.id = ANY(CAST(:brain_ids AS text[])))"
            )
            params["principal_ids"] = list(principal_ids)
            if principal_agent_id:
                where += " OR (p.owner_user_id = :uid AND p.created_by_agent_id = :principal_agent_id)"
                params["principal_agent_id"] = principal_agent_id
            where += ")"
        # A trashed artifact is listed for its owner and Admins only — the
        # same rule `app.artifacts.access.effective_level` applies to every
        # read (PR #2969 decision 4). For a restricted principal "owner"
        # means an artifact that very agent published.
        trash_owner = "FALSE" if principal_ids is not None else own
        if principal_ids is not None and principal_agent_id:
            trash_owner = f"({own} AND p.created_by_agent_id = :principal_agent_id)"
        where += f" AND (p.status <> 'trashed' OR :is_admin OR {trash_owner})"
        if status:
            where += " AND p.status = :status"
            params["status"] = status
        elif not include_trashed:
            where += " AND p.status <> 'trashed'"
        if has_live_data is not None:
            where += " AND p.data_mode <> 'none'" if has_live_data else " AND p.data_mode = 'none'"
        # A restricted principal never sees the person's private tags, so
        # they take no part in its filtering, search, total or projection —
        # any of those would let it probe a label it cannot read.
        personal = principal_ids is None
        if tag:
            if not personal:
                where += " AND FALSE"
            else:
                where += (
                    " AND EXISTS (SELECT 1 FROM artifact_user_tags ut WHERE ut.user_id = :uid "
                    "AND ut.artifact_id = p.id AND ut.tag = :tag)"
                )
                params["tag"] = tag
        if watching:
            where += f" AND {_I_WATCH}"
        if keyword:
            topic = normalize_topic(keyword)
            if topic is None:
                where += " AND FALSE"
            else:
                where += (
                    " AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(COALESCE(hv.keywords, '[]'::jsonb)) "
                    f"AS kw(k) WHERE {_TOPIC_SQL} = :keyword)"
                )
                params["keyword"] = topic
        if owner:
            where += " AND p.owner_user_id = :owner"
            params["owner"] = owner
        if artifact_id:
            where += " AND p.id = :artifact_id"
            params["artifact_id"] = artifact_id
        if space:
            where += (
                " AND p.id IN (SELECT sm.member_artifact_id FROM artifact_space_members sm"
                " WHERE sm.space_artifact_id = :space)"
            )
            params["space"] = space
        if is_space is not None:
            where += f" AND {_IS_SPACE}" if is_space else f" AND NOT {_IS_SPACE}"
        if artifact_ids is not None:
            where += " AND p.id = ANY(:artifact_ids)"
            params["artifact_ids"] = list(artifact_ids)
        if agent:
            where += " AND p.created_by_agent_id = :agent"
            params["agent"] = agent
        if origin:
            where += " AND p.origin = :origin"
            params["origin"] = origin
        elif not with_brain:
            where += f" AND p.origin <> '{_BRAIN_ORIGIN}'"
        if in_brain is not None:
            where += f" AND {_BRAIN_ADDED}" if in_brain else f" AND NOT {_BRAIN_ADDED}"
        if made_by_agents:
            where += " AND p.owner_user_id = :uid AND p.created_by_agent_id IS NOT NULL"
        if report:
            where += f" AND {_VERIFIABLE_NUMBERS_SQL} > 0"
        if q and q.strip():
            tag_match = (
                "OR EXISTS (SELECT 1 FROM artifact_user_tags ut "
                f"WHERE ut.user_id = :uid AND ut.artifact_id = p.id AND {_folded('ut.tag')} ILIKE :q ESCAPE '\\') "
                if personal
                else ""
            )
            where += (
                f" AND ({_folded('p.title')} ILIKE :q ESCAPE '\\' OR {_folded('u.name')} ILIKE :q ESCAPE '\\' "
                f"OR {_folded('u.email')} ILIKE :q ESCAPE '\\' {tag_match}"
                f"OR {_folded('hv.summary')} ILIKE :q ESCAPE '\\' OR EXISTS (SELECT 1 FROM "
                "jsonb_array_elements_text(COALESCE(hv.keywords, '[]'::jsonb)) AS kw(k) "
                f"WHERE {_folded('kw.k')} ILIKE :q ESCAPE '\\') "
                f"OR si.tsv @@ {_search_tsquery('qraw')})"
            )
            params["q"] = f"%{_escape_like(q.strip().translate(_FOLD_TABLE))}%"
            params["acc"] = _ACCENTED
            params["unacc"] = _UNACCENTED
            params["qraw"] = q.strip()
        return where, params, personal

    def _review_universe(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        include_everyone: bool,
        is_admin: bool,
        principal_ids: Collection[str] | None = None,
        principal_agent_id: str | None = None,
        brain_ids: Collection[str] = (),
        brain_only: bool = False,
    ) -> tuple[str, dict[str, Any], str]:
        where, params, _personal = self._list_view_where(
            user_id,
            group_ids=group_ids,
            include_everyone=include_everyone,
            view="all",
            is_admin=is_admin,
            tag=None,
            keyword=None,
            status=None,
            include_trashed=False,
            has_live_data=None,
            watching=False,
            principal_ids=principal_ids,
            principal_agent_id=principal_agent_id,
            brain_ids=brain_ids,
            origin=_BRAIN_ORIGIN if brain_only else None,
        )
        if principal_ids is None:
            manages = _EDITS
        elif principal_agent_id:
            manages = "(p.owner_user_id = :uid AND p.created_by_agent_id = :principal_agent_id)"
        else:
            manages = "FALSE"
        return where, params, manages

    def review_view(
        self,
        user_id: str,
        *,
        group_ids: list[str],
        include_everyone: bool,
        is_admin: bool = False,
        principal_ids: Collection[str] | None = None,
        principal_agent_id: str | None = None,
        opens_for_all: bool = False,
        origin: str | None = None,
        space: str | None = None,
        owner_inactive: bool | None = None,
        older_than_days: int | None = None,
        max_inbound: int | None = None,
        q: str | None = None,
        sort: str = "oldest",
        limit: int = 50,
        offset: int = 0,
        brain_ids: Collection[str] = (),
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        if sort not in REVIEW_SORT_KEYS:
            raise ValueError(f"unknown sort: {sort!r}")
        where, params, manages = self._review_universe(
            user_id,
            group_ids=group_ids,
            include_everyone=include_everyone,
            is_admin=is_admin,
            principal_ids=principal_ids,
            principal_agent_id=principal_agent_id,
            brain_ids=brain_ids,
            brain_only=origin == _BRAIN_ORIGIN,
        )
        params.update(
            opens_for_all=bool(opens_for_all),
            limit=max(1, min(int(limit), 200)),
            offset=max(0, int(offset)),
            space_cap=REVIEW_SPACE_SUMMARY_CAP,
        )
        base = ["TRUE"]
        if origin is not None:
            base.append("p.origin = :origin")
            params["origin"] = origin
        else:
            base.append(f"p.origin <> '{_BRAIN_ORIGIN}'")
        if q is not None:
            base.append("p.title ILIKE :q ESCAPE '\\'")
            params["q"] = f"%{_escape_like(q.strip())}%"
        if space is not None:
            base.append(
                "EXISTS (SELECT 1 FROM artifact_space_members sm JOIN readable rs ON rs.id = sm.space_artifact_id "
                "WHERE sm.member_artifact_id = p.id AND sm.space_artifact_id = :space)"
            )
            params["space"] = space
        signal = ["TRUE"]
        if owner_inactive is not None:
            signal.append("d.owner_active = :owner_active")
            params["owner_active"] = not owner_inactive
        if older_than_days is not None:
            signal.append("d.effective_updated < now() - make_interval(days => :older_than_days)")
            params["older_than_days"] = int(older_than_days)
        if max_inbound is not None:
            signal.append("d.inbound_references <= :max_inbound")
            params["max_inbound"] = int(max_inbound)
        opens_gate = "(:opens_for_all OR (c.readership_enabled AND c.caller_manages))"
        sql = f"""
            WITH readable AS MATERIALIZED (
              SELECT p.id FROM artifacts p WHERE {where}
            ),
            cand AS MATERIALIZED (
              SELECT p.id, p.title, p.origin, p.owner_user_id, p.original_created_at, p.original_updated_at,
                     p.last_edited_at, p.readership_enabled, hv.finalized_at AS home_finalized_at,
                     u.name AS owner_name,
                     (u.id IS NOT NULL AND u.active AND u.deactivated_at IS NULL) AS owner_active,
                     {manages} AS caller_manages
                FROM artifacts p
                JOIN readable r ON r.id = p.id
                LEFT JOIN users u ON u.id = p.owner_user_id
                {_HEAD_VERSION_JOIN}
               WHERE {" AND ".join(base)}
            ),
            page_edits AS (
              SELECT ap.artifact_id AS id, MAX(pv.finalized_at) AS page_finalized_at
                FROM artifact_pages ap
                JOIN cand c ON c.id = ap.artifact_id
                JOIN artifact_page_versions pv
                  ON pv.page_id = ap.id AND pv.number = ap.head_version AND pv.state = 'live'
               WHERE ap.kind = 'page' AND ap.trashed_at IS NULL
               GROUP BY ap.artifact_id
            ),
            inbound AS (
              SELECT l.target_artifact_id AS id, COUNT(DISTINCT l.source_artifact_id) AS n
                FROM artifact_links l
                JOIN cand c ON c.id = l.target_artifact_id
                JOIN readable rs ON rs.id = l.source_artifact_id
               WHERE l.kind = 'reference' AND l.source_artifact_id <> l.target_artifact_id
               GROUP BY l.target_artifact_id
            ),
            related AS (
              SELECT e.id, COUNT(DISTINCT e.other_id) AS n
                FROM (
                  SELECT l.source_artifact_id AS id, l.target_artifact_id AS other_id
                    FROM artifact_links l JOIN cand c ON c.id = l.source_artifact_id
                   WHERE l.kind = 'related'
                  UNION ALL
                  SELECT l.target_artifact_id, l.source_artifact_id
                    FROM artifact_links l JOIN cand c ON c.id = l.target_artifact_id
                   WHERE l.kind = 'related'
                ) e
                JOIN readable ro ON ro.id = e.other_id
               WHERE e.other_id <> e.id
               GROUP BY e.id
            ),
            opens AS (
              SELECT rd.artifact_id AS id, COUNT(*) AS total,
                     COUNT(DISTINCT COALESCE('u:' || rd.user_id, 'g:' || rd.guest_id)) FILTER (WHERE NOT rd.anonymous) AS uniq
                FROM artifact_reads rd
                JOIN cand c ON c.id = rd.artifact_id
               WHERE rd.read_at >= now() - interval '180 days'
                 AND (:opens_for_all OR rd.named)
                 AND {opens_gate}
               GROUP BY rd.artifact_id
            ),
            spaces AS (
              SELECT sm.member_artifact_id AS id,
                     jsonb_agg(jsonb_build_object('id', sp.id, 'title', sp.title) ORDER BY lower(sp.title), sp.id)
                       AS items
                FROM artifact_space_members sm
                JOIN cand c ON c.id = sm.member_artifact_id
                JOIN readable rsp ON rsp.id = sm.space_artifact_id
                JOIN artifacts sp ON sp.id = sm.space_artifact_id
               GROUP BY sm.member_artifact_id
            ),
            titles AS (
              SELECT lower(btrim(p.title)) AS title_key, COUNT(*) AS n,
                     (ARRAY_AGG(p.id ORDER BY p.id))[1:{REVIEW_SAME_TITLE_CAP + 1}] AS ids
                FROM artifacts p
                JOIN readable r ON r.id = p.id
               WHERE btrim(p.title) <> ''
               GROUP BY lower(btrim(p.title))
              HAVING COUNT(*) > 1
            ),
            same AS (
              SELECT c.id, t.n - 1 AS n, (array_remove(t.ids, c.id))[1:{REVIEW_SAME_TITLE_CAP}] AS ids
                FROM cand c
                JOIN titles t ON t.title_key = lower(btrim(c.title))
            ),
            signals AS (
              SELECT c.id, c.title, c.origin, c.owner_user_id, c.owner_name, c.owner_active,
                     c.original_updated_at, c.caller_manages, c.home_finalized_at,
                     CASE WHEN c.original_created_at IS NOT NULL OR c.original_updated_at IS NOT NULL
                          THEN c.last_edited_at
                          ELSE GREATEST(c.home_finalized_at, pe.page_finalized_at) END AS last_edit_in_agnes,
                     COALESCE(ib.n, 0) AS inbound_references,
                     COALESCE(rl.n, 0) AS related_links,
                     CASE WHEN {opens_gate} THEN COALESCE(op.total, 0) END AS opens_total,
                     CASE WHEN {opens_gate} THEN COALESCE(op.uniq, 0) END AS opens_unique,
                     COALESCE(sa.n, 0) AS same_title_count,
                     COALESCE(sa.ids, ARRAY[]::text[]) AS same_title_ids,
                     COALESCE(sp.items, '[]'::jsonb) AS spaces
                FROM cand c
                LEFT JOIN page_edits pe ON pe.id = c.id
                LEFT JOIN inbound ib ON ib.id = c.id
                LEFT JOIN related rl ON rl.id = c.id
                LEFT JOIN opens op ON op.id = c.id
                LEFT JOIN spaces sp ON sp.id = c.id
                LEFT JOIN same sa ON sa.id = c.id
            ),
            dated AS (
              SELECT s.*, COALESCE(s.last_edit_in_agnes, s.original_updated_at, s.home_finalized_at)
                       AS effective_updated
                FROM signals s
            ),
            filtered AS MATERIALIZED (
              SELECT d.*,
                     CASE WHEN d.effective_updated IS NULL THEN 'unknown'
                          WHEN d.effective_updated >= now() - interval '90 days' THEN 'under_90_days'
                          WHEN d.effective_updated >= now() - interval '365 days' THEN '90_to_365_days'
                          WHEN d.effective_updated >= now() - interval '3 years' THEN '1_to_3_years'
                          ELSE 'over_3_years' END AS age_bucket
                FROM dated d
               WHERE {" AND ".join(signal)}
            ),
            summary AS (
              SELECT jsonb_build_object(
                       'total', (SELECT COUNT(*) FROM filtered),
                       'owner_active', (SELECT COUNT(*) FROM filtered WHERE owner_active),
                       'owner_inactive', (SELECT COUNT(*) FROM filtered WHERE NOT owner_active),
                       'zero_inbound_references', (SELECT COUNT(*) FROM filtered WHERE inbound_references = 0),
                       'with_same_title', (SELECT COUNT(*) FROM filtered WHERE same_title_count > 0),
                       'by_origin', COALESCE(
                         (SELECT jsonb_object_agg(o.origin, o.n) FROM
                           (SELECT origin, COUNT(*) AS n FROM filtered GROUP BY origin) o), '{{}}'::jsonb),
                       'by_age', COALESCE(
                         (SELECT jsonb_object_agg(a.age_bucket, a.n) FROM
                           (SELECT age_bucket, COUNT(*) AS n FROM filtered GROUP BY age_bucket) a), '{{}}'::jsonb),
                       'by_space', COALESCE(
                         (SELECT jsonb_agg(jsonb_build_object('id', t.id, 'title', t.title, 'count', t.n)
                                           ORDER BY t.n DESC, lower(t.title), t.id)
                            FROM (
                              SELECT sp.id, sp.title, COUNT(DISTINCT f.id) AS n
                                FROM filtered f
                                JOIN artifact_space_members sm ON sm.member_artifact_id = f.id
                                JOIN readable rsp ON rsp.id = sm.space_artifact_id
                                JOIN artifacts sp ON sp.id = sm.space_artifact_id
                               GROUP BY sp.id, sp.title
                               ORDER BY n DESC, lower(sp.title), sp.id
                               LIMIT :space_cap
                            ) t), '[]'::jsonb)
                     ) AS body
            )
            SELECT s.body AS summary, pg.*
              FROM summary s
              LEFT JOIN LATERAL (
                SELECT f.* FROM filtered f
                 ORDER BY {_REVIEW_SORTS[sort]}, f.id
                 LIMIT :limit OFFSET :offset
              ) pg ON TRUE
        """
        with self._engine.connect() as conn:
            result = conn.execute(sa.text(sql), params).mappings().all()
        summary = _review_summary(result[0]["summary"] if result else None)
        rows = [_review_row(r) for r in result if r["id"] is not None]
        return rows, summary

    def review_linked_from(
        self,
        user_id: str,
        artifact_ids: list[str],
        *,
        group_ids: list[str],
        include_everyone: bool,
        is_admin: bool = False,
        principal_ids: Collection[str] | None = None,
        principal_agent_id: str | None = None,
        brain_ids: Collection[str] = (),
    ) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {aid: {"items": [], "total": 0} for aid in artifact_ids}
        if not artifact_ids:
            return out
        where, params, _manages = self._review_universe(
            user_id,
            group_ids=group_ids,
            include_everyone=include_everyone,
            is_admin=is_admin,
            principal_ids=principal_ids,
            principal_agent_id=principal_agent_id,
            brain_ids=brain_ids,
        )
        params.update(targets=list(artifact_ids), cap=REVIEW_LINKED_FROM_CAP)
        sql = f"""
            WITH readable AS MATERIALIZED (
              SELECT p.id FROM artifacts p WHERE {where}
            ),
            link_edges AS (
              SELECT l.target_artifact_id AS target_id, l.source_artifact_id AS other_id, l.kind
                FROM artifact_links l WHERE l.target_artifact_id = ANY(:targets)
              UNION ALL
              SELECT l.source_artifact_id, l.target_artifact_id, l.kind
                FROM artifact_links l WHERE l.kind = 'related' AND l.source_artifact_id = ANY(:targets)
            ),
            visible AS (
              SELECT e.target_id, e.other_id, MIN(e.kind) AS kind
                FROM link_edges e JOIN readable r ON r.id = e.other_id
               WHERE e.other_id <> e.target_id
               GROUP BY e.target_id, e.other_id
            ),
            ranked AS (
              SELECT v.target_id, v.other_id, v.kind, a.title,
                     COUNT(*) OVER (PARTITION BY v.target_id) AS total,
                     ROW_NUMBER() OVER (PARTITION BY v.target_id ORDER BY lower(a.title), v.other_id) AS rn
                FROM visible v JOIN artifacts a ON a.id = v.other_id
            )
            SELECT target_id, other_id, kind, title, total FROM ranked WHERE rn <= :cap
             ORDER BY target_id, rn
        """
        with self._engine.connect() as conn:
            for r in conn.execute(sa.text(sql), params).mappings().all():
                entry = out[r["target_id"]]
                entry["total"] = int(r["total"])
                entry["items"].append({"id": r["other_id"], "title": r["title"], "kind": r["kind"]})
        return out

    def graph_record_rows(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.id, a.title, a.status, a.head_version, a.updated_at, v.queries_key "
                    "FROM artifacts a LEFT JOIN artifact_versions v "
                    "ON v.artifact_id = a.id AND v.number = a.head_version"
                )
            )
            return [dict(row) for row in rows.mappings().all()]

    def list_all(self, *, status: str | None = None, limit: int = 200, q: str | None = None) -> list[dict[str, Any]]:
        return self._list("TRUE", {}, status=status, q=q, limit=limit)

    def update_settings(self, artifact_id: str, **fields: Any) -> dict[str, Any]:
        """Apply a whitelisted settings patch.

        An unknown key is a ``ValueError``, not a silent drop: the caller is
        a route handler translating user input, and a settings write that
        quietly does nothing is worse than a 400.
        """
        if not fields:
            return self.get(artifact_id)  # type: ignore[return-value]
        statement, params = _settings_update(fields)
        with self._engine.begin() as conn:
            data_approvals.lapse_for_settings_in(conn, artifact_id, fields)
            conn.execute(statement, {**params, "__id": artifact_id})
            if "status" in fields:
                self.sync_metric_usage(conn, artifact_id)
        return self.get(artifact_id)  # type: ignore[return-value]

    def update_settings_in(self, conn: Connection, artifact_id: str, **fields: Any) -> None:
        """:meth:`update_settings`, in the caller's transaction.

        Returns nothing, unlike its sibling: the fresh row could only be read
        back on another connection, which cannot see this transaction's
        uncommitted write — a "current" row that is one step stale is worse
        than no row at all. The two share ``_settings_update`` so the
        whitelist and the password-epoch coupling cannot drift apart.
        """
        if not fields:
            return
        statement, params = _settings_update(fields)
        data_approvals.lapse_for_settings_in(conn, artifact_id, fields)
        conn.execute(statement, {**params, "__id": artifact_id})
        if "status" in fields:
            self.sync_metric_usage(conn, artifact_id)

    def set_brain_in(
        self, conn: Connection, artifact_id: str, *, state: str | None, by: str | None, domain_id: str | None
    ) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET brain_state = :state, brain_changed_by = :by, brain_domain_id = :domain_id, "
                "brain_changed_at = now() WHERE id = :id"
            ),
            {"state": state, "by": by, "domain_id": domain_id, "id": artifact_id},
        )

    def list_brain_added(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, title, brain_domain_id, brain_changed_at, visibility, instance_audience "
                    "FROM artifacts WHERE trashed_at IS NULL AND status = 'final' AND brain_state = 'added' "
                    "ORDER BY brain_changed_at DESC, id"
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    def brain_backfill_candidates(
        self, limit: int, skipped_limit: int = 50
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
        base = (
            "FROM artifacts a WHERE a.status = 'final' AND a.trashed_at IS NULL AND a.brain_state IS NULL "
            "AND a.import_state IS NULL"
        )
        summary = (
            "(SELECT v.summary FROM artifact_versions v WHERE v.artifact_id = a.id AND v.number = a.head_version)"
        )
        with self._engine.connect() as conn:
            with_summary = conn.execute(
                sa.text(
                    f"SELECT a.id, a.title, {summary} AS head_summary {base} AND {summary} IS NOT NULL "
                    "ORDER BY a.updated_at, a.id LIMIT :limit"
                ),
                {"limit": max(0, int(limit))},
            ).mappings().all()
            without = conn.execute(
                sa.text(
                    f"SELECT a.id, a.title {base} AND {summary} IS NULL ORDER BY a.updated_at, a.id LIMIT :skipped"
                ),
                {"skipped": max(0, int(skipped_limit))},
            ).mappings().all()
            without_total = conn.execute(sa.text(f"SELECT count(*) {base} AND {summary} IS NULL")).scalar_one()
            total = conn.execute(sa.text(f"SELECT count(*) {base} AND {summary} IS NOT NULL")).scalar_one()
        return (
            [dict(r) for r in with_summary],
            [dict(r) for r in without],
            max(0, int(total) - len(with_summary)),
            int(without_total),
        )

    def brain_added_ids(self, artifact_ids: Collection[str]) -> set[str]:
        if not artifact_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id FROM artifacts WHERE brain_state = 'added' AND id = ANY(:ids)"),
                {"ids": list(artifact_ids)},
            ).all()
        return {str(r[0]) for r in rows}

    def brain_description(self, artifact_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT v.summary FROM artifacts a JOIN artifact_versions v "
                    "ON v.artifact_id = a.id AND v.number = a.head_version WHERE a.id = :id"
                ),
                {"id": artifact_id},
            ).scalar_one_or_none()

    def replace_cover(
        self, artifact_id: str, *, cover_key: str | None, cover_sha256: str | None
    ) -> tuple[dict[str, Any], str | None]:
        with self._engine.begin() as conn:
            previous = conn.execute(
                sa.text("SELECT cover_key FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id}
            ).scalar_one_or_none()
            conn.execute(
                sa.text(
                    "UPDATE artifacts SET cover_key = :key, cover_sha256 = :sha, "
                    "cover_updated_at = current_timestamp WHERE id = :id"
                ),
                {"key": cover_key, "sha": cover_sha256, "id": artifact_id},
            )
            if previous and previous != cover_key:
                self.enqueue_blob_deletions(conn, artifact_id, [previous])
        return self.get(artifact_id), previous  # type: ignore[return-value]

    def clear_chat_agent(self, agent_id: str) -> int:
        """Unpin ``agent_id`` from every artifact whose ``chat_agent_id`` names
        it; returns how many rows moved.

        The agent-delete cascade's half of "cleared automatically if the
        agent is deleted" (spec §5.2): the column is FK-less and agents are
        soft-deleted, so no constraint ever does this. Exact match on the
        stored id only — the service stores ids, never slugs.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE artifacts SET chat_agent_id = NULL, updated_at = current_timestamp "
                    "WHERE chat_agent_id = :agent_id"
                ),
                {"agent_id": agent_id},
            )
        return int(result.rowcount or 0)

    def rotate_share_id(self, artifact_id: str) -> str:
        """Burn the public URL and mint a new one. Returns the new share id."""
        with self._engine.begin() as conn:
            return self.rotate_share_id_in(conn, artifact_id)

    def rotate_share_id_in(self, conn: Connection, artifact_id: str) -> str:
        share_id = ids.new_id()
        current = (
            conn.execute(
                sa.text("SELECT link_words, head_version FROM artifacts WHERE id = :id FOR UPDATE"),
                {"id": artifact_id},
            )
            .mappings()
            .first()
        )
        conn.execute(
            sa.text(
                "UPDATE artifacts SET share_id = :s, share_generation = share_generation + 1, "
                "password_epoch = password_epoch + 1, updated_at = current_timestamp WHERE id = :id"
            ),
            {"s": share_id, "id": artifact_id},
        )
        if current is not None and (current["link_words"] is not None or current["head_version"] is not None):
            self._replace_link_words(conn, artifact_id, current["link_words"])
        return share_id

    def get_by_link_words(self, words: str) -> dict[str, Any] | None:
        return self._one("link_words = :v", words)

    def ensure_link_words_in(self, conn: Connection, artifact_id: str) -> str:
        current = conn.execute(
            sa.text("SELECT link_words FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id}
        ).scalar_one()
        if current is not None:
            return str(current)
        return self._replace_link_words(conn, artifact_id, None)

    def _replace_link_words(self, conn: Connection, artifact_id: str, old: str | None) -> str:
        words = self._issue_link_words(conn, artifact_id)
        conn.execute(sa.text("UPDATE artifacts SET link_words = :w WHERE id = :id"), {"w": words, "id": artifact_id})
        if old is not None:
            self._retire_link_words(conn, artifact_id, old)
        return words

    @staticmethod
    def _issue_link_words(conn: Connection, artifact_id: str) -> str:
        for _ in range(32):
            words = conn.execute(
                sa.text(
                    "INSERT INTO artifact_link_words (words, artifact_id) VALUES (:w, :id) "
                    "ON CONFLICT (words) DO NOTHING RETURNING words"
                ),
                {"w": link_words.new_words(), "id": artifact_id},
            ).scalar_one_or_none()
            if words is not None:
                return str(words)
        raise RuntimeError("could not draw unused link words")

    @staticmethod
    def _retire_link_words(conn: Connection, artifact_id: str, words: str | None = None) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_link_words SET retired_at = current_timestamp "
                "WHERE artifact_id = :id AND retired_at IS NULL" + ("" if words is None else " AND words = :w")
            ),
            {"id": artifact_id, "w": words},
        )

    def set_data_settings(
        self, artifact_id: str, *, guard: Callable[[Connection], None] | None = None, **fields: Any
    ) -> dict[str, Any]:
        """Apply a whitelisted live-data/readership settings patch.

        An unknown key is a ``ValueError``, not a silent drop — same contract
        as :meth:`update_settings`, and for the same reason: the caller is a
        route handler translating user input, and a settings write that
        quietly does nothing is worse than a 400.

        Every one of these fields changes what the artifact will serve, so
        the write also bumps ``share_generation``: data tokens already in
        readers' browsers were minted against the old settings and must stop
        working the moment the settings move, not 15 minutes later.
        """
        unknown = set(fields) - _DATA_SETTINGS_WHITELIST
        if unknown:
            raise ValueError(f"not a data settings field: {sorted(unknown)}")
        if not fields:
            return self.get(artifact_id)  # type: ignore[return-value]
        assignments = ", ".join(f"{name} = :{name}" for name in fields)
        # SET expressions read the OLD row, so this compares the stored value
        # with the new one: only an actual change of producer moves it.
        # (A separate parameter per comparison: reusing ``:name`` in both the
        # assignment and the comparison makes Postgres deduce two types.)
        compared = {f"__was_{name}": fields[name] for name in _DATA_PRODUCER_FIELDS if name in fields}
        changed = " OR ".join(f"{key[len('__was_') :]} IS DISTINCT FROM :{key}" for key in compared)
        data_bump = f", data_generation = data_generation + CASE WHEN {changed} THEN 1 ELSE 0 END" if changed else ""
        with self._engine.begin() as conn:
            if guard is not None:
                guard(conn)
            data_approvals.lapse_for_data_settings_in(conn, artifact_id, fields)
            conn.execute(
                sa.text(
                    f"UPDATE artifacts SET {assignments}, share_generation = share_generation + 1{data_bump}, "
                    "updated_at = current_timestamp WHERE id = :__id"
                ),
                {**fields, **compared, "__id": artifact_id},
            )
        return self.get(artifact_id)  # type: ignore[return-value]

    def bump_share_generations(self, conn: Connection, artifact_ids: Collection[str]) -> int:
        ids = sorted(set(artifact_ids))
        if not ids:
            return 0
        return int(
            conn.execute(
                sa.text(
                    "UPDATE artifacts SET share_generation = share_generation + 1, "
                    "updated_at = current_timestamp WHERE id = ANY(:ids)"
                ),
                {"ids": ids},
            ).rowcount
        )

    def bump_share_generation(self, conn: Connection, artifact_id: str) -> int:
        """Invalidate every data token already minted; returns the new value.

        Called by link rotation, trashing and any sharing change — in the
        caller's transaction, so the generation moves atomically with the act
        that justified it and no window exists where the old token is still
        honoured against the new state.
        """
        return int(
            conn.execute(
                sa.text(
                    "UPDATE artifacts SET share_generation = share_generation + 1, "
                    "updated_at = current_timestamp WHERE id = :id RETURNING share_generation"
                ),
                {"id": artifact_id},
            ).scalar_one()
        )

    def bump_expiry_revision(self, conn: Connection, artifact_id: str) -> int:
        """Move ``expiry_revision`` in the caller's transaction; returns the
        new value.

        Called by :meth:`ArtifactsService._write_settings` whenever
        ``expires_at`` changes, the artifact moves to or from ``final``, or
        ``expiry_reminder_days`` changes (migration 0168) — never directly
        through :meth:`update_settings_in`, which keeps it out of
        ``_SETTINGS_WHITELIST`` on purpose so a generic settings patch can
        never set it to an arbitrary value. The scheduler's reminder outbox
        keys on ``(artifact_id, expiry_revision, phase)``, so a stale
        revision is what would make a changed expiry silently keep firing
        the OLD reminder.
        """
        return int(
            conn.execute(
                sa.text(
                    "UPDATE artifacts SET expiry_revision = expiry_revision + 1, "
                    "updated_at = current_timestamp WHERE id = :id RETURNING expiry_revision"
                ),
                {"id": artifact_id},
            ).scalar_one()
        )

    def set_version_queries(
        self,
        conn: Connection,
        artifact_id: str,
        number: int,
        *,
        queries_key: str | None,
        queries_hash: str | None,
        metrics: list[dict[str, str]] | None = None,
    ) -> None:
        """Attach the published ``queries.json`` to one version.

        In the caller's transaction because it is part of finalizing a
        version: the content blob, its queries and the row flipping to
        ``live`` have to commit together, or a reader could reach a version
        whose queries are not yet recorded.
        """
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET queries_key = :key, queries_hash = :hash, "
                "queries_metrics = CAST(:metrics AS JSONB) WHERE artifact_id = :pid AND number = :n"
            ),
            {
                "key": queries_key,
                "hash": queries_hash,
                "metrics": json.dumps(metrics) if metrics else None,
                "pid": artifact_id,
                "n": number,
            },
        )

    def set_version_actions(
        self,
        conn: Connection,
        artifact_id: str,
        number: int,
        *,
        actions: list[dict[str, Any]],
        actions_hash: str,
    ) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET actions = CAST(:actions AS JSONB), actions_hash = :hash "
                "WHERE artifact_id = :pid AND number = :n"
            ),
            {"actions": json.dumps(actions), "hash": actions_hash, "pid": artifact_id, "n": number},
        )

    def sync_metric_usage(self, conn: Connection, artifact_id: str) -> None:
        conn.execute(sa.text("DELETE FROM artifact_metric_usage WHERE artifact_id = :id"), {"id": artifact_id})
        conn.execute(
            sa.text(
                "INSERT INTO artifact_metric_usage (artifact_id, query_name, metric_id, approval_id) "
                "SELECT a.id, m.query_name, m.metric_id, m.approval_id "
                "FROM artifacts a "
                "JOIN artifact_versions v ON v.artifact_id = a.id AND v.number = a.head_version AND v.state = 'live' "
                "CROSS JOIN LATERAL jsonb_to_recordset(v.queries_metrics) "
                "AS m(query_name text, metric_id text, approval_id text) "
                "WHERE a.id = :id AND a.import_state IS NULL AND a.status <> 'trashed' AND v.queries_metrics IS NOT NULL "
                "AND m.metric_id IS NOT NULL"
            ),
            {"id": artifact_id},
        )
        conn.execute(sa.text("DELETE FROM artifact_certified_query_usage WHERE artifact_id = :id"), {"id": artifact_id})
        conn.execute(
            sa.text(
                "INSERT INTO artifact_certified_query_usage "
                "(artifact_id, query_name, certified_query_id, certification_id) "
                "SELECT a.id, m.query_name, m.certified_query_id, m.certification_id "
                "FROM artifacts a "
                "JOIN artifact_versions v ON v.artifact_id = a.id AND v.number = a.head_version AND v.state = 'live' "
                "CROSS JOIN LATERAL jsonb_to_recordset(v.queries_metrics) "
                "AS m(query_name text, certified_query_id text, certification_id text) "
                "WHERE a.id = :id AND a.import_state IS NULL AND a.status <> 'trashed' AND v.queries_metrics IS NOT NULL "
                "AND m.certified_query_id IS NOT NULL"
            ),
            {"id": artifact_id},
        )

    def delete(self, artifact_id: str) -> list[str]:
        """Delete an artifact and return every object key it referenced.

        The keys come back so the caller can enqueue them on the deletion
        outbox in the same transaction — the row is gone either way, and an
        orphaned blob is recoverable where a live row pointing at a deleted
        blob is not.
        """
        with self._engine.begin() as conn:
            return self.delete_in(conn, artifact_id)

    def delete_in(self, conn: Connection, artifact_id: str) -> list[str]:
        """:meth:`delete`, in the caller's transaction.

        This is the form a purge actually needs: the row delete and the
        matching ``artifact_blob_deletions`` rows have to commit together
        (spec §6), so the service opens ONE transaction and calls this plus
        ``enqueue_blob_deletions`` inside it. A crash in between can then
        only orphan a blob — which the reconcile pass finds — never leave a
        live row pointing at content that is already gone.
        """
        keys = self._version_keys(conn, artifact_id)
        keys += list(
            conn.execute(
                sa.text(
                    "SELECT v.html_key FROM artifact_page_versions v JOIN artifact_pages p ON p.id = v.page_id WHERE p.artifact_id = :id UNION SELECT v.source_key FROM artifact_page_versions v JOIN artifact_pages p ON p.id = v.page_id WHERE p.artifact_id = :id"
                ),
                {"id": artifact_id},
            ).scalars()
        )
        # The live-data snapshot rows go with the artifact (ON DELETE
        # CASCADE); their objects must go through the outbox with the rest.
        keys += [
            k
            for k in conn.execute(
                sa.text("SELECT object_key FROM artifact_data_snapshots WHERE artifact_id = :id"),
                {"id": artifact_id},
            ).scalars()
            if k
        ]
        keys += list(
            conn.execute(
                sa.text("SELECT object_key FROM artifact_assets WHERE artifact_id = :id"), {"id": artifact_id}
            ).scalars()
        )
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = :id"), {"id": artifact_id})
        search_mirror.delete_artifact(conn, artifact_id)
        self._retire_link_words(conn, artifact_id)
        return keys

    # -- versions ------------------------------------------------------
    def allocate_version_number(self, conn: Connection, artifact_id: str) -> int:
        """Hand out the next version number inside the caller's transaction.

        A single guarded ``UPDATE … RETURNING`` is the whole allocator: two
        concurrent publishes serialize on the row, and a number is consumed
        even if the upload that follows never lands. Gaps are normal; reuse
        would be a correctness bug (a stale reader could hit a recycled key).
        """
        n = conn.execute(
            sa.text(
                "UPDATE artifacts SET next_version = next_version + 1, updated_at = current_timestamp "
                "WHERE id = :id RETURNING next_version - 1"
            ),
            {"id": artifact_id},
        ).scalar_one()
        return int(n)

    def claim_version_number(self, conn: Connection, artifact_id: str, number: int) -> int:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET next_version = GREATEST(next_version, :n + 1), "
                "updated_at = current_timestamp WHERE id = :id RETURNING id"
            ),
            {"id": artifact_id, "n": number},
        ).scalar_one()
        return number

    def newest_version_number(
        self, conn: Connection, artifact_id: str, *, states: tuple[str, ...] = ("live",)
    ) -> int | None:
        """The highest version number in ``states``, inside the caller's
        transaction — ``("live", "reserved")`` counts a publish still in
        flight, which is what an expected-head check has to see."""
        n = conn.execute(
            sa.text(
                "SELECT max(number) FROM artifact_versions "
                "WHERE artifact_id = :id AND state = ANY(CAST(:states AS text[]))"
            ),
            {"id": artifact_id, "states": list(states)},
        ).scalar()
        return int(n) if n is not None else None

    def reattribute_author(self, conn: Connection, merged_id: str, survivor_id: str) -> int:
        params = {
            "merged": merged_id,
            "survivor": survivor_id,
            "merged_reviewer": f"admin:{merged_id}",
            "survivor_reviewer": f"admin:{survivor_id}",
        }
        statements = (
            "UPDATE artifact_versions SET author_user_id = :survivor WHERE author_user_id = :merged",
            "UPDATE artifact_page_versions SET author_user_id = :survivor WHERE author_user_id = :merged",
            "UPDATE artifact_versions SET code_review_reviewer = :survivor_reviewer "
            "WHERE code_review_reviewer = :merged_reviewer",
            "UPDATE artifacts SET data_identity_user_id = :survivor WHERE data_identity_user_id = :merged",
        )
        return sum(int(conn.execute(sa.text(sql), params).rowcount or 0) for sql in statements)

    def reserve_version(
        self,
        conn: Connection,
        artifact_id: str,
        number: int,
        *,
        author_user_id: str | None,
        author_agent_id: str | None,
        title: str,
        note: str | None,
        base_version: int | None,
        source_type: str,
        html_key: str,
        source_key: str | None,
        design_system_ref: str | None,
        summary: str | None = None,
        keywords: list[str] | None = None,
        design_system_ref_state: str | None = None,
        content_system_ref: str | None = None,
        content_system_digest: str | None = None,
        writing_style_ref: str | None = None,
        writing_style_digest: str | None = None,
        publish_token: str | None = None,
        inherit_keywords: bool = False,
        properties: dict[str, Any] | None = None,
        workbook_key: str | None = None,
        summary_source: str | None = None,
    ) -> None:
        """Write the ``reserved`` row that claims the object keys.

        ``summary``/``keywords`` arrive already normalized
        (``src/artifacts/summaries.py``); a summary given here is the
        author's, so it is stamped ``summary_source='author'``.
        """
        if inherit_keywords and keywords is None:
            served = conn.execute(
                sa.text(
                    "SELECT v.keywords FROM artifacts a JOIN artifact_versions v "
                    "ON v.artifact_id = a.id AND v.number = a.head_version AND v.state = 'live' "
                    "WHERE a.id = :id"
                ),
                {"id": artifact_id},
            ).first()
            if served is not None and served[0]:
                keywords = list(served[0])
        if properties is None:
            inherited = (
                conn.execute(
                    sa.text("SELECT properties FROM artifact_versions WHERE artifact_id = :id AND number = :base"),
                    {"id": artifact_id, "base": base_version},
                ).scalar()
                if base_version
                else None
            )
            properties = as_map(inherited)
        conn.execute(
            sa.text(
                """
                INSERT INTO artifact_versions
                  (artifact_id, number, state, author_user_id, author_agent_id, title, note,
                   base_version, source_type, html_key, source_key, design_system_ref,
                   design_system_ref_state, content_system_ref, content_system_digest, writing_style_ref, writing_style_digest,
                   summary, keywords, summary_source, publish_token, properties, workbook_key)
                VALUES
                  (:pid, :n, 'reserved', :author, :agent, :title, :note, :base, :stype, :hkey, :skey, :ds,
                   :ds_state, :cs, :cs_digest, :ws, :ws_digest, :summary, CAST(:keywords AS jsonb), :ssource, :ptoken, CAST(:properties AS jsonb), :wkey)
                """
            ),
            {
                "properties": json.dumps(properties),
                "summary": summary,
                "keywords": _json(keywords),
                "ssource": _summary_source(summary, summary_source),
                "ptoken": publish_token,
                "pid": artifact_id,
                "n": number,
                "author": author_user_id,
                "agent": author_agent_id,
                "title": title,
                "note": note,
                "base": base_version,
                "stype": source_type,
                "hkey": html_key,
                "skey": source_key,
                "wkey": workbook_key,
                "ds": design_system_ref,
                "ds_state": design_system_ref_state or ("resolved" if design_system_ref else None),
                "cs": content_system_ref,
                "cs_digest": content_system_digest,
                "ws": writing_style_ref,
                "ws_digest": writing_style_digest,
            },
        )

    def finalize_version(
        self,
        conn: Connection,
        artifact_id: str,
        number: int,
        *,
        state: str,
        html_bytes: int,
        source_bytes: int,
        html_sha256: str | None,
        cover_key: str | None = None,
        cover_sha256: str | None = None,
        inherit_keywords: bool = False,
        workbook_bytes: int = 0,
    ) -> None:
        """Flip a ``reserved`` row to ``live`` once the blob is up.

        Guarded on ``state = 'reserved'`` and fenced against the expiry pass
        by the row itself: whichever of this UPDATE and the expiry's DELETE
        takes the row lock first wins, and the other sees the outcome. Raises
        :class:`ReservationLost` when the reservation is gone — the caller's
        transaction then rolls back instead of publishing a row-less version.
        """
        if inherit_keywords:
            conn.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id})
            conn.execute(
                sa.text(
                    "UPDATE artifact_versions SET keywords = h.keywords FROM ("
                    "SELECT v.keywords FROM artifacts a JOIN artifact_versions v "
                    "ON v.artifact_id = a.id AND v.number = a.head_version AND v.state = 'live' "
                    "WHERE a.id = :id) h "
                    "WHERE artifact_versions.artifact_id = :id AND artifact_versions.number = :n "
                    "AND artifact_versions.state = 'reserved' AND h.keywords IS NOT NULL "
                    "AND jsonb_array_length(h.keywords) > 0"
                ),
                {"id": artifact_id, "n": number},
            )
        result = conn.execute(
            sa.text(
                """
                UPDATE artifact_versions
                   SET state = :state, html_bytes = :hb, source_bytes = :sb, workbook_bytes = :wb,
                       html_sha256 = :sha, cover_key = :cover_key, cover_sha256 = :cover_sha256,
                       finalized_at = current_timestamp
                 WHERE artifact_id = :pid AND number = :n AND state = 'reserved'
                """
            ),
            {
                "state": state,
                "hb": html_bytes,
                "sb": source_bytes,
                "wb": workbook_bytes,
                "sha": html_sha256,
                "cover_key": cover_key,
                "cover_sha256": cover_sha256,
                "pid": artifact_id,
                "n": number,
            },
        )
        if not result.rowcount:
            raise ReservationLost(f"{artifact_id}@v{number} is no longer reserved")

    def set_version_summary(self, artifact_id: str, number: int, **fields: Any) -> dict[str, Any] | None:
        """Edit a version's ``summary`` and/or ``keywords`` after publishing.

        Only the keys passed are touched (already normalized by the caller).
        Setting a summary marks it the author's unless the caller says it is
        an unedited model suggestion (``summary_source='llm'``, verified by
        the service); clearing it clears its source too, so a later LLM job
        may fill it again. Returns the updated row, or ``None`` when the
        version does not exist.
        """
        unknown = set(fields) - {"summary", "keywords", "summary_source"}
        if unknown:
            raise ValueError(f"not a summary field: {sorted(unknown)}")
        source = fields.get("summary_source") or "author"
        if source not in ("author", "llm"):
            raise ValueError(f"not a summary source: {source!r}")
        assignments: list[str] = []
        params: dict[str, Any] = {"pid": artifact_id, "n": number}
        if "summary" in fields:
            assignments.append("summary = :summary")
            assignments.append("summary_source = :ssource")
            params["summary"] = fields["summary"]
            params["ssource"] = source if fields["summary"] else None
        if "keywords" in fields:
            assignments.append("keywords = CAST(:keywords AS jsonb)")
            params["keywords"] = _json(fields["keywords"])
        if not assignments:
            return self.get_version(artifact_id, number)
        with self._engine.begin() as conn:
            if "keywords" in fields:
                conn.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :pid FOR UPDATE"), params)
            row = (
                conn.execute(
                    sa.text(
                        f"UPDATE artifact_versions SET {', '.join(assignments)} "
                        "WHERE artifact_id = :pid AND number = :n RETURNING *"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def set_llm_summary(self, artifact_id: str, number: int, *, summary: str, keywords: list[str]) -> bool:
        """Store a model-written summary — ONLY while the version has none.

        The ``summary IS NULL`` guard is in the UPDATE itself, so an author
        summary that lands between the job's read and this write always
        wins. Keywords the author already gave are kept; the model's fill an
        empty list only. Returns whether the row was written.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    UPDATE artifact_versions
                       SET summary = :summary, summary_source = 'llm',
                           keywords = CASE WHEN keywords IS NULL OR jsonb_array_length(keywords) = 0
                                           THEN CAST(:keywords AS jsonb) ELSE keywords END
                     WHERE artifact_id = :pid AND number = :n AND summary IS NULL
                       AND state = 'live'
                    """
                ),
                {"pid": artifact_id, "n": number, "summary": summary, "keywords": _json(list(keywords))},
            )
        return bool(result.rowcount)

    # -- the viewer-data security review (migration ``0157``) -------------

    def request_code_review(self, artifact_id: str, number: int, *, run: str, force: bool = False) -> bool:
        """Mark a LIVE version's review ``pending`` under fence token ``run``.

        Not forced, only a version that was never reviewed is touched, so the
        many "make sure this version is reviewed" call sites (publish, mode
        switch, a reader's first data call) cannot reset a verdict. Forced (a
        re-run), the previous verdict and findings are cleared. Returns
        whether the row was written — the caller enqueues a job only then.
        """
        guard = "" if force else " AND code_review_state IS NULL"
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    f"""
                    UPDATE artifact_versions
                       SET code_review_state = 'pending', code_review_run = :run,
                           code_review_findings = '[]'::jsonb, code_review_reviewer = NULL,
                           code_review_note = NULL, code_review_binding = NULL, code_review_policy = NULL,
                           code_review_requested_at = now(),
                           code_review_reviewed_at = NULL
                     WHERE artifact_id = :pid AND number = :n AND state = 'live'{guard}
                    """
                ),
                {"pid": artifact_id, "n": number, "run": run},
            )
        return bool(result.rowcount)

    def claim_code_review_rerun(self, artifact_id: str, number: int, *, limit: int, window_seconds: int) -> bool:
        """Spend one of an Editor's ``limit`` re-runs of a LIVE version's
        review in the rolling ``window_seconds`` (migration ``0158``). A
        window older than that starts over at this re-run. Atomic: two
        concurrent claims cannot both take the last one. Returns whether the
        re-run may go ahead."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    UPDATE artifact_versions
                       SET code_review_reruns = CASE
                               WHEN code_review_rerun_window_at IS NULL
                                 OR code_review_rerun_window_at < now() - make_interval(secs => :window)
                               THEN 1 ELSE COALESCE(code_review_reruns, 0) + 1 END,
                           code_review_rerun_window_at = CASE
                               WHEN code_review_rerun_window_at IS NULL
                                 OR code_review_rerun_window_at < now() - make_interval(secs => :window)
                               THEN now() ELSE code_review_rerun_window_at END
                     WHERE artifact_id = :pid AND number = :n AND state = 'live'
                       AND (code_review_rerun_window_at IS NULL
                            OR code_review_rerun_window_at < now() - make_interval(secs => :window)
                            OR COALESCE(code_review_reruns, 0) < :limit)
                    """
                ),
                {"pid": artifact_id, "n": number, "window": int(window_seconds), "limit": int(limit)},
            )
        return bool(result.rowcount)

    def set_code_review_result(
        self,
        artifact_id: str,
        number: int,
        *,
        run: str,
        state: str,
        findings: list[dict],
        reviewer: str | None,
        note: str | None,
        binding: str | None = None,
        policy: str | None = None,
    ) -> bool:
        """Record a review outcome — ONLY while ``run`` is still the request
        in flight. A newer request or an admin override moved (or cleared)
        the token, and a slow job's answer to the old question is dropped.
        ``binding`` is the content hash the verdict is about (see
        ``src/artifacts/code_review.py::binding_for``); an approval is
        honoured only while the version still hashes to it.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    UPDATE artifact_versions
                       SET code_review_state = CAST(:state AS varchar), code_review_findings = CAST(:findings AS jsonb),
                           code_review_reviewer = :reviewer, code_review_note = :note,
                           code_review_binding = :binding, code_review_policy = :policy,
                           code_review_reviewed_at = CASE WHEN CAST(:state AS varchar) = 'pending' THEN NULL ELSE now() END
                     WHERE artifact_id = :pid AND number = :n AND code_review_run = :run
                    """
                ),
                {
                    "pid": artifact_id,
                    "n": number,
                    "run": run,
                    "state": state,
                    "findings": _json(list(findings)),
                    "reviewer": reviewer,
                    "note": note,
                    "binding": binding,
                    "policy": policy,
                },
            )
        return bool(result.rowcount)

    def override_code_review(
        self,
        artifact_id: str,
        number: int,
        *,
        reviewer: str,
        note: str,
        state: str = "approved",
        binding: str | None = None,
        policy: str | None = None,
    ) -> dict[str, Any] | None:
        """An admin's decision on ONE version: ``approved`` ("approve
        anyway") or ``needs_admin`` (an approval revoked), attributed, with
        the reason, bound to the content hash it was made about, and the run
        token cleared so a job in flight cannot overturn it. Findings are
        kept — they are what the admin decided over. Returns the row BEFORE
        the change (for the audit trail), or ``None`` when there is no such
        live version.
        """
        with self._engine.begin() as conn:
            before = (
                conn.execute(
                    sa.text(
                        "SELECT code_review_state FROM artifact_versions "
                        "WHERE artifact_id = :pid AND number = :n AND state = 'live' FOR UPDATE"
                    ),
                    {"pid": artifact_id, "n": number},
                )
                .mappings()
                .first()
            )
            if before is None:
                return None
            conn.execute(
                sa.text(
                    """
                    UPDATE artifact_versions
                       SET code_review_state = CAST(:state AS varchar), code_review_reviewer = :reviewer,
                           code_review_note = :note, code_review_run = NULL,
                           code_review_binding = :binding, code_review_policy = :policy,
                           code_review_findings = COALESCE(code_review_findings, '[]'::jsonb),
                           code_review_requested_at = COALESCE(code_review_requested_at, now()),
                           code_review_reviewed_at = now()
                     WHERE artifact_id = :pid AND number = :n
                    """
                ),
                {
                    "pid": artifact_id,
                    "n": number,
                    "reviewer": reviewer,
                    "note": note,
                    "state": state,
                    "binding": binding,
                    "policy": policy,
                },
            )
        return dict(before)

    @memoized_repo_read("artifact")
    def get_version(self, artifact_id: str, number: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.get_version_in(conn, artifact_id, number)

    def get_version_in(self, conn: Connection, artifact_id: str, number: int) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text("SELECT * FROM artifact_versions WHERE artifact_id = :pid AND number = :n"),
                {"pid": artifact_id, "n": number},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def newest_approved_live_version(self, artifact_id: str, at_most: int, policy: str) -> int | None:
        with self._engine.connect() as conn:
            number = conn.execute(
                sa.text(
                    "SELECT max(number) FROM artifact_versions WHERE artifact_id = :pid AND number <= :n "
                    "AND state = 'live' AND code_review_state = 'approved' AND code_review_policy = :policy"
                ),
                {"pid": artifact_id, "n": at_most, "policy": policy},
            ).scalar()
        return int(number) if number is not None else None

    def find_version_by_publish_token(self, publish_token: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_versions WHERE publish_token = :t "
                        "ORDER BY (state = 'live') DESC, reserved_at DESC LIMIT 1"
                    ),
                    {"t": publish_token},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_live_versions_by_token_prefix(self, prefix: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_versions WHERE state = 'live' AND publish_token IS NOT NULL "
                        "AND starts_with(publish_token, :p) ORDER BY reserved_at DESC"
                    ),
                    {"p": prefix},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_versions(self, artifact_id: str, *, states: tuple[str, ...] = ("live",)) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_versions WHERE artifact_id = :pid AND state = ANY(:states) "
                        "ORDER BY number DESC"
                    ),
                    {"pid": artifact_id, "states": list(states)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_versions(self, artifact_id: str, *, states: tuple[str, ...] = ("live",)) -> int:
        with self._engine.connect() as conn:
            n = conn.execute(
                sa.text("SELECT count(*) FROM artifact_versions WHERE artifact_id = :pid AND state = ANY(:states)"),
                {"pid": artifact_id, "states": list(states)},
            ).scalar_one()
        return int(n)

    def delete_version(self, conn: Connection, artifact_id: str, number: int) -> dict[str, Any]:
        """Delete one version, RETURNING the row so the caller keeps its keys."""
        from src.artifacts.asset_refs import assets_repo
        from src.artifacts.pages import home_page_id

        assets = assets_repo()
        if assets is not None:
            assets.release_holder(conn, artifact_id, "revision", home_page_id(artifact_id), number)
        conn.execute(
            sa.text(
                "UPDATE artifact_decisions SET version_number = NULL, updated_at = current_timestamp "
                "WHERE artifact_id = :pid AND version_number = :n "
                "AND (page_id IS NULL OR page_id = 'ap_' || md5('home:' || artifact_id))"
            ),
            {"pid": artifact_id, "n": number},
        )
        conn.execute(
            sa.text(
                "DELETE FROM artifact_revision_link_scans "
                "WHERE artifact_id = :pid AND page_id = 'ap_' || md5('home:' || :pid) AND revision = :n"
            ),
            {"pid": artifact_id, "n": number},
        )
        conn.execute(
            sa.text(
                "DELETE FROM artifact_revision_outlines "
                "WHERE artifact_id = :pid AND page_id = 'ap_' || md5('home:' || :pid) AND revision = :n"
            ),
            {"pid": artifact_id, "n": number},
        )
        row = (
            conn.execute(
                sa.text("DELETE FROM artifact_versions WHERE artifact_id = :pid AND number = :n RETURNING *"),
                {"pid": artifact_id, "n": number},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise KeyError(f"{artifact_id}@v{number}")
        return dict(row)

    def has_data_approvals(self, artifact_id: str) -> bool:
        with self._engine.connect() as conn:
            return data_approvals.has_approved_in(conn, artifact_id)

    def recompute_head(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        previous_head: int | None = -1,
        previous_hash: str | None = None,
        head_tables: dict[int, Any] | None = None,
    ) -> int | None:
        if previous_head == -1:
            previous_head = conn.execute(
                sa.text("SELECT head_version FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id}
            ).scalar()
        head = self._recompute_head(conn, artifact_id)
        if head is not None and head != previous_head and data_approvals.has_approved_in(conn, artifact_id):
            from src.artifacts.data_approvals import UNKNOWN, lapse_for_head_in, version_tables

            version = self.get_version_in(conn, artifact_id, head) or {}
            prepared = head_tables or {}
            tables = prepared[head] if head in prepared else version_tables(artifact_id, version)
            if tables is UNKNOWN:
                if previous_hash is None and previous_head is not None:
                    previous_hash = (self.get_version_in(conn, artifact_id, previous_head) or {}).get("queries_hash")
                if previous_hash is None or previous_hash != version.get("queries_hash"):
                    tables = None
            lapse_for_head_in(conn, artifact_id, tables)
        return head

    def _recompute_head(self, conn: Connection, artifact_id: str) -> int | None:
        """Re-seat ``head_version`` after a publish, delete or pin change.

        A pin wins while the version it names is still live; otherwise the
        head falls back to the highest live version, and an artifact with
        no live version at all drops back to ``latest`` so the next publish
        is served without a manual un-pin.
        """
        pub = (
            conn.execute(
                sa.text("SELECT head_mode, head_version FROM artifacts WHERE id = :id FOR UPDATE"),
                {"id": artifact_id},
            )
            .mappings()
            .one()
        )
        if pub["head_mode"] == "pinned" and pub["head_version"] is not None:
            live = conn.execute(
                sa.text("SELECT 1 FROM artifact_versions WHERE artifact_id = :id AND number = :n AND state = 'live'"),
                {"id": artifact_id, "n": pub["head_version"]},
            ).first()
            if live:
                self._mirror_head_refs(conn, artifact_id, int(pub["head_version"]))
                self.sync_metric_usage(conn, artifact_id)
                self.ensure_link_words_in(conn, artifact_id)
                return int(pub["head_version"])
        latest = conn.execute(
            sa.text("SELECT max(number) FROM artifact_versions WHERE artifact_id = :id AND state = 'live'"),
            {"id": artifact_id},
        ).scalar()
        # The mode is decided here rather than in a SQL CASE over ``:h``:
        # with no live version left the bind is NULL, and Postgres cannot
        # infer a type for a parameter that appears only as ``$1 IS NULL``
        # (psycopg AmbiguousParameter). We already hold the locked row, so
        # the same decision is one Python expression.
        head_mode = "latest" if latest is None else pub["head_mode"]
        conn.execute(
            sa.text(
                "UPDATE artifacts SET head_version = :h, head_mode = :mode, "
                "updated_at = current_timestamp WHERE id = :id"
            ),
            {"h": latest, "mode": head_mode, "id": artifact_id},
        )
        self._mirror_head_refs(conn, artifact_id, latest)
        self.sync_metric_usage(conn, artifact_id)
        if latest is not None:
            self.ensure_link_words_in(conn, artifact_id)
        return int(latest) if latest is not None else None

    @staticmethod
    def lock_design_system_version(conn: Connection, design_system_id: str, number: int) -> bool:
        return (
            conn.execute(
                sa.text("SELECT 1 FROM design_system_versions WHERE design_system_id = :id AND number = :n FOR SHARE"),
                {"id": design_system_id, "n": number},
            ).first()
            is not None
        )

    @staticmethod
    def _mirror_head_refs(conn: Connection, artifact_id: str, head: int | None) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifacts SET (design_system_ref, content_system_ref, writing_style_ref) = ("
                "SELECT design_system_ref, content_system_ref, writing_style_ref FROM artifact_versions "
                "WHERE artifact_id = :id AND number = :h"
                ") WHERE id = :id"
            ),
            {"id": artifact_id, "h": head},
        )

    def claim_expired_reserved(self, older_than: datetime) -> list[dict[str, Any]]:
        """Take every ``reserved`` row whose upload never landed; the rows.

        One transaction: the guarded ``DELETE … RETURNING`` removes exactly
        the rows still ``reserved`` when it takes their locks, and their
        object keys go on the deletion outbox in the same commit. A publish
        that finalized first keeps its (now live) row — the DELETE re-checks
        ``state`` after waiting on the lock — and one that finalizes later
        finds nothing to flip (:class:`ReservationLost`). Selecting first and
        deleting later is exactly the race this replaces: a version that went
        live in between was deleted with its head still pointing at it.

        ``queries_key`` is only written in the finalize transaction, so an
        abandoned upload's ``queries.json`` is not on the row; the reconcile
        pass collects it as an unreferenced object.
        """
        with self._engine.begin() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    sa.text(
                        "DELETE FROM artifact_versions WHERE state = 'reserved' AND reserved_at < :cutoff "
                        "AND NOT EXISTS "
                        "(SELECT 1 FROM artifacts ia WHERE ia.id = artifact_versions.artifact_id "
                        "AND ia.import_state IS NOT NULL) RETURNING *"
                    ),
                    {"cutoff": older_than},
                )
                .mappings()
                .all()
            ]
            page_rows = (
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_page_versions v USING artifact_pages p WHERE v.page_id = p.id AND v.state = 'reserved' AND v.reserved_at < :cutoff "
                        "AND NOT EXISTS (SELECT 1 FROM artifacts ia WHERE ia.id = p.artifact_id "
                        "AND ia.import_state IS NOT NULL) "
                        "RETURNING v.*, p.artifact_id"
                    ),
                    {"cutoff": older_than},
                )
                .mappings()
                .all()
            )
            rows.extend(dict(row) for row in page_rows)
            for row in rows:
                keys = [
                    row.get("html_key"),
                    row.get("source_key"),
                    row.get("queries_key"),
                    row.get("imported_queries_key"),
                    row.get("workbook_key"),
                ]
                self.enqueue_blob_deletions(conn, row["artifact_id"], [k for k in keys if k])
        with self._engine.begin() as conn:
            pending_pages = (
                conn.execute(
                    sa.text(
                        "SELECT id FROM artifact_pages WHERE kind = 'page' AND head_version IS NULL AND created_at < :cutoff "
                        "AND NOT EXISTS (SELECT 1 FROM artifacts ia WHERE ia.id = artifact_pages.artifact_id "
                        "AND ia.import_state IS NOT NULL) "
                        "FOR UPDATE SKIP LOCKED"
                    ),
                    {"cutoff": older_than},
                )
                .scalars()
                .all()
            )
            for page_id in pending_pages:
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_pages WHERE id = :page AND kind = 'page' AND head_version IS NULL "
                        "AND NOT EXISTS (SELECT 1 FROM artifact_page_versions WHERE page_id = :page)"
                    ),
                    {"page": page_id},
                )
        return sorted(rows, key=lambda r: r["reserved_at"])

    def prune_stale_snapshots(self) -> int:
        """Delete live-data snapshot rows the head version no longer serves.

        A row is only ever served while its ``queries_hash`` matches the head
        version's; once the head publishes a different query set (or none at
        all, which a refresh can never run against), the row is dead weight
        that keeps its object referenced. Dropping it here, in the reconcile
        pass, covers every way the head can move — refresh-time pruning alone
        misses a head that removed its last query.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM artifact_data_snapshots s USING artifacts p "
                    "LEFT JOIN artifact_versions v "
                    "  ON v.artifact_id = p.id AND v.number = p.head_version "
                    "WHERE s.artifact_id = p.id "
                    "  AND (v.queries_hash IS NULL OR s.queries_hash IS DISTINCT FROM v.queries_hash)"
                )
            )
        return int(result.rowcount or 0)

    def hidden_import_artifact_ids(self) -> set[str]:
        with self._engine.connect() as conn:
            return set(conn.execute(sa.text("SELECT id FROM artifacts WHERE import_state IS NOT NULL")).scalars().all())

    def ready_asset_keys(self) -> set[str]:
        with self._engine.connect() as conn:
            return {
                str(k)
                for k in conn.execute(sa.text("SELECT object_key FROM artifact_assets WHERE state = 'ready'")).scalars()
            }

    def all_referenced_keys(self) -> set[str]:
        """Every object key a live row still points at — the reconcile pass's
        "keep" set, against which an orphan in the bucket is anything else."""
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_REFERENCED_KEYS_SQL)).scalars()
            return {k for k in rows if k}

    def card_inputs(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id, p.title, v.summary AS head_summary, COALESCE(u.name, u.email) AS owner_name "
                    "FROM artifacts p "
                    "LEFT JOIN artifact_versions v ON v.artifact_id = p.id AND v.number = p.head_version "
                    "LEFT JOIN users u ON u.id = p.owner_user_id WHERE p.import_state IS NULL"
                )
            ).mappings()
            return [dict(r) for r in rows]

    def data_generations(self) -> dict[str, int]:
        """``{artifact id: latest committed live-data generation}`` for every
        existing artifact (0 when never refreshed) -- what the reconcile pass
        needs to tell a superseded snapshot object from one a refresh is
        still writing (:func:`src.artifacts.gc.data_key_sweepable`)."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id, COALESCE(MAX(d.generation), 0) FROM artifacts p "
                    "LEFT JOIN artifact_data_snapshots d ON d.artifact_id = p.id GROUP BY p.id"
                )
            ).all()
        return {str(pid): int(gen) for pid, gen in rows}

    def usage(self) -> dict[str, Any]:
        """Per-owner and instance-wide artifact/version/byte totals."""
        with self._engine.connect() as conn:
            owners = (
                conn.execute(
                    sa.text(
                        """
                        WITH stored_versions AS (
                            SELECT artifact_id, html_bytes, source_bytes + workbook_bytes AS source_bytes
                              FROM artifact_versions
                            UNION ALL
                            SELECT p.artifact_id, v.html_bytes, v.source_bytes
                              FROM artifact_pages p
                              JOIN artifact_page_versions v ON v.page_id = p.id
                             WHERE v.state = 'live' AND p.kind = 'page'
                        )
                        SELECT p.owner_user_id,
                               COUNT(DISTINCT p.id) AS artifacts,
                               COUNT(v.artifact_id) AS versions,
                               COALESCE(SUM(v.html_bytes + v.source_bytes), 0) AS bytes
                          FROM artifacts p
                          LEFT JOIN stored_versions v ON v.artifact_id = p.id
                         GROUP BY p.owner_user_id
                         ORDER BY p.owner_user_id
                        """
                    )
                )
                .mappings()
                .all()
            )
        return {
            "owners": [
                {
                    "owner_user_id": o["owner_user_id"],
                    "artifacts": int(o["artifacts"]),
                    "versions": int(o["versions"]),
                    "bytes": int(o["bytes"]),
                }
                for o in owners
            ],
            "instance": {
                "artifacts": sum(int(owner["artifacts"]) for owner in owners),
                "versions": sum(int(owner["versions"]) for owner in owners),
                "bytes": sum(int(owner["bytes"]) for owner in owners),
            },
        }

    # -- above-read grants ---------------------------------------------
    def grants_for(self, artifact_id: str, *, conn: Connection | None = None) -> list[dict[str, Any]]:
        """Every above-read group level. ``conn`` reads inside the caller's
        transaction, so a sharing write sees its own uncommitted levels."""
        statement = sa.text("SELECT * FROM artifact_grants WHERE artifact_id = :pid ORDER BY group_id")
        if conn is not None:
            return [dict(r) for r in conn.execute(statement, {"pid": artifact_id}).mappings().all()]
        with self._engine.connect() as own:
            rows = own.execute(statement, {"pid": artifact_id}).mappings().all()
        return [dict(r) for r in rows]

    def set_grant(
        self,
        artifact_id: str,
        group_id: str,
        level: str,
        *,
        assigned_by: str | None = None,
        conn: Connection | None = None,
    ) -> None:
        """Upsert one above-read level.

        This writes ``artifact_grants`` only. The matching plain-read
        ``resource_grants`` row that makes the artifact visible at all is
        the access layer's job, so that ``/admin/access`` stays the single
        place a read grant is created and revoked. ``conn`` writes in the
        caller's transaction (the sharing PUT, spec §1 Atomicity).
        """
        statement = sa.text(
            """
            INSERT INTO artifact_grants (artifact_id, group_id, level, assigned_by)
            VALUES (:pid, :gid, :level, :by)
            ON CONFLICT (artifact_id, group_id)
            DO UPDATE SET level = EXCLUDED.level, assigned_by = EXCLUDED.assigned_by,
                          assigned_at = current_timestamp
            """
        )
        params = {"pid": artifact_id, "gid": group_id, "level": level, "by": assigned_by}
        if conn is not None:
            conn.execute(statement, params)
            return
        with self._engine.begin() as own:
            own.execute(statement, params)

    def remove_grant(self, artifact_id: str, group_id: str, *, conn: Connection | None = None) -> None:
        statement = sa.text("DELETE FROM artifact_grants WHERE artifact_id = :pid AND group_id = :gid")
        params = {"pid": artifact_id, "gid": group_id}
        if conn is not None:
            conn.execute(statement, params)
            return
        with self._engine.begin() as own:
            own.execute(statement, params)

    def has_read_grant(self, artifact_id: str, group_ids: list[str], *, include_everyone: bool) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM resource_grants WHERE resource_type = 'artifact' AND resource_id = :pid "
                    f"AND {_resource_grant_reach('', include_everyone)} LIMIT 1"
                ),
                {"pid": artifact_id, "groups": list(group_ids)},
            ).first()
        return row is not None

    def granted_ids_for_groups(self, group_ids: list[str], include_everyone: bool) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT resource_id FROM resource_grants WHERE resource_type = 'artifact' "
                    f"AND {_resource_grant_reach('', include_everyone)}"
                ),
                {"groups": list(group_ids)},
            )
            return [r[0] for r in rows]

    def grant_facts_in(self, conn: Connection, artifact_id: str, user_id: str) -> dict[str, Any]:
        row = conn.execute(
            sa.text(
                "WITH member AS (SELECT group_id FROM user_group_members WHERE user_id = :uid) "
                "SELECT ARRAY(SELECT g.level FROM artifact_grants g JOIN member m ON m.group_id = g.group_id "
                f"WHERE g.artifact_id = :pid AND {_ends.group_live('g.artifact_id', 'g.group_id')}) AS group_levels, "
                "EXISTS (SELECT 1 FROM resource_grants r WHERE r.resource_type = 'artifact' AND r.resource_id = :pid "
                "AND r.group_id IN (SELECT group_id FROM member) AND r.scope IS DISTINCT FROM 'everyone' "
                f"AND {_ends.group_live('r.resource_id', 'r.group_id')}) AS read_by_group, "
                "EXISTS (SELECT 1 FROM resource_grants r WHERE r.resource_type = 'artifact' AND r.resource_id = :pid "
                f"AND r.scope = 'everyone' AND {_ends.everyone_live('r.resource_id')}) AS read_by_everyone, "
                "(SELECT level FROM artifact_user_grants WHERE artifact_id = :pid AND user_id = :uid "
                f"AND {_ends.user_live('artifact_user_grants.artifact_id', 'artifact_user_grants.user_id')}) AS user_level, "
                "(SELECT jsonb_build_object('email', u.email, 'kind', u.kind) FROM users u WHERE u.id = :uid) "
                "AS user_row"
            ),
            {"pid": artifact_id, "uid": user_id},
        ).one()
        user_row = row.user_row
        if isinstance(user_row, str):
            user_row = json.loads(user_row)
        return {
            "group_level": max(list(row.group_levels or []), key=lambda lv: _LEVEL_RANK.get(lv, 0), default=None),
            "read_by_group": bool(row.read_by_group),
            "read_by_everyone": bool(row.read_by_everyone),
            "user_level": row.user_level,
            "user_row": user_row,
        }

    def level_for_groups(self, artifact_id: str, group_ids: list[str]) -> str | None:
        """The STRONGEST level these groups give, or ``None``.

        Strongest, not first: a user in two groups must get the union of what
        they were granted, and picking an arbitrary row would make the answer
        depend on row order.
        """
        if not group_ids:
            return None
        with self._engine.connect() as conn:
            levels = conn.execute(
                sa.text(
                    "SELECT level FROM artifact_grants WHERE artifact_id = :pid AND group_id = ANY(:groups) "
                    f"AND {_ends.group_live('artifact_grants.artifact_id', 'artifact_grants.group_id')}"
                ),
                {"pid": artifact_id, "groups": list(group_ids)},
            ).scalars()
            best = max((lv for lv in levels), key=lambda lv: _LEVEL_RANK.get(lv, 0), default=None)
        return best

    # -- direct, per-user grants (migration 0167, spec §1 Data) --------
    def user_grants_for(self, artifact_id: str) -> list[dict[str, Any]]:
        """Every direct grant on this artifact, joined to ``users`` for
        ``email``/``name`` — what the Share dialog's people list shows."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT g.user_id, u.email, u.name, g.level, g.assigned_by, g.assigned_at, g.seen_at, "
                        "e.ends_at, COALESCE(e.ends_at <= clock_timestamp(), FALSE) AS ended "
                        "FROM artifact_user_grants g JOIN users u ON u.id = g.user_id "
                        "LEFT JOIN artifact_access_ends e ON e.artifact_id = g.artifact_id "
                        "AND e.target_kind = 'user' AND e.target_id = g.user_id "
                        "WHERE g.artifact_id = :pid ORDER BY g.assigned_at"
                    ),
                    {"pid": artifact_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def user_level(self, artifact_id: str, user_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT level FROM artifact_user_grants WHERE artifact_id = :pid AND user_id = :uid "
                    f"AND {_ends.user_live('artifact_user_grants.artifact_id', 'artifact_user_grants.user_id')}"
                ),
                {"pid": artifact_id, "uid": user_id},
            ).scalar()

    def share_user_ids(self, artifact_id: str) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text("SELECT user_id FROM artifact_user_grants WHERE artifact_id = :pid"),
                    {"pid": artifact_id},
                ).scalars()
            )

    def has_any_share(self, artifact_id: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM resource_grants "
                        "WHERE resource_type = 'artifact' AND resource_id = :pid) "
                        "OR EXISTS (SELECT 1 FROM artifact_grants WHERE artifact_id = :pid) "
                        "OR EXISTS (SELECT 1 FROM artifact_user_grants WHERE artifact_id = :pid)"
                    ),
                    {"pid": artifact_id},
                ).scalar()
            )

    def find_chat_pin(self, owner_user_id: str, query_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_PUB_COLS} FROM artifacts WHERE owner_user_id = :owner AND status <> 'trashed' AND import_state IS NULL "
                        "AND created_by_context->>'source' = 'chat_pin' AND created_by_context->>'query_key' = :key "
                        "ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"owner": owner_user_id, "key": query_key},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def count_for_owner(self, owner_user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM artifacts WHERE owner_user_id = :owner"),
                    {"owner": owner_user_id},
                ).scalar_one()
            )

    _HANDOVER_SELECT = (
        "SELECT a.id, a.title, a.status, a.data_mode, a.data_identity_user_id, a.expiry_reminder_agent_id, "
        "a.created_by_context, a.owner_user_id, h.author_user_id AS head_author_user_id, "
        "EXISTS (SELECT 1 FROM workflows w WHERE w.artifact_id = a.id) AS is_workflow, "
        "EXISTS (SELECT 1 FROM artifact_agent_content_grants g WHERE g.artifact_id = a.id "
        "AND g.granted_by = a.owner_user_id) AS has_agent_content_grants "
        "FROM artifacts a LEFT JOIN artifact_versions h ON h.artifact_id = a.id AND h.number = a.head_version "
    )

    @staticmethod
    def _handover_row(mapping: Any) -> dict[str, Any]:
        row = dict(mapping)
        ctx = row.get("created_by_context")
        if isinstance(ctx, str):
            row["created_by_context"] = json.loads(ctx)
        return row

    def owned_artifact_rows(self, owner_user_id: str, *, after: str | None, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        self._HANDOVER_SELECT
                        + "WHERE a.owner_user_id = :owner AND a.status <> 'trashed' AND a.import_state IS NULL "
                        "AND (CAST(:after AS varchar) IS NULL OR a.id > :after) ORDER BY a.id LIMIT :limit"
                    ),
                    {"owner": owner_user_id, "after": after, "limit": max(1, min(int(limit), 1000))},
                )
                .mappings()
                .all()
            )
        return [self._handover_row(r) for r in rows]

    def handover_rows(self, artifact_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not artifact_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(self._HANDOVER_SELECT + "WHERE a.id = ANY(:ids) AND a.import_state IS NULL"),
                    {"ids": list(artifact_ids)},
                )
                .mappings()
                .all()
            )
        return {r["id"]: self._handover_row(r) for r in rows}

    def count_owned_live(self, owner_user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM artifacts WHERE owner_user_id = :owner AND status <> 'trashed' "
                        "AND import_state IS NULL"
                    ),
                    {"owner": owner_user_id},
                ).scalar_one()
            )

    def inactive_owner_summary(self, *, after: tuple[datetime | None, str] | None, limit: int) -> list[dict[str, Any]]:
        key = "COALESCE(u.deactivated_at, TIMESTAMPTZ 'epoch')"
        cursor = ""
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 1000))}
        if after is not None:
            when, owner_id = after
            cursor = f"WHERE ({key} < :after_ts OR ({key} = :after_ts AND u.id > :after_id))"
            params["after_ts"] = when or datetime(1970, 1, 1, tzinfo=UTC)
            params["after_id"] = owner_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT u.id, u.email, u.name, u.deactivated_at, c.artifact_count FROM users u JOIN ("
                        "SELECT owner_user_id, COUNT(*) AS artifact_count FROM artifacts "
                        "WHERE status <> 'trashed' AND import_state IS NULL GROUP BY owner_user_id"
                        ") c ON c.owner_user_id = u.id AND u.active = false "
                        f"{cursor} ORDER BY {key} DESC, u.id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def inactive_owner_totals(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT COUNT(DISTINCT a.owner_user_id) AS owners, COUNT(*) AS artifacts FROM artifacts a "
                        "JOIN users u ON u.id = a.owner_user_id AND u.active = false "
                        "WHERE a.status <> 'trashed' AND a.import_state IS NULL"
                    )
                )
                .mappings()
                .one()
            )
        return {"owners": int(row["owners"]), "artifacts": int(row["artifacts"])}

    def count_chat_pins(self, owner_user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM artifacts WHERE owner_user_id = :owner AND status <> 'trashed' "
                        "AND created_by_context->>'source' = 'chat_pin'"
                    ),
                    {"owner": owner_user_id},
                ).scalar_one()
            )

    def mark_user_grant_seen(self, artifact_id: str, user_id: str) -> bool:
        """Clear the "New" badge on this user's direct grant, the first
        time they open the artifact (fix round 1, CRITICAL 1).

        Independent of ``readership_enabled`` — ``seen_at`` is not a
        readership metric, so a reader route calls this unconditionally,
        the same way ``artifact_reads`` recording is unconditional at the
        call site even though the repository below it may no-op. A no-op
        (returns ``False``) when the grant does not exist or was already
        seen; the caller (``app/api/artifacts_reader.py::_record_read``) is
        best-effort and never surfaces this either way.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE artifact_user_grants SET seen_at = current_timestamp "
                    "WHERE artifact_id = :pid AND user_id = :uid AND seen_at IS NULL RETURNING 1"
                ),
                {"pid": artifact_id, "uid": user_id},
            )
            return result.first() is not None

    def remove_user_grant(self, conn: Connection, artifact_id: str, user_id: str) -> bool:
        """Drop one person's direct grant, in the caller's transaction.

        Ownership transfer uses it: the new owner's grant is superseded by
        ownership and must not outlive a later transfer away from them."""
        data_approvals.lapse_in(conn, artifact_id, data_approvals.ACCESS_REMOVED, user_ids=[user_id])
        return (
            conn.execute(
                sa.text("DELETE FROM artifact_user_grants WHERE artifact_id = :pid AND user_id = :uid RETURNING 1"),
                {"pid": artifact_id, "uid": user_id},
            ).first()
            is not None
        )

    def upsert_user_grant_in(
        self, conn: Connection, artifact_id: str, user_id: str, level: str, *, actor_id: str
    ) -> bool:
        return (
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) "
                    "VALUES (:pid, :uid, :level, :by, current_timestamp) "
                    "ON CONFLICT (artifact_id, user_id) DO UPDATE SET level = EXCLUDED.level, "
                    "assigned_by = EXCLUDED.assigned_by, assigned_at = current_timestamp "
                    "WHERE artifact_user_grants.level <> EXCLUDED.level RETURNING 1"
                ),
                {"pid": artifact_id, "uid": user_id, "level": level, "by": actor_id},
            ).first()
            is not None
        )

    def replace_user_grants(
        self, conn: Connection, artifact_id: str, grants: dict[str, str], *, actor_id: str
    ) -> GrantDiff:
        """Write the desired end state ``{user_id: level}`` and report the diff.

        Runs in the CALLER's transaction (``conn``), never its own — the
        sharing PUT writes group grants, direct grants and the
        ``share_generation`` bump together (spec §1 API, Atomicity). Only the
        rows that actually change are written, so ``assigned_at`` (the "New"
        badge clock) is untouched for a user whose level did not move.
        """
        current = {
            r["user_id"]: r["level"]
            for r in conn.execute(
                sa.text("SELECT user_id, level FROM artifact_user_grants WHERE artifact_id = :pid"),
                {"pid": artifact_id},
            )
            .mappings()
            .all()
        }
        added: list[tuple[str, str]] = []
        raised: list[tuple[str, str]] = []
        lowered: list[tuple[str, str]] = []
        removed: list[tuple[str, str]] = []

        for user_id, level in grants.items():
            before = current.get(user_id)
            if before is None:
                added.append((user_id, level))
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) "
                        "VALUES (:pid, :uid, :level, :by, current_timestamp)"
                    ),
                    {"pid": artifact_id, "uid": user_id, "level": level, "by": actor_id},
                )
            elif before != level:
                rank_before = _USER_LEVEL_RANK.get(before, 0)
                rank_after = _USER_LEVEL_RANK.get(level, 0)
                (raised if rank_after > rank_before else lowered).append((user_id, level))
                conn.execute(
                    sa.text(
                        "UPDATE artifact_user_grants SET level = :level, assigned_by = :by, "
                        "assigned_at = current_timestamp WHERE artifact_id = :pid AND user_id = :uid"
                    ),
                    {"pid": artifact_id, "uid": user_id, "level": level, "by": actor_id},
                )

        for user_id, level in current.items():
            if user_id not in grants:
                removed.append((user_id, level))
                conn.execute(
                    sa.text("DELETE FROM artifact_user_grants WHERE artifact_id = :pid AND user_id = :uid"),
                    {"pid": artifact_id, "uid": user_id},
                )

        if removed:
            data_approvals.lapse_in(
                conn, artifact_id, data_approvals.ACCESS_REMOVED, user_ids=[user_id for user_id, _level in removed]
            )
        return GrantDiff(added=added, raised=raised, lowered=lowered, removed=removed)

    # -- quota counters ------------------------------------------------
    def bump_counter(self, conn: Connection, scope: str, key: str, bucket: str, amount: int = 1) -> int:
        """Increment and read one counter atomically, in the caller's
        transaction — so a quota check and the write it guards commit or roll
        back together."""
        return int(
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_counters (scope, key, bucket, value) VALUES (:s, :k, :b, :n) "
                    "ON CONFLICT (scope, key, bucket) DO UPDATE SET value = artifact_counters.value + :n "
                    "RETURNING value"
                ),
                {"s": scope, "k": key, "b": bucket, "n": amount},
            ).scalar_one()
        )

    def read_counter(self, scope: str, key: str, bucket: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT value FROM artifact_counters WHERE scope = :s AND key = :k AND bucket = :b"),
                {"s": scope, "k": key, "b": bucket},
            ).scalar()
        return int(value or 0)

    def delete_expired_counters(self, *, hour_before: str, day_before: str) -> int:
        """Delete the counter rows whose time bucket has closed for good:
        an hour bucket (``YYYY-MM-DDTHH``) older than ``hour_before``, a day
        bucket (``YYYY-MM-DD``) older than ``day_before`` — both compared in
        the bucket's own fixed-width, lexicographically ordered format. A
        bucket of any other shape is left alone: this pass knows only the two
        formats the quota writers use. Returns the number deleted."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM artifact_counters WHERE "
                    "(bucket ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}$' AND bucket < :h) "
                    "OR (bucket ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' AND bucket < :d)"
                ),
                {"h": hour_before, "d": day_before},
            )
        return int(result.rowcount or 0)

    # -- blob-deletion outbox ------------------------------------------
    def enqueue_blob_deletions(self, conn: Connection, artifact_id: str | None, keys: list[str]) -> None:
        """Queue object keys for deletion in the caller's transaction.

        Enqueuing in the SAME transaction that removes the metadata is the
        whole point: a crash in between can only orphan a blob (which the
        reconcile pass finds), never leave a live row pointing at a blob that
        is already gone.
        """
        rows = [{"id": f"pbd_{uuid4().hex[:16]}", "key": key, "pid": artifact_id} for key in keys if key]
        if not rows:
            return
        conn.execute(
            sa.text("INSERT INTO artifact_blob_deletions (id, object_key, artifact_id) VALUES (:id, :key, :pid)"),
            rows,
        )

    def pending_blob_deletions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_blob_deletions WHERE done_at IS NULL "
                        "ORDER BY requested_at, id LIMIT :limit"
                    ),
                    {"limit": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def mark_blob_deletion(self, deletion_id: str, *, done: bool, error: str | None) -> None:
        """Record one attempt. ``attempts`` moves either way — a row that keeps
        failing is visible as a rising count, not as an unchanged row."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_blob_deletions "
                    "SET attempts = attempts + 1, last_error = :err, "
                    "    done_at = CASE WHEN :done THEN current_timestamp ELSE done_at END "
                    "WHERE id = :id"
                ),
                {"err": error, "done": done, "id": deletion_id},
            )

    # -- expiry-reminder outbox (migration 0168) ------------------------
    def insert_expiry_notice(self, conn: Connection, artifact_id: str, revision: int, phase: str) -> bool:
        """Claim one (artifact, revision, phase) reminder; ``False`` on
        conflict — the idempotency gate a reminder pass inserts through
        before it sends anything, so a worker that races itself (or reruns
        after a crash) sends the same reminder at most once."""
        result = conn.execute(
            sa.text(
                "INSERT INTO artifact_expiry_notices (id, artifact_id, expiry_revision, phase) "
                "VALUES (:id, :pid, :rev, :phase) "
                "ON CONFLICT (artifact_id, expiry_revision, phase) DO NOTHING"
            ),
            {"id": f"aen_{uuid4().hex[:16]}", "pid": artifact_id, "rev": revision, "phase": phase},
        )
        return bool(result.rowcount)

    def pending_expiry_notices(self, limit: int = 100) -> list[dict[str, Any]]:
        """Notices written by the scan but not yet taken for delivery
        (``delivered_at`` NULL), oldest first. Delivery is at-most-once: a
        notice leaves this list the moment :meth:`claim_expiry_notice` takes
        it, so a failed send is recorded in ``last_error``, never retried."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_expiry_notices WHERE delivered_at IS NULL "
                        "ORDER BY created_at, id LIMIT :limit"
                    ),
                    {"limit": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def claim_expiry_notice(self, notice_id: str) -> bool:
        """Take one pending notice for delivery: stamps ``delivered_at``
        BEFORE anything is sent. ``False`` when another run already took it —
        the gate that keeps two overlapping ticks from sending the same
        reminder twice (at-most-once: a crash after the claim loses it)."""
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE artifact_expiry_notices SET delivered_at = current_timestamp "
                    "WHERE id = :id AND delivered_at IS NULL RETURNING id"
                ),
                {"id": notice_id},
            ).first()
        return row is not None

    def mark_expiry_notice(self, conn: Connection, notice_id: str, *, delivered: bool, error: str | None) -> None:
        """Record the outcome of the one delivery attempt. ``last_error`` is
        cleared on success and holds the failed channels otherwise. The claim
        already stamped ``delivered_at``; ``delivered=True`` only refreshes it
        to the completion time, and ``delivered=False`` leaves it as is — it
        never returns a notice to :meth:`pending_expiry_notices`
        (at-most-once)."""
        # A queued ``expiry`` webhook delivery can finally fail BEFORE this
        # records the tick's outcome (``append_expiry_notice_failure``); the
        # only thing that can have written ``last_error`` by then is that, so
        # it is kept rather than overwritten.
        conn.execute(
            sa.text(
                "UPDATE artifact_expiry_notices "
                "SET last_error = CASE "
                "      WHEN last_error = 'failed: webhook' AND CAST(:err AS TEXT) IS NULL THEN last_error "
                "      WHEN last_error = 'failed: webhook' AND CAST(:err AS TEXT) LIKE 'failed: %' "
                "        THEN CAST(:err AS TEXT) || ',webhook' "
                "      ELSE CAST(:err AS TEXT) END, "
                "    delivered_at = CASE WHEN :delivered THEN current_timestamp ELSE delivered_at END "
                "WHERE id = :id"
            ),
            {"err": error, "delivered": delivered, "id": notice_id},
        )

    def append_expiry_notice_failure(self, notice_id: str, channel: str) -> None:
        """Add ``channel`` to a notice's ``failed: a,b`` list, once — for a
        channel whose outcome is only known after the tick (a queued webhook
        delivery that finally failed). A ``stale`` notice sent nothing and is
        left alone."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_expiry_notices SET last_error = CASE "
                    "  WHEN last_error IS NULL OR last_error = '' THEN 'failed: ' || CAST(:ch AS TEXT) "
                    "  WHEN last_error LIKE 'failed: %' "
                    "   AND (',' || substr(last_error, 9) || ',') NOT LIKE ('%,' || CAST(:ch AS TEXT) || ',%') "
                    "    THEN last_error || ',' || CAST(:ch AS TEXT) "
                    "  ELSE last_error END "
                    "WHERE id = :id"
                ),
                {"ch": channel, "id": notice_id},
            )

    def expiry_reminder_candidates(self, *, horizon: datetime, enforced: bool) -> list[dict[str, Any]]:
        """Final artifacts with an ``expires_at`` at or before ``horizon``
        whose CURRENT revision has not yet claimed its ``expired`` notice —
        what the reminder scan considers. An artifact fully reminded for its
        revision drops out, and so — unless the instance ``enforced`` its
        default — does one whose reminder is off (``0``), so the scan stays
        bounded by what can still send. The effective lead time itself is
        resolved by the caller."""
        off = "" if enforced else "AND (a.expiry_reminder_days IS NULL OR a.expiry_reminder_days > 0) "
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT a.id, a.expires_at, a.expiry_revision, a.expiry_reminder_days FROM artifacts a "
                        "WHERE a.status = 'final' AND a.import_state IS NULL AND a.expires_at IS NOT NULL AND a.expires_at <= :horizon "
                        f"{off}"
                        "AND NOT EXISTS (SELECT 1 FROM artifact_expiry_notices n WHERE n.artifact_id = a.id "
                        "AND n.expiry_revision = a.expiry_revision AND n.phase = 'expired') "
                        "ORDER BY a.expires_at, a.id"
                    ),
                    {"horizon": horizon},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def expiry_reminder_recipients(self, artifact_id: str, *, include_editors: bool) -> list[dict[str, Any]]:
        """Who an expiry reminder goes to, resolved NOW: the owner, plus —
        when ``include_editors`` — every user holding ``manage`` directly
        or through a group. Active users only, each once, owner first."""
        editors = (
            "UNION SELECT g.user_id, 1 FROM artifact_user_grants g "
            f"WHERE g.artifact_id = :pid AND g.level = 'manage' AND {_ends.user_live('g.artifact_id', 'g.user_id')} "
            "UNION SELECT m.user_id, 1 FROM artifact_grants ag "
            "JOIN user_group_members m ON m.group_id = ag.group_id "
            f"WHERE ag.artifact_id = :pid AND ag.level = 'manage' AND {_ends.group_live('ag.artifact_id', 'ag.group_id')} "
            if include_editors
            else ""
        )
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT u.id, u.email, u.name, MIN(r.rank) AS rank FROM ("
                        "SELECT owner_user_id AS user_id, 0 AS rank FROM artifacts WHERE id = :pid "
                        f"{editors}"
                        ") r JOIN users u ON u.id = r.user_id WHERE u.active IS NOT FALSE "
                        "GROUP BY u.id, u.email, u.name ORDER BY MIN(r.rank), u.id"
                    ),
                    {"pid": artifact_id},
                )
                .mappings()
                .all()
            )
        return [{"id": r["id"], "email": r["email"], "name": r["name"]} for r in rows]

    # -- usage-telemetry outbox (migration 0168) -------------------------
    def append_usage_event(
        self,
        conn: Connection | None,
        *,
        event_name: str,
        artifact_id: str | None,
        data_mode: str | None,
        occurred_at: datetime,
        attributes: dict[str, Any] | None,
        record_only: bool = False,
    ) -> str:
        """Queue one usage-telemetry event; returns its id.

        ``conn`` writes in the caller's transaction when the event is
        recorded alongside another write (e.g. the read that produced it);
        otherwise this opens its own — the request path must never block on
        the telemetry sink, only on this one durable insert.

        ``record_only`` stores the event already marked sent: it feeds the
        daily summary while the live event stream is turned off, and is
        never delivered on its own.
        """
        event_id = f"aue_{uuid4().hex[:16]}"
        statement = sa.text(
            "INSERT INTO artifact_usage_events "
            "(id, event_name, artifact_id, data_mode, occurred_at, attributes, sent_at) "
            "VALUES (:id, :name, :pid, :mode, :occurred, CAST(:attrs AS jsonb), "
            "CASE WHEN :record_only THEN current_timestamp END)"
        )
        params = {
            "record_only": bool(record_only),
            "id": event_id,
            "name": event_name,
            "pid": artifact_id,
            "mode": data_mode,
            "occurred": occurred_at,
            "attrs": _json(attributes),
        }
        if conn is not None:
            conn.execute(statement, params)
        else:
            with self._engine.begin() as own:
                own.execute(statement, params)
        return event_id

    def append_usage_event_once(
        self,
        *,
        event_name: str,
        artifact_id: str,
        data_mode: str | None,
        occurred_at: datetime,
        attributes: dict[str, Any],
    ) -> str | None:
        """Queue an event unless one with the same ``event_name``,
        ``artifact_id`` and ``agnes.event.id`` is already in the outbox;
        returns the new id, or ``None`` when it was already there.

        The daily summary's event id is deterministic per (artifact, day), so
        this is what makes a re-run of the daily job for the same day a
        no-op. The check and the insert run under a transaction-scoped
        advisory lock on that id, so two overlapping runs cannot both insert.
        """
        dedupe_id = str(attributes.get("agnes.event.id") or "")
        if not dedupe_id:
            raise ValueError("append_usage_event_once needs an agnes.event.id")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                {"k": f"artifact_usage_event_once:{dedupe_id}"},
            )
            exists = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_usage_events WHERE artifact_id = :pid AND event_name = :name "
                    "AND attributes->>'agnes.event.id' = :eid LIMIT 1"
                ),
                {"pid": artifact_id, "name": event_name, "eid": dedupe_id},
            ).first()
            if exists is not None:
                return None
            return self.append_usage_event(
                conn,
                event_name=event_name,
                artifact_id=artifact_id,
                data_mode=data_mode,
                occurred_at=occurred_at,
                attributes=attributes,
            )

    def due_usage_events(self, *, limit: int = 200, now: datetime) -> list[dict[str, Any]]:
        """Unsent events whose retry backoff (if any) has elapsed, oldest
        ``occurred_at`` first."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_usage_events "
                        "WHERE sent_at IS NULL AND (next_attempt_at IS NULL OR next_attempt_at <= :now) "
                        "ORDER BY occurred_at, id LIMIT :limit"
                    ),
                    {"now": now, "limit": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [_json_row(r) for r in rows]

    def claim_usage_events(self, *, limit: int, now: datetime, lease_s: int) -> list[dict[str, Any]]:
        """Claim up to ``limit`` due events for one delivery attempt, oldest
        first: in ONE statement the rows are locked (``SKIP LOCKED``) and
        their ``next_attempt_at`` pushed ``lease_s`` ahead, so a concurrent
        flush neither waits on nor re-sends them. The caller then marks them
        sent, deferred or dropped; a claim whose worker died becomes due
        again when the lease lapses."""
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE artifact_usage_events SET next_attempt_at = :lease "
                        "WHERE id IN (SELECT id FROM artifact_usage_events "
                        "WHERE sent_at IS NULL AND (next_attempt_at IS NULL OR next_attempt_at <= :now) "
                        "ORDER BY occurred_at, id LIMIT :limit FOR UPDATE SKIP LOCKED) "
                        "RETURNING *"
                    ),
                    {"now": now, "lease": now + timedelta(seconds=int(lease_s)), "limit": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return sorted((_json_row(r) for r in rows), key=lambda r: (r["occurred_at"], r["id"]))

    def has_due_usage_events(self, *, now: datetime) -> bool:
        """Whether any unsent event is due for delivery at ``now`` — the
        same predicate :meth:`claim_usage_events` claims by, without claiming."""
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_usage_events "
                    "WHERE sent_at IS NULL AND (next_attempt_at IS NULL OR next_attempt_at <= :now) LIMIT 1"
                ),
                {"now": now},
            ).first()
        return row is not None

    def mark_usage_events_sent(self, ids: Collection[str]) -> None:
        ids = list(ids)
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_usage_events SET sent_at = current_timestamp WHERE id = ANY(:ids)"),
                {"ids": ids},
            )

    def defer_usage_events(self, ids: Collection[str], *, error: str, next_at: datetime) -> None:
        """Bump the retry counter and push the next attempt out, for every
        id in ``ids`` — one failed delivery batch, recorded together."""
        ids = list(ids)
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_usage_events "
                    "SET attempts = attempts + 1, last_error = :err, next_attempt_at = :next "
                    "WHERE id = ANY(:ids)"
                ),
                {"err": error, "next": next_at, "ids": ids},
            )

    def drop_usage_events(self, ids: Collection[str], *, error: str) -> None:
        """Give up on events whose retry window ran out: ``sent_at`` is set
        so they leave the queue (and are pruned with the rest), and
        ``last_error`` records that they were never delivered."""
        ids = list(ids)
        if not ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_usage_events "
                    "SET sent_at = current_timestamp, attempts = attempts + 1, last_error = :err "
                    "WHERE id = ANY(:ids)"
                ),
                {"err": error, "ids": ids},
            )

    def prune_usage_events(self, *, before: datetime) -> int:
        """Delete every event that occurred before ``before``, sent or not.
        An unsent event that old is past the flush's retry window and would
        be dropped rather than delivered anyway, and keeping it would let a
        paused flush grow the outbox without bound."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM artifact_usage_events WHERE occurred_at < :before"),
                {"before": before},
            )
        return int(result.rowcount or 0)

    def append_read_event_deduped(
        self,
        *,
        reader_key: str,
        window_s: int,
        event_name: str,
        artifact_id: str,
        data_mode: str | None,
        occurred_at: datetime,
        attributes: dict[str, Any] | Callable[[], dict[str, Any]] | None,
        record_only: bool = False,
    ) -> str | None:
        """Queue one read event unless the same reader of the same artifact
        already has one within ``window_s`` under the same ``data_mode``;
        returns the new id or ``None``. The mode is part of the key because
        the daily rollup counts reads per event-time mode: a mode change
        inside the window must not swallow the first open under the new one.

        ``attributes`` may be a zero-argument callable: it is called only
        once the window check passed, so a duplicate read (the common case
        on the reader's hot path) never pays for building them (e.g. an
        identity lookup).

        The reader key is stored in the internal ``_reader`` attribute (the
        flush strips every ``_``-prefixed key before sending). Serialised per
        ``(artifact, reader)`` by a transaction-scoped advisory lock, the same
        way ``artifact_reads`` dedupes, so two concurrent opens cannot both
        pass the window check.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "SELECT pg_advisory_xact_lock(hashtext('usage-read:' || CAST(:pid AS TEXT) || ':' || :rk "
                    "|| ':' || COALESCE(CAST(:mode AS TEXT), '')))"
                ),
                {"pid": artifact_id, "rk": reader_key, "mode": data_mode},
            )
            seen = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_usage_events WHERE artifact_id = :pid AND event_name = :name "
                    "AND attributes->>'_reader' = :rk AND data_mode IS NOT DISTINCT FROM CAST(:mode AS TEXT) "
                    "AND occurred_at > :since LIMIT 1"
                ),
                {
                    "mode": data_mode,
                    "pid": artifact_id,
                    "name": event_name,
                    "rk": reader_key,
                    "since": occurred_at - timedelta(seconds=int(window_s)),
                },
            ).first()
            if seen is not None:
                return None
            resolved = attributes() if callable(attributes) else attributes
            attrs = {**(resolved or {}), "_reader": reader_key}
            return self.append_usage_event(
                conn,
                event_name=event_name,
                artifact_id=artifact_id,
                data_mode=data_mode,
                occurred_at=occurred_at,
                attributes=attrs,
                record_only=record_only,
            )

    def usage_counts_for_day(self, day: Any) -> list[dict[str, Any]]:
        """The daily usage-telemetry rollup for one UTC calendar day: one row
        per (artifact, event-time ``data_mode``) with any activity that day.

        The day is an explicit ``[00:00Z, next 00:00Z)`` range, never
        ``occurred_at::date`` — that cast follows the SESSION time zone, so
        a connection outside UTC would count the wrong day.

        Everything is counted from the outbox, grouped by the ``data_mode``
        each event was recorded under — never the artifact's CURRENT mode, so
        a mode change after the fact neither moves nor drops activity that
        already happened. ``_user`` is the internal reader id a signed-in
        read carries; ``agnes.read.kind`` splits the rest into ``anonymous``
        and ``agent`` reads. Comments are the ``create``/``reply`` comment
        events and versions the ``publish`` version events — a publication
        still counts after its version row is deleted. ``user_emails`` is
        always returned; the caller decides whether identity may leave the
        instance.
        """
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        params = {
            "start": start,
            "end": start + timedelta(days=1),
            "read": "agnes.artifact.read",
            "refresh": "agnes.artifact.data_refresh",
            "comment": "agnes.artifact.comment",
            "version": "agnes.artifact.version",
            # The summary's own records are not activity: counting them would
            # keep every artifact that was ever active "active" forever.
            "daily": "agnes.artifact.usage.daily",
        }
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        WITH ev AS (
                            SELECT artifact_id,
                                   COALESCE(data_mode, 'none') AS data_mode,
                                   COUNT(*) FILTER (WHERE event_name = :read) AS opens,
                                   COUNT(DISTINCT attributes->>'_user') FILTER (WHERE event_name = :read)
                                       AS unique_users,
                                   COUNT(*) FILTER (
                                       WHERE event_name = :read AND attributes->>'agnes.read.kind' = 'anonymous'
                                   ) AS anonymous_opens,
                                   COUNT(*) FILTER (
                                       WHERE event_name = :read AND attributes->>'agnes.read.kind' = 'agent'
                                   ) AS agent_opens,
                                   COUNT(*) FILTER (WHERE event_name = :refresh) AS data_refreshes,
                                   COUNT(*) FILTER (
                                       WHERE event_name = :comment
                                         AND attributes->>'agnes.comment.action' IN ('create', 'reply')
                                   ) AS comments,
                                   COUNT(*) FILTER (
                                       WHERE event_name = :version AND attributes->>'agnes.version.action' = 'publish'
                                   ) AS versions,
                                   ARRAY_AGG(DISTINCT attributes->>'_user')
                                       FILTER (WHERE event_name = :read AND attributes->>'_user' IS NOT NULL)
                                       AS user_ids
                              FROM artifact_usage_events
                             WHERE occurred_at >= :start AND occurred_at < :end AND artifact_id IS NOT NULL
                               AND event_name <> :daily
                             GROUP BY artifact_id, COALESCE(data_mode, 'none')
                        )
                        SELECT ev.artifact_id, ev.data_mode, a.status,
                               ev.opens, ev.unique_users, ev.anonymous_opens, ev.agent_opens,
                               ev.data_refreshes, ev.comments, ev.versions,
                               ARRAY(SELECT u.email FROM users u WHERE u.id = ANY(ev.user_ids) ORDER BY u.email)
                                   AS user_emails
                          FROM ev
                          LEFT JOIN artifacts a ON a.id = ev.artifact_id
                         ORDER BY ev.artifact_id, ev.data_mode
                        """
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        counts = ("opens", "unique_users", "anonymous_opens", "agent_opens", "data_refreshes", "comments", "versions")
        return [
            {
                "artifact_id": r["artifact_id"],
                "data_mode": r["data_mode"],
                "status": r["status"],
                **{k: int(r[k]) for k in counts},
                "user_emails": [e for e in (r["user_emails"] or []) if e],
            }
            for r in rows
        ]

    def usage_events_backlog(self) -> dict[str, Any]:
        """``{count, oldest_pending_at}`` over unsent
        ``artifact_usage_events`` rows — the numbers behind ``GET
        /api/admin/artifacts/usage-telemetry/status``'s ``backlog`` /
        ``oldest_pending_at``. ``oldest_pending_at`` is ``None`` when the
        outbox is empty."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) AS count, MIN(occurred_at) AS oldest "
                        "FROM artifact_usage_events WHERE sent_at IS NULL"
                    )
                )
                .mappings()
                .one()
            )
        return {"count": int(row["count"] or 0), "oldest_pending_at": row["oldest"]}

    _USAGE_TELEMETRY_STATE_ID = "default"

    def usage_telemetry_state(self) -> dict[str, Any]:
        """The singleton delivery-health row (migration ``0169``). Always
        returns a row: the migration seeds it, so a missing row here means
        the migration has not run rather than "nothing to report" —
        surfaced as a plain default rather than raising, since the status
        endpoint must still answer something."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT last_success_at, last_error, paused, consecutive_exhausted_batches, "
                        "rejected_records FROM artifact_usage_telemetry_state WHERE id = :id"
                    ),
                    {"id": self._USAGE_TELEMETRY_STATE_ID},
                )
                .mappings()
                .first()
            )
        if row is None:
            return {
                "last_success_at": None,
                "last_error": None,
                "paused": False,
                "consecutive_exhausted_batches": 0,
                "rejected_records": 0,
            }
        return dict(row)

    def set_usage_telemetry_state(
        self,
        *,
        last_success_at: datetime | None = None,
        last_error: str | None = None,
        paused: bool | None = None,
        consecutive_exhausted_batches: int | None = None,
        clear_error: bool = False,
    ) -> dict[str, Any]:
        """Partially update the singleton row — only the keyword args
        actually passed change; the rest keep their current value. A
        successful send (test or flush) passes ``last_success_at`` and
        ``clear_error=True`` together, which is what makes a passing test
        the one thing (besides a config save, Task 5) that resumes a
        paused flush."""
        # column -> bind value; an upsert (not a bare UPDATE) so a missing
        # singleton row is recreated rather than the write silently dropped.
        values: dict[str, Any] = {}
        if last_success_at is not None:
            values["last_success_at"] = last_success_at
        if clear_error:
            values["last_error"] = None
        elif last_error is not None:
            values["last_error"] = last_error
        if paused is not None:
            values["paused"] = paused
        if consecutive_exhausted_batches is not None:
            values["consecutive_exhausted_batches"] = consecutive_exhausted_batches
        if not values:
            return self.usage_telemetry_state()
        cols = ", ".join(["id", *values])
        binds = ", ".join([":id", *(f":{c}" for c in values)])
        # Never moved backwards: a paused flush's hourly probe
        # (``claim_usage_telemetry_probe``) stamps it, and the probe's own
        # outcome written here must not re-open the hour it just used.
        sets = ", ".join(
            [
                *(f"{c} = EXCLUDED.{c}" for c in values),
                "updated_at = GREATEST(artifact_usage_telemetry_state.updated_at, current_timestamp)",
            ]
        )
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"INSERT INTO artifact_usage_telemetry_state ({cols}) VALUES ({binds}) "
                    f"ON CONFLICT (id) DO UPDATE SET {sets}"
                ),
                {"id": self._USAGE_TELEMETRY_STATE_ID, **values},
            )
        return self.usage_telemetry_state()

    def record_usage_telemetry_rejected(self, *, count: int, error: str) -> dict[str, Any]:
        """Add ``count`` records the collector rejected through an OTLP
        ``partialSuccess`` to the cumulative total and keep its message as
        ``last_error``. Incremented in SQL, like the failure count, so two
        concurrent flushes never lose one another's rejections."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_usage_telemetry_state (id, last_error, rejected_records) "
                    "VALUES (:id, :error, :count) "
                    "ON CONFLICT (id) DO UPDATE SET "
                    "last_error = EXCLUDED.last_error, "
                    "rejected_records = artifact_usage_telemetry_state.rejected_records + EXCLUDED.rejected_records, "
                    "updated_at = GREATEST(artifact_usage_telemetry_state.updated_at, current_timestamp)"
                ),
                {"id": self._USAGE_TELEMETRY_STATE_ID, "error": error, "count": int(count)},
            )
        return self.usage_telemetry_state()

    def record_usage_telemetry_failure(self, *, error: str, pause_after: int) -> dict[str, Any]:
        """Count one failed send, atomically: the increment happens in SQL
        (never read-then-write), so concurrent flushes that fail together
        each advance the count, and the flush pauses once it reaches
        ``pause_after``. Returns ``{consecutive_exhausted_batches, paused}``
        as stored — the caller decides from THIS value, not a snapshot it
        read earlier."""
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_usage_telemetry_state "
                        "(id, last_error, consecutive_exhausted_batches, paused) "
                        "VALUES (:id, :error, 1, :pause_now) "
                        "ON CONFLICT (id) DO UPDATE SET "
                        "last_error = EXCLUDED.last_error, "
                        "consecutive_exhausted_batches = "
                        "artifact_usage_telemetry_state.consecutive_exhausted_batches + 1, "
                        "paused = artifact_usage_telemetry_state.paused "
                        "OR artifact_usage_telemetry_state.consecutive_exhausted_batches + 1 >= :pause_after, "
                        "updated_at = GREATEST(artifact_usage_telemetry_state.updated_at, current_timestamp) "
                        "RETURNING consecutive_exhausted_batches, paused"
                    ),
                    {
                        "id": self._USAGE_TELEMETRY_STATE_ID,
                        "error": error,
                        "pause_now": pause_after <= 1,
                        "pause_after": pause_after,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def claim_usage_telemetry_probe(self, *, now: datetime, interval_s: int) -> bool:
        """Claim the one retry a PAUSED flush makes per ``interval_s``:
        ``True`` (and ``updated_at`` stamped to ``now``) when the flush is
        paused and the row has not been written for ``interval_s``; ``False``
        otherwise. A conditional UPDATE, so overlapping flushes claim it at
        most once per interval."""
        with self._engine.begin() as conn:
            claimed = conn.execute(
                sa.text(
                    "UPDATE artifact_usage_telemetry_state SET updated_at = :now "
                    "WHERE id = :id AND paused AND updated_at <= :due"
                ),
                {"id": self._USAGE_TELEMETRY_STATE_ID, "now": now, "due": now - timedelta(seconds=interval_s)},
            ).rowcount
        return bool(claimed)

    # -- helpers --------------------------------------------------------
    def _one(self, where: str, value: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_PUB_COLS} FROM artifacts WHERE {where} AND import_state IS NULL"), {"v": value}
                )
                .mappings()
                .first()
            )
        return _row(row)

    def _list(
        self,
        where: str,
        params: dict[str, Any],
        *,
        status: str | None,
        q: str | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        if status:
            where += " AND p.status = :status"
            params = {**params, "status": status}
        if q:
            where += " AND p.title ILIKE :q"
            params = {**params, "q": f"%{q}%"}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_PUB_COLS} FROM artifacts p WHERE ({where}) AND p.import_state IS NULL "
                        f"ORDER BY {original_dates.content_updated_sql(original_dates.CONTENT_EDITED_ROW_SQL)} DESC, p.id LIMIT :limit"
                    ),
                    {**params, "limit": max(1, min(int(limit), 1000))},
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]  # type: ignore[misc]

    def upsert_search_index(self, artifact_id: str, number: int, *, title: str, meta: str, body: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_search_index (artifact_id, version_number, body, tsv, indexed_at)
                    VALUES (:id, :n, :body,
                            setweight(to_tsvector('simple', :title), 'A')
                            || setweight(to_tsvector('simple', :meta), 'B')
                            || setweight(to_tsvector('simple', :body), 'C'),
                            now())
                    ON CONFLICT (artifact_id) DO UPDATE
                       SET version_number = EXCLUDED.version_number, body = EXCLUDED.body,
                           tsv = EXCLUDED.tsv, indexed_at = EXCLUDED.indexed_at
                    """
                ),
                {"id": artifact_id, "n": number, "title": title, "meta": meta, "body": body},
            )

    def delete_search_index(self, artifact_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM artifact_search_index WHERE artifact_id = :id"), {"id": artifact_id})

    _STALE_INDEX_WHERE = "p.head_version IS NOT NULL AND (s.artifact_id IS NULL OR s.version_number <> p.head_version OR s.indexed_at = 'epoch'::timestamptz)"

    def stale_index_ids(self, limit: int, exclude: Collection[str] = ()) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id FROM artifacts p LEFT JOIN artifact_search_index s ON s.artifact_id = p.id "
                    f"WHERE {self._STALE_INDEX_WHERE} AND p.import_state IS NULL AND p.id <> ALL(:exclude) "
                    "ORDER BY p.updated_at DESC, p.id LIMIT :limit"
                ),
                {"limit": int(limit), "exclude": list(exclude)},
            ).all()
        return [r[0] for r in rows]

    def has_stale_index(self) -> bool:
        return bool(self.stale_index_ids(1))

    def search_snippets(self, artifact_ids: list[str], query: str) -> dict[str, str]:
        if not artifact_ids:
            return {}
        tsq = _search_tsquery("q")
        from app.switches import switch_value

        head_join = (
            "JOIN artifacts p ON p.id = si.artifact_id AND si.version_number = p.head_version "
            if switch_value("better_search")
            else ""
        )
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT si.artifact_id, ts_headline('simple', regexp_replace(si.body, '<!--.*?-->', '', 'g'), {tsq}, "
                    "'StartSel=' || :start || ', StopSel=' || :stop || "
                    "', MaxFragments=1, MaxWords=14, MinWords=5, ShortWord=2') "
                    "FROM artifact_search_index si "
                    f"{head_join}"
                    "WHERE si.artifact_id = ANY(:ids) "
                    f"AND to_tsvector('simple', si.body) @@ {tsq}"
                ),
                {"ids": list(artifact_ids), "q": query, "start": SNIPPET_START, "stop": SNIPPET_STOP},
            ).all()
        if not head_join:
            return {r[0]: r[1] for r in rows}
        cleaned = {r[0]: plain_markdown(r[1]) for r in rows}
        return {artifact_id: text for artifact_id, text in cleaned.items() if text}

    def replace_reference_links(self, source_id: str, source_version: int | None, target_ids: list[str]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM artifact_links WHERE source_artifact_id = :s AND kind = 'reference'"),
                {"s": source_id},
            )
            for target in target_ids:
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_links (id, source_artifact_id, target_artifact_id, kind, source_version) "
                        "SELECT CAST(:id AS varchar), CAST(:s AS varchar), a.id, 'reference', CAST(:v AS integer) "
                        "FROM artifacts a WHERE a.id = :t AND a.import_state IS NULL AND a.id <> CAST(:s AS varchar) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {"id": prefixed("alk"), "s": source_id, "t": target, "v": source_version},
                )

    def add_related_link(self, source_id: str, target_id: str, created_by: str | None) -> bool:
        first, second = sorted((source_id, target_id))
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "INSERT INTO artifact_links (id, source_artifact_id, target_artifact_id, kind, created_by) "
                    "VALUES (:id, :a, :b, 'related', :by) ON CONFLICT DO NOTHING"
                ),
                {"id": prefixed("alk"), "a": first, "b": second, "by": created_by},
            )
        return bool(result.rowcount)

    def remove_related_links(self, artifact_id: str, other_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM artifact_links WHERE kind = 'related' AND "
                    "((source_artifact_id = :a AND target_artifact_id = :b) "
                    "OR (source_artifact_id = :b AND target_artifact_id = :a))"
                ),
                {"a": artifact_id, "b": other_id},
            )
        return int(result.rowcount)

    def link_rows(self, artifact_id: str, *, limit: int = 200) -> dict[str, list[dict[str, Any]]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                    SELECT CASE WHEN source_artifact_id = :id THEN target_artifact_id ELSE source_artifact_id END
                               AS other_id,
                           CASE WHEN kind = 'related' THEN 'related'
                                WHEN source_artifact_id = :id THEN 'references' ELSE 'referenced_by' END AS direction,
                           source_artifact_id AS source_id, target_artifact_id AS target_id,
                           kind, source_version, created_at
                      FROM artifact_links
                     WHERE source_artifact_id = :id OR target_artifact_id = :id
                     ORDER BY created_at DESC, id
                    """
                    ),
                    {"id": artifact_id},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict[str, Any]]] = {"related": [], "references": [], "referenced_by": []}
        for r in rows:
            bucket = out[r["direction"]]
            if len(bucket) < limit:
                bucket.append(
                    {k: r[k] for k in ("other_id", "source_id", "target_id", "kind", "source_version", "created_at")}
                )
        return out

    def navigation_links(self, artifact_ids: list[str], *, limit: int = 800) -> list[dict[str, Any]]:
        if len(artifact_ids) > 400 or not 1 <= limit <= 1000:
            raise ValueError("Invalid space navigation link limit")
        if not artifact_ids:
            return []
        with self._engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT source_artifact_id AS source_id, target_artifact_id AS target_id, kind "
                        "FROM artifact_links WHERE source_artifact_id = ANY(:ids) AND target_artifact_id = ANY(:ids) "
                        "ORDER BY created_at DESC, id LIMIT :limit"
                    ),
                    {"ids": artifact_ids, "limit": limit},
                ).mappings()
            ]

    def _version_keys(self, conn: Connection, artifact_id: str) -> list[str]:
        rows = conn.execute(
            sa.text(
                "SELECT html_key, source_key, queries_key, cover_key, imported_queries_key, workbook_key "
                "FROM artifact_versions WHERE artifact_id = :id"
            ),
            {"id": artifact_id},
        ).all()
        keys: list[str] = []
        for html_key, source_key, queries_key, cover_key, imported_queries_key, workbook_key in rows:
            for key in (html_key, source_key, queries_key, cover_key, imported_queries_key, workbook_key):
                if key:
                    keys.append(key)
        artifact_cover = conn.execute(
            sa.text("SELECT cover_key FROM artifacts WHERE id = :id"), {"id": artifact_id}
        ).scalar_one_or_none()
        if artifact_cover:
            keys.append(artifact_cover)
        return keys
