"""One read behind the chat's citation panel — what to show for a `sources` claim.

A `table:` / `metric:` / `glossary:` / `document:` chip under an answer used to
NAVIGATE to the thing it named, which cost the reader their place in the
conversation — the exact cost the provenance row was built to avoid (#2258,
following #1134). The chip now opens a panel beside the answer, and this is
what fills it.

**Why this is a server read and not four client fetches.** The four kinds
answer to four different access rules, and not one of them is a rule a browser
should be holding a copy of:

* ``table``    — admin, or a grant on ANY Data Package containing it, or
  :func:`src.rbac.can_access_table`; and its COLUMN list is filtered again by
  the table's access policy. Exactly the gate ``/catalog/t/{id}`` applies,
  through the same helper (:func:`app.web.catalog_view.table_columns`), so the
  panel and the page can never disagree about what this caller may see.
* ``metric``   — dropped when it reads a table outside the caller's stack
  (#953), through ``app.api.metrics._first_inaccessible_table``.
* ``glossary`` — deliberately NOT narrowed. A governed business term is
  vocabulary, not data, and ``GET /api/glossary*`` serves any authenticated
  caller. Honouring that split rather than assuming one rule for both is the
  precondition the issue put on building the panel at all.
* ``document`` — resolved only within the collections the caller can reach,
  through the same match set that builds the chip's link
  (:func:`app.chat.document_links.resolve_document_matches`): a citation
  resolves to exactly one accessible file, to several (offered as a list to
  pick from, #2591), or to nothing.

The response is deliberately GENERIC — an eyebrow, a title, facts, blocks,
lists, columns, cross-references, candidates and one door to the full page.
The client renders those and knows nothing about metrics or corpora, so a
fifth kind is added here and nowhere else.

**Statuses.** A denial is a real ``403`` carrying the server's own sentence
about it; the panel prints that verbatim rather than paraphrasing an access
rule. Everything else is ``200``: ``status="missing"`` is a successful answer
to "what should the panel show" — the answer cited something that resolves to
nothing here, which the reader needs told, sometimes with near misses to
offer. ``status="ambiguous"`` (``document`` only) is the same kind of successful
answer to a different fact — several accessible files share the name, so the
panel lists them rather than guessing or, worse, claiming nothing matched when
several did. Neither is ever an error and neither is an empty panel.
"""

from __future__ import annotations

import logging
from typing import Any, Literal
from urllib.parse import quote

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.access import require_chat_access
from app.auth.dependencies import _get_db
from app.web.semantic_layer_view import DIRECT_LABEL, DeclaringModels
from src.metric_urls import metric_link, metrics_browse_path
from src.source_links import source_urls_for_files

logger = logging.getLogger(__name__)


class CitationModel(BaseModel):
    slug: str
    title: str
    href: str


class CitationFact(BaseModel):
    label: str
    value: str


class CitationBlock(BaseModel):
    label: str
    code: str


class CitationList(BaseModel):
    label: str
    items: list[str]
    code: bool


class CitationColumn(BaseModel):
    name: str | None = None
    type: str | None = None
    nullable: bool | None = None
    masked: bool | None = None


class CitationTerm(BaseModel):
    """A cross-reference the panel can open in turn; ``kind`` and ``ref`` are null for a label that resolves nowhere."""

    label: str
    kind: Literal["table", "metric", "glossary"] | None = None
    ref: str | None = None


class CitationCandidate(BaseModel):
    title: str
    path: str | None = None
    collection: str | None = None
    url: str | None = None


class CitationPreview(BaseModel):
    collection_id: str | None = None
    file_id: str | None = None
    url: str


class Citation(BaseModel):
    """What the citation panel shows for one ``sources`` claim: ``missing`` and ``ambiguous`` are answers, not errors."""

    kind: Literal["table", "metric", "glossary", "document"]
    ref: str
    status: Literal["ok", "missing", "ambiguous"]
    eyebrow: str
    title: str
    subtitle: str | None = None
    summary: str | None = None
    detail: str | None = None
    defined_in: list[CitationModel]
    defined_in_label: str | None = None
    facts: list[CitationFact]
    blocks: list[CitationBlock]
    lists: list[CitationList]
    columns: list[CitationColumn]
    terms: list[CitationTerm]
    candidates: list[CitationCandidate]
    href: str | None = None
    href_label: str
    source_url: str | None = None
    preview: CitationPreview | None = None


