"""UI tests for the /admin/tables lens.

The page has been through three shapes, and each guard below pins the
reason the current one exists:

  1. per-connector tab nav (BigQuery / Keboola / Jira / Agnes internal),
     which let the connector drive the page layout;
  2. a package-centric layout — one `<details>` per Data Package with its
     member tables inside, plus an "Unpackaged tables" callout. That made
     this page a SECOND list of packages beside /admin/data-packages, with
     a package's composition here and its sharing there;
  3. today: the flat cross-source lookup. Composition moved to the
     package's own page (/admin/data-packages/<id>); what is left is the
     question only a flat list answers — where is this table, and does it
     reach anyone — in the shared `.data-table` under one `.fbar` toolbar,
     with bulk selection for acting on many rows at once.

The file name keeps `_tab_ui` for git history continuity.
"""

import pathlib


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_admin_tables_register_dropdown_lists_connectors(seeded_app):
    """The `+ Register new table ▾` dropdown lists the connectors that
    have a register flow (BigQuery + Keboola). Jira is webhook-only —
    appears as a docs link, not a register trigger."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.get("/admin/tables", headers=_auth(token))
    html = r.text
    # The two register entry points are present (in the dropdown).
    assert "openRegisterModal('bigquery')" in html
    assert "openRegisterModal('keboola')" in html
    # Jira's read-only nature is communicated via a docs link.
    assert "docs/connectors/jira.md" in html


def test_admin_tables_toolbar_holds_no_package_verbs(seeded_app):
    """ "+ New Data Package", "Group tables by bucket" and "Bulk assign
    tables" moved to the Packages lens — three PACKAGE verbs on a toolbar
    over a list of TABLES was the same category slip as the package-grouped
    layout underneath them."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    html = c.get("/admin/tables", headers=_auth(token)).text
    assert 'onclick="openCreateDataPackageModal' not in html
    assert 'onclick="groupTablesByBucket()"' not in html
    assert "onclick=\"openBulkAssignModal('')\"" not in html
    # …but the flows themselves stay reachable — the Packages lens links in
    # with the flow named in the query.
    assert "group_by_bucket" in html
    assert "new_package" in html


def test_databricks_only_instance_keeps_the_full_register_menu_reachable(seeded_app, monkeypatch):
    """The Databricks shortcut must not swallow the only path to the menu.

    On an instance whose ``data_source.type`` is ``databricks`` and whose
    connection registry holds nothing else, the primary button opens the
    Databricks drawer straight away — one click saved on the source an admin
    registers every time. That shortcut used to be the button's ONLY
    behaviour, which made the dropdown unreachable and with it the Jira docs
    link and the BigQuery / Keboola register items: registering any of them
    meant dropping to the API or the CLI.

    So the primary is a split button — a second segment that ALWAYS opens the
    full list, whatever the first one shortcuts to.
    """
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    class _OnlyDatabricks:
        def list(self):
            return [{"id": "dbx1", "name": "Warehouse", "source_type": "databricks"}]

    monkeypatch.setattr(
        "src.repositories.source_connections_repo",
        lambda: _OnlyDatabricks(),
        raising=False,
    )
    monkeypatch.setattr(
        "app.instance_config.load_instance_config",
        lambda: {"data_source": {"type": "databricks", "databricks": {}}},
        raising=False,
    )
    from app.instance_config import reset_cache

    reset_cache()
    try:
        r = c.get("/admin/tables", headers=_auth(token))
        assert r.status_code == 200
        html = r.text
        # Precondition: this IS the configuration that arms the shortcut.
        assert 'data-source-type="databricks"' in html
        # Two body attrs, two questions. The connectedness rewrite added the
        # `connected_sources` union (registry ∪ real scalar ∪ credential
        # probes) for "is X reachable"; the registry-only
        # `connected_source_types` stayed, because it is what arms this
        # shortcut — a stray BigQuery credential must not disarm it.
        assert 'data-connected-sources="databricks"' in html
        assert 'data-connected-source-types="databricks"' in html

        # The second segment of the split button, and the handler it calls.
        assert 'id="registerNewTableMoreBtn"' in html
        assert 'onclick="openRegisterNewTableMenu(event)"' in html
        assert "function openRegisterNewTableMenu(" in html

        # That handler opens the menu unconditionally — no source sniffing,
        # no drawer shortcut inside it.
        opener = html.split("function openRegisterNewTableMenu(", 1)[1]
        opener = opener.split("\n    function ", 1)[0]
        assert "DATA_SOURCE_TYPE" not in opener
        assert "_dbxIsOnlyConnectedSource" not in opener
        assert "openRegisterModal" not in opener
        assert "registerNewTableMenu" in opener

        # …and the items it reveals are still all there.
        assert "openRegisterModal('bigquery')" in html
        assert "openRegisterModal('keboola')" in html
        assert "docs/connectors/jira.md" in html
    finally:
        reset_cache()


