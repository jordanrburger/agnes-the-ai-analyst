"""The citation opens beside the answer, and each kind keeps its own read rule.

Every chip under an answer used to NAVIGATE to the thing it named, so checking
what counts as revenue — or what is actually in the table the figure came from
— cost the reader their place in the conversation (#2258, following #1134).
The chip now opens a panel, filled by `GET /api/chat/citation`.

What is actually at stake here is not the panel's chrome. It is that the four
citable kinds answer to four DIFFERENT access rules, and a panel that answered
one of them out of the wrong read would leak something the caller cannot have,
which would be worse than the navigation it replaced:

  * ``metric``   — dropped when it reads a table outside the caller's stack (#953)
  * ``table``    — admin, a Data Package grant, or ``can_access_table``; and its
                   column list is filtered AGAIN by the table's access policy
  * ``glossary`` — deliberately NOT narrowed: business vocabulary, not data
  * ``document`` — resolvable only inside collections the caller can reach

So these drive the real endpoint through a TestClient as callers with
different access, and drive the real client module in node over a fake DOM —
not what the source text contains.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PANEL_JS = Path("app/web/static/js/chat_citation_panel.js").resolve()
CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _code_only(text: str) -> str:
    """Source with comments and docstrings removed.

    Every "X must not appear here" assertion below has to run against CODE:
    the comment explaining why `BqAccess()` was wrong necessarily contains
    `BqAccess()`, and a naive containment check fails on the explanation
    rather than on the rule.
    """
    text = re.sub(r'"""[\s\S]*?"""', "", text)
    text = re.sub(r"/\*[\s\S]*?\*/", "", text)
    text = re.sub(r"^\s*(//|#).*$", "", text, flags=re.MULTILINE)
    return text


def _spa_bootstrap(page: str) -> dict:
    match = re.search(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', page, re.DOTALL)
    assert match, "the page is not the SPA shell"
    return json.loads(html.unescape(match.group(1)))


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _cite(client, token, kind, ref):
    return client.get("/api/chat/citation", params={"kind": kind, "ref": ref}, headers=_auth(token))


@pytest.fixture
def seeded_app(seeded_app):
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    group = UserGroupsRepository(conn).create(name="chat-users", description="chat", created_by="test")
    UserGroupMembersRepository(conn).add_member("analyst1", group["id"], source="admin", added_by="test")
    ResourceGrantsRepository(conn).create(
        group_id=group["id"], resource_type="chat", resource_id="chat", assigned_by="test", requirement="required"
    )
    conn.close()
    return seeded_app


def test_a_caller_without_the_chat_grant_cannot_open_a_citation(seeded_app):
    r = _cite(seeded_app["client"], seeded_app["viewer_token"], "glossary", "Burn")
    assert r.status_code == 403, r.text


# ── the glossary is open; the metric registry is not ────────────────────────


def test_a_term_is_served_to_any_authenticated_caller(seeded_app):
    """A governed business term is vocabulary, not data. `GET /api/glossary*`
    narrows for nobody, and the panel must not invent a narrowing of its own —
    an analyst with no grants at all still gets the definition."""
    c, token = seeded_app["client"], seeded_app["analyst_token"]
    from src.repositories import glossary_repo

    glossary_repo().create(id="g1", term="Churn", definition="An account that does not renew.")

    r = _cite(c, token, "glossary", "churn")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["title"] == "Churn", "matched case-insensitively, shown as the glossary spells it"
    assert body["summary"] == "An account that does not renew."
    assert body["href"] == "/semantic-layer?tab=all_glossary&q=churn"


def test_a_near_miss_is_offered_never_shown_as_the_citation(seeded_app):
    """The lookup is EXACT, by term. `search` is relevance-ranked, so a term
    that does not exist still comes back with neighbours — painting the top hit
    as the definition would be the panel telling a comfortable lie about what
    the answer cited."""
    c, token = seeded_app["client"], seeded_app["analyst_token"]
    from src.repositories import glossary_repo

    glossary_repo().create(id="g2", term="Recognised revenue", definition="Revenue under the policy.")

    body = _cite(c, token, "glossary", "revenue").json()
    assert body["status"] == "missing"
    assert body["title"] == "revenue", "the panel keeps saying what the answer claimed"
    assert body["summary"] is None, "a neighbour is not the definition of the thing cited"
    assert [t["label"] for t in body["terms"]] == ["Recognised revenue"]


def test_a_cross_reference_is_resolved_against_both_registries(seeded_app):
    """A `see_also` value names another definition and does not say which
    kind — "Credit note -> Net revenue" points at a metric as often as at a
    term. Emitting every one as a glossary lookup made the panel answer a
    metric cross-reference with its own "Not in the glossary": a false miss
    about something that is defined, one click away. (Devin Review.)"""
    c, token = seeded_app["client"], seeded_app["admin_token"]
    from src.repositories import glossary_repo, metric_repo

    metric_repo().create(
        id="revenue/net", name="net_revenue", display_name="Net revenue", category="revenue", sql="SELECT 1"
    )
    glossary_repo().create(id="g_credit", term="Credit note", definition="A reversal of an invoice.")
    glossary_repo().create(
        id="g_ref",
        term="Refund",
        definition="Money returned.",
        see_also=["Net revenue", "Credit note", "Vanished concept"],
    )

    refs = _cite(c, token, "glossary", "Refund").json()["terms"]
    by_label = {r["label"]: r for r in refs}
    assert by_label["Net revenue"]["kind"] == "metric"
    assert by_label["Net revenue"]["ref"] == "revenue/net", "a metric is opened by its registry id, not its name"
    assert by_label["Credit note"]["kind"] == "glossary"
    assert by_label["Vanished concept"]["kind"] is None, "neither registry has it — stated, never a control"


def test_a_cross_reference_to_a_metric_outside_the_stack_is_not_offered(seeded_app):
    """The metric side is narrowed per caller (#953), so a cross-reference the
    reader could not open must resolve to nothing rather than to a button that
    would 403 on the click."""
    c = seeded_app["client"]
    from src.repositories import glossary_repo, metric_repo, table_registry_repo

    table_registry_repo().register(id="payroll", name="payroll", source_type="keboola")
    metric_repo().create(
        id="people/cost",
        name="people_cost",
        display_name="People cost",
        category="people",
        sql="SELECT 1",
        table_name="payroll",
    )
    glossary_repo().create(id="g_burn", term="Burn", definition="Cash out.", see_also=["People cost"])

    (ref,) = _cite(c, seeded_app["analyst_token"], "glossary", "Burn").json()["terms"]
    assert ref["label"] == "People cost" and ref["kind"] is None

    (admin_ref,) = _cite(c, seeded_app["admin_token"], "glossary", "Burn").json()["terms"]
    assert admin_ref["kind"] == "metric", "…and the caller who CAN read it still gets the door"


def test_a_metric_outside_the_callers_stack_is_a_denial_not_a_definition(seeded_app):
    """#953's rule, reaching the panel. The 403 carries the server's own
    sentence — the panel prints it verbatim rather than paraphrasing an access
    rule — and nothing of the metric travels with it."""
    c = seeded_app["client"]
    from src.repositories import metric_repo, table_registry_repo

    table_registry_repo().register(id="hr_headcount", name="hr_headcount", source_type="keboola")
    metric_repo().create(
        id="headcount/active",
        name="active_headcount",
        display_name="Active headcount",
        category="headcount",
        sql="SELECT count(*) FROM hr_headcount",
        table_name="hr_headcount",
    )

    denied = _cite(c, seeded_app["analyst_token"], "metric", "headcount/active")
    assert denied.status_code == 403
    detail = denied.json()["detail"]
    assert "hr_headcount" in detail, "the sentence names the table and what to ask for"
    assert "SELECT" not in json.dumps(denied.json()), "nothing of the definition may travel with a denial"

    allowed = _cite(c, seeded_app["admin_token"], "metric", "headcount/active").json()
    assert allowed["status"] == "ok"
    assert allowed["title"] == "Active headcount"
    assert [b["label"] for b in allowed["blocks"]] == ["SQL"]


def test_a_metric_that_is_not_defined_says_so_rather_than_emptying(seeded_app):
    body = _cite(seeded_app["client"], seeded_app["admin_token"], "metric", "nope/nope").json()
    assert body["status"] == "missing"
    assert body["href"] == "/semantic-layer?tab=all_metrics", (
        "the registry stays reachable, but UNFILTERED — a `?q=` for a name nothing carries "
        "opens the page on 'Nothing matches that search', a control that looks like the way "
        "forward and is not"
    )
    assert body["href_label"] == "Browse all metrics"


def test_a_missing_citation_never_keeps_a_door_onto_a_404_or_an_empty_filter(seeded_app):
    """Four kinds had three behaviours: `_document` dropped its href on a miss
    and the other three kept one. `/catalog/t/{unregistered}` is a 404, and a
    Definitions tab filtered to a name nothing carries opens empty. (Review.)"""
    c, token = seeded_app["client"], seeded_app["admin_token"]

    table = _cite(c, token, "table", "no_such_table").json()
    assert table["href"] == "/catalog?kind=data" and table["href_label"] == "Browse the catalog"
    assert c.get("/catalog/t/no_such_table", headers=_auth(token)).status_code == 404, (
        "…which is exactly why the door may not point there"
    )

    glossary = _cite(c, token, "glossary", "zzz_no_such_term").json()
    assert glossary["href"] == "/semantic-layer?tab=all_glossary"
    assert glossary["href_label"] == "Browse all definitions"


def test_a_term_says_which_semantic_model_declares_it(seeded_app):
    """The reader opening a citation is already asking a trust question — that
    is what the whole provenance row is for. "Governed by this model" and
    "somebody typed this in" are different answers to it, and the panel has to
    give one."""
    c, token = seeded_app["client"], seeded_app["admin_token"]
    from src.repositories import glossary_repo, semantic_model_repo

    glossary_repo().create(id="g3", term="Seat", definition="One licensed user.")
    semantic_model_repo().upsert(
        id="manual/_/commercial",
        slug="commercial",
        name="Commercial model",
        description="",
        document="# fixture",
        document_json={
            "semantic_model": [
                {
                    "name": "commercial",
                    "datasets": [],
                    "custom_extensions": [{"vendor_name": "AGNES", "data": {"glossary": [{"term": "Seat"}]}}],
                }
            ]
        },
        spec_version="0.2.0.dev0",
        content_hash="hash-commercial",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )

    body = _cite(c, token, "glossary", "Seat").json()
    assert body["defined_in_label"] == "Defined in"
    assert body["defined_in"] == [
        {"slug": "commercial", "title": "Commercial model", "href": "/semantic-layer/commercial"}
    ]

    glossary_repo().create(id="g4", term="Churn", definition="An account that does not renew.")
    undeclared = _cite(c, token, "glossary", "Churn").json()
    assert undeclared["status"] == "ok"
    assert undeclared["defined_in"] == []
    assert "no semantic model declares it" in undeclared["defined_in_label"]


def test_provenance_reads_only_the_newest_row_of_a_shared_slug():
    """Slugs are unique only within `(source, source_ref)`, and everything that
    LINKS by slug resolves to the newest readable row. So an older same-slug
    row contributing a term would label it "defined in <model>" under a link
    that opens a model not declaring it — the same hazard the model list and
    the per-metric deep-link map were each bitten by. (Devin Review.)"""
    from app.web.semantic_layer_view import DeclaringModels

    def _row(name, updated, term):
        return {
            "slug": "finance",
            "name": name,
            "updated_at": updated,
            "document_json": {
                "semantic_model": [
                    {
                        "name": "finance",
                        "datasets": [],
                        "custom_extensions": [{"vendor_name": "AGNES", "data": {"glossary": [{"term": term}]}}],
                    }
                ]
            },
        }

    # Deliberately oldest-last, so a walk that ignores `updated_at` keeps the
    # wrong one and the assertion below fires.
    declaring = DeclaringModels(
        [_row("Newer finance", "2026-02-01", "Bookings"), _row("Older finance", "2026-01-01", "Margin")]
    )
    assert declaring.for_term("Bookings") == [
        {"slug": "finance", "title": "Newer finance", "href": "/semantic-layer/finance"}
    ]
    assert declaring.for_term("Margin") == [], (
        "a term only the superseded row declares must not be attributed to the link's destination"
    )
    assert declaring.title("finance") == "Newer finance"


def test_provenance_never_names_a_model_the_caller_cannot_read(seeded_app):
    """A badge is not a side channel: "defined in Finance model" would
    otherwise confirm the existence and title of a document the caller was
    never granted. `DeclaringModels` is built from the readable rows alone, so
    an ungranted model's term degrades to "defined directly" — the same thing
    a term no document declares says."""
    c = seeded_app["client"]
    from src.repositories import glossary_repo, semantic_model_repo

    glossary_repo().create(id="g5", term="Seat", definition="One licensed user.")
    semantic_model_repo().upsert(
        id="manual/_/commercial",
        slug="commercial",
        name="Commercial model",
        description="",
        document="# fixture",
        document_json={
            "semantic_model": [
                {
                    "name": "commercial",
                    "datasets": [],
                    "custom_extensions": [{"vendor_name": "AGNES", "data": {"glossary": [{"term": "Seat"}]}}],
                }
            ]
        },
        spec_version="0.2.0.dev0",
        content_hash="hash-commercial",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )

    admin = _cite(c, seeded_app["admin_token"], "glossary", "Seat").json()
    assert [m["slug"] for m in admin["defined_in"]] == ["commercial"]

    r = _cite(c, seeded_app["analyst_token"], "glossary", "Seat")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok"
    assert r.json()["defined_in"] == []
    assert "Commercial model" not in r.text


# ── the table's gate, and its column list's second gate ─────────────────────


def test_a_table_outside_every_package_the_caller_holds_is_a_denial(seeded_app):
    """The gate `/catalog/t/{id}` applies, in the same order: admin god-mode, a
    grant on ANY Data Package containing the table, then the table-level check."""
    c = seeded_app["client"]
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="salaries", name="salaries", source_type="keboola")

    denied = _cite(c, seeded_app["analyst_token"], "table", "salaries")
    assert denied.status_code == 403
    assert "salaries" in denied.json()["detail"]

    allowed = _cite(c, seeded_app["admin_token"], "table", "salaries").json()
    assert allowed["status"] == "ok"
    assert allowed["title"] == "salaries"


def test_a_table_that_is_not_registered_says_so(seeded_app):
    body = _cite(seeded_app["client"], seeded_app["admin_token"], "table", "not_a_table").json()
    assert body["status"] == "missing"
    assert "no table with that id" in body["detail"].lower()


def test_an_unprofiled_table_says_why_it_has_no_columns(seeded_app):
    """An empty column list is a real state — registered, never synced or
    profiled here. A panel that simply showed nothing would read as a panel
    that failed."""
    c = seeded_app["client"]
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="never_synced", name="never_synced", source_type="keboola")
    body = _cite(c, seeded_app["admin_token"], "table", "never_synced").json()
    assert body["columns"] == []
    assert "No column list yet" in (body["detail"] or "")


def test_the_panel_and_the_table_page_resolve_columns_through_one_helper(seeded_app):
    """`/catalog/t/{id}` and this endpoint must never list different columns
    for one table: the access policy that hides a column on the page but not in
    the panel is a leak, not a cosmetic drift. Asserted on the seam rather
    than on two rendered outputs — there is exactly one function."""
    import inspect

    from app.api import catalog as catalog_api
    from app.api import chat_citation

    assert "table_columns(conn, user, ref, table)" in inspect.getsource(chat_citation._table)
    assert "table_columns(conn, user, table_id, table)" in inspect.getsource(catalog_api.get_catalog_table_detail)


def test_the_schema_fallback_uses_the_resolver_that_can_actually_be_built():
    """Regression: the fallback was written as `BqAccess()`, whose constructor
    requires `projects` — so it raised TypeError on EVERY call and was
    swallowed by its own `except`. Every table with no `table_profiles` row
    showed an empty column list on `/catalog/t/{id}`, and the only trace was a
    WARNING nobody read. `get_bq_access()` resolves the configured projects and
    returns a not-configured stub on an instance with no BigQuery, so a local
    or materialized table introspects either way."""
    src = _code_only(_read(Path("app/web/catalog_view.py")))
    assert "bq=get_bq_access()" in src
    assert "BqAccess()" not in src


# ── documents ───────────────────────────────────────────────────────────────


def test_a_model_page_opened_from_the_panel_also_goes_back_to_the_conversation(seeded_app):
    """The provenance line's model link leaves the panel too, so it carries the
    conversation like every other door — and the model detail page draws its
    OWN back link rather than going through the detail macro, so it needed
    covering separately. (Devin Review.)"""
    c, token = seeded_app["client"], seeded_app["admin_token"]
    from src.repositories import semantic_model_repo

    semantic_model_repo().upsert(
        id="manual/_/backtest",
        slug="backtest",
        name="Backtest model",
        description="",
        document="# fixture",
        document_json={"semantic_model": [{"name": "backtest", "datasets": []}]},
        spec_version="0.2.0.dev0",
        content_hash="hash-backtest",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )

    page = c.get("/semantic-layer/backtest", params={"from_chat": "chat_abc-1"}, headers=_auth(token)).text
    assert "Back to the conversation" in page
    assert "/chat?session=chat_abc-1" in page

    # …and it survives moving around INSIDE that page. The first render was
    # never the hard part: the page's own tab links dropped the parameter, so
    # one click on "Metrics" and the way back was gone. (Devin Review.)
    tabs = re.findall(r'href="(/semantic-layer/backtest\?tab=[^"]*)"', page)
    assert tabs, "the model page draws tab links"
    assert all("from_chat=chat_abc-1" in t for t in tabs), f"a tab link dropped the conversation: {tabs}"

    plain = c.get("/semantic-layer/backtest", headers=_auth(token)).text
    assert "Back to the conversation" not in plain and "/semantic-layer" in plain
    assert not re.findall(r'href="/semantic-layer/backtest\?tab=[^"]*from_chat', plain), (
        "an ordinary visit must not grow the parameter"
    )


def test_a_document_citation_that_matches_nothing_says_only_that(seeded_app):
    """Zero matches is `status="missing"`, and the sentence states only that
    reason — it must not also hedge about an ambiguous match that did not
    happen here (#2591: the two outcomes used to share one message, which was
    false in the OTHER branch; a reader must not learn to distrust either)."""
    body = _cite(seeded_app["client"], seeded_app["analyst_token"], "document", "nothing_here.pdf").json()
    assert body["status"] == "missing"
    assert "nothing here is named that" in body["detail"]
    assert "more than one" not in body["detail"]
    assert body["candidates"] == []


def _make_collection(*, owner: str, slug: str) -> str:
    from src.repositories import file_corpora_repo

    return file_corpora_repo().create(name=slug, slug=slug, description=None, created_by=owner)


def _add_file(corpus_id: str, filename: str) -> str:
    from src.repositories import corpus_files_repo

    return corpus_files_repo().add(
        corpus_id=corpus_id,
        filename=filename,
        sha256="s",
        file_type="pdf",
        size_bytes=10,
        storage_path=f"/blobs/{filename}",
    )


def test_a_document_citation_matching_more_than_one_file_lists_them_to_pick_from(seeded_app):
    """The common case on a real corpus (#2591): the same deliverable filed in
    more than one place. Caller is an admin — `accessible_collection_ids`
    already returns "everything" for them, matching the issue's own repro, so
    this is not an RBAC narrowing artifact."""
    cid_a = _make_collection(owner="admin1", slug="finance-a")
    cid_b = _make_collection(owner="admin1", slug="finance-b")
    fid_a = _add_file(cid_a, "Report.pdf")
    fid_b = _add_file(cid_b, "Report.pdf")

    body = _cite(seeded_app["client"], seeded_app["admin_token"], "document", "Report.pdf").json()

    assert body["status"] == "ambiguous"
    # Neither of the old branch's two claims: something DID match, and it did
    # not match only once.
    assert "No file" not in body["detail"]
    assert body["href"] is None, "no single door — the candidates are the doors"
    urls = {c["url"] for c in body["candidates"]}
    assert urls == {f"/library/finance-a/f/{fid_a}", f"/library/finance-b/f/{fid_b}"}
    collections = {c["collection"] for c in body["candidates"]}
    assert collections == {"finance-a", "finance-b"}, "each candidate says WHERE it lives, not just its name"


def test_an_inaccessible_copy_never_pads_the_ambiguous_list(seeded_app):
    """The ambiguous branch is scoped by the same RBAC rule as the single-match
    case — a file the caller cannot reach must not appear as one of the
    choices, and must not even flip an otherwise-single match into a false
    ambiguity."""
    _add_file(_make_collection(owner="someone_else", slug="private-docs"), "Report.pdf")
    cid = _make_collection(owner="analyst1", slug="analyst-owned")
    fid = _add_file(cid, "Report.pdf")

    body = _cite(seeded_app["client"], seeded_app["analyst_token"], "document", "Report.pdf").json()

    assert body["status"] == "ok"
    assert body["href"] == f"/library/analyst-owned/f/{fid}"


def test_the_panel_asks_the_collections_endpoint_for_a_documents_text(seeded_app):
    """Never re-implemented here: that endpoint is where the tiered-audience
    text gate lives, where paging is solved, and where every non-text format
    already has an answer. The citation hands back the URL and nothing else."""
    import inspect

    from app.api import chat_citation

    src = inspect.getsource(chat_citation._document)
    assert "/api/collections/" in src and "/preview" in src
    assert "_document_text_visible" not in _code_only(src), "the text gate has one home and this is not it"


# ── the vocabulary ──────────────────────────────────────────────────────────


def test_every_verifiable_kind_can_open_a_panel_and_nothing_else_can(seeded_app):
    """The panel answers for `app.chat.sources.VERIFIABLE_KINDS` — every kind
    except `assumption`, which names nothing to open."""
    from app.api.chat_citation import CITATION_KINDS
    from app.chat.sources import VERIFIABLE_KINDS

    assert set(CITATION_KINDS) == set(VERIFIABLE_KINDS)

    r = _cite(seeded_app["client"], seeded_app["analyst_token"], "assumption", "contractors excluded")
    assert r.status_code == 400


def test_a_ref_is_model_output_and_never_pasted_into_a_url(seeded_app):
    """Everything that reaches a href is model output or a stored name, and
    both land in a query string."""
    c, token = seeded_app["client"], seeded_app["admin_token"]
    from src.repositories import glossary_repo

    glossary_repo().create(id="g_url", term="gross & net margin?", definition="Both margins.")
    body = _cite(c, token, "glossary", "gross & net margin?").json()
    assert body["href"] == "/semantic-layer?tab=all_glossary&q=gross%20%26%20net%20margin%3F"

    for hostile in ("a#b", "a&b=c", 'a"b', "a<b>"):
        href = _cite(c, token, "glossary", hostile).json()["href"]
        assert "?tab=all_glossary" in href and href.count("?") == 1, f"{hostile!r} broke the query"


# ── the client renders what it is handed, and knows nothing else ────────────

#: A DOM small enough to read and large enough to run the real module.
_HARNESS = r"""
class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ""; this.textContent = "";
    this.hidden = false; this.attrs = {}; this.on = {}; this.isConnected = true; this.focused = 0;
  }
  appendChild(c) { this.children.push(c); return c; }
  insertBefore(c, ref) { const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; }
  replaceChildren(...c) { this.children = []; c.forEach((x) => this.appendChild(x)); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(t, fn) { (this.on[t] = this.on[t] || []).push(fn); }
  click() { (this.on.click || []).forEach((fn) => fn({})); }
  focus() { this.focused += 1; }
  get classList() {
    const self = this;
    const words = () => self.className.split(/\s+/).filter(Boolean);
    return {
      contains: (c) => words().includes(c),
      add: (c) => { if (!words().includes(c)) self.className = [...words(), c].join(" "); },
      remove: (c) => { self.className = words().filter((x) => x !== c).join(" "); },
    };
  }
  // Own text AND children's: the real DOM keeps both when textContent is set
  // before an icon is appended, which is exactly how a labelled link is built.
  get text() {
    return [this.textContent, ...this.children.map((c) => c.text)].filter(Boolean).join(" ");
  }
  find(cls) {
    const out = [];
    for (const c of this.children) {
      if ((c.className || "").split(/\s+/).includes(cls)) out.push(c);
      out.push(...(c.find ? c.find(cls) : []));
    }
    return out;
  }
}
const body = new El("body");
const docListeners = {};
globalThis.document = {
  body,
  createElement: (t) => new El(t),
  createElementNS: (_ns, t) => new El(t),
  createTextNode: (s) => { const n = new El("#text"); n.textContent = String(s); return n; },
  addEventListener: (t, fn) => { (docListeners[t] = docListeners[t] || []).push(fn); },
  dispatchEvent: (e) => { (docListeners[e.type] || []).forEach((fn) => fn(e)); return true; },
};
globalThis.window = globalThis;
globalThis.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = (init || {}).detail; } };