router = APIRouter(tags=["chat"])

#: The chip kinds a panel can answer for — the closed vocabulary of
#: ``app.chat.sources.VERIFIABLE_KINDS``. ``assumption`` is absent for the
#: reason it is absent everywhere: it names nothing to open.
CITATION_KINDS = ("table", "metric", "glossary", "document")

_EYEBROW = {
    "table": "Table",
    "metric": "Metric",
    "glossary": "Glossary term",
    "document": "Document",
}

#: The page each kind's door leads to, and what the door says. The panel is
#: the DEFAULT now, not the only way — someone who wants the whole registry,
#: the lineage, or the file's own page still gets there in one click.
_DOOR_LABEL = {
    "table": "Open the table page",
    "metric": "Open in Definitions",
    "glossary": "Open in Definitions",
    "document": "Open the file page",
}


def _browse_door(out: dict[str, Any], href: str, label: str) -> dict[str, Any]:
    """Swap a missing citation's door for the registry's own list.

    A citation that resolves to nothing must not keep the door it would have
    had. `/catalog/t/{id}` 404s for an unregistered id, and a Definitions tab
    filtered by `?q=` to a name nothing carries opens on "Nothing matches that
    search" — both are a control that looks like the way forward and is not.
    The list itself is the honest destination: the reader came to look
    something up and can still look.
    """
    out["href"] = href
    out["href_label"] = label
    return out


def _fmt_bytes(n: int | None) -> str | None:
    if not n or n <= 0:
        return None
    size = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024:
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PiB"


def _facts(*pairs: tuple[str, Any]) -> list[dict[str, str]]:
    """Label/value rows, empties dropped. A blank `Unit` row is not
    information about the metric, it is information about our schema."""
    out: list[dict[str, str]] = []
    for label, value in pairs:
        if value is None or value == "" or value == []:
            continue
        out.append(
            {"label": label, "value": ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)}
        )
    return out


def _blank(kind: str, ref: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "ref": ref,
        "status": "ok",
        "eyebrow": _EYEBROW[kind],
        "title": ref,
        "subtitle": None,
        "summary": None,
        "detail": None,
        "defined_in": [],
        "defined_in_label": None,
        "facts": [],
        "blocks": [],
        "lists": [],
        "columns": [],
        "terms": [],
        # Populated only for `document`'s ambiguous branch — several
        # accessible files answer to the same citation, each offered as its
        # own door rather than the panel guessing one (#2591).
        "candidates": [],
        "href": None,
        "href_label": _DOOR_LABEL[kind],
        "source_url": None,
        "preview": None,
    }


def _provenance(out: dict[str, Any], models: list[dict]) -> None:
    """Which semantic model declares this — said as a sentence, because the
    label alone is not one.

    A reader opening a citation is already asking a trust question; that is
    what the whole provenance row is for. "Governed by the Finance model" and
    "somebody typed this in" are different answers to it, and a bare
    "Defined directly" next to a title answers neither.
    """
    out["defined_in"] = models
    out["defined_in_label"] = "Defined in" if models else f"{DIRECT_LABEL} — no semantic model declares it"


def _declaring(user: dict, conn: duckdb.DuckDBPyConnection) -> DeclaringModels:
    """Provenance scoped to the models this caller may read — so a badge can
    never confirm the existence or title of a document they were not granted.
    Best-effort by the same contract as the browse page's: a repository
    failure costs the provenance line, not the panel.

    Costs one ``_can_read_model`` sweep — O(models) repository reads — per
    panel open, which is the same sweep `/semantic-layer` pays per page load
    and is bounded by the model count (tens, in practice). Only the two
    registry kinds ask for it, and only once they have resolved: a denial or a
    miss returns before this runs.
    """
    from app.api.semantic_models import readable_semantic_model_rows

    return DeclaringModels(readable_semantic_model_rows(user, conn, surface="/api/chat/citation"))


