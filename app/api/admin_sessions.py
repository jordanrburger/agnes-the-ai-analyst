"""Admin endpoints for browsing sessions across all users.

Per-user endpoints (`/api/admin/users/{user_id}/sessions/*`) live in
``admin_user_sessions.py``. This module adds:

- ``GET /api/admin/sessions/list``     — cross-user list, filterable
- ``GET /api/admin/sessions/kpis``     — top-bar numbers for the list page
- ``GET /api/admin/sessions/{username}/{session_file}/transcript``
                                        — parsed JSONL events for the viewer

Both backend paths reuse ``_session_data_dir`` + the filename regex from
``admin_user_sessions``; the goal is one source of truth for path safety.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel, BeforeValidator, Field

from app.api.activity import audit_filtered_read
from app.api.admin_sessions_models import (
    SessionAnnotation,
    SessionFacetsResponse,
    SessionKpisResponse,
    SessionListResponse,
    SessionSavedView,
    SessionSavedViewsResponse,
    SessionSearchResponse,
)
from app.api.admin_user_sessions import _SESSION_FILE_RE, _session_data_dir
from app.auth.access import require_admin
from app.auth.super_admin import require_transcript_access
from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from app.instance_config import get_instance_brand_short
from services.session_pipeline.lib import parse_jsonl_text
from services.session_processors.usage import turn_surface
from services.session_processors.usage_lib import PROCESSOR_SURFACE, iter_message_usage
from src.audit_helpers import log_safe
from src.llm_pricing import aggregate_cost_usd, resolve_price_key
from src.models.session_annotations import MAX_NOTE_LENGTH, MAX_TAG_LENGTH, MAX_TAGS, RATINGS, REVIEW_STATES
from src.models.session_saved_views import MAX_VIEW_NAME_LENGTH, MAX_VIEWS_PER_USER
from src.repositories import (
    RequiresPostgresBackend,
    audit_repo,
    client_sessions_repo,
    session_annotations_repo,
    session_facets_repo,
    session_saved_views_repo,
    usage_repo,
    usage_turns_repo,
    users_repo,
)
from src.repositories.client_sessions_pg import identity_of
from src.repositories.session_annotations_pg import AnnotationVersionMismatch, canonical_tags
from src.repositories.session_saved_views_pg import SavedViewLimitReached
from src.routed_usage import UNPRICED_MODELS
from src.session_listing import (
    MAX_SEARCH_TERM_LENGTH,
    MIN_SEARCH_TERM_LENGTH,
    SESSION_SORT_DIRECTIONS,
    SESSION_SORT_KEYS,
    SESSION_SOURCE_PATTERN,
    SESSION_SOURCES,
)
from src.session_search import SearchLimits
from src.session_search import scan as scan_transcripts
from src.session_search import search_turns, snippet_for
from src.session_telemetry.stored import find_stored_session, stored_session_turns

if TYPE_CHECKING:
    from app.chat.session_export import ChatTranscriptFreshness

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/sessions", tags=["admin-sessions"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _window_since(since_minutes: int) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=since_minutes)


MAX_LIST_OFFSET = 50000

MAX_WINDOW_MINUTES = 525600

_SORT_KINDS = {
    "started_at": "time",
    "uploaded_at": "time",
    "ended_at": "time",
    "tool_calls": "int",
    "tool_errors": "int",
    "active_seconds": "int",
    "total_tokens": "int",
    "username": "text",
    "primary_model": "text",
}


def _encode_list_cursor(sort_col: str, direction: str, anchor: str, since: datetime, key: tuple) -> str:
    value, session_file = key
    if isinstance(value, datetime):
        value = value.isoformat()
    return encode_key_cursor(
        [sort_col, direction, anchor, since.isoformat(), json.dumps(value), json.dumps(session_file)]
    )


def _cursor_text(value: Any) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise TypeError("malformed cursor")
    return value


def _cursor_value(kind: str, value: Any) -> Any:
    if value is None:
        return None
    if kind == "time":
        return datetime.fromisoformat(_cursor_text(value))
    if kind == "int" and type(value) is int and -(2**63) <= value < 2**63:
        return value
    if kind == "text":
        return _cursor_text(value)
    raise ValueError("malformed cursor")


def _decode_list_cursor(cursor: str, sort_col: str, direction: str, anchor: str) -> tuple[datetime, tuple]:
    try:
        key = decode_key_cursor(cursor, parts=6)
        if key is None:
            raise ValueError("no cursor")
        cursor_sort, cursor_direction, cursor_anchor, since, value, session_file = key
        if (cursor_sort, cursor_direction, cursor_anchor) != (sort_col, direction, anchor):
            raise ValueError("cursor from another listing")
        window_start = max(datetime.fromisoformat(since), _window_since(MAX_WINDOW_MINUTES))
        return window_start, (
            _cursor_value(_SORT_KINDS[sort_col], json.loads(value)),
            _cursor_text(json.loads(session_file)),
        )
    except (RecursionError, TypeError, ValueError):
        raise_invalid_cursor()


_TOKEN_KINDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")

#: Honesty marker on every cost this module reports, in the spirit of
#: `chat-cost`'s `cache_accounting` / `priced_as`.
#:
#: `default_rate` is the OTHER case: the session's model is missing or not in
#: the price table, so `cost_usd` charged it at `DEFAULT_PRICE`. That
#: fallback is a spend-CAP guardrail — "a guardrail that must guess should
#: guess in the direction that stops sooner", i.e. the most expensive
#: general-purpose tier — and on a reporting surface it reads as an
#: overstatement, not a measurement. `resolve_price_key` exists to tell the
#: two apart (it returns `None` exactly when the default was used), so both
#: the row and the window say which one they are.
_COST_BASIS = "primary_model"
_COST_BASIS_DEFAULT = "default_rate"
_COST_BASIS_PER_MODEL = "per_model"

#: The second honesty marker, and the reason every figure here is a FLOOR.
#:
#: ``usage_session_summary``'s four counters are ``NOT NULL DEFAULT 0``, and
#: ``compute_summary`` writes 0 for a transcript that carries no ``cache_*``
#: keys — every session older than prompt caching, and every chat exported
#: from the frozen DuckDB app-state backend, which has no cache columns to
#: export. The chat export deliberately OMITS those keys rather than zeroing
#: them (`app/chat/session_export.py`) precisely so "unknown" stays distinct
#: from "measured zero"; this table then collapses the two. So a zero cache
#: counter here means "not recorded, or genuinely none" and nothing can tell
#: which — the cost is a floor with respect to cache, and no threshold on
#: this side would be a measurement. `GET /api/admin/telemetry/chat-cost` is
#: the surface that answers cache accounting per turn, for chat sessions.
_CACHE_ACCOUNTING = "unknown"


def _token_counts(row: dict) -> dict[str, int]:
    return {k: int(row.get(k) or 0) for k in _TOKEN_KINDS}


def _cost_basis_of(model: str | None) -> str:
    """`primary_model` when the price table recognized this session's model,
    `default_rate` when it fell back to the guardrail tier."""
    return (
        "unavailable"
        if model in UNPRICED_MODELS
        else (_COST_BASIS if resolve_price_key(model) else _COST_BASIS_DEFAULT)
    )


def _cost_of(model: str | None, counts: dict[str, int], long_prompt: dict[str, int] | None = None) -> float | None:
    if model in UNPRICED_MODELS:
        return None
    long_counts = _token_counts(long_prompt or {})
    return aggregate_cost_usd(
        model=model,
        **counts,
        **{f"long_prompt_{kind}": long_counts[kind] for kind in _TOKEN_KINDS},
    )


def _split_pricing(split: list[dict]) -> tuple[float | None, str, str | None, list[dict]]:
    models = []
    keys: list[str] = []
    guessed = False
    total = 0.0
    complete = True
    for part in split:
        counts = _token_counts(part)
        key = resolve_price_key(part.get("model"))
        guessed = guessed or key is None
        if key and key not in keys:
            keys.append(key)
        raw = _cost_of(part.get("model"), counts, part.get("long_prompt"))
        complete = complete and raw is not None
        total += raw or 0.0
        models.append(
            {
                "model": part.get("model"),
                "priced_as": key,
                "total_tokens": sum(counts.values()),
                "cost_usd": round(raw, 6) if raw is not None else None,
            }
        )
    cost = round(total, 6)
    if not complete:
        return None, "unavailable", None, models
    if guessed:
        return cost, _COST_BASIS_DEFAULT, None, models
    return cost, _COST_BASIS_PER_MODEL, " + ".join(keys), models


def _tokens_and_cost(row: dict) -> tuple[int | None, float | None]:
    """``(total tokens, USD)`` for one summary row — or ``(None, None)``.

    A row whose four counters are all absent or zero has no measurement
    behind it: the UsageProcessor has not summed this file's ``message.usage``
    blocks yet, or the transcript carried none. That is not the same
    statement as "this session cost nothing", so it prices to ``None`` and
    the UI renders a dash — the same distinction the transcript viewer
    already draws in its own header.

    Cost comes from ``src.llm_pricing``, the one place token counts become
    USD, priced on THIS row's model: an unrecognized or unrecorded model
    resolves to that module's deliberately-expensive default rather than
    being dropped.
    """
    counts = _token_counts(row)
    total = sum(counts.values())
    if total == 0:
        return None, None
    cost = _cost_of(row.get("primary_model"), counts)
    return total, round(cost, 6) if cost is not None else None


def _window_cost_basis(measured: int, default_priced: int, per_model_sessions: int) -> str:
    if default_priced:
        return _COST_BASIS_DEFAULT if default_priced == measured else "mixed"
    if measured and per_model_sessions == measured:
        return _COST_BASIS_PER_MODEL
    return _COST_BASIS


def _trend_unit(since_minutes: int) -> str:
    """The bucket a window of this length should be drawn in.

    A sparkline wants on the order of a dozen points: bucketing a 24-hour
    window by day gives one or two (a line through nothing), and a year by
    day gives 365 crammed into 90 pixels. Hours up to two days, days up to
    four months, weeks beyond.
    """
    if since_minutes <= 60 * 48:
        return "hour"
    if since_minutes <= 60 * 24 * 120:
        return "day"
    return "week"


def _floor_bucket(when: datetime, unit: str) -> datetime:
    """The bucket `when` belongs to, in UTC, matching SQL's `date_trunc`.

    Naive UTC on purpose: both repositories truncate
    `(anchor) AT TIME ZONE 'UTC'`, which yields a wall clock with no zone,
    and a generated bucket that carried one would never equal a queried one.
    """
    at = when.astimezone(UTC).replace(tzinfo=None) if when.tzinfo else when
    at = at.replace(minute=0, second=0, microsecond=0)
    if unit == "hour":
        return at
    at = at.replace(hour=0)
    if unit == "day":
        return at
    # `date_trunc('week')` is Monday in both engines.
    return at - timedelta(days=at.weekday())


def _bucket_span(unit: str) -> timedelta:
    return {"hour": timedelta(hours=1), "day": timedelta(days=1)}.get(unit, timedelta(weeks=1))


def _trend_points(
    groups: list[dict],
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    unit: str = "day",
    priced: list[dict] | None = None,
) -> list[dict]:
    """Per-model bucket rows -> one point per bucket, cost priced per model.

    Same rule as the window total: each model's tokens are priced on its own
    rate card and only then summed, because a bucket that ran two models is
    otherwise charged at whichever one the caller picked.

    **Every bucket in the window, not only the ones with sessions.** SQL
    returns no row for a quiet period, and a line drawn through what is
    left joins non-adjacent points as if they were neighbours: a month with
    activity on the 1st and the 30th drew two points side by side, reading
    as two consecutive periods of steady use. Quiet periods are real data —
    they are the shape of the window — so they are materialized here, where
    the window and the unit are both known, rather than in two dialects of
    `generate_series`.

    A bucket whose sessions have no token counters prices to `None`, never
    `0.0`: the headline already withholds an unmeasured window's cost, and
    a sparkline that dips to zero where the processor has not run yet is a
    measurement the data does not support. An EMPTY bucket is a real zero —
    no sessions ran, nothing was spent.
    """
    by_bucket: dict[Any, dict] = {}

    def _blank(key: str) -> dict:
        return {
            "t": key,
            "sessions": 0,
            "measured_sessions": 0,
            "tool_calls": 0,
            "tool_errors": 0,
            "tokens": 0,
            "cost_usd": 0.0,
            "priceable": True,
        }

    def _key(g: dict) -> str:
        bucket = g.get("bucket")
        return bucket.isoformat() if hasattr(bucket, "isoformat") else str(bucket)

    for g in groups:
        key = _key(g)
        point = by_bucket.setdefault(key, _blank(key))
        point["sessions"] += int(g.get("sessions") or 0)
        point["measured_sessions"] += int(g.get("measured_sessions") or 0)
        point["tool_calls"] += int(g.get("tool_calls") or 0)
        point["tool_errors"] += int(g.get("tool_errors") or 0)
        if priced is None:
            counts = _token_counts(g)
            point["tokens"] += sum(counts.values())
            cost = _cost_of(g.get("model"), counts)
            point["priceable"] = point["priceable"] and cost is not None
            point["cost_usd"] += cost or 0.0

    for g in priced or []:
        key = _key(g)
        point = by_bucket.setdefault(key, _blank(key))
        counts = _token_counts(g)
        point["tokens"] += sum(counts.values())
        cost = _cost_of(g.get("model"), counts, g.get("long_prompt"))
        point["priceable"] = point["priceable"] and cost is not None
        point["cost_usd"] += cost or 0.0

    if since is not None:
        edge = _floor_bucket(until or datetime.now(UTC), unit)
        step = _bucket_span(unit)
        at = _floor_bucket(since, unit)
        while at <= edge:
            by_bucket.setdefault(at.isoformat(), _blank(at.isoformat()))
            at += step

    points = []
    for p in by_bucket.values():
        # Sessions that ran but were never measured: the bucket's cost is
        # unknown, and saying so is the whole point of `measured_sessions`.
        priceable = p.pop("priceable")
        cost = None if not priceable or (p["sessions"] and not p["measured_sessions"]) else round(p["cost_usd"], 6)
        points.append(dict(p, cost_usd=cost))
    points.sort(key=lambda p: p["t"])
    return points


def _facet_key(row: dict) -> tuple[str, str] | None:
    """``(corpus, thread_id)`` for one listing row, or ``None``.

    An exported chat conversation is analyzed by the chat driver under its
    chat id; a session pushed off a laptop by the analyst driver under the id
    its turns carry. The file tells us which: the exporter names it after the
    very id its turns carry, so ``basename == chat-<session_id>.jsonl`` is the
    export's signature (`app/chat/session_export.py`). That is the same test
    `services/session_processors/facets.py` uses to decide which driver owns
    the file, and it is deliberately NOT the bare `chat-` prefix — a laptop
    session someone named `chat-notes.jsonl` belongs to the analyst corpus,
    and looking it up in the other one would find nothing forever.
    """
    session_id = (row.get("session_id") or "").strip()
    session_file = row.get("session_file") or ""
    if not session_id:
        return None
    basename = session_file.rsplit("/", 1)[-1]
    return ("chat" if basename == f"chat-{session_id}.jsonl" else "analyst", session_id)


def _outcome_store() -> Any | None:
    """The facets repo, or ``None`` when this instance cannot read it.

    `session_facets` is Postgres-only (A3). The sessions browser is not a
    PG-only feature, so on the frozen DuckDB backend it degrades — the column
    is declared unavailable and every other number on the page still answers.
    """
    try:
        return session_facets_repo()
    except RequiresPostgresBackend:
        return None


def _outcome_availability(store: Any | None, *, read_failed: bool = False) -> dict:
    from app.instance_config import get_session_analysis_config

    # `read_failed` matters because the alternative is a lie: if the batch
    # verdict read throws, every row carries `outcome: null`, which is the
    # exact shape of "nobody has analyzed this conversation". Declaring the
    # column unavailable hides it instead of filling it with dashes that
    # claim a measurement was taken and came back empty.
    available = store is not None and not read_failed
    reason = None
    if store is None:
        reason = "requires_postgres"
    elif read_failed:
        reason = "read_failed"
    return {
        "available": available,
        "reason": reason,
        # Stored verdicts stay readable with extraction off; they just stop
        # being produced. The page says which of the two it is showing.
        "extraction_enabled": get_session_analysis_config() is not None,
    }


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _annotation_store() -> Any | None:
    """The annotations repo, or ``None`` where it cannot be read.

    `session_annotations` is Postgres-only (A3), and the sessions browser is
    not a PG-only feature: on the frozen DuckDB backend the listing still
    answers, with the annotation column declared unavailable — the same
    degradation the Outcome column makes, for the same reason.
    """
    try:
        return session_annotations_repo()
    except RequiresPostgresBackend:
        return None


def _attach_annotations(store: Any | None, out: list[dict]) -> bool:
    """Join each row's human annotation on in ONE read; True if that failed.

    Returned rather than swallowed for the same reason the verdict read's
    failure is: an absent annotation and an unreadable store look identical
    on the row, and only one of them means "nobody has said anything".
    """
    found: dict = {}
    read_failed = False
    if store is not None and out:
        keys = [d.get("session_file") for d in out if d.get("session_file")]
        try:
            found = store.get_many(keys)
        except Exception:
            read_failed = True
            logger.exception("sessions: reading session annotations failed; serving rows without them")
    for d in out:
        annotation = found.get(d.get("session_file") or "")
        if annotation:
            # `updated_at` rides the row: an annotation without its signature
            # is a rumour (see src/models/session_annotations.py).
            annotation = {**annotation, "updated_at": _iso(annotation.get("updated_at"))}
        d["annotation"] = annotation or None
    return read_failed


def _annotation_availability(store: Any | None, *, read_failed: bool = False) -> dict:
    available = store is not None and not read_failed
    reason = None
    if store is None:
        reason = "requires_postgres"
    elif read_failed:
        reason = "read_failed"
    return {"available": available, "reason": reason}


def _annotation_filter_terms(store: Any | None, *, tag: str | None, review: str | None, rating: str | None) -> dict:
    """The annotation filters, as terms the sessions query applies itself.

    Nothing is pre-resolved: `session_annotations` lives in the same database
    as the listing wherever it exists, so these become a JOIN inside the one
    statement that already carries the window and every other filter — the
    lesson the verdict filter learned the hard way (see `_sessions_where` in
    `src/repositories/usage_pg.py`).
    """
    # Validate the input BEFORE asking whether this backend can serve it.
    # A malformed filter is malformed on every backend; checking the store
    # first made the same bad request answer 422 on Postgres and a typed 501
    # on DuckDB, which tells the caller their instance lacks a feature when
    # what they actually sent was nonsense.
    #
    # Normalized through the SAME helper the writes use: tags are stored
    # lowercased and trimmed, so `--tag Billing` matched nothing at all —
    # an exact filter against a normalized column has to normalize too.
    # Server-side rather than in each client, so the page, the CLI and any
    # other caller inherit it from one definition.
    if tag:
        normalized = canonical_tags([tag])
        if not normalized:
            # A caller asked to filter by something that means nothing. Left
            # alone this filters on whitespace and returns an empty list that
            # looks like an answer.
            raise HTTPException(status_code=422, detail="tag must contain at least one non-whitespace character")
        tag = normalized[0]
        # Bounded HERE, on the normalized value, because that is what a write
        # bounds. Enforcing the cap on the raw query string instead made a
        # stored 40-character tag unfilterable the moment somebody put a
        # space around it — the read refusing what the write had accepted.
        if len(tag) > MAX_TAG_LENGTH:
            raise HTTPException(
                status_code=422, detail=f"tag must be at most {MAX_TAG_LENGTH} characters once normalized"
            )
    if not tag and not review and not rating:
        return {}
    if store is None:
        raise RequiresPostgresBackend("session annotation filters")
    return {"tag": tag, "review": review, "rating": rating}


def _outcome_filter_terms(store: Any | None, *, outcome: str | None, category: str | None) -> dict:
    """The verdict filter, as terms the sessions query applies itself.

    Nothing is pre-resolved here. `session_facets` lives in the same database
    as the listing wherever it exists at all, so the filter is an EXISTS on
    the facet's real key — corpus AND thread id — inside the one statement
    that already carries the window, the user, the model and the surface.
    Resolving it to an id list first lost the corpus, guessed at the facet's
    time column, and had to be capped; see `_sessions_where` in
    `src/repositories/usage_pg.py` for what each of those cost.

    What this function still owns is the REFUSAL: the store is unreadable on
    a DuckDB app-state backend, and answering 200 with an unfiltered list
    would be a lie about what the rows are.
    """
    if not outcome and not category:
        return {}
    if store is None:
        raise RequiresPostgresBackend("session outcome filters")
    return {"outcome": outcome, "facet_category": category}


def _row_provenance(rows: list[dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    files = [
        d["session_file"]
        for d in rows
        if d.get("session_file")
        and not (
            d.get("session_id") is not None and d["session_file"].rsplit("/", 1)[-1] == f"chat-{d['session_id']}.jsonl"
        )
    ]
    stored = [d["session_file"] for d in rows if d.get("origin") and d.get("session_file")]
    try:
        turns = usage_turns_repo().session_facts(files) if files else {}
    except RequiresPostgresBackend:
        turns = {}
    try:
        owners = client_sessions_repo().owners_by_legacy_key(stored) if stored else {}
    except RequiresPostgresBackend:
        owners = {}
    return turns, owners


def _provenance(d: dict, turns: dict[str, dict], owners: dict[str, dict]) -> dict:
    session_file = d.get("session_file") or ""
    session_id = d.get("session_id")
    facts = turns.get(session_file)
    if session_id is not None and session_file.rsplit("/", 1)[-1] == f"chat-{session_id}.jsonl":
        return {"source": "chat", "client": "chat", "identity": "verified", "subagent_tokens": None, "os_type": None}
    if d.get("origin"):
        owner = owners.get(session_file) or {}
        return {
            "source": d["origin"],
            "client": owner.get("client"),
            "identity": identity_of(owner.get("owner_source"), owner.get("owner_user_id")),
            "identity_id": owner.get("identity_id"),
            "identity_kind": owner.get("identity_kind"),
            "subagent_tokens": (facts or {}).get("subagent_tokens", 0),
            "os_type": owner.get("os_type"),
        }
    client = None if facts is None else ("codex" if facts["codex"] else "claude_code")
    return {"source": "upload", "client": client, "identity": "verified", "subagent_tokens": None, "os_type": None}


def _decorate_rows(rows: list[dict], repo: Any) -> list[dict]:
    """The listing's row shape, derived once for every endpoint that serves it.

    `/list` and `/search` hand the same rows to the same renderer, so the
    derivations — timestamps, the on-disk directory, tokens, the price basis
    — live here instead of in each endpoint.
    """
    splits = repo.sessions_model_split([d["session_file"] for d in rows if d.get("session_file")])
    turn_facts, owners = _row_provenance(rows)
    out = []
    for d in rows:
        d.setdefault("origin", None)
        d.update(_provenance(d, turn_facts, owners))
        for k in ("started_at", "ended_at"):
            v = d.get(k)
            if isinstance(v, datetime):
                d[k] = v.isoformat()
        # `session_dir` is the on-disk directory name (UUID for upload-API
        # path, OS-username for the legacy collector). The UI uses this for
        # URL building so the transcript / download endpoints find the file
        # — `username` is now the display email (v60), which is NOT a valid
        # filesystem segment. Derived here rather than stored so older rows
        # don't need a separate backfill. Empty string for rows missing the
        # `<dir>/<file>` shape so the UI defaults to "_" instead of crashing.
        sf = d.get("session_file") or ""
        d["session_dir"] = sf.split("/", 1)[0] if "/" in sf else ""
        # Tokens and USD are DERIVED here, not stored: the counters are on the
        # row already, and pricing is model-aware (see `_tokens_and_cost`).
        # Deriving per response also means a price-table correction reprices
        # history on the next render instead of needing a backfill.
        d["total_tokens"], d["cost_usd"] = _tokens_and_cost(d)
        # `priced_as` names the price-table key the figure was derived from,
        # mirroring `chat-cost`'s field of the same name, and is None exactly
        # when the guardrail default priced it — the number is then an upper
        # bound, and `cost_basis` says so in one word.
        model = d.get("primary_model")
        d["cost_basis"] = _cost_basis_of(model)
        d["priced_as"] = resolve_price_key(model)
        split = splits.get(sf)
        if split and d["total_tokens"] is not None:
            d["cost_usd"], d["cost_basis"], d["priced_as"], d["cost_models"] = _split_pricing(split)
        d["cache_accounting"] = _CACHE_ACCOUNTING
        out.append(d)
    return out


def _attach_verdicts(store: Any | None, out: list[dict]) -> bool:
    """Join each row's verdict on in ONE read; returns whether that read failed.

    The failure is returned rather than swallowed because `outcome: null` on
    every row is the exact shape of "nobody has analyzed this conversation",
    and the caller has to declare the column unavailable rather than serve
    dashes that claim a measurement was taken.
    """
    verdicts: dict = {}
    read_failed = False
    if store is not None and out:
        keys = [k for k in (_facet_key(d) for d in out) if k]
        try:
            verdicts = store.outcomes_for(keys)
        except Exception:
            read_failed = True
            logger.exception("sessions: reading session outcomes failed; serving rows without them")
    withheld = _withheld_chat_files(out)
    for d in out:
        key = _facet_key(d)
        d["outcome"] = verdicts.get(key) if key and str(d.get("session_file") or "") not in withheld else None
    return read_failed


# ---------------------------------------------------------------------------
# GET /api/admin/sessions/list
# ---------------------------------------------------------------------------


@router.get("/list", response_model=SessionListResponse)
def list_sessions(
    since_minutes: int = Query(default=10080, ge=1, le=525600),  # default 7d
    username: str | None = None,
    model: str | None = None,
    only_errors: bool = False,
    q: str | None = None,
    source: str | None = Query(
        default=None,
        pattern=SESSION_SOURCE_PATTERN,
        description="Where the session came from: `chat` (an exported web-chat conversation), "
        "`cli` (every coding-agent session: uploaded or received over telemetry), "
        "`upload` (an uploaded transcript) or `telemetry` (received over OpenTelemetry). "
        "Omit for all.",
    ),
    outcome: str | None = Query(
        default=None,
        pattern="^(succeeded|failed|unknown)$",
        description="Filter by the session-analysis verdict: `succeeded`, `failed`, or "
        "`unknown` for conversations nobody has analyzed yet. Postgres-only.",
    ),
    category: str | None = Query(
        default=None,
        description="Filter by Conversation Category (see /admin/session-analysis), matched by id or name; "
        "`__unplaced__` selects analysed conversations with none. Postgres-only.",
    ),
    tag: str | None = Query(
        default=None,
        description="Only sessions a reviewer tagged with this tag. Normalized the way a write "
        f"normalizes it (trimmed, whitespace collapsed, lowercased) and then bounded at "
        f"{MAX_TAG_LENGTH} characters. Postgres-only.",
    ),
    review: str | None = Query(
        default=None,
        pattern="^(needs_review|reviewed|unreviewed)$",
        description="The review queue: `needs_review` (flagged for a look), `reviewed` (somebody "
        "signed off) or `unreviewed` (nobody has said either way). Postgres-only.",
    ),
    rating: str | None = Query(
        default=None,
        pattern="^(good|bad)$",
        description="A reviewer's own thumb, as distinct from the pipeline's success verdict. Postgres-only.",
    ),
    identity_id: str | None = Query(
        default=None,
        description="Only telemetry sessions that arrived with this client identity "
        "(an id from `GET /api/admin/telemetry/identities`). Postgres-only.",
    ),
    anchor: str = Query(default="uploaded", pattern="^(started|uploaded)$"),
    sort: str = Query(default="started_at:desc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(
        default=0,
        ge=0,
        le=MAX_LIST_OFFSET,
        description=f"Rows to skip. Capped at {MAX_LIST_OFFSET}: past it `next_offset` is null and "
        "`next_cursor` is the way on.",
    ),
    cursor: str | None = Query(
        default=None,
        description="Resume after the last row of a previous page: pass that page's `next_cursor`, "
        "with the same `sort` and `anchor`. The cursor carries the first page's window start, so a walk keeps "
        "one window and does not shift as new sessions arrive. Not combined with `offset`.",
    ),
    user: dict = Depends(require_transcript_access),
):
    """One page of sessions across all users.

    Page with `next_cursor` to walk a whole window: each page resumes after
    the previous page's last row (the sort value, then the session file), so
    a session is returned once however many arrive during the walk. A
    session whose sort value changes mid-walk (a reprocessed `tool_calls`,
    `total_tokens`, `ended_at` or `active_seconds`) can move across the
    cursor; `started_at` and `uploaded_at` do not change. `offset` and
    `next_offset` still work up to an offset of 50000.
    """
    if cursor and offset:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_query", "message": "Pass cursor or offset, not both."},
        )
    sort_col, _, sort_dir = sort.partition(":")
    sort_col = sort_col if sort_col in _SORT_KINDS else "started_at"
    direction = "ASC" if (sort_dir or "desc").lower() == "asc" else "DESC"
    if cursor:
        since, after = _decode_list_cursor(cursor, sort_col, direction, anchor)
    else:
        since, after = _window_since(since_minutes), None
    # anchor=uploaded (default) windows on ARRIVAL, so late queue catch-ups
    # stay visible in recent windows; anchor=started restores the old view.
    filters = {
        "since": since,
        "username": username,
        "model": model,
        "only_errors": only_errors,
        "q": q,
        "source": source,
        "anchor": anchor,
    }
    store = _outcome_store()
    filters.update(_outcome_filter_terms(store, outcome=outcome, category=category))
    annotations = _annotation_store()
    filters.update(_annotation_filter_terms(annotations, tag=tag, review=review, rating=rating))
    if identity_id:
        filters["identity_id"] = identity_id
    repo = usage_repo()
    total = repo.sessions_count(filters)
    rows, next_key = repo.sessions_page(
        filters,
        sort_col=sort_col,
        direction=direction,
        limit=limit,
        offset=offset,
        after=after,
    )
    out = _decorate_rows(rows, repo)
    verdict_read_failed = _attach_verdicts(store, out)
    _attach_sensitivity(out, user)
    annotation_read_failed = _attach_annotations(annotations, out)

    return {
        "rows": out,
        "outcomes": _outcome_availability(store, read_failed=verdict_read_failed),
        "annotations": _annotation_availability(annotations, read_failed=annotation_read_failed),
        "total": int(total or 0),
        "limit": limit,
        "offset": offset,
        "next_offset": offset + limit if next_key and not cursor and offset + limit <= MAX_LIST_OFFSET else None,
        "next_cursor": _encode_list_cursor(sort_col, direction, anchor, since, next_key) if next_key else None,
    }


# ---------------------------------------------------------------------------
# GET /api/admin/sessions/search
# ---------------------------------------------------------------------------

#: How many of the window's sessions one search may consider. The scan's own
#: budget (`src/session_search.SearchLimits`) bounds the READING; this bounds
#: the candidate set, so a 90-day window does not build a 40 000-row list in
#: memory before the scanner can decline to read it.
_SEARCH_CANDIDATE_CAP = 500


_STORED_ROLE = {
    "prompt": "user",
    "tool_result": "user",
    "response": "assistant",
    "thinking": "assistant",
    "tool_call": "assistant",
}


def _stored_session_turns(session_dir: str, session_file: str) -> list[dict] | None:
    session = find_stored_session(f"{session_dir}/{session_file}")
    if session is None:
        return None
    return stored_session_turns(session)


def _search_stored(keys: list[str], q: str) -> dict[str, tuple[str, str | None]] | None:
    if not keys:
        return {}
    try:
        found = client_sessions_repo().search_content(keys, q)
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.warning("session search: the session store could not be searched", exc_info=True)
        return None
    return {key: (snippet_for(text, q), _STORED_ROLE.get(kind)) for key, (kind, text) in found.items()}


def _search_path(session_file: str) -> Path | None:
    """`<dir>/<name>.jsonl` from a listing row → a contained path, or None.

    Same containment the transcript viewer applies (`_resolve_session_target`)
    minus its identity lookups, which cost a query per row: the stored
    `session_file` already carries the on-disk directory, so there is nothing
    to derive — only to validate. Both segments pass the same allowlists, and
    the resolved path must still be under the session root, so no `..` and no
    symlink can walk out of it.
    """
    if not session_file or "/" not in session_file:
        return None
    dir_name, _, name = session_file.partition("/")
    if not _USERNAME_RE.match(dir_name) or not _SESSION_FILE_RE.match(name):
        return None
    root = _session_data_dir().resolve()
    path = (root / dir_name / name).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def _match_in_verdict(verdict: dict | None, folded: str) -> str | None:
    """The PII-free facet text a search should also reach.

    `task_label` and `task_summary` are the analysis pipeline's own one-line
    description of a conversation, already stored and already safe to show.
    Matching them costs no IO and answers the common case — "the session
    about the revenue reconciliation" — even for transcripts the scan's
    budget never reached.
    """
    if not verdict:
        return None
    for field in ("label", "summary"):
        value = verdict.get(field)
        if isinstance(value, str) and folded in value.casefold():
            return value
    return None


@router.get("/search", response_model=SessionSearchResponse)
def search_sessions(
    q: str = Query(
        min_length=MIN_SEARCH_TERM_LENGTH,
        max_length=MAX_SEARCH_TERM_LENGTH,
        description="Text to look for. Matches the session id and filename, the "
        "analysis pipeline's own task label/summary, and — for as many of the "
        "window's transcripts as the read budget allows — the conversation itself.",
    ),
    since_minutes: int = Query(default=10080, ge=1, le=525600),
    username: str | None = None,
    model: str | None = None,
    only_errors: bool = False,
    source: str | None = Query(default=None, pattern=SESSION_SOURCE_PATTERN),
    outcome: str | None = Query(
        default=None,
        pattern="^(succeeded|failed|unknown)$",
        description="Filter by the session-analysis verdict before searching. Postgres-only.",
    ),
    category: str | None = Query(
        default=None,
        description="Filter by Conversation Category (see /admin/session-analysis), matched by id or name; "
        "`__unplaced__` selects analysed conversations with none. Postgres-only.",
    ),
    tag: str | None = Query(
        default=None,
        description="Only sessions a reviewer tagged with this tag. Normalized then bounded, "
        "exactly as a write normalizes it. Postgres-only.",
    ),
    review: str | None = Query(
        default=None,
        pattern="^(needs_review|reviewed|unreviewed)$",
        description="The review queue: `needs_review`, `reviewed` or `unreviewed`. Postgres-only.",
    ),
    rating: str | None = Query(
        default=None,
        pattern="^(good|bad)$",
        description="A reviewer's own thumb. Postgres-only.",
    ),
    anchor: str = Query(default="uploaded", pattern="^(started|uploaded)$"),
    sort: str = Query(default="started_at:desc"),
    limit: int = Query(default=50, ge=1, le=200),
    user: dict = Depends(require_transcript_access),
):
    """Find sessions by what they were ABOUT, not just who ran them.

    The listing's own `q` matches ids and filenames, which nobody knows by
    heart. This one also reads the transcripts — on demand, never indexed,
    so no conversation text is copied into app-state — for the sessions the
    operator has already narrowed to with the filters they can see.

    The budget is finite and the answer says so. `search.complete` is false
    whenever a cap stopped the scan, `search.scanned` and `search.candidates`
    say how much of the window was actually read, and `search.stopped` names
    the cap that bit. Without that, a window too large to read looks exactly
    like a window with nothing in it.
    """
    filters = {
        "since": _window_since(since_minutes),
        "username": username,
        "model": model,
        "only_errors": only_errors,
        # Deliberately NOT the listing's `q`: that one is an id/filename
        # predicate in SQL, and applying it here would drop every row whose
        # match is in its transcript — the rows this endpoint exists to find.
        "q": None,
        "source": source,
        "anchor": anchor,
    }
    store = _outcome_store()
    filters.update(_outcome_filter_terms(store, outcome=outcome, category=category))
    annotations = _annotation_store()
    filters.update(_annotation_filter_terms(annotations, tag=tag, review=review, rating=rating))
    sort_col, _, sort_dir = sort.partition(":")
    direction = "ASC" if (sort_dir or "desc").lower() == "asc" else "DESC"

    repo = usage_repo()
    candidates = repo.sessions_count(filters)
    rows = _decorate_rows(
        repo.sessions_list(
            filters,
            sort_col=sort_col,
            direction=direction,
            limit=_SEARCH_CANDIDATE_CAP,
            offset=0,
        ),
        repo,
    )
    verdict_read_failed = _attach_verdicts(store, rows)
    partial = _attach_sensitivity(rows, user)
    annotation_read_failed = _attach_annotations(annotations, rows)

    folded = q.casefold()
    partial_rows: list[dict] = []
    matched: list[dict] = []
    to_scan: list[tuple[str, Path]] = []
    by_key: dict[str, dict] = {}
    stored: dict[str, dict] = {}
    unresolved = 0
    withheld = _withheld_chat_files(rows) | _private_files(rows) | _restricted_files(rows)
    for d in rows:
        name_hay = f"{d.get('session_id') or ''} {d.get('session_file') or ''}".casefold()
        if folded in name_hay:
            d["match"] = "name"
            d["snippet"] = None
            matched.append(d)
            continue
        if str(d.get("session_file") or "") in withheld:
            continue
        summary_hit = _match_in_verdict(d.get("outcome"), folded)
        if summary_hit:
            d["match"] = "summary"
            d["snippet"] = summary_hit
            matched.append(d)
            continue
        if str(d.get("session_file") or "") in partial:
            partial_rows.append(d)
            continue
        if d.get("origin") and d.get("session_file"):
            stored[str(d["session_file"])] = d
            continue
        path = _search_path(d.get("session_file") or "")
        if path is None:
            # A row whose stored path cannot be resolved — a legacy
            # basename-only `session_file`, or one the containment check
            # refuses — is exactly as unread as a file that will not open.
            # Dropping it silently let `complete` certify an answer for a
            # session nobody ever looked at.
            unresolved += 1
            continue
        key = str(d.get("session_file"))
        by_key[key] = d
        to_scan.append((key, path))

    limits = SearchLimits()
    started = time.monotonic()
    report = scan_transcripts(to_scan, q)
    for key, hit in report.hits.items():
        d = by_key[key]
        d["match"] = "transcript"
        d["snippet"] = hit.snippet
        d["match_role"] = hit.role
        matched.append(d)
    stored_hits = _search_stored(list(stored), q)
    stored_searched = 0 if stored_hits is None else len(stored)
    for key, (snippet, role) in (stored_hits or {}).items():
        d = stored[key]
        d["match"] = "transcript"
        d["snippet"] = snippet
        d["match_role"] = role
        matched.append(d)
    partial_searched = 0
    partial_stop: str | None = report.stopped
    for d in partial_rows:
        if partial_stop is None and report.scanned_files + partial_searched >= limits.max_files:
            partial_stop = "file_cap"
        elif partial_stop is None and report.scanned_bytes >= limits.max_bytes:
            partial_stop = "byte_cap"
        elif partial_stop is None and time.monotonic() - started >= limits.deadline_seconds:
            partial_stop = "deadline"
        if partial_stop is not None:
            break
        hit, read, too_big = _visible_hit(d, q, user, limits.max_bytes - report.scanned_bytes)
        if too_big:
            partial_stop = "byte_cap"
            break
        report.scanned_bytes += read
        partial_searched += 1
        if hit is not None:
            d["match"] = "transcript"
            d["snippet"], d["match_role"] = hit
            matched.append(d)
    if partial_stop is not None and report.stopped is None:
        report.stopped = partial_stop

    # Back into the listing's own order: the scan hands its hits back in the
    # order it read them, and a result set that reorders itself by HOW a row
    # matched would be unreadable beside the same rows in the table.
    order = {id(d): i for i, d in enumerate(rows)}
    matched.sort(key=lambda d: order[id(d)])

    log_safe(
        user_id=user.get("id"),
        action="admin.sessions_search",
        resource="sessions",
        params={
            "chars": len(q),
            "candidates": int(candidates or 0),
            "scanned": report.scanned_files + stored_searched + partial_searched,
            "matched": len(matched),
        },
    )

    considered = len(rows)
    # Three different things can leave part of the window unanswered: the
    # candidate cap (too many sessions to consider), the scan budget (too
    # much text to read) and a file that would not open. All three make the
    # answer partial, and `complete` is false for every one of them — a
    # search that read 5 of 42 transcripts and reported "searched them all"
    # would turn 37 unanswered questions into a confident "not there".
    over_cap = (candidates or 0) > considered
    unsearched = (
        max(0, (candidates or 0) - considered)
        + max(0, len(to_scan) - report.scanned_files - report.unreadable)
        + (len(stored) - stored_searched)
        + (len(partial_rows) - partial_searched)
    )
    return {
        "rows": matched[:limit],
        "outcomes": _outcome_availability(store, read_failed=verdict_read_failed),
        "annotations": _annotation_availability(annotations, read_failed=annotation_read_failed),
        "search": {
            "q": q,
            # How many sessions the filters selected, how many this request
            # looked at at all, and how many transcripts it actually read.
            "candidates": int(candidates or 0),
            "considered": considered,
            "scanned": report.scanned_files + stored_searched + partial_searched,
            "scanned_bytes": report.scanned_bytes,
            # Files that would not open PLUS rows whose stored path could not
            # be resolved at all: one number, because they answer the reader's
            # question identically — this session's text was not examined, so
            # its silence is not evidence of anything.
            "unreadable": report.unreadable + unresolved,
            # Sessions whose text was never examined at all. A row matched by
            # id or summary is NOT one of these: it has its answer already.
            "unsearched": unsearched,
            "matched": len(matched),
            # True only when every candidate was actually answered.
            "complete": not unsearched and not report.unreadable and not unresolved,
            # EVERY limit that fired, not the last one to speak. Two
            # independent caps can bite in one request — the candidate cap
            # before the scan starts, a scan budget during it — and naming
            # only the second attributed all of `unsearched` to it: "600 not
            # searched because the file budget ran out" hid the 500 the
            # window never offered the scanner at all. A reader who narrows
            # the window on that advice fixes the wrong cap.
            "stopped": (["candidate_cap"] if over_cap else []) + ([report.stopped] if report.stopped else []),
        },
        "limit": limit,
    }


# ---------------------------------------------------------------------------
# GET /api/admin/sessions/kpis  +  /facets
# ---------------------------------------------------------------------------


@router.get("/kpis", response_model=SessionKpisResponse)
def kpis(
    since_minutes: int = Query(default=10080, ge=1, le=525600),
    username: str | None = None,
    model: str | None = None,
    only_errors: bool = False,
    q: str | None = None,
    source: str | None = Query(default=None, pattern=SESSION_SOURCE_PATTERN),
    outcome: str | None = Query(
        default=None,
        pattern="^(succeeded|failed|unknown)$",
        description="Filter by the session-analysis verdict: `succeeded`, `failed`, or "
        "`unknown` for conversations nobody has analyzed yet. Postgres-only.",
    ),
    category: str | None = Query(
        default=None,
        description="Filter by Conversation Category (see /admin/session-analysis), matched by id or name; "
        "`__unplaced__` selects analysed conversations with none. Postgres-only.",
    ),
    tag: str | None = Query(
        default=None,
        description="Reviewer tag. Normalized then bounded, exactly as a write normalizes it. Postgres-only.",
    ),
    review: str | None = Query(
        default=None,
        pattern="^(needs_review|reviewed|unreviewed)$",
        description="The review queue: `needs_review`, `reviewed` or `unreviewed`. Postgres-only.",
    ),
    rating: str | None = Query(
        default=None, pattern="^(good|bad)$", description="A reviewer's own thumb. Postgres-only."
    ),
    anchor: str = Query(default="uploaded", pattern="^(started|uploaded)$"),
    user: dict = Depends(require_transcript_access),
):
    since = _window_since(since_minutes)
    filters = {
        "since": since,
        # The upper edge, pinned ONCE for the whole response. This endpoint
        # makes four reads — totals, the series, the percentiles, the
        # failing tools — and each opens its own connection, so a session
        # arriving between them was counted by the later ones only and the
        # trend stopped summing to the headline it sits under. A shared
        # transaction across four methods of a frozen repo pair would be a
        # far larger change for the same guarantee about arrivals; an
        # UPDATE landing mid-request can still be seen unevenly, which is
        # why this is a closed window rather than a claimed snapshot.
        "until": datetime.now(UTC),
        "username": username,
        "model": model,
        "only_errors": only_errors,
        "q": q,
        "source": source,
        "anchor": anchor,
    }
    filters.update(_outcome_filter_terms(_outcome_store(), outcome=outcome, category=category))
    filters.update(_annotation_filter_terms(_annotation_store(), tag=tag, review=review, rating=rating))
    repo = usage_repo()
    k = repo.sessions_kpis(filters)
    tool_calls_total = k["tool_calls_total"]
    error_rate = (k["tool_errors_total"] / tool_calls_total) if tool_calls_total else 0.0

    # Priced per model, then summed — never the other way round. The repo
    # hands back one group per `primary_model` precisely so the window's cost
    # is the sum of each model's own rate card; pooling the tokens first would
    # charge a window of mixed models at whichever one won.
    by_model = repo.sessions_token_totals_by_model(filters)
    tokens_total = sum(sum(_token_counts(g).values()) for g in by_model)
    trend_unit = _trend_unit(since_minutes)
    priced = repo.sessions_priced_token_groups(filters, unit=trend_unit)
    costs = [_cost_of(g.get("model"), _token_counts(g), g.get("long_prompt")) for g in priced]
    cost_total = sum(cost for cost in costs if cost is not None) if all(cost is not None for cost in costs) else None

    # How many SESSIONS in the window carry usage at all. The rows already
    # price a session with no counters to `None`; summing the same sessions
    # into a confident `$0.00` here would say the opposite about the same
    # data. `none` -> the total is withheld; `partial` -> it is a floor.
    #
    # Named for what it counts. It certifies that every session was measured,
    # never that each one's four counters are complete — see
    # `_CACHE_ACCOUNTING` for the half this table cannot answer.
    measured = sum(int(g.get("measured_sessions") or 0) for g in by_model)
    sessions_seen = sum(int(g.get("sessions") or 0) for g in by_model)
    unpriced_models = sorted(
        {g.get("model") for g in priced if g.get("measured_sessions") and not resolve_price_key(g.get("model"))},
        key=lambda m: (m is not None, m or ""),
    )
    basis_counts = (
        repo.sessions_cost_basis_counts(filters, unpriced_models)
        if unpriced_models or any(g.get("basis") == _COST_BASIS_PER_MODEL for g in priced)
        else {"per_model_sessions": 0, "default_priced_sessions": 0}
    )
    default_priced = basis_counts["default_priced_sessions"]
    per_model_sessions = basis_counts["per_model_sessions"]
    window_basis = _window_cost_basis(measured, default_priced, per_model_sessions)
    if cost_total is None:
        window_basis = "unavailable"
    unmeasured = max(sessions_seen - measured, 0)
    coverage = "complete" if not unmeasured else ("partial" if measured else "none")

    # The trend, the spread and the failing tools ride along with the
    # aggregate rather than living behind their own endpoints: the page draws
    # them in one render, and two round trips for one view is a slower page
    # and a second chance for the halves to disagree about the window. Same
    # reasoning as `/api/admin/session-analysis/summary`.
    trend = _trend_points(
        repo.sessions_bucketed_series(filters, unit=trend_unit),
        priced=priced,
        # The window the caller asked for, so a quiet period is drawn as a
        # quiet period rather than skipped — the same closed interval the
        # four reads above share.
        since=since,
        until=filters["until"],
        unit=trend_unit,
    )
    percentiles = repo.sessions_duration_percentiles(filters)
    failing_tools = [
        dict(t, rate=round(t["errors"] / t["invocations"], 4) if t["invocations"] else 0.0)
        for t in repo.sessions_failing_tools(filters, limit=5)
    ]

    if username:
        audit_filtered_read(
            user,
            "admin.sessions_kpis",
            {
                "username": username,
                "window_minutes": since_minutes,
                "model": model,
                "only_errors": only_errors,
                "source": source,
                "outcome": outcome,
                "category": category,
                "tag": tag,
                "review": review,
                "rating": rating,
                "anchor": anchor,
            },
            text_filter=q,
        )
    return {
        "sessions_total": k["sessions_total"],
        "distinct_users": k["distinct_users"],
        "error_sessions": k["error_sessions"],
        "tool_calls_total": tool_calls_total,
        "tool_errors_total": k["tool_errors_total"],
        "tool_error_rate": round(error_rate, 4),
        "tokens_total": tokens_total,
        "cost_usd_total": None if coverage == "none" or cost_total is None else round(cost_total, 6),
        "session_coverage": coverage,
        "measured_sessions": measured,
        "unmeasured_sessions": unmeasured,
        "cost_basis": window_basis,
        "default_priced_sessions": default_priced,
        "per_model_sessions": per_model_sessions,
        "cache_accounting": _CACHE_ACCOUNTING,
        "duration_seconds": percentiles,
        "trend": {"bucket": trend_unit, "points": trend},
        "failing_tools": failing_tools,
    }


@router.get("/facets", response_model=SessionFacetsResponse)
def facets(
    since_minutes: int = Query(default=10080, ge=1, le=525600),
    anchor: str = Query(default="uploaded", pattern="^(started|uploaded)$"),
    _user: dict = Depends(require_transcript_access),
):
    """Dropdown options for the listing — windowed on the listing's OWN
    anchor (arrival by default), so a value can never be missing from a
    dropdown while its sessions are in the table below it."""
    since = _window_since(since_minutes)
    facets = usage_repo().sessions_facets(since, anchor=anchor)
    # Tags come from the data, not a fixed vocabulary: one somebody invented
    # yesterday should be offered, one nobody uses should not. Deliberately
    # NOT windowed — a tag is a standing label on a session, and hiding it
    # because its sessions fell out of the window would make the filter
    # blink in and out as the operator changes the window.
    store = _annotation_store()
    facets["tags"] = []
    # An empty vocabulary and an unreadable one look identical on the wire,
    # and they are different answers: "nobody has tagged anything" invites
    # tagging something, while "we could not read the tags" means the
    # filter below it is not to be trusted. The page rebuilds its dropdown
    # from this list, so without the marker a blip would also wipe the
    # options it already had.
    facets["tags_read_failed"] = False
    if store is not None:
        try:
            facets["tags"] = store.known_tags()
        except Exception:
            logger.exception("sessions facets: reading the tag vocabulary failed")
            facets["tags_read_failed"] = True
    return facets


# ---------------------------------------------------------------------------
# PUT/DELETE /api/admin/sessions/{username}/{session_file}/annotation
# ---------------------------------------------------------------------------


def _annotation_for_response(row: dict | None) -> dict | None:
    if not row:
        return None
    return {**row, "updated_at": _iso(row.get("updated_at")), "created_at": _iso(row.get("created_at"))}


def _parse_version(expected: str) -> datetime | None:
    """The caller's claimed version as a datetime, or None if unparseable.

    Only parses. Whether it is still the stored version is decided by the
    write itself — a comparison made here would be a read-then-write, and
    two callers can both pass one before either commits.
    """
    try:
        wanted = datetime.fromisoformat(str(expected))
    except (TypeError, ValueError):
        return None
    return wanted.replace(tzinfo=UTC) if wanted.tzinfo is None else wanted


def _annotation_key(username: str, session_file: str, *, store: Any | None = None, indexed_only: bool = False) -> str:
    """`<dir>/<file>.jsonl` — the listing's own key — from two URL segments.

    The `{username}` segment is whatever the caller had: the on-disk
    DIRECTORY (what the page sends), or the display e-mail (what an operator
    copies out of `agnes admin sessions list`, and what the transcript and
    download routes already accept). The listing's key is always the
    directory, so concatenating the segment verbatim filed an e-mail-keyed
    annotation that could never join to a row — stored, acknowledged, and
    invisible forever.

    It resolves through the same `_resolve_dir_candidates` mapping the
    transcript route uses, then picks, in order:

    1. a candidate that ALREADY has an annotation, so re-annotating one
       session by another spelling updates that row instead of forking a
       second one;
    2. a candidate whose transcript is on disk — the ordinary case;
    3. the segment as typed, because an annotation may outlive the file a
       retention prune removed, and requiring the transcript to still exist
       would deny a note to exactly the sessions somebody most wants to
       leave one on.

    Validated, not trusted: every candidate passes the same allowlists the
    transcript viewer applies before it can become part of a key. `.` and
    `..` clear the character allowlist (dots are legal in a directory name)
    and mean something else entirely; nothing here touches the filesystem to
    BUILD the key, so the `resolve()`/`relative_to()` guard the transcript
    viewer relies on has no equivalent — the explicit check below is it.
    """
    if not _SESSION_FILE_RE.match(session_file):
        raise HTTPException(status_code=400, detail="invalid session_file")

    candidates = [
        name for name in _resolve_dir_candidates(username) if _USERNAME_RE.match(name) and name.strip(".") != ""
    ]
    if not candidates:
        raise HTTPException(status_code=400, detail="invalid session directory")

    if indexed_only:
        sessions = usage_repo()
        candidates = [name for name in candidates if sessions.get_session_summary(f"{name}/{session_file}")]
        if not candidates:
            raise HTTPException(status_code=404, detail="session not found")

    if store is not None and len(candidates) > 1:
        for name in candidates:
            try:
                if store.get(f"{name}/{session_file}"):
                    return f"{name}/{session_file}"
            except Exception:
                logger.exception("annotation key: reading an existing annotation failed")
                break

    for name in candidates:
        if (_session_data_dir() / name / session_file).is_file():
            return f"{name}/{session_file}"

    return f"{candidates[0]}/{session_file}"


@router.put("/{username}/{session_file}/annotation", response_model=SessionAnnotation)
def put_annotation(
    username: str,
    session_file: str,
    body: dict = Body(default_factory=dict),
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
):
    """Set what a human thinks of this session. Partial by design.

    Only the fields present in the body are written: rating a session must
    not silently drop the tags somebody else put there. `null` is a value —
    it CLEARS that field — which is why "absent" and "null" cannot mean the
    same thing here.

    `session_annotations` is Postgres-only (A3); on the frozen DuckDB
    backend this answers the typed `501` rather than pretending to store
    something.
    """
    store = session_annotations_repo()  # raises RequiresPostgresBackend -> 501
    key = _annotation_key(username, session_file, store=store, indexed_only=True)

    # Optimistic concurrency, opt-in: a caller that read the row first may
    # say which version it edited, and a write onto a NEWER one is refused
    # rather than applied.
    #
    # Partial writes already keep two reviewers editing DIFFERENT fields out
    # of each other's way. What they cannot help with is the same field
    # twice — and "the reviewer's note is gone, check the audit log" is a
    # poor answer for the one surface on this page whose entire content is
    # somebody's considered opinion. A client that did not read first sends
    # nothing and keeps last-write-wins, which is the right default for a
    # one-shot `agnes admin sessions annotate`.
    # Two shapes, because "expect this version" cannot express "expect
    # nothing". Without the second, the FIRST write races unchecked: two
    # reviewers open an unannotated session, both have no version to
    # assert, and the later save silently replaces the earlier one — which
    # is precisely the case the dialog hits most often, since most sessions
    # have no annotation yet.
    # The assertion travels WITH the write. Checking first and writing
    # second leaves a window in which two saves both read the same version,
    # both decide they are safe, and the second silently overwrites the
    # first — the loss the assertion exists to prevent. Both conditions are
    # evaluated by the statement itself (see `AnnotationVersionMismatch`).
    #
    # Two shapes, because "expect this version" cannot express "expect
    # nothing". Without the second, the FIRST write races unchecked, which
    # is the common case rather than the exotic one: most sessions have no
    # annotation yet.
    # PRESENCE, not truthiness. A caller that sent the field made an
    # assertion, and `""` or `null` is a MALFORMED assertion rather than an
    # absent one. Reading it as `if expected_raw` collapsed the two, so a
    # client that serialized its version wrong got an unconditional write
    # answered `200` — precisely the overwrite the assertion exists to
    # prevent, and silent.
    # BOTH assertions follow that rule, not just the version. `bool(...)`
    # turned a malformed `expect_absent` — `null`, `0`, `""`, `[]` — into
    # `False`, which is indistinguishable from not asserting anything. Two
    # reviewers open an unannotated session, A saves, B's client sends
    # `"expect_absent": null`, and B replaces A's note with a `200`.
    if "expect_absent" in body and not isinstance(body["expect_absent"], bool):
        raise HTTPException(status_code=422, detail="expect_absent must be true or false")
    expect_absent = body.get("expect_absent") is True
    asserted_version = "expected_updated_at" in body
    expected_at: datetime | None = None
    if asserted_version and expect_absent:
        # Two different claims about the same row. Preferring one silently
        # discards the other, which is the same failure in a new costume.
        raise HTTPException(
            status_code=422,
            detail="send expect_absent or expected_updated_at, not both — they assert different things",
        )
    if asserted_version:
        expected_at = _parse_version(body["expected_updated_at"])
        if expected_at is None:
            raise HTTPException(status_code=422, detail="expected_updated_at must be an ISO 8601 timestamp")

    fields: dict[str, Any] = {}
    if "tags" in body:
        tags = body["tags"]
        if tags is not None and not isinstance(tags, list):
            raise HTTPException(status_code=422, detail="tags must be a list of strings")
        tags = tags or []
        if any(not isinstance(t, str) for t in tags):
            raise HTTPException(status_code=422, detail="tags must be a list of strings")
        if len(tags) > MAX_TAGS:
            raise HTTPException(status_code=422, detail=f"at most {MAX_TAGS} tags")
        # Normalize FIRST, then judge the result. Trimming, lowercasing and
        # de-duplicating are lossless — the caller meant the same tag either
        # way — but lowercasing is not length-preserving in Unicode (`İ`
        # becomes two code points), so validating the raw string let a tag
        # pass the check and still be truncated in storage. Checking the
        # normalized value is what makes "reject or honor" true rather than
        # nearly true; the repository's own normalization is idempotent, so
        # what is stored is exactly what was validated here.
        normalized = canonical_tags(tags)
        for t in normalized:
            if len(t) > MAX_TAG_LENGTH:
                raise HTTPException(
                    status_code=422,
                    detail=f"tag exceeds {MAX_TAG_LENGTH} characters once normalized: {t[:50]}",
                )
        fields["tags"] = normalized
    if "note" in body:
        note = body["note"]
        if note is not None and not isinstance(note, str):
            raise HTTPException(status_code=422, detail="note must be a string")
        if isinstance(note, str) and len(note) > MAX_NOTE_LENGTH:
            raise HTTPException(status_code=422, detail=f"note exceeds {MAX_NOTE_LENGTH} characters")
        fields["note"] = note
    if "review_state" in body:
        state = body["review_state"]
        if state not in (None, "", *REVIEW_STATES):
            raise HTTPException(status_code=422, detail=f"review_state must be one of {REVIEW_STATES}")
        fields["review_state"] = state
    if "rating" in body:
        rating = body["rating"]
        if rating not in (None, "", *RATINGS):
            raise HTTPException(status_code=422, detail=f"rating must be one of {RATINGS}")
        fields["rating"] = rating
    if not fields:
        raise HTTPException(status_code=422, detail="nothing to set: send tags, note, review_state or rating")

    try:
        saved = store.upsert(
            key,
            actor_id=user.get("id"),
            actor_email=user.get("email"),
            expected_updated_at=expected_at,
            expect_absent=expect_absent,
            **fields,
        )
    except AnnotationVersionMismatch:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "annotation_changed",
                "message": "Somebody else changed this annotation while you had it open.",
                "current": _annotation_for_response(store.get(key)),
            },
        ) from None
    log_safe(
        user_id=user.get("id"),
        action="admin.session_annotated",
        resource=f"sessions/{key}",
        params={"fields": sorted(fields), "review_state": saved.get("review_state"), "rating": saved.get("rating")},
    )
    return {**saved, "updated_at": _iso(saved.get("updated_at")), "created_at": _iso(saved.get("created_at"))}


@router.delete("/{username}/{session_file}/annotation", status_code=204)
def delete_annotation(
    username: str,
    session_file: str,
    expected_updated_at: str | None = Query(
        default=None,
        description="Only delete if this is still the stored version — the DELETE half of the "
        "same contract `PUT` offers. Omit to delete unconditionally.",
    ),
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> Response:
    """Remove the annotation entirely — not the same as clearing its fields.

    A row with every field empty still says "somebody looked at this and
    decided nothing"; deleting it says nobody has been here.

    Takes the same optional version assertion the write does, for the same
    reason: a dialog opened before somebody else wrote should not be able
    to delete what they wrote. A caller that asserts nothing still deletes
    unconditionally — `agnes admin sessions annotate --remove` is a
    deliberate act, not a stale form.
    """
    store = session_annotations_repo()
    key = _annotation_key(username, session_file, store=store)
    # Same presence-not-truthiness rule as the write above: `?expected_updated_at=`
    # is a malformed assertion, and reading it as falsy turned it into an
    # unconditional delete.
    expected_at: datetime | None = None
    if expected_updated_at is not None:
        expected_at = _parse_version(expected_updated_at)
        if expected_at is None:
            raise HTTPException(status_code=422, detail="expected_updated_at must be an ISO 8601 timestamp")
    try:
        # Same contract as the write, and for the same reason: the predicate
        # rides inside the DELETE rather than in a read before it.
        removed = store.delete(key, expected_updated_at=expected_at)
    except AnnotationVersionMismatch:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "annotation_changed",
                "message": "Somebody else changed this annotation while you had it open.",
                "current": _annotation_for_response(store.get(key)),
            },
        ) from None
    log_safe(
        user_id=user.get("id"),
        action="admin.session_annotation_cleared",
        resource=f"sessions/{key}",
        # Whether there was anything to remove belongs in the audit row, not
        # in a body: a DELETE answers 204 here (tests/test_api_design_rules.py),
        # and "already gone" is success either way.
        params={"existed": removed},
    )
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Saved views — a named filter set, per user
# ---------------------------------------------------------------------------
#
# Its own table rather than a scope inside the audit page's
# `user_observability_views`: that table has one `UNIQUE (user_id, name)`
# namespace, so encoding the page in the name makes an audit view somebody
# already called `sessions:Failed` and a sessions view called `Failed` the
# same row — and the second save replaces the first. See
# ``src/models/session_saved_views.py``.


#: The filter keys a saved view may carry — the page's own state, minus
#: `offset`. An allowlist rather than "store whatever arrives": a view holding
#: a key nothing applies is invisible until somebody notices the results do
#: not match the name, which is precisely the failure saved views exist to
#: remove. `tests/test_admin_sessions_saved_view_page.py` pins this list
#: against the page's `VIEW_KEYS` and against the query the page actually
#: sends, so a filter cannot be advertised here and dropped there.
SAVED_VIEW_KEYS: tuple[str, ...] = (
    "window",
    "anchor",
    "username",
    "model",
    "source",
    "outcome",
    "review",
    "tag",
    "rating",
    "only_errors",
    "q",
    "sort",
)


#: What each saved key may hold. Mirrors `/list`'s own `Query(pattern=...)`
#: validation, and `tests/test_admin_sessions_saved_view_page.py` asserts the
#: two stay in step. Validated on the way IN rather than on the way out: an
#: unvalidated value reaches the list request unchanged, `/list` answers 422,
#: and every loader on the page swallows that — so a single bad view leaves
#: the page on "Loading…" with nothing saying why. The same reasoning the
#: page's own URL whitelist already uses for a hand-edited link.
_SAVED_VIEW_ENUMS: dict[str, tuple[str, ...]] = {
    "anchor": ("started", "uploaded"),
    "source": SESSION_SOURCES,
    "outcome": ("succeeded", "failed", "unknown"),
    "review": ("needs_review", "reviewed", "unreviewed"),
    "rating": RATINGS,
}


def _validate_view_query(query: dict) -> None:
    """Refuse a filter set the page could not apply. Raises 422."""
    unknown = sorted(k for k in query if k not in SAVED_VIEW_KEYS)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"unsupported filter(s) in query: {', '.join(unknown)}",
        )
    for key, allowed in _SAVED_VIEW_ENUMS.items():
        if key in query and query[key] not in allowed:
            raise HTTPException(
                status_code=422,
                detail=f"{key} must be one of: {', '.join(allowed)}",
            )
    if "window" in query:
        window = query["window"]
        if not isinstance(window, int) or isinstance(window, bool) or not (1 <= window <= 525600):
            raise HTTPException(status_code=422, detail="window must be a number of minutes between 1 and 525600")
    if "only_errors" in query and not isinstance(query["only_errors"], bool):
        raise HTTPException(status_code=422, detail="only_errors must be true or false")
    for key in ("username", "model", "tag", "q"):
        if key in query and not isinstance(query[key], str):
            raise HTTPException(status_code=422, detail=f"{key} must be a string")
    if "tag" in query and len(query["tag"]) > MAX_TAG_LENGTH:
        raise HTTPException(status_code=422, detail=f"tag must be at most {MAX_TAG_LENGTH} characters")
    if "q" in query:
        # `/search` bounds the term at both ends. A view carrying something
        # outside that stores cleanly and then 422s the moment anybody
        # applies it — the same read-refuses-what-the-write-accepted shape
        # the tag filter had, in a different place.
        term = query["q"]
        if not isinstance(term, str):
            raise HTTPException(status_code=422, detail="q must be a string")
        if not (MIN_SEARCH_TERM_LENGTH <= len(term) <= MAX_SEARCH_TERM_LENGTH):
            raise HTTPException(
                status_code=422,
                detail=f"q must be between {MIN_SEARCH_TERM_LENGTH} and "
                f"{MAX_SEARCH_TERM_LENGTH} characters, the range /search accepts",
            )
    if "sort" in query:
        sort = query["sort"]
        column, _, direction = str(sort).partition(":")
        # A sort the repository does not know silently falls back to
        # `started_at`, so an unchecked one gives a view a name it does not
        # keep rather than an error anybody would see.
        if column not in SESSION_SORT_KEYS or direction not in SESSION_SORT_DIRECTIONS:
            raise HTTPException(
                status_code=422,
                detail=f"sort must be one of {', '.join(sorted(SESSION_SORT_KEYS))} with :asc or :desc",
            )


def _view_for_response(row: dict) -> dict:
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "query": row.get("query") or {},
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


@router.get("/views", response_model=SessionSavedViewsResponse)
def list_views(user: dict = Depends(require_transcript_access)):
    """This caller's saved filter sets, by name.

    `session_saved_views` is Postgres-only (A3), so a DuckDB-backed instance
    answers the typed `501` and the page hides the control — the same way it
    hides the annotation filters it cannot serve.
    """
    store = session_saved_views_repo()  # raises RequiresPostgresBackend -> 501
    return {"views": [_view_for_response(v) for v in store.list_for_user(user.get("id") or "")]}


@router.post("/views", response_model=SessionSavedView)
def save_view(
    body: dict = Body(default_factory=dict),
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
):
    """Save the current filter set under a name, replacing one of the same name.

    Saving over a name is deliberate: the operator who types a name they
    already used means "make this the view I meant", and a second `Failed`
    the dropdown cannot tell apart would be worse than an overwrite.
    """
    store = session_saved_views_repo()
    # Type first, then content: every other field here is type-checked, and
    # `.strip()` on a truthy non-string raises — a malformed body answered
    # 500 where it should answer 422.
    raw_name = body.get("name")
    if raw_name is not None and not isinstance(raw_name, str):
        raise HTTPException(status_code=422, detail="name must be a string")
    name = (raw_name or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="name is required")
    if len(name) > MAX_VIEW_NAME_LENGTH:
        raise HTTPException(status_code=422, detail=f"name must be at most {MAX_VIEW_NAME_LENGTH} characters")
    query = body.get("query")
    if query is None:
        query = {}
    if not isinstance(query, dict):
        raise HTTPException(status_code=422, detail="query must be an object")
    # Only keys the page can actually apply, holding only values it can
    # apply them with. A view carrying `offset` or an invented key would
    # silently do nothing on load, which is the failure mode saved views
    # exist to remove.
    _validate_view_query(query)
    try:
        saved = store.upsert(user.get("id") or "", name, query, limit=MAX_VIEWS_PER_USER)
    except SavedViewLimitReached:
        raise HTTPException(
            status_code=409,
            detail=f"you already have {MAX_VIEWS_PER_USER} saved views; delete one before adding another",
        ) from None
    log_safe(
        user_id=user.get("id"),
        action="admin.session_view_saved",
        resource=f"session_views/{saved.get('id')}",
        params={"name": name, "filters": sorted(query)},
    )
    return _view_for_response(saved)


@router.delete("/views/{view_id}", status_code=204)
def delete_view(
    view_id: str,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> Response:
    """Drop one of this caller's saved views."""
    store = session_saved_views_repo()
    removed = store.delete(user.get("id") or "", view_id)
    log_safe(
        user_id=user.get("id"),
        action="admin.session_view_deleted",
        resource=f"session_views/{view_id}",
        params={"existed": removed},
    )
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Transcript viewer
# ---------------------------------------------------------------------------

