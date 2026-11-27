"""Unified knowledge search endpoint (K2, #797).

REST surface for ``src.search.unified.unified_search``: resolves the caller's
grant sets fail-closed (collection grants, the corporate memory audience,
``can_access_table``) and fans the query out over Collections chunks, memory
items, and table catalog cards. See the module docstring in
``src/search/unified.py`` for merge semantics.
"""

from __future__ import annotations

import logging
from typing import Any

import duckdb
import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.api.glossary import glossary_term_filter
from app.auth.access import (
    can_access,
    can_access_session,
    require_collection_access,
    require_resource_access,
)
from app.auth.dependencies import _get_db, get_current_user
from app.auth.elevation import admin_reach
from app.auth.read_scope import get_read_scope
from app.auth.session_binding import request_chat_session_id
from app.auth.session_principal import PRINCIPAL_TYPES
from app.file_response import DisconnectAwareFileResponse
from app.library_model import LIBRARY_DISPATCH, library_file_href
from app.resource_types import ResourceType
from src.audit_helpers import client_kind_from_user
from src.corporate_memory.usage import ANALYST_SOURCE, CHAT_SOURCE
from src.ingest.retrieval import SearchQueryTooBroad, SearchResults, retrieval_mode, search_with_meta
from src.rbac import get_accessible_tables
from src.repositories import (
    audit_repo,
    file_corpora_repo,
    resource_grants_repo,
    table_registry_repo,
)
from src.search.unified import unified_search
from src.sharepoint_access import turn_marks
from src.sharepoint_access.dependencies import SubjectKind
from src.sharepoint_access.scope import ReadScope

#: The chunk leg's note for a genuine OUTAGE (#2151). Per-leg-only, unlike
#: collections_search's own dedicated 503/422 — a normal multi-source query
#: should not fail outright over one leg when the other legs can answer.
#:
#: This used to cover the too-broad/capped case as well, on the reasoning
#: that both reduce to "this one leg found nothing". They don't, from the
#: caller's side: "retry shortly" is the right move for an outage and
#: exactly the wrong one for a query whose candidate cap filled, which will
#: fail identically on every retry until the SCOPE or the WORDS change. That
#: case builds its own note at the call site (2026-09).
_CHUNK_LEG_TIMED_OUT_NOTE = (
    "Document search ran out of time matching passages word by word, so the document "
    "results below come from only part of the documents in scope and may be incomplete. "
    "Search documents again with fewer, more distinctive words, or with collections_search "
    "and a path_prefix to narrow to one folder. Other results below are unaffected."
)

_CHUNK_LEG_DEGRADED_NOTE = (
    "Document search is temporarily unavailable for this query; other results below "
    "are unaffected. Retry shortly, or narrow with a specific collection."
)

_MEMORY_LEG_DEGRADED_NOTE = (
    "Corporate Memory search is temporarily unavailable for this query; other results below "
    "are unaffected. Retry shortly."
)

_DECISION_LEG_DEGRADED_NOTE = (
    "Company decision search is temporarily unavailable for this query; other results below "
    "are unaffected. Retry shortly."
)

