"""TCRD-268 — every refusal carries its exit.

Five checks the product computed and rendered nowhere. Each one had been
written once, was right, and had no way to reach a reader:

1. ``tables[].policy`` on the effective-access payload — a live ``COUNT(*)``
   per policied table, on every call, drawn by none of the three surfaces
   that fetch it. And positive-only, so a table somebody CANNOT read was
   absent rather than explained.
2. A ``resource_grants`` row orphaned by a soft-deleted data package, which
   the group and bundle lenses both skip by construction (they walk the live
   projection and look the grant up), so a group's access list read as
   complete while carrying a grant that re-arms on restore.
3. ``bundleFootnote()`` — named in a comment, never written, while the lens
   claimed exhaustiveness ("Every bundle on the instance was searched") about
   a table kind it deliberately omits.
4. ``/admin/activity``'s Resource filter, hardcoded, missing the ``grant:``
   and ``group:`` prefixes the RBAC writes it advertises actually use.

Every test here asserts the RENDERED output or the resolved value, never that
a source file contains the string it is searching for — that inference is
what let this ticket's own findings sit unnoticed, and four of the five sites
below contained a comment describing the fix.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import ClassVar

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPONENT = REPO_ROOT / "app" / "web" / "static" / "js" / "components" / "table_policy.js"
ACCESS_JS = REPO_ROOT / "app" / "web" / "static" / "js" / "admin_access.js"
USER_DETAIL = REPO_ROOT / "app" / "web" / "templates" / "admin_user_detail.html"
PROFILE = REPO_ROOT / "app" / "web" / "templates" / "profile.html"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _node(script: str):
    """Run `script` under node and parse its single JSON line."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads(out.stdout)


def _extract(source: str, signature: str) -> str:
    """One brace-balanced declaration, lifted out of a bigger file.

    Same technique as `tests/test_admin_delivery_next_step.py` — the point is
    to execute the production function rather than a paraphrase of it.
    """
    start = source.index(signature)
    depth = 0
    started = False
    for i in range(start, len(source)):
        ch = source[i]
        if ch == "{":
            depth += 1
            started = True
        elif ch == "}":
            depth -= 1
            if started and depth == 0:
                return source[start : i + 1]
    raise AssertionError(f"unbalanced braces extracting {signature!r}")


# ===========================================================================
# 1 — the per-table read-out reaches a reader
# ===========================================================================


@pytest.fixture
def two_table_workspace(seeded_app, mock_extract_factory):
    """Two registered tables and one analyst who reaches exactly one of them.

    `tbl_orders` is wrapped in a data package granted to a group the analyst
    is in; `tbl_secrets` is registered and granted to nobody. So the analyst
    reaches one table and is refused the other — the shape the `tables` block
    could not express before, because it only ever listed the reachable one.
    """
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    env = seeded_app["env"]
    mock_extract_factory(
        "keboola",
        [
            {"name": "orders", "data": [{"id": "1", "amount": "100"}]},
            {"name": "secrets", "data": [{"id": "1", "payload": "hidden"}]},
        ],
    )
    SyncOrchestrator(analytics_db_path=env["analytics_db"]).rebuild()

    conn = get_system_db()
    try:
        registry = TableRegistryRepository(conn)
        registry.register(id="tbl_orders", name="orders", source_type="keboola", query_mode="local")
        registry.register(id="tbl_secrets", name="secrets", source_type="keboola", query_mode="local")

        users = UserRepository(conn)
        users.create(id="u_analyst", email="analyst@example.com", name="Analyst")
        grant_table_via_package(conn, "tbl_orders", "u_analyst", group_name="Analysts")
    finally:
        conn.close()

    return {**seeded_app, "analyst_token": create_access_token("u_analyst", "analyst@example.com")}


def _entry(tables: list, table_id: str):
    return next((t for t in tables if t["table_id"] == table_id), None)


class TestTheUnreachableHalfIsReported:
    """The field's own docstring says it exists to answer "X says Agnes shows
    her nothing" in one page load. Positive-only, the one table she cannot
    read was the one it could not name."""

    def test_admin_read_names_the_table_the_person_cannot_reach(self, two_table_workspace):
        c = two_table_workspace["client"]
        r = c.get(
            "/api/admin/users/u_analyst/effective-access",
            headers=_auth(two_table_workspace["admin_token"]),
        )
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]

        reached = _entry(tables, "tbl_orders")
        assert reached is not None, tables
        assert reached["readable"] is True

        refused = _entry(tables, "tbl_secrets")
        assert refused is not None, f"the unreachable table is absent, not explained: {tables}"
        assert refused["readable"] is False
        assert refused["policy"]["reason"] == "not_granted"
        assert refused["policy"]["rows_visible"] == 0

    def test_the_self_audit_stays_positive_only(self, two_table_workspace):
        """A non-admin auditing themselves must not learn the id of every
        table on the instance. The unreachable half is an operator's answer
        about somebody else, and it is served where an operator is."""
        c = two_table_workspace["client"]
        r = c.get("/api/me/effective-access", headers=_auth(two_table_workspace["analyst_token"]))
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]
        assert _entry(tables, "tbl_orders") is not None
        assert _entry(tables, "tbl_secrets") is None, "the self-audit disclosed an unreachable table"
        assert all(t["readable"] is True for t in tables)

    def test_an_admin_target_has_no_unreachable_remainder(self, two_table_workspace):
        """Admin bypass reaches every registered table, so asking for the
        unreachable remainder must not invent one."""
        c = two_table_workspace["client"]
        r = c.get(
            "/api/admin/users/admin1/effective-access",
            headers=_auth(two_table_workspace["admin_token"]),
        )
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]
        assert _entry(tables, "tbl_secrets") is not None
        assert all(t["readable"] is True for t in tables), tables

    def test_an_unreachable_collection_table_names_the_real_route(self, two_table_workspace):
        """`get_accessible_tables` grants `source_type='collection'` tables
        through collection ownership/sharing, not the data-package stack
        (src/rbac.py). An unreachable collection-derived table pointing the
        analyst at "get a data package granted" would send them chasing a
        remedy that was never the mechanism here — it needs its own note."""
        from src.db import get_system_db
        from src.repositories import file_corpora_repo, table_registry_repo
        from src.repositories.users import UserRepository

        conn = get_system_db()
        try:
            UserRepository(conn).create(id="u_owner", email="owner@example.com", name="Owner")
        finally:
            conn.close()

        corpus_id = file_corpora_repo().create(
            name="Owner Upload", slug="owner-upload", description=None, created_by="u_owner"
        )
        table_id = f"collection_{corpus_id}_notes_abcd1234"
        table_registry_repo().register(
            id=table_id,
            name="notes",
            registered_by="u_owner",
            source_type="collection",
            bucket=corpus_id,
        )

        c = two_table_workspace["client"]
        r = c.get(
            "/api/admin/users/u_analyst/effective-access",
            headers=_auth(two_table_workspace["admin_token"]),
        )
        assert r.status_code == 200, r.text
        tables = r.json()["tables"]

        collection_entry = _entry(tables, table_id)
        assert collection_entry is not None, f"the unreachable collection table is absent: {tables}"
        assert collection_entry["readable"] is False
        assert collection_entry["policy"]["reason"] == "not_granted"
        assert "collection" in collection_entry["policy"]["note"]
        assert collection_entry["policy"]["note"] != "no data package granted to their groups carries this table"

        package_entry = _entry(tables, "tbl_secrets")
        assert package_entry is not None
        assert package_entry["policy"]["note"] == "no data package granted to their groups carries this table"