# Username constraint. The segment is normally the on-disk session DIRECTORY
# name, but `/list` reports `username` as the display e-mail (v60) and that is
# the string an operator copies out of `agnes admin sessions list` — so `@` and
# `+` are in the class and `_resolve_dir_candidates` maps an e-mail onto the
# real directory. Neither character is a path separator on any platform, and
# neither is what keeps the path contained: `..` matched this class before the
# widening too, and is refused by the ``resolve()``/``relative_to(root)`` guard
# in `_resolve_session_target` below. `/`, `\` and NUL stay out of the class.
import re as _re

_USERNAME_RE = _re.compile(r"^[A-Za-z0-9._@+-]{1,200}$")

# A web-chat session's exported jsonl is always named this way
# (app/chat/session_export.py::export_chat_session_jsonl) — matching the
# filename here is what lets the transcript route tell "not exported yet"
# apart from "never had a transcript at all" (see `_chat_id_from_session_file`
# and its one caller below). A legacy CLI-collector filename never matches,
# so it is entirely unaffected — no chat lookaside, no on-demand export.
_CHAT_SESSION_FILE_RE = _re.compile(r"^chat-(?P<chat_id>.+)\.jsonl$")


def _chat_id_from_session_file(session_file: str) -> str | None:
    m = _CHAT_SESSION_FILE_RE.match(session_file)
    return m.group("chat_id") if m else None