_NOTE_LEG_DEGRADED_NOTE = (
    "Search of saved notes is temporarily unavailable for this query; other results below are unaffected. "
    "Retry shortly."
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

#: Maps this endpoint's own result taxonomy (``unified_search``'s ``type``:
#: ``chunk | knowledge | table | metric | glossary | plugin``) onto
#: ``app.library_model.LIBRARY_DISPATCH``'s kind vocabulary, for the ones the
#: desktop can open natively in its Library destination (spec §5.9, §3.7
#: surface matrix). Only ``plugin`` is a Library kind today — a document's
#: own page and a table/metric/glossary/knowledge-note page are all browser
#: state, never a native Library screen, so claiming one of them opens
#: natively would land on an empty native screen. A future search result type
#: whose spelling drifts from its Library kind is a one-line addition here,
#: never a string transform at the call site.
_SEARCH_KIND_TO_LIBRARY_KIND: dict[str, str] = {"plugin": "plugin"}

#: The subset of the mapping above whose SOURCE (search) kind is what this
#: guard checks against — the check must compare the same vocabulary the
#: mapping's keys are drawn from, never the mapping's (Library-side) values,
#: or a future non-identity entry (``"agent": "agent_template"``) computes a
#: valid `library_kind` that this frozenset — built from Library-side
#: values — does not contain, and silently degrades to the browser path
#: instead of failing on an actual typo. Kept as its own guard (rather than
#: inlining ``_SEARCH_KIND_TO_LIBRARY_KIND.get(t) in LIBRARY_DISPATCH`` at
#: the call site) so a target kind ``LIBRARY_DISPATCH`` does not carry still
#: fails closed to the browser path instead of emitting a native key the
#: Library page cannot resolve.
_NATIVE_SEARCH_KINDS = frozenset(k for k, v in _SEARCH_KIND_TO_LIBRARY_KIND.items() if v in LIBRARY_DISPATCH)


def _result_web_path(result: dict, corpus_slugs: dict[str, str] | None = None) -> str:
    """The browser destination for a hit with no native Library route.

    Mirrors ``global_search.js``'s own ``hrefFor`` field-for-field — the
    rail combobox and this endpoint's ``open.path`` must never disagree
    about where a hit of the same type lands. ``table_id``/plugin name
    segments are percent-encoded, matching ``hrefFor``'s
    ``encodeURIComponent`` calls.

    ``corpus_slugs`` is the caller-scoped ``{corpus_id: slug}`` map the
    handler resolves ONCE per request (never per hit) via
    ``file_corpora_repo().slugs_for_ids`` — a chunk hit's own corpus is
    already in the caller's accessible ``corpus_ids``, so this never widens
    what a hit can name; a corpus the caller cannot resolve (already
    filtered out upstream) or that has since been deleted is simply absent
    from the map and falls back to the Library index.
    """
    from urllib.parse import quote

    result_type = result.get("type")
    if result_type == "table":
        table_id = result.get("table_id")
        return f"/catalog/t/{quote(str(table_id), safe='')}" if table_id else "/catalog"
    if result_type == "metric":
        return "/semantic-layer?tab=all_metrics"
    if result_type == "glossary":
        return "/semantic-layer?tab=all_glossary"
    if result_type == "knowledge":
        if result.get("origin") == "personal":
            return "/settings/memory"
        if result.get("origin") == "agent":
            agent_id = result.get("agent_id")
            return f"/agents/{quote(str(agent_id), safe='')}" if agent_id else "/agents"
        return "/corporate-memory"
    if result_type == "decision":
        return f"/decisions/{quote(str(result.get('id') or ''), safe='')}"
    if result_type == "chunk":
        # A document passage's own Library file page (spec §5.9 example),
        # via the ONE shared path builder (`app.library_model`) — never a
        # second copy of `/library/{slug}/f/{file_id}`.
        slug = (corpus_slugs or {}).get(result.get("corpus_id") or "")
        file_id = result.get("file_id")
        if slug and file_id:
            return library_file_href(slug, file_id)
        return "/library"
    if result_type == "plugin":
        # Reached only if `plugin` is ever removed from `LIBRARY_DISPATCH`,
        # or a plugin hit somehow arrives with a falsy `id` — unreachable
        # today (`src/search/unified.py` skips nameless plugins) but kept
        # in step with `hrefFor`'s own plugin branch rather than falling
        # through to the generic Library default.
        marketplace_id = result.get("marketplace_id")
        name = result.get("slug") or result.get("name")
        if marketplace_id and name:
            return f"/marketplace/curated/{quote(str(marketplace_id), safe='')}/{quote(str(name), safe='')}"
        from app.instance_config import get_plugins_destination_enabled

        return "/plugins?view=plugins" if get_plugins_destination_enabled() else "/library?section=plugin"
    # Any other/future type: the Library is the closest browsable
    # destination this endpoint knows about — the same fallback `hrefFor`
    # uses when nothing more specific applies.
    return "/library"


def _open_route(result: dict, corpus_slugs: dict[str, str] | None = None) -> dict:
    """Whether a search hit opens natively (desktop) or in the browser (§5.9).

    Exactly one of ``native``/``path`` is ever present. ``native.key`` is the
    same ``"<kind>:<id>"`` shape the Library's own rows carry
    (``app.library_model``'s ``key`` field), built from the SAME id the hit
    already carries for that type (e.g. a plugin hit's ``id`` is the
    ``"<marketplace_id>/<name>"`` path ``LIBRARY_DISPATCH["plugin"]``
    resolves), so a client that already knows how to open a Library row
    knows how to open this hit too — never a second id scheme.

    The native check is against ``result_type`` — the SAME vocabulary
    ``_NATIVE_SEARCH_KINDS`` is built from — not the mapped `library_kind`;
    see that frozenset's own docstring for why the two are not
    interchangeable.
    """
    result_type = result.get("type") or ""
    item_id = result.get("id") or ""
    if result_type in _NATIVE_SEARCH_KINDS and item_id:
        library_kind = _SEARCH_KIND_TO_LIBRARY_KIND[result_type]
        return {"native": {"destination": "library", "key": f"{library_kind}:{item_id}"}}
    return {"path": _result_web_path(result, corpus_slugs)}


def _add_page_urls(results: list[dict[str, Any]], user: Any) -> None:
    from src.brain_pages.sync import enabled, page_urls_for_items

    hits = [h for h in results if h.get("type") == "knowledge" and h.get("origin") == "organisation"]
    if not hits or not enabled():
        return
    try:
        urls = page_urls_for_items((str(h["id"]) for h in hits), user)
    except Exception:
        logger.warning("knowledge search: Brain page links unavailable", exc_info=True)
        return
    for hit in hits:
        url = urls.get(str(hit["id"]))
        if url:
            hit["page_url"] = url


def _accessible_plugins(user) -> list[dict[str, Any]]:
    """Marketplace plugins the caller may see, fail-closed.

    Mirrors ``/library``'s plugin band (app/web/router.py): admins see every
    registered plugin, everyone else sees the ones granted to their groups via
    ``resource_grants(… , 'marketplace_plugin', '<marketplace_id>/<name>')``,
    and an ``admin_disabled`` plugin is invisible to both — that flag is
    instance-wide "does not exist" for every user-facing surface, grants
    notwithstanding.

    A restricted principal (agent-session) gets its live
    intersection, never its owner's set, like every other source here.
    """
    from src.marketplace_filter import plugin_hidden_on_this_instance
    from src.repositories import marketplace_plugins_repo

    def _live(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in rows if not plugin_hidden_on_this_instance(r)]

    try:
        if isinstance(user, PRINCIPAL_TYPES):
            allowed = user.intersection.get(ResourceType.MARKETPLACE_PLUGIN.value, frozenset())
            return [
                r
                for r in _live(marketplace_plugins_repo().list_all())
                if f"{r.get('marketplace_id')}/{r.get('name')}" in allowed
            ]
        user_id = user.get("id")
        if not user_id:
            return []
        if admin_reach(user_id):
            return _live(marketplace_plugins_repo().list_all())
        granted = set(resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.MARKETPLACE_PLUGIN.value))
        if not granted:
            return []
        return [
            r
            for r in _live(marketplace_plugins_repo().list_all())
            if f"{r.get('marketplace_id')}/{r.get('name')}" in granted
        ]
    except Exception as e:  # a plugin bucket must never take the search down
        logger.warning("knowledge search: could not resolve plugin grants: %s", e)
        return []