const ASKED = [];
let RESPONSES = [];
globalThis.fetch = async (url) => {
  ASKED.push(url);
  const r = RESPONSES.shift();
  if (!r) throw new Error("no scripted response for " + url);
  if (r.throws) throw new Error("network");
  return { ok: r.status >= 200 && r.status < 300, status: r.status, json: async () => r.body };
};
const settle = () => new Promise((r) => setTimeout(r, 0));
const panel = () => body.children[0];
// The full preview surface, loaded on the chat page as a classic script.
globalThis.openFilePreview = () => {};
"""


def _run(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = _HARNESS + f'const M = await import("file://{PANEL_JS}");\n' + script
    out = subprocess.run([node, "--input-type=module", "-e", src], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_METRIC = {
    "kind": "metric",
    "ref": "finance/mrr",
    "status": "ok",
    "eyebrow": "Metric",
    "title": "Monthly Recurring Revenue",
    "subtitle": "finance/mrr",
    "summary": "Normalized monthly subscription revenue.",
    "detail": None,
    "defined_in": [{"title": "Finance model", "href": "/semantic-layer/finance"}],
    "defined_in_label": "Defined in",
    "facts": [{"label": "Grain", "value": "monthly"}],
    "blocks": [{"label": "SQL", "code": "SELECT 1"}],
    "lists": [],
    "columns": [],
    "terms": [{"label": "subscriptions", "kind": "table", "ref": "subscriptions"}],
    "href": "/semantic-layer?tab=all_metrics&q=finance%2Fmrr",
    "href_label": "Open in Definitions",
    "preview": None,
}

_TABLE = {
    **_METRIC,
    "kind": "table",
    "ref": "subscriptions",
    "eyebrow": "Table",
    "title": "subscriptions",
    "subtitle": "subscriptions",
    "summary": "One row per subscription month.",
    "defined_in": [],
    "defined_in_label": None,
    "blocks": [],
    "terms": [],
    "columns": [{"name": "amount", "type": "DECIMAL"}, {"name": "email", "type": "VARCHAR", "masked": True}],
    "href": "/catalog/t/subscriptions",
    "href_label": "Open the table page",
}


def test_the_metric_door_uses_the_name_the_tab_actually_indexes(seeded_app):
    """The All-metrics tab filters on what the ROW says — name, display name,
    description, synonyms (`data-ft`) — never on the registry id. A `metric:`
    line carries the id, so sending the id through `?q=` opened the page
    filtered to nothing: the one door out of the panel landed on "Nothing
    matches that search" for a metric that exists. (Review.)"""
    c, token = seeded_app["client"], seeded_app["admin_token"]
    from src.repositories import metric_repo

    metric_repo().create(
        id="finance/mrr", name="mrr", display_name="Monthly Recurring Revenue", category="finance", sql="SELECT 1"
    )
    body = _cite(c, token, "metric", "finance/mrr").json()
    assert body["href"] == "/semantic-layer?tab=all_metrics&q=mrr", "the row's own name, not its id"

    page = c.get("/semantic-layer", params={"tab": "all_metrics"}, headers=_auth(token)).text
    ft = re.findall(r'data-ft="([^"]*)"', page)
    assert any("mrr" in f for f in ft), "the name is what the tab indexes"
    assert not any("finance/mrr" in f for f in ft), "…and the id is not, which is the whole bug"