_TRANSCRIPT_WITHHELD = {
    "code": "transcript_withheld",
    "message": "This conversation is private to its owner (it read their Personal Knowledge Repository or was "
    "made private), so its messages are not shown to admins. It is listed so you know it exists.",
}


def _repository_withheld(session_file: str | None) -> bool:
    from src.source_access.session_audience import withheld_from_admins

    chat_id = _chat_id_from_session_file((session_file or "").rsplit("/", 1)[-1])
    return chat_id is not None and withheld_from_admins(chat_id)


_TRANSCRIPT_RESTRICTED = {
    "code": "transcript_restricted",
    "message": "Session analysis marked this session as sensitive, so only a super admin can read its messages.",
}

_TRANSCRIPT_PENDING = {
    "code": "transcript_pending",
    "message": "Session analysis has not checked this session for sensitive content yet, so its messages are "
    "not shown.",
}

_TRANSCRIPT_PRIVATE = {
    "code": "transcript_private",
    "message": "Its owner marked this session private, so its messages are not shown to admins.",
}


def _private_upload(session_dir: str, turns: list[dict]) -> bool:
    from services.session_pipeline.lib import thread_id_of
    from services.session_pipeline.runner import resolve_user_id
    from services.session_processors.telemetry_merge import marked_private

    return marked_private(resolve_user_id(session_dir), [thread_id_of(turns)])