def _empty_combined_hint(collections: int, tables: int, metrics: int) -> str:
    """Why the combined search is empty, in terms the caller can act on.

    The collections-only sibling (``app.api.collections._empty_search_hint``)
    can read ``searched == 0`` as "you need a grant". Here it cannot: this leg
    fans out over collections, corporate memory, the table catalog, metrics and
    the glossary, so an empty *collection* set says nothing on its own — a
    caller with no collections but forty tables was searched, and telling them
    to ask for a grant would send them to the wrong person.

    "Nothing was searched" is never literally true either: the **glossary** has
    no RBAC (``unified_search`` fetches it for any authenticated caller), so
    something always ran. The all-empty branch therefore says which sources
    were empty rather than claiming the search did not happen.

    The judgement rests only on the three **countable** sources, and the branch
    is worded to fit both audiences it can reach: an ungranted user and an
    admin of an instance with nothing loaded yet. For an admin the counts are
    the whole instance, so "reachable from this account" is literally true of
    both, where "shared with you" would have told an admin to ask themselves. An attempt to
    fold the knowledge leg in as a fourth term made it worse, not better: the
    only signal available here is the caller's group membership, and nearly
    every account is auto-added to the built-in "Everyone" group — so the term
    was true for essentially everyone and the branch below became unreachable,
    telling a brand-new user with nothing shared at all to try different words.
    Knowledge notes and the glossary are instead **named** in both branches, so
    neither over-claims about a leg this endpoint cannot count.
    (Devin Review on this PR, twice.)
    """
    if collections == 0 and tables == 0 and metrics == 0:
        return (
            "No documents, tables or metrics are reachable from this account yet. Company "
            "knowledge notes and the public glossary were searched and nothing matched there "
            "either. If you expected a file or a table to be here, this is about what has been "
            "shared or loaded — not about your wording: call collections_list / catalog to see "
            "what is there, and ask an admin for a grant if it should be."
        )
    # Knowledge notes and the glossary ran too; these two counts are simply the
    # ones a caller can check against `collections_list` / `catalog`.
    scope = f"{collections} collection(s) and {tables} table(s), plus knowledge notes and the glossary,"
    return (
        f"Searched {scope} and found no match. Everything shared with this account "
        "was searched, so an empty result is NOT evidence that access is missing — "
        "far more often it is the wording. (This cannot speak for anything that "
        "has not been shared with you: a term naming that will not match here "
        "either.) "
        "Note: matching is whole word (`test` will not find `Testovaci`) "
        "and there is no wildcard (`*` and an empty query return nothing). File names are "
        "searched too, as a fallback when no document body matches — so nothing here matched "
        "either. Try a distinctive word you expect inside the document, or call "
        "collections_list / catalog to see what is there."
    )