def test_the_client_renders_the_payload_and_asks_one_endpoint():
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}];
M.openCitationPanel({kind: "metric", ref: "finance/mrr"});
await settle();
process.stdout.write(JSON.stringify({
  asked: ASKED,
  title: panel().find("cloud-chat-cite-title")[0].text,
  model: panel().find("cloud-chat-cite-model").map((n) => n.text),
  code: panel().find("cloud-chat-cite-code").map((n) => n.text),
  refs: panel().find("cloud-chat-cite-ref").map((n) => n.text),
  door: panel().find("cloud-chat-cite-open").map((n) => [n.text, n.href, n.target]),
}));
"""
        % json.dumps(_METRIC)
    )
    assert res["asked"] == ["/api/chat/citation?kind=metric&ref=finance%2Fmrr"], (
        "one read, server-side — the four kinds' access rules are not the browser's to hold"
    )
    assert res["title"] == "Monthly Recurring Revenue"
    assert "Defined in" in res["model"][0] and "Finance model" in res["model"][0]
    assert res["code"] == ["SELECT 1"]
    assert res["refs"] == ["subscriptions"], "the tables a metric reads are citable things of their own"
    assert res["door"] == [["Open in Definitions", "/semantic-layer?tab=all_metrics&q=finance%2Fmrr", "_blank"]], (
        "the page the chip used to go to is still a door — in a new tab, so being curious costs nothing"
    )


def test_a_masked_column_is_still_labelled_masked():
    """The table page that lists it says so; a panel that quietly dropped the
    badge would be the friendlier of two answers and the wrong one."""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}];
M.openCitationPanel({kind: "table", ref: "subscriptions"});
await settle();
process.stdout.write(JSON.stringify({
  cols: panel().find("cloud-chat-cite-col-name").map((n) => n.text),
  masked: panel().find("cloud-chat-cite-col-masked").map((n) => n.text),
  heading: panel().find("cloud-chat-cite-section-title").map((n) => n.text),
}));
"""
        % json.dumps(_TABLE)
    )
    assert res["cols"] == ["amount", "email"]
    assert res["masked"] == ["masked"]
    assert "Columns (2)" in res["heading"]