def _attach_sensitivity(rows: list[dict], user: dict) -> set[str]:
    from app.auth.session_sensitivity import listing_visibilities, sensitivity_on, visibility

    keys = {str(row["session_file"]): _facet_key(row) for row in rows if row.get("session_file")}
    views = {
        source: listing_visibilities(
            user,
            source,
            {
                key[1]: str(row.get("user_id") or "") or None
                for row in rows
                if (key := keys.get(str(row.get("session_file") or ""))) and key[0] == source
            },
        )
        for source in ("analyst", "chat")
    }
    partial: set[str] = set()
    on = sensitivity_on()
    for row in rows:
        key = keys.get(str(row.get("session_file") or ""))
        if not key and on and row.get("session_file"):
            if visibility(user, "analyst", None, owner_id=str(row.get("user_id") or "") or None).kind == "none":
                row["sensitivity"] = "pending"
                row["content_hidden"] = True
                row["outcome"] = None
            continue
        if not key or key[1] not in views.get(key[0], {}):
            continue
        label, vis = views[key[0]][key[1]]
        row["sensitivity"] = label
        if vis.kind == "none":
            row["content_hidden"] = True
            row["outcome"] = None
        elif not vis.owner:
            partial.add(str(row["session_file"]))
    return partial


def _visible_hit(row: dict, q: str, user: dict, budget: int) -> tuple[tuple[str, str | None] | None, int, bool]:
    from app.auth.session_sensitivity import sensitivity_on
    from services.session_pipeline.lib import parse_jsonl
    from src.session_sensitivity.projection import PLACEHOLDER

    session_dir, _, name = str(row.get("session_file") or "").partition("/")
    if row.get("origin"):
        turns = _stored_session_turns(session_dir, name)
        read = len(_ndjson(turns or []))
    else:
        path = _search_path(str(row.get("session_file") or ""))
        read = path.stat().st_size if path is not None and path.is_file() else 0
        if read > budget:
            return None, 0, True
        turns = parse_jsonl(path) if read else None
    if not turns:
        return None, read, False
    try:
        vis, turns = _visible_upload(session_dir, turns, user, name, stored=bool(row.get("origin")))
    except HTTPException:
        return None, read, False
    read += vis.read_bytes if sensitivity_on() else 0
    return search_turns(turns, q, ignore=(PLACEHOLDER,)), read, False