class TestTheReadOutRenders:
    """The component, executed. Every verdict is asserted on the HTML it
    returns, not on the presence of a label in its source."""

    def _render(self, payload: dict, audience: str = "other") -> str:
        script = (
            "global.window = {};"
            f"require({str(COMPONENT)!r});"
            f"const html = window.AgnesTablePolicy.render({json.dumps(payload)},"
            f" {{ audience: {json.dumps(audience)} }});"
            "console.log(JSON.stringify({ html }));"
        )
        return _node(script)["html"]

    def test_a_table_that_shows_nothing_says_so(self):
        html = self._render(
            {
                "tables": [
                    {
                        "table_id": "tbl_orders",
                        "readable": True,
                        "policy": {"applies": True, "rows_visible": 0, "reason": "empty_slice", "note": None},
                    }
                ]
            }
        )
        assert "tbl_orders" in html
        assert "No rows" in html
        assert "tpol__state--no" in html
        assert "1 of 1 table show them nothing." in html

    def test_a_refused_filter_is_not_worded_as_an_empty_result(self):
        """An empty mapping table fails CLOSED — the person is refused. An
        admin fixes that upstream, and a "no rows" verdict would send them
        looking at the grant instead."""
        html = self._render(
            {
                "tables": [
                    {
                        "table_id": "tbl_invoices",
                        "readable": True,
                        "policy": {
                            "applies": True,
                            "rows_visible": None,
                            "reason": "mapping_empty",
                            "note": "access mapping 'user_access' is empty",
                        },
                    }
                ]
            }
        )
        assert "Blocked" in html
        assert "user_access" in html, "the note names the mapping table; the row must carry it"

    def test_a_reason_reads_on_the_row_not_in_a_tooltip(self):
        """Caught by hand, in the preview, after the tests went green.

        The reasons shipped in a `title=` first — a native tooltip, so a
        second's delay on a mouse and nothing at all on a keyboard or a
        phone. Every test passed, because "the note appears in the HTML" is
        true of an attribute value too. This one asserts WHERE it appears:
        inside the row's own `.tpol__why`, with no `title=` anywhere in the
        card. A card whose whole subject is a hidden answer must not hide
        its own.
        """
        html = self._render(
            {
                "tables": [
                    {
                        "table_id": "tbl_ledger",
                        "readable": True,
                        "policy": {
                            "applies": True,
                            "rows_visible": None,
                            "reason": "mapping_empty",
                            "note": "access mapping 'user_access' is empty",
                        },
                    }
                ]
            }
        )
        assert "title=" not in html, "a reason went back into a native tooltip"
        why = html[html.index('class="tpol__why"') : html.index("</span>", html.index('class="tpol__why"'))]
        assert "user_access" in why, f"the note is not on the row: {html}"

    def test_the_repeated_verdict_is_glossed_once_not_per_row(self):
        """`Not shared` is most of the list on a real instance. Eight copies
        of one sentence down a column is wallpaper, not an explanation — so
        the card says it once, under the rows it explains. No `note` on any
        row here, so all four fall back to the same default text and gloss
        as one line."""
        tables = [
            {
                "table_id": f"t{i}",
                "readable": False,
                "policy": {"applies": False, "rows_visible": 0, "reason": "not_granted"},
            }
            for i in range(4)
        ]
        html = self._render({"tables": tables})
        assert html.count("no data package granted to their groups carries this table") == 1
        assert 'class="tpol__gloss"' in html

    def test_the_gloss_is_absent_when_nothing_needs_it(self):
        html = self._render(
            {"tables": [{"table_id": "t", "readable": True, "policy": {"applies": False, "reason": "ok"}}]}
        )
        assert "tpol__gloss" not in html

    def test_the_gloss_renders_the_servers_note_not_a_guess(self):
        """The gloss used to hardcode one sentence for every `readable ===
        false` row. A collection-derived table is unreachable for a
        different reason than an ordinary registered one, and the server
        already says which (`policy.note`) — the gloss has to say that, not
        re-guess a universal reason."""
        html = self._render(
            {
                "tables": [
                    {
                        "table_id": "tbl_upload",
                        "readable": False,
                        "policy": {
                            "applies": False,
                            "rows_visible": 0,
                            "reason": "not_granted",
                            "note": "reached through a collection the person owns or that is shared with"
                            " them, not a data package grant",
                        },
                    }
                ]
            }
        )
        assert "reached through a collection the person owns or that is shared with them" in html
        assert "no data package granted to their groups carries this table" not in html

    def test_the_gloss_says_each_distinct_note_once(self):
        """A mix of an ordinary registered table and a collection-derived
        one in the same list carries two different reasons — the gloss has
        to say both, not collapse to one guess or repeat per row."""
        tables = [
            {
                "table_id": "tbl_secrets",
                "readable": False,
                "policy": {
                    "applies": False,
                    "rows_visible": 0,
                    "reason": "not_granted",
                    "note": "no data package granted to their groups carries this table",
                },
            },
            {
                "table_id": "tbl_upload",
                "readable": False,
                "policy": {
                    "applies": False,
                    "rows_visible": 0,
                    "reason": "not_granted",
                    "note": "reached through a collection the person owns or that is shared with"
                    " them, not a data package grant",
                },
            },
        ]
        html = self._render({"tables": tables})
        assert html.count("no data package granted to their groups carries this table") == 1
        assert html.count("reached through a collection the person owns or that is shared with them") == 1
        assert html.count('class="tpol__gloss"') == 2

    def test_a_healthy_row_carries_no_explanation(self):
        """Proportion: the rows that need saying something say it; the rest
        stay one line, or the card becomes the wall it replaced."""
        html = self._render(
            {
                "tables": [
                    {"table_id": "t", "readable": True, "policy": {"applies": True, "rows_visible": 12, "reason": "ok"}}
                ]
            }
        )
        assert "tpol__why" not in html

    def test_an_uncounted_remote_table_is_not_claimed_to_show_rows(self):
        """A policied remote table gets `applies: true, rows_visible: null,
        reason: "ok"` with a skip note — the server refused to run a live
        scan for a page load. That is an unknown, not a confirmed count, so
        neither the summary nor the overflow line may say it shows rows."""
        remote = {
            "table_id": "tbl_remote",
            "readable": True,
            "policy": {
                "applies": True, "rows_visible": None, "reason": "ok",
                "note": "row count skipped for a remote (BigQuery) table to avoid a live scan",
            },
        }
        full = {"table_id": "tbl_full", "readable": True, "policy": {"applies": True, "rows_visible": 5, "reason": "ok"}}
        blind = {"table_id": "tbl_blind", "readable": True, "policy": {"applies": True, "rows_visible": 0, "reason": "empty_slice"}}
        plain = {"table_id": "tbl_plain", "readable": True, "policy": {"applies": False, "rows_visible": None, "reason": "ok"}}

        html = self._render({"tables": [remote, full, plain]})
        assert "shows them rows" not in html, "an uncounted table was reported as confirmed data"
        assert "None of 3 tables is known to show them nothing. 1 table could not be counted." in html

        html = self._render({"tables": [remote, full, blind]})
        assert "1 of 3 tables show them nothing. 1 table could not be counted." in html

        html = self._render({"tables": [full, plain]})
        assert "Every one of 2 tables shows them rows." in html, "unpolicied and counted tables still read as showing rows"

    def test_a_zero_count_under_reason_ok_still_counts_as_blind(self):
        """`reason: "ok"` with `rows_visible: 0` is a real server shape — an
        admin-bypass read or an unpolicied table that is simply empty — and
        it is not a refusal. The row still has to say "0 rows", not
        "Blocked", but the summary and sort must not let the honest reason
        hide the fact that the reader sees nothing there."""
        html = self._render(
            {
                "tables": [
                    {
                        "table_id": "tbl_empty",
                        "readable": True,
                        "policy": {"applies": True, "rows_visible": 0, "reason": "ok"},
                    },
                    {
                        "table_id": "tbl_full",
                        "readable": True,
                        "policy": {"applies": True, "rows_visible": 5, "reason": "ok"},
                    },
                ]
            }
        )
        assert "0 rows" in html
        assert "Blocked" not in html, "an empty table with no refusal must not read as one"
        assert "1 of 2 tables show them nothing." in html
        assert html.index("tbl_empty") < html.index("tbl_full"), "the zero-count row did not sort blind-first"

    def test_an_unreachable_table_is_explained_not_omitted(self):
        html = self._render(
            {
                "tables": [
                    {
                        "table_id": "tbl_secrets",
                        "readable": False,
                        "policy": {
                            "applies": False,
                            "rows_visible": 0,
                            "reason": "not_granted",
                            "note": "no data package granted to their groups carries this table",
                        },
                    }
                ]
            }
        )
        assert "tbl_secrets" in html
        assert "Not shared" in html

    def test_an_unfiltered_table_reports_every_row(self):
        html = self._render(
            {"tables": [{"table_id": "t", "readable": True, "policy": {"applies": False, "reason": "ok"}}]}
        )
        assert "Every row" in html
        assert "Every one of 1 table shows them rows." in html

    def test_the_rows_a_person_cannot_see_sort_above_the_rest(self):
        """The cap can only ever hide a table that shows something."""
        tables = [
            {"table_id": f"ok_{i}", "readable": True, "policy": {"applies": False, "reason": "ok"}} for i in range(20)
        ]
        tables.append(
            {
                "table_id": "zz_blind",
                "readable": True,
                "policy": {"applies": True, "rows_visible": 0, "reason": "empty_slice"},
            }
        )
        html = self._render({"tables": tables})
        assert "zz_blind" in html, "the one table showing nothing was cut by the cap"
        assert html.index("zz_blind") < html.index("ok_0")

    def test_the_cap_names_what_it_withheld(self):
        """Item 5's lesson, applied to the list added by item 1: a cut that
        does not say what it cut is the bug this ticket is about."""
        tables = [
            {"table_id": f"t{i:02d}", "readable": True, "policy": {"applies": False, "reason": "ok"}} for i in range(20)
        ]
        html = self._render({"tables": tables})
        assert "+8 more" in html
        assert "every one of them shows rows" in html

    def test_the_readable_half_survives_a_mostly_unreachable_person(self):
        """Blind-first plus a flat cap inverts on a real instance.

        The sort exists so a cap never hides a table that shows nothing —
        right while a handful are blind, and wrong once almost all of them
        are. On a 464-table instance where 450 are ungranted, every slot
        went to a "Not shared" row in alphabetical order and all 14 tables
        the person could actually read fell into the overflow, so a band
        titled "what Agnes shows in each table" listed only tables it shows
        nothing in.
        """
        tables = [
            {"table_id": f"blind_{i:03d}", "readable": False, "policy": {"applies": False, "reason": "not_granted"}}
            for i in range(450)
        ]
        tables += [
            {"table_id": f"reads_{i:02d}", "readable": True, "policy": {"applies": False, "reason": "ok"}}
            for i in range(14)
        ]
        html = self._render({"tables": tables})
        shown = [t["table_id"] for t in tables if f">{t['table_id']}<" in html]
        assert any(i.startswith("reads_") for i in shown), (
            "every visible row was a table the person cannot read: " + repr(shown)
        )
        assert any(i.startswith("blind_") for i in shown), "the blind half lost its rows entirely"
        assert "450 of 464 tables show them nothing." in html

    def test_the_blind_half_still_wins_the_cap_when_it_is_small(self):
        """The reserve must not cost the original guarantee: while the blind
        rows fit, every one of them is drawn."""
        tables = [
            {"table_id": f"reads_{i:02d}", "readable": True, "policy": {"applies": False, "reason": "ok"}}
            for i in range(60)
        ]
        tables += [
            {"table_id": f"blind_{i}", "readable": False, "policy": {"applies": False, "reason": "not_granted"}}
            for i in range(3)
        ]
        html = self._render({"tables": tables})
        for i in range(3):
            assert f">blind_{i}<" in html, f"blind_{i} was cut while it still fit"

    def test_the_overflow_count_survives_the_reserve(self):
        """Whatever the split, the line under the rows still accounts for
        every row withheld and how many of those show nothing."""
        tables = [
            {"table_id": f"blind_{i:03d}", "readable": False, "policy": {"applies": False, "reason": "not_granted"}}
            for i in range(450)
        ]
        tables += [
            {"table_id": f"reads_{i:02d}", "readable": True, "policy": {"applies": False, "reason": "ok"}}
            for i in range(14)
        ]
        html = self._render({"tables": tables})
        drawn = sum(1 for t in tables if f">{t['table_id']}<" in html)
        hidden_blind = 450 - sum(1 for t in tables if t["readable"] is False and f">{t['table_id']}<" in html)
        assert f"+{464 - drawn} more" in html
        assert f"{hidden_blind} of which show nothing" in html

    def test_a_payload_without_tables_renders_nothing(self):
        """Degrades to "" so a caller can concatenate unconditionally — an
        older server, or a failed fetch that fell back to `{items: []}`."""
        assert self._render({"items": []}) == ""

    def test_the_self_audience_says_you(self):
        html = self._render(
            {"tables": [{"table_id": "t", "readable": True, "policy": {"applies": False, "reason": "ok"}}]},
            audience="self",
        )
        assert "shows you rows" in html