_AMBIGUOUS_DOCUMENT = {
    **_METRIC,
    "kind": "document",
    "ref": "Report.pdf",
    "status": "ambiguous",
    "title": "Report.pdf",
    "subtitle": None,
    "summary": None,
    "detail": "2 files you can open match this citation by name — pick the one the answer meant.",
    "defined_in": [],
    "defined_in_label": None,
    "blocks": [],
    "terms": [],
    "columns": [],
    "candidates": [
        {
            "title": "Report.pdf",
            "path": "Finance A/Report.pdf",
            "collection": "finance-a",
            "url": "/library/finance-a/f/1",
        },
        {"title": "Report.pdf", "path": None, "collection": "finance-b", "url": "/library/finance-b/f/2"},
    ],
    "href": None,
    "href_label": "Open the file page",
    "preview": None,
}


def test_an_ambiguous_document_lists_every_candidate_as_a_real_link_not_a_guess():
    """The panel's own answer to #2591: several accessible files share the
    name, so it offers every one of them as somewhere to actually go, rather
    than a dead label or a single guessed link."""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}];
M.openCitationPanel({kind: "document", ref: "Report.pdf"});
await settle();
process.stdout.write(JSON.stringify({
  stateTitle: panel().find("cloud-chat-cite-state-title").map((n) => n.text),
  stateBody: panel().find("cloud-chat-cite-state-body").map((n) => n.text),
  candidates: panel().find("cloud-chat-cite-candidate").map((n) => [n.text, n.href, n.target, n.rel]),
  meta: panel().find("cloud-chat-cite-candidate-meta").map((n) => n.text),
  notes: panel().find("cloud-chat-cite-note").map((n) => n.text),
}));
"""
        % json.dumps(_AMBIGUOUS_DOCUMENT)
    )
    assert res["stateTitle"] == ["More than one file matches this citation"]
    assert "pick the one" in res["stateBody"][0]
    assert res["candidates"] == [
        ["Report.pdf", "/library/finance-a/f/1", "_blank", "noopener"],
        ["Report.pdf", "/library/finance-b/f/2", "_blank", "noopener"],
    ]
    assert res["meta"] == ["finance-a — Finance A/Report.pdf", "finance-b"]
    # The state block already said `detail` — a second, unheaded copy of the
    # same sentence would be the panel repeating itself.
    assert res["notes"] == []


def test_an_ambiguous_documents_candidate_carries_the_conversation_back(seeded_app=None):
    """Same rule as the foot's door and a followed cross-reference: leaving
    the panel for a candidate's own page must not lose the way back to the
    conversation the reader opened it from."""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}];
M.setCitationReturn("chat_xyz-9");
M.openCitationPanel({kind: "document", ref: "Report.pdf"});
await settle();
process.stdout.write(JSON.stringify({
  href: panel().find("cloud-chat-cite-candidate")[0].href,
}));
"""
        % json.dumps(_AMBIGUOUS_DOCUMENT)
    )
    assert res["href"] == "/library/finance-a/f/1?from_chat=chat_xyz-9"