def _restricted_files(rows: list[dict]) -> set[str]:
    return {str(row["session_file"]) for row in rows if row.get("content_hidden") and row.get("session_file")}


def _visible_upload(
    session_dir: str, turns: list[dict], user: dict, name: str, *, stored: bool = False
) -> tuple[Any, list[dict]]:
    from app.auth.session_sensitivity import FULL, project, sensitivity_on, visibility, visible_turns

    if not sensitivity_on():
        return FULL, turns
    from services.session_pipeline.lib import thread_id_of
    from services.session_pipeline.runner import resolve_user_id
    from src.session_telemetry.stored import projected_stored_turns

    owner = resolve_user_id(session_dir)
    if stored:
        vis = visibility(user, "analyst", thread_id_of(turns), owner_id=owner, via="admin_sessions")
        session = find_stored_session(f"{session_dir}/{name}")
        if vis.kind != "none" and not vis.whole:
            vis, turns = project(vis, projected_stored_turns(session, vis.checked) if session else None)
        visible = turns
    else:
        vis, visible = visible_turns(user, turns, owner_id=owner, via="admin_sessions", name=name)
    if vis.kind == "none":
        raise HTTPException(
            status_code=403,
            detail=_TRANSCRIPT_PENDING if vis.reason in ("pending", "unchecked_tail") else _TRANSCRIPT_RESTRICTED,
        )
    return vis, visible


