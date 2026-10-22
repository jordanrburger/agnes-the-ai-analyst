"""The SharePoint connect wizard on /admin/data-sources (spec 2026-08-27
§13.2): a source *type* on the existing picker, three steps
(connect -> scope -> share) in its own drawer — no new nav item, no new
page. Depth here is page-shell markers the JS hangs off + the verbatim
copy the spec pins; the endpoints themselves are covered in
tests/test_admin_sharepoint.py.

TCRD-240 (subfolder browsing + client filter + server search) adds a
second layer: `TestSharePointWizardStep2Behavior` runs the SHIPPED step-2
JS under node against stubbed `document`/`fetch` — same idiom as
`tests/test_chat_files_drawer_ui.py` (no DOM harness in CI; assertions are
about the handlers' observable calls and the raw rendered HTML string,
not simulated pixels)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


def _page(seeded_app) -> str:
    c = seeded_app["client"]
    return c.get(
        "/_legacy/admin/data-sources",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    ).text


class TestSharePointIsASourceType:
    def test_no_new_nav_item(self, seeded_app):
        """Reached only from the existing /admin/data-sources picker — no
        sidebar/nav link anywhere else points at a SharePoint-only page."""
        c = seeded_app["client"]
        nav = c.get("/dashboard", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}).text
        assert "sharepoint" not in nav.lower()


class TestThreeStepDrawer:
    def test_step2_has_anonymize_column_and_the_verbatim_note(self, seeded_app):
        body = _page(seeded_app)
        # The column is rendered by the wizard's externalized script, never
        # by the template. Asserting "anonymize" on the response text alone
        # used to pass off a COMMENT inside the page's inline <style>, which
        # said nothing about the column existing; the styles now live in
        # css/ds_page.css, so that accident is gone. Assert the script that
        # actually draws it.
        assert "anonymize" in Path("app/web/static/js/admin/data_sources_sharepoint_wizard.js").read_text(
            encoding="utf-8"
        )
        # The exact note text the spec requires (§13.2).
        assert "original file is not copied" in body
        assert "stores the extracted markdown" in body
        assert "open in the source" in body.lower()


class TestStep2SavedScopesAndGuidanceMarkup:
    """Page-shell markers for the two 2026-09-01 fixes below: the "Saved
    scopes" panel (`TestSavedScopesPanel`) and the discovery-forbidden
    guidance box (`TestSavedSiteScopeVisibleOnReopen.
    test_saved_site_renders_when_discovery_is_forbidden`)."""

    def test_saved_scopes_panel_present_above_the_search_box(self, seeded_app):
        body = _page(seeded_app)
        pane2 = body.split('data-spw-pane="2"', 1)[1].split('data-spw-pane="3"', 1)[0]
        assert 'id="spw-saved-scopes"' in pane2
        assert pane2.index('id="spw-saved-scopes"') < pane2.index('id="spw-search-q"'), (
            "reopening the wizard must not look like a blank slate — the saved-scope "
            "panel has to be visible before anything else on the step"
        )

    def test_discovery_guidance_lives_inside_the_by_url_box(self, seeded_app):
        body = _page(seeded_app)
        wrap_idx = body.index('id="spw-site-by-url-wrap"')
        guidance_idx = body.index('id="spw-discovery-guidance"', wrap_idx)
        input_idx = body.index('id="spw-site-by-url"', guidance_idx)
        assert wrap_idx < guidance_idx < input_idx, "guidance sits inside the by-URL box, above the input"
        # It must never share the drawer's generic failure styling.
        guidance_tag = body[guidance_idx - 60 : guidance_idx + 40]
        assert "ds-wizard-error" not in guidance_tag


#: The wizard's own script moved into a dedicated static file wholesale
#: (perf follow-up, 2026-09-03) — the comment on `_sp_step2_slice` below
#: explains why that made the old "slice up to the enclosing `</script>`"
#: technique both unnecessary and unsafe (this file has none of its own).
SHAREPOINT_WIZARD_JS = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "web"
    / "static"
    / "js"
    / "admin"
    / "data_sources_sharepoint_wizard.js"
)


def _node_run(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _sp_step2_slice() -> str:
    """The shipped SharePoint wizard JS (state, step-1 wiring, step-2 tree
    render/filter/server search, and step-3 share-preview render) — the
    REAL shipped functions, not a copy that can drift.

    Was a slice from the template up to the enclosing `</script>` — the
    wizard's script is now its own dedicated static file (perf follow-up,
    2026-09-03: `app/web/static/js/admin/data_sources_sharepoint_wizard.js`,
    extracted wholesale since the wizard was ALREADY self-contained, per this
    file's own module docstring), so the whole file IS the slice: no
    `</script>` marker to hunt for, and no risk of accidentally running past
    it into whatever static asset happens to load next. Step 1 and step 3
    wiring ride along even for a test that only exercises step 2 (it's all
    one contiguous file) but every DOM id any of it reaches for resolves to
    a safe no-op stub (see ``_HARNESS_PREAMBLE``), so it costs nothing to
    include.
    """
    return SHAREPOINT_WIZARD_JS.read_text(encoding="utf-8")


#: Stubs for everything the sliced block reaches out to. Any DOM id NOT
#: explicitly given special behavior below resolves to a safe generic
#: element (so the many `document.getElementById(...).addEventListener(...)`
#: top-level registrations in the slice never throw) — same idiom as
#: `tests/test_chat_files_drawer_ui.py`'s `_HARNESS_PREAMBLE`.
_HARNESS_PREAMBLE = """
function genericEl() {
  // Real (not no-op) class tracking — `sp-search--emphasis` (the
  // discovery-forbidden guidance) needs a `contains` check a test can
  // assert on, not a stub that silently drops every call.
  const _classes = new Set();
  const el = {
    value: "", disabled: false, checked: false, textContent: "",
    dataset: {}, style: {},
    classList: {
      add(...cls) { cls.forEach((c) => _classes.add(c)); },
      remove(...cls) { cls.forEach((c) => _classes.delete(c)); },
      toggle(c, force) {
        const on = force === undefined ? !_classes.has(c) : !!force;
        if (on) _classes.add(c); else _classes.delete(c);
      },
      contains(c) { return _classes.has(c); },
    },
    _handlers: {},
    addEventListener(evt, fn) { (el._handlers[evt] = el._handlers[evt] || []).push(fn); },
    dispatchEvent(e) {
      ((el._handlers[(e && e.type) || "change"]) || []).slice().forEach((fn) => fn(e));
    },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    focus() {}, click() {},
  };
  Object.defineProperty(el, "innerHTML", {
    get() { return el._html || ""; },
    set(v) { el._html = v; },
  });
  return el;
}