def test_registry_listing_renders_manage_access_button(seeded_app):
    """Each row in the package-centric listing has an Edit affordance.
    The Manage-access deep-link helper survives in the JS (used by other
    surfaces — kept callable). It now targets /admin/groups: grants are
    group-scoped, so the operator picks a group and the hash rides along
    to that group's Access tab."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    auth = {"Authorization": f"Bearer {token}"}

    # Register a table so the API will surface at least one row.
    c.post(
        "/api/admin/register-table",
        headers=auth,
        json={
            "name": "test_orders",
            "source_type": "keboola",
            "bucket": "in.c-sales",
            "source_table": "orders",
            "query_mode": "local",
        },
    )

    r = c.get("/admin/tables", headers=auth)
    body = r.text
    # The manageAccess() helper still exists in the JS (deep-links to the
    # group list scoped to a table_id).
    assert "function manageAccess(" in body or "manageAccess =" in body
    # It targets the group list, which is where a grant target is chosen.
    assert "/admin/groups#table:" in body


def test_admin_tables_runs_the_shared_toolbar_engine(seeded_app):
    """`filter_toolbar.js` — the engine /library, /chats and the Add-tables
    drawer share. This page had a private copy of that job (its own facet
    matcher, comparator and badge bookkeeping), which is how one lens ends up
    filtering by rules nothing else in the product uses."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    html = c.get("/admin/tables", headers=_auth(token)).text
    assert "js/filter_toolbar.js" in html
    assert "FilterToolbar.init(" in html
    # The private engine's entry points are gone; what is left delegates.
    assert "function _tblActiveFacets" not in html
    assert "r.style.display = ok" not in html

    js = (pathlib.Path(__file__).resolve().parents[1] / "app/web/static/js/filter_toolbar.js").read_text(
        encoding="utf-8"
    )
    # A page whose rows AND menu come from a fetch has to be able to hand the
    # engine back before it mounts a new one, or every re-render leaves another
    # engine listening on `document`.
    assert "destroy: destroy," in js
    assert "function syncCatCounts" in js


# ── "Add to a data package" — the dialog the Tables lens opens ─────────────
#
# Ticking rows already says WHICH tables. The dialog that follows has one
# question left — which package — and answers "it does not exist yet" with
# the package's name, nothing more. The old modal re-listed the whole registry
# to tick again, and "+ Create new package…" opened the full builder drawer
# (description, status, slug, access matrix, its own table picker) over it.


def _add_to_package_js(html):
    """The dialog's script — from its section marker to the end of that <script>."""
    start = html.index("── Add to a data package")
    end = html.index("</script>", start)
    return html[start:end]


