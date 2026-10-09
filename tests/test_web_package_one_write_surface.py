"""Writing a Data Package: ONE surface, reached from three places.

The form itself was already a single component — but it was mounted in three
chromes, and which one you got depended on where you noticed the package:

  * a full builder PAGE (`/admin/data-packages/new|{id}/edit`), from the
    Library's "+ New";
  * a right-side DRAWER over the admin grid, for both "+ New package" and the
    per-row "Edit";
  * a third copy of the same drawer opened from the Library's own package
    detail page, a READING page.

Plus the package's own admin page carried two more editors of its own — an
add-tables drawer and a share drawer, each writing directly.

So one object had four ways in, three looked like different products, and the
page whose job is "who does this actually reach" was also the page that changed
it. What this suite pins:

  * the builder returns you to the lens that sent you (`?from=`), against a
    whitelist, because that value lands in a `location.href`;
  * the drawer survives for exactly one case: mid-sentence on /admin/tables,
    assigning a table to a package that does not exist yet, where losing the
    page you are on is the whole cost;
  * the retired add-tables drawer's PICKER controls moved into the builder
    rather than dying with it — the consolidation must not cost the better
    picker;
  * the controls the shared field rules do not cover stay dressed in the
    shared sheet, not re-invented per page.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATES = Path("app/web/templates")
STATIC = Path("app/web/static")

COMPONENT = STATIC / "js" / "components" / "package_drawer.js"
DRAWER_CSS = STATIC / "css" / "drawer.css"
COMPONENT_CSS = STATIC / "css" / "package_drawer.css"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _fn(name: str) -> str:
    src = COMPONENT.read_text(encoding="utf-8")
    start = src.index(f"\n  function {name}(") + 1
    return src[start : src.index("\n  }\n", start) + 4]


def _var(name: str, closer: str) -> str:
    src = COMPONENT.read_text(encoding="utf-8")
    start = src.index(f"\n  var {name} = ") + 1
    end = f"\n  {closer};\n"
    return src[start : src.index(end, start) + len(end)]


def _picker_change_handler() -> str:
    src = COMPONENT.read_text(encoding="utf-8")
    head = "els.picker.addEventListener('change', function (e) {"
    start = src.index(head) + len(head)
    return "function onChange(e) {" + src[start : src.index("\n    });\n", start)] + "\n}\n"


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_JS_EL = r"""
function el(extra) {
  return Object.assign({
    value: '', textContent: '', hidden: false, disabled: false, title: '', checked: false,
    focus: function () {}, getAttribute: function () { return null; },
    closest: function () { return null; }, querySelector: function () { return null; },
    querySelectorAll: function () { return []; },
    classList: { contains: function () { return false; } },
  }, extra || {});
}
"""

_SETTLE = "for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 0));"

_CREATE_ST = (
    "{ mode: 'create', pkgId: null, tablesSelected: new Set(['t1', 't2']), tablesOriginal: new Set(),"
    " grantsLoaded: false, grantsOriginal: new Map(), chipHost: null, skipShareWarning: true }"
)
_EDIT_ST = (
    "{ mode: 'edit', pkgId: 'pkg-1', tablesSelected: new Set(['b', 'c']), tablesOriginal: new Set(['a', 'b']),"
    " grantsLoaded: false, grantsOriginal: new Map() }"
)


def _run_submit(st: str, plan: dict, grants: list | None = None, after: str = "") -> dict:
    harness = (
        _JS_EL
        + "var PKG_API = '/api/admin/data-packages';\n"
        + "var GRANTS_API = '/api/admin/grants';\n"
        + f"var plan = {json.dumps(plan)};\n"
        + f"var grants = {json.dumps(grants or [])};\n"
        + r"""