const _elements = {};
function el(id) { return _elements[id] || (_elements[id] = genericEl()); }
// The tail of the sliced script (step-3 close/cancel wiring) registers a
// document-level keydown handler and does two `document.querySelectorAll(
// ...).forEach(...)` close-button sweeps — no-op stubs so the slice can
// extend through the end of the wizard's <script> block without throwing
// at load.
const document = {
  getElementById(id) { return el(id); },
  addEventListener() {},
  querySelectorAll() { return []; },
};

// The page-level connection cache `spSeedManualSitesFromConnectionConfig`
// reads (`loadConnections()` populates it, in an EARLIER <script> block not
// part of this slice) — declared here, empty by default, so a test that
// wants to exercise the seeding just assigns to it before calling
// `spLoadScopesThenTree`.
let _connections = [];
// Same story for the page-level refresh functions the "Share & finish"
// success path calls (`refreshSourcePipelines().then(loadConnections)`) —
// defined in an EARLIER <script> block, not part of this slice.
global.refreshSourcePipelines = async () => {};
global.loadConnections = async () => {};

let _fetchCalls = [];
let _nextSearchResponse = null;
global.fetch = async (url, opts) => {
  opts = opts || {};
  _fetchCalls.push({ url: String(url), opts });
  if (opts.method === "DELETE") return { ok: true, status: 204, json: async () => null };
  if (String(url).indexOf("/tree/search") !== -1) {
    const body = _nextSearchResponse || { matches: [], visited: 0, truncated: false };
    return { ok: true, status: 200, json: async () => body };
  }
  if (opts.method !== "POST") {
    // A plain GET .../tree call (e.g. the drill handler's own spLoadTree())
    // that this test file has no reason to assert on — an empty, harmless
    // level so the caller's `.then((body) => { spItems = body.items || [];
    // spRenderTree(body.level); })` never throws or dangles an unhandled
    // rejection.
    return { ok: true, status: 200, json: async () => ({ level: "items", items: [] }) };
  }
  if (String(url).indexOf("/manual-sites") !== -1) {
    const reqBody = JSON.parse(opts.body);
    const site = { id: "site-" + reqBody.site_url, name: reqBody.site_url, web_url: reqBody.site_url };
    return { ok: true, status: 201, json: async () => site };
  }
  const reqBody = JSON.parse(opts.body);
  const scope = {
    source_scope_id: reqBody.source_scope_id,
    display_path: reqBody.display_path,
    anonymize: !!reqBody.anonymize,
    collection_id: "coll-" + reqBody.source_scope_id,
    collection: { id: "coll-" + reqBody.source_scope_id, slug: "slug-" + reqBody.source_scope_id, name: "N" },
    group_ids: [],
    no_group_warning: true,
  };
  return { ok: true, status: 201, json: async () => scope };
};