@router.get("/search")
def knowledge_search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=2000, description="Search query, at most 2,000 characters"),
    k: int = Query(10, ge=1, le=50),
    client_session_id: str | None = Query(
        None,
        pattern=r"^[A-Za-z0-9_\-]{1,150}$",
        description=(
            "The Claude Code session the search runs in, sent by the analyst CLI. Memory items in the results are "
            "recorded as retrieved by that session, so they count toward its uploaded conversation's attribution."
        ),
    ),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    """One query across documents, the knowledge base, and the table catalog.

    Results are typed (``chunk | knowledge | decision | table | metric | glossary | plugin``); a ``decision`` hit is a
    binding company decision, and the full record is read with ``GET /api/decisions/{id}``. Table hits carry a
    pivot hint (query via SQL) instead of rows. Everything is filtered to the
    caller's grants, fail-closed per source.

    ``retrieval`` (``hybrid | lexical_only``) labels the chunk engine's mode:
    ``lexical_only`` means the embeddings extra is absent and document chunks
    were ranked without semantic scoring (#898). Knowledge and table hits are
    lexical by design and unaffected.

    An empty result carries ``searched_collections``, ``searched_tables`` and a
    ``hint``, for the same reason ``/api/collections/search`` does: a bare
    ``[]`` cannot be told apart from "you may see nothing", and an agent handed
    that ambiguity picks the scarier reading and reports an access problem the
    caller does not have. This is the *combined* leg, so the counts are what
    make the difference checkable — an all-empty fan-out is a grant question,
    anything reachable is a wording one. The glossary is excluded from that
    judgement on purpose: it has no RBAC, so it runs for everyone and its
    presence would make every caller look like they had access.

    The chunk leg is bounded the same way ``/api/collections/search`` is
    (``min(knowledge.retrieval.max_candidate_chunks, collections.
    search_max_chunks)``; a hit bound surfaces as the additive
    ``candidates_capped: true``), but a failure or an over-broad query
    there (#2151) degrades that ONE leg to empty rather than failing this
    combined endpoint outright: the response then carries ``degraded:
    {"chunk": "search_unavailable"}`` and a ``degraded_note``, while
    knowledge/table/metric/glossary hits still answer normally.
    """
    from app.api.collections import _accessible_corpus_ids

    corpus_ids = _accessible_corpus_ids(user)
    scope = scope.narrowed(corpus_ids)

    # #2151: resolve the chunk leg OURSELVES (rather than letting
    # unified_search fetch it internally) so a chunk-engine failure can
    # degrade that ONE leg to empty without losing the knowledge/table/
    # metric/glossary legs computed below — the same protective wrapper
    # collections_search uses around search_with_meta, offloaded to a
    # worker thread for the same reason (real CPU + I/O work that must not
    # block the event loop).
    chunk_hits: list[dict[str, Any]] = []
    chunk_degraded = False
    chunk_degraded_reason = "search_unavailable"
    chunk_degraded_note = _CHUNK_LEG_DEGRADED_NOTE
    if corpus_ids:
        try:
            chunk_meta = search_with_meta(scope, q, k=k)
            # Carry the "bounded scan filled its cap" signal along as
            # `SearchResults.capped` (a list subclass — unified_search reads
            # it off whatever chunk list it is handed and re-emits it on its
            # own return value, which the payload below reads).
            chunk_hits = SearchResults(chunk_meta["results"], capped=bool(chunk_meta["truncated"]))
            if chunk_meta.get("timed_out"):
                chunk_degraded = True
                chunk_degraded_reason = "timed_out"
                chunk_degraded_note = _CHUNK_LEG_TIMED_OUT_NOTE
        except SearchQueryTooBroad as exc:
            # A query the cap ate — no usable term, or nothing matched in the
            # slice that was read — is refused OUTRIGHT by collections_search
            # (a dedicated, chunk-only endpoint, where a 422 is actionable);
            # here it is one leg among several, and failing the WHOLE
            # combined search over it would reintroduce exactly the surprise
            # this fix removes elsewhere. But it is NOT an outage, and the
            # generic note said "temporarily unavailable — retry shortly",
            # which invites a caller to retry a query that will fail the
            # same way every time. Named separately so the note can say what
            # to change instead.
            chunk_degraded = True
            chunk_degraded_reason = "search_query_too_broad"
            chunk_degraded_note = (
                "Document search read only part of the documents in scope for this query "
                f"(it reached its {exc.cap:,}-chunk candidate limit or its time limit first), so an empty document "
                "result below is NOT evidence a document is absent. Narrow with a specific "
                "collection or a more distinctive query term and search documents again. "
                "Other results below are unaffected."
            )
        except (MemoryError, sa.exc.OperationalError, sa.exc.DBAPIError) as exc:
            logger.warning("knowledge search: chunk leg unavailable, degrading to empty: %s", exc)
            chunk_degraded = True

    # Resolve the caller's accessible table-id set ONCE per request instead of
    # calling `can_access_table` per row (FAI-132 N+1 collapse: ~115 stack
    # resolutions -> 1). `None` means admin/all, mirroring `can_access_table`.
    _accessible_ids = get_accessible_tables(user, conn)
    allowed = None if _accessible_ids is None else set(_accessible_ids)
    tables = [t for t in table_registry_repo().list_all() if allowed is None or t["id"] in allowed]

    # Metrics are RBAC-gated by table access (#953): a metric is visible only if
    # every table it references is accessible. We already have the full
    # accessible-table list in `tables` — build a name-set from it so the
    # per-metric check is an O(1) dict lookup instead of one get_by_name DB
    # call per referenced table name (avoids N×M DB hits on every keystroke for
    # non-admin callers). Admins short-circuit via allowed=None as before.
    from app.api.metrics import _metric_table_names, plain_description
    from src.repositories import metric_repo

    if allowed is None:
        metrics = metric_repo().list()
    else:
        _accessible_names: set[str] = {t["name"] for t in tables}
        metrics = [m for m in metric_repo().list() if all(n in _accessible_names for n in _metric_table_names(m))]

    # Flatten the description before it reaches the searcher. A metric hit's
    # `description` is projected straight into the result (src/search/unified.py)
    # and read by an agent through the MCP `search` tool, and the same column
    # can hold HTML imported verbatim from an external catalog. Done here rather
    # than at the projection site because these rows are caller-supplied anyway,
    # and flattening before scoring stops tag names being tokenized as search
    # terms. Glossary rows are fetched inside unified_search, so they are
    # flattened there instead.
    metrics = [{**m, "description": plain_description(m)} for m in metrics]

    # Plugins, RBAC-filtered the same way /library resolves its plugin band:
    # grants are `marketplace_plugin` rows keyed on `<marketplace_id>/<name>`.
    # `admin_disabled` is instance-wide "does not exist" for every user-facing
    # surface, grants notwithstanding — the same post-filter /library applies.
    plugins = _accessible_plugins(user)

    from src.corporate_memory.check_sessions import check_delivery_for_session, is_check_runner
    from src.corporate_memory.delivery import audience_for, delivery_enabled
    from src.corporate_memory.search import search_items

    chat_session_id = request_chat_session_id(request, user)
    caller_email = user.get("email") if isinstance(user, dict) else None
    check_runner = is_check_runner(caller_email)
    check = None
    if check_runner:
        try:
            check = check_delivery_for_session(chat_session_id, caller_email)
        except Exception:
            logger.exception("knowledge search: memory check session %s could not be resolved", chat_session_id)

    def _memory_search() -> list[dict[str, Any]]:
        if check is not None:
            return search_items(check.audience, q, k=k, overlay=check.overlay)
        return search_items(audience_for(user), q, k=k)

    memory_hits: list[dict[str, Any]] | None = None
    memory_degraded = False
    if delivery_enabled():
        try:
            memory_hits = _memory_search()
        except Exception:
            logger.exception("knowledge search: memory leg unavailable, degrading to empty")
            memory_hits = []
            memory_degraded = True

    def _note_search() -> list[dict[str, Any]]:
        from app.chat.session_memory import NOTE_ORIGIN_LABELS, own_credential, searchable_notes
        from src.corporate_memory.search import rank_notes

        found = searchable_notes(user, chat_session_id=chat_session_id, own=own_credential(request, user))
        return [
            hit
            for origin, notes in found.items()
            for hit in rank_notes(notes, q, k=k, origin=origin, label=NOTE_ORIGIN_LABELS[origin])
        ]

    note_hits: list[dict[str, Any]] = []
    note_degraded = False
    if not check_runner:
        try:
            note_hits = _note_search()
        except Exception:
            logger.exception("knowledge search: note leg unavailable, degrading to empty")
            note_degraded = True
    if note_hits:
        memory_hits = sorted([*(memory_hits or []), *note_hits], key=lambda hit: (-hit["score"], str(hit["id"])))

    decision_hits: list[dict[str, Any]] | None = None
    decision_degraded = False
    if not check_runner:
        from src.company_decisions.delivery import delivery_active
        from src.company_decisions.search import search_decisions

        if delivery_active():
            try:
                decision_hits = search_decisions(user, q, k=k)
            except Exception:
                logger.exception("knowledge search: decision leg unavailable, degrading to empty")
                decision_hits = []
                decision_degraded = True

    results = unified_search(
        q,
        scope=scope,
        tables=tables,
        metrics=metrics,
        plugins=plugins,
        chunk_hits=chunk_hits,
        glossary_visible=glossary_term_filter(user),
        knowledge_hits=memory_hits,
        decision_hits=decision_hits,
        k=k,
    )
    if memory_hits and not check_runner:
        _add_page_urls(results, user)
    bearer = request.headers.get("authorization", "").lower().startswith("bearer ")
    analyst_thread = client_session_id if bearer else None
    usage_thread = (CHAT_SOURCE, chat_session_id) if chat_session_id else (ANALYST_SOURCE, analyst_thread)
    if memory_hits and usage_thread[1] and not check_runner:
        from src.audit_helpers import identity_for_audit
        from src.corporate_memory.usage import record_retrieved

        caller_id, _email = identity_for_audit(user)
        source, thread_id = usage_thread
        record_retrieved(thread_id, list(results), user_id=caller_id, source=source)
    decision_ids = [hit["id"] for hit in results if hit.get("type") == "decision"]
    if decision_ids:
        from src.audit_helpers import identity_for_audit
        from src.company_decisions.usage import record_retrieved as record_decisions_retrieved
        from src.repositories.company_decision_usage_pg import SOURCE_API

        decision_user_id, _decision_email = identity_for_audit(user)
        decision_source, decision_thread = usage_thread if usage_thread[1] else (SOURCE_API, "")
        record_decisions_retrieved(
            decision_ids,
            user_id=decision_user_id,
            source=decision_source,
            thread_id=decision_thread,
        )
    # §5.9: every hit carries `open`, whether it opens natively (desktop) or
    # in the browser. A chunk hit's browser path needs its corpus's slug —
    # resolved ONCE per response (never per hit) over `corpus_ids`, which is
    # already the caller's own accessible set (`_accessible_corpus_ids`
    # above), so this widens nothing: a corpus the caller cannot reach was
    # never in `corpus_ids` to begin with, and one that has since been
    # deleted is simply absent from the map (`_result_web_path` falls back
    # to `/library`). Mutated in place — `results` may be `SearchResults`
    # (a list subclass carrying `.capped`), so replacing the list would
    # lose that flag before `getattr(results, "capped", ...)` below reads it.
    corpus_slugs = file_corpora_repo().slugs_for_ids(corpus_ids) if corpus_ids else {}
    for hit in results:
        hit["open"] = _open_route(hit, corpus_slugs)
    turn_marks.note_search_hits(results)
    turn_marks.note_subjects(
        SubjectKind.AGENT_MEMORY,
        (
            str(hit["id"])
            for hit in results
            if hit.get("type") == "knowledge" and hit.get("origin") in ("personal", "agent")
        ),
    )
    payload: dict = {"query": q, "results": results, "retrieval": retrieval_mode()}
    # P0 OOM fix, 2026-09: the chunk leg's candidate scan is bounded
    # (`min(knowledge.retrieval.max_candidate_chunks, collections.
    # search_max_chunks)`) — additive, present only when the bound was
    # actually hit, so a caller with a huge grant set knows the chunk
    # results may not be exhaustive. `chunk_hits` is the `SearchResults`
    # built above, so the flag survives unified_search's merge.
    if getattr(results, "capped", False):
        payload["candidates_capped"] = True
    degraded: dict[str, str] = {}
    degraded_notes: list[str] = []
    if chunk_degraded:
        degraded["chunk"] = chunk_degraded_reason
        degraded_notes.append(chunk_degraded_note)
    if memory_degraded:
        degraded["memory"] = "search_unavailable"
        degraded_notes.append(_MEMORY_LEG_DEGRADED_NOTE)
    if decision_degraded:
        degraded["decision"] = "search_unavailable"
        degraded_notes.append(_DECISION_LEG_DEGRADED_NOTE)
    if note_degraded:
        degraded["notes"] = "search_unavailable"
        degraded_notes.append(_NOTE_LEG_DEGRADED_NOTE)
    if degraded:
        payload["degraded"] = degraded
        payload["degraded_note"] = " ".join(degraded_notes)
    if not results:
        payload["searched_collections"] = len(corpus_ids)
        payload["searched_tables"] = len(tables)
        payload["hint"] = _empty_combined_hint(len(corpus_ids), len(tables), len(metrics))
    return payload