def test_a_denial_renders_the_servers_sentence_and_nothing_of_the_thing():
    res = _run(
        """
RESPONSES = [{status: 403, body: {detail: "'salaries' is not in a data package you have access to."}}];
M.openCitationPanel({kind: "table", ref: "salaries"});
await settle();
process.stdout.write(JSON.stringify({
  asked: ASKED.length,
  state: panel().find("cloud-chat-cite-state-title").map((n) => n.text),
  detail: panel().find("cloud-chat-cite-state-body").map((n) => n.text),
  facts: panel().find("cloud-chat-cite-meta").length,
  cols: panel().find("cloud-chat-cite-col-name").length,
  door: panel().find("cloud-chat-cite-open").length,
}));
"""
    )
    assert res["asked"] == 1, "a denial is an answer, not a reason to ask somewhere else"
    assert res["state"] == ["You cannot open this"]
    assert res["detail"] == ["'salaries' is not in a data package you have access to."]
    assert res["facts"] == 0 and res["cols"] == 0, "nothing of the thing may render"
    assert res["door"] == 0, "not even the door — it would 403 the same way, one page-load later"


def test_following_a_reference_inside_the_panel_can_be_walked_back():
    """A metric offers the tables it reads, a term its cross-references.
    Following one with no way back would replace a lost conversation with a
    lost definition."""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}, {status: 200, body: %s}, {status: 200, body: %s}];
M.openCitationPanel({kind: "metric", ref: "finance/mrr"});
await settle();
const backHiddenAtFirst = panel().find("cloud-chat-cite-back")[0] === undefined;
const back = body.children[0].children.find((c) => c.className === "cloud-chat-cite-back");
const hiddenFirst = back.hidden;
panel().find("cloud-chat-cite-ref")[0].click();
await settle();
const afterFollow = [panel().find("cloud-chat-cite-title")[0].text, back.hidden];
back.click();
await settle();
process.stdout.write(JSON.stringify({
  hiddenFirst, afterFollow,
  backTo: panel().find("cloud-chat-cite-title")[0].text,
  asked: ASKED,
}));
"""
        % (json.dumps(_METRIC), json.dumps(_TABLE), json.dumps(_METRIC))
    )
    assert res["hiddenFirst"] is True, "nothing to go back to on the first open"
    assert res["afterFollow"] == ["subscriptions", False]
    assert res["backTo"] == "Monthly Recurring Revenue"
    assert [u.split("kind=")[1] for u in res["asked"]] == [
        "metric&ref=finance%2Fmrr",
        "table&ref=subscriptions",
        "metric&ref=finance%2Fmrr",
    ]


def test_the_chip_that_opened_the_panel_closes_it_again():
    """The chip is the control, and a control that only ever turns something
    on is half a control. It still reports it handled the click — otherwise
    the second click leaves for the page."""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}];
const chip = new El("a");
M.openCitationPanel({kind: "metric", ref: "finance/mrr"}, chip);
await settle();
const opened = M.isCitationPanelOpen();
const handled = M.openCitationPanel({kind: "metric", ref: "finance/mrr"}, chip);
process.stdout.write(JSON.stringify({
  opened, handled, nowOpen: M.isCitationPanelOpen(), asked: ASKED.length, focused: chip.focused,
}));
"""
        % json.dumps(_METRIC)
    )
    assert res["opened"] is True and res["nowOpen"] is False
    assert res["handled"] is True, "the navigation must be cancelled on the closing click too"
    assert res["asked"] == 1, "closing is not a reason to fetch again"
    assert res["focused"] == 1, "focus goes back to the chip"