async function _settle() {
  // Let spConfirmScope's fetch().then(...).then(...) chain fully resolve.
  await new Promise((r) => setTimeout(r, 20));
}
"""


def _run(body: str) -> dict:
    script = _HARNESS_PREAMBLE + _sp_step2_slice() + "\n(async () => {\n" + body + "\n})();\n"
    return json.loads(_node_run(script))


class TestSharePointWizardStep2Behavior:
    """The SHIPPED step-2 functions executed for real under node — a future
    edit that keeps every string literal `TestStep2MarkupTCRD240` pins
    intact while breaking the actual filter/highlight/search/select-all
    logic would pass those tests and fail these."""

    def test_skipped_sites_and_folders_are_reported_quietly_alongside_matches(self):
        """A site/folder this app registration cannot read (TCRD-240 skip
        hardening) must be visible to the admin, distinct from a real error
        AND from the truncation banner — matches from the readable sites
        still render normally."""
        result = _run(
            """
            spConnId = "conn-1";
            document.getElementById("spw-search-q").value = "contract";
            document.getElementById("spw-search-mode").value = "contains";

            _nextSearchResponse = {
              matches: [{ item_id: "c1", drive_id: "d1", display_path: "Open Site / Docs / Contracts" }],
              visited: 3, truncated: false,
              skipped: [
                { scope: "site", reason: "forbidden", status_code: 403,
                  site_id: "s2", site_name: "Blocked Site", drive_id: null, item_id: null, display_path: null },
              ],
            };
            spRunSearch();
            await _settle();
            const skipEl = document.getElementById("spw-search-skipped");
            const truncEl = document.getElementById("spw-search-truncated");
            const resultsHtml = document.getElementById("spw-search-results").innerHTML;

            process.stdout.write(JSON.stringify({
              skippedShown: skipEl.style.display === "block",
              skippedText: skipEl.textContent,
              truncatedShown: truncEl.style.display === "block",
              resultsHtml,
            }));
            """
        )
        assert result["skippedShown"] is True
        assert "Blocked Site" in result["skippedText"]
        # Quiet and factual, not an alarm — never labeled "error"/"failed".
        assert "error" not in result["skippedText"].lower()
        assert "fail" not in result["skippedText"].lower()
        # A permission gap is not a cap-truncated walk.
        assert result["truncatedShown"] is False
        assert "Open Site / Docs / Contracts" in result["resultsHtml"]


class TestSavedSiteScopeVisibleOnReopen:
    """Reopening "Manage scopes" on a connection with a saved SITE scope
    must show that site at the sites level even when the live listing
    cannot include it — under ``Sites.Selected`` discovery is 403-forbidden,
    and ``list_sites`` is first-page-only anyway. A site scope's
    ``source_scope_id`` IS the Graph site id ("host,siteCol,web" — the only
    scope id with commas)
    and its ``display_path`` IS the site name, so the row is rebuildable
    from the scope alone. Regression: the row only rendered when live
    discovery happened to list it, so a reopened wizard showed
    "Nothing here." with the saved site invisible."""

    _SITE_SCOPE = (
        '{ source_scope_id: "contoso.sharepoint.com,11111111-aaaa,22222222-bbbb",'
        ' display_path: "My Site", anonymize: false,'
        ' collection: { id: "c1", slug: "my-site", name: "My Site" }, group_ids: [] }'
    )

    def test_saved_site_renders_when_discovery_is_forbidden(self):
        result = _run(
            """
            spConnId = "conn-1";
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [%s] }) };
              }
              return { ok: false, status: 502, json: async () => ({
                detail: { error: "sharepoint_discovery_forbidden",
                          message: "Graph refused to list sites (HTTP 403)." } }) };
            };
            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({
              html: document.getElementById("spw-tree").innerHTML,
              errShown: document.getElementById("spw-tree-error").style.display === "block",
              guidanceText: document.getElementById("spw-discovery-guidance").textContent,
              guidanceShown: document.getElementById("spw-discovery-guidance").style.display === "block",
              emphasis: el("spw-site-by-url-wrap").classList.contains("sp-search--emphasis"),
            }));
            """
            % self._SITE_SCOPE
        )
        html = result["html"]
        assert "My Site" in html, "the saved site must render at the sites level"
        assert "checked" in html, "the saved site's checkbox must reflect its confirmed state"
        assert "data-spw-drill" in html, "the rebuilt site row must stay navigable (id IS the site id)"
        assert "my-site" in html, "the scope's collection badge must ride along"
        # A Sites.Selected 403 is the intended least-privilege posture, not
        # a fault: it must read as guidance toward "Add a site by URL",
        # never as `.ds-wizard-error`'s red failure banner.
        assert result["errShown"] is False, "discovery-forbidden must never use the failure banner"
        assert "403" in result["guidanceText"]
        assert result["guidanceShown"] is True
        assert result["emphasis"] is True, "the by-URL box is the primary action in this state"

    def test_saved_site_merges_into_a_listing_that_omits_it(self):
        result = _run(
            """
            spConnId = "conn-1";
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [%s] }) };
              }
              return { ok: true, status: 200, json: async () => ({
                level: "sites", items: [{ id: "other.sharepoint.com,x,y", name: "Other Site" }] }) };
            };
            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({ html: document.getElementById("spw-tree").innerHTML }));
            """
            % self._SITE_SCOPE
        )
        assert "Other Site" in result["html"]
        assert "My Site" in result["html"]

    def test_saved_site_already_listed_is_not_duplicated(self):
        result = _run(
            """
            spConnId = "conn-1";
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [%s] }) };
              }
              return { ok: true, status: 200, json: async () => ({
                level: "sites",
                items: [{ id: "contoso.sharepoint.com,11111111-aaaa,22222222-bbbb", name: "My Site" }] }) };
            };
            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({ html: document.getElementById("spw-tree").innerHTML }));
            """
            % self._SITE_SCOPE
        )
        assert result["html"].count("data-spw-item=") == 1

    #: Every way the tree call can fail, as (error code, HTTP status). A
    #: saved site is local state — rebuilt from the scope row, never read
    #: from Graph — so NONE of these can be a reason to hide it. Live run
    #: 2026-09-01 found the original fix wired the rescue into the
    #: `discovery_forbidden` branch alone: a real instance failing with
    #: `cert_unresolved` still showed an empty Sites list next to a card
    #: reading "1 scope".
    _TREE_FAILURES = [
        ("sharepoint_cert_unresolved", 409),
        ("sharepoint_graph_error", 502),
        ("feature_disabled", 409),
    ]

    @pytest.mark.parametrize("error_code,status", _TREE_FAILURES)
    def test_saved_site_survives_every_tree_failure(self, error_code, status):
        result = _run(
            """
            spConnId = "conn-1";
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [%s] }) };
              }
              return { ok: false, status: %d, json: async () => ({
                detail: { error: "%s", message: "the listing failed" } }) };
            };
            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({
              html: document.getElementById("spw-tree").innerHTML,
              errText: document.getElementById("spw-tree-error").textContent,
              errShown: document.getElementById("spw-tree-error").style.display === "block",
            }));
            """
            % (self._SITE_SCOPE, status, error_code)
        )
        assert "My Site" in result["html"], f"{error_code} must not hide the saved site"
        assert "checked" in result["html"]
        assert "data-spw-drill" in result["html"], "the rebuilt row stays navigable"
        # The row being real and the listing having failed are both true —
        # rescuing the row must never swallow the error that explains why
        # the rest of the tree is missing.
        assert result["errShown"] is True, f"{error_code} must still be reported"

    def test_a_failure_below_the_sites_level_shows_no_site_rows(self):
        """The rescue belongs to the sites level only. Failing while browsing
        a drive lists drives/folders — splicing site rows in there would
        answer a different question than the one the breadcrumb asks."""
        result = _run(
            """
            spConnId = "conn-1";
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [%s] }) };
              }
              return { ok: false, status: 502, json: async () => ({
                detail: { error: "sharepoint_graph_error", message: "boom" } }) };
            };
            spApi(`/api/admin/sharepoint/connections/conn-1/scopes`).then((body) => {
              spScopes = {};
              (body.items || []).forEach((s) => { spScopes[s.source_scope_id] = s; });
              spSeedManualSitesFromScopes();
            });
            await _settle();
            // Drilled into a drive: the level lists folders, not sites.
            spLevel = { site_id: "s1", drive_id: "d1", item_id: null };
            spCrumbs = [{ label: "Some Site", site_id: "s1", drive_id: null, item_id: null },
                        { label: "Documents", site_id: "s1", drive_id: "d1", item_id: null }];
            spLoadTree();
            await _settle();
            process.stdout.write(JSON.stringify({
              html: document.getElementById("spw-tree").innerHTML,
              errShown: document.getElementById("spw-tree-error").style.display === "block",
            }));
            """
            % self._SITE_SCOPE
        )
        assert "My Site" not in result["html"]
        assert "data-spw-item=" not in result["html"]
        assert result["errShown"] is True

    def test_folder_scope_never_fabricates_a_site_row(self):
        """A folder scope's id (a Graph item id, no commas) names no site —
        the sites level must stay honestly empty rather than invent an
        un-navigable row."""
        result = _run(
            """
            spConnId = "conn-1";
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [
                  { source_scope_id: "01ABCDEF123", display_path: "Site / Docs / X",
                    anonymize: false, collection: null, group_ids: [] },
                ] }) };
              }
              return { ok: false, status: 502, json: async () => ({
                detail: { error: "sharepoint_discovery_forbidden",
                          message: "Graph refused to list sites (HTTP 403)." } }) };
            };
            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({ html: document.getElementById("spw-tree").innerHTML }));
            """
        )
        assert "01ABCDEF123" not in result["html"]
        assert "data-spw-item=" not in result["html"]


class TestSavedScopesPanel:
    """Live report, 2026-09-01: a confirmed FOLDER scope several levels
    deep in a site is invisible to every tree-rescue above — a folder
    scope's id names no site, so `spSeedManualSitesFromScopes` cannot
    rebuild a row for it (`test_folder_scope_never_fabricates_a_site_row`),
    and under `Sites.Selected` the live listing cannot reach it either. An
    operator who wanted to change its `anonymize` flag had to know the site
    URL from elsewhere, re-paste it, and re-walk the whole tree back down
    to the same folder. `spw-saved-scopes` renders every confirmed scope
    from the scope rows alone — independent of tree navigation entirely —
    with an anonymize checkbox wired to the same idempotent confirm path."""

    _FOLDER_SCOPE = (
        '{ source_scope_id: "01ABCDEF123", display_path: "Site / Docs / Contracts / 2026",'
        " anonymize: true, anonymization_declared: false,"
        ' collection: { id: "c1", slug: "contracts-2026", name: "Contracts 2026" }, group_ids: [] }'
    )

    def test_renders_a_folder_scope_the_tree_cannot_show_at_all(self):
        result = _run(
            """
            spConnId = "conn-1";
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [%s] }) };
              }
              return { ok: false, status: 502, json: async () => ({
                detail: { error: "sharepoint_discovery_forbidden",
                          message: "Graph refused to list sites (HTTP 403)." } }) };
            };
            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({
              html: document.getElementById("spw-saved-scopes").innerHTML,
              shown: document.getElementById("spw-saved-scopes").style.display === "block",
              treeHtml: document.getElementById("spw-tree").innerHTML,
            }));
            """
            % self._FOLDER_SCOPE
        )
        assert result["shown"] is True
        html = result["html"]
        assert "Site / Docs / Contracts / 2026" in html, "the saved path must be visible without navigating the tree"
        assert "contracts-2026" in html, "the collection it maps to must ride along"
        assert "checked" in html, "the anonymize checkbox must reflect the saved state"
        # The tree itself still cannot show it (unchanged, pinned by
        # test_folder_scope_never_fabricates_a_site_row) — the panel is an
        # ADDITION, not a replacement for that honesty.
        assert "01ABCDEF123" not in result["treeHtml"]

    def test_toggling_the_saved_anonymize_checkbox_confirms_without_group_ids(self):
        """Same idempotent path the tree's own anonymize checkbox uses
        (`spConfirmScope`, source_scope_id-keyed) — and the same contract:
        `group_ids` is never sent, so editing anonymize here can never
        silently revoke this scope's collection grants."""
        result = _run(
            """
            spConnId = "conn-1";
            spScopes = { "01ABCDEF123": %s };

            global.fetch = async (url, opts) => {
              _fetchCalls.push({ url: String(url), opts });
              const body = JSON.parse(opts.body);
              return { ok: true, status: 201, json: async () => (
                { source_scope_id: body.source_scope_id, display_path: body.display_path,
                  anonymize: !!body.anonymize, collection: null, group_ids: [] }
              ) };
            };

            spOnSavedAnonToggle({ dataset: { spwSavedAnon: "01ABCDEF123" }, checked: true });
            await _settle();
            process.stdout.write(JSON.stringify({ call: _fetchCalls[_fetchCalls.length - 1] }));
            """
            % self._FOLDER_SCOPE
        )
        call = result["call"]
        assert call["url"].endswith("/connections/conn-1/scopes")
        assert call["opts"]["method"] == "POST"
        body = json.loads(call["opts"]["body"])
        assert body == {
            "source_scope_id": "01ABCDEF123",
            "display_path": "Site / Docs / Contracts / 2026",
            "anonymize": True,
            # Round-tripped from the scope's own last-known values (this
            # fixture never set them, so they read as the server's own
            # defaults) — see TestReconfirmRoundTripsAlwaysPersistedFields
            # for the case where an existing drive_id must survive.
            "access_mode": "manual",
            "include_excluded_subtrees": False,
        }
        assert "group_ids" not in body, "an anonymize-only edit must never touch this scope's sharing"