@router.get("/artifacts/{corpus_id}/download")
async def download_knowledge_artifact(
    corpus_id: str,
    request: Request,
    user=Depends(require_collection_access("{corpus_id}")),
):
    """Stream a per-collection knowledge.duckdb artifact (K3, #798).

    Consumed by ``agnes pull``; the PAT is the only credential. RBAC =
    collection grants or ownership via ``require_collection_access``. ETag mirrors
    ``/api/data/{table_id}/download``.
    """
    from src.ingest.document_source_access import reserved_connection_id
    from src.knowledge_packaging import artifact_path, load_state, servable, sharepoint_excluded_now
    from src.repositories import file_corpora_repo

    # Grants are not revoked when a collection is soft-deleted (a Library
    # delete, or the SharePoint wizard tidying an emptied scope collection),
    # and the grant gate above never consults deleted_at — without this
    # liveness check a grant-holder could keep downloading a "removed"
    # collection's artifact for as long as the file stayed on disk.
    if file_corpora_repo().get(corpus_id) is None:
        raise HTTPException(status_code=404, detail="collection_not_found")

    if await run_in_threadpool(reserved_connection_id, corpus_id) is not None:
        raise HTTPException(status_code=404, detail="Artifact not built yet")
    excluded = sharepoint_excluded_now()
    path = artifact_path(corpus_id, excluded)
    if not excluded and not path.exists():
        raise HTTPException(status_code=404, detail="Artifact not built yet")
    if excluded and not (path.exists() and servable(load_state().get(corpus_id) or {})):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "sharepoint_package_withdrawn",
                "message": "This package was built with SharePoint content and is withdrawn; run agnes pull again later.",
            },
        )

    stat = path.stat()
    etag = f'"{stat.st_mtime_ns}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304)

    try:
        audit_repo().log(
            user_id=user.get("id") if isinstance(user, dict) else None,
            action="knowledge.artifact_download",
            resource=f"collection:{corpus_id}"[:256],
            params={"bytes": stat.st_size},
            result="success",
            client_kind=client_kind_from_user(user) if isinstance(user, dict) else "web",
        )
    except Exception:
        logger.exception("audit_log write failed for knowledge.artifact_download; continuing")

    return DisconnectAwareFileResponse(
        path=path,
        filename=f"{corpus_id}.duckdb",
        media_type="application/octet-stream",
        headers={"ETag": etag},
    )