var calls = [];
function api(url, opts) {
  var m = (opts && opts.method) || 'GET';
  calls.push({ method: m, url: url, body: opts && opts.body ? JSON.parse(opts.body) : null });
  var r = plan[m + ' ' + url];
  return r === 'reject' ? Promise.reject(new Error('boom')) : Promise.resolve(r === undefined ? {} : r);
}
var failMsg = null, closed = 0, doneArgs = null;
function fail(m) { failMsg = m; }
function close() { closed += 1; }
function discardDraft() {}
function hydrateTables() {}
function hydrateGrants() {}
function questionLines() { return []; }
function questionsProblem() { return null; }
function chosenGrants() { return grants; }
function record() { doneArgs = Array.prototype.slice.call(arguments); }
var els = {
  name: el({ value: 'Sales' }), slug: el({ value: 'sales' }), err: el(), submit: el(),
  desc: el(), status: el({ value: 'prod' }), category: el(), questions: el(),
};
"""
        + f"var st = {st};\nst.onCreated = record;\nst.onSaved = record;\n"
        + _fn("slugify")
        + _fn("submit")
        + f"submit();\n{after}\n"
        + "(async () => {\n"
        + _SETTLE
        + "\nprocess.stdout.write(JSON.stringify({ calls: calls, failMsg: failMsg, closed: closed, doneArgs: doneArgs }));\n"
        + "})();\n"
    )
    return _node(harness)


def _run_picker_change(selected: list, target: str, hidden: list | None = None) -> dict:
    harness = (
        _JS_EL
        + "var window = {};\n"
        + f"var hidden = {json.dumps(hidden or [])};\n"
        + r"""
var calls = [];
function api(url) { calls.push(url); return Promise.resolve({}); }
var absorbed = 0;
function absorbTick() { absorbed += 1; }
var els = { picker: el({ querySelector: function (sel) {
  var m = /data-table-id="([^"]+)"/.exec(sel);
  if (!m) return null;
  var id = m[1];
  return el({ closest: function () { return el({ hidden: hidden.indexOf(id) !== -1 }); } });
} }) };
function box(attrs, checked, isGroup) {
  var b = el({
    checked: checked,
    getAttribute: function (k) { return attrs[k] || null; },
    classList: { contains: function (c) { return isGroup && c === 'pdw-grp__box'; } },
  });
  b.closest = function () { return b; };
  return b;
}
var st = { registry: [
  { id: 't1', project: 'P', bucket: 'B' }, { id: 't2', project: 'P', bucket: 'B' },
  { id: 't3', project: 'P', bucket: 'B' }, { id: 'u1', project: 'Q', bucket: 'C' },
] };
"""
        + f"st.tablesSelected = new Set({json.dumps(selected)});\n"
        + _fn("tableGroups")
        + _fn("tablesUnder")
        + _fn("cssEscape")
        + _picker_change_handler()
        + f"onChange({{ target: {target} }});\n"
        + "process.stdout.write(JSON.stringify({ selected: Array.from(st.tablesSelected).sort(),"
        + " calls: calls, absorbed: absorbed }));\n"
    )
    return _node(harness)


def _run_hydrate(pkg_id: str | None, responses: dict) -> dict:
    harness = (
        _JS_EL
        + "var PKG_API = '/api/admin/data-packages';\n"
        + "var REGISTRY_API = '/api/admin/registry';\n"
        + "var CONNECTIONS_API = '/api/admin/source-connections';\n"
        + _var("SOURCE_LABELS", "}")
        + _fn("sourceLabel")
        + f"var responses = {json.dumps(responses)};\n"
        + r"""