class TestReconfirmRoundTripsAlwaysPersistedFields:
    """Live report, 2026-09-01: `ConfirmScopeBody`'s own docstring calls
    `access_mode`/`drive_id`/`include_excluded_subtrees` "always persisted
    on confirm" server-side — NOT "omitted means unchanged" like
    `group_ids`/`audience_classes` — so a caller that omits them is telling
    the server to blank them. The wizard's confirm calls only ever sent
    `source_scope_id`/`display_path`/`anonymize`(/`group_ids`), which
    silently wiped `drive_id` — and would have reverted a `mirrored` scope
    to `manual` — on every anonymize toggle AND on every single "Share &
    finish" click, not just the row an admin meant to touch. Without
    `drive_id` the built-in crawler cannot address a folder scope on Graph
    at all: the next crawl enumerated nothing for it while the run still
    reported `done`, with no visible error."""

    _EXISTING_FOLDER_SCOPE = (
        '{ source_scope_id: "01ABCDEF123", display_path: "Site / Docs / Contracts / 2026",'
        ' anonymize: false, access_mode: "manual", drive_id: "b!existingDriveId",'
        " include_excluded_subtrees: false,"
        ' collection: { id: "c1", slug: "contracts-2026", name: "Contracts 2026" }, group_ids: [] }'
    )

    def test_an_anonymize_only_edit_still_sends_the_scopes_existing_drive_id(self):
        result = _run(
            """
            spConnId = "conn-1";
            spScopes = { "01ABCDEF123": %s };

            global.fetch = async (url, opts) => {
              _fetchCalls.push({ url: String(url), opts });
              // Mirrors the real handler's idempotent-update contract:
              // echoes back exactly what was sent, plus the collection the
              // server resolves from the (unchanged) source_scope_id —
              // never taken from the request body at all.
              const body = JSON.parse(opts.body);
              return { ok: true, status: 201, json: async () => Object.assign(
                {}, body, { collection: { id: "c1", slug: "contracts-2026", name: "Contracts 2026" } }
              ) };
            };

            spConfirmScope("01ABCDEF123", "Site / Docs / Contracts / 2026", false);
            await _settle();
            process.stdout.write(JSON.stringify({
              call: _fetchCalls[_fetchCalls.length - 1],
              scopeAfter: spScopes["01ABCDEF123"],
            }));
            """
            % self._EXISTING_FOLDER_SCOPE
        )
        body = json.loads(result["call"]["opts"]["body"])
        assert body["drive_id"] == "b!existingDriveId", "an anonymize-only edit must not blank the scope's drive_id"
        assert body["access_mode"] == "manual"
        assert body["anonymize"] is False
        assert "group_ids" not in body
        # The server hands back a scope whose drive_id/access_mode/
        # collection are exactly what they were before this edit.
        after = result["scopeAfter"]
        assert after["drive_id"] == "b!existingDriveId"
        assert after["access_mode"] == "manual"
        assert after["collection"]["id"] == "c1"

    def test_share_and_finish_round_trips_every_scopes_own_drive_id(self):
        """ "Share & finish" re-confirms EVERY scope on the connection in one
        pass — the same round-trip must apply there too, or completing the
        wizard silently blanks `drive_id` on scopes nobody touched."""
        result = _run(
            """
            spConnId = "conn-1";
            spScopes = { "01ABCDEF123": %s };
            spPendingGroups = {};

            global.fetch = async (url, opts) => {
              _fetchCalls.push({ url: String(url), opts });
              return { ok: true, status: 201, json: async () => JSON.parse(opts.body) };
            };

            el("spw-finish-btn").dispatchEvent({ type: "click" });
            await _settle();
            process.stdout.write(JSON.stringify({ call: _fetchCalls[_fetchCalls.length - 1] }));
            """
            % self._EXISTING_FOLDER_SCOPE
        )
        body = json.loads(result["call"]["opts"]["body"])
        assert body["drive_id"] == "b!existingDriveId"
        assert body["access_mode"] == "manual"