def _ndjson(turns: list[dict]) -> bytes:
    return "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in turns).encode("utf-8")


def _private_files(rows: list[dict]) -> set[str]:
    from src.repositories import RequiresPostgresBackend, client_sessions_repo

    pairs = {
        str(row["session_file"]): (str(row.get("user_id") or ""), str(row.get("session_id") or ""))
        for row in rows
        if row.get("session_file") and not row.get("origin")
    }
    try:
        marked = client_sessions_repo().private_pairs(list(pairs.values()))
    except RequiresPostgresBackend:
        return set()
    return {name for name, pair in pairs.items() if pair in marked}


def _withheld_chat_files(rows: list[dict]) -> set[str]:
    from src.source_access.session_audience import withheld_from_admins_ids

    by_chat = {}
    for row in rows:
        name = str(row.get("session_file") or "")
        chat_id = _chat_id_from_session_file(name.rsplit("/", 1)[-1])
        if chat_id is not None:
            by_chat[chat_id] = name
    touched = withheld_from_admins_ids(list(by_chat))
    return {name for chat_id, name in by_chat.items() if chat_id in touched}


def _resolve_dir_candidates(username: str) -> list[str]:
    """URL ``{username}`` segment → on-disk directory names to try, in order.

    The two ingestion paths name their directory differently — ``users.id``
    (upload API, chat export) or the e-mail local-part (legacy collector) —
    and neither is the display e-mail the listing shows. Same pair
    ``admin_user_sessions._user_session_dirs`` scans; resolved here so the
    only identity a caller can actually see is a usable path segment.

    The segment itself is always tried first (that is what the web UI sends
    as ``session_dir``); the derived names are appended, never substituted.
    """
    names = [username]
    if "@" in username:
        local_part = username.split("@", 1)[0]
        if local_part:
            names.append(local_part)
        try:
            row = users_repo().get_by_email_ci(username)
        except Exception:
            logger.debug("session path: user lookup failed for %r", username, exc_info=True)
            row = None
        if row and row.get("id"):
            names.append(str(row["id"]))
    return list(dict.fromkeys(names))


def _resolve_session_target(username: str, session_file: str) -> tuple[str, Path]:
    """Resolve a session jsonl to ``(on-disk dir name, path)``, guarded.

    1. Both segments must match the allowlist regex; rejects `/`, NUL, etc.
    2. Every candidate directory — including the ones derived from an e-mail,
       which are re-validated against the same regex — is joined and then
       ``resolve().relative_to(root)``-checked, so no `..` and no symlink can
       move the final path outside the user-sessions root.
    3. The file must end in ``.jsonl`` (``_SESSION_FILE_RE``).

    The directory name is returned alongside the path because rows in
    ``usage_session_summary`` are keyed on ``<dir>/<file>``: a caller who
    passed the e-mail must still get the right summary row.
    """
    if not _USERNAME_RE.match(username):
        raise HTTPException(status_code=400, detail="invalid username")
    if not _SESSION_FILE_RE.match(session_file):
        raise HTTPException(status_code=400, detail="invalid session_file")
    root = _session_data_dir().resolve()
    for idx, name in enumerate(_resolve_dir_candidates(username)):
        if not _USERNAME_RE.match(name):
            # Derived candidates are DB-shaped, not caller-shaped, but they
            # pass the same gate before they may become a path segment.
            continue
        path = (root / name / session_file).resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            if idx == 0:
                # The segment the caller actually typed escaped the root —
                # name it, rather than hiding it behind a 404.
                raise HTTPException(status_code=400, detail="path escape rejected") from exc
            continue
        if path.is_file():
            return name, path
    raise HTTPException(status_code=404, detail="session not found")


def _safe_session_path(username: str, session_file: str) -> Path:
    """``_resolve_session_target`` without the directory name."""
    return _resolve_session_target(username, session_file)[1]