def test_a_second_chip_citing_the_same_thing_opens_it_rather_than_closing():
    """Two answers in one conversation routinely cite the same table. On claim
    equality alone the second chip closed the panel the first had opened and
    threw focus back to the first chip — a chip doing the opposite of what it
    says, in the commonest shape there is. (Devin Review.)"""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}, {status: 200, body: %s}];
const first = new El("a");
const second = new El("a");
M.openCitationPanel({kind: "table", ref: "subscriptions"}, first);
await settle();
M.openCitationPanel({kind: "table", ref: "subscriptions"}, second);
await settle();
const stillOpen = M.isCitationPanelOpen();
// …and NOW the second chip is the one that closes it, and takes focus back.
M.openCitationPanel({kind: "table", ref: "subscriptions"}, second);
process.stdout.write(JSON.stringify({
  stillOpen, closed: !M.isCitationPanelOpen(), asked: ASKED.length,
  firstFocused: first.focused, secondFocused: second.focused,
}));
"""
        % (json.dumps(_TABLE), json.dumps(_TABLE))
    )
    assert res["stillOpen"] is True, "a different chip with the same citation must open, not close"
    assert res["asked"] == 2, "and repaint for the answer it belongs to"
    assert res["firstFocused"] == 0, "focus must not jump to a chip the reader did not click"
    assert res["closed"] is True and res["secondFocused"] == 1, "the panel is now the second chip's to close"


def test_a_pdfs_extracted_text_is_shown_rather_than_thrown_away():
    """The collections preview attaches a medium's ingested text alongside
    `kind: "pdf"`/`"image"` — deliberately, for readers that cannot draw the
    medium, and its own comment says a PDF usually has text. Keying on
    `kind === "text"` threw that away and told the reader to go open the file,
    which is the answer this panel exists to avoid giving. (Devin Review.)"""
    doc = {**_TABLE, "kind": "document", "columns": [], "preview": {"url": "/api/collections/c/files/f/preview"}}
    res = _run(
        """
RESPONSES = [{status: 200, body: %s},
             {status: 200, body: {kind: "pdf", text: "Board notes for Q3.", truncated: false,
                                  raw_url: "/api/collections/c/files/f/raw"}}];
M.openCitationPanel({kind: "document", ref: "board.pdf"});
await settle(); await settle();
process.stdout.write(JSON.stringify({
  excerpt: panel().find("cloud-chat-cite-excerpt").map((n) => n.text),
  door: panel().find("cloud-chat-cite-retry").map((n) => n.text),
}));
"""
        % json.dumps(doc)
    )
    assert res["excerpt"] == ["Board notes for Q3."], "the text is what the document SAYS — show it here"
    assert res["door"] == ["Open the preview"], (
        "and the medium still deserves a door: a deck is both what it says and what it looks like"
    )


def test_a_dead_cross_reference_is_not_a_control():
    res = _run(
        """
const DEAD = {...%s, terms: [{label: "Vanished concept", kind: null, ref: null},
                             {label: "Real term", kind: "glossary", ref: "Real term"}]};
RESPONSES = [{status: 200, body: DEAD}];
M.openCitationPanel({kind: "glossary", ref: "Anything"});
await settle();
process.stdout.write(JSON.stringify({
  refs: panel().find("cloud-chat-cite-ref").map((n) => [n.tagName, n.className, n.text]),
}));
"""
        % json.dumps(_METRIC)
    )
    dead, live = res["refs"]
    assert dead[0] == "span" and "is-dead" in dead[1], "a dead link is worse than an unlinked word"
    assert live[0] == "button"


def test_nothing_to_preview_renders_no_preview_heading():
    """A "PREVIEW" heading over "No preview is available for this format" is a
    labelled empty box, and reads as something failing rather than as
    something absent. The heading arrives only once there is something under
    it. (Review.)"""
    doc = {**_TABLE, "kind": "document", "columns": [], "preview": {"url": "/api/collections/c/files/f/preview"}}
    res = _run(
        """
const DOC = %s;
RESPONSES = [{status: 200, body: DOC}, {status: 200, body: {kind: "none", reason: "Not ingested yet."}},
             {status: 200, body: DOC}, {status: 200, body: {kind: "text", text: "Board notes.", truncated: false}}];
M.openCitationPanel({kind: "document", ref: "a.pptx"});
await settle(); await settle();
const empty = panel().find("cloud-chat-cite-section-title").map((n) => n.text);
M.closeCitationPanel();
M.openCitationPanel({kind: "document", ref: "a.txt"});
await settle(); await settle();
process.stdout.write(JSON.stringify({
  empty, withText: panel().find("cloud-chat-cite-section-title").map((n) => n.text),
}));
"""
        % json.dumps(doc)
    )
    assert "Preview" not in res["empty"], "no heading over nothing"
    assert "Preview" in res["withText"], "…and a heading once there is text under it"


def test_a_format_the_panel_cannot_draw_offers_the_full_preview_but_an_empty_one_does_not():
    """`kind: "none"` is the exception: the modal would open and say the same
    sentence the panel just said. An affordance that can only repeat itself
    teaches the reader to stop trusting the ones beside it."""
    doc = {**_TABLE, "kind": "document", "columns": [], "preview": {"url": "/api/collections/c/files/f/preview"}}
    res = _run(
        """
const DOC = %s;
RESPONSES = [{status: 200, body: DOC}, {status: 200, body: {kind: "pdf", reason: null}},
             {status: 200, body: DOC}, {status: 200, body: {kind: "none", reason: "Not ingested yet."}},
             {status: 200, body: DOC}, {status: 200, body: {kind: "text", text: "Board notes.", truncated: false}}];