#: Enough of a DOM for the step-1 code paths the other harness blocks never
#: reach: `openSpWizard` writes `document.body.style`, and `spEnableStep`
#: uses `querySelector`, neither of which the shared preamble stubs.
_STEP1_DOM = """
document.body = { style: {} };
document.querySelector = (sel) => el("qs:" + sel);
global._syncDropdownRebuild = () => {};
const _CONN = {
  id: "conn-1", name: "SharePoint — test tenant",
  config: { tenant_id: "b6386aaa-b5c5-4d24-a9a9-337fb28d6d4f",
            client_id: "66a7be5c-3664-4e3e-8649-e4779da0706e" },
};
global.fetch = async (url) => {
  if (String(url).indexOf("/source-connections") !== -1) {
    return { ok: true, status: 200, json: async () => [_CONN] };
  }
  if (String(url).indexOf("/scopes") !== -1) {
    return { ok: true, status: 200, json: async () => ({ items: [] }) };
  }
  return { ok: true, status: 200, json: async () => ({ level: "sites", items: [] }) };
};
function step1State() {
  return {
    name: el("spw-name").value,
    tenant: el("spw-tenant").value,
    client: el("spw-client").value,
    nameReadOnly: !!el("spw-name").readOnly,
    tenantReadOnly: !!el("spw-tenant").readOnly,
    clientReadOnly: !!el("spw-client").readOnly,
    credentialShown: el("spw-credential-field").style.display !== "none",
    connectBtnShown: el("spw-connect-btn").style.display !== "none",
    pickerShown: el("spw-existing-picker").style.display !== "none",
  };
}
"""