def test_add_to_package_creates_a_package_from_the_typed_name_without_the_drawer(seeded_app):
    """A name that matches no package becomes a "Create “<name>”" row. Picking
    it creates the package with that name and a derived slug, then adds the
    tables — no builder drawer over the dialog, no second form, no native
    prompt. A slug collision answers with a sentence, not a crash."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    html = c.get("/admin/tables", headers=_auth(token)).text
    js = _add_to_package_js(html)
    assert "__create__" not in html
    # Only the chip-input's own "+ Create new" tail still opens the drawer.
    assert html.count("window.AgnesPackageDrawer.open(") == 1
    assert "AgnesPackageDrawer" not in js
    assert "Create \u201c" in js or "Create “" in js
    assert "fetch('/api/admin/data-packages', {" in js
    assert "slug:" in js
    assert "slug_exists" in js
    assert "window.prompt(" not in html
    assert "window.confirm(" not in html
    assert "window.alert(" not in html


def test_add_to_package_shows_server_truth_after_assigning(seeded_app):
    """The PACKAGE and REACHES cells are server-rendered (`TABLE_DELIVERY`),
    so a client-side re-render after an assign kept saying "In no package".
    A successful assign parks its toast and reloads, so the row says what
    the server says."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    html = c.get("/admin/tables", headers=_auth(token)).text
    js = _add_to_package_js(html)
    assert "agnes_tables_flash" in js
    assert "sessionStorage.setItem('agnes_tables_flash'" in js
    assert "sessionStorage.removeItem('agnes_tables_flash')" in js


def test_add_to_package_reload_drops_the_pages_one_shot_params(seeded_app):
    """Every table name on the lens links to `?edit=<id>`, and the page opens
    that table's editor on load without stripping the param. The reload after
    an add therefore re-opened the editor of whatever table the admin had last
    looked at — so the reload drops the page's one-shot params (`edit`,
    `assign_to`, `edit_package`, `new_package`, `group_by_bucket`) and keeps
    the filters."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    html = c.get("/admin/tables", headers=_auth(token)).text
    js = _add_to_package_js(html)
    for param in ("edit", "assign_to", "edit_package", "new_package", "group_by_bucket"):
        assert "'" + param + "'" in js, param
    assert "window.location.reload()" not in js


def test_unregister_is_offered_regardless_of_package_membership(seeded_app):
    """Unregister is available whether or not a table is in a data package.

    `DELETE /api/admin/registry/{id}` cascades the table's package
    memberships and grants away with the row (`TableRegistryRepository.
    unregister` → `_delete_dependants`), so there is never a dangling
    reference to detach first. The row menu therefore must NOT gate the
    "Unregister table…" item on package membership, and it must carry none of
    the earlier disabled-state scaffolding (`aria-disabled` / `data-disabled`)
    or the false "would leave the package pointing at a row that no longer
    exists" rationale.
    """
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    html = c.get("/admin/tables", headers=_auth(token)).text

    # The row action and the bulk button are present…
    assert 'data-act="delete"' in html
    assert 'id="bulkDelete"' in html
    # …and never rendered disabled / gated on package membership.
    assert 'data-disabled="1"' not in html
    assert "aria-disabled" not in html
    assert "del.disabled = packaged" not in html
    # The false premise the old gate stated is gone from every surface.
    assert "pointing at a row that no longer exists" not in html
    assert "pointing at a table that no longer exists" not in html


def test_unregister_confirm_names_the_package_and_access_consequence(seeded_app):
    """Because unregister cascades, the confirm dialog spells out what it takes
    down instead of blocking a packaged table or claiming a bare "removed from
    sync". Direct table grants are revoked whether or not the table is in a
    package (`_delete_dependants` deletes `resource_grants` unconditionally), so
    BOTH branches — packaged and unpackaged — must name that revocation; the
    packaged branch additionally names the package removal."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    html = c.get("/admin/tables", headers=_auth(token)).text
    # Grant revocation is named in the single-row (both branches) and bulk
    # confirms — never hidden behind the generic "cleans up subscriptions".
    assert html.lower().count("revokes any direct access grants") >= 3
    # The unpackaged branch does not omit it.
    assert "revokes any direct access grants on it, and cleans up user subscriptions" in html
    # The packaged branch names the package removal too.
    assert "from every data package that includes it" in html
    # The single-row confirm keys the package sentence on the fresh registry
    # `packaged` flag, not a stale delivery snapshot.
    assert "_row && _row.packaged" in html