M.openCitationPanel({kind: "document", ref: "a.pdf"});
await settle(); await settle();
const drawable = panel().find("cloud-chat-cite-retry").map((n) => n.text);
M.closeCitationPanel();
M.openCitationPanel({kind: "document", ref: "a.pdf"});
await settle(); await settle();
const empty = panel().find("cloud-chat-cite-retry").map((n) => n.text);
M.closeCitationPanel();
M.openCitationPanel({kind: "document", ref: "a.pdf"});
await settle(); await settle();
process.stdout.write(JSON.stringify({
  drawable, empty, excerpt: panel().find("cloud-chat-cite-excerpt").map((n) => n.text),
}));
"""
        % json.dumps(doc)
    )
    assert res["drawable"] == ["Open the preview"], "a PDF the panel cannot draw gets a door to the one that can"
    assert res["empty"] == [], "nothing to preview means no button that would say so again"
    assert res["excerpt"] == ["Board notes."], "text renders in the panel, where the reader already is"


def test_the_panel_carries_the_chips_verdict():
    """The chip renders three states and `renderSourcesChips` calls the middle
    one "the point of the whole feature". Clicking the chip now opens the
    panel, so a panel that dropped the verdict would answer "is this number
    trustworthy?" with an authoritative-looking definition and no trace of the
    doubt. (Review.)"""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}, {status: 200, body: %s}, {status: 200, body: %s}];
const out = {};
for (const v of [false, true, null]) {
  M.closeCitationPanel();
  M.openCitationPanel({kind: "metric", ref: "finance/mrr", verified: v});
  await settle();
  out[String(v)] = panel().find("cloud-chat-cite-verdict").map((n) => [n.className, n.text]);
}
process.stdout.write(JSON.stringify(out));
"""
        % (json.dumps(_METRIC), json.dumps(_METRIC), json.dumps(_METRIC))
    )
    (unverified,) = res["false"]
    assert "is-unverified" in unverified[0] and "nothing ran on it" in unverified[1]
    (ok,) = res["true"]
    assert "is-ok" in ok[0] and "used this" in ok[1]
    assert res["null"] == [], "nothing to check against — the chip stays neutral and so does this"


def test_a_followed_cross_reference_does_not_inherit_the_verdict():
    """A verdict belongs to the source claim rendered under ONE answer. A
    cross-reference the server offered is not a claim that answer made, so it
    carries none — and Back must restore the one it returns to. Held in a
    module-level variable, following a verified metric's table reported the
    metric's evidence for a table nothing ran on. (Devin Review.)"""
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}, {status: 200, body: %s}, {status: 200, body: %s}];
M.openCitationPanel({kind: "metric", ref: "finance/mrr", verified: true});
await settle();
const onClaim = panel().find("cloud-chat-cite-verdict").map((n) => n.text);
panel().find("cloud-chat-cite-ref")[0].click();
await settle();
const onFollowed = panel().find("cloud-chat-cite-verdict").map((n) => n.text);
const back = body.children[0].children.find((c) => c.className === "cloud-chat-cite-back");
back.click();
await settle();
process.stdout.write(JSON.stringify({
  onClaim, onFollowed, afterBack: panel().find("cloud-chat-cite-verdict").map((n) => n.text),
}));
"""
        % (json.dumps(_METRIC), json.dumps(_TABLE), json.dumps(_METRIC))
    )
    assert len(res["onClaim"]) == 1 and "used this" in res["onClaim"][0]
    assert res["onFollowed"] == [], "the table is not something this answer claimed"
    assert res["afterBack"] == res["onClaim"], "Back restores the claim's own verdict"


def test_deleting_the_open_conversation_takes_its_panel_with_it():
    """`openSession` closes the panel on a switch; deletion is the other way an
    active session ends. It left the panel standing beside a new-chat empty
    state with every door carrying the deleted chat's id. (Devin Review.)"""
    js = _read(CHAT_JS)
    body = js[js.index("async function archiveSession(") :]
    body = body[: body.index("Conversation archived")]
    assert "closeCitationPanel(false);" in body and "setCitationReturn(null);" in body


def test_the_chip_hands_the_panel_its_verdict():
    js = _read(CHAT_JS)
    assert "openCitationPanel({ kind: c.kind, ref: c.ref, verified: c.verified }, chip)" in js


def test_the_panel_yields_the_right_hand_slot_to_the_files_drawer():
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}];
M.openCitationPanel({kind: "metric", ref: "finance/mrr"});
await settle();
const before = M.isCitationPanelOpen();
document.dispatchEvent(new CustomEvent("chat:side-panel-open", {detail: "files"}));
process.stdout.write(JSON.stringify({before, after: M.isCitationPanelOpen(), bodyClass: body.className}));
"""
        % json.dumps(_METRIC)
    )
    assert res["before"] is True and res["after"] is False
    assert "chat-citation-open" not in res["bodyClass"]


def test_escape_closes_and_focus_goes_back_to_the_chip():
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}];
const chip = new El("a");
M.openCitationPanel({kind: "metric", ref: "finance/mrr"}, chip);
await settle();
const open = M.isCitationPanelOpen();
docListeners["keydown"].forEach((fn) => fn({key: "Escape"}));
process.stdout.write(JSON.stringify({open, closed: !M.isCitationPanelOpen(), focused: chip.focused}));
"""
        % json.dumps(_METRIC)
    )
    assert res["open"] is True and res["closed"] is True and res["focused"] == 1


def test_a_failed_request_offers_a_retry_rather_than_a_dead_panel():
    res = _run(
        """
RESPONSES = [{throws: true}, {status: 200, body: %s}];
M.openCitationPanel({kind: "metric", ref: "finance/mrr"});
await settle();
const first = panel().find("cloud-chat-cite-state-title").map((n) => n.text);
panel().find("cloud-chat-cite-retry")[0].click();
await settle();
process.stdout.write(JSON.stringify({first, after: panel().find("cloud-chat-cite-title")[0].text}));
"""
        % json.dumps(_METRIC)
    )
    assert res["first"] == ["Could not load this"]
    assert res["after"] == "Monthly Recurring Revenue"


def test_the_client_holds_no_copy_of_any_access_rule():
    """The whole point of the server read. If this file ever learns what a
    Data Package is, there are two answers to "may this caller see it" and one
    of them is in a browser."""
    src = _code_only(_read(PANEL_JS))
    for leak in ("accessible", "data package", "get_accessible", "is_admin", "resource_grant"):
        assert leak not in src.lower(), f"the panel must not reason about access ({leak})"
    imports = re.findall(r'^import .*? from "(.+?)";', _read(PANEL_JS), re.MULTILINE)
    assert imports == ["./chat_icons.js"], "the panel must not reach into chat.js for the slot it shares"


# ── leaving the panel, and coming back ──────────────────────────────────────


def test_a_page_opened_from_the_panel_goes_back_to_the_conversation(seeded_app):
    """Landing on a detail page from a citation and pressing Back used to drop
    the reader in the Library — somewhere they had never been, in the middle of
    a session they were reading. That is #2141 item 3's bug in a new place, and
    the rule the crumb block already states: the arrow belongs to the place the
    reader actually came from."""
    c = seeded_app["client"]
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="orders", name="orders", source_type="keboola")

    plain = _spa_bootstrap(c.get("/catalog/t/orders", headers=_auth(seeded_app["admin_token"])).text)
    assert "chat_return" not in plain, "an ordinary visit keeps the page's own back link"

    from_chat = _spa_bootstrap(
        c.get("/catalog/t/orders", params={"from_chat": "chat_abc-1"}, headers=_auth(seeded_app["admin_token"])).text
    )
    assert from_chat["chat_return"] == {"href": "/chat?session=chat_abc-1", "label": "Back to the conversation"}

    # …and on the list page the metric/glossary doors open, which draws its own
    # back link rather than going through the detail macro. Every destination
    # this panel can reach has to honour it, or the fix is a coin toss from the
    # reader's side.
    defs = c.get(
        "/semantic-layer",
        params={"tab": "all_glossary", "from_chat": "chat_abc-1"},
        headers=_auth(seeded_app["admin_token"]),
    ).text
    assert "Back to the conversation" in defs
    assert "/chat?session=chat_abc-1" in defs
    plain_defs = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"])).text
    assert "Back to the conversation" not in plain_defs