class TestStep1ShowsTheBoundConnection:
    """Opening the wizard on an EXISTING connection must load that
    connection's saved values into step 1. Reported from a live instance
    (2026-09-01): managing scopes and then looking at the Connect step
    showed an empty new-tenant form — no connection name, no tenant, no
    client id — so nothing on screen said which connection was being
    edited. The values are already in the `/api/admin/source-connections`
    payload the card renders from, so step 1 was simply never told.

    They load read-only: the SharePoint card offers no connection editor,
    and a prefilled form whose button POSTs would create a duplicate
    rather than save an edit. Showing the truth is the fix; an editor is
    a separate feature.
    """

    def test_bound_wizard_loads_the_saved_values(self):
        result = _run(
            _STEP1_DOM
            + """
            openSpWizardForConnection("conn-1");
            await _settle();
            process.stdout.write(JSON.stringify(step1State()));
            """
        )
        assert result["name"] == "SharePoint — test tenant"
        assert result["tenant"] == "b6386aaa-b5c5-4d24-a9a9-337fb28d6d4f"
        assert result["client"] == "66a7be5c-3664-4e3e-8649-e4779da0706e"
        assert result["nameReadOnly"] is True
        assert result["tenantReadOnly"] is True
        assert result["clientReadOnly"] is True
        # The create-a-new-tenant affordances have no meaning here, and a
        # prefilled form under a "Connect & validate" button is a trap.
        assert result["credentialShown"] is False
        assert result["connectBtnShown"] is False
        # "Continue an existing connection" asks a question this drawer
        # already answered by being opened from that connection.
        assert result["pickerShown"] is False

    def test_bound_continue_to_scope_uses_the_bound_connection(self):
        """The picker is hidden while bound, so its value is whatever the
        listing preselected — "Continue to scope" must follow spConnId, not
        that. With several connections the preselection is another one
        entirely, which would silently scope the wrong source."""
        result = _run(
            _STEP1_DOM
            + """
            openSpWizardForConnection("conn-1");
            await _settle();
            el("spw-existing-select").value = "some-other-connection";
            const calls = [];
            spLoadScopesThenTree = () => calls.push("loadScopes");
            el("spw-existing-btn").dispatchEvent({ type: "click" });
            await _settle();
            process.stdout.write(JSON.stringify({ spConnId: spConnId, calls: calls }));
            """
        )
        assert result["spConnId"] == "conn-1"
        assert result["calls"] == ["loadScopes"]

    def test_reopening_for_a_new_connection_clears_the_bound_state(self):
        """The bound presentation must not leak into the next open — the
        drawer is reused, so a stale read-only prefilled form would make
        connecting a new tenant impossible."""
        result = _run(
            _STEP1_DOM
            + """
            openSpWizardForConnection("conn-1");
            await _settle();
            const bound = step1State();
            openSpWizard();
            await _settle();
            process.stdout.write(JSON.stringify({ bound: bound, after: step1State() }));
            """
        )
        assert result["bound"]["name"] == "SharePoint — test tenant"
        after = result["after"]
        assert after["name"] == ""
        assert after["tenant"] == ""
        assert after["nameReadOnly"] is False
        assert after["credentialShown"] is True
        assert after["connectBtnShown"] is True
        assert after["pickerShown"] is True