def _flatten_text_content(content: Any) -> str:
    """Tool result `content` is often `list[{type:'text', text:'…'}]`. Flatten
    to a string preserving newlines for readable rendering.

    Returns a string for EVERY input and never raises. Session jsonl reaches
    this function straight out of ``json.loads`` with no schema validation —
    an uploaded transcript may hold ``{"type": "text", "text": 42}`` — and a
    raise here does not merely lose a block: it 500s the whole transcript, so
    one malformed block anywhere in a session makes that session unviewable.
    A block whose text is not a string is dropped; the rest of the tool
    result still renders.

    TODO: replace with ``services.session_pipeline.lib.flatten_text_content``
    (identical contract, one line apart) once #2720 lands that helper on
    main. ``_render_transcript``'s own block walk stays either way — the
    viewer deliberately renders tool_use/tool_result events too, and only
    uses this helper for their text payload.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return ""


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _usage_block(usage: Any) -> dict | None:
    """Map a raw ``message.usage`` onto the viewer's four token kinds, or None
    when it is absent or malformed (same field mapping as
    ``_sum_usage_from_turns``)."""
    if not isinstance(usage, dict) or not usage:
        return None
    out = {}
    for src_key, out_key in (
        ("input_tokens", "input"),
        ("output_tokens", "output"),
        ("cache_read_input_tokens", "cache_read"),
        ("cache_creation_input_tokens", "cache_creation"),
    ):
        v = usage.get(src_key)
        out[out_key] = v if isinstance(v, int) and not isinstance(v, bool) else 0
    return out


def _line_meta(turn: dict) -> dict:
    """Per-line metadata copied onto every event emitted from ``turn``.
    Only well-typed values are copied; anything else is omitted."""
    meta: dict[str, Any] = {}
    parent = _str_or_none(turn.get("parentUuid"))
    if parent:
        meta["parent_uuid"] = parent
    if isinstance(turn.get("isSidechain"), bool):
        meta["is_sidechain"] = turn["isSidechain"]
    if turn.get("isMeta") is True:
        meta["is_meta"] = True
    if turn.get("type") == "assistant":
        msg = turn.get("message") or {}
        if isinstance(msg, dict):
            for src, dst in (("model", "model"), ("id", "message_id"), ("stop_reason", "stop_reason")):
                v = _str_or_none(msg.get(src))
                if v:
                    meta[dst] = v
    return meta


def _session_meta(turns: list[dict]) -> dict:
    """Session-level facts for the viewer header: the FIRST line carrying each
    field wins; ``models`` lists distinct assistant models in first-use order.
    Absent fields are omitted rather than null-filled."""
    meta: dict[str, Any] = {}
    models: list[str] = []
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        for src, dst in (
            ("sessionId", "session_id"),
            ("cwd", "cwd"),
            ("gitBranch", "git_branch"),
            ("version", "cli_version"),
        ):
            if dst not in meta:
                v = _str_or_none(turn.get(src))
                if v:
                    meta[dst] = v
        if turn.get("type") == "assistant":
            msg = turn.get("message") or {}
            model = _str_or_none(msg.get("model")) if isinstance(msg, dict) else None
            if model and model not in models:
                models.append(model)
    if models:
        meta["models"] = models
    return meta


def _is_turn_start_line(turn: dict) -> bool:
    """A real user message opens a turn: tool-result echoes and injected
    ``isMeta`` lines (slash-command caveats) do not. MIRRORED by
    ``isTurnStart`` in static/js/session_transcript_model.js — the two must
    agree, and tests/test_session_transcript_model.py asserts they do."""
    if turn.get("type") != "user" or turn.get("isMeta") is True:
        return False
    msg = turn.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str):
        return bool(content)
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) for b in content)
    return False


def _turn_costs(turns: list[dict], recorded_elsewhere: Collection[str] = (), *, per_call: bool) -> list[dict]:
    """USD cost per turn, priced by ``src.llm_pricing`` so the browser never
    carries its own price table. Usage counts once per ``message.id`` (see
    ``_render_transcript``). ``cost_usd`` is None when the turn has no usage
    or uses a model the price table does not know — an unknown model would
    otherwise be priced at the default tier and read as a measurement."""
    from src.llm_pricing import aggregate_cost_usd, call_cost_usd, resolve_price_key

    price = call_cost_usd if per_call else aggregate_cost_usd

    out: list[dict] = []
    current: dict | None = None
    seen: set[str] = set()
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        if _is_turn_start_line(turn):
            current = {"turn_key": _str_or_none(turn.get("uuid")), "cost": 0.0, "priced": False, "priceable": True}
            out.append(current)
            continue
        if turn.get("type") != "assistant":
            continue
        if current is None:
            current = {"turn_key": "_start", "cost": 0.0, "priced": False, "priceable": True}
            out.append(current)
        msg = turn.get("message") or {}
        if not isinstance(msg, dict):
            continue
        usage = _usage_block(msg.get("usage"))
        if usage is None:
            continue
        # A usage block of all zeros carries no cost; Claude Code writes one on
        # every `<synthetic>` API-error / interrupt message, whose model the
        # price table rightly does not know — it must not void the turn.
        if not any(usage.values()):
            continue
        mid = _str_or_none(msg.get("id")) or f"line:{id(turn)}"
        if mid in seen:
            continue
        seen.add(mid)
        if _str_or_none(turn.get("uuid")) in recorded_elsewhere:
            continue
        model = _str_or_none(msg.get("model"))
        if model in UNPRICED_MODELS:
            current["priceable"] = False
            continue
        if resolve_price_key(model) is None:
            current["priceable"] = False
        current["priced"] = True
        current["cost"] += price(
            model=model,
            input_tokens=usage["input"],
            output_tokens=usage["output"],
            cache_read_tokens=usage["cache_read"],
            cache_creation_tokens=usage["cache_creation"],
        )
    result = []
    for t in out:
        if t["turn_key"] is None:
            continue
        cost = round(t["cost"], 6) if t["priced"] and t["priceable"] else None
        result.append({"turn_key": t["turn_key"], "cost_usd": cost})
    return result


def _render_transcript(turns: list[dict]) -> list[dict]:
    """Flatten a Claude Code session jsonl into a chronological list of
    render-ready event dicts. Each event carries enough context for the UI
    to show role / kind / text / tool-call payload / error flag.

    Three event kinds:
      - ``text``         (role=user|assistant)
      - ``tool_use``     (assistant requested a tool)
      - ``tool_result``  (user-role echo from Claude Code carrying tool output)
    Non-conversational turns (system, summary, file-history-snapshot…) are
    skipped; they're noise for an operator investigating a failure.

    A ``tool_result`` event also carries the ``tool_name`` of the call it
    answers (resolved via ``tool_use_id``) — the raw block only has the id,
    and a result card labeled ``toolu_01Xq…`` gives an operator no way to
    tie the output back to its input.

    Each event also carries its line's metadata (``parent_uuid``,
    ``is_sidechain``, ``is_meta``, and for assistant lines ``model`` /
    ``message_id`` / ``stop_reason``); ``usage`` rides once per message id;
    ``tool_result`` events carry ``duration_ms`` from
    ``toolUseResult.durationMs`` when numeric.
    """
    # First pass: tool_use_id → tool name, so result events can be labeled.
    tool_names: dict[str, str] = {}
    for turn in turns:
        if turn.get("type") != "assistant":
            continue
        content = (turn.get("message", {}) or {}).get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("id"):
                tool_names[block["id"]] = block.get("name") or ""

    events: list[dict] = []
    usage_seen: set[str] = set()
    for turn in turns:
        ttype = turn.get("type")
        if ttype not in ("user", "assistant"):
            continue
        ts = turn.get("timestamp")
        uuid = turn.get("uuid")
        msg = turn.get("message", {}) or {}
        role = msg.get("role") or ttype
        content = msg.get("content")
        meta = _line_meta(turn)

        # Usage belongs to the MESSAGE, not the line: Claude Code writes one
        # assistant message across several lines that repeat the same id and
        # the same usage. Attach it to the first event of the first line of
        # each message id (per line when there is no id), so a client-side sum
        # never double-counts. `id(turn)` is unique for this call's lifetime,
        # during which every turn stays alive.
        usage = _usage_block(msg.get("usage")) if ttype == "assistant" else None
        usage_key = meta.get("message_id") or f"line:{id(turn)}"
        if usage is not None and usage_key in usage_seen:
            usage = None

        duration_ms = None
        tur = turn.get("toolUseResult")
        if isinstance(tur, dict):
            d = tur.get("durationMs")
            if isinstance(d, (int, float)) and not isinstance(d, bool):
                duration_ms = d

        line_events: list[dict] = []
        if isinstance(content, str):
            line_events.append({"kind": "text", "role": role, "text": content, "ts": ts, "uuid": uuid})
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    # Same unvalidated input as _flatten_text_content above. This
                    # branch never raised, it just passed a non-string straight
                    # into an event field the API documents as text (the UI then
                    # renders it by coercion). Drop the block instead.
                    text = block.get("text")
                    if not isinstance(text, str):
                        continue
                    line_events.append({"kind": "text", "role": role, "text": text, "ts": ts, "uuid": uuid})
                elif btype == "tool_use":
                    line_events.append(
                        {
                            "kind": "tool_use",
                            "tool_name": block.get("name"),
                            "input": block.get("input"),
                            "tool_use_id": block.get("id"),
                            "ts": ts,
                            "uuid": uuid,
                        }
                    )
                elif btype == "tool_result":
                    ev = {
                        "kind": "tool_result",
                        "tool_use_id": block.get("tool_use_id"),
                        "tool_name": tool_names.get(block.get("tool_use_id") or "") or None,
                        "is_error": bool(block.get("is_error", False)),
                        "text": _flatten_text_content(block.get("content")),
                        "ts": ts,
                        "uuid": uuid,
                    }
                    if duration_ms is not None:
                        ev["duration_ms"] = duration_ms
                    line_events.append(ev)
        for i, ev in enumerate(line_events):
            ev.update(meta)
            if i == 0 and usage is not None:
                ev["usage"] = usage
        # Mark the message counted only once its usage has actually landed on
        # an event: with extended thinking the FIRST line of a message holds
        # only a thinking block, emits nothing, and must not use the usage up.
        if usage is not None and line_events:
            usage_seen.add(usage_key)
        events.extend(line_events)
    return events


def _count_tools_from_events(events: list[dict]) -> dict:
    """Exact tool-call counters for the transcript being viewed.

    The summary row's ``tool_calls`` comes from the UsageProcessor and can
    lag (fresh upload, pre-v10 semantics that excluded MCP/subagent calls) —
    a header number that disagrees with the tool cards below it reads as a
    bug. Same principle as ``_sum_usage_from_turns`` (TCRD-222): compute it
    inline from the file this request already parsed, so the detail view is
    exact regardless of the processor's tick.

    ``tool_errors`` counts distinct failed calls (by ``tool_use_id``), the
    same one-error-per-call correlation the processor applies.

    ``mcp_calls`` is the MCP slice of ``tool_calls`` (a breakdown, not a
    sibling) — on an MCP-heavy session it explains at a glance why the
    total is what it is.
    """
    tool_calls = sum(1 for e in events if e["kind"] == "tool_use")
    mcp_calls = sum(1 for e in events if e["kind"] == "tool_use" and str(e.get("tool_name") or "").startswith("mcp__"))
    error_ids = {e.get("tool_use_id") for e in events if e["kind"] == "tool_result" and e.get("is_error")}
    return {"tool_calls": tool_calls, "tool_errors": len(error_ids), "mcp_calls": mcp_calls}


@router.get("/{username}/{session_file}/download")
def download(
    username: str,
    session_file: str,
    user: dict = Depends(require_transcript_access),
):
    """Stream a single JSONL straight from disk. Path-safety guarded the
    same way as ``/transcript``. Audit-logged."""
    from fastapi.responses import StreamingResponse

    if _repository_withheld(session_file):
        raise HTTPException(status_code=403, detail=_TRANSCRIPT_WITHHELD)
    try:
        session_dir, path = _resolve_session_target(username, session_file)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        stored_turns = _stored_session_turns(username, session_file)
        if stored_turns is None:
            raise
        vis, stored_turns = _visible_upload(username, stored_turns, user, session_file, stored=True)
        payload = _ndjson(stored_turns)
        log_safe(
            user_id=user.get("id"),
            action="session_download",
            resource=f"{username}/{session_file}",
            params={"bytes": len(payload)},
        )
        return Response(
            content=payload,
            media_type="application/x-ndjson",
            headers=_download_headers(session_file, vis),
        )

    from services.session_pipeline.lib import parse_jsonl

    download_turns = parse_jsonl(path)
    if _private_upload(session_dir, download_turns):
        raise HTTPException(status_code=403, detail=_TRANSCRIPT_PRIVATE)
    vis, download_turns = _visible_upload(session_dir, download_turns, user, session_file)
    if vis.kind == "partial" or not vis.raw:
        payload = _ndjson(download_turns)
        log_safe(
            user_id=user.get("id"),
            action="session_download",
            resource=f"{session_dir}/{session_file}",
            params={"bytes": len(payload)},
        )
        return Response(
            content=payload, media_type="application/x-ndjson", headers=_download_headers(session_file, vis)
        )

    def _iter():
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(64 * 1024)
                if not chunk:
                    break
                yield chunk

    try:
        audit_repo().log(
            user_id=user.get("id"),
            action="session_download",
            # Resolved directory, not the segment the caller typed: two
            # aliases for one file must audit as the same resource.
            resource=f"{session_dir}/{session_file}",
            params={"bytes": path.stat().st_size},
            result="success",
            # client_kind intentionally omitted (F0 audit-context autofill,
            # Task 1) — this admin read isn't necessarily browser-only.
        )
    except Exception:
        logger.exception("audit_log write failed for session_download")

    return StreamingResponse(
        _iter(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{session_file}"'},
    )


def _download_headers(session_file: str, vis: Any) -> dict[str, str]:
    headers = {"Content-Disposition": f'attachment; filename="{session_file}"'}
    if vis.kind == "partial" and vis.through_key:
        headers["X-Content-Hidden-After"] = vis.through_key
    return headers


def _turns_recorded_under_another_session(turns: list[dict], session_key: str, owner_id: str | None) -> set[str]:
    if not owner_id:
        return set()
    turn_uuids = [usage.turn_uuid for usage in iter_message_usage(turns) if usage.turn_uuid]
    try:
        return usage_turns_repo().turns_recorded_elsewhere(
            session_key, turn_uuids, user_id=owner_id, surface=turn_surface(turns)
        )
    except RequiresPostgresBackend:
        return set()


def _holds_merged_telemetry(session_key: str) -> bool:
    try:
        return client_sessions_repo().find_by_legacy_key(session_key) is not None
    except RequiresPostgresBackend:
        return False


def _merged_tokens(session_key: str, summary: Mapping[str, Any], from_file: dict | None) -> dict | None:
    if not summary or not _holds_merged_telemetry(session_key):
        return from_file
    merged = {
        "input": summary.get("input_tokens") or 0,
        "output": summary.get("output_tokens") or 0,
        "cache_read": summary.get("cache_read_tokens") or 0,
        "cache_creation": summary.get("cache_creation_tokens") or 0,
    }
    merged["total"] = sum(merged.values())
    if from_file is not None and from_file["total"] >= merged["total"]:
        return from_file
    return merged


def _sum_usage_from_turns(turns: list[dict], recorded_elsewhere: Collection[str] = ()) -> dict | None:
    """Sum ``message.usage`` across assistant turns (TCRD-222).

    Same field mapping the UsageProcessor uses (``usage_lib``), computed
    inline from the file this request already parsed — so the detail view is
    exact for the transcript being read, independent of whether the
    processor has ticked yet (a fresh upload's summary row is missing or
    zeroed until it does).

    Returns None when no turn carried a usage block at all: an old-format
    JSONL predates the field, and "we don't know" must not be spelled
    "0 tokens" — a zero reads as a measurement.
    """
    totals = {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0}
    saw_usage = False
    for message_usage in iter_message_usage(turns):
        saw_usage = True
        if message_usage.turn_uuid in recorded_elsewhere:
            continue
        for column, out_key in (
            ("input_tokens", "input"),
            ("output_tokens", "output"),
            ("cache_read_tokens", "cache_read"),
            ("cache_creation_tokens", "cache_creation"),
        ):
            totals[out_key] += message_usage.counts[column]
    if not saw_usage:
        return None
    totals["total"] = sum(totals.values())
    return totals


def _chat_transcript_not_found_detail(freshness: ChatTranscriptFreshness) -> dict:
    """Turn a failed on-demand refresh into an honest, actionable 404 body —
    never a bare "session not found" once we know a chat session by this id
    actually exists. See ``ensure_chat_transcript_current``'s docstring for
    what each ``freshness`` field means.
    """
    if freshness.lookup_failed:
        # We never established whether this session exists, so we must not
        # say it does not — the id may be perfectly good and the store down.
        return {
            "error": "session_lookup_failed",
            "hint": (
                "The session store did not answer, so this is not a statement "
                "about the id. Retry; if it persists, check the server logs "
                "for the lookup failure."
            ),
        }
    if not freshness.session_found:
        return {
            "error": "session_not_found",
            "hint": "No such session. Check the id with `agnes admin sessions list`.",
        }
    if freshness.owner_is_system:
        # Ahead of the flag on purpose: neither "retry shortly" nor "turn
        # `sessions.include_chat` on" is a remedy for this one -- no tick
        # will ever export it, flag or no flag.
        return {
            "error": "chat_transcript_system_identity",
            "hint": (
                f"This session belongs to a system identity {get_instance_brand_short()} runs as itself "
                "(the semantic drafter's auto-draft turns, for one). Its sessions "
                "are not analyst sessions and are never materialized here; the "
                "outcome of an auto-draft is the suggestion it filed for review."
            ),
        }
    if freshness.export_disabled:
        return {
            "error": "chat_transcript_export_disabled",
            "hint": (
                "This instance has `sessions.include_chat` turned off, so chat "
                "sessions are never materialized into a browsable transcript. "
                "An admin can turn it on in instance.yaml."
            ),
        }
    if freshness.retention_expired:
        return {
            "error": "chat_transcript_expired",
            "hint": (
                "This session's last message is older than `retention.session_transcripts_days`, "
                "so its transcript is no longer kept in the session store."
            ),
        }
    if not freshness.message_count:
        return {
            "error": "session_has_no_messages",
            "hint": "This session exists but has no messages yet — there is nothing to show.",
        }
    since = freshness.last_message_at.isoformat() if freshness.last_message_at else "an unknown time"
    return {
        "error": "chat_transcript_not_exported_yet",
        "hint": (
            f"Not exported yet — {freshness.message_count} message(s) pending "
            f"since {since}. Retry shortly, or check server logs if this persists."
        ),
    }


def _serves_the_verified_generation(freshness: ChatTranscriptFreshness, served: str | None) -> bool:
    """True when *served* is the exact transcript ``freshness`` vouches for.

    Both halves have to be present to answer: no recorded digest (a sidecar
    predating it, or one we could not read) and no bytes in hand (the read
    failed) each mean "cannot confirm", which is not the same as a match and
    must never be reported as one.
    """
    if freshness.content_sha256 is None or served is None:
        return False
    from app.chat.session_export import content_digest

    return content_digest(served) == freshness.content_sha256


def _chat_transcript_freshness_note(freshness: ChatTranscriptFreshness | None, *, served: str | None) -> dict:
    """Say, on a transcript we ARE serving, whether we could confirm it is
    the current one.

    ``ensure_chat_transcript_current`` sets ``path`` only when the export is
    known current — it either already was, or was just rewritten. Every
    other outcome can still resolve to a real file on disk: the periodic
    sweep wrote one minutes ago, and messages since then are simply not in
    what the admin is now reading. Serving it is still the right call — in
    the middle of an incident a partial transcript is often the only
    evidence there is — but serving it silently lets a partial record read
    as the whole one, which is the failure this endpoint exists to end.

    ``verified`` is therefore a claim we only make when we checked, and
    ``reason`` names what stopped us when we could not. ``freshness=None``
    means the refresh call itself raised; ``raced`` means we wrote the file
    but a message landed while we were writing it, so a real ``path`` is
    still not a current one; ``export_replaced_while_reading`` means the
    verdict was about a different generation of the file than the bytes in
    *served*, which is why *served* is a required argument -- a verdict
    detached from the content it describes is the failure this whole note
    exists to prevent, not a detail a caller may omit.
    """
    if freshness is not None and freshness.path is not None and not freshness.raced:
        # `path` names a file; the verdict was about one GENERATION of it.
        # *served* is the content this response actually renders, so a
        # verdict is only repeatable if those bytes are the ones that were
        # verified. When they are not, something republished the file
        # between the check and the read, and what we hold may be either
        # newer or (through the narrow generation race in
        # `session_export._already_covered`) older -- unknowable from here,
        # so we serve it and say we could not confirm it.
        if _serves_the_verified_generation(freshness, served):
            return {"verified": True}
        return {
            "verified": False,
            "reason": "export_replaced_while_reading",
            "hint": (
                "This transcript was rewritten between the freshness check "
                "and this read, so what is shown could not be confirmed "
                "current. Reload for a checked copy."
            ),
        }
    if freshness is not None and freshness.raced:
        return {
            "verified": False,
            "reason": "export_raced_a_new_message",
            "hint": (
                "A message landed while this transcript was being exported, so "
                "what is shown is already one or more messages behind. Reload "
                "for a current copy."
            ),
        }
    if freshness is None:
        return {
            "verified": False,
            "reason": "refresh_failed",
            "hint": (
                "Could not check whether this export is current — the refresh "
                "itself failed (see server logs). Newer messages may be missing "
                "from what is shown."
            ),
        }
    if freshness.lookup_failed:
        return {
            "verified": False,
            "reason": "session_lookup_failed",
            "hint": (
                "Could not check whether this export is current — the session "
                "store did not answer. Newer messages may be missing from what "
                "is shown; retry for a verified copy."
            ),
        }
    if not freshness.session_found:
        return {
            "verified": False,
            "reason": "session_not_found",
            "hint": (
                "This file is a historical export — the chat session it came "
                "from no longer exists, so there is nothing left to check it "
                "against."
            ),
        }
    if freshness.owner_is_system:
        # Ahead of the flag: this file stays frozen whatever the flag says.
        return {
            "verified": False,
            "reason": "chat_transcript_system_identity",
            "hint": (
                "This file was exported before sessions of system identities were "
                "kept out of the store. It is frozen: a system identity's session "
                "is never refreshed here, so newer messages are not in it."
            ),
        }
    if freshness.export_disabled:
        return {
            "verified": False,
            "reason": "chat_transcript_export_disabled",
            "hint": (
                "This instance has `sessions.include_chat` turned off, so this "
                "file is frozen at whatever was exported before it was turned "
                "off. Newer messages are not in it."
            ),
        }
    if freshness.retention_expired:
        return {
            "verified": False,
            "reason": "chat_transcript_expired",
            "hint": (
                "This session's last message is older than `retention.session_transcripts_days`. "
                "The file is no longer refreshed and the next retention sweep removes it."
            ),
        }
    return {
        "verified": False,
        "reason": "export_not_written",
        "hint": (
            "Could not bring this export current (see server logs). Newer messages may be missing from what is shown."
        ),
    }


def _str_only(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _number_only(value: Any) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


_LooseStr = Annotated[str | None, BeforeValidator(_str_only)]
_LooseNumber = Annotated[int | float | None, BeforeValidator(_number_only)]


class TranscriptUsage(BaseModel):
    input: int
    output: int
    cache_read: int
    cache_creation: int


class TranscriptTokens(TranscriptUsage):
    total: int


class _TranscriptEventBase(BaseModel):
    ts: _LooseStr = None
    uuid: _LooseStr = None
    parent_uuid: str | None = None
    is_sidechain: bool | None = None
    is_meta: bool | None = None
    model: str | None = None
    message_id: str | None = None
    stop_reason: str | None = None
    usage: TranscriptUsage | None = None


class TranscriptTextEvent(_TranscriptEventBase):
    kind: Literal["text"]
    role: _LooseStr = None
    text: str


class TranscriptToolUseEvent(_TranscriptEventBase):
    kind: Literal["tool_use"]
    tool_name: _LooseStr = None
    input: Any = None
    tool_use_id: _LooseStr = None


class TranscriptToolResultEvent(_TranscriptEventBase):
    kind: Literal["tool_result"]
    tool_use_id: _LooseStr = None
    tool_name: _LooseStr = None
    is_error: bool
    text: str
    duration_ms: _LooseNumber = None


TranscriptEvent = Annotated[
    TranscriptTextEvent | TranscriptToolUseEvent | TranscriptToolResultEvent,
    Field(discriminator="kind"),
]


class TranscriptSummary(BaseModel):
    session_id: _LooseStr = None
    started_at: _LooseStr = None
    ended_at: _LooseStr = None
    active_seconds: _LooseNumber = None
    wall_seconds: _LooseNumber = None
    user_messages: _LooseNumber = None
    assistant_messages: _LooseNumber = None
    tool_calls: _LooseNumber = None
    tool_errors: _LooseNumber = None
    mcp_calls: _LooseNumber = None
    subagent_dispatches: _LooseNumber = None
    primary_model: _LooseStr = None
    input_tokens: _LooseNumber = None
    output_tokens: _LooseNumber = None
    cache_read_tokens: _LooseNumber = None
    cache_creation_tokens: _LooseNumber = None
    user_id: _LooseStr = None


class TranscriptCounts(BaseModel):
    tool_calls: int
    tool_errors: int
    mcp_calls: int


class TranscriptSessionMeta(BaseModel):
    session_id: str | None = None
    cwd: str | None = None
    git_branch: str | None = None
    cli_version: str | None = None
    models: list[str] | None = None


class TranscriptTurnCost(BaseModel):
    turn_key: str
    cost_usd: float | None


class TranscriptFreshness(BaseModel):
    verified: bool
    reason: str | None = None
    hint: str | None = None


class TranscriptResponse(BaseModel):
    username: str
    session_file: str
    summary: TranscriptSummary
    tokens: TranscriptTokens | None
    counts: TranscriptCounts
    events: list[TranscriptEvent]
    session_meta: TranscriptSessionMeta
    turn_costs: list[TranscriptTurnCost]
    freshness: TranscriptFreshness | None = None
    identity_id: str | None = None
    identity_kind: str | None = None
    content_hidden_after: str | None = None


@router.get(
    "/{username}/{session_file}/transcript",
    response_model=TranscriptResponse,
    response_model_exclude_unset=True,
)
def transcript(
    username: str,
    session_file: str,
    user: dict = Depends(require_transcript_access),
):
    # F4 freshness follow-up (measured on a production instance, 2026-09-09):
    # a chat session's jsonl is otherwise only (re-)written by the periodic
    # sweep, which can lag the session's own activity by several minutes. A
    # chat-shaped filename gets brought current here, on demand, before we
    # even try to resolve it on disk — the same idempotent, mtime-guarded
    # work the sweep would do a few minutes later
    # (app/chat/session_export.py::ensure_chat_transcript_current). A
    # non-chat (legacy CLI-collector) filename never matches and is
    # completely unaffected.
    chat_id = _chat_id_from_session_file(session_file)
    chat_freshness = None
    if _repository_withheld(session_file):
        raise HTTPException(status_code=403, detail=_TRANSCRIPT_WITHHELD)
    if chat_id is not None:
        from app.chat.session_export import ensure_chat_transcript_current

        try:
            chat_freshness = ensure_chat_transcript_current(chat_id)
        except Exception:
            logger.warning("on-demand chat transcript refresh failed for %s", chat_id, exc_info=True)

    stored_turns: list[dict] | None = None
    try:
        session_dir, path = _resolve_session_target(username, session_file)
    except HTTPException as exc:
        if exc.status_code == 404 and chat_id is None:
            stored_turns = _stored_session_turns(username, session_file)
        if stored_turns is None:
            if exc.status_code == 404 and chat_freshness is not None:
                status = 503 if chat_freshness.lookup_failed else 404
                raise HTTPException(
                    status_code=status,
                    detail=_chat_transcript_not_found_detail(chat_freshness),
                ) from exc
            raise
        session_dir = username
    if stored_turns is None:
        raw = path.read_text(encoding="utf-8")
        turns = parse_jsonl_text(raw, source=path)
        if _private_upload(session_dir, turns):
            raise HTTPException(status_code=403, detail=_TRANSCRIPT_PRIVATE)
        vis, turns = _visible_upload(session_dir, turns, user, session_file)
        freshness_note = _chat_transcript_freshness_note(chat_freshness, served=raw) if chat_id is not None else None
    else:
        vis, turns = _visible_upload(session_dir, stored_turns, user, session_file, stored=True)
        freshness_note = None

    events = _render_transcript(turns)
    counts = _count_tools_from_events(events)
    session_meta = _session_meta(turns)

    # Summary rows are keyed on `<on-disk dir>/<file>`, so look them up with
    # the RESOLVED directory — a caller who passed the display e-mail would
    # otherwise get a transcript with a silently empty header.
    session_key = f"{session_dir}/{session_file}"
    summary_data = usage_repo().get_session_summary(session_key)
    summary: dict[str, Any] = {}
    if summary_data:
        summary = summary_data
        for k in ("started_at", "ended_at"):
            v = summary.get(k)
            if isinstance(v, datetime):
                summary[k] = v.isoformat()
    recorded_elsewhere = _turns_recorded_under_another_session(turns, session_key, summary.get("user_id"))
    tokens = (
        _sum_usage_from_turns(turns, recorded_elsewhere)
        if stored_turns is not None
        else _merged_tokens(session_key, summary, _sum_usage_from_turns(turns, recorded_elsewhere))
    )
    turn_costs = _turn_costs(
        turns, recorded_elsewhere, per_call=chat_id is None and turn_surface(turns) == PROCESSOR_SURFACE
    )

    # Audit: looking at someone else's transcript is a privacy-sensitive
    # operation; record actor + target + bytes scanned for traceability.
    try:
        audit_repo().log(
            user_id=user.get("id"),
            action="session.transcript_view",
            resource=f"{session_dir}/{session_file}",
            params={"events": len(events)},
            result="success",
            # client_kind intentionally omitted (F0 audit-context autofill,
            # Task 1) — this admin read isn't necessarily browser-only.
        )
    except Exception:
        logger.exception("audit_log write failed for session.transcript_view")

    body: dict[str, Any] = {
        "username": username,
        "session_file": session_file,
        "summary": summary,
        "tokens": tokens,
        "counts": counts,
        "events": events,
        "session_meta": session_meta,
        "turn_costs": turn_costs,
    }
    if freshness_note is not None:
        body["freshness"] = freshness_note
    if vis.kind == "partial":
        body["content_hidden_after"] = vis.through_key
    try:
        owner = client_sessions_repo().owners_by_legacy_key([session_key]).get(session_key) or {}
    except RequiresPostgresBackend:
        owner = {}
    if owner.get("identity_id"):
        body["identity_id"] = owner["identity_id"]
        body["identity_kind"] = owner.get("identity_kind")
    return body