def _caller_can_read_digest(user, digest_id: str) -> bool:
    """Fail-closed ``ResourceType.KNOWLEDGE_DIGEST`` grant check (K4, #799).

    Shared by the manifest section builder
    (``app.api.sync._build_knowledge_artifacts_section``, lazy-imported to
    avoid a cycle) and this module — it's the same ``can_access`` /
    ``can_access_session`` predicate that
    ``require_resource_access(ResourceType.KNOWLEDGE_DIGEST, ...)`` gates the
    content endpoint below with, exposed as a plain boolean so the manifest
    builder can filter a whole list without raising per row. Admin
    short-circuits via ``can_access``; restricted principals
    route through ``can_access_session`` instead — the
    ``_accessible_corpus_ids`` idiom (``app/api/collections.py``).
    """
    if isinstance(user, PRINCIPAL_TYPES):
        return can_access_session(user, ResourceType.KNOWLEDGE_DIGEST.value, digest_id)
    user_id = user.get("id") if isinstance(user, dict) else None
    if not user_id:
        return False
    return can_access(user_id, ResourceType.KNOWLEDGE_DIGEST.value, digest_id)


@router.get("/digests")
async def list_knowledge_digests_for_caller(user=Depends(get_current_user)) -> dict[str, Any]:
    """The maintained digests THIS caller can read (K4, #799).

    The one missing piece of the analyst-facing digest surface. A digest's
    markdown has been readable at ``/digests/{id}/content`` since K4, and
    ``agnes pull`` already writes every granted one to
    ``.claude/rules/ka_<slug>.md`` — but nothing could ENUMERATE them, so a
    web surface had no way to show a reader which digests exist without
    already knowing an id. The Library's distillate (TCRD-250) needs exactly
    that list.

    Filtered with ``_caller_can_read_digest`` — the same fail-closed
    predicate the manifest builder uses (``app.api.sync._digest_entries``),
    so the web list and the pulled files can never disagree about what a
    caller is entitled to. A digest that has never generated (``pending``,
    empty ``output_md``) is omitted, matching the manifest: there is nothing
    to read, and listing it would promise a page that 404s.

    Staleness travels per row rather than being hidden, same contract as the
    content endpoint — a stale digest still ships its last-good markdown, so
    a reader must be able to see that it is stale.

    Response: ``{"digests": [{"id", "slug", "title", "status",
    "status_reason", "generated_at"}]}``, sorted by slug.
    """
    from src.repositories import knowledge_digests_repo
    from src.sharepoint_access.manifest import readable_digests

    granted = [
        d
        for d in knowledge_digests_repo().list()
        if (d.get("output_md") or "").strip() and _caller_can_read_digest(user, d["id"])
    ]
    out = []
    for d in readable_digests(user, granted):
        generated_at = d.get("generated_at")
        out.append(
            {
                "id": d["id"],
                "slug": d["slug"],
                "title": d["title"],
                "status": d.get("status") or "pending",
                "status_reason": d.get("status_reason"),
                "generated_at": generated_at.isoformat() if generated_at else None,
            }
        )
    return {"digests": sorted(out, key=lambda e: e["slug"])}