class TestTheThreeSurfacesDrawIt:
    """Each consumer, executed against a stub browser, asserting the band
    reaches the element the page actually writes."""

    def test_the_access_person_lens_writes_the_band(self):
        """`renderSimulation` for real: the production function, its own
        helpers, and the real component behind `window`."""
        js = ACCESS_JS.read_text(encoding="utf-8")
        fns = "\n".join(
            _extract(js, sig)
            for sig in (
                "function resourceIndex() {",
                "function notSharedWith(allItems, reachedIds, shownIds) {",
                "function renderLibraryPreview(preview, uid, isAdmin, ctx) {",
                "function renderSimulation(uid, eff, memberships, preview) {",
            )
        )
        eff = {
            "is_admin": False,
            "items": [],
            "tables": [
                {
                    "table_id": "tbl_orders",
                    "readable": True,
                    "policy": {"applies": True, "rows_visible": 0, "reason": "empty_slice"},
                }
            ],
        }
        script = (
            "global.window = {};"
            f"require({str(COMPONENT)!r});"
            "const AgnesTablePolicy = window.AgnesTablePolicy;"
            "const esc = (s) => String(s ?? '');"
            "const users = [{ id: 'u1', name: 'Malcolm' }];"
            "const overview = { resources: [] };"
            "const WORDS = {};"
            "const ENTITY_PAGE_ADMIN = {};"
            "const AgnesKindGlyph = { groupGlyph: () => '' };"
            "const everyoneGroupId = () => '';"
            "const itemName = (i) => (i && i.name) || '';"
            "let written = '';"
            "const el = () => ({ set innerHTML(v) { written = v; }, get innerHTML() { return written; } });"
            f"{fns}\n"
            f"renderSimulation('u1', {json.dumps(eff)}, [], null);"
            "console.log(JSON.stringify({ html: written }));"
        )
        html = _node(script)["html"]
        assert "tbl_orders" in html, f"the person lens dropped the per-table read-out: {html}"
        assert "No rows" in html

    _SECRETS_TABLE: ClassVar[dict] = {
        "table_id": "tbl_secrets",
        "readable": False,
        "policy": {"applies": False, "rows_visible": 0, "reason": "not_granted"},
    }
    _ONE_GRANT: ClassVar[dict] = {
        "resource_type": "data_package",
        "resource_id": "pkg_1",
        "name": "Sales",
        "via_groups": [{"group_id": "g1", "group_name": "Finance", "kind": "group"}],
    }

    def _user_detail_html(self, payload: dict) -> str:
        """`loadEffectiveAccess`, run with a stubbed fetch and DOM."""
        tpl = USER_DETAIL.read_text(encoding="utf-8")
        fn = _extract(tpl, "async function loadEffectiveAccess() {")
        script = (
            "global.window = {};"
            f"require({str(COMPONENT)!r});"
            "const nodes = {};"
            "const mk = () => ({ innerHTML: '', textContent: '', hidden: false });"
            "global.document = { getElementById: (id) => (nodes[id] = nodes[id] || mk()) };"
            f"global.fetch = async () => ({{ ok: true, json: async () => ({json.dumps(payload)}) }});"
            "const EFFECTIVE_API = '/api/admin/users/u1/effective-access';"
            "const esc = (s) => String(s ?? '');"
            "const count = (n, one) => `${n} ${one}`;"
            "const KIND_ACCENT = {};"
            "const AgnesKindGlyph = { groupGlyph: () => '' };"
            f"{fn}\n"
            "loadEffectiveAccess().then(() =>"
            " console.log(JSON.stringify({ html: nodes['effective-content'].innerHTML })));"
        )
        return _node(script)["html"]

    def test_the_user_detail_page_writes_the_band(self):
        html = self._user_detail_html({"is_admin": False, "items": [self._ONE_GRANT], "tables": [self._SECRETS_TABLE]})
        assert "tbl_secrets" in html, f"/admin/users/<id> dropped the per-table read-out: {html}"
        assert "Not shared" in html

    def test_the_user_detail_page_draws_it_with_nothing_granted_too(self):
        """The empty-grant-list branch is its own render path, and it is
        exactly the state in which somebody asks why they see nothing."""
        html = self._user_detail_html({"is_admin": False, "items": [], "tables": [self._SECRETS_TABLE]})
        assert "No resource access yet" in html
        assert "tbl_secrets" in html, f"the empty branch dropped the read-out: {html}"

    _ORDERS_TABLE: ClassVar[dict] = {
        "table_id": "tbl_orders",
        "readable": True,
        "policy": {"applies": True, "rows_visible": 3, "reason": "ok"},
    }

    def _profile_html(self, payload: dict) -> str:
        """The self-service surface. `data.items` was all it read."""
        tpl = PROFILE.read_text(encoding="utf-8")
        block = tpl[tpl.index("// ── Effective access ─") : tpl.index("// ── Notification channels ─")]
        script = (
            "global.window = {};"
            f"require({str(COMPONENT)!r});"
            "const nodes = {};"
            "const mk = () => ({ innerHTML: '', textContent: '' });"
            "global.document = {"
            " getElementById: (id) => (nodes[id] = nodes[id] || mk()),"
            " createElement: () => ({ set textContent(v) { this._v = String(v == null ? '' : v); },"
            " get innerHTML() { return this._v || ''; } }) };"
            f"global.fetch = async () => ({{ ok: true, json: async () => ({json.dumps(payload)}) }});"
            f"{block}\n"
            "setTimeout(() => console.log(JSON.stringify("
            "{ html: nodes['effective-access-host'].innerHTML })), 20);"
        )
        return _node(script)["html"]

    def test_the_profile_page_writes_the_band(self):
        html = self._profile_html({"is_admin": False, "items": [self._ONE_GRANT], "tables": [self._ORDERS_TABLE]})
        assert "tbl_orders" in html, f"/me/profile dropped the per-table read-out: {html}"
        assert "3 rows" in html

    def test_the_profile_page_draws_it_with_nothing_granted_too(self):
        html = self._profile_html({"is_admin": False, "items": [], "tables": [self._ORDERS_TABLE]})
        assert "No resource access yet" in html
        assert "tbl_orders" in html, f"the empty branch dropped the read-out: {html}"