# ── metric ──────────────────────────────────────────────────────────────────


def _metric(ref: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    from app.api.metrics import _first_inaccessible_table, plain_description
    from src.rbac import get_accessible_tables, table_not_in_stack_message
    from src.repositories import metric_repo

    out = _blank("metric", ref)

    metric = metric_repo().get(ref)
    if metric is None:
        out["status"] = "missing"
        out["detail"] = "The answer named this metric, but nothing by that id is defined here."
        return _browse_door(out, metrics_browse_path(), "Browse all metrics")

    accessible_ids = get_accessible_tables(user, conn)
    allowed = None if accessible_ids is None else set(accessible_ids)
    denial_id = _first_inaccessible_table(metric, allowed)
    if denial_id is not None:
        # The same 403, with the same sentence, that `GET /api/metrics/{id}`
        # raises — one rule, stated once.
        raise HTTPException(status_code=403, detail=table_not_in_stack_message(denial_id))

    out["href"] = metric_link(
        str(metric.get("id") or ref), str(metric.get("name") or metric.get("display_name") or ref)
    )
    out["title"] = metric.get("display_name") or metric.get("name") or ref
    out["subtitle"] = metric.get("id") or ref
    out["summary"] = plain_description(metric) or None
    _provenance(out, _declaring(user, conn).for_metric(str(metric.get("id") or ref)))
    out["facts"] = _facts(
        ("Category", metric.get("category")),
        ("Type", metric.get("type")),
        ("Unit", metric.get("unit")),
        ("Grain", metric.get("grain")),
        ("Tables" if metric.get("tables") else "Table", metric.get("tables") or metric.get("table_name")),
        ("Time column", metric.get("time_column")),
        ("Dimensions", metric.get("dimensions")),
        ("Synonyms", metric.get("synonyms")),
    )
    # The upstream definition ABOVE the query composed from it — the order the
    # Definitions page reads in, because an imported metric's expression is
    # what an analyst opens this for.
    if metric.get("expression"):
        out["blocks"].append({"label": "Expression", "code": metric["expression"]})
    if metric.get("sql"):
        out["blocks"].append({"label": "SQL", "code": metric["sql"]})
    if metric.get("filters"):
        out["lists"].append({"label": "Filters", "items": list(metric["filters"]), "code": True})
    if metric.get("notes"):
        out["lists"].append({"label": "Notes", "items": list(metric["notes"]), "code": False})
    # Every table the metric reads is itself a citable thing with a panel of
    # its own — "what counts as revenue" turns into "and what is in that
    # table" more often than not.
    out["terms"] = [{"label": t, "kind": "table", "ref": t} for t in _metric_table_ids(metric)]
    return out


def _metric_table_ids(metric: dict) -> list[str]:
    """Registry IDS for the view names a metric depends on. The metric stores
    view NAMEs and `/catalog/t/{id}` takes ids — "Orders EU" is not "orders_eu"
    — so an unresolvable name is dropped rather than turned into a link that
    lands on a not-found page."""
    from src.repositories import table_registry_repo

    names = list(metric.get("tables") or [])
    if not names and metric.get("table_name"):
        names = [metric["table_name"]]
    repo = table_registry_repo()
    ids = []
    for name in names:
        row = repo.get_by_name(name)
        if row and row.get("id"):
            ids.append(row["id"])
    return ids


# ── glossary ────────────────────────────────────────────────────────────────


def _glossary(ref: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    from app.api.glossary import with_definition_text
    from src.repositories import glossary_repo

    out = _blank("glossary", ref)
    out["href"] = f"/semantic-layer?tab=all_glossary&q={quote(ref)}"

    repo = glossary_repo()
    # EXACT, by term. A `glossary:` line carries the term as the glossary
    # spells it (the workspace prompt asks for that, because the reader's chip
    # is what the line is for), and `search` is relevance-ranked: its top hit
    # for a term that does not exist is a neighbour, and painting a neighbour
    # as the definition would be the panel telling a comfortable lie about
    # what the answer cited.
    term = _exact_term(repo, ref.strip())
    if term is None:
        out["status"] = "missing"
        out["detail"] = "The answer named this term, but the glossary has nothing under that spelling."
        # Offered, never substituted, and labelled for what they are: `search`
        # ranks across term AND definition, so most of these matched the ref in
        # their own text rather than in their name.
        try:
            near = repo.search(ref, limit=4)
        except Exception:  # noqa: BLE001 — a lead is worth less than the answer above it
            near = []
        out["terms"] = [
            {"label": t["term"], "kind": "glossary", "ref": t["term"]}
            for t in near
            if t.get("term") and t["term"] != ref
        ]
        return _browse_door(out, "/semantic-layer?tab=all_glossary", "Browse all definitions")

    term = with_definition_text(term)
    out["title"] = term.get("term") or ref
    out["summary"] = term.get("definition_text") or None
    _provenance(out, _declaring(user, conn).for_term(out["title"]))
    out["facts"] = _facts(("Source", _source_label(term.get("source"))))
    out["terms"] = _see_also_refs(term.get("see_also") or [], repo, user, conn)
    return out


def _see_also_refs(labels, repo, user: dict, conn: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """Each cross-reference resolved against BOTH registries before it is
    offered — the rule the Definitions page already applies to the same
    values (`router.semantic_layer_list`'s `see_also_refs`).

    A `see_also` value names another definition and does not say which kind,
    and "Credit note → Net revenue" points at a metric as often as at a term.
    Emitting every one as a glossary lookup made the panel answer a metric
    cross-reference with its own "Not in the glossary" — a false miss about
    something that is defined, one click from the definition.

    Three outcomes, and the third is why this cannot just try glossary first
    and fall back: a label that resolves to NEITHER is offered as plain text,
    never a button. A reference to something that no longer exists must not
    look clickable; a dead control is worse than an unlinked word.

    The metric side is narrowed per caller (#953), so a cross-reference to a
    metric outside the reader's stack resolves to nothing rather than to a
    button that would 403 — the same rule the page's own `visible_metrics`
    applies before building this list.
    """
    from app.api.metrics import _first_inaccessible_table
    from src.rbac import get_accessible_tables
    from src.repositories import metric_repo

    wanted = [str(label).strip() for label in labels if str(label or "").strip()]
    if not wanted:
        return []

    accessible_ids = get_accessible_tables(user, conn)
    allowed = None if accessible_ids is None else set(accessible_ids)
    by_metric_name: dict[str, str] = {}
    for metric in metric_repo().list():
        if _first_inaccessible_table(metric, allowed) is not None:
            continue
        for name in (metric.get("display_name"), metric.get("name")):
            if name:
                by_metric_name.setdefault(str(name).casefold(), str(metric.get("id") or ""))

    refs: list[dict[str, Any]] = []
    for label in wanted:
        hit = _exact_term(repo, label)
        if hit is not None:
            refs.append({"label": label, "kind": "glossary", "ref": hit.get("term") or label})
            continue
        metric_id = by_metric_name.get(label.casefold())
        if metric_id:
            refs.append({"label": label, "kind": "metric", "ref": metric_id})
            continue
        # Stated, never linked.
        refs.append({"label": label, "kind": None, "ref": None})
    return refs


def _exact_term(repo, ref: str) -> dict | None:
    """The glossary row whose TERM is ``ref``, matched case-insensitively.

    Exact first, because that is the cheap indexed read and the spelling the
    workspace prompt asks the agent for. The fallback exists because case is
    the one part of a term a model reliably drifts on — it will write "churn"
    mid-sentence for a term the glossary spells "Churn" — and answering a
    citation with "not in the glossary" over a capital letter would be the
    panel being wrong in the most annoying possible way.

    Still EXACT on the text: the fallback scans `search`'s hits for a
    case-folded equality, it does not take the top hit. A relevance-ranked
    near miss rendered as the definition would be the panel telling a
    comfortable lie about what the answer cited.
    """
    hit = repo.find_by_term(ref)
    if hit is not None:
        return hit
    try:
        candidates = repo.search(ref, limit=10)
    except Exception:  # noqa: BLE001 — the miss below is still the honest answer
        return None
    folded = ref.casefold()
    return next((t for t in candidates if str(t.get("term") or "").strip().casefold() == folded), None)


def _source_label(source: str | None) -> str | None:
    from app.web.semantic_layer_view import source_label

    return source_label(source) if source else None


# ── table ───────────────────────────────────────────────────────────────────


def _table(ref: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    from app.resource_types import ResourceType
    from app.web.catalog_view import table_columns
    from src.rbac import can_access_table, get_accessible_ids
    from src.repositories import data_packages_repo, sync_state_repo, table_registry_repo

    out = _blank("table", ref)
    out["href"] = f"/catalog/t/{quote(ref)}"

    table = table_registry_repo().get(ref)
    if not table:
        out["status"] = "missing"
        out["detail"] = "The answer named this table, but no table with that id is registered here."
        # NOT the `/catalog/t/{ref}` door above: that page 404s for an id
        # nothing is registered under, and a door onto a 404 is worse than
        # no door.
        return _browse_door(out, "/catalog?kind=data", "Browse the catalog")

    # The gate `/catalog/t/{id}` applies, in the same order: admin god-mode, a
    # grant on ANY Data Package containing the table, or the table-level check.
    accessible_pkg_ids = get_accessible_ids(user, ResourceType.DATA_PACKAGE.value, conn)
    is_admin = accessible_pkg_ids is None
    packages: list[str] = []
    has_grant = False
    try:
        member_map = data_packages_repo().list_member_ids_bulk()
        for p in data_packages_repo().list(limit=10000):
            if ref not in member_map.get(p["id"], []):
                continue
            packages.append(p["name"])
            if not is_admin and p["id"] in accessible_pkg_ids:
                has_grant = True
    except Exception:
        logger.warning("citation: could not enumerate parent packages for %s", ref, exc_info=True)
    if not (is_admin or has_grant or can_access_table(user, ref, conn)):
        raise HTTPException(
            status_code=403,
            detail=(
                f"'{table.get('name') or ref}' is not in a data package you have access to. "
                "Ask an admin to share it with one of your groups."
            ),
        )

    # #2606: resolve through the shared helper, never the raw `ref`. A
    # `key_kind='name'` row belonging to an unregistered table whose NAME
    # equals this table's id would otherwise render as this table's rows,
    # size and last sync — the registry list already refuses that row, so a
    # detail view that accepts it is the same bug on a quieter surface.
    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    state = fetch_sync_state_row_for_registry_row(table, sync_state_repo().get_table_state) or {}
    rows = state.get("rows")
    out["title"] = table.get("name") or ref
    out["subtitle"] = table.get("id") or ref
    out["summary"] = table.get("description") or None
    out["facts"] = _facts(
        ("Source", table.get("source_type")),
        ("Query mode", table.get("query_mode")),
        ("Rows", f"{rows:,}" if rows else None),
        ("Size", _fmt_bytes(state.get("file_size_bytes") or state.get("uncompressed_size_bytes"))),
        ("Last sync", str(state.get("last_sync"))[:19] if state.get("last_sync") else None),
        ("In packages", packages),
    )
    out["columns"] = table_columns(conn, user, ref, table)
    if table.get("things_to_know"):
        out["lists"].append({"label": "Things to know", "items": [table["things_to_know"]], "code": False})
    # What this table is FOR. The column list says what is in it; a reader who
    # clicked a citation to decide whether the figure came from the right
    # place is asking the other question, and the table's own page answers it
    # with exactly these.
    if table.get("sample_questions"):
        out["lists"].append({"label": "Good questions for it", "items": list(table["sample_questions"]), "code": False})
    # Said, not left blank. An empty column list is a real state — a table
    # registered but never synced or profiled here — and a panel that simply
    # showed nothing would read as a panel that failed.
    if not out["columns"]:
        out["detail"] = (
            "No column list yet — this table has not been profiled, and its data is not "
            "available here to read a schema from."
        )
    return out


# ── document ────────────────────────────────────────────────────────────────


def _document(ref: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Two different reasons a citation carried no link used to share one
    ``None`` and one sentence hedging between them — false in the ambiguous
    case, where several files DID match. Told apart now (#2591):

    * **absent** — nothing accessible is named that. Stays a label; the
      message states only this.
    * **ambiguous** — more than one accessible file answers to the name. A
      wrong guess would be worse than no link, but a full list is neither: it
      is exactly what the reader needs to pick the one the answer meant, and
      it is information only the server has (the caller's RBAC scope).

    TODO(#2591): `resolve_document_matches`'s own docstring has the fuller
    note — when the turn's tool record shows a `collection_file_read` call,
    its `file_id` argument already names the file read, and most of what
    lands here as "ambiguous" would not need to guess between candidates at
    all. That correlation (which specific claim came from which specific
    tool call) is a separate change, deliberately left out of this fix.
    """
    from app.chat.document_links import resolve_document_matches
    from src.sharepoint_access.scope import read_scope_for_request

    out = _blank("document", ref)

    scope = read_scope_for_request(user)
    matches = resolve_document_matches(ref, user, scope)
    if not matches:
        out["status"] = "missing"
        out["detail"] = "No file you can open matches this citation — nothing here is named that."
        return out

    if len(matches) > 1:
        out["status"] = "ambiguous"
        out["detail"] = (
            f"{len(matches)} files you can open match this citation by name — pick the one the answer meant."
        )
        out["candidates"] = [
            {
                "title": m["file"].get("filename") or ref,
                "path": m["file"].get("path") or None,
                "collection": m["corpus"].get("name") or m["corpus"].get("slug"),
                "url": m["url"],
            }
            for m in matches
        ]
        return out

    hit = matches[0]
    row, corpus = hit["file"], hit["corpus"]
    out["title"] = row.get("filename") or ref
    out["subtitle"] = row.get("path") or None
    out["href"] = hit["url"]
    url_scope = scope if scope.can_read_corpus(corpus["id"]) else scope.widened_by_file_grant(corpus["id"])
    out["source_url"] = source_urls_for_files(url_scope, [row["id"]]).get(row["id"])
    out["facts"] = _facts(
        ("Collection", corpus.get("name") or corpus.get("slug")),
        ("Type", (row.get("file_type") or "").lstrip(".").upper() or None),
        ("Size", _fmt_bytes(row.get("size_bytes"))),
        ("Added", str(row.get("created_at"))[:10] if row.get("created_at") else None),
    )
    # Not the text itself: the panel asks the collections preview endpoint for
    # that, which is where the tiered-audience text gate lives
    # (`_document_text_visible`) and where paging and every non-text format are
    # already solved. Duplicating any of that here would be a second answer to
    # "may this caller read this file's words".
    out["preview"] = {
        "collection_id": row.get("corpus_id"),
        "file_id": row.get("id"),
        "url": f"/api/collections/{row.get('corpus_id')}/files/{row.get('id')}/preview",
    }
    # `indexed` is the terminal state, not `done` — warn only on the two
    # that mean the text genuinely is not there yet.
    if row.get("processing_status") == "pending":
        out["detail"] = "This file is still being processed — its text is not searchable yet."
    elif row.get("processing_status") == "rejected":
        out["detail"] = "This file was rejected during processing, so its text was never indexed."
    return out


_RESOLVERS = {"metric": _metric, "glossary": _glossary, "table": _table, "document": _document}


@router.get("/api/chat/citation", response_model=Citation, response_model_exclude_unset=True)
async def get_citation(
    kind: str = Query(..., description="One of table / metric / glossary / document"),
    ref: str = Query(..., min_length=1, description="The claim's ref, exactly as the answer wrote it"),
    user: dict = Depends(require_chat_access),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """What the chat's citation panel should show for one `sources` claim.

    See the module docstring for why the four kinds are resolved here rather
    than by four fetches from the browser.
    """
    if kind not in _RESOLVERS:
        raise HTTPException(status_code=400, detail=f"Unknown citation kind '{kind}'")
    return _RESOLVERS[kind](ref.strip(), user, conn)