@router.get("/digests/{digest_id}/content")
async def get_knowledge_digest_content(
    digest_id: str,
    user=Depends(require_resource_access(ResourceType.KNOWLEDGE_DIGEST, "{digest_id}")),
):
    """Serve one maintained digest's markdown (K4, #799).

    Consumed by ``agnes pull`` (writes ``.claude/rules/ka_<slug>.md``); the
    PAT is the only credential. RBAC gate is
    ``require_resource_access(ResourceType.KNOWLEDGE_DIGEST, ...)`` — the
    same house style the sibling ``download_knowledge_artifact`` endpoint
    above uses, so an ungranted caller on a real digest id sees **403**
    (matching ``test_download_ungranted_analyst_403``'s posture; supersedes
    the K4 plan's original 404-only guess — see the PR description). Unknown
    id or a digest that has never generated (``pending``, empty
    ``output_md``) is **404** for an admin, who always clears the gate — no
    existence leak beyond "granted but nothing here", the same posture as
    ``test_download_granted_corpus_no_artifact_built_404``. Staleness
    (status + reason) travels in the body so the client can render a
    visible banner — never a silent stale digest.
    """
    from src.repositories import knowledge_digests_repo
    from src.sharepoint_access.manifest import readable_digests

    d = knowledge_digests_repo().get(digest_id)
    if d is None or not (d.get("output_md") or "").strip() or not readable_digests(user, [d]):
        raise HTTPException(status_code=404, detail="Digest not found")

    try:
        audit_repo().log(
            user_id=user.get("id") if isinstance(user, dict) else None,
            action="knowledge.digest_download",
            resource=f"knowledge_digest:{digest_id}"[:256],
            params={"slug": d.get("slug")},
            result="success",
            client_kind=client_kind_from_user(user) if isinstance(user, dict) else "web",
        )
    except Exception:
        logger.exception("audit_log write failed for knowledge.digest_download; continuing")

    turn_marks.note_digests([d])
    generated_at = d.get("generated_at")
    return {
        "id": d["id"],
        "slug": d["slug"],
        "title": d["title"],
        "output_md": d["output_md"],
        "status": d.get("status") or "pending",
        "status_reason": d.get("status_reason"),
        "generated_at": generated_at.isoformat() if generated_at else None,
    }