class TestManualSitePersistence:
    """2026-09-01 bug fix: a site added by URL used to live ONLY in the
    client-side `spManualSites` map (reset on every `openSpWizard()`),
    forcing a re-paste on every reopen. `spAddSiteByUrl` now POSTs to the
    persisting endpoint, and `spSeedManualSitesFromConnectionConfig` reads it
    back from the connection's own `config.manual_sites` — the same
    page-level `_connections` cache the rest of the page already fetches."""

    def test_add_site_by_url_posts_to_the_persisting_endpoint(self):
        result = _run(
            """
            spConnId = "conn-1";
            document.getElementById("spw-site-by-url").value = "https://contoso.sharepoint.com/sites/ProjectHub";
            spLevel = { site_id: null, drive_id: null, item_id: null };
            spItems = [];
            spScopes = {};

            global.fetch = async (url, opts) => {
              _fetchCalls.push({ url: String(url), opts });
              const body = JSON.parse(opts.body);
              return { ok: true, status: 201, json: async () => (
                { id: "s-by-url", name: "Project Hub", web_url: "https://contoso/x" }
              ) };
            };

            spAddSiteByUrl();
            await _settle();
            process.stdout.write(JSON.stringify({
              call: _fetchCalls[_fetchCalls.length - 1],
              manualSites: spManualSites,
              html: document.getElementById("spw-tree").innerHTML,
            }));
            """
        )
        call = result["call"]
        assert call["url"].endswith("/connections/conn-1/manual-sites")
        assert call["opts"]["method"] == "POST"
        assert json.loads(call["opts"]["body"]) == {"site_url": "https://contoso.sharepoint.com/sites/ProjectHub"}
        assert result["manualSites"]["s-by-url"] == {
            "id": "s-by-url",
            "name": "Project Hub",
            "web_url": "https://contoso/x",
        }
        assert "Project Hub" in result["html"]

    def test_reopening_seeds_manual_sites_from_the_connections_cache(self):
        """The persistence half: `_connections` (the SAME cache
        `loadConnections()` populated before the wizard could have been
        opened) carries `config.manual_sites` forward across a reopen — no
        re-paste needed."""
        result = _run(
            """
            spConnId = "conn-1";
            _connections = [
              { id: "conn-1", config: { manual_sites: [
                { id: "s-persisted", name: "Persisted Site", web_url: "https://contoso/p" },
              ] } },
            ];
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [] }) };
              }
              return { ok: true, status: 200, json: async () => ({ level: "sites", items: [] }) };
            };

            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({
              manualSites: spManualSites,
              html: document.getElementById("spw-tree").innerHTML,
            }));
            """
        )
        assert result["manualSites"]["s-persisted"] == {
            "id": "s-persisted",
            "name": "Persisted Site",
            "web_url": "https://contoso/p",
        }
        assert "Persisted Site" in result["html"]

    def test_seeding_never_overwrites_a_row_already_placed_by_a_scope(self):
        """`spSeedManualSitesFromScopes` runs first and owns any id it
        placed — a stale `manual_sites` name for the SAME site id must never
        clobber the live, scope-derived one."""
        result = _run(
            """
            spConnId = "conn-1";
            _connections = [
              { id: "conn-1", config: { manual_sites: [
                { id: "contoso.sharepoint.com,aaa,bbb", name: "Stale Name", web_url: "https://x" },
              ] } },
            ];
            global.fetch = async (url) => {
              if (String(url).indexOf("/scopes") !== -1) {
                return { ok: true, status: 200, json: async () => ({ items: [
                  { source_scope_id: "contoso.sharepoint.com,aaa,bbb", display_path: "Live Name",
                    anonymize: false, collection: null, group_ids: [] },
                ] }) };
              }
              return { ok: true, status: 200, json: async () => ({ level: "sites", items: [] }) };
            };

            spLoadScopesThenTree();
            await _settle();
            process.stdout.write(JSON.stringify({ manualSites: spManualSites }));
            """
        )
        assert result["manualSites"]["contoso.sharepoint.com,aaa,bbb"]["name"] == "Live Name"

    def test_clicking_forget_deletes_and_removes_the_row(self):
        result = _run(
            """
            spConnId = "conn-1";
            spItems = [{ id: "s1", name: "Manual Site" }];
            spScopes = {};
            spManualSites = { s1: { id: "s1", name: "Manual Site" } };

            const unlinkBtn = genericEl();
            unlinkBtn.dataset = { spwUnlink: "s1" };
            const host = document.getElementById("spw-tree");
            host.querySelectorAll = (sel) => (sel === "[data-spw-unlink]" ? [unlinkBtn] : []);

            spRenderTree("sites");
            unlinkBtn.dispatchEvent({ type: "click" });
            await _settle();

            process.stdout.write(JSON.stringify({
              call: _fetchCalls[_fetchCalls.length - 1],
              manualSites: spManualSites,
              items: spItems,
            }));
            """
        )
        call = result["call"]
        assert call["opts"]["method"] == "DELETE"
        assert call["url"].endswith("/manual-sites?site_id=s1")
        assert "s1" not in result["manualSites"]
        assert result["items"] == []