def test_the_back_target_survives_a_request_with_no_query_params():
    """`chat_return` is a CHROME key, and `_chrome_ctx` is documented as
    serving pages "rendered from a minimal context" — tests and internal
    callers hand it request stubs carrying only what the page needs. A chrome
    key that demands a full Request turns every one of those into a 500, which
    is how this first showed up (CI, tests/test_prompts_divergence.py)."""
    from app.web.router import _chat_return

    class _Minimal:
        pass

    assert _chat_return(_Minimal()) is None


def test_the_back_target_is_built_from_an_id_and_never_from_a_url():
    """`?from_chat=` decides where a Back link points on every detail page at
    once, so it is a whitelist of the shape a session id takes — not a path,
    not a host, not a scheme. The server builds the one link itself."""
    from app.web.router import _chat_return

    class _Req:
        def __init__(self, q):
            self.query_params = q

    assert _chat_return(_Req({})) is None
    assert _chat_return(_Req({"from_chat": "demo-1_x"}))["href"] == "/chat?session=demo-1_x"
    for hostile in ("//evil.example", "https://evil.example", "/logout", "a/../b", "x" * 200, ""):
        assert _chat_return(_Req({"from_chat": hostile})) is None, f"{hostile!r} must not reach a Back link"


def test_every_way_out_of_the_panel_carries_the_conversation():
    res = _run(
        """
RESPONSES = [{status: 200, body: %s}, {status: 200, body: %s}];
M.setCitationReturn("chat_abc-1");
M.openCitationPanel({kind: "metric", ref: "finance/mrr"});
await settle();
const withReturn = panel().find("cloud-chat-cite-open")[0].href;
const modelLink = panel().find("cloud-chat-cite-model")[0].children.find((c) => c.tagName === "a").href;
M.closeCitationPanel();
M.setCitationReturn(null);
M.openCitationPanel({kind: "metric", ref: "finance/mrr"});
await settle();
process.stdout.write(JSON.stringify({withReturn, modelLink, without: panel().find("cloud-chat-cite-open")[0].href}));
"""
        % (json.dumps(_METRIC), json.dumps(_METRIC))
    )
    assert res["withReturn"] == "/semantic-layer?tab=all_metrics&q=finance%2Fmrr&from_chat=chat_abc-1", (
        "appended to the query the href already has, not pasted onto it"
    )
    assert res["modelLink"] == "/semantic-layer/finance?from_chat=chat_abc-1", (
        "the provenance link leaves the panel too, and comes back to the same place"
    )
    assert res["without"] == "/semantic-layer?tab=all_metrics&q=finance%2Fmrr", (
        "no conversation, no parameter — the page's own back link is correct then"
    )


def test_the_door_is_not_stranded_at_the_bottom_of_an_empty_panel():
    """On a three-line glossary term the one way out sat six hundred pixels
    below the thing it was about, in empty space. The body takes the height it
    needs and the foot follows it up; only content that actually fills the
    panel pushes the door back down."""
    css = _read(CHAT_CSS)
    body = css[css.index(".cloud-chat-cite-body {") :]
    body = body[: body.index("}")]
    assert "flex: 0 1 auto" in body, "a body that takes every spare pixel pins the foot to the floor"
    door = css[css.index(".cloud-chat-cite-open {") :]
    door = door[: door.index("}")]
    assert "border:" in door and "width: 100%" in door, (
        "the one control that LEAVES the panel must not read as a footnote in the corner"
    )


# ── the wiring in chat.js ───────────────────────────────────────────────────


def test_the_chip_keeps_its_href_and_only_takes_a_plain_left_click():
    """Progressive enhancement, and not as a formality: cmd-click, middle-click
    and "open in new tab" are how readers keep a citation around, and a module
    that failed to load must still leave a working link."""
    js = _read(CHAT_JS)
    block = js[js.index("if (opensPanel) {") :]
    block = block[: block.index("// The category and the verdict left the chip's FACE")]
    for mod in ("metaKey", "ctrlKey", "shiftKey", "altKey"):
        assert mod in block, f"{mod} must pass through to the browser's own link handling"
    assert (
        "if (openCitationPanel({ kind: c.kind, ref: c.ref, verified: c.verified }, chip)) e.preventDefault();" in block
    )
    assert "if (href) chip.href = href;" in js, "the chip stays an anchor to the page it always went to"


def test_switching_conversations_closes_the_panel():
    """It is pinned beside ONE answer, and opening another session wipes the
    transcript that answer lives in — leaving a definition from the previous
    conversation next to a new one, with the chip it came from gone.

    A reconnect is not a switch. Found by reading the panel and watching it
    vanish: `ensureWsReady` re-enters `openSession` for the CURRENT
    conversation whenever the socket drops."""
    js = _read(CHAT_JS)
    body = js[js.index("async function openSession(") :]
    body = body[: body.index("currentChatId = chatId;")]
    assert "if (_switchingSession) closeCitationPanel(false);" in body, (
        "the panel belongs to the conversation being left — and ONLY to a real switch: "
        "ensureWsReady re-enters openSession for the current conversation on every dropped "
        "socket, and closing on those takes the panel away mid-read"
    )


def test_the_two_panels_arbitrate_one_slot(seeded_app=None):
    js = _read(CHAT_JS)
    assert 'document.dispatchEvent(new CustomEvent("chat:side-panel-open", { detail: "files" }));' in js
    assert 'if (e.detail !== "files" && drawerOpen()) closeFilesDrawer();' in js


def test_an_open_panel_makes_the_thread_narrower_instead_of_covering_it():
    """The thread's pieces are positioned absolutely against `.cloud-chat-main`
    so they can stack under the frosted bands, which is exactly why
    `padding-right` on that column moved none of them: an absolutely positioned
    child resolves `right: 0` against its container's PADDING box, padding
    included. Both side panels therefore sat ON TOP of the conversation — the
    end of every line, and the right of the sources row, disappeared under
    them. A citation panel that covers the answer it is being compared against
    is the feature failing at its one job."""
    css = _read(CHAT_CSS)
    block = css[css.index(".cloud-chat-cite-panel {") :]
    block = block[: block.index("}")]
    for rule in ("position: fixed", "right: 0", "border-left", "z-index: 40"):
        assert rule in block, f"the panel must sit where the files drawer sits ({rule})"
    assert "body.chat-files-open { --chat-side-panel-w: 380px; }" in css
    assert "body.chat-citation-open { --chat-side-panel-w: 440px; }" in css
    for selector in (
        ".cloud-chat-shell.has-thread .cloud-chat-thread-header,",
        ".cloud-chat-shell.has-thread .cloud-chat-messages,",
        ".cloud-chat-shell.has-thread .cloud-chat-main::before,",
        ".cloud-chat-shell.has-thread .cloud-chat-main::after {",
    ):
        assert selector in css, f"{selector} must make room, or the panel covers the answer"
    assert "right: var(--chat-side-panel-w, 0px);" in css