# ===========================================================================
# 3 — bundleFootnote(): the lens says what it does not list
# ===========================================================================


class TestTheBundleLensNamesWhatItOmits:
    """`bundleFootnote()` existed as a promise in a comment on `BUNDLE_LEAD`
    ("`bundleFootnote()` says so on the page rather than leaving the omission
    to be discovered") and as nothing else. Executed here, not grepped: the
    comment was itself the evidence that a scan for the name would pass."""

    _OVERVIEW: ClassVar[dict] = {
        "resources": [
            {
                "type_key": "data_package",
                "type_display": "Data packages",
                "blocks": [{"name": "Data packages", "items": [{"resource_id": "pkg_1", "name": "Sales"}]}],
            },
            {
                "type_key": "table",
                "type_display": "Tables",
                "blocks": [
                    {
                        "name": "in.c-main",
                        "items": [
                            {"resource_id": "tbl_orders", "name": "orders"},
                            {"resource_id": "tbl_items", "name": "items"},
                        ],
                    }
                ],
            },
        ]
    }

    def _footnote(self, overview: dict, q: str = "") -> str:
        js = ACCESS_JS.read_text(encoding="utf-8")
        fn = _extract(js, "function bundleFootnote(q) {")
        script = (
            "const esc = (s) => String(s ?? '');"
            'const BUNDLE_LEAD = new Set(["data_package", "memory_domain", "semantic_model", "recipe",'
            ' "marketplace_plugin", "store_entity", "data_app", "agent", "collection",'
            ' "corpus_file", "chat"]);'
            f"const overview = {json.dumps(overview)};"
            f"{fn}\n"
            f"console.log(JSON.stringify({{ html: bundleFootnote({json.dumps(q)}) }}));"
        )
        return _node(script)["html"]

    def test_the_omitted_kinds_are_named_with_their_counts(self):
        html = self._footnote(self._OVERVIEW)
        assert "2 tables" in html
        assert "By group" in html, "naming the omission without its exit is half an answer"

    def test_a_kind_the_projection_carries_is_counted_from_the_projection(self):
        """`table` is the special case above; every OTHER omitted kind is read
        off the payload, so one added to `ResourceType` and left out of
        `BUNDLE_LEAD` is named here without anyone remembering to."""
        overview = {
            "resources": [
                self._OVERVIEW["resources"][0],
                {
                    "type_key": "memory_item",
                    "type_display": "Memory items",
                    "blocks": [{"name": "b", "items": [{"resource_id": "m1", "name": "note"}]}],
                },
            ]
        }
        assert "1 memory item" in self._footnote(overview)

    def test_a_miss_that_matches_an_omitted_kind_names_the_match(self):
        """The exit, in the one place the reader needs it: they searched for
        a table, the lens does not list tables, and the By-group lens does."""
        html = self._footnote(self._OVERVIEW, q="orders")
        assert "1 table" in html
        assert "2 tables" not in html
        assert "?by=group" in html

    def test_tables_are_named_even_though_the_projection_omits_them(self):
        """The omission a reader actually hits. `table` is not merely outside
        `BUNDLE_LEAD` — `app/resource_types.py` marks it
        `offered_on_access=False`, so the projection carries no tables at all
        and NEITHER lens can find one. A footnote driven purely off the
        projection would therefore stay silent about the exact search that
        brought somebody here, which is how the first cut of this fix
        rendered nothing on a seeded instance.
        """
        only_leads = {"resources": [self._OVERVIEW["resources"][0]]}
        for html in (self._footnote(only_leads), self._footnote(only_leads, q="orders")):
            assert "Tables are not listed" in html
            assert "/admin/tables" in html, "naming the omission without its exit is half an answer"

    def test_a_kind_left_out_of_the_lead_set_is_named_without_being_listed(self):
        """Driven off the projection: a new ResourceType that nobody adds to
        `BUNDLE_LEAD` starts being named here on its own."""
        overview = {
            "resources": [
                self._OVERVIEW["resources"][0],
                {
                    "type_key": "brand_new_kind",
                    "type_display": "Brand new kinds",
                    "blocks": [{"name": "b", "items": [{"resource_id": "x1", "name": "x"}]}],
                },
            ]
        }
        assert "1 brand new kind" in self._footnote(overview)

    def test_the_lens_no_longer_claims_every_resource_was_searched(self):
        """The overclaim itself. It is a string in a rendered branch, so this
        one is a source assertion by nature — paired with the executed tests
        above, which is where the replacement is proved to say something."""
        js = ACCESS_JS.read_text(encoding="utf-8")
        assert "Every resource on the instance was searched" not in js
        assert "Every bundle on the instance was searched" in js