class TestCertificateFileUploadMarkup:
    """A real file picker next to the PEM textarea — pasting a multiline PEM
    is error-prone, and admins have the material as files. Both credential
    surfaces get one: wizard step 1 and the source card's rotate row."""

    def test_card_rotate_row_has_the_same_picker(self, seeded_app):
        # The card is a JS template literal — in the shipped PAGE SCRIPT
        # (perf follow-up, 2026-09-03: extracted to its own static asset),
        # not the HTML response itself. Fetched through the same client, the
        # way a browser loading the page would.
        c = seeded_app["client"]
        page_js = c.get(
            "/static/js/admin/data_sources_page.js",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        ).text
        assert "ds-sp-cert-file-" in page_js
        card_js = page_js.split("ds-sp-cert-row-", 1)[1]
        assert "spCertFilePicked(" in card_js


class TestClientSecretWizardOption:
    def test_certificate_choice_offers_client_secret(self, seeded_app):
        body = _page(seeded_app)
        assert 'value="secret"' in body
        assert "Client secret" in body
        assert 'id="spw-client-secret"' in body
        secret_tag = (
            body.split('id="spw-client-secret"', 1)[0][-200:] + body.split('id="spw-client-secret"', 1)[1][:200]
        )
        assert 'type="password"' in secret_tag