var calls = [];
function api(url) { calls.push(url); return Promise.resolve(responses[url]); }
var rendered = 0;
function renderTables() { rendered += 1; }
function discardDraft() {}
function applyDraft() {}
function esc(s) { return String(s); }
var els = { tables: el() };
"""
        + f"var st = {{ pkgId: {json.dumps(pkg_id)} }};\n"
        + _fn("hydrateTables")
        + f"hydrateTables({json.dumps(pkg_id)});\n"
        + "(async () => {\n"
        + _SETTLE
        + "\nprocess.stdout.write(JSON.stringify({ calls: calls, registry: st.registry,"
        + " original: Array.from(st.tablesOriginal || []), selected: Array.from(st.tablesSelected || []),"
        + " rendered: rendered }));\n"
        + "})();\n"
    )
    return _node(harness)


def _picker_bar(registry: list) -> str:
    harness = (
        "var SORTS = [];\nfunction esc(s) { return String(s); }\n"
        + _var("FACET_CATS", "]")
        + _fn("facetValues")
        + _fn("pickerBarHtml")
        + f"var st = {{ registry: {json.dumps(registry)}, tablesSelected: new Set() }};\n"
        + "process.stdout.write(JSON.stringify({ html: pickerBarHtml() }));\n"
    )
    return _node(harness)["html"]


class TestTheComponentExists:
    def test_the_flow_is_a_component_not_a_page_script(self) -> None:
        assert COMPONENT.exists(), "the create-package flow must live in js/components/package_drawer.js"
        assert COMPONENT_CSS.exists(), "the component's own two objects belong in css/package_drawer.css"
        src = COMPONENT.read_text(encoding="utf-8")
        # The public surface every consumer calls.
        assert "window.AgnesPackageDrawer = { open: open, close: close };" in src
        # The shared drawer chrome, not a card of its own vocabulary.
        assert "root.className = 'ds-drawer';" in src
        assert "ds-drawer__panel" in src and "ds-drawer__foot" in src
        assert "modal-overlay" not in src

    def test_the_create_response_carries_only_an_id_so_the_name_rides_along(self) -> None:
        """`POST /api/admin/data-packages` answers `{id}` and nothing else.

        A callback reading `pkg.name` off that body gets `undefined` — which is
        what the chip and the toast used to show ('Data Package "undefined"
        created'). The component must hand the caller what it SENT plus the id.
        """
        res = _run_submit(_CREATE_ST, {"POST /api/admin/data-packages": {"id": "pkg-9"}})
        assert res["doneArgs"] == [{"id": "pkg-9", "name": "Sales", "slug": "sales"}, 0, 0]

    def test_the_undressed_controls_are_dressed_in_the_shared_sheet(self) -> None:
        css = DRAWER_CSS.read_text(encoding="utf-8")
        for selector in (".ds-drawer__color", ".ds-drawer__file", ".ds-drawer__disclose", ".ds-drawer__row"):
            assert selector in css, f"{selector} must live in the shared drawer sheet"
        # `::file-selector-button` is the ONLY part of a file input that can be
        # styled; without it the control is a native grey button beside fields
        # that are not.
        assert "::file-selector-button" in css
        src = COMPONENT.read_text(encoding="utf-8")
        # The select borrows the product's own select chrome rather than a
        # drawer-local copy of it.
        assert "fbar-select" in src
        # …and the access tier borrows the product's segmented control.
        assert "fbar-seg" in src


class TestTheTablesLensKeepsTheEntryPointsAndDropsTheMarkup:
    def test_the_modal_markup_is_gone(self, seeded_app) -> None:
        c = seeded_app["client"]
        html = c.get("/admin/tables", headers=_auth(seeded_app["admin_token"])).text
        assert 'id="createDataPackageModal"' not in html
        # Every field id of the old form went with it — a leftover would be a
        # second, invisible copy of the same inputs.
        for field in ("cdp-name", "cdp-slug", "cdp-status", "cdp-color", "cdp-rbac-rows"):
            assert f'id="{field}"' not in html, field

    def test_the_component_and_its_two_entry_points_stay(self, seeded_app) -> None:
        c = seeded_app["client"]
        html = c.get("/admin/tables", headers=_auth(seeded_app["admin_token"])).text
        assert "js/components/package_drawer.js" in html
        assert "css/package_drawer.css" in html
        # `?new_package=1` — the legacy catalog CTA lands here with it.
        assert "new_package" in html
        # The chip-input's "+ Create new" tail row, which must keep the host so
        # the new package comes back as a chip on the table being edited.
        assert "chip-create" in html
        assert "chipHost: host" in html


class TestThePackagePageReadsAndDoesNotWrite:
    def test_the_component_carries_an_edit_mode(self) -> None:
        res = _run_submit(_EDIT_ST, {"PUT /api/admin/data-packages/pkg-1": {"id": "pkg-1", "name": "Sales"}})
        first = res["calls"][0]
        assert (first["method"], first["url"]) == ("PUT", "/api/admin/data-packages/pkg-1")
        assert first["body"]["name"] == "Sales"
        assert "slug" not in first["body"]
        assert not any(c["url"] == "/api/admin/data-packages" for c in res["calls"])
        assert res["doneArgs"] == [{"id": "pkg-1", "name": "Sales"}]

    def test_the_slug_is_not_editable_when_editing(self) -> None:
        """The slug is permanent — it is in URLs and in grants, and `PUT`
        carries no slug field, so an editable box would silently discard what
        the admin typed. The legacy modal disabled it for the same reason."""
        res = _node(
            _JS_EL
            + "var els = { title: el(), shellTitle: null, sub: el(), lede: el(), slug: el(), slugHint: el(),"
            + " access: el(), tablesLabel: el(), submit: el() };\n"
            + _fn("applyMode")
            + "applyMode('edit'); var edit = els.slug.disabled;\n"
            + "applyMode('create');\n"
            + "process.stdout.write(JSON.stringify({ edit: edit, create: els.slug.disabled }));\n"
        )
        assert res == {"edit": True, "create": False}

    def test_the_builder_hands_back_the_lens_that_sent_it(self, seeded_app) -> None:
        """`?from=` is request input that lands in a `location.href`, so it is
        resolved against a whitelist server-side. An unknown value must fall
        back, never be echoed."""
        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        assert '"/admin/data-packages"' in c.get("/admin/data-packages/new?from=admin", headers=auth).text
        assert '"/library"' in c.get("/admin/data-packages/new", headers=auth).text
        evil = c.get("/admin/data-packages/new?from=https://evil.example.com", headers=auth).text
        assert "evil.example.com" not in evil


class TestTheEditDrawerAlsoOwnsComposition:
    """Editing a package from the Library must include what is IN it.

    The first cut of edit mode carried metadata only, on the reasoning that
    composition belonged behind the "Manage in Admin" door. That split the one
    question an admin actually has open — "is this package right?" — across two
    surfaces, so the drawer now owns membership too. BOTH modes do: create was
    excluded on the reasoning that a package with no id yet has nothing to
    attach a table to, but the group picks in the same form are collected
    before the id exists and applied once the POST answers. So the id was never
    the obstacle — and a create that could not choose tables produced an empty
    package and sent the admin to a second surface to fill it, which is the
    split this drawer exists to close.

    Membership is DIFFED and applied on Save rather than written per tick,
    because the drawer offers Cancel and a click that had already hit the API
    would make that button a lie.
    """

    def test_composition_is_in_the_drawer(self) -> None:
        res = _run_submit(_EDIT_ST, {})
        writes = [(c["method"], c["url"], c["body"]) for c in res["calls"][1:]]
        assert writes == [
            ("POST", "/api/admin/data-packages/pkg-1/tables", {"table_id": "c"}),
            ("DELETE", "/api/admin/data-packages/pkg-1/tables/a", None),
        ]

    def test_the_table_list_is_offered_in_both_modes(self) -> None:
        """The picker used to be hidden on a create (`tablesField.hidden =
        !editing`). It is not any more: the field carries no `hidden` attribute
        and nothing re-hides it per mode, so choosing tables is part of making
        a package rather than a second trip to another surface."""
        src = COMPONENT.read_text()
        assert "tablesField.hidden" not in src, (
            "the create/edit split on the table picker is what this change removed"
        )
        assert '<div class="ds-drawer__field" id="pdw-tables-field">' in src, (
            "the field must not ship hidden either"
        )

    def test_create_hydrates_the_registry_before_the_package_exists(self) -> None:
        """A create has no package to read members from, so `hydrateTables` is
        called with a null id and resolves an empty member set — the registry
        and the project-name lookup are the same two fetches either way."""
        res = _run_hydrate(
            None,
            {
                "/api/admin/registry": {"tables": [{"id": "t1", "source_type": "keboola"}]},
                "/api/admin/source-connections": [],
            },
        )
        assert res["calls"] == ["/api/admin/registry", "/api/admin/source-connections"]
        assert res["original"] == [] and res["selected"] == []
        assert [t["id"] for t in res["registry"]] == ["t1"]
        assert res["rendered"] == 1

    def test_create_applies_membership_after_the_id_exists(self) -> None:
        """Ticks are collected before the POST and written after it answers —
        the same collect-then-apply order the group picks already used. The
        snapshot matters: `st` belongs to the open drawer and the writes land
        after it closes."""
        res = _run_submit(
            _CREATE_ST, {"POST /api/admin/data-packages": {"id": "pkg-9"}}, after="st.tablesSelected.clear();"
        )
        assert [(c["method"], c["url"]) for c in res["calls"]] == [
            ("POST", "/api/admin/data-packages"),
            ("POST", "/api/admin/data-packages/pkg-9/tables"),
            ("POST", "/api/admin/data-packages/pkg-9/tables"),
        ]
        assert [c["body"] for c in res["calls"][1:]] == [{"table_id": "t1"}, {"table_id": "t2"}]

    def test_grant_and_table_failures_are_counted_separately(self) -> None:
        """One merged number would be a worse message than either: a failed
        grant and a failed table send the admin to different places."""
        res = _run_submit(
            _CREATE_ST.replace("new Set(['t1', 't2'])", "new Set(['t1', 't2', 't3'])"),
            {
                "POST /api/admin/data-packages": {"id": "pkg-9"},
                "POST /api/admin/grants": "reject",
                "POST /api/admin/data-packages/pkg-9/tables": "reject",
            },
            grants=[{"group_id": "g1", "requirement": "available"}, {"group_id": "g2", "requirement": "required"}],
        )
        assert res["doneArgs"][1:] == [2, 3]
        caller = (TEMPLATES / "admin_tables.html").read_text(encoding="utf-8")
        assert "table(s) not added" in caller, "the only caller that shows the count must name it"

    def test_membership_is_applied_on_save_not_on_tick(self) -> None:
        res = _run_picker_change(["t1"], "box({ 'data-table-id': 't2' }, true, false)")
        assert res["selected"] == ["t1", "t2"]
        assert res["calls"] == []
        assert res["absorbed"] == 1

    def test_a_failed_table_change_does_not_report_a_failed_save(self) -> None:
        """The metadata PUT has already succeeded by the time membership is
        applied, so a failure there must name what did not happen rather than
        claim the save failed."""
        res = _run_submit(_EDIT_ST, {"POST /api/admin/data-packages/pkg-1/tables": "reject"})
        assert "The other details were saved." in res["failMsg"]
        assert res["doneArgs"] is None
        assert res["closed"] == 0


class TestTheTableListFollowsTheSourceStructure:
    """~500 tables across a handful of projects and a hundred-odd buckets.

    A package is almost never "these three arbitrary tables" — it is "this
    bucket" or "everything from that project", because that is how the source
    systems are organised. A flat list made the admin tick that structure back
    in by hand, one row at a time.

    Two levels, PROJECT › BUCKET, and both carry a tri-state box. Neither is an
    Agnes concept: a project is a source connection and a bucket is its own
    grouping inside it, which is exactly why the list says so in as many words
    (the package is the Agnes container).
    """

    def test_the_list_groups_by_project_then_bucket(self) -> None:
        src = COMPONENT.read_text()
        assert "pdw-grp--project" in src and "pdw-grp--bucket" in src
        assert 'data-group="project"' in src and 'data-group="bucket"' in src

    def test_a_group_box_is_tri_state(self) -> None:
        """all / some / none. `indeterminate` is a property with no HTML
        attribute, so it cannot ride the markup and must be set after paint —
        a group that reads 'all' with one child unticked is a lie."""
        res = _node(
            "var st = { tablesSelected: new Set(['t1']) };\n"
            + _fn("tallyState")
            + _fn("boxAttrs")
            + "process.stdout.write(JSON.stringify({"
            + " none: tallyState([{ id: 'x' }]), some: tallyState([{ id: 't1' }, { id: 'x' }]),"
            + " all: tallyState([{ id: 't1' }]),"
            + " noneAttrs: boxAttrs('none'), someAttrs: boxAttrs('some'), allAttrs: boxAttrs('all') }));\n"
        )
        assert (res["none"], res["some"], res["all"]) == ("none", "some", "all")
        assert res["noneAttrs"] == ""
        assert res["someAttrs"] == ' data-indeterminate="1"'
        assert res["allAttrs"] == " checked"
        assert "b.indeterminate = true;" in COMPONENT.read_text()

    def test_ticking_a_partly_selected_group_selects_the_rest(self) -> None:
        """`indeterminate` reads as unchecked to `.checked`, so a click on a
        partly-selected group must mean "select the rest", never "clear it"."""
        res = _run_picker_change(["t1"], "box({ 'data-project': 'P', 'data-bucket': 'B' }, true, true)")
        assert res["selected"] == ["t1", "t2", "t3"]
        assert res["absorbed"] == 1

    def test_a_group_tick_honours_the_search(self) -> None:
        """`tablesUnder` reads the FILTERED groups, so ticking a group while a
        search is active takes what the reader can see under it, not the whole
        registry."""
        res = _run_picker_change(["t1"], "box({ 'data-project': 'P', 'data-bucket': 'B' }, true, true)", hidden=["t3"])
        assert res["selected"] == ["t1", "t2"]

    def test_project_headings_are_names_not_enum_values(self) -> None:
        """A raw `bigquery` beside a real project's name reads as leaked data.
        Tables with no source CONNECTION group under their source's display
        name instead."""
        src = COMPONENT.read_text()
        assert "SOURCE_LABELS" in src
        assert "'/api/admin/source-connections'" in src, "project names come from the connections"


class TestThePickerKeptWhatTheRetiredDrawerHad:
    """The add-tables drawer this change deleted had the better picker.

    It filtered ~500 registered tables by source, by query mode and by "in no
    package yet", and sorted them five ways; the builder's picker had a search
    box and a project › bucket tree. Consolidating onto one write surface must
    not quietly cost the controls that made composing a large package
    possible, so they moved into the builder.
    """

    def test_the_picker_filters_by_source_and_by_query_mode(self) -> None:
        """Same questions, answered by the product's shared filter engine now
        rather than by a private strip — multi-select and un-choosing come
        with it, so what this pins is that the facets are declared and read
        off the rows."""
        src = COMPONENT.read_text(encoding="utf-8")
        assert "window.FilterToolbar.init(" in src
        cfg = src.split("window.FilterToolbar.init(", 1)[1].split("});", 1)[0]
        for key, attr in (("source", "data-source"), ("mode", "data-mode"),
                          ("project", "data-project-name"), ("packaged", "data-packaged")):
            assert f"key: '{key}'" in cfg, f"the {key} facet must be declared"
            assert f"attr: '{attr}'" in cfg, f"the {key} facet must read {attr}"
        # A facet the engine cannot read off a row filters nothing.
        rows = src.split("function pickerRowsHtml()", 1)[1].split("function renderPicker", 1)[0]
        for attr in ("data-source=", "data-mode=", "data-packaged=", "data-project-name="):
            assert attr in rows, f"rows must carry {attr}"

    def test_a_facet_group_says_what_it_is_a_group_of(self) -> None:
        """`internal` is a value of BOTH vocabularies — a source_type and a
        query_mode — so an unlabelled control renders the same value twice
        meaning two different things. The shared engine answers this
        structurally: each category is its own submenu under its own label,
        and a chip reads "Query mode: internal"."""
        src = COMPONENT.read_text(encoding="utf-8")
        cats = src.split("var FACET_CATS = [", 1)[1].split("];", 1)[0]
        for label in ("'Source'", "'Query mode'", "'Project'"):
            assert label in cats, f"{label} must be a named category"
        assert "fbar-cat__label" in src, "each category renders its own label"

    def test_the_in_no_package_toggle_reads_a_server_flag(self) -> None:
        """Membership spans every OTHER package, so the client cannot derive
        it — and a filter that silently believes everything is unpackaged is
        worse than no filter."""
        res = _run_hydrate(
            "pkg-1",
            {
                "/api/admin/data-packages/pkg-1": {"tables": []},
                "/api/admin/registry": {"tables": [{"id": "t1", "packaged": True}, {"id": "t2"}]},
                "/api/admin/source-connections": [],
            },
        )
        assert {t["id"]: t["packaged"] for t in res["registry"]} == {"t1": True, "t2": False}
        src = COMPONENT.read_text(encoding="utf-8")
        assert "var packaged = t.packaged ? 'packaged' : 'unpackaged';" in src

    def test_the_registry_endpoint_supplies_that_flag(self, seeded_app) -> None:
        c = seeded_app["client"]
        body = c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"])).json()
        for row in body["tables"]:
            assert "packaged" in row, f"{row['id']} carries no packaged flag"
            assert isinstance(row["packaged"], bool)

    def test_a_member_of_this_package_is_never_offered_as_unpackaged(self) -> None:
        """A table the registry no longer lists is still shown (a row you
        cannot see is a row you cannot remove) — and it is in THIS package by
        definition, so the fallback row must not claim otherwise."""
        res = _run_hydrate(
            "pkg-1",
            {
                "/api/admin/data-packages/pkg-1": {"tables": [{"id": "gone"}]},
                "/api/admin/registry": {"tables": [{"id": "t1"}]},
                "/api/admin/source-connections": [],
            },
        )
        by_id = {t["id"]: t for t in res["registry"]}
        assert by_id["gone"]["packaged"] is True
        assert res["selected"] == ["gone"]

    def test_the_toggle_is_offered_only_when_it_narrows_something(self) -> None:
        """On a fresh instance every row is unpackaged, and a control that
        hides nothing is a control that lies."""

        def row(i: str, packaged: bool, source: str = "keboola") -> dict:
            return {"id": i, "packaged": packaged, "source_type": source, "query_mode": "local", "project": "P"}

        assert 'value="unpackaged"' not in _picker_bar([row("a", False), row("b", False)])
        assert 'value="unpackaged"' not in _picker_bar([row("a", True), row("b", True)])
        assert 'value="unpackaged"' in _picker_bar([row("a", True), row("b", False)])
        assert 'data-cat="source"' not in _picker_bar([row("a", True), row("b", False)])
        assert 'data-cat="source"' in _picker_bar([row("a", True), row("b", False, "bigquery")])

    def test_the_sorts_came_across_including_the_stale_first_one(self) -> None:
        src = COMPONENT.read_text(encoding="utf-8")
        for value in ("name_asc", "name_desc", "synced_asc", "synced_desc", "rows_desc"):
            assert f"'{value}'" in src, value

    def test_a_second_open_starts_unfiltered(self) -> None:
        """Inheriting the last visit's narrowing hides rows for a reason
        nobody remembers. There is no reset call to make any more: the bar is
        built from scratch on every open and the engine is re-mounted with it,
        so last visit's search and facets cannot survive into this one."""
        src = COMPONENT.read_text(encoding="utf-8")
        opener = src[src.index("function openPicker()") : src.index("function closePicker()")]
        assert "renderPicker();" in opener
        render = src[src.index("function renderPicker()") : src.index("function renderPickerRows")]
        assert "els.picker.innerHTML = pickerHtml();" in render, "the bar is rebuilt per open"
        assert "mountFbar();" in render, "and the engine re-mounted with it"

    def test_the_strip_is_an_opt_in_slot_on_the_shared_shell(self) -> None:
        """Every other builder's picker must render exactly as before."""
        shell = (STATIC / "js" / "components" / "builder_shell.js").read_text(encoding="utf-8")
        assert "(o.controls || '')" in shell, "the slot must be optional, not required"


def _page_src() -> str:
    return (STATIC / "css" / "admin_data_packages.css").read_text(encoding="utf-8")


def _decommented() -> str:
    """The page source (markup + sheet) with CSS comments stripped.

    Not cosmetic: the narrow block's own comment explains why `display: none`
    is wrong there, and a naive substring check reads that prose as the
    declaration it warns about.
    """
    src = _page_src()
    return re.sub(r"/\*.*?\*/", "", src, flags=re.DOTALL)


def _narrow_block() -> str:
    """The `@container` block that drops the Category column."""
    src = _decommented()
    start = src.index("@container adp-table")
    return src[start : src.index("\n  }", start)]


class TestTheGridsTableStaysInsideThePage:
    """The five-column package table has to FIT its column, not just scroll.

    `.data-table-wrap` scrolls its own overflow (style-custom.css, #1707 A6),
    and that alone was not enough here. `.adp-row__desc` is `nowrap` +
    ellipsis, and under `table-layout: auto` a nowrap cell never ellipsises —
    the browser widens the COLUMN to the whole sentence instead. Measured at
    1440px: 1173px for the Package column, 1627px of table inside a 1204px
    box, "Shared with" cut in half and the Edit button 400px past the right
    edge, behind a nested scrollbar macOS does not paint until you are
    already scrolling.

    `table-layout: fixed` turns the ellipsis on and makes the <colgroup>
    binding — the same fix /admin/users, /admin/tables and the Library table
    already carry — with a `min-width` floor under it and the Actions column
    pinned for the widths below that floor.
    """

    def test_the_table_is_sized_by_its_colgroup_not_by_its_longest_sentence(
        self,
    ) -> None:
        src = _page_src()
        assert "table-layout: fixed" in src
        # The floor: fixed layout divides whatever width it is given, so
        # without one a narrow window shrinks Actions below its own button
        # instead of handing the overflow to the wrap. 720px is the FOUR
        # column floor — see the responsive test below for why five is not
        # what has to fit.
        assert "min-width: 720px" in src

    def test_a_narrow_table_drops_a_column_instead_of_scrolling(self) -> None:
        """Every cue for a cut table is a consolation prize. The reader came
        to read an index, not to scroll one sideways, so below the width where
        five columns fit the table gives up its least load-bearing column and
        goes on fitting — Category, the only decorative column here, which
        survives as a filter above the table and in full on the package's own
        page.

        A CONTAINER query, because what decides this is the width of the
        column the table sits in — the viewport minus a 200px sidebar that
        itself disappears at 820px. A viewport breakpoint would be a guess at
        that arithmetic, wrong on both sides of the sidebar's collapse."""
        src = _page_src()
        assert "container-type: inline-size" in src
        assert "@container adp-table (max-width: 900px)" in src

    def test_the_dropped_column_collapses_rather_than_leaves_the_row(self) -> None:
        """`display: none` on the cells shifts every cell after them one
        column left — the <colgroup> maps by position, so Shared with
        inherited the zeroed column (measured at 0px) and Actions took its
        32%. The cells have to stay in flow and give up what occupies space
        instead."""
        narrow = _narrow_block()
        assert "display: none" not in narrow.split(".adp-cell--cat > *")[0], (
            "the collapsed column uses `display: none` on its cells, which "
            "re-maps every column after it"
        )
        assert "font-size: 0" in narrow, (
            "the <th>'s label is a bare text node — `> * { display: none }` "
            "cannot reach it, so the header would still print 'Category'"
        )

    def test_both_width_sets_sum_to_a_hundred(self) -> None:
        """Under `table-layout: fixed` a colgroup summing to less than 100
        does NOT scale back up in proportion: Chrome hands the whole
        remainder to the LAST column — measured as 206px of Actions beside a
        107px 'Shared with' reading 'Not sh…'."""
        src = _decommented()
        wide = re.findall(r"\.adp-table \.adp-col--\w+ \{ width: (\d+)%", src)
        assert wide and sum(int(v) for v in wide[:5]) == 100, f"five-column set: {wide[:5]}"
        narrow = re.findall(r"width: (\d+)%", _narrow_block())
        # Category's own `width: 0` carries no unit and is excluded.
        assert narrow and sum(int(v) for v in narrow) == 100, f"four-column set: {narrow}"

    def test_the_chip_is_capped_by_its_cell_not_by_a_fraction_of_it(self) -> None:
        """`max-width: 60%` of a ~100px column was 41px of pill around 58px of
        text, so the words hung outside their own tint."""
        src = _page_src()
        chip = src[src.index("  .adp-chip {") : src.index("  .adp-chip svg")]
        assert "max-width: 100%" in chip
        assert "max-width: 60%" not in chip