# ===========================================================================
# 5 — the person lens's truncation names its remainder
# ===========================================================================


class TestThePersonLensNamesWhatItTruncated:
    """Already shipped when this ticket was re-audited (`GAP_MAX`, the
    `+N more not shared with them` line, and a band label carrying the true
    total). Pinned rather than rewritten — the finished work re-reported
    itself twice on this ticket, once under a renamed symbol, and an executed
    guard is what makes the third audit unnecessary."""

    def _preview(self, missing_n: int) -> str:
        js = ACCESS_JS.read_text(encoding="utf-8")
        fn = _extract(js, "function renderLibraryPreview(preview, uid, isAdmin, ctx) {")
        missing = [{"resource_id": f"pkg_{i:03d}", "name": f"Package {i}"} for i in range(missing_n)]
        script = (
            "const esc = (s) => String(s ?? '');"
            "const WORDS = {};"
            "const ENTITY_PAGE_ADMIN = {};"
            "const itemName = (i) => (i && i.name) || '';"
            f"{fn}\n"
            "const html = renderLibraryPreview({ sections: [] }, 'u1', false,"
            f" {{ missing: {json.dumps(missing)}, dangling: [] }});"
            "console.log(JSON.stringify({ html }));"
        )
        return _node(script)["html"]

    def test_the_overflow_names_the_remainder(self):
        html = self._preview(20)
        assert "+8 more not shared with them" in html

    def test_the_band_label_carries_the_true_total_not_the_shown_count(self):
        html = self._preview(20)
        assert 'class="ax-preview__n">20<' in html

    def test_a_list_that_fits_says_nothing_about_an_overflow(self):
        html = self._preview(3)
        assert "more not shared" not in html


# ===========================================================================
# 4 — /admin/activity can filter to the prefixes it records
# ===========================================================================

ACTIVITY_TPL = REPO_ROOT / "app" / "web" / "templates" / "activity_center.html"

#: The stub <select> the two node tests below drive. Enough of the real
#: element's contract for `fillSelect` / `openPanel` to be exercised
#: unchanged: an option list, `value` that only takes a value it HAS an
#: option for (the browser rule the panel-button fix exists for), and
#: `querySelector('option[value="x"]')`.
_SELECT_STUB = """
class Sel {
  constructor(id) { this.id = id; this._opts = []; this._value = ''; }
  get options() { return this._opts; }
  appendChild(o) { this._opts.push(o); return o; }
  remove(i) { this._opts.splice(i, 1); }
  querySelector(sel) {
    const m = /option\\[value="(.*)"\\]/.exec(sel);
    return m ? (this._opts.find((o) => o.value === m[1]) || null) : null;
  }
  get value() { return this._value; }
  set value(v) {
    // A real <select> silently refuses a value it has no option for.
    this._value = this._opts.some((o) => o.value === v) ? v : '';
  }
  get selectedIndex() { return this._opts.findIndex((o) => o.value === this._value); }
}
global.document = {
  createElement: () => ({ value: '', textContent: '', setAttribute() {}, classList: { toggle() {}, add() {} } }),
  querySelector: () => null,
  querySelectorAll: () => [],
};
"""


class TestTheActivityResourceFilterKnowsRbacWrites:
    """The page's copy advertises RBAC writes, both prefixes are what
    `app/api/access.py` logs them under, and neither was on the dropdown."""

    def _template_fn(self, *signatures: str) -> str:
        tpl = ACTIVITY_TPL.read_text(encoding="utf-8")
        return "\n".join(_extract(tpl, sig) for sig in signatures)

    def test_the_endpoint_reports_the_prefixes_a_grant_write_leaves(self, seeded_app):
        """End to end: write a grant through the API, then ask the facets
        endpoint what prefixes the trail holds."""
        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])

        g = c.post("/api/admin/groups", json={"name": "tcrd268-group"}, headers=admin)
        assert g.status_code == 201, g.text
        group_id = g.json()["id"]

        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "TCRD-268 package", "slug": "tcrd-268-package", "description": "d"},
            headers=admin,
        )
        assert pkg.status_code in (200, 201), pkg.text
        pkg_id = pkg.json()["id"]

        gr = c.post(
            "/api/admin/grants",
            json={"group_id": group_id, "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        )
        assert gr.status_code == 201, gr.text

        r = c.get("/api/admin/observability/facets?since_minutes=60", headers=admin)
        assert r.status_code == 200, r.text
        prefixes = {p["value"] for p in r.json()["resource_prefixes"]}
        assert "grant:" in prefixes, f"a grant write left no filterable prefix: {sorted(prefixes)}"
        assert "group:" in prefixes, f"a group write left no filterable prefix: {sorted(prefixes)}"

        # Selecting one prefix and re-fetching (a window change re-runs
        # `loadFacets` with the current `resource_prefix` still on the
        # request, per `filterParams()`) must not erase the other.
        r2 = c.get(
            "/api/admin/observability/facets?since_minutes=60&resource_prefix=grant:",
            headers=admin,
        )
        assert r2.status_code == 200, r2.text
        prefixes2 = {p["value"] for p in r2.json()["resource_prefixes"]}
        assert "grant:" in prefixes2
        assert "group:" in prefixes2, (
            f"picking `grant:` narrowed the Resource dropdown's own option set to just itself: {sorted(prefixes2)}"
        )

    def test_the_dropdown_no_longer_carries_a_hand_written_list(self):
        """Two copies of it, in fact — the native select and the paired
        ds.dropdown — kept in step by hand."""
        tpl = ACTIVITY_TPL.read_text(encoding="utf-8")
        block = tpl[tpl.index('<label for="f-resource">') : tpl.index('<label for="f-q">')]
        assert 'value="table:"' not in block
        assert "'value': 'table:'" not in block
        assert block.count("<option") == 1, "the Resource select still ships a hardcoded list"

    def test_loadfacets_builds_the_options_from_the_payload(self):
        """`loadFacets` executed, with the production `fillSelect` behind it:
        the options the page ends up with, not the source that makes them."""
        fns = self._template_fn(
            "async function loadFacets() {",
            "function fillSelect(sel, items, current, mk, missingLabel) {",
        )
        payload = {
            "users": [],
            "actions": [],
            "sources": [],
            "resource_prefixes": [
                {"value": "grant:", "count": 12},
                {"value": "memory_domain_suggestion:", "count": 2},
            ],
        }
        script = (
            _SELECT_STUB + "const fUser = new Sel('f-user'), fAct = new Sel('f-action'),"
            " fSrc = new Sel('f-source'), fResource = new Sel('f-resource');"
            "const state = { resource_prefix: '' };"
            "const filterParams = () => new URLSearchParams();"
            f"const get = async () => ({json.dumps(payload)});"
            "const syncObsFacetDropdown = () => {};"
            f"{fns}\n"
            "loadFacets().then(() => console.log(JSON.stringify({"
            " values: fResource.options.map((o) => o.value),"
            " labels: fResource.options.map((o) => o.textContent) })));"
        )
        got = _node(script)
        assert "grant:" in got["values"], got
        assert "grant (12)" in got["labels"], got
        # The colon is the filter's unit and stays on the VALUE; the label is
        # what a reader scans, so it loses the colon and the underscores.
        assert "memory domain suggestion (2)" in got["labels"], got

    def test_the_url_state_survives_the_rebuild(self):
        """A `?resource_prefix=` deep link is applied before the options
        exist, so `fillSelect` has to re-apply it — otherwise the table is
        filtered and the dropdown says Any."""
        fns = self._template_fn(
            "async function loadFacets() {",
            "function fillSelect(sel, items, current, mk, missingLabel) {",
        )
        payload = {"users": [], "actions": [], "sources": [], "resource_prefixes": [{"value": "grant:", "count": 3}]}
        script = (
            _SELECT_STUB + "const fUser = new Sel('f-user'), fAct = new Sel('f-action'),"
            " fSrc = new Sel('f-source'), fResource = new Sel('f-resource');"
            "const state = { resource_prefix: 'grant:' };"
            "const filterParams = () => new URLSearchParams();"
            f"const get = async () => ({json.dumps(payload)});"
            "const syncObsFacetDropdown = () => {};"
            f"{fns}\n"
            "loadFacets().then(() => console.log(JSON.stringify({ value: fResource.value })));"
        )
        assert _node(script)["value"] == "grant:"

    def test_the_active_prefix_survives_a_rebuild_that_drops_it(self):
        """Every facet bucket honours the OTHER active filters, so the prefix
        the reader is filtering ON can be missing from the rebuilt list —
        pick `grant:`, then a user with no grant events. A real <select>
        refuses a value it has no option for, so the control fell back to
        Any while `state.resource_prefix` kept filtering every request: the
        dropdown said no filter, the table showed one."""
        fns = self._template_fn(
            "async function loadFacets() {",
            "function fillSelect(sel, items, current, mk, missingLabel) {",
        )
        payload = {
            "users": [],
            "actions": [],
            "sources": [],
            # The bucket came back WITHOUT the selected prefix.
            "resource_prefixes": [{"value": "table:", "count": 4}],
        }
        script = (
            _SELECT_STUB + "const fUser = new Sel('f-user'), fAct = new Sel('f-action'),"
            " fSrc = new Sel('f-source'), fResource = new Sel('f-resource');"
            # The real select ships `<option value="">Any</option>` at index 0;
            # fillSelect's reset loop keeps it and clears the rest.
            "fResource.appendChild({ value: '', textContent: 'Any' });"
            "const state = { resource_prefix: 'grant:' };"
            "const filterParams = () => new URLSearchParams();"
            f"const get = async () => ({json.dumps(payload)});"
            "const syncObsFacetDropdown = () => {};"
            f"{fns}\n"
            "loadFacets().then(() => console.log(JSON.stringify({"
            " value: fResource.value,"
            " labels: fResource.options.map((o) => o.textContent) })));"
        )
        got = _node(script)
        assert got["value"] == "grant:", (
            f"the rebuilt select dropped the active filter and read Any: {got}"
        )
        # It is shown for what it is — on, and matching nothing in this view.
        assert "grant (0)" in got["labels"], got

    def test_a_rebuild_that_keeps_the_prefix_does_not_duplicate_it(self):
        """The zero-count fallback must only fire when the bucket really
        omits the value — otherwise every refresh grows the list."""
        fns = self._template_fn(
            "async function loadFacets() {",
            "function fillSelect(sel, items, current, mk, missingLabel) {",
        )
        payload = {
            "users": [],
            "actions": [],
            "sources": [],
            "resource_prefixes": [{"value": "grant:", "count": 7}],
        }
        script = (
            _SELECT_STUB + "const fUser = new Sel('f-user'), fAct = new Sel('f-action'),"
            " fSrc = new Sel('f-source'), fResource = new Sel('f-resource');"
            "fResource.appendChild({ value: '', textContent: 'Any' });"
            "const state = { resource_prefix: 'grant:' };"
            "const filterParams = () => new URLSearchParams();"
            f"const get = async () => ({json.dumps(payload)});"
            "const syncObsFacetDropdown = () => {};"
            f"{fns}\n"
            "loadFacets().then(() => loadFacets()).then(() => console.log(JSON.stringify({"
            " value: fResource.value,"
            " values: fResource.options.map((o) => o.value),"
            " labels: fResource.options.map((o) => o.textContent) })));"
        )
        got = _node(script)
        assert got["value"] == "grant:", got
        assert got["values"].count("grant:") == 1, got
        assert "grant (0)" not in got["labels"], got
        assert "grant (7)" in got["labels"], got

    def _open_panel(self, resource: str, options: list[str]) -> dict:
        fn = self._template_fn("function openPanel(r) {", "function meta(label, value) {")
        opts = ", ".join(json.dumps(o) for o in options)
        script = (
            _SELECT_STUB
            + "const fUser = new Sel('f-user'), fAct = new Sel('f-action'), fResource = new Sel('f-resource');"
            f"for (const v of [{opts}]) fResource.appendChild({{ value: v, textContent: v }});"
            "const state = { user_id: '', action_prefix: '', resource_prefix: '' };"
            "const nodes = {};"
            "const mk = () => ({ hidden: true, onclick: null, textContent: '', innerHTML: '' });"
            "const $ = (id) => (nodes[id] = nodes[id] || mk());"
            "const panelTitle = mk(), panelMeta = mk(), panelP = mk(), panelR = mk(), panel = mk();"
            "const formatTime = (t) => String(t);"
            "const prettyJson = (v) => String(v);"
            "const escapeHtml = (s) => String(s == null ? '' : s);"
            "let refreshed = 0;"
            "const writeUrl = () => {};"
            "const refreshAll = () => { refreshed += 1; };"
            "const syncDropdownFromSelect = () => {};"
            "const syncObsFacetDropdown = () => {};"
            "global.event = { currentTarget: { classList: { add() {} } } };"
            f"{fn}\n"
            f"openPanel({{ action: 'resource_grant.created', resource: {json.dumps(resource)} }});"
            "const btn = $('obs-panel-filter-resource');"
            "const hiddenBefore = btn.hidden;"
            "if (btn.onclick) btn.onclick();"
            "console.log(JSON.stringify({ hiddenBefore, applied: state.resource_prefix,"
            " selected: fResource.value, refreshed }));"
        )
        return _node(script)

    def test_the_pivot_survives_a_prefix_the_dropdown_has_not_seen(self):
        """The failure this fixes: the control withdrew itself on exactly the
        rows an access-responsible admin opened the page for."""
        got = self._open_panel("grant:1234", options=["", "table:"])
        assert got["hiddenBefore"] is False, "the pivot hid itself on a grant row"
        assert got["applied"] == "grant:"
        assert got["selected"] == "grant:", "the option was never created, so the select refused the value"
        assert got["refreshed"] == 1

    def test_the_pivot_still_works_for_a_prefix_already_listed(self):
        got = self._open_panel("table:tbl_orders", options=["", "table:"])
        assert got["hiddenBefore"] is False
        assert got["applied"] == "table:"
        assert got["selected"] == "table:"

    def test_a_resource_with_no_prefix_offers_no_pivot(self):
        """`manifest` / `auth` carry no prefix; there is nothing to pivot to."""
        got = self._open_panel("manifest", options=["", "table:"])
        assert got["hiddenBefore"] is True
        assert got["applied"] == ""


# ===========================================================================
# 2 — a grant orphaned by a soft-deleted package is visible
# ===========================================================================


class TestADanglingGrantIsVisibleInstanceWide:
    """The soft delete keeps the grant deliberately, for the undo. Nothing
    counted them, and both lenses skip them by construction."""

    def test_the_signal_is_silent_while_every_grant_resolves(self, seeded_app):
        """Rule 1 — zero renders nothing. Asserted first, so the positive
        test below cannot be passing on a resolver that always fires."""
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-live"}, headers=admin)
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Live package", "slug": "tcrd268-live-pkg"},
            headers=admin,
        )
        assert pkg.status_code in (200, 201), pkg.text
        gr = c.post(
            "/api/admin/grants",
            json={
                "group_id": g.json()["id"],
                "resource_type": "data_package",
                "resource_id": pkg.json()["id"],
            },
            headers=admin,
        )
        assert gr.status_code == 201, gr.text
        assert _resolve_dangling_grants() is None

    def test_soft_deleting_the_package_leaves_a_counted_grant(self, seeded_app):
        """The whole finding, end to end: grant, delete the package, and the
        grant is still there — now with something that says so."""
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-orphan"}, headers=admin)
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Doomed package", "slug": "tcrd268-doomed"},
            headers=admin,
        )
        pkg_id = pkg.json()["id"]
        gr = c.post(
            "/api/admin/grants",
            json={"group_id": g.json()["id"], "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        )
        assert gr.status_code == 201, gr.text

        d = c.delete(f"/api/admin/data-packages/{pkg_id}", headers=admin)
        assert d.status_code in (200, 204), d.text

        # The grant survives the delete — that is the documented behaviour
        # this signal exists to make visible, not a bug to fix here.
        grants = c.get("/api/admin/grants", headers=admin).json()
        assert any(x["resource_id"] == pkg_id for x in grants), "the soft delete took the grant with it"

        signal = _resolve_dangling_grants()
        assert signal is not None, "a grant pointing at a deleted package went uncounted"
        assert signal.count == 1
        assert signal.href == "/admin/access"
        assert "deleted data package" in signal.blurb

    def test_the_signal_is_registered_in_the_breakage_zone(self):
        from app.web.admin_signals import ZONE_NEEDS_FIXING, signals_for_zone

        spec = next((s for s in signals_for_zone(ZONE_NEEDS_FIXING) if s.key == "dangling_grants"), None)
        assert spec is not None, "the resolver exists but no row on /admin renders it"
        assert spec.resolve is not None

    def test_a_grant_that_never_pointed_at_a_real_package_reads_differently(self, seeded_app):
        """A soft-deleted package and an id that was never a real package
        both fail the live-projection lookup, but only the first has a
        restore that re-arms the grant — the blurb has to say which."""
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-never-existed"}, headers=admin)
        gr = c.post(
            "/api/admin/grants",
            json={"group_id": g.json()["id"], "resource_type": "data_package", "resource_id": "pkg_never_existed"},
            headers=admin,
        )
        assert gr.status_code == 201, gr.text

        signal = _resolve_dangling_grants()
        assert signal is not None
        assert signal.count == 1
        assert "no longer exists" in signal.blurb
        assert "deleted data package" not in signal.blurb

    def test_a_mixed_batch_names_both_reasons(self, seeded_app):
        from app.web.admin_signals import _resolve_dangling_grants

        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-mixed"}, headers=admin)
        gid = g.json()["id"]
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Doomed mixed package", "slug": "tcrd268-doomed-mixed"},
            headers=admin,
        )
        pkg_id = pkg.json()["id"]
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        ).raise_for_status()
        c.delete(f"/api/admin/data-packages/{pkg_id}", headers=admin)
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": "pkg_never_existed_2"},
            headers=admin,
        ).raise_for_status()

        signal = _resolve_dangling_grants()
        assert signal is not None
        assert signal.count == 2
        assert "deleted data package" in signal.blurb
        assert "no longer exists" in signal.blurb

    def test_the_overview_payload_carries_the_dangling_status(self, seeded_app):
        """`/api/admin/access-overview` is what the group lens actually
        reads (`admin_access.js`'s `overview.grants`) — the split has to
        reach the payload, not just the signal blurb."""
        c = seeded_app["client"]
        admin = _auth(seeded_app["admin_token"])
        g = c.post("/api/admin/groups", json={"name": "tcrd268-overview"}, headers=admin)
        gid = g.json()["id"]
        pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Overview doomed package", "slug": "tcrd268-overview-doomed"},
            headers=admin,
        )
        pkg_id = pkg.json()["id"]
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": pkg_id},
            headers=admin,
        ).raise_for_status()
        c.delete(f"/api/admin/data-packages/{pkg_id}", headers=admin)
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": "pkg_never_existed_overview"},
            headers=admin,
        ).raise_for_status()

        overview = c.get("/api/admin/access-overview", headers=admin).json()
        by_rid = {r["resource_id"]: r for r in overview["grants"] if r["group_id"] == gid}
        assert by_rid[pkg_id]["dangling_status"] == "deleted"
        assert by_rid["pkg_never_existed_overview"]["dangling_status"] == "missing"
        # An ordinary, live grant carries no dangling status at all.
        live_pkg = c.post(
            "/api/admin/data-packages",
            json={"name": "Overview live package", "slug": "tcrd268-overview-live"},
            headers=admin,
        ).json()["id"]
        c.post(
            "/api/admin/grants",
            json={"group_id": gid, "resource_type": "data_package", "resource_id": live_pkg},
            headers=admin,
        ).raise_for_status()
        overview2 = c.get("/api/admin/access-overview", headers=admin).json()
        by_rid2 = {r["resource_id"]: r for r in overview2["grants"] if r["group_id"] == gid}
        assert by_rid2[live_pkg]["dangling_status"] is None

    def _render_group_lens(self, grants: list, items: list, waiting: list | None = None, tier_filter: bool = False) -> str:
        """`renderResources` for real — the production row loop, which walks
        the live projection and therefore cannot reach a dangling grant on
        its own."""
        js = ACCESS_JS.read_text(encoding="utf-8")
        fns = "\n".join(
            _extract(js, sig)
            for sig in (
                "function grantsFor(groupId, opts) {",
                "function grantOf(groupId, type, resourceId) {",
                "function holdingHeadsRows(ownRows, setElsewhereRows) {",
                "function renderResources() {",
            )
        )
        # `itemOf` is an arrow const, not a function declaration — lifted by
        # its own anchor rather than by the brace walker.
        item_of = js[js.index("  const itemOf = (type, rid) => {") : js.index("  //: Does an everyone-wide grant")]
        fns = f"{item_of}\n{fns}"
        overview = {
            "groups": [{"id": "g1", "name": "Finance", "member_count": 3}],
            "families": [{"key": "knowledge", "display_name": "Knowledge", "blurb": ""}],
            "resources": [
                {
                    "type_key": "data_package",
                    "type_display": "Data packages",
                    "family": "knowledge",
                    "blocks": [{"name": "Data packages", "items": items}],
                }
            ],
            "grants": grants,
        }
        script = (
            "let written = '';"
            "const nodes = {};"
            "const mk = () => ({ hidden: false, textContent: '', innerHTML: '' });"
            "const el = (id) => (id === 'ax-resources'"
            " ? { set innerHTML(v) { written = v; }, get innerHTML() { return written; } }"
            " : (nodes[id] = nodes[id] || mk()));"
            "global.document = { querySelectorAll: () => [], querySelector: () => null };"
            "const esc = (s) => String(s ?? '');"
            "const renderIdentity = () => {};"
            "const paintBucketBoxes = () => {};"
            "const findWrap = mk();"
            "const selectedGroup = 'g1';"
            "const scopeSelected = false;"
            "const resourceFilter = '';"
            "const LEAD_TYPE = 'data_package';"
            "const facets = new Map([['kind', new Set()]]);"
            f"const facetOn = (k) => {'k === \"tier\"' if tier_filter else 'false'};"
            "const facetHas = () => false;"
            "const everyoneGroupId = () => '';"
            "const itemName = (i) => (i && i.name) || '';"
            "const itemProvenance = () => '';"
            "const whoGranted = () => '';"
            "const kindTag = () => '<span class=\"ax-r__kd\"></span>';"
            "const kindToken = () => '';"
            "const controlCell = () => '';"
            "const manageCell = () => '<button data-revoke>Revoke</button>';"
            "const OWNER_SHARED = new Set();"
            "const ENTITY_PAGE = {};"
            "const window = { AgnesKindGlyph: null };"
            "const fmtDate = (d) => String(d || '');"
            "const SHARE_REQUESTS_PAGE = '/admin/agents/requests';"
            "const requestHref = (req) => `/admin/agents/requests#request-${req.id}`;"
            "const askedLine = (req) => `Asked by ${req.requested_by_email}`;"
            "const reviewLink = (req) => `<a href=\"${requestHref(req)}\" data-review-request=\"${req.id}\">Review →</a>`;"
            f"const waitingForGroup = () => {json.dumps(waiting or [])};"
            f"const overview = {json.dumps(overview)};"
            f"{fns}\n"
            "renderResources();"
            "console.log(JSON.stringify({ html: written }));"
        )
        return _node(script)["html"]

    def test_the_group_lens_draws_the_row_the_signal_counts(self):
        """Rule 3, executed: the destination has to be able to show them."""
        html = self._render_group_lens(
            grants=[
                {"id": "gr1", "group_id": "g1", "resource_type": "data_package", "resource_id": "pkg_live"},
                {"id": "gr2", "group_id": "g1", "resource_type": "data_package", "resource_id": "pkg_deleted"},
            ],
            items=[{"resource_id": "pkg_live", "name": "Sales"}],
        )
        assert "pkg_deleted" in html, f"the group lens still cannot draw a dangling grant: {html}"
        assert "Points at nothing" in html
        assert 'data-rid="pkg_deleted"' in html, "the row carries no id, so Revoke cannot act on it"
        assert "data-revoke" in html, "a finding with no way to act on it is half an answer"
        assert 'class="ax-colhd"' in html, "the row has four columns and nothing heading them"

    def test_a_group_whose_only_holding_is_an_orphan_still_gets_the_header(self):
        """The narrow case the column-header guard cares about. A dangling
        grant fills all four columns, so it wants the header — unlike the
        inherited-grant SUMMARY, which is a sentence and must not summon one
        (`tests/test_access_vocabulary.py::TestInheritedRowsCollapseToOneLine`).
        """
        html = self._render_group_lens(
            grants=[{"id": "gr1", "group_id": "g1", "resource_type": "data_package", "resource_id": "pkg_gone"}],
            items=[],
        )
        assert "pkg_gone" in html
        assert 'class="ax-colhd"' in html, "a group holding only an orphan got no column header"

    def test_a_waiting_agent_share_is_its_own_section_not_a_grant(self):
        """An owner's share request is not a grant yet, so it must not read
        as one: its own labelled section, a Waiting state instead of a tier,
        and no Revoke, only the way to where an admin decides it."""
        html = self._render_group_lens(
            grants=[{"id": "gr1", "group_id": "g1", "resource_type": "data_package", "resource_id": "pkg_live"}],
            items=[{"resource_id": "pkg_live", "name": "Sales"}],
            waiting=[
                {
                    "id": "r1",
                    "resource_id": "agent_1",
                    "resource_name": "Close checker",
                    "requested_group_id": "g1",
                    "requested_by_email": "dana@example.com",
                    "created_at": "2026-10-08",
                }
            ],
        )
        # The block leads the group: everything after it is not part of it.
        assert html.index("Waiting for approval") < html.index("data-add-grant")
        waiting = html[html.index("Waiting for approval") : html.index("data-add-grant")]
        assert "Close checker" in waiting
        assert "Asked by dana@example.com" in waiting
        assert 'href="/admin/agents/requests#request-r1"' in waiting
        # The island opens the review in place from this; the href is the fallback.
        assert 'data-review-request="r1"' in waiting
        assert "data-revoke" not in waiting, "a request is not a grant and has nothing to revoke"

    def test_a_tier_filter_keeps_waiting_shares(self):
        """The waiting block ignores the page's facets, so the group's "N waiting"
        chip always scrolls to every waiting request."""
        html = self._render_group_lens(
            grants=[{"id": "gr1", "group_id": "g1", "resource_type": "data_package", "resource_id": "pkg_live"}],
            items=[{"resource_id": "pkg_live", "name": "Sales"}],
            waiting=[{"id": "r1", "resource_id": "agent_1", "resource_name": "Close checker", "requested_group_id": "g1", "requested_by_email": "dana@example.com"}],
            tier_filter=True,
        )
        assert "Close checker" in html

    def test_a_group_with_only_a_waiting_share_is_not_called_empty(self):
        html = self._render_group_lens(
            grants=[],
            # Something is registered (a waiting agent always is); this group
            # just holds none of it.
            items=[{"resource_id": "pkg_other", "name": "Other"}],
            waiting=[{"id": "r1", "resource_id": "agent_1", "resource_name": "Close checker", "requested_group_id": "g1", "requested_by_email": "dana@example.com"}],
        )
        assert "Close checker" in html
        assert "nothing granted yet" not in html

    def test_a_grant_that_never_existed_reads_differently_from_a_deleted_one(self):
        """`dangling_status` (sent by `/api/admin/access-overview`) is the
        server's own answer to which of the two this is — the row has to
        use it rather than guessing "deleted" for every one."""
        html = self._render_group_lens(
            grants=[
                {
                    "id": "gr1",
                    "group_id": "g1",
                    "resource_type": "data_package",
                    "resource_id": "pkg_never_existed",
                    "dangling_status": "missing",
                },
                {
                    "id": "gr2",
                    "group_id": "g1",
                    "resource_type": "data_package",
                    "resource_id": "pkg_deleted",
                    "dangling_status": "deleted",
                },
            ],
            items=[],
        )
        assert "Never existed" in html
        assert "never did" in html
        assert "Points at nothing" in html, "the deleted row must keep its own wording"
